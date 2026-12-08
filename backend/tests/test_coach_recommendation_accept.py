"""Accepting a coach recommendation (#351): one acceptance, one challenge, forever.

The statements here are the ones a reviewer should be able to falsify quickly:

* accepting the same recommendation twice — sequentially, or concurrently from two
  threads — opens **one** challenge and reports ``already_applied`` with the same
  target and the thread's *current* revision;
* the receipt is consulted before the thread revision, which is why the second
  click of a button that moved the revision is not "expired";
* an unfinished challenge that belongs to another command is
  ``active_challenge_conflict``, decided inside the challenge owner's own
  transaction;
* a recommendation whose thread moved on is ``expired``, and one whose client
  quotes a revision it never carried is ``thread_revision_stale``;
* ``explain_step`` returns a prompt and nothing else: no challenge, no message,
  no thread revision change — and it is idempotent too;
* the status the transcript reports (``available`` / ``accepted`` / ``expired``)
  is a projection of the receipt and the thread revision, never a stored column.
"""

from __future__ import annotations

import itertools
import json
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import agent as agent_api
from app.api import coach_reviews as coach_reviews_api
from app.services import study_thread_challenge as challenge_service
from app.services import study_thread_coach_recommendation as recommendation_service
from app.services import study_thread_service
from app.services.agent import coach_explain_dispatch, learning_context, wiring
from app.services.agent.fake_runtime import FakeRuntime, text
from app.services.agent.runtime_adapter import FinishReason, RuntimeOutcome
from app.services.agent.provider_service import ProviderDraft, ProviderModel
from app.services.agent.wiring import build_services
from app.services.agent_store_sqlite import build_store
from app.services.study_thread_service import StudyThreadError
from app.storage import database, init_database


DOCUMENT_ID = "doc-accept"
UNIT_ID = "doc-accept-unit-001"
PROVIDER_ID = "accept-keyless"
PROVIDER_MODEL = "fixture-model"
OTHER_QUESTION_ID = "question-accept-other"
REVIEW_REPLY = "这一步的因果方向对，第二段还需要一次可判定的确认。"
TIMESTAMP = "2026-01-01T00:00:00+00:00"

RAW_PACK = {
    "hint": "先回想图 3。",
    "items": [
        {
            "kind": "true_false",
            "prompt": "图 3 中两个变量同时变化。",
            "options": [
                {"key": "true", "label": "正确", "isCorrect": False, "explanation": "先后关系。"},
                {"key": "false", "label": "错误", "isCorrect": True, "explanation": "不是同时。"},
            ],
            "noteTakeaway": "先后关系。",
        },
        {
            "kind": "single_choice",
            "prompt": "图 3 展示的因果方向是？",
            "options": [
                {"key": "A", "label": "甲导致乙", "isCorrect": True, "explanation": "箭头。"},
                {"key": "B", "label": "乙导致甲", "isCorrect": False, "explanation": "反向。"},
            ],
            "noteTakeaway": "甲到乙。",
        },
    ],
}


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _readable_unit(monkeypatch: pytest.MonkeyPatch) -> None:
    """The material excerpt is not what this file verifies (see the request tests)."""

    def fake_reading(document_id: str, unit_id: str, *, db_path):  # noqa: ANN001
        return {
            "documentId": document_id,
            "learningUnitId": unit_id,
            "contentRevisionId": "rev-1",
            "documentTitle": "实验报告",
            "unitTitle": "图 3",
            "status": "RESOLVED",
            "blocks": [{"id": "b1", "text": "图 3 展示因果链。", "sources": []}],
            "limitations": [],
        }

    monkeypatch.setattr(
        learning_context.document_reading, "read_learning_unit", fake_reading
    )


@pytest.fixture()
def db_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "index" / "zhifan.sqlite3"
    init_database(path)
    monkeypatch.setattr(database, "get_default_database_path", lambda: path)
    _seed_source(path)
    return path


