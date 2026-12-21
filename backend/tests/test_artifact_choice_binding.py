"""End-to-end: a bound card's option selection becomes (or never becomes) evidence.

The rule under test is the one the answer service enforces:

* a ``multiple_choice`` question is a closed option set, and a submission names
  *the question's own option keys*, verified against the binding the artifact was
  created with - never a client-authored option text and never an index the
  server did not render;
* a selection that is missing a correct option, or adds an option, is a real
  failure and produces failure evidence (``failed_criterion``);
* a binding that no longer describes the question, a card without a binding, or
  a selection that names a key outside the binding produces ``unknown``/an
  explicit error - never a verdict;
* a hint used with a *correct* selection is recorded as ``hint_dependency``, and
  a hint used with a wrong one does not overwrite the failure statement;
* the response never contains the correct option set.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import artifacts as artifacts_api
from app.services import artifact_service
from app.storage import (
    database,
    init_database,
    insert_chunks,
    insert_document,
    insert_learning_unit,
)
from app.storage.repositories import insert_question

CORRECT_OPTIONS = [
    {"key": "A", "text": "概念 A 是一种用于组织学习材料的理论框架"},
    {"key": "B", "text": "概念 A 需要和常见干扰项概念 B 区分"},
    {"key": "C", "text": "原文完全没有提到的第三种说法"},
    {"key": "D", "text": "原文也没有提到的第四种说法"},
]
CORRECT_KEYS = ["A", "B"]


@pytest.fixture()
def client_and_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_path = tmp_path / "data" / "index" / "zhifan.sqlite3"
    init_database(db_path)
    monkeypatch.setattr(artifact_service, "default_db_path", lambda: db_path)
    app = FastAPI()
    app.include_router(artifacts_api.router, prefix="/api")
    return TestClient(app), db_path


def _seed_question(
    db_path: Path,
    *,
    question_type: str = "multiple_choice",
    options: list[dict[str, str]] | None = None,
    correct: list[str] | None = None,
    question_id: str = "question-choice-001",
) -> str:
    """Seed document → unit → one question with a closed option set."""
    timestamp = datetime.now(UTC).isoformat(timespec="seconds")
    document_id = f"doc-{question_id}"
    declared = CORRECT_OPTIONS if options is None else options
    correct_keys = CORRECT_KEYS if correct is None else correct
    with database.get_connection(db_path) as conn:
        insert_document(
            conn,
            id=document_id,
            title="选择题测试文档",
            file_name="choice.pdf",
            file_path="/tmp/choice.pdf",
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
                    "content": "概念 A 是一种用于组织学习材料的理论框架。概念 B 是常见干扰项。",
                    "token_count": 40,
                    "created_at": timestamp,
                }
            ],
        )
        insert_learning_unit(
            conn,
            id=f"{document_id}-unit-001",
            document_id=document_id,
            title="概念 A 的辨认",
            summary="围绕概念 A 的辨认训练。",
            key_points_json=json.dumps(["概念 A 是一种理论框架"], ensure_ascii=False),
            difficulties_json=json.dumps(["容易混淆概念 B"], ensure_ascii=False),
            source_refs_json="[]",
            status="active",
            created_at=timestamp,
            updated_at=timestamp,
        )
        conn.commit()

    answer = "；".join(
        option["text"] for option in declared if option["key"] in correct_keys
    )
    with database.get_connection(db_path) as conn:
        insert_question(
            conn,
            id=question_id,
            learning_unit_id=f"{document_id}-unit-001",
            type=question_type,
            interaction_mode=question_type,
            stem="根据原文，这段材料确实包含的内容包括。",
            answer=answer,
            explanation="标准要点见原文。",
            options_json=json.dumps(declared, ensure_ascii=False),
            correct_answers_json=json.dumps(correct_keys),
            source_refs_json="[]",
            difficulty="L2",
            created_at=timestamp,
        )
        conn.commit()
    return question_id


def _card(db_path: Path, *, question_id: str | None, options: list[str] | None = None) -> str:
    view = artifact_service.create_artifact(
        kind="openui",
        title="多选题卡",
        document=[
            {
                "id": "q1",
                "component": "choice",
                "props": {"prompt": "选出原文包含的内容", "options": options or ["选项一", "选项二"]},
            }
        ],
        raw="[]",
        sources=[],
        catalog_version=1,
        schema_version=1,
        practice_question_id=question_id,
        db_path=db_path,
    )
    return view["artifactId"]


def _submit(client: TestClient, artifact_id: str, answer: dict, *, hint: bool = False, component: str = "q1"):
    return client.post(
        f"/api/artifacts/{artifact_id}/submissions",
        json={
            "revision": 1,
            "componentId": component,
            "answer": answer,
            "hintUsed": hint,
        },
    )


def _count(db_path: Path, sql: str, params: tuple[object, ...] = ()) -> int:
    with database.get_connection(db_path) as conn:
        return int(conn.execute(sql, params).fetchone()[0])


def _attempts(db_path: Path, question_id: str) -> list[dict[str, object]]:
    with database.get_connection(db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM answer_attempts WHERE question_id = ? ORDER BY rowid;",
            (question_id,),
        ).fetchall()
    return [dict(row) for row in rows]


def _weaknesses(db_path: Path) -> list[dict[str, object]]:
    with database.get_connection(db_path) as conn:
        rows = conn.execute("SELECT * FROM weakness_items ORDER BY rowid;").fetchall()
    return [dict(row) for row in rows]


def _observations(db_path: Path) -> list[dict[str, object]]:
    with database.get_connection(db_path) as conn:
        rows = conn.execute(
            "SELECT body, details_json FROM learning_observations ORDER BY rowid;"
        ).fetchall()
    return [dict(row) for row in rows]


# ---------------------------------------------------------------------------
# The binding is derived from the question, and never carries the answer
# ---------------------------------------------------------------------------


def test_the_card_exposes_the_options_but_not_the_answer(client_and_db) -> None:
    client, db_path = client_and_db
    question_id = _seed_question(db_path)
    artifact_id = _card(db_path, question_id=question_id)

    view = client.get(f"/api/artifacts/{artifact_id}").json()

    binding = view["practiceChoice"]
    assert binding["interactionMode"] == "multiple_choice"
    assert [entry["key"] for entry in binding["options"]] == ["A", "B", "C", "D"]
    assert view["practiceQuestionId"] == question_id
    serialized = json.dumps(view, ensure_ascii=False).lower()
    for forbidden in ("correctkeys", "correct_answers", "correctanswers", "iscorrect"):
        assert forbidden not in serialized


def test_a_text_question_binds_no_option_set(client_and_db) -> None:
    client, db_path = client_and_db
    question_id = _seed_question(
        db_path,
        question_type="concept_recall",
        options=[],
        correct=["A"],
    )
    artifact_id = _card(db_path, question_id=question_id)

    view = client.get(f"/api/artifacts/{artifact_id}").json()
    assert view["practiceChoice"] is None


# ---------------------------------------------------------------------------
# Success, missing selection, over-selection
# ---------------------------------------------------------------------------


def test_selecting_every_correct_option_is_correct_and_records_no_weakness(client_and_db) -> None:
    client, db_path = client_and_db
    question_id = _seed_question(db_path)
    artifact_id = _card(db_path, question_id=question_id)

    response = _submit(client, artifact_id, {"kind": "choice", "selectedOptionKeys": ["B", "A"]})
    assert response.status_code == 200
    feedback = response.json()["feedback"]

    assert feedback["judgement"]["source"] == "app_judged"
    assert feedback["judgement"]["result"] == "correct"
    assert feedback["blindSpot"] is None
    assert _count(db_path, "SELECT COUNT(*) FROM weakness_items;") == 0
    attempts = _attempts(db_path, question_id)
    assert [row["result"] for row in attempts] == ["correct"]
    # The stored answer is the two selected option texts, in the question's order.
    assert attempts[0]["user_answer"] == (
        "概念 A 是一种用于组织学习材料的理论框架\n概念 A 需要和常见干扰项概念 B 区分"
    )
    context = json.loads(str(attempts[0]["observation_context_json"]))
    assert context["observationKind"] == "performance"
    assert context["scorerRan"] is True
    assert context["choiceSelection"]["selectedOptionKeys"] == ["B", "A"]
    assert context["evaluationCriterion"]["identity"] == "closed_option_set_v1"
    assert context["deliveredInstrument"]["mode"] == "multiple_choice"
    # The submission body is server-resolved option text, not client input.
    assert _observations(db_path)[0]["body"] == attempts[0]["user_answer"]


def test_missing_one_correct_option_is_wrong_and_records_failure_evidence(client_and_db) -> None:
    client, db_path = client_and_db
    question_id = _seed_question(db_path)
    artifact_id = _card(db_path, question_id=question_id)

    feedback = _submit(client, artifact_id, {"kind": "choice", "selectedOptionKeys": ["A"]}).json()["feedback"]

    assert feedback["judgement"]["result"] == "wrong"
    assert feedback["blindSpot"]["kind"] == "wrong_answer"
    assert "漏选" in feedback["judgement"]["missingPoints"][0]
    weaknesses = _weaknesses(db_path)
    assert len(weaknesses) == 1
    assert weaknesses[0]["evidence_type"] == "failed_criterion"
    assert weaknesses[0]["review_status"] == "pending"
    assert _count(db_path, "SELECT COUNT(*) FROM review_tasks;") == 0, "the retired queue stays empty"


def test_selecting_an_extra_option_is_wrong_and_keeps_the_correct_set_out_of_the_response(
    client_and_db,
) -> None:
    client, db_path = client_and_db
    question_id = _seed_question(db_path)
    artifact_id = _card(db_path, question_id=question_id)

    response = _submit(
        client, artifact_id, {"kind": "choice", "selectedOptionKeys": ["A", "B", "C"]}
    )
    assert response.status_code == 200
    feedback = response.json()["feedback"]

    assert feedback["judgement"]["result"] == "wrong"
    assert "不属于正确选项" in feedback["judgement"]["missingPoints"][0]
    body = response.text
    # The correct option texts are the ones the learner did *not* have to be told:
    assert len([row for row in _weaknesses(db_path)]) == 1
    # A wrong selection of A+B+C already contains the correct texts, so the leak
    # check is on the *distractor*: the response must not say which options are
    # correct beyond what the learner selected.
    assert "correctKeys" not in body and "correctAnswers" not in body


def test_a_wrong_selection_without_any_correct_option_does_not_echo_the_answer(client_and_db) -> None:
    client, db_path = client_and_db
    question_id = _seed_question(db_path)
    artifact_id = _card(db_path, question_id=question_id)

    response = _submit(client, artifact_id, {"kind": "choice", "selectedOptionKeys": ["C", "D"]})
    assert response.status_code == 200
    feedback = response.json()["feedback"]

    assert feedback["judgement"]["result"] == "wrong"
    assert CORRECT_OPTIONS[0]["text"] not in response.text
    assert CORRECT_OPTIONS[1]["text"] not in response.text


# ---------------------------------------------------------------------------
# Forged selections and unverified instruments
# ---------------------------------------------------------------------------


def test_client_text_is_not_a_selection(client_and_db) -> None:
    """A typed string that happens to match an option is still not a pick."""
    client, db_path = client_and_db
    question_id = _seed_question(db_path)
    artifact_id = _card(db_path, question_id=question_id)

    response = _submit(
        client,
        artifact_id,
        {
            "kind": "choice",
            "selectedOptionKeys": ["C"],
            "text": CORRECT_OPTIONS[0]["text"],
            "optionIndex": 0,
        },
    )
    assert response.status_code == 200
    feedback = response.json()["feedback"]
    assert feedback["judgement"]["result"] == "wrong", "the keys decide, not the text"

    stored = _observations(db_path)[0]
    assert CORRECT_OPTIONS[0]["text"] not in str(stored["body"])
    assert CORRECT_OPTIONS[0]["text"] not in str(stored["details_json"]), (
        "an untrusted client string is not kept as if it were the answer"
    )


def test_a_key_outside_the_bound_options_is_refused_without_writing(client_and_db) -> None:
    client, db_path = client_and_db
    question_id = _seed_question(db_path)
    artifact_id = _card(db_path, question_id=question_id)

    response = _submit(client, artifact_id, {"kind": "choice", "selectedOptionKeys": ["Z"]})

    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "INVALID_OBSERVATION"
    assert _count(db_path, "SELECT COUNT(*) FROM learning_observations;") == 0
    assert _attempts(db_path, question_id) == []


def test_keys_on_a_card_without_a_binding_are_refused(client_and_db) -> None:
    client, db_path = client_and_db
    question_id = _seed_question(db_path)
    unbound_card = _card(db_path, question_id=None)

    unbound = _submit(client, unbound_card, {"kind": "choice", "selectedOptionKeys": ["A"]})
    assert unbound.status_code == 422
    assert unbound.json()["detail"]["code"] == "INVALID_OBSERVATION"

    text_question = _seed_question(
        db_path,
        question_type="concept_recall",
        options=[],
        correct=["A"],
        question_id="question-text-001",
    )
    text_card = _card(db_path, question_id=text_question)
    unverified = _submit(client, text_card, {"kind": "choice", "selectedOptionKeys": ["A"]})
    assert unverified.status_code == 422
    assert _attempts(db_path, question_id) == []


def test_a_single_select_question_refuses_two_keys(client_and_db) -> None:
    client, db_path = client_and_db
    question_id = _seed_question(
        db_path, question_type="single_choice", correct=["A"]
    )
    artifact_id = _card(db_path, question_id=question_id)

    response = _submit(client, artifact_id, {"kind": "choice", "selectedOptionKeys": ["A", "B"]})

    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "INVALID_OBSERVATION"
    assert _attempts(db_path, question_id) == []


def test_a_binding_that_no_longer_matches_the_question_is_not_judged(client_and_db) -> None:
    client, db_path = client_and_db
    question_id = _seed_question(db_path)
    artifact_id = _card(db_path, question_id=question_id)

    changed = [*CORRECT_OPTIONS, {"key": "E", "text": "后来补上的一项"}]
    with database.get_connection(db_path) as conn:
        conn.execute(
            "UPDATE questions SET options_json = ? WHERE id = ?;",
            (json.dumps(changed, ensure_ascii=False), question_id),
        )
        conn.commit()

    response = _submit(client, artifact_id, {"kind": "choice", "selectedOptionKeys": ["A", "B"]})
    assert response.status_code == 200
    feedback = response.json()["feedback"]

    assert feedback["judgement"]["source"] == "not_judged"
    assert feedback["judgement"]["reason"] == "practice_binding_does_not_match_question"
    assert "judgement_unavailable:practice_binding_does_not_match_question" in feedback["notes"]
    assert _attempts(db_path, question_id) == [], "a stale instrument produces no verdict"
    assert _count(db_path, "SELECT COUNT(*) FROM weakness_items;") == 0


def test_an_index_only_submission_is_recorded_but_not_judged(client_and_db) -> None:
    client, db_path = client_and_db
    question_id = _seed_question(db_path)
    artifact_id = _card(db_path, question_id=question_id)

    response = _submit(client, artifact_id, {"kind": "choice", "optionIndices": [0, 2]})
    assert response.status_code == 200
    feedback = response.json()["feedback"]

    assert feedback["judgement"]["source"] == "not_judged"
    assert feedback["judgement"]["reason"] == "choice_selection_not_verified"
    assert _observations(db_path)[0]["body"] == "选项 #1、选项 #3"
    assert _attempts(db_path, question_id) == []


# ---------------------------------------------------------------------------
# Hints stay their own evidence class
# ---------------------------------------------------------------------------


def test_a_hint_with_a_wrong_selection_keeps_the_failure_statement(client_and_db) -> None:
    client, db_path = client_and_db
    question_id = _seed_question(db_path)
    artifact_id = _card(db_path, question_id=question_id)

    feedback = _submit(
        client, artifact_id, {"kind": "choice", "selectedOptionKeys": ["A"]}, hint=True
    ).json()["feedback"]

    assert feedback["judgement"]["result"] == "wrong"
    assert feedback["blindSpot"]["kind"] == "wrong_answer"
    weaknesses = _weaknesses(db_path)
    assert len(weaknesses) == 1
    assert weaknesses[0]["evidence_type"] == "failed_criterion"
    assert weaknesses[0]["missing_point"] != "作答前依赖提示，未独立回忆该要点。"
    assert [row["result"] for row in _attempts(db_path, question_id)] == ["wrong"]


def test_a_hint_with_a_correct_selection_records_hint_dependency_only(client_and_db) -> None:
    client, db_path = client_and_db
    question_id = _seed_question(db_path)
    artifact_id = _card(db_path, question_id=question_id)

    feedback = _submit(
        client, artifact_id, {"kind": "choice", "selectedOptionKeys": ["A", "B"]}, hint=True
    ).json()["feedback"]

    assert feedback["judgement"]["result"] == "correct"
    assert feedback["blindSpot"]["kind"] == "hint_dependency"
    assert feedback["blindSpot"]["recorded"] is True
    weaknesses = _weaknesses(db_path)
    assert len(weaknesses) == 1
    assert weaknesses[0]["evidence_type"] == "hint_dependency"
    assert weaknesses[0]["missing_point"] == "作答前依赖提示，未独立回忆该要点。"
    assert [row["result"] for row in _attempts(db_path, question_id)] == ["correct"]


# ---------------------------------------------------------------------------
# Retries replay instead of writing twice
# ---------------------------------------------------------------------------


def test_a_retried_selection_replays_the_same_attempt_and_weakness(client_and_db) -> None:
    client, db_path = client_and_db
    question_id = _seed_question(db_path)
    artifact_id = _card(db_path, question_id=question_id)

    first = _submit(client, artifact_id, {"kind": "choice", "selectedOptionKeys": ["A"]}).json()["feedback"]
    second = _submit(client, artifact_id, {"kind": "choice", "selectedOptionKeys": ["A"]}).json()["feedback"]

    assert second["judgement"]["replayed"] is True
    assert second["judgement"]["attemptId"] == first["judgement"]["attemptId"]
    assert second["judgement"]["weaknessItemId"] == first["judgement"]["weaknessItemId"]
    assert len(_attempts(db_path, question_id)) == 1
    assert len(_weaknesses(db_path)) == 1
