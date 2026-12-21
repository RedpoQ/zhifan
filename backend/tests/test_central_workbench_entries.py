"""#1073: every run entry agrees on the central workbench protocol.

Three entries start a run with the learner's learning context: the ordinary
conversation run, the coach review and the accepted explain-step dispatch. All
three validate and forward ``context.centralWorkbench`` through the same protocol
owner (``agent_context_request.central_workbench``): at ``attemptCount == 0`` the
practice item's stem and options are stripped before the run is recorded, and a
protected answer field is refused with ``422 VALIDATION_FAILED`` before anything
is written.

Nothing here calls a model: the runtime is the deterministic ``FakeRuntime``.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import agent as agent_api, coach_reviews as coach_reviews_api
from app.services import (
    study_thread_coach_recommendation as recommendation_service,
    study_thread_service,
)
from app.services.agent import learning_context, wiring
from app.services.agent.fake_runtime import FakeRuntime, text
from app.services.agent.provider_service import ProviderDraft, ProviderModel
from app.services.agent.runtime_adapter import FinishReason, RuntimeOutcome
from app.services.agent.wiring import build_services
from app.services.agent_store_sqlite import build_store
from app.storage import database, init_database

DOCUMENT_ID = "doc-cw"
UNIT_ID = "doc-cw-unit-001"
PROVIDER_ID = "cw-keyless"
PROVIDER_MODEL = "fixture-model"
OTHER_QUESTION_ID = "question-cw-other"
REVIEW_REPLY = "这一步的因果方向对，还需要一次可判定的确认。"
EXPLAIN_REPLY = "这一步成立，是因为图 3 的箭头只画了一个方向。"
TIMESTAMP = "2026-01-01T00:00:00+00:00"
STEM = "二叉树中某个结点的左右子结点互换后，得到的仍是同一棵二叉树。"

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
    """The material excerpt is not what this file verifies."""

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
            " VALUES (?,?,?,?,'[]','[]','[{\"chunkId\":\"chunk-cw\"}]',?, 'active',?,?)",
            (UNIT_ID, DOCUMENT_ID, "图 3", "摘要", "rev-1", TIMESTAMP, TIMESTAMP),
        )
        conn.execute(
            "INSERT INTO chunks (id, document_id, page_start, page_end, section,"
            " content, token_count, created_at) VALUES (?,?,1,1,'图 3',?,10,?)",
            ("chunk-cw", DOCUMENT_ID, "图 3 展示因果链", TIMESTAMP),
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


def _configure(db_path: Path, *, tag: str = "primary"):
    """One wired composition whose FakeRuntime answers a single run."""

    runtime = FakeRuntime(
        mode="script",
        script=(text(REVIEW_REPLY), text(EXPLAIN_REPLY)),
        outcome=RuntimeOutcome(
            finish_reason=FinishReason.COMPLETED, final_response=REVIEW_REPLY
        ),
    )
    counter = iter(range(1, 10_000))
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


def _thread(db_path: Path, *, key: str) -> dict:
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


def _practice_context(
    thread_id: str, *, attempt_count: int = 0, extra: dict | None = None
) -> dict[str, object]:
    item: dict[str, object] = {
        "itemId": "pack-item-1",
        "kind": "true_false",
        "prompt": STEM,
        "visibleOptions": [
            {"key": "true", "label": "正确"},
            {"key": "false", "label": "错误"},
        ],
        "attemptCount": attempt_count,
        "hintViewed": False,
    }
    if extra:
        item.update(extra)
    return {
        "centralWorkbench": {
            "threadId": thread_id,
            "tab": "challenge",
            "artifact": None,
            "practiceItem": item,
        }
    }


def _run_stamp(api: TestClient, thread: dict) -> dict:
    response = api.get(
        "/api/agent/learning-context", params={"studyThreadId": thread["id"]}
    )
    assert response.status_code == 200, response.text
    return {"studyThreadId": thread["id"], **response.json()["stamp"]}


def _explain_recommendation(
    db_path: Path, services, api: TestClient, monkeypatch: pytest.MonkeyPatch
) -> tuple[dict, dict]:
    thread = _thread(db_path, key="cw-explain")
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
    return thread, assistant[-1]["recommendations"][0]


def _accept(db_path: Path, thread: dict, recommendation: dict) -> dict:
    return recommendation_service.accept_recommendation(
        thread["id"],
        recommendation["recommendationId"],
        expected_thread_revision=recommendation["threadRevision"],
        db_path=db_path,
    )


def _explain_path(thread: dict, recommendation: dict) -> str:
    return (
        f"/api/study-threads/{thread['id']}/coach-recommendations/"
        f"{recommendation['recommendationId']}/explain-run"
    )


def _count(db_path: Path, sql: str) -> int:
    with database.get_connection(db_path) as conn:
        return int(conn.execute(sql).fetchone()[0])


# ---------------------------------------------------------------------------
# attemptCount == 0: stem and options are stripped, identifiers survive
# ---------------------------------------------------------------------------


def test_ordinary_run_strips_practice_stem_at_zero_attempts(
    db_path: Path, services, api: TestClient
) -> None:
    thread = _thread(db_path, key="cw-run-strip")
    context = {**_run_stamp(api, thread), **_practice_context(thread["id"])}

    response = api.post(
        "/api/agent/runs", json={"input": "当前这一步怎么讲？", "context": context}
    )

    assert response.status_code == 202, response.text
    record = services.runs.get_run(response.json()["runId"])
    assert record is not None
    central = record.context["centralWorkbench"]
    assert central["threadId"] == thread["id"]
    assert central["practiceItem"]["itemId"] == "pack-item-1"
    assert central["practiceItem"]["prompt"] is None
    assert central["practiceItem"]["visibleOptions"] == []


def test_coach_review_strips_practice_stem_at_zero_attempts(
    db_path: Path,
    services,
    api: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    thread = _thread(db_path, key="cw-review-strip")
    item_id = _saved_answer(db_path, monkeypatch, thread)

    response = api.post(
        "/api/agent/coach-reviews",
        json={
            "threadId": thread["id"],
            "threadRevision": thread["revision"],
            "submissionRef": {"kind": "practice_pack_item", "itemId": item_id},
            "context": _practice_context(thread["id"]),
        },
    )

    assert response.status_code == 202, response.text
    record = services.runs.get_run(response.json()["runId"])
    assert record is not None
    central = record.context["centralWorkbench"]
    assert central["threadId"] == thread["id"]
    assert central["practiceItem"]["itemId"] == "pack-item-1"
    assert central["practiceItem"]["prompt"] is None
    assert central["practiceItem"]["visibleOptions"] == []
    assert record.context["coachReview"]["threadId"] == thread["id"]


def test_explain_run_strips_practice_stem_at_zero_attempts(
    db_path: Path,
    services,
    api: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    thread, recommendation = _explain_recommendation(
        db_path, services, api, monkeypatch
    )
    assert recommendation["kind"] == "explain_step"
    _accept(db_path, thread, recommendation)
    dispatch = _configure(db_path, tag="cw-explain-strip")

    response = api.post(
        _explain_path(thread, recommendation),
        json={"context": _practice_context(thread["id"])},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "applied"
    record = dispatch.runs.get_run(body["runId"])
    assert record is not None
    central = record.context["centralWorkbench"]
    assert central["threadId"] == thread["id"]
    assert central["practiceItem"]["itemId"] == "pack-item-1"
    assert central["practiceItem"]["prompt"] is None
    assert central["practiceItem"]["visibleOptions"] == []


# ---------------------------------------------------------------------------
# Protected answer fields: 422 VALIDATION_FAILED before anything is written
# ---------------------------------------------------------------------------


def test_ordinary_run_rejects_protected_practice_fields(
    db_path: Path, services, api: TestClient
) -> None:
    thread = _thread(db_path, key="cw-run-protected")
    before_runs = _count(db_path, "SELECT COUNT(*) FROM agent_runs;")
    before_messages = _count(db_path, "SELECT COUNT(*) FROM messages;")
    context = {
        **_run_stamp(api, thread),
        **_practice_context(thread["id"], extra={"expectedAnswer": "错误"}),
    }

    response = api.post(
        "/api/agent/runs", json={"input": "当前这一步怎么讲？", "context": context}
    )

    assert response.status_code == 422, response.text
    detail = response.json()["detail"]
    assert detail["code"] == "VALIDATION_FAILED"
    assert detail["details"]["invalidFields"] == ["practiceItem.expectedAnswer"]
    assert _count(db_path, "SELECT COUNT(*) FROM agent_runs;") == before_runs
    assert _count(db_path, "SELECT COUNT(*) FROM messages;") == before_messages


def test_coach_review_rejects_protected_practice_fields_before_writing(
    db_path: Path,
    services,
    api: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    thread = _thread(db_path, key="cw-review-protected")
    item_id = _saved_answer(db_path, monkeypatch, thread)
    before_runs = _count(db_path, "SELECT COUNT(*) FROM agent_runs;")
    before_messages = _count(db_path, "SELECT COUNT(*) FROM messages;")

    response = api.post(
        "/api/agent/coach-reviews",
        json={
            "threadId": thread["id"],
            "threadRevision": thread["revision"],
            "submissionRef": {"kind": "practice_pack_item", "itemId": item_id},
            "context": _practice_context(
                thread["id"], extra={"expectedAnswer": "错误"}
            ),
        },
    )

    assert response.status_code == 422, response.text
    detail = response.json()["detail"]
    assert detail["code"] == "VALIDATION_FAILED"
    assert detail["details"]["invalidFields"] == ["practiceItem.expectedAnswer"]
    assert _count(db_path, "SELECT COUNT(*) FROM agent_runs;") == before_runs
    assert _count(db_path, "SELECT COUNT(*) FROM messages;") == before_messages


def test_explain_run_rejects_protected_practice_fields_before_writing(
    db_path: Path,
    services,
    api: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    thread, recommendation = _explain_recommendation(
        db_path, services, api, monkeypatch
    )
    _accept(db_path, thread, recommendation)
    dispatch = _configure(db_path, tag="cw-explain-protected")
    before_runs = _count(db_path, "SELECT COUNT(*) FROM agent_runs;")
    before_messages = _count(db_path, "SELECT COUNT(*) FROM messages;")

    response = api.post(
        _explain_path(thread, recommendation),
        json={
            "context": _practice_context(
                thread["id"], extra={"expectedAnswer": "错误"}
            )
        },
    )

    assert response.status_code == 422, response.text
    detail = response.json()["detail"]
    assert detail["code"] == "VALIDATION_FAILED"
    assert detail["details"]["invalidFields"] == ["practiceItem.expectedAnswer"]
    assert _count(db_path, "SELECT COUNT(*) FROM agent_runs;") == before_runs
    assert _count(db_path, "SELECT COUNT(*) FROM messages;") == before_messages

    # The refusal wrote nothing, so the same accepted recommendation stays
    # sendable: the next call without the bad workbench delivers the run.
    retried = api.post(_explain_path(thread, recommendation))
    assert retried.status_code == 200, retried.text
    assert retried.json()["status"] == "applied"


def test_coach_review_rejects_foreign_thread_workbench(
    db_path: Path,
    services,
    api: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    thread = _thread(db_path, key="cw-review-foreign")
    item_id = _saved_answer(db_path, monkeypatch, thread)

    response = api.post(
        "/api/agent/coach-reviews",
        json={
            "threadId": thread["id"],
            "threadRevision": thread["revision"],
            "submissionRef": {"kind": "practice_pack_item", "itemId": item_id},
            "context": _practice_context("thread-someone-else"),
        },
    )

    assert response.status_code == 422, response.text
    assert response.json()["detail"]["code"] == "VALIDATION_FAILED"
