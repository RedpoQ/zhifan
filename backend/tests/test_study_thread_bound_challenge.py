"""A thread challenge bound to one stored question keeps a real formal verdict.

``docs/architecture/LEARNING_VISUAL_EXPLAINER_HANDOFF.md`` names the sample these
paths are reviewed with: a ``/24`` judgement and a ``/26`` transfer question. A
free-text prompt has no frozen criterion and stays ``not_judged``. A challenge
that names an existing ``Question`` row *that this thread may bind* is judged from
that question's own standard by the answer owner, in the same transaction as the
single Attempt and the hint fact, and the verdict is persisted with the answer so
a reload, the workspace and the HTML export read one snapshot.

What is asserted here, in the order a reviewer would check it:

* correct and wrong submissions both get ``app_judged`` (model disabled - a formal
  verdict never calls a model);
* a retry replays the committed receipt and never writes a second Attempt;
* an edited/replaced question refuses the frozen option set instead of judging the
  shown options against a new answer set;
* a bound question with no usable criterion, and an unbound free-text prompt,
  both stay ``not_judged`` with the owner's reason;
* cross-thread/foreign-unit bindings and option submissions to an unbound
  challenge are refused before anything is written;
* a failure after the Attempt is written rolls the whole command back (no Attempt,
  no response, challenge still open);
* model commentary failing never removes the saved answer or its verdict.
"""
from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import study_threads as study_threads_api
from app.services import answer_service, model_access, review_session_service
from app.services import study_thread_service
from app.services.agent.fake_runtime import FakeRuntime
from app.services.agent.policy_snapshot import THREAD_PRACTICE_TOOL
from app.services.agent.tools.spec import ToolNotAllowed
from app.services.study_thread_service import StudyThreadError
from app.storage import (
    database,
    init_database,
    insert_chunks,
    insert_document,
    insert_learning_unit,
)
from app.storage.repositories import insert_question
from tests.agent_support import default_profile, make_services

#: A ``/24`` question with a closed option set. The stem deliberately carries no
#: choice wording ("下列"/"选择") so the shared text contract also exists - the
#: point of this test is the *option* path, which must not need the model.
SUBNET_24_STEM = "两台主机 192.168.1.20 与 192.168.2.50 都使用 /24 掩码，各自的网络地址是？"
SUBNET_24_OPTIONS = [
    {"key": "A", "text": "192.168.1.0"},
    {"key": "B", "text": "192.168.1.32"},
    {"key": "C", "text": "192.168.2.0"},
    {"key": "D", "text": "192.168.0.0"},
]
SUBNET_24_CORRECT = ["A", "C"]
DOCUMENT_ID = "doc-subnet"
UNIT_ID = "doc-subnet-unit-001"
QUESTION_ID = "question-subnet-24"


def _timestamp() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _secret_marker() -> str:
    """Text that must never travel with the pre-answer binding."""

    return json.dumps({"correct": SUBNET_24_CORRECT})


def _seed_question(
    db_path: Path,
    *,
    question_id: str = QUESTION_ID,
    unit_id: str = UNIT_ID,
    document_id: str = DOCUMENT_ID,
    options: list[dict[str, str]] | None = None,
    correct: list[str] | None = None,
    question_type: str = "multiple_choice",
    stem: str = SUBNET_24_STEM,
    answer: str | None = None,
) -> None:
    timestamp = _timestamp()
    with database.get_connection(db_path) as conn:
        if conn.execute(
            "SELECT 1 FROM documents WHERE id = ?;", (document_id,)
        ).fetchone() is None:
            insert_document(
                conn,
                id=document_id,
                title="子网掩码笔记",
                file_name="subnet.pdf",
                file_path="/tmp/subnet.pdf",
                page_count=1,
                status="ready",
                created_at=timestamp,
                updated_at=timestamp,
            )
            insert_chunks(
                conn,
                [
                    {
                        "id": f"{document_id}-chunk-0001",
                        "document_id": document_id,
                        "page_start": 1,
                        "page_end": 1,
                        "section": "",
                        "content": "/24 的块大小是 256。",
                        "token_count": 20,
                        "created_at": timestamp,
                    }
                ],
            )
            insert_learning_unit(
                conn,
                id=unit_id,
                document_id=document_id,
                title="子网划分",
                summary="按掩码求网络地址。",
                key_points_json=json.dumps(["块大小"], ensure_ascii=False),
                difficulties_json=json.dumps(["第三段混淆"], ensure_ascii=False),
                source_refs_json=json.dumps(
                    [{"chunkId": f"{document_id}-chunk-0001"}]
                ),
                status="active",
                created_at=timestamp,
                updated_at=timestamp,
            )
        insert_question(
            conn,
            id=question_id,
            learning_unit_id=unit_id,
            type=question_type,
            interaction_mode=question_type,
            stem=stem,
            answer=(
                answer
                if answer is not None
                else "\n".join(
                    option["text"]
                    for option in (options or SUBNET_24_OPTIONS)
                    if option["key"]
                    in set(correct if correct is not None else SUBNET_24_CORRECT)
                )
            ),
            explanation="按块大小分组。",
            options_json=json.dumps(options or SUBNET_24_OPTIONS, ensure_ascii=False),
            correct_answers_json=json.dumps(
                SUBNET_24_CORRECT if correct is None else correct
            ),
            source_refs_json="[]",
            difficulty="L2",
            created_at=timestamp,
        )
        conn.commit()


