"""#800: one recent-answer fact per Attempt, complete for a coach.

The coach-visible ``observed.recentAttempts`` group used to list ids, a result
and a timestamp, which left the coach unable to say *what* was asked, *what* the
learner actually wrote, *how* the stored verdict reads, or whether a hint was
shown. This file pins the projection that fills those gaps without writing a
row or inventing a fact:

* question (bounded stem + type), the learner's own answer, the read-time
  verdict wording (#796), the three-way hint state (#797), time and the unit or
  thread it belongs to;
* skipping, declaring "I do not know", an unjudged open answer, "not queried"
  and "queried, no records" stay five different observable states;
* the same Attempt seen through two readers is one item that names both sources;
* a thread's consecutive wrong answers keep their question/unit differences and
  never become a same-concept conclusion.

Every fact is written through the owning command (``submit_answer``,
``study_thread_service``); only the historical single-choice wording leg edits a
stored row, because that wording is what old rows contain and the read-time
projection must be shown to correct it without writing back.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.models.choice_criterion import OPTION_MISMATCH_POINT, OPTION_MISMATCH_REASON
from app.services import study_thread_service
from app.services.agent import global_learning_state, learning_context
from app.services.agent.learning_state_projection import (
    GLOBAL_ATTEMPT_SOURCE,
    LOCAL_ATTEMPT_SOURCE,
    NOT_PROVIDED,
    SAME_THREAD_WRONG_IS_NOT_SAME_CONCEPT,
)
from app.services.answer_service import submit_answer
from app.storage import database, init_database
from app.storage.repositories import insert_question
from tests.support import memory_recall_fixtures as recall_fixtures

AS_OF = "2026-01-02T00:00:00+00:00"
STEM_A = "命题：共享密钥可以独立证明学习者已经掌握知识。请只输入“正确”或“错误”。"
STEM_B = "命题：重复提交同一幂等键是生成第二条作答记录的原因。请只输入“正确”或“错误”。"
ANSWER_ONLY = "STANDARD-ANSWER-ONLY-800"
EXPLANATION_ONLY = "EXPLANATION-ONLY-800"
RAW_PACK = {
    "hint": "先回想题干的成立前提。",
    "items": [
        {
            "kind": "true_false",
            "prompt": "两个变量是同时变化的。",
            "options": [
                {
                    "key": "true",
                    "label": "正确",
                    "isCorrect": False,
                    "explanation": "两个变量是先后关系。",
                },
                {
                    "key": "false",
                    "label": "错误",
                    "isCorrect": True,
                    "explanation": "两个变量确实不是同时变化。",
                },
            ],
            "noteTakeaway": "两个变量是先后关系。",
        },
        {
            "kind": "single_choice",
            "prompt": "图 3 展示的因果方向是什么？",
            "options": [
                {
                    "key": "A",
                    "label": "甲导致乙",
                    "isCorrect": True,
                    "explanation": "箭头从甲指向乙。",
                },
                {
                    "key": "B",
                    "label": "乙导致甲",
                    "isCorrect": False,
                    "explanation": "箭头方向相反。",
                },
            ],
            "noteTakeaway": "因果方向是甲到乙。",
        },
    ],
}


@pytest.fixture()
def db_path(tmp_path: Path) -> Path:
    path = tmp_path / "index" / "zhifan.sqlite3"
    init_database(path)
    return path


def _material(unit_id: str) -> learning_context.MaterialContext:
    return learning_context.MaterialContext(
        document_id="doc-1",
        learning_unit_id=unit_id,
        content_revision_id=None,
        document_title="资料",
        unit_title="单元",
        excerpt="节选",
        char_count=2,
        truncated=False,
        unit_status="RESOLVED",
    )


def _unit_state(db_path: Path, unit_id: str) -> dict:
    return learning_context._resolve_learning_state(
        db_path=db_path, goal=None, material=_material(unit_id), as_of=AS_OF
    )


def _global_state(db_path: Path) -> dict:
    return global_learning_state.resolve_global_learning_state(
        db_path=db_path, as_of=AS_OF
    )


def _seed_judgment_question(
    db_path: Path, unit_id: str, question_id: str, stem: str
) -> None:
    recall_fixtures.add_judgment_questions(
        db_path, unit_id, (question_id,), stem=stem
    )


def _seed_open_question(
    db_path: Path,
    unit_id: str,
    question_id: str,
    *,
    stem: str = "说说这个概念和你已有经验的联系。",
    answer: str = ANSWER_ONLY,
    explanation: str = EXPLANATION_ONLY,
) -> None:
    with database.get_connection(db_path) as conn:
        insert_question(
            conn,
            id=question_id,
            learning_unit_id=unit_id,
            type="open_discussion",
            stem=stem,
            answer=answer,
            explanation=explanation,
            source_refs_json="[]",
            difficulty=None,
            created_at="2026-01-01T00:00:00+00:00",
        )
        conn.commit()


def _thread(db_path: Path, unit_id: str, *, key: str) -> dict:
    created = study_thread_service.create_thread(
        db_path=db_path,
        problem_statement="讲清子网掩码如何改变同网判断",
        idempotency_key=key,
        source={"documentId": "doc-1", "learningUnitId": unit_id},
    )
    return created["bundle"]["thread"]


def _submit_challenge_wrong(
    db_path: Path, thread_id: str, question_id: str, *, key: str
) -> str:
    bundle = study_thread_service.get_thread_bundle(thread_id, db_path=db_path)
    started = study_thread_service.start_challenge(
        thread_id,
        db_path=db_path,
        idempotency_key=f"{key}-start",
        expected_thread_revision=bundle["thread"]["revision"],
        mode="manual",
        practice_question_id=question_id,
    )
    prompt_id = started["challenge"]["promptId"]
    study_thread_service.submit_challenge(
        thread_id,
        prompt_id,
        db_path=db_path,
        idempotency_key=f"{key}-submit",
        answer_text="错误",
    )
    return prompt_id


def test_recent_attempt_carries_question_answer_verdict_hint_time_and_unit(
    db_path: Path,
) -> None:
    units = recall_fixtures.seed_document(db_path, unit_count=1)
    _seed_judgment_question(db_path, units[0], "q-asked", STEM_A)
    submit_answer("q-asked", "错误", db_path=db_path, hint_used=True)

    recent = _unit_state(db_path, units[0])["observed"]["recentAttempts"]

    assert recent["state"] == "records"
    assert len(recent["items"]) == 1
    item = recent["items"][0]
    assert item["stem"] == STEM_A
    assert item["stemTruncated"] is False
    assert item["questionType"] == "judgment"
    assert item["interactionMode"] == "text"
    assert item["userAnswer"] == "错误"
    assert item["userAnswerTruncated"] is False
    assert item["result"] == "wrong"
    assert item["verdict"]["label"] == "错误"
    assert item["verdict"]["missingPoints"]
    assert item["verdict"]["source"] == "app.models.choice_criterion.display_verdict_texts"
    assert item["submissionKind"] == "answered"
    assert item["notJudgedReason"] is None
    assert item["hintState"]["state"] == "shown"
    assert item["hintState"]["source"] == "workbench"
    assert item["hintState"]["scope"]["kind"] == "workbench_attempt"
    assert "not_independence_proof" in item["hintState"]["limitations"]
    assert item["occurredAt"]
    assert item["learningUnitId"] == units[0]
    assert item["documentId"] == "doc-1"
    assert item["threadId"] is None
    assert item["contentRevisionId"]
    assert item["sources"] == [LOCAL_ATTEMPT_SOURCE]
    assert item["missing"] == []


def test_verdict_wording_is_projected_at_read_time_without_write_back(
    db_path: Path,
) -> None:
    units = recall_fixtures.seed_document(db_path, unit_count=1)
    with database.get_connection(db_path) as conn:
        insert_question(
            conn,
            id="q-choice",
            learning_unit_id=units[0],
            type="single_choice",
            interaction_mode="single_choice",
            stem="192.168.1.200 与 192.168.1.20 在同一网段吗？",
            answer="A",
            explanation="块大小决定网络地址。",
            options_json=json.dumps(
                [
                    {"key": "A", "text": "在同一网段"},
                    {"key": "B", "text": "不在同一网段"},
                ],
                ensure_ascii=False,
            ),
            correct_answers_json=json.dumps(["A"]),
            source_refs_json="[]",
            difficulty=None,
            created_at="2026-01-01T00:00:00+00:00",
        )
        conn.commit()
    submit_answer("q-choice", "不在同一网段", db_path=db_path)
    # A historical single-choice row stored the multi-select sentence; the
    # projection must quote it as the criterion's own wording (#796).
    with database.get_connection(db_path) as conn:
        conn.execute(
            "UPDATE answer_attempts SET missing_points_json = ?, error_reason = ?"
            " WHERE question_id = ?",
            (
                json.dumps([recall_fixtures_legacy_point()], ensure_ascii=False),
                recall_fixtures_legacy_point(),
                "q-choice",
            ),
        )
        conn.commit()

    item = _unit_state(db_path, units[0])["observed"]["recentAttempts"]["items"][0]

    assert item["verdict"]["missingPoints"] == [OPTION_MISMATCH_POINT]
    assert item["verdict"]["errorReason"] == OPTION_MISMATCH_REASON
    with database.get_connection(db_path) as conn:
        stored = conn.execute(
            "SELECT missing_points_json, error_reason FROM answer_attempts"
            " WHERE question_id = ?",
            ("q-choice",),
        ).fetchone()
    assert recall_fixtures_legacy_point() in stored["missing_points_json"]
    assert stored["error_reason"] == recall_fixtures_legacy_point()


def recall_fixtures_legacy_point() -> str:
    return "漏选了正确选项中的一部分。"


def test_hint_state_keeps_three_ways_and_unknown_never_becomes_false(
    db_path: Path,
) -> None:
    units = recall_fixtures.seed_document(db_path, unit_count=1)
    for qid in ("q-hint-none", "q-hint-shown", "q-hint-unknown"):
        _seed_judgment_question(db_path, units[0], qid, STEM_A)
    submit_answer("q-hint-none", "错误", db_path=db_path, hint_used=False)
    submit_answer("q-hint-shown", "错误", db_path=db_path, hint_used=True)
    submit_answer("q-hint-unknown", "错误", db_path=db_path, hint_used=None)

    items = {
        item["questionId"]: item
        for item in _unit_state(db_path, units[0])["observed"]["recentAttempts"][
            "items"
        ]
    }

    assert items["q-hint-none"]["hintState"]["state"] == "not_recorded"
    assert items["q-hint-shown"]["hintState"]["state"] == "shown"
    unknown = items["q-hint-unknown"]
    assert unknown["hintState"]["state"] == "unknown"
    assert unknown["hintState"]["label"] == "未知"
    assert unknown["hintState"]["reason"] == "value_not_recorded"
    assert unknown["hintState"]["source"] == "workbench"
    assert unknown["hintState"]["scope"]["kind"] == "workbench_attempt"
    # An unrecorded hint is never carried as a false boolean.
    assert "hintUsed" not in unknown
    assert "hintUsed" not in json.dumps(unknown, ensure_ascii=False)


def test_skip_declared_unknown_and_unjudged_are_distinguishable(db_path: Path) -> None:
    units = recall_fixtures.seed_document(db_path, unit_count=1)
    _seed_judgment_question(db_path, units[0], "q-skip", STEM_A)
    _seed_judgment_question(db_path, units[0], "q-declared", STEM_A)
    _seed_open_question(db_path, units[0], "q-open")
    submit_answer("q-skip", action="skip", db_path=db_path)
    submit_answer("q-declared", action="unknown_declared", db_path=db_path)
    submit_answer("q-open", "说说我的理解", db_path=db_path)

    items = {
        item["questionId"]: item
        for item in _unit_state(db_path, units[0])["observed"]["recentAttempts"][
            "items"
        ]
    }

    assert items["q-skip"]["submissionKind"] == "skipped"
    assert items["q-declared"]["submissionKind"] == "unknown_declared"
    assert items["q-declared"]["submissionKind"] != items["q-skip"]["submissionKind"]
    unjudged = items["q-open"]
    assert unjudged["submissionKind"] == "not_judged"
    assert unjudged["result"] == "unknown"
    assert unjudged["notJudgedReason"] == "not_applicable_open_answer"
    assert unjudged["userAnswer"] == "说说我的理解"
    assert unjudged["verdict"]["label"] == "未判定"
    assert items["q-skip"]["userAnswer"] == ""
    assert items["q-declared"]["userAnswer"] == ""


def test_queried_unit_without_attempts_is_no_records_not_not_provided(
    db_path: Path,
) -> None:
    units = recall_fixtures.seed_document(db_path, unit_count=1)
    _seed_judgment_question(db_path, units[0], "q-unanswered", STEM_A)

    recent = _unit_state(db_path, units[0])["observed"]["recentAttempts"]

    assert recent["state"] == "no_records"
    assert recent["items"] == []
    assert recent["count"] == 0
    assert recent["omitted"] == 0
    assert "truncation" not in recent
    assert recent["conceptAttribution"]["state"] == "unknown"
    without_unit = learning_context._resolve_learning_state(
        db_path=db_path, goal=None, material=None, as_of=AS_OF
    )["observed"]["recentAttempts"]
    assert without_unit["state"] == NOT_PROVIDED
    assert without_unit["state"] != recent["state"]


def test_unanswered_question_standard_answer_is_never_projected(db_path: Path) -> None:
    units = recall_fixtures.seed_document(db_path, unit_count=1)
    _seed_judgment_question(db_path, units[0], "q-asked", STEM_A)
    _seed_open_question(db_path, units[0], "q-asked-open")
    _seed_open_question(db_path, units[0], "q-unanswered-open")
    submit_answer("q-asked", "错误", db_path=db_path)
    submit_answer("q-asked-open", "我的实际答案", db_path=db_path)

    recent = _unit_state(db_path, units[0])["observed"]["recentAttempts"]
    dumped = json.dumps(recent, ensure_ascii=False)

    assert "我的实际答案" in dumped
    assert ANSWER_ONLY not in dumped
    assert EXPLANATION_ONLY not in dumped
    assert "answer" not in recent["items"][0]
    assert "explanation" not in recent["items"][0]


def test_challenge_attempt_is_linked_to_its_thread_and_counted_once(
    db_path: Path,
) -> None:
    units = recall_fixtures.seed_document(db_path, unit_count=1)
    _seed_judgment_question(db_path, units[0], "q-thread", STEM_A)
    thread = _thread(db_path, units[0], key="thread-link")
    _submit_challenge_wrong(db_path, thread["id"], "q-thread", key="thread-link-a")

    recent = _global_state(db_path)["observed"]["recentAttempts"]
    unit_recent = _unit_state(db_path, units[0])["observed"]["recentAttempts"]

    assert recent["state"] == "records"
    assert recent["count"] == 1
    assert recent["resultCounts"] == {
        "correct": 0,
        "partial": 0,
        "wrong": 1,
        "unknown": 0,
    }
    assert len(recent["items"]) == 1
    item = recent["items"][0]
    assert item["threadId"] == thread["id"]
    assert item["sources"] == sorted(
        [GLOBAL_ATTEMPT_SOURCE, "study_thread_challenges"]
    )
    assert item["source"] == GLOBAL_ATTEMPT_SOURCE
    assert item["userAnswer"] == "错误"
    assert item["hintState"]["state"] == "not_recorded"

    assert unit_recent["count"] == 1
    unit_item = unit_recent["items"][0]
    assert unit_item["attemptId"] == item["attemptId"]
    assert unit_item["threadId"] == thread["id"]
    assert unit_item["sources"] == sorted(
        [LOCAL_ATTEMPT_SOURCE, "study_thread_challenges"]
    )
    assert unit_item["source"] == LOCAL_ATTEMPT_SOURCE
    with database.get_connection(db_path) as conn:
        attempts = conn.execute("SELECT COUNT(*) FROM answer_attempts").fetchone()[0]
    assert attempts == 1


def test_same_thread_consecutive_wrong_answers_keep_differences_and_no_concept_claim(
    db_path: Path,
) -> None:
    units = recall_fixtures.seed_document(db_path, unit_count=2)
    _seed_judgment_question(db_path, units[0], "q-thread-a", STEM_A)
    _seed_judgment_question(db_path, units[0], "q-thread-b", STEM_B)
    _seed_judgment_question(db_path, units[1], "q-other-unit", STEM_A)
    thread = _thread(db_path, units[0], key="thread-consecutive")
    _submit_challenge_wrong(db_path, thread["id"], "q-thread-a", key="thread-a")
    _submit_challenge_wrong(db_path, thread["id"], "q-thread-b", key="thread-b")
    submit_answer("q-other-unit", "错误", db_path=db_path)

    recent = _global_state(db_path)["observed"]["recentAttempts"]
    items = {item["questionId"]: item for item in recent["items"]}

    assert recent["resultCounts"]["wrong"] == 3
    assert set(items) == {"q-thread-a", "q-thread-b", "q-other-unit"}
    assert items["q-thread-a"]["stem"] == STEM_A
    assert items["q-thread-b"]["stem"] == STEM_B
    assert items["q-thread-a"]["learningUnitId"] == units[0]
    assert items["q-other-unit"]["learningUnitId"] == units[1]
    assert items["q-thread-a"]["threadId"] == thread["id"]
    assert items["q-thread-b"]["threadId"] == thread["id"]
    assert items["q-other-unit"]["threadId"] is None
    assert all(item["stem"] for item in items.values())
    assert all("concept" not in item for item in items.values())
    attribution = recent["conceptAttribution"]
    assert attribution["state"] == "unknown"
    assert attribution["reason"] == SAME_THREAD_WRONG_IS_NOT_SAME_CONCEPT
    assert "同知识" not in json.dumps(recent, ensure_ascii=False)


def test_correct_answer_after_wrong_stays_visible_in_the_same_group(
    db_path: Path,
) -> None:
    units = recall_fixtures.seed_document(db_path, unit_count=1)
    _seed_judgment_question(db_path, units[0], "q-repeat", STEM_A)
    submit_answer("q-repeat", "错误", db_path=db_path)
    submit_answer("q-repeat", "正确", db_path=db_path)

    recent = _unit_state(db_path, units[0])["observed"]["recentAttempts"]

    assert recent["count"] == 2
    assert recent["resultCounts"] == {
        "correct": 1,
        "partial": 0,
        "wrong": 1,
        "unknown": 0,
    }
    assert {item["userAnswer"] for item in recent["items"]} == {"错误", "正确"}


def test_practice_pack_group_hint_reaches_later_attempt_and_thread_link(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    units = recall_fixtures.seed_document(db_path, unit_count=1)

    def fake_pack(snapshot, *, focus_hint=None, retry_feedback=None, conversation_id=None):
        return json.loads(json.dumps(RAW_PACK))

    monkeypatch.setattr(study_thread_service, "_pack_model_generation", fake_pack)
    thread = _thread(db_path, units[0], key="thread-pack")
    pack = study_thread_service.generate_structured_practice_pack(
        thread["id"], db_path=db_path
    )["pack"]
    first = next(item for item in pack["items"] if item["kind"] == "true_false")
    second = next(item for item in pack["items"] if item["kind"] == "single_choice")
    first_result = study_thread_service.submit_practice_pack_item(
        thread["id"],
        first["itemId"],
        db_path=db_path,
        idempotency_key="pack-first",
        selected_key="false",
        hint_used=True,
    )
    assert first_result["hintUsed"] is True
    # The pack hint is group-scoped: the later item inherits "shown" even though
    # its own submission passed no hint flag.
    second_result = study_thread_service.submit_practice_pack_item(
        thread["id"],
        second["itemId"],
        db_path=db_path,
        idempotency_key="pack-second",
        selected_key="A",
    )
    assert second_result["hintUsed"] is True

    recent = _unit_state(db_path, units[0])["observed"]["recentAttempts"]
    items = {item["questionId"]: item for item in recent["items"]}

    assert recent["count"] == 2
    assert len(items) == 2
    for item in items.values():
        assert item["threadId"] == thread["id"]
        assert item["hintState"]["state"] == "shown"
        assert LOCAL_ATTEMPT_SOURCE in item["sources"]
        assert "study_thread_receipts" in item["sources"]


def test_long_stem_and_answer_are_bounded(db_path: Path) -> None:
    units = recall_fixtures.seed_document(db_path, unit_count=1)
    _seed_open_question(
        db_path, units[0], "q-long", stem="很长的题干内容" * 60, answer="参考答案"
    )
    submit_answer("q-long", "很长的实际答案" * 60, db_path=db_path)

    recent = _unit_state(db_path, units[0])["observed"]["recentAttempts"]

    item = recent["items"][0]
    assert item["questionId"] == "q-long"
    assert item["stemTruncated"] is True
    assert item["stem"].endswith("（题目已截断）")
    assert len(item["stem"]) == 240 + len("…（题目已截断）")
    assert item["userAnswerTruncated"] is True
    assert item["userAnswer"].endswith("（作答已截断）")
    assert len(item["userAnswer"]) == 240 + len("…（作答已截断）")


def test_more_attempts_than_the_window_reports_omission(db_path: Path) -> None:
    units = recall_fixtures.seed_document(db_path, unit_count=1)
    for index in range(6):
        _seed_judgment_question(db_path, units[0], f"q-many-{index}", STEM_A)
        submit_answer(f"q-many-{index}", "错误", db_path=db_path)

    recent = _unit_state(db_path, units[0])["observed"]["recentAttempts"]

    assert recent["count"] == 6
    assert len(recent["items"]) <= 5
    assert recent["omitted"] == 6 - len(recent["items"])
    assert recent["omitted"] >= 1
    assert recent["truncation"]
    assert recent["state"] == "records"
    assert sum(recent["resultCounts"].values()) == 6