def _seed_source(db_path: Path) -> None:
    with database.get_connection(db_path) as conn:
        conn.execute(
            "INSERT INTO documents (id, title, file_name, file_path, page_count,"
            " status, created_at, updated_at, current_content_revision_id)"
            " VALUES (?,?,?,?,1,'ready',?,?,?)",
            (DOCUMENT_ID, "实验报告", "report.md", "/tmp/report.md", TIMESTAMP, TIMESTAMP, "rev-1"),
        )
        conn.execute(
            "INSERT INTO learning_units (id, document_id, title, summary,"
            " key_points_json, difficulties_json, source_refs_json,"
            " content_revision_id, status, created_at, updated_at)"
            " VALUES (?,?,?,?,'[]','[]','[{\"chunkId\":\"chunk-accept\"}]',?, 'active',?,?)",
            (UNIT_ID, DOCUMENT_ID, "图 3", "摘要", "rev-1", TIMESTAMP, TIMESTAMP),
        )
        conn.execute(
            "INSERT INTO chunks (id, document_id, page_start, page_end, section,"
            " content, token_count, created_at) VALUES (?,?,1,1,'图 3',?,10,?)",
            ("chunk-accept", DOCUMENT_ID, "图 3 展示因果链", TIMESTAMP),
        )
        conn.execute(
            "INSERT INTO questions (id, learning_unit_id, type, interaction_mode,"
            " stem, answer, explanation, options_json, correct_answers_json,"
            " source_refs_json, difficulty, created_at)"
            " VALUES (?,?,?,?,?,?,?,?,?,'[]','L2',?)",
            (
                OTHER_QUESTION_ID,
                UNIT_ID,
                "single_choice",
                "single_choice",
                "换成丙和丁，因果方向是？",
                "甲导致乙",
                "按图 3 迁移。",
                json.dumps([{"key": "A", "text": "甲导致乙"}], ensure_ascii=False),
                json.dumps(["A"]),
                TIMESTAMP,
            ),
        )
        conn.commit()


def _provide(providers) -> None:
    """One persisted local provider: a run of it can authenticate keylessly.

    Idempotent, so a second composition over the same database reuses the row.
    """

    if any(config.id == PROVIDER_ID for config in providers.list()):
        return
    providers.create(
        ProviderDraft(
            id=PROVIDER_ID,
            name=PROVIDER_ID,
            kind="api_key",
            protocol="openai-compatible",
            base_url="http://127.0.0.1:9/v1",
            models=(ProviderModel(PROVIDER_MODEL, PROVIDER_MODEL, 512),),
            current_model_id=PROVIDER_MODEL,
            auth_mode="local_no_key",
        )
    )


def _configure(db_path: Path, *, tag: str = "review"):
    """One wired composition over the isolated database.

    ``FakeRuntime`` serves a single run, so a test that needs a second review
    wires a second composition; run ids carry ``tag`` so the two cannot collide on
    the same database.
    """

    runtime = FakeRuntime(
        mode="script",
        script=(text(REVIEW_REPLY),),
        outcome=RuntimeOutcome(
            finish_reason=FinishReason.COMPLETED, final_response=REVIEW_REPLY
        ),
    )
    counter = itertools.count(1)
    services = build_services(
        store=build_store(db_path),
        db_path=db_path,
        id_factory=lambda: f"run-{tag}-{next(counter)}",
    )
    services.providers._secret_dir = db_path.parent / "provider-secrets"
    services.runtimes.register(runtime)
    _provide(services.providers)
    wiring.configure(services)
    return services


@pytest.fixture()
def services(db_path: Path):
    configured = _configure(db_path, tag="primary")
    yield configured
    wiring.reset()


@pytest.fixture()
def api() -> TestClient:
    app = FastAPI()
    app.include_router(coach_reviews_api.router, prefix="/api")
    app.include_router(agent_api.router, prefix="/api")
    return TestClient(app)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _thread(db_path: Path, *, key: str = "accept-thread") -> dict:
    created = study_thread_service.create_thread(
        db_path=db_path,
        problem_statement="讲清图 3 的因果链",
        idempotency_key=key,
        source={"documentId": DOCUMENT_ID, "learningUnitId": UNIT_ID},
    )
    return created["bundle"]["thread"]


def _saved_answer(
    db_path: Path, monkeypatch: pytest.MonkeyPatch, thread: dict
) -> str:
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
    study_thread_service.submit_practice_pack_item(
        thread["id"],
        item_id,
        db_path=db_path,
        idempotency_key=f"submit-{item_id}",
        selected_key="true",
    )
    return item_id


def _recommendation(
    services,
    api: TestClient,
    thread: dict,
    item_id: str,
) -> tuple[dict, dict]:
    """Review the saved answer and read the recommendation back from the transcript."""

    response = api.post(
        "/api/agent/coach-reviews",
        json={
            "threadId": thread["id"],
            "threadRevision": thread["revision"],
            "submissionRef": {"kind": "practice_pack_item", "itemId": item_id},
        },
    )
    assert response.status_code == 202, response.text
    messages = api.get(
        f"/api/conversations/{thread['conversationId']}/messages"
    ).json()["messages"]
    assistant = [m for m in messages if m.get("recommendations")]
    assert assistant, "the completed review must publish a recommendation"
    return assistant[-1]["recommendations"][0], response.json()