def _thread(
    db_path: Path,
    *,
    key: str = "subnet-thread",
    source: dict[str, str] | None = None,
    with_source: bool = True,
    problem: str = "讲清子网掩码如何改变同网判断",
) -> dict:
    created = study_thread_service.create_thread(
        db_path=db_path,
        problem_statement=problem,
        idempotency_key=key,
        source=(
            source
            if source is not None
            else ({"documentId": DOCUMENT_ID, "learningUnitId": UNIT_ID} if with_source else None)
        ),
    )
    return created["bundle"]["thread"]


def _count(db_path: Path, sql: str, params: tuple = ()) -> int:
    with database.get_connection(db_path) as conn:
        row = conn.execute(sql, params).fetchone()
    return int(row[0])


@pytest.fixture()
def db_path(tmp_path: Path) -> Path:
    path = tmp_path / "index" / "zhifan.sqlite3"
    init_database(path)
    _seed_question(path)
    return path


def _no_model(monkeypatch: pytest.MonkeyPatch) -> None:
    """A frozen-standard judgement must never reach a provider."""

    def refuse():  # pragma: no cover - it must never run
        raise AssertionError("a bound standard must not call the model")

    monkeypatch.setattr(model_access, "require_client", refuse)


def _start(db_path: Path, thread: dict, *, key: str = "bound-challenge") -> dict:
    return study_thread_service.start_challenge(
        thread["id"],
        db_path=db_path,
        idempotency_key=key,
        expected_thread_revision=thread["revision"],
        mode="manual",
        practice_question_id=QUESTION_ID,
    )["challenge"]


def test_scoped_dsh_tool_suggests_one_stored_question_without_writing(
    db_path: Path,
) -> None:
    thread = _thread(db_path)
    runtime = FakeRuntime(mode="hang")
    services, _store, _clock = make_services(
        runtime=runtime, db_path=db_path, profile=default_profile(),
    )
    record = services.runs.create_run(
        conversation_id="conv-practice-tool",
        user_input="考我",
        runtime_kind="dsh",
        config=default_profile().snapshot(),
        selected_tools=(THREAD_PRACTICE_TOOL,),
        authorized_thread_id=thread["id"],
        authorized_thread_revision=thread["revision"],
    )
    services.runs.start_run(record.id, adapter=runtime)
    policy = services.runs.tool_policy_for(record.id)
    assert policy is not None

    result = services.dispatcher.execute_read(
        run_id=record.id,
        tool_name=THREAD_PRACTICE_TOOL,
        arguments={},
        policy=policy,
    )

    assert result.payload == {
        "status": "suggested",
        "threadId": thread["id"],
        "learningUnitId": UNIT_ID,
        "questionId": QUESTION_ID,
        "stem": SUBNET_24_STEM,
        "interactionMode": "multiple_choice",
    }
    assert _count(db_path, "SELECT COUNT(*) FROM study_thread_challenges;") == 0
    assert _count(db_path, "SELECT COUNT(*) FROM answer_attempts;") == 0
    with pytest.raises(ToolNotAllowed):
        services.dispatcher.execute_read(
            run_id=record.id,
            tool_name=THREAD_PRACTICE_TOOL,
            arguments={"threadId": "another-thread", "questionId": "another-question"},
            policy=policy,
        )
    study_thread_service.update_thread(
        thread["id"], db_path=db_path, idempotency_key="stale-tool-thread",
        expected_thread_revision=thread["revision"], title="Changed after preview",
    )
    stale = services.dispatcher.execute_read(
        run_id=record.id, tool_name=THREAD_PRACTICE_TOOL, arguments={}, policy=policy,
    )
    assert stale.payload["status"] == "unavailable"
    assert stale.payload["reason"] == "stale_thread"
    services.runs.cancel(record.id)


