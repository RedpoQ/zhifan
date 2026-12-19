"""#998: resume tutor teaching the next day on the same study thread.

L1 uses the deterministic context/projection, prompt and teaching-decision
owners with a controlled bundle. L2 uses the real study-thread owner commands,
``resolve_learning_context`` and ``start_conversation_run`` with a scripted
FakeRuntime on isolated synthetic data; it checks pause/reopen/reopen and a
direction change replay, cross-thread isolation, revocation filtering and zero
learning-fact writes. L3 real-provider and human-learning-outcome evaluation
stay NOT RUN.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from app.services import study_thread_continuity, study_thread_service
from app.services.agent import memory_control, study_thread_source
from app.services.agent.fake_runtime import FakeRuntime, text as scripted_text
from app.services.agent.learning_context import resolve_learning_context
from app.services.agent.prompt import build_prompt, render_prompt
from app.services.agent.run_command import start_conversation_run
from app.services.agent.runtime_adapter import FinishReason, RuntimeOutcome
from app.services.agent.teaching import TeachingMode
from app.services.agent.teaching_decision import (
    decide_from_learning_context,
    render_teaching_decision,
)
from app.services.agent_store_sqlite import build_store
from app.storage import database
from evals import same_thread_resume_replay as replay
from tests.agent_support import default_profile, make_services

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND = REPO_ROOT / "backend"

BACKGROUND = "我以前在实验课学过控制变量法"
QUESTION = "为什么乙的变化会滞后？"
MAINLINE_SUMMARY = "讲到图 3 的因果链"
MAINLINE_NEXT = "用图 3 再讲一次因果链"
SAVED_QUESTION = "图 3 中甲先变化还是乙先变化？"
SAVED_ANSWER = "甲先变化，乙后变化"
REOPEN_DAY = "2026-12-16T09:00:00+00:00"
CHECKED_TABLES = (
    "answer_attempts",
    "answer_attempt_idempotency",
    "weakness_items",
    "fsrs_cards",
    "fsrs_review_history",
    "artifacts",
    "learning_observations",
    "study_thread_challenges",
    "review_session_responses",
    "review_sessions",
)


class _Owner:
    def __init__(self, bundle: dict[str, object]) -> None:
        self.bundle = bundle

    def __call__(
        self, thread_id: str, *, db_path: Path | str, now: str | None = None
    ) -> dict[str, object]:
        del db_path, now
        thread = self.bundle.get("thread")
        if not isinstance(thread, dict) or thread.get("id") != thread_id:
            raise study_thread_source.ThreadNotFound("学习线程不存在。")
        return self.bundle


def _checkpoint(index: int, quote: str) -> dict[str, object]:
    return {
        "id": f"cp-{index}",
        "sequence": index,
        "entryKind": "learning_record",
        "learnerQuote": quote,
        "source": None,
        "evidenceQuote": None,
        "checkpointSummary": None,
        "nextAction": None,
        "createdAt": f"2026-12-15T10:0{index}:00+00:00",
    }


def _bundle(*, continuity: dict[str, object] | None) -> dict[str, object]:
    return {
        "thread": {
            "id": "thread-998-l1",
            "title": "实验报告汇报",
            "problemStatement": "解释图 3 的因果链",
            "revision": 9,
            "updatedAt": "2026-12-15T10:00:00+00:00",
            "checkpointSummary": MAINLINE_SUMMARY,
            "nextAction": MAINLINE_NEXT,
            "sourceRef": None,
            "noteId": None,
            "conversationId": None,
        },
        "artifactNoteState": {"status": "none", "note": None},
        "sourceState": {"status": "none", "source": None},
        "checkpoints": [_checkpoint(i, f"经过 {i}") for i in range(1, 5)],
        "latestSubmission": None,
        "continuityState": continuity,
    }


def _active_continuity() -> dict[str, object]:
    return {
        "mainline": {
            "checkpointSummary": MAINLINE_SUMMARY,
            "nextAction": MAINLINE_NEXT,
        },
        "activeQuestion": {
            "checkpointId": "cp-open",
            "question": QUESTION,
            "mainlineCheckpointSummary": MAINLINE_SUMMARY,
            "mainlineNextAction": MAINLINE_NEXT,
            "sequence": 5,
            "createdAt": "2026-12-15T10:05:00+00:00",
        },
    }


def test_l1_pending_question_projects_outside_checkpoint_window_and_is_revocable(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "index" / "zhifan.sqlite3"
    database.init_database(db_path)
    reader = _Owner(_bundle(continuity=_active_continuity()))
    study_thread_source.configure_reader(reader)
    try:
        before = resolve_learning_context(
            db_path=db_path,
            study_thread_id="thread-998-l1",
            snapshot_at=REOPEN_DAY,
        )
    finally:
        study_thread_source.reset_reader()

    wire = before.to_wire()["thread"]
    continuity = wire["continuityState"]
    assert continuity["activeQuestion"]["question"] == QUESTION
    assert [item["id"] for item in wire["checkpoints"]] == [
        "cp-4",
        "cp-3",
        "cp-2",
        "cp-1",
    ]
    assert QUESTION not in json.dumps(wire["checkpoints"], ensure_ascii=False)
    prompt = render_prompt(
        user_input="继续", learning_context=before._model_view()
    )
    assert QUESTION in prompt
    assert f"回到主线位置：{MAINLINE_NEXT}" in prompt
    decision = decide_from_learning_context(
        before._model_view(), learner_message="继续"
    )
    assert decision.question is None

    memory_control.revoke_source(
        source_ref="study_threads:thread-998-l1", db_path=db_path
    )
    study_thread_source.configure_reader(reader)
    try:
        after = resolve_learning_context(
            db_path=db_path,
            study_thread_id="thread-998-l1",
            snapshot_at=REOPEN_DAY,
        )
    finally:
        study_thread_source.reset_reader()
    assert after.thread is not None
    revoked_wire = after.to_wire()["thread"]
    assert revoked_wire["continuityState"]["activeQuestion"] is None
    assert revoked_wire["checkpoints"] == []
    for field in (
        "title",
        "problemStatement",
        "checkpointSummary",
        "nextAction",
        "source",
        "note",
        "submission",
    ):
        assert revoked_wire[field] is None
    revoked_prompt = render_prompt(
        user_input="继续", learning_context=after._model_view()
    )
    revoked_decision = decide_from_learning_context(
        after._model_view(), learner_message="继续"
    )
    assert QUESTION not in revoked_prompt
    assert MAINLINE_SUMMARY not in revoked_prompt
    assert MAINLINE_NEXT not in revoked_prompt
    assert revoked_decision.question is None
    assert QUESTION not in render_teaching_decision(revoked_decision)


def test_l1_without_related_facts_states_the_gap_not_a_guess(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "index" / "zhifan.sqlite3"
    database.init_database(db_path)
    bundle = _bundle(
        continuity={
            "mainline": {"checkpointSummary": None, "nextAction": None},
            "activeQuestion": None,
        }
    )
    bundle["thread"]["checkpointSummary"] = None
    bundle["thread"]["nextAction"] = None
    bundle["checkpoints"] = []
    study_thread_source.configure_reader(_Owner(bundle))
    try:
        context = resolve_learning_context(
            db_path=db_path,
            study_thread_id="thread-998-l1",
            snapshot_at=REOPEN_DAY,
        )
    finally:
        study_thread_source.reset_reader()
    wire = context.to_wire()["thread"]
    assert wire["continuityState"]["activeQuestion"] is None
    gap_message = "SQL 连接卡住了，先补我现在需要的前置，再回到刚才的查询。"
    prompt = render_prompt(
        user_input=gap_message, learning_context=context._model_view()
    )
    assert "当前没有记录的搁置疑问" in prompt
    assert "下一步：（线程未单独记录下一步）" in prompt
    assert "最近的学习经过：（还没有记录）" in prompt
    assert "断点：（用户还没有记录断点）" in prompt
    decision = decide_from_learning_context(
        context._model_view(), learner_message=gap_message
    )
    assert decision.personalization.temporary_prerequisite is not None
    rendered = render_teaching_decision(decision)
    assert "没有已授权的旧经验" in rendered
    assert "不编造" in rendered
    assert "没有已授权的旧经验" in prompt


def _counts(db_path: Path, tables: tuple[str, ...]) -> dict[str, int]:
    with database.get_connection(db_path) as conn:
        existing = {
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
        return {
            table: int(
                conn.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0]
            )
            for table in tables
            if table in existing
        }


def _scripted_runtime(reply: str) -> FakeRuntime:
    return FakeRuntime(
        script=(scripted_text(reply),),
        outcome=RuntimeOutcome(
            finish_reason=FinishReason.COMPLETED, final_response=reply
        ),
    )


def _seed_thread(
    db_path: Path, *, problem: str, key: str, background: str | None
) -> dict[str, object]:
    created = study_thread_service.create_thread(
        db_path=db_path,
        problem_statement=problem,
        title=f"课题 {key}",
        idempotency_key=f"create-{key}",
    )["bundle"]["thread"]
    thread_id = str(created["id"])
    revision = int(created["revision"])
    if background is not None:
        added = study_thread_service.append_checkpoint(
            thread_id,
            db_path=db_path,
            idempotency_key=f"bg-{key}",
            expected_thread_revision=revision,
            entry_kind="learning_record",
            learner_quote=background,
        )
        revision = int(added["thread"]["revision"])
    updated = study_thread_service.update_thread(
        thread_id,
        db_path=db_path,
        idempotency_key=f"main-{key}",
        expected_thread_revision=revision,
        checkpoint_summary=f"断点 {key}",
        next_action=MAINLINE_NEXT,
    )
    return updated["thread"]


def _seed_attempt(thread_id: str, db_path: Path, key: str) -> int:
    thread = study_thread_service.get_thread_bundle(
        thread_id, db_path=db_path
    )["thread"]
    started = study_thread_service.start_challenge(
        thread_id,
        db_path=db_path,
        idempotency_key=f"ask-{key}",
        expected_thread_revision=int(thread["revision"]),
        mode="manual",
        prompt_body=SAVED_QUESTION,
    )
    submitted = study_thread_service.submit_challenge(
        thread_id,
        str(started["challenge"]["promptId"]),
        db_path=db_path,
        idempotency_key=f"answer-{key}",
        answer_text=SAVED_ANSWER,
    )
    return int(submitted["thread"]["revision"])


def _seed_shelved_question(
    thread_id: str, db_path: Path, *, revision: int, key: str
) -> dict[str, object]:
    return study_thread_continuity.shelve_question(
        thread_id,
        db_path=db_path,
        idempotency_key=f"shelve-{key}",
        expected_thread_revision=revision,
        question=QUESTION,
    )


def test_l2_pause_reopen_twice_keeps_focus_question_and_background_without_rewrites(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "index" / "zhifan.sqlite3"
    database.init_database(db_path)
    thread = _seed_thread(
        db_path,
        problem="解释图 3 的因果链",
        key="resume",
        background=BACKGROUND,
    )
    thread_id = str(thread["id"])
    revision = _seed_attempt(thread_id, db_path, "resume")
    shelved = _seed_shelved_question(
        thread_id, db_path, revision=revision, key="resume"
    )
    revision = int(shelved["thread"]["revision"])
    learning_facts_before = _counts(db_path, CHECKED_TABLES)

    first_day = resolve_learning_context(
        db_path=db_path, study_thread_id=thread_id, snapshot_at=REOPEN_DAY
    )
    wire = first_day.to_wire()["thread"]
    assert wire["continuityState"]["activeQuestion"]["question"] == QUESTION
    assert wire["submission"]["state"] == "ready"
    assert wire["submission"]["answer"] == SAVED_ANSWER
    assert wire["nextAction"] == MAINLINE_NEXT
    first_message = "继续昨天的图 3"
    prompt = render_prompt(
        user_input=first_message, learning_context=first_day._model_view()
    )
    for marker in (
        QUESTION,
        SAVED_QUESTION,
        SAVED_ANSWER,
        BACKGROUND,
        MAINLINE_NEXT,
        "断点（派生摘要，可能不完整）",
    ):
        assert marker in prompt
    assert prompt.count(first_message) == 1
    decision = decide_from_learning_context(
        first_day._model_view(), learner_message="继续"
    )
    assert decision.question is None
    assert BACKGROUND in prompt

    second_open = resolve_learning_context(
        db_path=db_path,
        study_thread_id=thread_id,
        snapshot_at="2026-12-16T18:00:00+00:00",
    )
    assert second_open.to_wire()["thread"]["continuityState"][
        "activeQuestion"
    ]["question"] == QUESTION
    assert second_open.to_wire()["thread"]["submission"]["answer"] == SAVED_ANSWER
    assert _counts(db_path, CHECKED_TABLES) == learning_facts_before

    services, _store, _clock = make_services(
        store=build_store(db_path),
        db_path=db_path,
        runtime=FakeRuntime(),
        profile=default_profile(),
    )
    runtime = _scripted_runtime("先保留这个疑问，继续讲图 3 的主线。")
    start_conversation_run(
        services=services,
        adapter=runtime,
        conversation_id=str(thread["conversationId"]),
        user_input="暂停一下，先换个方向：保留刚才的疑问，先讲主线图 3。",
        teaching_mode=TeachingMode.GUIDED.value,
        learning=second_open,
        thread=second_open.thread,
    )
    run_prompt = build_prompt(runtime.start_requests[-1])
    assert QUESTION in run_prompt
    assert SAVED_ANSWER in run_prompt
    assert BACKGROUND in run_prompt
    assert MAINLINE_NEXT in run_prompt
    assert run_prompt.count("暂停一下，先换个方向：保留刚才的疑问，先讲主线图 3。") == 1
    assert _counts(db_path, CHECKED_TABLES) == learning_facts_before

    returned = study_thread_continuity.return_to_mainline(
        thread_id,
        db_path=db_path,
        idempotency_key="return-resume",
        expected_thread_revision=revision,
        next_action=MAINLINE_NEXT,
    )
    assert returned["continuityState"]["activeQuestion"] is None
    revision = int(returned["thread"]["revision"])

    after_return = resolve_learning_context(
        db_path=db_path, study_thread_id=thread_id, snapshot_at=REOPEN_DAY
    )
    after_wire = after_return.to_wire()["thread"]
    assert after_wire["continuityState"]["activeQuestion"] is None
    assert after_wire["nextAction"] == MAINLINE_NEXT
    after_prompt = render_prompt(
        user_input="继续", learning_context=after_return._model_view()
    )
    assert "当前没有记录的搁置疑问" in after_prompt
    assert QUESTION in after_prompt
    after_decision = decide_from_learning_context(
        after_return._model_view(), learner_message="继续"
    )
    assert after_decision.question is None
    assert SAVED_ANSWER in after_prompt
    assert BACKGROUND in after_prompt
    assert _counts(db_path, CHECKED_TABLES) == learning_facts_before

    reopened_again = resolve_learning_context(
        db_path=db_path,
        study_thread_id=thread_id,
        snapshot_at="2026-12-17T09:00:00+00:00",
    )
    assert reopened_again.to_wire()["thread"]["continuityState"][
        "activeQuestion"
    ] is None
    assert reopened_again.to_wire()["thread"]["submission"]["answer"] == SAVED_ANSWER
    assert _counts(db_path, CHECKED_TABLES) == learning_facts_before
    with database.get_connection(db_path) as conn:
        questions = conn.execute(
            "SELECT COUNT(*) FROM study_thread_checkpoints "
            "WHERE entry_kind = 'open_question'"
        ).fetchone()[0]
    assert questions == 1
    assert revision >= 1


def test_l2_cross_thread_and_revocation_filters_projection(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "index" / "zhifan.sqlite3"
    database.init_database(db_path)
    thread_a = _seed_thread(
        db_path,
        problem="解释图 3 的因果链",
        key="a",
        background=BACKGROUND,
    )
    thread_a_id = str(thread_a["id"])
    revision = _seed_attempt(thread_a_id, db_path, "a")
    shelved = _seed_shelved_question(
        thread_a_id, db_path, revision=revision, key="a"
    )
    revision = int(shelved["thread"]["revision"])
    thread_b = _seed_thread(
        db_path,
        problem="讲清图 4 的对照实验",
        key="b",
        background="我以前在物理课做过对照实验",
    )
    thread_b_id = str(thread_b["id"])

    context_b = resolve_learning_context(
        db_path=db_path, study_thread_id=thread_b_id, snapshot_at=REOPEN_DAY
    )
    prompt_b = render_prompt(
        user_input="继续", learning_context=context_b._model_view()
    )
    wire_b = context_b.to_wire()["thread"]
    assert wire_b["continuityState"]["activeQuestion"] is None
    for leaked in (QUESTION, BACKGROUND, SAVED_ANSWER, "断点 a"):
        assert leaked not in prompt_b
        assert leaked not in json.dumps(wire_b, ensure_ascii=False)

    before_revoke = _counts(db_path, CHECKED_TABLES)
    memory_control.revoke_source(
        source_ref=f"study_threads:{thread_a_id}", db_path=db_path
    )
    context_a = resolve_learning_context(
        db_path=db_path, study_thread_id=thread_a_id, snapshot_at=REOPEN_DAY
    )
    wire_a = context_a.to_wire()["thread"]
    prompt_a = render_prompt(
        user_input="继续", learning_context=context_a._model_view()
    )
    decision_a = decide_from_learning_context(
        context_a._model_view(), learner_message="继续"
    )
    assert wire_a["continuityState"]["activeQuestion"] is None
    assert wire_a["checkpoints"] == []
    assert wire_a["submission"]["answer"] == SAVED_ANSWER
    for revoked in (QUESTION, BACKGROUND):
        assert revoked not in prompt_a
        assert revoked not in json.dumps(wire_a, ensure_ascii=False)
        assert revoked not in render_teaching_decision(decision_a)
    assert decision_a.question is None
    assert "当前没有记录的搁置疑问" in prompt_a
    assert _counts(db_path, CHECKED_TABLES) == before_revoke
    assert revision >= 1

    context_b_after = resolve_learning_context(
        db_path=db_path, study_thread_id=thread_b_id, snapshot_at=REOPEN_DAY
    )
    prompt_b_after = render_prompt(
        user_input="继续", learning_context=context_b_after._model_view()
    )
    assert "我以前在物理课做过对照实验" in prompt_b_after
    assert QUESTION not in prompt_b_after
    assert revision >= 1


def test_offline_replay_records_same_thread_resume_and_direction_change() -> None:
    report = replay.run_replay()
    assert report["schema"] == replay.SCHEMA
    assert report["gitSha"] and report["gitTree"]
    assert report["summary"]["failed"] == 0
    assert report["summary"]["failureReasons"] == []
    assert report["summary"]["stepCount"] == 5
    same = report["scenarios"]["sameThread"]
    assert same["passed"] is True
    assert same["learningFactCountsBefore"] == same["learningFactCountsAfter"]
    assert [step["step"] for step in same["steps"]] == [
        "paused_shelved_question",
        "reopened_before_direction_change",
        "direction_change_turn",
        "returned_to_mainline",
        "reopened_again",
    ]
    for step in same["steps"]:
        assert step["passed"] is True
    direction = same["steps"][2]
    assert direction["controlledReply"]["synthetic"] is True
    assert direction["controlledReply"]["isModelOutput"] is False
    assert direction["promptFacts"]["hasActiveQuestion"] is True
    assert direction["promptFacts"]["hasSavedAnswer"] is True
    assert direction["promptFacts"]["hasBackground"] is True
    assert direction["promptFacts"]["hasReturnPosition"] is True
    assert direction["promptFacts"]["hasUserMessageOnce"] is True
    again = same["steps"][4]
    assert again["activeQuestion"] is None
    assert again["openQuestionRows"] == 1
    assert report["scenarios"]["crossThread"]["passed"] is True
    assert report["scenarios"]["revocation"]["passed"] is True
    assert report["inputs"]["levels"]["L3"].startswith("真实 Provider")
    evidence = report["evidence"]
    assert evidence["synthetic"] is True
    assert evidence["isModelOutput"] is False
    assert evidence["providerCalls"] == 0
    assert evidence["networkRequests"] == 0
    assert evidence["userDataRead"] is False
    assert evidence["realModelEval"] == "NOT RUN"
    assert evidence["humanLearningOutcomeEval"] == "NOT RUN"
    assert evidence["realProviderVerified"] == "NOT RUN"
    assert report["inputs"]["budget"]["providerCallsAuthorized"] == 0
    rendered = json.dumps(report, ensure_ascii=False)
    assert ".logs/test-data" not in rendered
    assert str(REPO_ROOT) not in rendered


def test_replay_cli_is_reproducible_and_exits_nonzero_on_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    output = tmp_path / "same-thread-report.json"
    completed = subprocess.run(
        [
            sys.executable,
            "-m",
            "evals.same_thread_resume_replay",
            "--out",
            str(output),
        ],
        cwd=BACKEND,
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr
    written = json.loads(output.read_text(encoding="utf-8"))
    assert written["summary"]["failed"] == 0
    assert "failed=0" in replay.last_summary_line(written)
    assert written["inputs"]["controlledData"] == replay.run_replay()["inputs"][
        "controlledData"
    ]

    monkeypatch.setattr(replay, "_open_question_rows", lambda _path: 2)
    failed_output = tmp_path / "failed-report.json"
    code = replay.main(["--out", str(failed_output)])
    assert code == 1
    failed = json.loads(failed_output.read_text(encoding="utf-8"))
    assert failed["summary"]["failed"] > 0
    assert "again.openQuestionRecordedOnce" in failed["summary"][
        "failureReasons"
    ]