def _accept(
    db_path: Path, thread: dict, recommendation: dict, *, expected: int | None = None
) -> dict:
    return recommendation_service.accept_recommendation(
        thread["id"],
        recommendation["recommendationId"],
        expected_thread_revision=(
            recommendation["threadRevision"] if expected is None else expected
        ),
        db_path=db_path,
    )


def _count(db_path: Path, sql: str, params: tuple = ()) -> int:
    with database.get_connection(db_path) as conn:
        return int(conn.execute(sql, params).fetchone()[0])


def _statuses(api: TestClient, conversation_id: str) -> list[dict]:
    messages = api.get(f"/api/conversations/{conversation_id}/messages").json()[
        "messages"
    ]
    return [
        item
        for message in messages
        for item in message.get("recommendations") or ()
    ]


# ---------------------------------------------------------------------------
# One acceptance, one challenge
# ---------------------------------------------------------------------------


def test_accept_opens_one_challenge_and_replays_the_receipt(
    db_path: Path, services, api: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    thread = _thread(db_path)
    item_id = _saved_answer(db_path, monkeypatch, thread)
    recommendation, _body = _recommendation(services, api, thread, item_id)
    assert recommendation["status"] == "available"
    assert recommendation["threadRevision"] == thread["revision"]

    first = _accept(db_path, thread, recommendation)
    assert first["status"] == "applied"
    assert first["target"]["kind"] == "challenge"
    assert first["target"]["challengeId"]
    assert first["target"]["promptId"]
    assert first["threadRevision"] == thread["revision"] + 1

    second = _accept(db_path, thread, recommendation)
    assert second["status"] == "already_applied"
    assert second["target"] == first["target"]
    assert second["threadRevision"] == first["threadRevision"]

    assert _count(db_path, "SELECT COUNT(*) FROM study_thread_challenges;") == 1
    # The challenge bound exactly the recommended question.
    with database.get_connection(db_path) as conn:
        row = conn.execute(
            "SELECT practice_question_id FROM study_thread_challenges;"
        ).fetchone()
    assert row["practice_question_id"] == OTHER_QUESTION_ID


@pytest.mark.parametrize("same_thread", [False, True])
def test_a_client_challenge_cannot_take_the_acceptance_namespace(
    db_path: Path, services, api: TestClient, monkeypatch: pytest.MonkeyPatch, same_thread: bool
) -> None:
    """An ordinary challenge is not an acceptance — and cannot wear its key.

    Before 0574 a client could start a challenge under
    ``coach-recommendation:<id>``. That row then shadowed the recommendation: the
    status projection reported it ``accepted``, while the real acceptance failed
    with IDEMPOTENCY_CONFLICT and stayed locked. The key is reserved now, so the
    collision cannot be written at all and the recommendation stays acceptable.
    """
    thread = _thread(db_path)
    item_id = _saved_answer(db_path, monkeypatch, thread)
    recommendation, _ = _recommendation(services, api, thread, item_id)
    other = thread if same_thread else _thread(db_path, key="unrelated-thread")

    with pytest.raises(StudyThreadError) as excinfo:
        challenge_service.start_challenge(
            other["id"],
            db_path=db_path,
            idempotency_key=recommendation_service.receipt_key(
                recommendation["recommendationId"]
            ),
            expected_thread_revision=other["revision"],
            mode="manual",
            prompt_body="这是普通出题命令。",
        )

    assert excinfo.value.code == "INVALID_IDEMPOTENCY_KEY"
    assert _count(db_path, "SELECT COUNT(*) FROM study_thread_challenges;") == 0
    refreshed, = _statuses(api, thread["conversationId"])
    assert refreshed["status"] == "available"

    accepted = _accept(db_path, thread, recommendation)
    assert accepted["status"] == "applied"
    assert _count(db_path, "SELECT COUNT(*) FROM study_thread_challenges;") == 1


def test_concurrent_accept_creates_exactly_one_challenge(
    db_path: Path, services, api: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    thread = _thread(db_path, key="accept-race")
    item_id = _saved_answer(db_path, monkeypatch, thread)
    recommendation, _body = _recommendation(services, api, thread, item_id)

    barrier = threading.Barrier(2)
    results: list[dict] = []
    errors: list[BaseException] = []

    def accept() -> None:
        barrier.wait()
        try:
            results.append(_accept(db_path, thread, recommendation))
        except BaseException as exc:  # noqa: BLE001 - reported below, not swallowed
            errors.append(exc)

    with ThreadPoolExecutor(max_workers=2) as pool:
        for _ in range(2):
            pool.submit(accept)

    assert errors == []
    assert sorted(result["status"] for result in results) == sorted(
        ["applied", "already_applied"]
    )
    challenge_ids = {result["target"]["challengeId"] for result in results}
    assert len(challenge_ids) == 1
    assert _count(db_path, "SELECT COUNT(*) FROM study_thread_challenges;") == 1


def test_the_slot_rule_is_decided_after_the_receipt_inside_the_owner_transaction(
    db_path: Path, services, api: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The deterministic version of the concurrent window.

    With an open challenge already in the slot, replaying the *same* command key
    returns ``already_applied`` (the receipt comes first), while a *different* key
    asking for a specific question is a conflict. That ordering is what the
    concurrent test above relies on; here it is asserted without threads.
    """

    thread = _thread(db_path, key="accept-slot-order")
    item_id = _saved_answer(db_path, monkeypatch, thread)
    recommendation, _body = _recommendation(services, api, thread, item_id)
    key = recommendation_service.receipt_key(recommendation["recommendationId"])

    applied = challenge_service.start_challenge(
        thread["id"],
        db_path=db_path,
        idempotency_key=key,
        expected_thread_revision=recommendation["threadRevision"],
        mode="manual",
        practice_question_id=OTHER_QUESTION_ID,
        allow_active_reuse=False,
        internal_receipt_key=True,
    )
    assert applied["status"] == "applied"

    replay = challenge_service.start_challenge(
        thread["id"],
        db_path=db_path,
        idempotency_key=key,
        expected_thread_revision=recommendation["threadRevision"],
        mode="manual",
        practice_question_id=OTHER_QUESTION_ID,
        allow_active_reuse=False,
        internal_receipt_key=True,
    )
    assert replay["status"] == "already_applied"
    assert replay["challenge"]["id"] == applied["challenge"]["id"]

    with pytest.raises(StudyThreadError) as conflict:
        challenge_service.start_challenge(
            thread["id"],
            db_path=db_path,
            idempotency_key="another-command-key",
            expected_thread_revision=applied["thread"]["revision"],
            mode="manual",
            practice_question_id=OTHER_QUESTION_ID,
            allow_active_reuse=False,
        )
    assert conflict.value.code == "REVISION_CONFLICT"
    assert conflict.value.details["reason"] == "active_challenge_conflict"


def test_an_unfinished_challenge_in_the_slot_is_a_conflict(
    db_path: Path, services, api: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    thread = _thread(db_path, key="accept-slot-busy")
    item_id = _saved_answer(db_path, monkeypatch, thread)
    # The learner already has an unfinished challenge in the slot when the review
    # is written, so the recommendation carries that revision and the slot is the
    # only thing standing in the way.
    other = study_thread_service.start_challenge(
        thread["id"],
        db_path=db_path,
        idempotency_key="manual-other-question",
        expected_thread_revision=thread["revision"],
        mode="manual",
        prompt_body="先做这道手写题：说明图 3 的因果方向。",
    )
    assert other["status"] == "applied"
    current = study_thread_service.get_thread_bundle(thread["id"], db_path=db_path)[
        "thread"
    ]
    recommendation, _body = _recommendation(services, api, current, item_id)

    with pytest.raises(StudyThreadError) as conflict:
        _accept(db_path, current, recommendation)
    assert conflict.value.code == "REVISION_CONFLICT"
    assert conflict.value.status == 409
    assert conflict.value.details["reason"] == "active_challenge_conflict"
    assert _count(db_path, "SELECT COUNT(*) FROM study_thread_challenges;") == 1


# ---------------------------------------------------------------------------
# Expiry and staleness
# ---------------------------------------------------------------------------


def test_a_moved_thread_expires_the_recommendation(
    db_path: Path, services, api: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    thread = _thread(db_path, key="accept-expired")
    item_id = _saved_answer(db_path, monkeypatch, thread)
    recommendation, _body = _recommendation(services, api, thread, item_id)
    study_thread_service.update_thread(
        thread["id"],
        db_path=db_path,
        idempotency_key="move-after-review",
        expected_thread_revision=recommendation["threadRevision"],
        next_action="先看第二段",
    )

    with pytest.raises(StudyThreadError) as expired:
        _accept(db_path, thread, recommendation)
    assert expired.value.code == "REVISION_CONFLICT"
    assert expired.value.details["reason"] == "recommendation_expired"
    assert _count(db_path, "SELECT COUNT(*) FROM study_thread_challenges;") == 0
    assert (
        _count(
            db_path,
            "SELECT COUNT(*) FROM study_thread_receipts WHERE command = ?;",
            ("accept_coach_recommendation",),
        )
        == 0
    )


def test_a_revision_the_recommendation_never_carried_is_stale(
    db_path: Path, services, api: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    thread = _thread(db_path, key="accept-stale-client")
    item_id = _saved_answer(db_path, monkeypatch, thread)
    recommendation, _body = _recommendation(services, api, thread, item_id)

    with pytest.raises(StudyThreadError) as stale:
        _accept(db_path, thread, recommendation, expected=recommendation["threadRevision"] + 1)
    assert stale.value.code == "REVISION_CONFLICT"
    assert stale.value.details["reason"] == "thread_revision_stale"
    assert _count(db_path, "SELECT COUNT(*) FROM study_thread_challenges;") == 0


def test_a_recommendation_from_another_thread_is_not_found(
    db_path: Path, services, api: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner = _thread(db_path, key="accept-owner")
    stranger = _thread(db_path, key="accept-stranger")
    item_id = _saved_answer(db_path, monkeypatch, owner)
    recommendation, _body = _recommendation(services, api, owner, item_id)

    with pytest.raises(StudyThreadError) as missing:
        recommendation_service.accept_recommendation(
            stranger["id"],
            recommendation["recommendationId"],
            expected_thread_revision=stranger["revision"],
            db_path=db_path,
        )
    assert missing.value.code == "RESOURCE_NOT_FOUND"
    assert missing.value.status == 404
    assert missing.value.details["reason"] == "recommendation_not_found"


# ---------------------------------------------------------------------------
# explain_step
# ---------------------------------------------------------------------------


def _explain_recommendation(
    db_path: Path, services, api: TestClient, monkeypatch: pytest.MonkeyPatch
) -> tuple[dict, dict]:
    thread = _thread(db_path, key="accept-explain")
    item_id = _saved_answer(db_path, monkeypatch, thread)
    with database.get_connection(db_path) as conn:
        answered = conn.execute(
            "SELECT question_id FROM answer_attempts ORDER BY rowid DESC LIMIT 1;"
        ).fetchone()["question_id"]
        conn.execute(
            "DELETE FROM questions WHERE learning_unit_id = ? AND id <> ?",
            (UNIT_ID, answered),
        )
        conn.commit()
    recommendation, _body = _recommendation(services, api, thread, item_id)
    return thread, recommendation


def test_explain_step_returns_only_a_prompt_and_is_idempotent(
    db_path: Path, services, api: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    thread, recommendation = _explain_recommendation(
        db_path, services, api, monkeypatch
    )
    assert recommendation["kind"] == "explain_step"

    first = _accept(db_path, thread, recommendation)
    assert first["status"] == "applied"
    assert first["target"]["kind"] == "explain_step"
    assert first["target"]["prompt"].strip()
    assert set(first["target"]) == {"kind", "prompt"}
    # No challenge, no thread revision change, no message sent.
    assert _count(db_path, "SELECT COUNT(*) FROM study_thread_challenges;") == 0
    assert first["threadRevision"] == recommendation["threadRevision"]

    second = _accept(db_path, thread, recommendation)
    assert second["status"] == "already_applied"
    assert second["target"] == first["target"]
    assert _count(db_path, "SELECT COUNT(*) FROM study_thread_challenges;") == 0


# ---------------------------------------------------------------------------
# Status projection
# ---------------------------------------------------------------------------


def test_status_is_a_projection_of_the_receipt_and_the_thread_revision(
    db_path: Path, services, api: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    thread = _thread(db_path, key="accept-status")
    item_id = _saved_answer(db_path, monkeypatch, thread)
    first, _body = _recommendation(services, api, thread, item_id)
    assert [item["status"] for item in _statuses(api, thread["conversationId"])] == [
        "available"
    ]

    accepted = _accept(db_path, thread, first)
    assert accepted["status"] == "applied"
    assert [item["status"] for item in _statuses(api, thread["conversationId"])] == [
        "accepted"
    ]

    # A later review at the new revision is available; accepting the first one's
    # revision has already moved the thread, so a *third* recommendation written
    # before any further change is the one that expires below.
    refreshed = study_thread_service.get_thread_bundle(thread["id"], db_path=db_path)[
        "thread"
    ]
    second, _body = _recommendation(
        _configure(db_path, tag="second"), api, refreshed, item_id
    )
    assert second["recommendationId"] != first["recommendationId"]
    statuses = _statuses(api, thread["conversationId"])
    assert [item["status"] for item in statuses] == ["accepted", "available"]


def test_the_accept_route_reports_the_frozen_reason_codes(
    db_path: Path, services, api: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    thread = _thread(db_path, key="accept-http")
    item_id = _saved_answer(db_path, monkeypatch, thread)
    recommendation, _body = _recommendation(services, api, thread, item_id)
    path = (
        f"/api/study-threads/{thread['id']}/coach-recommendations/"
        f"{recommendation['recommendationId']}/accept"
    )

    # Before any acceptance, a revision this recommendation never carried is the
    # client being out of date — not an expired suggestion.
    stale = api.post(
        path, json={"expectedThreadRevision": recommendation["threadRevision"] + 5}
    )
    assert stale.status_code == 409, stale.text
    detail = stale.json()["detail"]
    assert detail["code"] == "REVISION_CONFLICT"
    assert detail["reason"] == "thread_revision_stale"

    applied = api.post(
        path, json={"expectedThreadRevision": recommendation["threadRevision"]}
    )
    assert applied.status_code == 200, applied.text
    assert applied.json()["status"] == "applied"

    replayed = api.post(
        path, json={"expectedThreadRevision": recommendation["threadRevision"]}
    )
    assert replayed.status_code == 200, replayed.text
    assert replayed.json()["status"] == "already_applied"
    assert replayed.json()["target"] == applied.json()["target"]
    assert replayed.json()["threadRevision"] == applied.json()["threadRevision"]

    # The receipt is consulted before the version, so even a wrong version after
    # the fact replays the committed target instead of reporting a conflict.
    late = api.post(
        path, json={"expectedThreadRevision": recommendation["threadRevision"] + 5}
    )
    assert late.status_code == 200, late.text
    assert late.json()["status"] == "already_applied"
    assert late.json()["target"] == applied.json()["target"]

    missing = api.post(
        f"/api/study-threads/{thread['id']}/coach-recommendations/recommendation-unknown/accept",
        json={"expectedThreadRevision": recommendation["threadRevision"]},
    )
    assert missing.status_code == 404
    assert missing.json()["detail"]["reason"] == "recommendation_not_found"


# ---------------------------------------------------------------------------
# Explain delivery (#390): accepting is not sending
# ---------------------------------------------------------------------------


EXPLAIN_REPLY = "这一步之所以成立，是因为图 3 的箭头只画了一个方向。"


def _explain_run(api: TestClient, thread: dict, recommendation: dict):
    return api.post(
        f"/api/study-threads/{thread['id']}/coach-recommendations/"
        f"{recommendation['recommendationId']}/explain-run"
    )


def _fresh_composition(db_path: Path, *, tag: str):
    """A composition whose ``FakeRuntime`` has not served a run yet.

    ``FakeRuntime`` serves exactly one ``start``; the review already used the
    fixture's runtime, so the delivery needs its own.
    """

    return _configure(db_path, tag=tag)


def _answering_runtime() -> FakeRuntime:
    """A runtime that answers one run, for a test that may send twice."""

    return FakeRuntime(
        mode="script",
        script=(text(EXPLAIN_REPLY),),
        outcome=RuntimeOutcome(
            finish_reason=FinishReason.COMPLETED, final_response=EXPLAIN_REPLY
        ),
    )


def test_accepting_an_explain_recommendation_sends_nothing(
    db_path: Path, services, api: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The receipt is an acceptance, not a delivery: no run, no message."""

    thread, recommendation = _explain_recommendation(
        db_path, services, api, monkeypatch
    )
    before_runs = _count(db_path, "SELECT COUNT(*) FROM agent_runs;")
    before_messages = _count(db_path, "SELECT COUNT(*) FROM messages;")

    accepted = _accept(db_path, thread, recommendation)
    assert accepted["status"] == "applied"
    assert accepted["target"]["kind"] == "explain_step"

    (status,) = _statuses(api, thread["conversationId"])
    assert status["status"] == "accepted"
    assert status["explainRunId"] is None
    assert _count(db_path, "SELECT COUNT(*) FROM agent_runs;") == before_runs
    assert _count(db_path, "SELECT COUNT(*) FROM messages;") == before_messages


def test_explain_run_without_a_usable_model_refuses_and_stays_retryable(
    db_path: Path, services, api: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No model is a refusal before any write, so the same button can retry."""

    thread, recommendation = _explain_recommendation(
        db_path, services, api, monkeypatch
    )
    _accept(db_path, thread, recommendation)
    before_runs = _count(db_path, "SELECT COUNT(*) FROM agent_runs;")
    before_messages = _count(db_path, "SELECT COUNT(*) FROM messages;")
    services.providers.delete(PROVIDER_ID)

    response = _explain_run(api, thread, recommendation)
    assert response.status_code == 503, response.text
    detail = response.json()["detail"]
    assert detail["code"] == "MODEL_NOT_CONFIGURED"
    assert detail["reason"] == "no_profile"
    assert _count(db_path, "SELECT COUNT(*) FROM agent_runs;") == before_runs
    assert _count(db_path, "SELECT COUNT(*) FROM messages;") == before_messages

    (status,) = _statuses(api, thread["conversationId"])
    assert status["status"] == "accepted"
    assert status["explainRunId"] is None


def test_explain_run_while_the_coach_is_busy_is_a_conflict(
    db_path: Path, services, api: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A busy conversation is refused with the run that holds it, then retryable."""

    thread, recommendation = _explain_recommendation(
        db_path, services, api, monkeypatch
    )
    _accept(db_path, thread, recommendation)
    dispatch = _fresh_composition(db_path, tag="busy")
    hanging = FakeRuntime(mode="hang")
    dispatch.runtimes.register(hanging)
    blocked = dispatch.runs.create_run(
        conversation_id=str(thread["conversationId"]),
        user_input="上一问还没结束",
        runtime_kind="fake",
        config=dispatch.profiles.snapshot(PROVIDER_ID),
    )
    dispatch.runs.start_run(blocked.id, adapter=hanging)
    before_runs = _count(db_path, "SELECT COUNT(*) FROM agent_runs;")
    before_messages = _count(db_path, "SELECT COUNT(*) FROM messages;")

    response = _explain_run(api, thread, recommendation)
    assert response.status_code == 409, response.text
    detail = response.json()["detail"]
    assert detail["code"] == "CONVERSATION_BUSY"
    assert detail["runId"] == blocked.id
    assert _count(db_path, "SELECT COUNT(*) FROM agent_runs;") == before_runs
    assert _count(db_path, "SELECT COUNT(*) FROM messages;") == before_messages

    (status,) = _statuses(api, thread["conversationId"])
    assert status["status"] == "accepted"
    assert status["explainRunId"] is None

    dispatch.runs.cancel(blocked.id)
    dispatch.runtimes.register(
        FakeRuntime(
            mode="script",
            script=(text(EXPLAIN_REPLY),),
            outcome=RuntimeOutcome(
                finish_reason=FinishReason.COMPLETED, final_response=EXPLAIN_REPLY
            ),
        )
    )
    retried = _explain_run(api, thread, recommendation)
    assert retried.status_code == 200, retried.text
    assert retried.json()["status"] == "applied"


def test_explain_run_sends_once_and_replays_the_same_run(
    db_path: Path, services, api: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """One delivery, one run: the second call replays it instead of sending again."""

    thread, recommendation = _explain_recommendation(
        db_path, services, api, monkeypatch
    )
    accepted = _accept(db_path, thread, recommendation)
    _fresh_composition(db_path, tag="dispatch")
    before_runs = _count(db_path, "SELECT COUNT(*) FROM agent_runs;")
    before_messages = _count(db_path, "SELECT COUNT(*) FROM messages;")

    first = _explain_run(api, thread, recommendation)
    assert first.status_code == 200, first.text
    body = first.json()
    assert body["status"] == "applied"
    assert body["threadId"] == thread["id"]
    assert body["recommendationId"] == recommendation["recommendationId"]
    assert body["conversationId"] == thread["conversationId"]
    assert body["runId"]
    assert _count(db_path, "SELECT COUNT(*) FROM agent_runs;") == before_runs + 1
    # The prompt is sent as a real turn: one user message and its answer.
    assert _count(db_path, "SELECT COUNT(*) FROM messages;") == before_messages + 2
    # ... and it is the prompt the acceptance committed, not anything a client
    # could have typed: this endpoint takes no text at all.
    with database.get_connection(db_path) as conn:
        sent = conn.execute(
            "SELECT content FROM messages WHERE conversation_id = ? AND role = 'user'"
            " ORDER BY seq DESC LIMIT 1;",
            (thread["conversationId"],),
        ).fetchone()["content"]
    assert sent == accepted["target"]["prompt"]

    (status,) = _statuses(api, thread["conversationId"])
    assert status["status"] == "accepted"
    assert status["explainRunId"] == body["runId"]

    second = _explain_run(api, thread, recommendation)
    assert second.status_code == 200, second.text
    assert second.json()["status"] == "already_applied"
    assert second.json()["runId"] == body["runId"]
    assert _count(db_path, "SELECT COUNT(*) FROM agent_runs;") == before_runs + 1
    assert _count(db_path, "SELECT COUNT(*) FROM messages;") == before_messages + 2

    # The replay is decided before any model is asked for: a delivery that has
    # already gone out stays replayable even with the provider removed.
    services.providers.delete(PROVIDER_ID)
    third = _explain_run(api, thread, recommendation)
    assert third.status_code == 200, third.text
    assert third.json()["status"] == "already_applied"
    assert third.json()["runId"] == body["runId"]


def test_two_dispatches_that_both_missed_the_receipt_still_send_once(
    db_path: Path, services, api: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The receipt is read again inside the writer's transaction (#399).

    Both requests read "nothing sent yet" before either wrote its receipt, and the
    first run has finished by the time the second inserts — so the conversation's
    active-run rule cannot refuse it and a read that ran before the write cannot
    see the receipt. Only a check inside the insert's own transaction can.
    """

    thread, recommendation = _explain_recommendation(
        db_path, services, api, monkeypatch
    )
    _accept(db_path, thread, recommendation)
    dispatch = _fresh_composition(db_path, tag="race")
    before_runs = _count(db_path, "SELECT COUNT(*) FROM agent_runs;")
    before_messages = _count(db_path, "SELECT COUNT(*) FROM messages;")

    committed = recommendation_service.dispatched_explain_run
    reads = itertools.count()

    def both_replays_missed_the_receipt(conn, *, conversation_id, recommendation_id):
        # The two reads that decide the two replays happen before either send has
        # written its receipt; every later read is the committed one.
        if next(reads) < 2:
            return None
        return committed(
            conn,
            conversation_id=conversation_id,
            recommendation_id=recommendation_id,
        )

    monkeypatch.setattr(
        recommendation_service,
        "dispatched_explain_run",
        both_replays_missed_the_receipt,
    )

    dispatch.runtimes.register(_answering_runtime())
    first = coach_explain_dispatch.dispatch_explain(
        dispatch, thread["id"], recommendation["recommendationId"]
    )
    # The second send gets its own runtime: what it must not get is a second run.
    dispatch.runtimes.register(_answering_runtime())
    second = coach_explain_dispatch.dispatch_explain(
        dispatch, thread["id"], recommendation["recommendationId"]
    )

    assert _count(db_path, "SELECT COUNT(*) FROM agent_runs;") == before_runs + 1
    assert _count(db_path, "SELECT COUNT(*) FROM messages;") == before_messages + 2
    assert first["status"] == "applied"
    assert second["status"] == "already_applied"
    assert second["runId"] == first["runId"]

    (status,) = _statuses(api, thread["conversationId"])
    assert status["explainRunId"] == first["runId"]


def test_explain_run_before_acceptance_is_refused(
    db_path: Path, services, api: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Sending is the *second* step: an unaccepted recommendation has no prompt."""

    thread, recommendation = _explain_recommendation(
        db_path, services, api, monkeypatch
    )
    before_runs = _count(db_path, "SELECT COUNT(*) FROM agent_runs;")
    before_messages = _count(db_path, "SELECT COUNT(*) FROM messages;")

    response = _explain_run(api, thread, recommendation)
    assert response.status_code == 409, response.text
    detail = response.json()["detail"]
    assert detail["code"] == "REVISION_CONFLICT"
    assert detail["reason"] == "recommendation_not_accepted"
    assert _count(db_path, "SELECT COUNT(*) FROM agent_runs;") == before_runs
    assert _count(db_path, "SELECT COUNT(*) FROM messages;") == before_messages


def test_explain_run_on_a_practice_recommendation_is_refused(
    db_path: Path, services, api: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A practice recommendation is accepted into a challenge, never sent here."""

    thread = _thread(db_path, key="explain-practice")
    item_id = _saved_answer(db_path, monkeypatch, thread)
    recommendation, _body = _recommendation(services, api, thread, item_id)
    assert recommendation["kind"] == "practice_question"
    accepted = _accept(db_path, thread, recommendation)
    assert accepted["target"]["kind"] == "challenge"
    before_runs = _count(db_path, "SELECT COUNT(*) FROM agent_runs;")
    before_messages = _count(db_path, "SELECT COUNT(*) FROM messages;")

    response = _explain_run(api, thread, recommendation)
    assert response.status_code == 409, response.text
    detail = response.json()["detail"]
    assert detail["code"] == "REVISION_CONFLICT"
    assert detail["reason"] == "recommendation_not_explain"
    assert _count(db_path, "SELECT COUNT(*) FROM agent_runs;") == before_runs
    assert _count(db_path, "SELECT COUNT(*) FROM messages;") == before_messages
    # ``explainRunId`` is the explain branch's field only: a practice acceptance
    # still reports the receipt and nothing else.
    (status,) = _statuses(api, thread["conversationId"])
    assert status["status"] == "accepted"
    assert "explainRunId" not in status
