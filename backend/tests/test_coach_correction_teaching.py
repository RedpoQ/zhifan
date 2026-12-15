"""#709: corrected coaching after a wrong answer, and the six coach behaviours.

What is asserted here is the *observable* product of each behaviour, not only the
prompt text:

1. a learner who asks for an explanation gets an explanation first (routing +
   the bytes the model actually receives);
2. a learner who does not know how to start is shown the first step;
3. a first wrong answer stores a cause, a correction and a transfer question
   that is a judgeable stored Question bound to the thread's unit (L2);
4. a second consecutive wrong answer must switch the explanation surface, and a
   repeat of the same approach is refused rather than stored;
5. a new question is answered first while the unfinished challenge stays active
   in the database;
6. accepting the help leads to a bound, answerable transfer question whose
   submission gets a formal verdict from the answer owner.

The model is the scripted fixture client (no real provider call): the reply is
fed through the real services, the real database and the real prompt builder.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.services import answer_service, study_thread_service, study_thread_coaching
from app.services.agent import learning_context, wiring
from app.services.agent.fake_runtime import FakeRuntime, text
from app.services.agent.prompt import build_prompt, build_system_prompt
from app.services.agent.run_command import start_conversation_run
from app.services.agent.runtime_adapter import FinishReason, RuntimeOutcome
from app.services.agent_store_sqlite import build_store
from app.services.agent.skills.routing import route_skill
from app.services.agent.teaching import (
    COMPATIBLE_SKILLS,
    CORRECTION_SWITCH_APPROACHES,
    TeachingMode,
    TeachingSkill,
    compile_prompt,
    correction_approach_for,
    make_plan,
    switch_approach_names,
)
from app.services.study_thread_challenge_feedback import transfer_question_id_for
from app.services.study_thread_service import StudyThreadError
from app.storage import database
from app.storage.repositories import get_question, list_questions
from tests.agent_support import default_profile, make_services

DOCUMENT_ID = "doc-correction"
UNIT_ID = "doc-correction-unit-001"
REVISION = "rev-correction-1"
CHUNK_ID = "chunk-correction"
TIMESTAMP = "2026-01-01T00:00:00+00:00"

QUESTION_ID = "question-correction-1"
QUESTION2_ID = "question-correction-2"
STEM_1 = "主机 192.168.1.70 使用 /24 掩码时，它所在网段的网络地址是？"
STEM_2 = "主机 10.0.5.130 使用 /25 掩码时，它所在网段的网络地址是？"
OPTIONS = [
    {"key": "A", "text": "192.168.1.0"},
    {"key": "B", "text": "192.168.1.64"},
    {"key": "C", "text": "192.168.1.128"},
    {"key": "D", "text": "192.168.1.255"},
]
OPTIONS_2 = [
    {"key": "A", "text": "10.0.5.0"},
    {"key": "B", "text": "10.0.5.128"},
    {"key": "C", "text": "10.0.5.255"},
    {"key": "D", "text": "10.0.0.0"},
]

TRANSFER_PROMPT_1 = "换成 /26 掩码，主机 192.168.1.70 所在网段的网络地址是？"
TRANSFER_PROMPT_2 = "换成 /27 掩码，主机 10.0.5.130 所在网段的网络地址是？"


def _transfer_item(prompt: str, *, correct: str, wrong: str) -> dict:
    return {
        "kind": "single_choice",
        "prompt": prompt,
        "options": [
            {
                "key": correct,
                "label": "192.168.1.64",
                "isCorrect": True,
                "explanation": "按掩码位换算块大小后，主机地址落在这一段的起点。",
            },
            {
                "key": wrong,
                "label": "192.168.1.32",
                "isCorrect": False,
                "explanation": "这个起点所在的块不包含题里的主机地址。",
            },
            {
                "key": "C",
                "label": "192.168.1.128",
                "isCorrect": False,
                "explanation": "128 起是下一段，不是这道题主机所在的块。",
            },
        ],
    }


TRANSFER_1 = _transfer_item(TRANSFER_PROMPT_1, correct="A", wrong="B")
TRANSFER_2 = _transfer_item(TRANSFER_PROMPT_2, correct="A", wrong="B")

CAUSE_TEXT = "你在第二步把 /24 的块大小当成了 24，而不是 256。"
CORRECTION_TEXT = "先把掩码位数换算成块大小（/24 → 256），再找主机地址所在块的起点。"


class RecordingClient:
    """A scripted model reply that remembers what it was asked."""

    def __init__(self, output: str) -> None:
        self.output = output
        self.question = ""
        self.sent: dict = {}

    def answer_with_context(self, *, question: str, context: str, **kwargs) -> str:
        self.question = question
        self.sent = json.loads(context)
        return self.output


def _correction_reply(
    *, approach: str, transfer: dict | None, cause: str = CAUSE_TEXT,
    correction: str = CORRECTION_TEXT,
) -> str:
    return json.dumps(
        {
            "status": "correction",
            "cause": cause,
            "correction": correction,
            "approach": approach,
            "transfer": transfer,
        },
        ensure_ascii=False,
    )


@pytest.fixture()
def db_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "index" / "zhifan.sqlite3"
    monkeypatch.setattr(database, "get_default_database_path", lambda: path)
    database.init_database(path)
    _seed_source(path)
    return path


@pytest.fixture(autouse=True)
def _readable_unit(monkeypatch: pytest.MonkeyPatch) -> None:
    """The unit excerpt needs a parsed document directory on disk; that seam is
    not what these tests verify, so it is stubbed while every thread, question,
    answer, verdict and prompt stays real (same seam as test_coach_review_request).
    """

    def fake_reading(document_id: str, unit_id: str, *, db_path):  # noqa: ANN001
        return {
            "documentId": document_id,
            "learningUnitId": unit_id,
            "contentRevisionId": REVISION,
            "documentTitle": "子网掩码笔记",
            "unitTitle": "子网划分",
            "status": "RESOLVED",
            "blocks": [{"id": "b1", "text": "/24 的块大小是 256。", "sources": []}],
            "limitations": [],
        }

    monkeypatch.setattr(
        learning_context.document_reading, "read_learning_unit", fake_reading
    )


def _seed_source(db_path: Path) -> None:
    with database.get_connection(db_path) as conn:
        conn.execute(
            "INSERT INTO documents (id, title, file_name, file_path, page_count,"
            " status, created_at, updated_at, current_content_revision_id)"
            " VALUES (?,?,?,?,1,'ready',?,?,?)",
            (
                DOCUMENT_ID, "子网掩码笔记", "subnet.md", "/tmp/subnet.md",
                TIMESTAMP, TIMESTAMP, REVISION,
            ),
        )
        conn.execute(
            "INSERT INTO learning_units (id, document_id, title, summary,"
            " key_points_json, difficulties_json, source_refs_json,"
            " content_revision_id, status, created_at, updated_at)"
            " VALUES (?,?,?,?,'[]','[]',?,?, 'active',?,?)",
            (
                UNIT_ID, DOCUMENT_ID, "子网划分", "摘要",
                json.dumps([{"chunkId": CHUNK_ID}]), REVISION, TIMESTAMP, TIMESTAMP,
            ),
        )
        conn.execute(
            "INSERT INTO chunks (id, document_id, page_start, page_end, section,"
            " content, token_count, created_at) VALUES (?,?,1,1,?,?,10,?)",
            (CHUNK_ID, DOCUMENT_ID, "子网划分", "/24 的块大小是 256。", TIMESTAMP),
        )
        for question_id, stem in ((QUESTION_ID, STEM_1), (QUESTION2_ID, STEM_2)):
            conn.execute(
                "INSERT INTO questions (id, learning_unit_id, type, interaction_mode,"
                " stem, answer, explanation, options_json, correct_answers_json,"
                " source_refs_json, difficulty, created_at)"
                " VALUES (?,?,?,?,?,?,?,?,?,'[]','L2',?)",
                (
                    question_id, UNIT_ID, "single_choice", "single_choice",
                    stem, "192.168.1.0", "按块大小找起点。",
                    json.dumps(OPTIONS, ensure_ascii=False),
                    json.dumps(["A"]),
                    TIMESTAMP,
                ),
            )
        conn.commit()


def _thread(db_path: Path, *, key: str = "correction-thread") -> dict:
    return study_thread_service.create_thread(
        db_path=db_path,
        problem_statement="学会按掩码算网络地址",
        idempotency_key=key,
        source={"documentId": DOCUMENT_ID, "learningUnitId": UNIT_ID},
    )["bundle"]["thread"]


def _thread_revision(db_path: Path, thread_id: str) -> int:
    return int(
        study_thread_service.get_thread_bundle(thread_id, db_path=db_path)["thread"][
            "revision"
        ]
    )


def _wrong_answer(
    db_path: Path, thread_id: str, *, question_id: str, key: str
) -> dict:
    """Start a bound challenge on one unit question and answer it wrong."""

    started = study_thread_service.start_challenge(
        thread_id,
        db_path=db_path,
        idempotency_key=f"start-{key}",
        expected_thread_revision=_thread_revision(db_path, thread_id),
        mode="manual",
        practice_question_id=question_id,
    )
    challenge = started["challenge"]
    assert challenge["answerable"] is True
    submitted = study_thread_service.submit_challenge(
        thread_id,
        challenge["promptId"],
        db_path=db_path,
        idempotency_key=f"submit-{key}",
        selected_option_keys=["B"],
    )
    assert submitted["submission"]["formalJudgement"]["result"] == "wrong"
    return challenge


def _use_client(monkeypatch: pytest.MonkeyPatch, output: str) -> RecordingClient:
    client = RecordingClient(output)
    monkeypatch.setattr(
        study_thread_coaching, "require_client", lambda **_kwargs: (client, "fixture-model")
    )
    return client


# ---------------------------------------------------------------------------
# 1. explain first when asked to explain
# ---------------------------------------------------------------------------


def test_explanation_request_explains_first_instead_of_chaining_questions() -> None:
    prefix = build_system_prompt()
    assert "学员要求讲解、解释或说看不懂时，直接先讲清楚，不要把反问连成一串" in prefix

    request = "请讲解一下掩码位数为什么决定网络地址"
    route = route_skill(
        mode=TeachingMode.GUIDED.value,
        learner_request=request,
        facts={},
        compatible=COMPATIBLE_SKILLS[TeachingMode.GUIDED],
    )
    assert route.selected == "guided-explanation"
    prompt = compile_prompt(
        make_plan(
            mode=TeachingMode.GUIDED,
            skill=TeachingSkill.GUIDED_EXPLANATION,
            learner_request=request,
        )
    )
    assert "先讲解" in prompt.system
    assert "不要用连续反问换讲解" in prompt.system
    assert request in prompt.user


# ---------------------------------------------------------------------------
# 2. demonstrate the first step when the learner cannot start
# ---------------------------------------------------------------------------


def test_learner_before_the_first_step_gets_a_demonstrated_first_step() -> None:
    request = "我不知道从哪开始"
    route = route_skill(
        mode=TeachingMode.GUIDED.value,
        learner_request=request,
        facts={},
        compatible=COMPATIBLE_SKILLS[TeachingMode.GUIDED],
    )
    assert route.selected == "guided-explanation"
    assert "learner_needs_first_step_demo" in route.basis

    prefix = build_system_prompt()
    assert "直接示范第一步并说明理由" in prefix
    prompt = compile_prompt(
        make_plan(
            mode=TeachingMode.GUIDED,
            skill=TeachingSkill.GUIDED_EXPLANATION,
            learner_request=request,
        )
    )
    assert "主动示范第一步" in prompt.system


# ---------------------------------------------------------------------------
# 3 + 6. first wrong answer: cause, correction, bound transfer question, verdict
# ---------------------------------------------------------------------------


def test_first_wrong_answer_stores_cause_correction_and_bound_transfer_question(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    thread = _thread(db_path)
    challenge = _wrong_answer(
        db_path, thread["id"], question_id=QUESTION_ID, key="wrong-1"
    )

    client = _use_client(
        monkeypatch, _correction_reply(approach="direct", transfer=TRANSFER_1)
    )
    recorded = study_thread_service.record_challenge_feedback(
        thread["id"], challenge["promptId"], db_path=db_path
    )

    assert recorded["status"] == "applied"
    body = recorded["feedback"]["body"]
    assert body.startswith(f"错因：{CAUSE_TEXT}")
    assert f"纠正：{CORRECTION_TEXT}" in body
    # What the model was asked: the saved answer, the streak and the required move.
    assert client.sent["consecutiveWrong"] == 1
    assert client.sent["requiredApproach"] == "direct"
    assert client.sent["transferBindable"] is True
    assert "错因" in client.question and "迁移题" in client.question

    transfer_question_id = recorded["transferQuestionId"]
    assert transfer_question_id == transfer_question_id_for(
        recorded["feedback"]["responseId"]
    )
    assert f"迁移题题目标识：{transfer_question_id}" in body

    # Everything is readable from the database, not only from the response dict.
    snapshot = study_thread_service.get_challenge_submission(
        thread["id"], challenge["promptId"], db_path=db_path
    )
    assert [item["body"] for item in snapshot["feedbacks"]] == [body]
    assert snapshot["promptId"] == challenge["promptId"]
    assert snapshot["answerText"].strip()
    assert snapshot["formalJudgement"]["result"] == "wrong"
    assert snapshot["formalJudgement"]["source"] == "app_judged"

    with database.get_connection(db_path) as conn:
        stored = get_question(conn, transfer_question_id)
        assert stored is not None
        assert stored["stem"] == TRANSFER_PROMPT_1
        assert stored["learning_unit_id"] == UNIT_ID
        snapshot_json = json.loads(stored["instrument_snapshot_json"])
        assert snapshot_json["generation"]["path"] == "study_thread_transfer_correction_v1"
        assert answer_service.is_locally_judgeable_question(stored) is True
        assert transfer_question_id in {row["id"] for row in list_questions(conn, UNIT_ID)}

    # 6. accepting the help: the transfer question binds as a real challenge and
    # its answer gets a formal verdict from the answer owner.
    started = study_thread_service.start_challenge(
        thread["id"],
        db_path=db_path,
        idempotency_key="transfer-start",
        expected_thread_revision=_thread_revision(db_path, thread["id"]),
        mode="manual",
        practice_question_id=transfer_question_id,
    )
    transfer_challenge = started["challenge"]
    assert transfer_challenge["practiceQuestionId"] == transfer_question_id
    assert transfer_challenge["promptBody"] == TRANSFER_PROMPT_1
    assert transfer_challenge["answerable"] is True
    assert {option["key"] for option in transfer_challenge["practiceChoice"]["options"]} == {
        "A", "B", "C",
    }
    judged = study_thread_service.submit_challenge(
        thread["id"],
        transfer_challenge["promptId"],
        db_path=db_path,
        idempotency_key="transfer-submit",
        selected_option_keys=["A"],
    )["submission"]
    assert judged["formalJudgement"]["result"] == "correct"
    assert judged["formalJudgement"]["source"] == "app_judged"

    # History is not rewritten: the original wrong verdict is still the stored one.
    original = study_thread_service.get_challenge_submission(
        thread["id"], challenge["promptId"], db_path=db_path
    )
    assert original["formalJudgement"]["result"] == "wrong"


# ---------------------------------------------------------------------------
# 4. repeated wrong answer switches the explanation approach
# ---------------------------------------------------------------------------


def test_second_consecutive_wrong_answer_switches_the_approach(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    thread = _thread(db_path)
    first = _wrong_answer(
        db_path, thread["id"], question_id=QUESTION_ID, key="wrong-a"
    )
    _use_client(monkeypatch, _correction_reply(approach="direct", transfer=TRANSFER_1))
    first_recorded = study_thread_service.record_challenge_feedback(
        thread["id"], first["promptId"], db_path=db_path
    )

    second = _wrong_answer(
        db_path, thread["id"], question_id=QUESTION2_ID, key="wrong-b"
    )
    expected_switch = correction_approach_for(2)
    assert expected_switch == CORRECTION_SWITCH_APPROACHES[0]
    client = _use_client(
        monkeypatch,
        _correction_reply(approach=expected_switch, transfer=TRANSFER_2, cause="第二次错因。"),
    )
    second_recorded = study_thread_service.record_challenge_feedback(
        thread["id"], second["promptId"], db_path=db_path
    )

    assert client.sent["consecutiveWrong"] == 2
    assert client.sent["requiredApproach"] == expected_switch
    assert "连续第 2 次答错" in client.question
    assert switch_approach_names().split("、")[0] in client.question
    body = second_recorded["feedback"]["body"]
    assert "换一种讲法：对照" in body
    assert second_recorded["transferQuestionId"] != first_recorded["transferQuestionId"]
    with database.get_connection(db_path) as conn:
        assert get_question(conn, second_recorded["transferQuestionId"])["stem"] == (
            TRANSFER_PROMPT_2
        )
        assert get_question(conn, first_recorded["transferQuestionId"]) is not None


def test_repeat_wrong_refuses_the_same_approach_and_stores_no_fake_feedback(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    thread = _thread(db_path)
    first = _wrong_answer(
        db_path, thread["id"], question_id=QUESTION_ID, key="wrong-c"
    )
    _use_client(monkeypatch, _correction_reply(approach="direct", transfer=TRANSFER_1))
    study_thread_service.record_challenge_feedback(
        thread["id"], first["promptId"], db_path=db_path
    )
    second = _wrong_answer(
        db_path, thread["id"], question_id=QUESTION2_ID, key="wrong-d"
    )
    _use_client(monkeypatch, _correction_reply(approach="direct", transfer=TRANSFER_2))

    with pytest.raises(StudyThreadError) as excinfo:
        study_thread_service.record_challenge_feedback(
            thread["id"], second["promptId"], db_path=db_path
        )

    assert excinfo.value.code == "MODEL_COMMENTARY_FAILED"
    assert excinfo.value.status == 503
    snapshot = study_thread_service.get_challenge_submission(
        thread["id"], second["promptId"], db_path=db_path
    )
    assert snapshot["feedbacks"] == []
    with database.get_connection(db_path) as conn:
        transfers = conn.execute(
            "SELECT COUNT(*) FROM questions"
            " WHERE instrument_snapshot_json LIKE ?;",
            ("%study_thread_transfer_correction_v1%",),
        ).fetchone()[0]
    assert transfers == 1


# ---------------------------------------------------------------------------
# 5. a new question is answered first, the unfinished challenge stays open
# ---------------------------------------------------------------------------


def test_new_question_is_answered_first_while_the_open_challenge_stays_open(
    db_path: Path,
) -> None:
    thread = _thread(db_path)
    started = study_thread_service.start_challenge(
        thread["id"],
        db_path=db_path,
        idempotency_key="open-challenge",
        expected_thread_revision=_thread_revision(db_path, thread["id"]),
        mode="manual",
        practice_question_id=QUESTION_ID,
    )
    open_challenge = started["challenge"]

    reply = "先回答你的新问题：掩码位数决定块大小，位数越大每段主机越少。那道题还没作答，继续保留。"
    runtime = FakeRuntime(
        mode="script",
        script=(text(reply),),
        outcome=RuntimeOutcome(finish_reason=FinishReason.COMPLETED, final_response=reply),
    )
    services, _store, _clock = make_services(
        store=build_store(db_path),
        runtime=runtime,
        db_path=db_path,
        profile=default_profile(),
    )
    wiring.configure(services)
    try:
        learning = learning_context.resolve_learning_context(
            db_path=db_path, study_thread_id=thread["id"]
        )
        record = start_conversation_run(
            services=services,
            adapter=runtime,
            conversation_id=str(thread["conversationId"]),
            user_input="另外，什么是对数时间？",
            teaching_mode=TeachingMode.GUIDED.value,
            learning=learning,
            thread=learning.thread,
        )
    finally:
        wiring.reset()

    # The prompt the coach actually received carries the new question first and
    # the unfinished challenge's own state, so "保留未完成题目" is grounded in data.
    request = runtime.start_requests[-1]
    prompt = build_prompt(request)
    assert "另外，什么是对数时间？" in prompt
    assert "activeChallenge" in prompt
    assert open_challenge["promptId"] in prompt
    assert STEM_1 in prompt
    # And the resident contract tells the model to answer the new question first
    # without clearing or replacing the unfinished item.
    prefix = build_system_prompt()
    assert "先回答新问题" in prefix
    assert "保持未完成状态，不清空、不记为已作答、不替换" in prefix

    # The run committed its reply and the unfinished challenge is still active.
    messages = services.conversations.history_for_prompt(
        str(thread["conversationId"])
    ).messages
    assert any(row["role"] == "assistant" and row["content"] == reply for row in messages)
    bundle = study_thread_service.get_thread_bundle(thread["id"], db_path=db_path)
    assert bundle["activeChallenge"]["promptId"] == open_challenge["promptId"]
    assert bundle["activeChallenge"]["state"] == "active"
    assert bundle["latestSubmission"] is None
    assert record.id


# ---------------------------------------------------------------------------
# coach review path: cause/correction/transfer request + judgeable candidate
# ---------------------------------------------------------------------------

RAW_PACK = {
    "hint": "先回想 /24 的块大小。",
    "items": [
        {
            "kind": "single_choice",
            "prompt": STEM_1,
            "options": [
                {"key": "A", "label": "192.168.1.0", "isCorrect": True, "explanation": "按块大小找起点。"},
                {"key": "B", "label": "192.168.1.64", "isCorrect": False, "explanation": "这是 /26 的起点。"},
                {"key": "C", "label": "192.168.1.128", "isCorrect": False, "explanation": "这是下一段。"},
            ],
            "noteTakeaway": "/24 的块大小是 256。",
        },
        {
            "kind": "single_choice",
            "prompt": STEM_2,
            "options": [
                {"key": "A", "label": "10.0.5.128", "isCorrect": True, "explanation": "70 落在后半段。"},
                {"key": "B", "label": "10.0.5.0", "isCorrect": False, "explanation": "这是前半段。"},
                {"key": "C", "label": "10.0.5.255", "isCorrect": False, "explanation": "这是广播地址。"},
            ],
            "noteTakeaway": "/25 的块大小是 128。",
        },
    ],
}


def test_coach_review_asks_for_cause_correction_and_a_bindable_transfer_question(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.services.study_thread_coach_review import plan_review

    thread = _thread(db_path, key="review-thread")
    monkeypatch.setattr(
        study_thread_service,
        "_pack_model_generation",
        lambda snapshot, *, focus_hint=None, retry_feedback=None, conversation_id=None: json.loads(
            json.dumps(RAW_PACK)
        ),
    )
    pack = study_thread_service.generate_structured_practice_pack(
        thread["id"], db_path=db_path
    )["pack"]
    item_id = str(pack["items"][0]["itemId"])
    saved = study_thread_service.submit_practice_pack_item(
        thread["id"], item_id, db_path=db_path,
        idempotency_key="review-submit", selected_key="B",
    )
    assert saved["result"] == "wrong"

    plan = plan_review(
        thread["id"],
        thread_revision=_thread_revision(db_path, thread["id"]),
        submission_ref={"kind": "practice_pack_item", "itemId": item_id},
        recommendation_id="recommendation-correction-1",
        db_path=db_path,
    )
    # The request the coach is actually asked names cause (step + type), correction
    # and the new-situation transfer question.
    assert "错在哪一步" in plan.request and "错因类型" in plan.request
    assert "纠正" in plan.request and "迁移题" in plan.request
    assert "连续两次答错" in plan.request

    transfer_question_id = plan.marker["practiceQuestionId"]
    assert plan.marker["recommendationKind"] == "practice_question"
    assert transfer_question_id and transfer_question_id != saved["questionId"]
    assert "迁移题" in str(plan.marker["reason"])
    with database.get_connection(db_path) as conn:
        candidate = get_question(conn, str(transfer_question_id))
        assert candidate is not None
        assert candidate["learning_unit_id"] == UNIT_ID
        assert answer_service.is_locally_judgeable_question(candidate) is True

    # Accepting the recommendation path's question: bind it and get a verdict.
    started = study_thread_service.start_challenge(
        thread["id"],
        db_path=db_path,
        idempotency_key="review-transfer-start",
        expected_thread_revision=_thread_revision(db_path, thread["id"]),
        mode="manual",
        practice_question_id=str(transfer_question_id),
    )
    judged = study_thread_service.submit_challenge(
        thread["id"],
        started["challenge"]["promptId"],
        db_path=db_path,
        idempotency_key="review-transfer-submit",
        selected_option_keys=["A"],
    )["submission"]
    assert judged["formalJudgement"]["source"] == "app_judged"
    assert judged["formalJudgement"]["result"] in ("correct", "wrong", "partial")
