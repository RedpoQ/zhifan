"""#1228: resumable explainer generation sessions.

The seam under test is the HTTP contract plus the durable session row, never an
in-process registry: every guarantee here has to survive a backend restart, so a
test that only proves "the other thread waited" would not be the guarantee the
issue asks for.

Covered acceptance criteria:

* an identical request while one is running joins it instead of calling the model
  a second time (0 duplicate calls);
* a cancel or a failure leaves the previous artifact readable and unchanged
  (same rows, byte for byte);
* after a restart an unfinished session is ``interrupted`` and the next request
  publishes normally, once;
* a completed session names the artifact revision it published, and the legacy
  synchronous route keeps its envelope unchanged;
* the model budget and timeout are still the registered ``explainer`` row.
"""

from __future__ import annotations

import json
import time
from pathlib import Path

import pytest

from app.services import (
    explainer_session_service as sessions,
    explainer_slots as slots,
    model_access,
    model_budget,
)
from app.storage import database, init_database

DOC_ID = "doc-session"
UNIT_ID = "doc-session-rev1-lu-0001"
UNIT_TITLE = "二分查找的边界"

RESPONSE = {
    "title": UNIT_TITLE,
    "summaryMarkdown": "## 二分查找的边界\n\n取中点比较，按结果缩小范围。",
    "complexity": "interactive",
    "steps": [
        {"label": "取中点", "text": "计算区间中点。", "page": 3},
        {"label": "比较", "text": "目标与中点比较。", "page": 3},
    ],
}

DEGRADED_RESPONSE = {
    **RESPONSE,
    "summaryMarkdown": "## 二分查找的边界\n\n退化候选的正文，不该覆盖可用版本。",
    "demo": {"shape": "mechanism", "nodes": [], "edges": []},
}

SECOND_RESPONSE = {
    **RESPONSE,
    "summaryMarkdown": "## 二分查找的边界\n\n第二次生成的讲解正文。",
    "steps": [{"label": "再取中点", "text": "第二次调用。", "page": 3}],
}


class FakeModel:
    """Scripted model with an optional per-call latency the test can hold open."""

    def __init__(self, responses: list[object], latency: float = 0.0) -> None:
        self.responses = list(responses)
        self.latency = latency
        self.calls: list[str] = []

    def answer_with_context(self, *, question: str, context: str, **kwargs) -> str:
        self.calls.append(question)
        if self.latency:
            time.sleep(self.latency)
        response = self.responses.pop(0) if self.responses else self.responses[-1]
        if isinstance(response, BaseException):
            raise response
        assert kwargs["budget"] is model_budget.EXPLAINER, "the budget is the registry row"
        return json.dumps(response, ensure_ascii=False)


def _stub_model(
    monkeypatch: pytest.MonkeyPatch, responses: list[object], *, latency: float = 0.0
) -> FakeModel:
    model = FakeModel(responses, latency=latency)
    monkeypatch.setattr(model_access, "require_client", lambda **_kwargs: (model, "fake"))
    return model


@pytest.fixture()
def db_path(tmp_path: Path) -> Path:
    path = tmp_path / "data" / "index" / "zhifan.sqlite3"
    init_database(path)
    with database.connection(path) as conn:
        conn.execute(
            "INSERT INTO documents (id, title, file_name, file_path, page_count,"
            " status, created_at, updated_at, current_content_revision_id)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (DOC_ID, "资料", "资料.md", "/tmp/资料.md", 5, "ready", "t", "t", "rev1"),
        )
        conn.execute(
            "INSERT INTO learning_units (id, document_id, title, summary,"
            " key_points_json, difficulties_json, source_refs_json,"
            " content_revision_id, status, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                UNIT_ID,
                DOC_ID,
                UNIT_TITLE,
                "在有序数组里反复取中点并缩小范围。",
                json.dumps(["取中点比较"], ensure_ascii=False),
                json.dumps([], ensure_ascii=False),
                json.dumps(
                    [{"page": 3, "excerpt": "取中点", "chunkId": "chunk-1"}],
                    ensure_ascii=False,
                ),
                "rev1",
                "active",
                "t",
                "t",
            ),
        )
        conn.execute(
            "INSERT INTO chunks (id, document_id, page_start, page_end, section,"
            " content, token_count, created_at) VALUES (?, ?, 3, 3, ?, ?, 20, 't')",
            ("chunk-1", DOC_ID, UNIT_TITLE, "比较中点后缩小到左半或右半。"),
        )
    return path