def test_scoped_dsh_tool_reports_a_source_free_thread_as_unavailable(
    db_path: Path,
) -> None:
    thread = _thread(db_path, key="source-free-tool", with_source=False)
    runtime = FakeRuntime(mode="hang")
    services, _store, _clock = make_services(
        runtime=runtime, db_path=db_path, profile=default_profile(),
    )
    record = services.runs.create_run(
        conversation_id="conv-source-free-tool",
        user_input="考我",
        runtime_kind="dsh",
        config=default_profile().snapshot(),
        selected_tools=(THREAD_PRACTICE_TOOL,),
        authorized_thread_id=thread["id"],
        authorized_thread_revision=thread["revision"],
    )
    services.runs.start_run(record.id, adapter=runtime)
    policy = services.runs.tool_policy_for(record.id)
    assert policy is not None

    result = services.dispatcher.execute_read(
        run_id=record.id, tool_name=THREAD_PRACTICE_TOOL, arguments={}, policy=policy,
    )

    assert result.payload["status"] == "unavailable"
    assert result.payload["reason"] == "thread_has_no_source_unit"
    assert _count(db_path, "SELECT COUNT(*) FROM study_thread_challenges;") == 0
    services.runs.cancel(record.id)


def test_scoped_dsh_tool_reports_no_judgeable_question_as_unavailable(
    db_path: Path,
) -> None:
    thread = _thread(db_path, key="no-question-tool")
    with database.get_connection(db_path) as conn:
        conn.execute("DELETE FROM questions WHERE id = ?;", (QUESTION_ID,))
        conn.commit()
    runtime = FakeRuntime(mode="hang")
    services, _store, _clock = make_services(
        runtime=runtime, db_path=db_path, profile=default_profile(),
    )
    record = services.runs.create_run(
        conversation_id="conv-no-question-tool",
        user_input="出 1 题",
        runtime_kind="dsh",
        config=default_profile().snapshot(),
        selected_tools=(THREAD_PRACTICE_TOOL,),
        authorized_thread_id=thread["id"],
        authorized_thread_revision=thread["revision"],
    )
    services.runs.start_run(record.id, adapter=runtime)
    policy = services.runs.tool_policy_for(record.id)
    assert policy is not None

    result = services.dispatcher.execute_read(
        run_id=record.id, tool_name=THREAD_PRACTICE_TOOL, arguments={}, policy=policy,
    )

    assert result.payload["status"] == "unavailable"
    assert result.payload["reason"] == "no_judgeable_practice_question"
    assert _count(db_path, "SELECT COUNT(*) FROM study_thread_challenges;") == 0
    services.runs.cancel(record.id)