@pytest.fixture()
def api(db_path: Path, monkeypatch: pytest.MonkeyPatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from app.api.router import api_router
    from app.main import model_unavailable_handler
    from app.storage import database as storage_database

    monkeypatch.setattr(
        storage_database, "get_default_data_dir", lambda: db_path.parent.parent
    )
    monkeypatch.setattr(storage_database, "get_default_database_path", lambda: db_path)
    app = FastAPI()
    app.include_router(api_router)
    app.add_exception_handler(model_access.ModelUnavailable, model_unavailable_handler)
    return TestClient(app)


def _sessions(db_path: Path) -> list[dict]:
    with database.readonly_connection(db_path) as conn:
        return [
            dict(row)
            for row in conn.execute(
                "SELECT * FROM explainer_generation_sessions ORDER BY created_at, id"
            ).fetchall()
        ]


def _artifact_copies(db_path: Path) -> list[tuple]:
    with database.readonly_connection(db_path) as conn:
        return [
            tuple(row)
            for row in conn.execute(
                "SELECT id, revision, document_json, sources_json FROM artifacts"
                " ORDER BY id"
            ).fetchall()
        ]


def _drain_in_flight(*, timeout: float = 30.0) -> None:
    """Block until every attempt this process started has exited.

    The slot count is process-wide by design - it bounds the desktop's live model
    calls, not one test's - so a test that lowers the bound observes the drain
    instead of sleeping and hoping.
    """
    deadline = time.monotonic() + timeout
    while sessions.in_flight_count() and time.monotonic() < deadline:
        time.sleep(0.01)


@pytest.fixture(autouse=True)
def _clean_in_flight() -> None:
    _drain_in_flight()
    yield
    _drain_in_flight()


def _wait_calls(model: FakeModel, count: int, *, timeout: float = 10.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if len(model.calls) >= count:
            return
        time.sleep(0.01)
    raise AssertionError(f"expected {count} model call(s), saw {len(model.calls)}")


def _wait_settled(api, session_id: str, *, timeout: float = 10.0) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        body = api.get(f"/api/artifacts/explainers/sessions/{session_id}").json()
        if body["state"] != "running":
            return body
        time.sleep(0.01)
    raise AssertionError("session did not settle before the deadline")


def _claim_orphan(db_path: Path) -> str:
    """A running row nobody in this process will settle (what a killed process leaves)."""
    with database.connection(db_path) as conn:
        claimed = sessions.claim(
            learning_unit_id=UNIT_ID,
            study_thread_id=None,
            force_interactive=False,
            regenerate=False,
            db_path=db_path,
            conn=conn,
        )
    assert claimed.owned and claimed.session is not None
    return str(claimed.session["id"])


def test_start_answers_running_before_the_model_answers(
    api, monkeypatch: pytest.MonkeyPatch
) -> None:
    model = _stub_model(monkeypatch, [RESPONSE], latency=0.3)

    started = api.post(
        "/api/artifacts/explainers/sessions", json={"learningUnitId": UNIT_ID}
    )

    assert started.status_code == 200, started.text
    body = started.json()
    assert body["state"] == "running"
    assert body["sessionId"]
    assert body["artifactRevision"] is None
    assert model.calls == [], "the start answer must not wait for the model"

    settled = _wait_settled(api, body["sessionId"])
    assert settled["state"] == "completed"
    assert settled["artifactRevision"] == 1
    assert settled["errorCode"] is None
    assert len(model.calls) == 1


def test_completed_session_names_the_published_artifact(
    api, db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _stub_model(monkeypatch, [RESPONSE])

    started = api.post(
        "/api/artifacts/explainers/sessions", json={"learningUnitId": UNIT_ID}
    ).json()
    settled = _wait_settled(api, started["sessionId"])

    read = api.get("/api/artifacts/explainers", params={"learningUnitId": UNIT_ID})
    assert read.status_code == 200, read.text
    assert read.json()["artifact"]["artifactId"] == settled["artifactId"]
    assert read.json()["artifact"]["revision"] == settled["artifactRevision"]
    assert [row["state"] for row in _sessions(db_path)] == ["completed"]


def test_an_identical_start_joins_the_running_session(
    api, db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    model = _stub_model(monkeypatch, [RESPONSE], latency=0.3)

    first = api.post(
        "/api/artifacts/explainers/sessions", json={"learningUnitId": UNIT_ID}
    ).json()
    second = api.post(
        "/api/artifacts/explainers/sessions", json={"learningUnitId": UNIT_ID}
    ).json()

    assert first["sessionId"] == second["sessionId"]
    assert second["state"] == "running"

    settled = _wait_settled(api, first["sessionId"])
    assert settled["state"] == "completed"
    assert len(model.calls) == 1, "two identical requests must cost one model call"
    assert [row["state"] for row in _sessions(db_path)] == ["completed"]


def test_a_regenerate_is_not_swallowed_by_a_running_plain_request(
    api, db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    model = _stub_model(monkeypatch, [RESPONSE, SECOND_RESPONSE], latency=0.2)

    plain = api.post(
        "/api/artifacts/explainers/sessions", json={"learningUnitId": UNIT_ID}
    ).json()
    regenerated = api.post(
        "/api/artifacts/explainers/sessions",
        json={"learningUnitId": UNIT_ID, "regenerate": True},
    ).json()

    assert regenerated["sessionId"] != plain["sessionId"]
    settled = _wait_settled(api, regenerated["sessionId"])
    assert settled["state"] == "completed"
    assert len(model.calls) == 2


def test_the_legacy_sync_route_keeps_its_envelope(
    api, db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    model = _stub_model(monkeypatch, [RESPONSE])

    created = api.post("/api/artifacts/explainers", json={"learningUnitId": UNIT_ID})
    assert created.status_code == 200, created.text
    body = created.json()
    assert set(body) == {
        "status",
        "complexity",
        "provenance",
        "materialScope",
        "demoShape",
        "demoFamily",
        "demoFallbackReason",
        "artifact",
    }
    assert body["status"] == "generated"
    assert len(model.calls) == 1

    replay = api.post("/api/artifacts/explainers", json={"learningUnitId": UNIT_ID})
    assert replay.status_code == 200
    assert replay.json()["status"] == "cache_hit"
    assert len(model.calls) == 1

    # The legacy route stays 0-write: it is what the #1225 explainer baseline
    # measures, where a no-model and a cache-hit request must record zero
    # statements. Durable session rows belong to the session routes.
    assert _sessions(db_path) == []
    assert [row[0] for row in _artifact_copies(db_path)] == [
        body["artifact"]["artifactId"]
    ]


def test_a_failed_session_keeps_the_previous_artifact_readable(
    api, db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _stub_model(monkeypatch, [RESPONSE])
    first = api.post(
        "/api/artifacts/explainers/sessions", json={"learningUnitId": UNIT_ID}
    ).json()
    published = _wait_settled(api, first["sessionId"])
    before = _artifact_copies(db_path)

    _stub_model(monkeypatch, [RuntimeError("provider exploded")])
    retried = api.post(
        "/api/artifacts/explainers/sessions",
        json={"learningUnitId": UNIT_ID, "regenerate": True},
    ).json()
    settled = _wait_settled(api, retried["sessionId"])

    assert settled["state"] == "failed"
    assert settled["errorCode"]
    assert settled["errorMessage"]
    assert settled["artifactRevision"] is None
    assert _artifact_copies(db_path) == before, "a failure must not touch the artifact"

    still_readable = api.get(
        "/api/artifacts/explainers", params={"learningUnitId": UNIT_ID}
    )
    assert still_readable.status_code == 200
    assert still_readable.json()["artifact"]["revision"] == published["artifactRevision"]


def test_a_legacy_sync_failure_reports_the_model_error_and_writes_nothing(
    api, db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def _refuse(**_kwargs) -> None:
        raise model_access.ModelUnavailable("no_profile")

    monkeypatch.setattr(model_access, "require_client", _refuse)

    response = api.post("/api/artifacts/explainers", json={"learningUnitId": UNIT_ID})

    assert response.status_code == 503, response.text
    assert response.json()["detail"]["code"] == "MODEL_NOT_CONFIGURED"
    assert _sessions(db_path) == [], "the legacy route records no session row"
    assert _artifact_copies(db_path) == [], "and no fabricated placeholder (#391)"


def test_cancel_keeps_the_old_artifact_and_settles_the_session(
    api, db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _stub_model(monkeypatch, [RESPONSE])
    seeded = api.post(
        "/api/artifacts/explainers/sessions", json={"learningUnitId": UNIT_ID}
    ).json()
    _wait_settled(api, seeded["sessionId"])
    before = _artifact_copies(db_path)

    model = _stub_model(monkeypatch, [SECOND_RESPONSE], latency=0.5)
    started = api.post(
        "/api/artifacts/explainers/sessions",
        json={"learningUnitId": UNIT_ID, "regenerate": True},
    ).json()

    _wait_calls(model, 1)
    cancelled = api.post(
        f"/api/artifacts/explainers/sessions/{started['sessionId']}/cancel"
    )
    assert cancelled.status_code == 200, cancelled.text
    assert cancelled.json()["state"] == "cancelled"
    assert cancelled.json()["errorCode"] == "RUN_CANCELLED"

    settled = _wait_settled(api, started["sessionId"])
    assert settled["state"] == "cancelled"
    assert _artifact_copies(db_path) == before, "a cancel must not publish a revision"
    assert len(model.calls) == 1, "the cancel stopped this attempt, not a new one"


def _start(api, **payload):
    return api.post("/api/artifacts/explainers/sessions", json=payload)


def test_a_replayed_idempotency_key_reuses_the_result_instead_of_paying_again(
    api, db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A lost response packet is the case in-flight dedup cannot cover.

    The generation succeeded, the caller never saw the answer, so it retries with
    the same key. The row already decided this request; the replay reads that
    decision and calls the model zero times more.
    """
    model = _stub_model(monkeypatch, [RESPONSE])

    first = _start(api, learningUnitId=UNIT_ID, idempotencyKey="ask-1").json()
    settled = _wait_settled(api, first["sessionId"])
    assert len(model.calls) == 1

    replay = _start(api, learningUnitId=UNIT_ID, idempotencyKey="ask-1").json()

    assert replay["sessionId"] == first["sessionId"]
    assert replay["state"] == "completed"
    assert replay["artifactRevision"] == settled["artifactRevision"]
    assert len(model.calls) == 1, "the replay must not pay for a second call"
    assert len(_sessions(db_path)) == 1, "and must not open a second row"


def test_the_same_key_with_other_parameters_conflicts_instead_of_substituting(
    api, db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A key names one request; asking something else under it is a caller bug.

    Answering with the first request's revision would hand the learner an
    explanation for a chapter they did not ask about, so it is refused.
    """
    _stub_model(monkeypatch, [RESPONSE])
    first = _start(api, learningUnitId=UNIT_ID, idempotencyKey="ask-2").json()
    _wait_settled(api, first["sessionId"])

    conflict = _start(
        api,
        learningUnitId=UNIT_ID,
        forceInteractive=True,
        idempotencyKey="ask-2",
    )

    assert conflict.status_code == 409
    assert conflict.json()["detail"]["code"] == "IDEMPOTENCY_CONFLICT"
    assert [row["state"] for row in _sessions(db_path)] == ["completed"]


def test_replaying_a_failed_key_returns_the_failure_and_a_new_key_runs_again(
    api, db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A key whose attempt already failed is not a way to retry.

    The replay answers with the stored outcome, so a client that retries "the same
    request" after the backend said *failed* would keep reading that failure for
    ever. Retrying a decided attempt is a new attempt, and this pins both halves:
    the same key replays the failure and calls the model zero more times, a new key
    generates again.
    """
    def _fail(**_kwargs) -> None:
        raise model_access.ModelUnavailable("no_profile")

    monkeypatch.setattr(model_access, "require_client", _fail)
    failed = _start(api, learningUnitId=UNIT_ID, idempotencyKey="retry-1").json()
    _wait_settled(api, failed["sessionId"])

    replay = _start(api, learningUnitId=UNIT_ID, idempotencyKey="retry-1").json()
    assert replay["sessionId"] == failed["sessionId"]
    assert replay["state"] == "failed"
    assert replay["errorCode"] == "MODEL_NOT_CONFIGURED"

    model = _stub_model(monkeypatch, [RESPONSE])
    fresh = _start(api, learningUnitId=UNIT_ID, idempotencyKey="retry-2").json()
    assert fresh["sessionId"] != failed["sessionId"]
    settled = _wait_settled(api, fresh["sessionId"])
    assert settled["state"] == "completed"
    assert len(model.calls) == 1
    assert [row["state"] for row in _sessions(db_path)] == ["failed", "completed"]


def test_a_second_key_for_the_same_chapter_still_shares_the_running_attempt(
    api, db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Different keys, same work: the request key still merges them."""
    model = _stub_model(monkeypatch, [RESPONSE], latency=0.3)

    first = _start(api, learningUnitId=UNIT_ID, idempotencyKey="a").json()
    second = _start(api, learningUnitId=UNIT_ID, idempotencyKey="b").json()

    assert second["sessionId"] == first["sessionId"]
    assert _wait_settled(api, first["sessionId"])["state"] == "completed"
    assert len(model.calls) == 1
    assert len(_sessions(db_path)) == 1


def test_a_degraded_candidate_never_replaces_a_usable_explanation(
    api, db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The content rule survives the session path.

    ``degraded_kept`` is the explainer owner's decision: a model answer that fell
    back to a step list must not overwrite a version that renders. The session path
    writes a durable row around that decision, so the rule has to hold *and* the
    attempt still has to reach a terminal state naming the version the learner keeps
    reading - otherwise the panel waits on a generation whose result was decided.
    """
    _stub_model(monkeypatch, [RESPONSE])
    seeded = api.post(
        "/api/artifacts/explainers/sessions", json={"learningUnitId": UNIT_ID}
    ).json()
    settled_seed = _wait_settled(api, seeded["sessionId"])
    before = _artifact_copies(db_path)
    assert settled_seed["state"] == "completed"

    _stub_model(monkeypatch, [DEGRADED_RESPONSE])
    started = api.post(
        "/api/artifacts/explainers/sessions",
        json={"learningUnitId": UNIT_ID, "regenerate": True},
    ).json()
    settled = _wait_settled(api, started["sessionId"])

    assert settled["state"] == "completed"
    assert settled["artifactRevision"] == settled_seed["artifactRevision"]
    assert _artifact_copies(db_path) == before, "the usable version stays byte-identical"
    read = api.get("/api/artifacts/explainers", params={"learningUnitId": UNIT_ID})
    assert "退化候选的正文" not in read.text
    assert "取中点比较" in read.text


def test_a_settle_refused_inside_the_publish_rolls_the_revision_back(
    api, db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The publish and the completion share one transaction.

    If a cancel won the race, the settle hook returns ``False`` *inside* that
    transaction and the revision is rolled back: there is no window in which a
    published revision sits beside a ``cancelled`` row - the state a learner was
    told could not happen.
    """
    _stub_model(monkeypatch, [RESPONSE])
    monkeypatch.setattr(
        sessions,
        "_settle_completed_in_transaction",
        lambda conn, *, session_id, view: False,
    )

    started = api.post(
        "/api/artifacts/explainers/sessions", json={"learningUnitId": UNIT_ID}
    ).json()
    settled = _wait_settled(api, started["sessionId"])

    assert settled["state"] == "cancelled"
    assert settled["artifactRevision"] is None
    assert _artifact_copies(db_path) == [], "the refused publish left no row behind"
    assert [row["state"] for row in _sessions(db_path)] == ["cancelled"]
    read = api.get("/api/artifacts/explainers", params={"learningUnitId": UNIT_ID})
    assert read.status_code == 404, "nothing published, so nothing to read"


def test_a_cancel_landing_after_the_commit_changes_nothing(
    api, db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A committed revision stands: cancelling after it cannot rewrite history."""
    _stub_model(monkeypatch, [RESPONSE])

    started = api.post(
        "/api/artifacts/explainers/sessions", json={"learningUnitId": UNIT_ID}
    ).json()
    settled = _wait_settled(api, started["sessionId"])
    assert settled["state"] == "completed"
    before = _artifact_copies(db_path)

    cancelled = api.post(
        f"/api/artifacts/explainers/sessions/{started['sessionId']}/cancel"
    )

    assert cancelled.json()["state"] == "completed"
    assert cancelled.json()["artifactRevision"] == settled["artifactRevision"]
    assert _artifact_copies(db_path) == before
    assert [row["state"] for row in _sessions(db_path)] == ["completed"]


def test_a_restart_interrupts_an_unfinished_session_and_the_next_request_runs(
    api, db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The process-local registry could never pass this: no thread survives here."""
    orphan = _claim_orphan(db_path)

    interrupted = sessions.interrupt_unfinished_after_restart(db_path=db_path)

    assert interrupted == [orphan]
    rows = _sessions(db_path)
    assert [row["state"] for row in rows] == ["interrupted"]
    assert rows[0]["error_code"] == "RUN_INTERRUPTED"
    assert api.get(f"/api/artifacts/explainers/sessions/{orphan}").json()["state"] == (
        "interrupted"
    )

    model = _stub_model(monkeypatch, [RESPONSE])
    resumed = api.post(
        "/api/artifacts/explainers/sessions", json={"learningUnitId": UNIT_ID}
    ).json()
    settled = _wait_settled(api, resumed["sessionId"])
    assert settled["state"] == "completed"
    assert len(model.calls) == 1
    assert [row["state"] for row in _sessions(db_path)] == ["interrupted", "completed"]


def test_real_startup_hook_reconciles_the_unfinished_session(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The restart guarantee reaches the real startup entry point, not only a helper."""
    from app import main

    orphan = _claim_orphan(db_path)
    monkeypatch.setattr(main, "get_default_database_path", lambda: db_path)
    monkeypatch.delenv("ZHIFAN_DESKTOP_MODE", raising=False)

    def _no_store(*_args, **_kwargs):
        raise RuntimeError("the agent store is not part of this check")

    monkeypatch.setattr("app.services.agent_store_sqlite.build_store", _no_store)

    main.init_app_state()

    row = api_row(db_path, orphan)
    assert row["state"] == "interrupted"
    assert row["error_code"] == "RUN_INTERRUPTED"


def api_row(db_path: Path, session_id: str) -> dict:
    with database.readonly_connection(db_path) as conn:
        return dict(
            conn.execute(
                "SELECT * FROM explainer_generation_sessions WHERE id = ?",
                (session_id,),
            ).fetchone()
        )


def test_reading_the_binding_is_idle_then_reports_the_latest_session(
    api, monkeypatch: pytest.MonkeyPatch
) -> None:
    _stub_model(monkeypatch, [RESPONSE])

    before = api.get(
        "/api/artifacts/explainers/sessions", params={"learningUnitId": UNIT_ID}
    )
    assert before.status_code == 200, before.text
    assert before.json()["sessionId"] is None
    assert before.json()["state"] == "idle"

    started = api.post(
        "/api/artifacts/explainers/sessions", json={"learningUnitId": UNIT_ID}
    ).json()
    _wait_settled(api, started["sessionId"])

    latest = api.get(
        "/api/artifacts/explainers/sessions", params={"learningUnitId": UNIT_ID}
    ).json()
    assert latest["sessionId"] == started["sessionId"]
    assert latest["state"] == "completed"
    assert latest["artifactRevision"] == 1


def test_a_cancelled_session_does_not_block_the_next_request(
    api, db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    stale = _claim_orphan(db_path)
    api.post(f"/api/artifacts/explainers/sessions/{stale}/cancel")

    model = _stub_model(monkeypatch, [RESPONSE])
    result = api.post(
        "/api/artifacts/explainers/sessions", json={"learningUnitId": UNIT_ID}
    )

    assert result.status_code == 200, result.text
    assert _wait_settled(api, result.json()["sessionId"])["state"] == "completed"
    assert len(model.calls) == 1
    assert [row["state"] for row in _sessions(db_path)] == ["cancelled", "completed"]


def test_a_cancel_between_the_claim_and_the_thread_reaches_the_model_zero_times(
    api, db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The claim commits its ``running`` row before any worker thread exists.

    A cancel answered in that window used to leave a worker generating for a
    session the learner had already cancelled, and its publish happened to be the
    only thing standing between them and an artifact they said no to.
    """
    model = _stub_model(monkeypatch, [RESPONSE], latency=0.2)
    real_attach = sessions._attach_scope

    def _cancel_first(*, session_id: str, scope, db_path):
        sessions.cancel(session_id=session_id, db_path=db_path)
        return real_attach(session_id=session_id, scope=scope, db_path=db_path)

    monkeypatch.setattr(sessions, "_attach_scope", _cancel_first)

    started = api.post(
        "/api/artifacts/explainers/sessions", json={"learningUnitId": UNIT_ID}
    )

    assert started.status_code == 200, started.text
    assert started.json()["state"] == "cancelled"
    assert model.calls == [], "a cancelled attempt must not reach the provider"
    time.sleep(0.1)
    assert model.calls == []
    assert [row["state"] for row in _sessions(db_path)] == ["cancelled"]
    assert _artifact_copies(db_path) == []


def test_the_in_flight_bound_refuses_instead_of_queueing_without_limit(
    api, db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(slots, "MAX_IN_FLIGHT_MODEL_TASKS", 1)
    model = _stub_model(monkeypatch, [RESPONSE, SECOND_RESPONSE], latency=0.4)

    first = api.post(
        "/api/artifacts/explainers/sessions", json={"learningUnitId": UNIT_ID}
    )
    assert first.status_code == 200, first.text

    refused = api.post(
        "/api/artifacts/explainers/sessions",
        json={"learningUnitId": UNIT_ID, "regenerate": True},
    )

    assert refused.status_code == 429, refused.text
    assert refused.json()["detail"]["code"] == "MODEL_CONCURRENCY_LIMIT"
    _wait_calls(model, 1)
    assert len(model.calls) == 1, "the refused attempt never reached the provider"
    assert [row["state"] for row in _sessions(db_path)] == ["running", "failed"]
    assert sessions.in_flight_count() == 1

    settled = _wait_settled(api, first.json()["sessionId"])
    assert settled["state"] == "completed"


def test_a_cancelled_attempt_still_counts_until_its_thread_exits(
    api, db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The provider is still answering it, so the slot cannot be handed on yet."""
    monkeypatch.setattr(slots, "MAX_IN_FLIGHT_MODEL_TASKS", 1)
    model = _stub_model(monkeypatch, [RESPONSE], latency=0.3)

    started = api.post(
        "/api/artifacts/explainers/sessions", json={"learningUnitId": UNIT_ID}
    ).json()
    api.post(f"/api/artifacts/explainers/sessions/{started['sessionId']}/cancel")

    assert sessions.in_flight_count() == 1
    _wait_settled(api, started["sessionId"])
    deadline = time.monotonic() + 5.0
    while sessions.in_flight_count() and time.monotonic() < deadline:
        time.sleep(0.01)
    assert sessions.in_flight_count() == 0
    _wait_calls(model, 1)
    assert len(model.calls) == 1


def test_an_unknown_session_is_the_frozen_not_found(api) -> None:
    response = api.get("/api/artifacts/explainers/sessions/exs_missing")
    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "RESOURCE_NOT_FOUND"


def test_the_session_routes_require_exactly_one_binding(api) -> None:
    assert api.post("/api/artifacts/explainers/sessions", json={}).status_code == 422
    both = api.post(
        "/api/artifacts/explainers/sessions",
        json={"learningUnitId": UNIT_ID, "studyThreadId": "thread-1"},
    )
    assert both.status_code == 422
    assert (
        api.get(
            "/api/artifacts/explainers/sessions", params={"learningUnitId": UNIT_ID}
        ).status_code
        == 200
    )