def test_bound_choice_wrong_attempt_updates_existing_release_fsrs_once(
    db_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    _no_model(monkeypatch)
    thread = _thread(db_path, key="release-thread")
    challenge = _start(db_path, thread, key="release-challenge")

    submitted = study_thread_service.submit_challenge(
        thread["id"], challenge["promptId"], db_path=db_path,
        idempotency_key="release-answer", selected_option_keys=["B"],
    )["submission"]
    replayed = study_thread_service.submit_challenge(
        thread["id"], challenge["promptId"], db_path=db_path,
        idempotency_key="release-answer", selected_option_keys=["B"],
    )["submission"]

    assert submitted["formalJudgement"]["result"] == "wrong"
    assert replayed["formalJudgement"]["attemptId"] == submitted["formalJudgement"]["attemptId"]
    assert _count(db_path, "SELECT COUNT(*) FROM answer_attempts;") == 1
    with database.get_connection(db_path) as conn:
        card = conn.execute(
            "SELECT review_count, due_at FROM fsrs_cards WHERE id = ?;",
            (f"release:{UNIT_ID}",),
        ).fetchone()
        rating = conn.execute(
            "SELECT rating FROM fsrs_review_history WHERE card_id = ?;",
            (f"release:{UNIT_ID}",),
        ).fetchone()
    assert card is not None and card["review_count"] == 1 and card["due_at"]
    assert rating is not None and rating["rating"] == 1


def test_bound_choice_correct_is_app_judged_and_survives_a_refresh(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _no_model(monkeypatch)
    thread = _thread(db_path)
    challenge = _start(db_path, thread)

    # The pre-answer binding is the question's own instrument, options only.
    assert challenge["practiceQuestionId"] == QUESTION_ID
    assert challenge["promptBody"] == SUBNET_24_STEM
    assert challenge["practiceChoice"] == {
        "interactionMode": "multiple_choice",
        "options": [option for option in SUBNET_24_OPTIONS],
    }
    serialized = json.dumps(challenge, ensure_ascii=False)
    assert _secret_marker() not in serialized
    assert "correctKeys" not in serialized

    submitted = study_thread_service.submit_challenge(
        thread["id"],
        challenge["promptId"],
        db_path=db_path,
        idempotency_key="bound-answer-correct",
        selected_option_keys=["C", "A"],  # order is not part of the selection
    )["submission"]

    judgement = submitted["formalJudgement"]
    assert judgement["source"] == "app_judged"
    assert judgement["result"] == "correct"
    assert judgement["capabilityStatus"] == "verified"
    assert judgement["reason"] is None
    assert judgement["attemptId"]
    assert judgement["weaknessItemId"] is None
    assert submitted["hintUsed"] is False
    # The stored answer text is derived in the question's own option order.
    assert submitted["answerText"] == "192.168.1.0\n192.168.2.0"

    # Exactly one Attempt, written by the answer owner with the closed criterion.
    assert _count(db_path, "SELECT COUNT(*) FROM answer_attempts;") == 1
    with database.get_connection(db_path) as conn:
        attempt = conn.execute(
            "SELECT user_answer, observation_context_json FROM answer_attempts;"
        ).fetchone()
    assert attempt["user_answer"] == "192.168.1.0\n192.168.2.0"
    context = json.loads(str(attempt["observation_context_json"]))
    assert context["scorerRan"] is True
    assert context["evaluationCriterion"]["identity"] == "closed_option_set_v1"

    # A reload reads the persisted snapshot, not a fresh judgement.
    bundle = study_thread_service.get_thread_bundle(thread["id"], db_path=db_path)
    assert bundle["latestSubmission"]["formalJudgement"] == judgement
    assert bundle["latestSubmission"]["answerText"] == submitted["answerText"]
    read_back = study_thread_service.get_challenge_submission(
        thread["id"], challenge["promptId"], db_path=db_path
    )
    assert read_back["formalJudgement"] == judgement
    assert read_back["responseId"] == submitted["responseId"]
    # The reference solution never travels with the saved answer.
    assert "块大小" not in json.dumps(read_back, ensure_ascii=False)

    # Same key replays the committed receipt; a new key cannot write a second one.
    replay = study_thread_service.submit_challenge(
        thread["id"],
        challenge["promptId"],
        db_path=db_path,
        idempotency_key="bound-answer-correct",
        selected_option_keys=["A", "C"],
    )
    assert replay["status"] == study_thread_service.ALREADY_APPLIED
    assert replay["submission"] == submitted
    with pytest.raises(StudyThreadError) as conflict:
        study_thread_service.submit_challenge(
            thread["id"],
            challenge["promptId"],
            db_path=db_path,
            idempotency_key="bound-answer-second",
            selected_option_keys=["A"],
        )
    assert conflict.value.code == "CHALLENGE_ALREADY_SUBMITTED"
    assert _count(db_path, "SELECT COUNT(*) FROM answer_attempts;") == 1


def test_bound_choice_wrong_with_a_hint_records_both_facts(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _no_model(monkeypatch)
    thread = _thread(db_path)
    challenge = _start(db_path, thread, key="bound-challenge-wrong")
    review_session_service.record_hint(
        challenge["reviewSessionId"],
        prompt_id=challenge["promptId"],
        body="先按 /24 的块大小算出两个网络地址。",
        level=1,
        db_path=db_path,
    )

    submitted = study_thread_service.submit_challenge(
        thread["id"],
        challenge["promptId"],
        db_path=db_path,
        idempotency_key="bound-answer-wrong",
        selected_option_keys=["A"],
    )["submission"]

    judgement = submitted["formalJudgement"]
    assert judgement["source"] == "app_judged"
    assert judgement["result"] == "wrong"
    assert judgement["missingPoints"]
    # The hint is a fact of this answer, and the failure is real evidence.
    assert submitted["hintUsed"] is True
    assert judgement["weaknessEvidence"] == answer_service.EVIDENCE_FAILED_CRITERION
    assert judgement["weaknessItemId"]
    assert [hint["body"] for hint in submitted["hints"]] == [
        "先按 /24 的块大小算出两个网络地址。"
    ]

    bundle = study_thread_service.get_thread_bundle(thread["id"], db_path=db_path)
    latest = bundle["latestSubmission"]
    assert latest["hintUsed"] is True
    assert latest["formalJudgement"] == judgement
    assert [hint["body"] for hint in latest["hints"]] == [
        "先按 /24 的块大小算出两个网络地址。"
    ]


def test_a_replaced_option_set_refuses_the_frozen_selection(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _no_model(monkeypatch)
    thread = _thread(db_path)
    challenge = _start(db_path, thread, key="bound-challenge-edited")

    # The stored question is edited after the learner saw its options. The shown
    # instrument is frozen, so "A" must not be scored against a new answer set.
    with database.get_connection(db_path) as conn:
        conn.execute(
            "UPDATE questions SET options_json = ?, correct_answers_json = ? WHERE id = ?;",
            (
                json.dumps(
                    [
                        {"key": "A", "text": "192.168.1.64"},
                        {"key": "B", "text": "192.168.1.0"},
                    ],
                    ensure_ascii=False,
                ),
                json.dumps(["B"]),
                QUESTION_ID,
            ),
        )
        conn.commit()

    submitted = study_thread_service.submit_challenge(
        thread["id"],
        challenge["promptId"],
        db_path=db_path,
        idempotency_key="bound-answer-edited",
        selected_option_keys=["A"],
    )["submission"]

    judgement = submitted["formalJudgement"]
    assert judgement["source"] == "not_judged"
    assert judgement["result"] == "unknown"
    assert judgement["reason"] == "practice_binding_does_not_match_question"
    # The answer still records what the learner actually saw and picked.
    assert submitted["answerText"] == "192.168.1.0"
    assert _count(db_path, "SELECT COUNT(*) FROM answer_attempts;") == 0
    bundle = study_thread_service.get_thread_bundle(thread["id"], db_path=db_path)
    assert bundle["latestSubmission"]["formalJudgement"] == judgement


def test_a_reprocessed_document_stops_the_formal_verdict(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _no_model(monkeypatch)
    thread = _thread(db_path, key="thread-reprocessed")
    challenge = _start(db_path, thread, key="challenge-reprocessed")

    # The document is reprocessed after the challenge was bound. The stored unit
    # is no longer current, so the answer owner refuses to judge it.
    with database.get_connection(db_path) as conn:
        conn.execute(
            "UPDATE documents SET current_content_revision_id = ? WHERE id = ?;",
            ("revision_reprocessed", DOCUMENT_ID),
        )
        conn.commit()

    submitted = study_thread_service.submit_challenge(
        thread["id"],
        challenge["promptId"],
        db_path=db_path,
        idempotency_key="reprocessed-answer",
        selected_option_keys=["A", "C"],
    )["submission"]
    assert submitted["formalJudgement"]["source"] == "not_judged"
    assert submitted["formalJudgement"]["reason"] == "question_not_answerable"
    assert _count(db_path, "SELECT COUNT(*) FROM answer_attempts;") == 0


def test_a_question_without_a_usable_criterion_stays_not_judged(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _no_model(monkeypatch)
    thread = _thread(db_path, key="thread-no-criterion")
    _seed_question(
        db_path,
        question_id="question-no-keys",
        correct=[],
        answer="192.168.1.0\n192.168.2.0",
    )
    challenge = study_thread_service.start_challenge(
        thread["id"],
        db_path=db_path,
        idempotency_key="challenge-no-criterion",
        expected_thread_revision=thread["revision"],
        mode="manual",
        practice_question_id="question-no-keys",
    )["challenge"]
    # The declared options are still shown; only the verdict is missing.
    assert challenge["practiceChoice"]["interactionMode"] == "multiple_choice"
    assert [option["key"] for option in challenge["practiceChoice"]["options"]] == [
        "A",
        "B",
        "C",
        "D",
    ]

    submitted = study_thread_service.submit_challenge(
        thread["id"],
        challenge["promptId"],
        db_path=db_path,
        idempotency_key="answer-no-criterion",
        selected_option_keys=["A"],
    )["submission"]
    assert submitted["formalJudgement"]["source"] == "not_judged"
    assert submitted["formalJudgement"]["reason"] == "question_has_no_closed_option_set"
    assert submitted["formalJudgement"]["attemptId"] is None
    assert _count(db_path, "SELECT COUNT(*) FROM answer_attempts;") == 0


def test_unbound_and_foreign_bindings_are_refused_before_any_write(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _no_model(monkeypatch)
    thread = _thread(db_path, key="thread-bound")
    challenge = _start(db_path, thread, key="challenge-bound")
    other = _thread(
        db_path, key="thread-other", with_source=False, problem="另一个课题"
    )

    # A prompt from thread A is not thread B's challenge.
    with pytest.raises(StudyThreadError) as cross_thread:
        study_thread_service.submit_challenge(
            other["id"],
            challenge["promptId"],
            db_path=db_path,
            idempotency_key="cross-thread-answer",
            selected_option_keys=["A", "C"],
        )
    assert cross_thread.value.code == "RESOURCE_NOT_FOUND"

    # A thread without a source unit cannot bind a stored standard.
    with pytest.raises(StudyThreadError) as no_source:
        study_thread_service.start_challenge(
            other["id"],
            db_path=db_path,
            idempotency_key="other-bound-challenge",
            expected_thread_revision=other["revision"],
            mode="manual",
            practice_question_id=QUESTION_ID,
        )
    assert no_source.value.code == "INVALID_CHALLENGE"
    assert no_source.value.details["detail"] == "thread_has_no_source_unit"

    # A thread may only bind a question from its own unit.
    _seed_question(
        db_path,
        question_id="question-other-unit",
        unit_id="doc-subnet-unit-002",
        document_id="doc-other",
    )
    fresh = _thread(db_path, key="thread-fresh")
    with pytest.raises(StudyThreadError) as foreign_unit:
        study_thread_service.start_challenge(
            fresh["id"],
            db_path=db_path,
            idempotency_key="foreign-unit-challenge",
            expected_thread_revision=fresh["revision"],
            mode="manual",
            practice_question_id="question-other-unit",
        )
    assert foreign_unit.value.code == "INVALID_CHALLENGE"
    assert foreign_unit.value.details["detail"] == "question_not_in_thread_unit"

    # A model prompt can never become a formal standard.
    with pytest.raises(StudyThreadError) as model_bound:
        study_thread_service.start_challenge(
            fresh["id"],
            db_path=db_path,
            idempotency_key="model-bound-challenge",
            expected_thread_revision=fresh["revision"],
            mode="model",
            practice_question_id=QUESTION_ID,
        )
    assert model_bound.value.code == "INVALID_CHALLENGE"
    assert model_bound.value.details["detail"] == "model_prompt_has_no_formal_standard"

    # An unbound challenge cannot accept option keys: there is no frozen binding.
    unbound = study_thread_service.start_challenge(
        other["id"],
        db_path=db_path,
        idempotency_key="other-manual-challenge",
        expected_thread_revision=other["revision"],
        mode="manual",
        prompt_body="用自己的话解释掩码的作用。",
    )["challenge"]
    with pytest.raises(StudyThreadError) as unbound_keys:
        study_thread_service.submit_challenge(
            other["id"],
            unbound["promptId"],
            db_path=db_path,
            idempotency_key="unbound-keys",
            selected_option_keys=["A"],
        )
    assert unbound_keys.value.code == "INVALID_RESPONSE"
    assert unbound_keys.value.details["detail"] == "challenge_has_no_frozen_option_binding"

    # None of the refusals wrote an Attempt, response or verdict.
    assert _count(db_path, "SELECT COUNT(*) FROM answer_attempts;") == 0
    assert _count(db_path, "SELECT COUNT(*) FROM review_session_responses;") == 0
    assert (
        _count(
            db_path,
            "SELECT COUNT(*) FROM study_thread_challenges WHERE judgement_json IS NOT NULL;",
        )
        == 0
    )
    still_open = study_thread_service.get_thread_bundle(
        other["id"], db_path=db_path
    )["activeChallenge"]
    assert still_open is not None and still_open["state"] == "active"


def test_free_text_stays_not_judged(db_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _no_model(monkeypatch)
    thread = _thread(db_path, key="thread-free-text")
    unbound = study_thread_service.start_challenge(
        thread["id"],
        db_path=db_path,
        idempotency_key="free-text-challenge",
        expected_thread_revision=thread["revision"],
        mode="manual",
        prompt_body="用自己的话解释 /24 与 /22 的边界。",
    )["challenge"]
    submitted = study_thread_service.submit_challenge(
        thread["id"],
        unbound["promptId"],
        db_path=db_path,
        idempotency_key="free-text-answer",
        answer_text="/24 只看第三段，/22 会合并相邻网段。",
    )["submission"]
    assert submitted["formalJudgement"] == {
        "result": "unknown",
        "source": "not_judged",
        "reason": "no_frozen_rubric",
        "capabilityStatus": "unverified",
    }
    assert _count(db_path, "SELECT COUNT(*) FROM answer_attempts;") == 0


def test_a_failure_after_the_attempt_rolls_the_whole_command_back(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _no_model(monkeypatch)
    thread = _thread(db_path, key="thread-rollback")
    challenge = _start(db_path, thread, key="challenge-rollback")

    def explode(*args, **kwargs):  # noqa: ANN002, ANN003 - signature is the owner's
        raise RuntimeError("response writer failed")

    original = review_session_service.record_response_in_tx
    monkeypatch.setattr(review_session_service, "record_response_in_tx", explode)
    with pytest.raises(RuntimeError):
        study_thread_service.submit_challenge(
            thread["id"],
            challenge["promptId"],
            db_path=db_path,
            idempotency_key="rollback-answer",
            selected_option_keys=["A", "C"],
        )
    monkeypatch.setattr(review_session_service, "record_response_in_tx", original)

    # The Attempt the answer owner wrote was rolled back with the response, and
    # the challenge is still open for an honest retry.
    assert _count(db_path, "SELECT COUNT(*) FROM answer_attempts;") == 0
    assert _count(db_path, "SELECT COUNT(*) FROM review_session_responses;") == 0
    assert (
        _count(
            db_path,
            "SELECT COUNT(*) FROM study_thread_challenges"
            " WHERE judgement_json IS NOT NULL;",
        )
        == 0
    )
    bundle = study_thread_service.get_thread_bundle(thread["id"], db_path=db_path)
    assert bundle["activeChallenge"]["state"] == "active"
    assert bundle["latestSubmission"] is None

    retried = study_thread_service.submit_challenge(
        thread["id"],
        challenge["promptId"],
        db_path=db_path,
        idempotency_key="rollback-answer-retry",
        selected_option_keys=["A", "C"],
    )["submission"]
    assert retried["formalJudgement"]["result"] == "correct"
    assert _count(db_path, "SELECT COUNT(*) FROM answer_attempts;") == 1


def test_feedback_failure_keeps_the_answer_and_verdict(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _no_model(monkeypatch)
    thread = _thread(db_path, key="thread-feedback")
    challenge = _start(db_path, thread, key="challenge-feedback")
    submitted = study_thread_service.submit_challenge(
        thread["id"],
        challenge["promptId"],
        db_path=db_path,
        idempotency_key="feedback-answer",
        selected_option_keys=["A", "C"],
    )["submission"]

    def refuse(**kwargs):  # noqa: ANN003 - the owner's keyword signature
        from app.services.model_access import ModelUnavailable

        raise ModelUnavailable("not_configured")

    monkeypatch.setattr("app.services.study_thread_coaching.comment_on_response", refuse)
    with pytest.raises(StudyThreadError) as failed:
        study_thread_service.record_challenge_feedback(
            thread["id"], challenge["promptId"], db_path=db_path
        )
    assert failed.value.code == "MODEL_NOT_CONFIGURED"

    bundle = study_thread_service.get_thread_bundle(thread["id"], db_path=db_path)
    assert bundle["latestSubmission"]["responseId"] == submitted["responseId"]
    assert bundle["latestSubmission"]["formalJudgement"] == submitted["formalJudgement"]
    assert bundle["latestSubmission"]["feedbacks"] == []
    assert _count(db_path, "SELECT COUNT(*) FROM answer_attempts;") == 1


def test_the_api_ignores_client_computed_judgement_fields(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Only ids and keys are accepted; a client cannot state the verdict."""

    _no_model(monkeypatch)
    thread = _thread(db_path, key="thread-api")
    monkeypatch.setattr(study_thread_service, "default_db_path", lambda: db_path)

    app = FastAPI()
    app.include_router(study_threads_api.router, prefix="/api")
    client = TestClient(app)

    started = client.post(
        f"/api/study-threads/{thread['id']}/challenges",
        json={
            "idempotencyKey": "api-bound-challenge",
            "expectedThreadRevision": thread["revision"],
            "mode": "manual",
            "practiceQuestionId": QUESTION_ID,
            # A client-supplied standard is not part of the request contract.
            "options": SUBNET_24_OPTIONS,
            "correctKeys": ["A"],
        },
    )
    assert started.status_code == 200, started.text
    challenge = started.json()["challenge"]
    assert challenge["practiceQuestionId"] == QUESTION_ID
    assert challenge["practiceChoice"]["options"] == SUBNET_24_OPTIONS

    submitted = client.post(
        f"/api/study-threads/{thread['id']}/challenges/{challenge['promptId']}/submit",
        json={
            "idempotencyKey": "api-answer",
            "selectedOptionKeys": ["B"],
            "formalJudgement": {"result": "correct", "source": "app_judged"},
        },
    )
    assert submitted.status_code == 200, submitted.text
    judgement = submitted.json()["submission"]["formalJudgement"]
    # The server judged the actual keys; it did not trust the client's verdict.
    assert judgement["source"] == "app_judged"
    assert judgement["result"] == "wrong"

    listed = client.get(f"/api/study-threads/{thread['id']}/practice-questions")
    assert listed.status_code == 200, listed.text
    body = listed.json()
    assert body["learningUnitId"] == UNIT_ID
    assert body["threadRevision"] > thread["revision"]
    [candidate] = body["questions"]
    assert candidate["questionId"] == QUESTION_ID
    assert candidate["judgeable"] is True
    assert "correctKeys" not in json.dumps(body, ensure_ascii=False)
    assert _secret_marker() not in json.dumps(body, ensure_ascii=False)
    with database.get_connection(db_path) as conn:
        card = conn.execute(
            "SELECT review_count FROM fsrs_cards WHERE id = ?;",
            (f"release:{UNIT_ID}",),
        ).fetchone()
    assert card is not None and card["review_count"] == 1


def test_the_saved_snapshot_carries_the_frozen_options_and_recorded_keys(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """选项集与所选 key 走同一份投影，导出/卡片/事实区不再各自推导。"""

    _no_model(monkeypatch)
    thread = _thread(db_path, key="thread-projection")
    challenge = _start(db_path, thread, key="challenge-projection")
    submitted = study_thread_service.submit_challenge(
        thread["id"],
        challenge["promptId"],
        db_path=db_path,
        idempotency_key="projection-answer",
        selected_option_keys=["C", "A"],
    )["submission"]

    # 选项集 = 冻结绑定（只有选项，没有正确答案）；key = 同一条作答的 Attempt 记录。
    assert submitted["practiceChoice"] == challenge["practiceChoice"]
    assert submitted["selectedOptionKeys"] == ["C", "A"]
    serialized = json.dumps(submitted, ensure_ascii=False)
    assert _secret_marker() not in serialized
    assert "correctKeys" not in serialized

    # 回读路径（bundle.latestSubmission / GET challenge）是同一份快照。
    bundle = study_thread_service.get_thread_bundle(thread["id"], db_path=db_path)
    assert bundle["latestSubmission"]["practiceChoice"] == challenge["practiceChoice"]
    assert bundle["latestSubmission"]["selectedOptionKeys"] == ["C", "A"]
    read_back = study_thread_service.get_challenge_submission(
        thread["id"], challenge["promptId"], db_path=db_path
    )
    assert read_back["practiceChoice"] == challenge["practiceChoice"]
    assert read_back["selectedOptionKeys"] == ["C", "A"]


def test_a_free_text_answer_carries_no_option_facts(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _no_model(monkeypatch)
    thread = _thread(db_path, key="thread-free-projection")
    unbound = study_thread_service.start_challenge(
        thread["id"],
        db_path=db_path,
        idempotency_key="free-projection-challenge",
        expected_thread_revision=thread["revision"],
        mode="manual",
        prompt_body="用自己的话解释 /24 与 /22 的边界。",
    )["challenge"]
    submitted = study_thread_service.submit_challenge(
        thread["id"],
        unbound["promptId"],
        db_path=db_path,
        idempotency_key="free-projection-answer",
        answer_text="/24 只看第三段，/22 会合并相邻网段。",
    )["submission"]
    assert submitted["practiceChoice"] is None
    assert submitted["selectedOptionKeys"] is None
