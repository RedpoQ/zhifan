"""Direct model calls write the same usage ledger as Agent runs.

A direct call has no run, so its row says which action through ``source``. One
writer per action: an ordinary direct call is recorded when the client settles
(``DeepSeekClient`` notifies the recorder built by ``model_access``), document
Q&A keeps the existing API-layer path, and a connection probe records the one
chat request it actually sent separately under ``chat_probe``.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.api import documents
from app.main import app
from app.services import model_access, model_budget, provider_headers, study_thread_service
from app.services.agent import wiring
from app.services.agent.direct_usage import (
    DIRECT_CALL_SOURCES,
    DOCUMENT_ASK_CALL_SOURCE,
    PROBE_CALL_SOURCE,
    SOURCE_BY_ACTION,
)
from app.services.agent.provider_service import ProviderDraft, ProviderModel
from app.services.agent.runtime_adapter import RuntimeConfigSnapshot
from app.services.agent.usage_service import UsageService
from app.services.agent.wiring import build_services
from app.services.agent_store_sqlite import build_store
from app.services.llm_client import LLMClientError
from app.storage import database
from tests.support.fake_openai_provider import (
    FakeOpenAIProvider,
    failure_reply,
    missing_usage_reply,
    reply_with_usage,
)

GATEWAY_MODEL = "fixture-model"
CLIENT_ACTIONS = (
    model_budget.EXPLAINER.action,
    model_budget.QUESTION_GENERATION.action,
    model_budget.PRACTICE_PACK.action,
    model_budget.CHALLENGE_PROMPT.action,
    model_budget.RESPONSE_COMMENTARY.action,
    model_budget.AI_LEARNING_TASKS.action,
)


@pytest.fixture(autouse=True)
def _reset_wiring():
    wiring.reset()
    yield
    wiring.reset()


def _db(tmp_path: Path) -> Path:
    path = tmp_path / "data" / "index" / "zhifan.sqlite3"
    database.init_database(path)
    return path


def _wire(db_path: Path, tmp_path: Path, base_url: str):
    services = build_services(store=build_store(db_path), db_path=db_path)
    services.providers._secret_dir = tmp_path / "secrets"
    wiring.configure(services)
    services.providers.create(
        ProviderDraft(
            id="magpie",
            name="magpie",
            kind="api_key",
            protocol="openai-compatible",
            base_url=base_url,
            models=(ProviderModel(id=GATEWAY_MODEL, name=GATEWAY_MODEL),),
            current_model_id=GATEWAY_MODEL,
            auth_mode="local_no_key",
        )
    )
    return services


def _rows(store, source: str | None = None):
    now = datetime.now(UTC)
    rows = list(
        store.list_provider_calls_between(
            since=now - timedelta(hours=1), until=now + timedelta(hours=1)
        )
    )
    if source is None:
        return rows
    return [row for row in rows if row.source == source]


def test_every_budget_action_has_a_distinct_direct_source() -> None:
    assert set(SOURCE_BY_ACTION) == {budget.action for budget in model_budget.ACTIONS}
    assert len(DIRECT_CALL_SOURCES) == len(SOURCE_BY_ACTION)
    assert DOCUMENT_ASK_CALL_SOURCE in DIRECT_CALL_SOURCES
    assert PROBE_CALL_SOURCE in DIRECT_CALL_SOURCES


def test_client_direct_paths_record_success_failure_and_unknown_usage(
    tmp_path: Path,
) -> None:
    script = [
        item
        for _ in CLIENT_ACTIONS
        for item in (
            reply_with_usage(
                "回答", prompt_tokens=11, completion_tokens=7, total_tokens=18
            ),
            failure_reply(503, "controlled gateway failure"),
            missing_usage_reply("回答但没有 usage"),
        )
    ]
    db_path = _db(tmp_path)
    with FakeOpenAIProvider(script=script) as gateway:
        services = _wire(db_path, tmp_path, gateway.base_url)
        store = services.store
        for action in CLIENT_ACTIONS:
            client, _provider = model_access.require_client()
            assert (
                client.answer_with_context(
                    question="问题",
                    context="资料",
                    budget=model_budget.BY_ACTION[action],
                )
                == "回答"
            )
            with pytest.raises(LLMClientError):
                client.answer_with_context(
                    question="问题",
                    context="资料",
                    budget=model_budget.BY_ACTION[action],
                )
            assert (
                client.answer_with_context(
                    question="问题",
                    context="资料",
                    budget=model_budget.BY_ACTION[action],
                )
                == "回答但没有 usage"
            )
            rows = _rows(store, SOURCE_BY_ACTION[action])
            assert len(rows) == 3, action
            ok, failed, no_usage = rows
            assert (ok.run_id, ok.status, ok.usage_source) == (None, "ok", "provider")
            assert (ok.prompt_tokens, ok.completion_tokens, ok.total_tokens) == (
                11,
                7,
                18,
            )
            assert ok.provider_profile_id == "magpie"
            assert ok.model_id == GATEWAY_MODEL
            assert (failed.status, failed.usage_source) == ("error", "unknown")
            assert failed.prompt_tokens is None
            assert (no_usage.status, no_usage.usage_source) == ("ok", "unknown")
            assert no_usage.prompt_tokens is None
            assert no_usage.total_tokens is None


def _seed_document(db_path: Path) -> None:
    revision = "rev-direct"
    with database.get_connection(db_path) as conn:
        conn.execute(
            "INSERT INTO documents"
            " (id, title, file_name, file_path, page_count, status, created_at,"
            " updated_at, current_content_revision_id)"
            " VALUES ('doc-direct','学习资料','a.md','/tmp/a.md',1,'ready',"
            " '2026-01-01T00:00:00+00:00','2026-01-01T00:00:00+00:00',?)",
            (revision,),
        )
        conn.execute(
            "INSERT INTO chunks"
            " (id, document_id, page_start, page_end, section, content, token_count, created_at)"
            " VALUES ('chunk-direct','doc-direct',1,1,'第一节','因果链展示条件之间的关系',10,"
            " '2026-01-01T00:00:00+00:00')"
        )


def _ask_response() -> Any:
    from app.services.question_answering import DocumentAnswer

    return DocumentAnswer(
        document_id="doc-direct",
        question="因果",
        answer="因果链展示条件之间的关系。",
        citations=[],
        context_chunks=[],
        status="answered",
        error_message=None,
    )


def _patch_ask(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    monkeypatch.setattr(database, "get_default_data_dir", lambda: data_dir)
    monkeypatch.setattr(database, "get_default_database_path", lambda: data_dir / "index" / "zhifan.sqlite3")
    monkeypatch.setattr(documents, "ask_document_question", lambda **kwargs: _ask_response())


def test_document_ask_records_its_one_direct_row_with_measured_usage(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = _db(tmp_path)
    _seed_document(db_path)
    _patch_ask(monkeypatch, tmp_path)
    services = build_services(store=build_store(db_path), db_path=db_path)
    wiring.configure(services)
    metadata_client = type(
        "MetadataClient",
        (),
        {
            "last_response_metadata": {
                "tokenUsage": {
                    "prompt_tokens": 13,
                    "completion_tokens": 5,
                    "total_tokens": 18,
                }
            }
        },
    )()
    monkeypatch.setattr(
        model_access,
        "require_access",
        lambda conversation_id=None: model_access.ModelAccess(
            ready=True,
            client=metadata_client,
            provenance="magpie",
            model_id=GATEWAY_MODEL,
            snapshot=RuntimeConfigSnapshot(
                provider_profile_id="magpie",
                provider="magpie",
                model_id=GATEWAY_MODEL,
                base_url="http://127.0.0.1:1/v1",
                credential_ref="",
            ),
        ),
    )

    response = TestClient(app).post(
        "/api/documents/doc-direct/ask", json={"question": "因果"}
    )

    assert response.status_code == 200, response.text
    rows = _rows(services.store, DOCUMENT_ASK_CALL_SOURCE)
    assert len(rows) == 1
    assert (rows[0].run_id, rows[0].status, rows[0].usage_source) == (
        None,
        "ok",
        "provider",
    )
    assert (rows[0].prompt_tokens, rows[0].completion_tokens) == (13, 5)


def test_document_ask_records_failure_and_unknown_usage(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = _db(tmp_path)
    _seed_document(db_path)
    data_dir = tmp_path / "data"
    monkeypatch.setattr(database, "get_default_data_dir", lambda: data_dir)
    monkeypatch.setattr(
        database, "get_default_database_path", lambda: data_dir / "index" / "zhifan.sqlite3"
    )
    services = build_services(store=build_store(db_path), db_path=db_path)
    wiring.configure(services)
    monkeypatch.setattr(
        model_access,
        "require_access",
        lambda conversation_id=None: model_access.ModelAccess(
            ready=True,
            client=type("NoMetadataClient", (), {})(),
            provenance="magpie",
            model_id=GATEWAY_MODEL,
            snapshot=RuntimeConfigSnapshot(
                provider_profile_id="magpie",
                provider="magpie",
                model_id=GATEWAY_MODEL,
                base_url="http://127.0.0.1:1/v1",
                credential_ref="",
            ),
        ),
    )
    monkeypatch.setattr(documents, "ask_document_question", lambda **kwargs: _ask_response())
    client = TestClient(app)
    ok = client.post("/api/documents/doc-direct/ask", json={"question": "因果"})
    assert ok.status_code == 200, ok.text

    from app.services.question_answering import DocumentAnswer

    monkeypatch.setattr(
        documents,
        "ask_document_question",
        lambda **kwargs: DocumentAnswer(
            document_id="doc-direct",
            question="因果",
            answer="",
            citations=[],
            context_chunks=[],
            status="llm_failed",
            error_message="provider failed",
        ),
    )
    failed = client.post("/api/documents/doc-direct/ask", json={"question": "因果"})
    assert failed.status_code == 502

    rows = _rows(services.store, DOCUMENT_ASK_CALL_SOURCE)
    assert [(row.status, row.usage_source) for row in rows] == [
        ("ok", "unknown"),
        ("error", "unknown"),
    ]
    assert all(row.prompt_tokens is None for row in rows)


def test_connection_probe_is_recorded_apart_and_skips_the_row_when_no_request_is_sent(
    tmp_path: Path,
) -> None:
    script = [
        reply_with_usage("pong", prompt_tokens=1, completion_tokens=1, total_tokens=2),
        failure_reply(503, "probe refused"),
        missing_usage_reply("pong"),
    ]
    db_path = _db(tmp_path)
    with FakeOpenAIProvider(script=script) as gateway:
        services = _wire(db_path, tmp_path, gateway.base_url)
        store = services.store
        first = services.providers.test_connection("magpie")
        second = services.providers.test_connection("magpie")
        third = services.providers.test_connection("magpie")
        assert first.chat_verified is True
        assert second.chat_verified is False
        assert third.chat_verified is True

        rows = _rows(store, PROBE_CALL_SOURCE)
        assert len(rows) == 3
        assert [(row.status, row.usage_source) for row in rows] == [
            ("ok", "provider"),
            ("error", "unknown"),
            ("ok", "unknown"),
        ]
        assert (rows[0].prompt_tokens, rows[0].completion_tokens) == (1, 1)
        assert rows[0].run_id is None
        assert rows[0].model_id == GATEWAY_MODEL

        before = len(_rows(store))
        skipped = services.providers.probe_draft(
            base_url=gateway.base_url,
            api_key="draft-only",
            current_model_id=GATEWAY_MODEL,
        )
        assert skipped.chat_verified is False
        assert len(_rows(store)) == before

    assert provider_headers.default_session_id()


def test_report_defaults_to_runs_keeps_probe_separate_and_filters_direct_sources(
    tmp_path: Path,
) -> None:
    db_path = _db(tmp_path)
    services = build_services(store=build_store(db_path), db_path=db_path)
    store = services.store
    usage = UsageService(store)
    now = datetime.now(UTC)
    snapshot = RuntimeConfigSnapshot(
        provider_profile_id="magpie",
        provider="magpie",
        model_id=GATEWAY_MODEL,
        base_url="http://127.0.0.1:1/v1",
        credential_ref="",
    )
    usage.record_call(
        run_id=None,
        config=snapshot,
        usage={"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
        started_at=now,
        status="ok",
        source="practice_pack",
    )
    usage.record_call(
        run_id=None,
        config=snapshot,
        usage=None,
        started_at=now,
        status="ok",
        source=PROBE_CALL_SOURCE,
    )
    conversation = services.conversations.create(title="run-only")
    record = services.runs.create_run(
        conversation_id=conversation.id,
        user_input="这是一个 run",
        runtime_kind="fake",
        config=snapshot,
    )
    usage.record_from_run(
        run_id=record.id,
        config=snapshot,
        events=[],
        started_at=now,
        ended_at=now,
        run_state="completed",
    )

    window = {
        "since": now - timedelta(hours=1),
        "until": now + timedelta(hours=1),
    }
    default = usage.report(**window)
    assert default["includeNonRun"] is False
    assert default["totals"]["calls"] == 1
    assert set(default["bySource"]) == {"agent_run"}

    everything = usage.report(**window, include_non_run=True)
    assert everything["totals"]["calls"] == 3
    assert everything["totals"]["totalTokens"] is None
    assert everything["totals"]["unknownCalls"] == 2
    assert set(everything["bySource"]) == {"practice_pack", "chat_probe", "agent_run"}
    assert everything["probe"]["calls"] == 1
    assert everything["probe"]["usageSource"] == "unknown"

    direct = usage.report(**window, source="practice_pack")
    assert direct["totals"]["calls"] == 1
    assert direct["totals"]["totalTokens"] == 15
    probe = usage.report(**window, source=PROBE_CALL_SOURCE)
    assert probe["totals"]["calls"] == 1
    assert probe["probe"]["calls"] == 1
    assert usage.report(**window, include_non_run=True) == everything
    assert usage.report(**window, source="practice_pack") == direct
    with pytest.raises(ValueError):
        usage.report(**window, source="invented")


def test_client_direct_rows_stay_out_of_agent_reconciliation(
    tmp_path: Path,
) -> None:
    from app.services.agent.usage_reconcile import reconcile_agent_usage

    db_path = _db(tmp_path)
    services = build_services(store=build_store(db_path), db_path=db_path)
    store = services.store
    usage = UsageService(store)
    now = datetime.now(UTC)
    snapshot = RuntimeConfigSnapshot(
        provider_profile_id="magpie",
        provider="magpie",
        model_id=GATEWAY_MODEL,
        base_url="http://127.0.0.1:1/v1",
        credential_ref="",
    )
    usage.record_call(
        run_id=None,
        config=snapshot,
        usage={"prompt_tokens": 9, "completion_tokens": 4, "total_tokens": 13},
        started_at=now,
        status="ok",
        source="explainer",
    )
    report = reconcile_agent_usage(
        store,
        since=now - timedelta(hours=1),
        until=now + timedelta(hours=1),
        now=now,
    )
    assert report["metrics"]["settlementRows"]["value"] == 0
    assert report["metrics"]["totalTokens"]["value"] == 0
    assert report["runs"] == []
    paths = {entry["path"] for entry in report["uncoveredPaths"]}
    assert "direct_model_calls" in paths


def test_no_available_model_writes_no_call_row(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = _db(tmp_path)
    _seed_document(db_path)
    data_dir = tmp_path / "data"
    monkeypatch.setattr(database, "get_default_data_dir", lambda: data_dir)
    monkeypatch.setattr(
        database, "get_default_database_path", lambda: data_dir / "index" / "zhifan.sqlite3"
    )
    services = build_services(store=build_store(db_path), db_path=db_path)
    wiring.configure(services)

    with pytest.raises(model_access.ModelUnavailable):
        model_access.require_client()
    response = TestClient(app).post(
        "/api/documents/doc-direct/ask", json={"question": "因果"}
    )

    assert response.status_code == 503
    assert response.json()["detail"]["code"] == "MODEL_NOT_CONFIGURED"
    assert _rows(services.store) == []
    with database.get_connection(db_path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM questions").fetchone()[0] == 0


RAW_PACK = {
    "hint": "先回想图 3 的因果链。",
    "items": [
        {
            "kind": "true_false",
            "prompt": "图 3 中两个变量同时变化。",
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
                    "explanation": "图中两个变量不是同时变化。",
                },
            ],
            "noteTakeaway": "两个变量是先后关系。",
        },
        {
            "kind": "single_choice",
            "prompt": "图 3 展示的因果方向是？",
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
                {
                    "key": "C",
                    "label": "两者无关",
                    "isCorrect": False,
                    "explanation": "图中两者存在关系。",
                },
            ],
            "noteTakeaway": "因果方向是甲到乙。",
        },
    ],
}


def _seed_source(db_path: Path) -> dict[str, str]:
    revision = "rev-direct"
    with database.get_connection(db_path) as conn:
        conn.execute(
            "INSERT INTO documents"
            " (id, title, file_name, file_path, page_count, status, created_at,"
            " updated_at, current_content_revision_id)"
            " VALUES ('doc-direct','学习资料','a.md','/tmp/a.md',1,'ready',"
            " '2026-01-01T00:00:00+00:00','2026-01-01T00:00:00+00:00',?)",
            (revision,),
        )
        conn.execute(
            "INSERT INTO learning_units"
            " (id, document_id, title, summary, key_points_json, difficulties_json,"
            " source_refs_json, content_revision_id, status, created_at, updated_at)"
            " VALUES ('unit-1','doc-direct','图 3','摘要','[]','[]',"
            " '[{\"chunkId\":\"chunk-direct\"}]',?,'active',"
            " '2026-01-01T00:00:00+00:00','2026-01-01T00:00:00+00:00')",
            (revision,),
        )
        conn.execute(
            "INSERT INTO chunks"
            " (id, document_id, page_start, page_end, section, content, token_count, created_at)"
            " VALUES ('chunk-direct','doc-direct',1,1,'图 3','图 3 展示因果链',10,"
            " '2026-01-01T00:00:00+00:00')"
        )
        conn.commit()
    return {
        "documentId": "doc-direct",
        "learningUnitId": "unit-1",
        "chunkId": "chunk-direct",
        "contentRevisionId": revision,
    }


def test_public_practice_pack_and_document_ask_persist_and_report(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = _db(tmp_path)
    data_dir = tmp_path / "data"
    monkeypatch.setattr(database, "get_default_data_dir", lambda: data_dir)
    monkeypatch.setattr(
        database, "get_default_database_path", lambda: data_dir / "index" / "zhifan.sqlite3"
    )
    source = _seed_source(db_path)
    script = [
        reply_with_usage(json.dumps(RAW_PACK), prompt_tokens=20, completion_tokens=10, total_tokens=30),
        reply_with_usage("因果链展示条件之间的关系。", prompt_tokens=4, completion_tokens=2, total_tokens=6),
    ]
    with FakeOpenAIProvider(script=script) as gateway:
        services = _wire(db_path, tmp_path, gateway.base_url)
        thread = study_thread_service.create_thread(
            db_path=db_path,
            problem_statement="讲清图 3 的因果链",
            idempotency_key="thread-direct",
            source=source,
        )["bundle"]["thread"]
        client = TestClient(app)

        pack_response = client.post(
            f"/api/study-threads/{thread['id']}/practice-pack", json={}
        )
        assert pack_response.status_code == 200, pack_response.text
        ask_response = client.post(
            "/api/documents/doc-direct/ask", json={"question": "因果"}
        )
        assert ask_response.status_code == 200, ask_response.text

        rows = _rows(services.store)
        assert {row.source for row in rows} == {"practice_pack", "document_ask"}
        for row in rows:
            assert row.run_id is None
            assert row.status == "ok"
            assert row.usage_source == "provider"
            assert row.prompt_tokens and row.completion_tokens and row.total_tokens
        by_source = {row.source: row for row in rows}
        assert by_source["practice_pack"].total_tokens == 30
        assert by_source["document_ask"].total_tokens == 6

        default = client.get("/api/agent/usage/daily").json()
        assert default["includeNonRun"] is False
        assert default["totals"]["calls"] == 0
        assert default["bySource"] == {}

        included = client.get(
            "/api/agent/usage/daily", params={"includeNonRun": "true"}
        ).json()
        assert included["totals"]["calls"] == 2
        assert included["totals"]["totalTokens"] == 36
        assert set(included["bySource"]) == {"practice_pack", "document_ask"}
        assert included["probe"]["calls"] == 0

        filtered = client.get(
            "/api/agent/usage/daily", params={"source": "practice_pack"}
        ).json()
        assert filtered["totals"]["calls"] == 1
        assert filtered["totals"]["totalTokens"] == 30
        assert client.get(
            "/api/agent/usage/daily", params={"source": "invented"}
        ).status_code == 422

        replay = client.post(
            f"/api/study-threads/{thread['id']}/practice-pack", json={}
        )
        assert replay.status_code == 200, replay.text
        assert replay.json()["status"] == "already_applied"
        assert len(_rows(services.store)) == 2


def test_public_practice_pack_without_model_writes_no_usage_or_business_rows(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = _db(tmp_path)
    data_dir = tmp_path / "data"
    monkeypatch.setattr(database, "get_default_data_dir", lambda: data_dir)
    monkeypatch.setattr(
        database, "get_default_database_path", lambda: data_dir / "index" / "zhifan.sqlite3"
    )
    source = _seed_source(db_path)
    services = build_services(store=build_store(db_path), db_path=db_path)
    wiring.configure(services)
    thread = study_thread_service.create_thread(
        db_path=db_path,
        problem_statement="讲清图 3 的因果链",
        idempotency_key="thread-no-model",
        source=source,
    )["bundle"]["thread"]
    with database.get_connection(db_path) as conn:
        questions_before = conn.execute("SELECT COUNT(*) FROM questions").fetchone()[0]
        pack_receipts_before = conn.execute(
            "SELECT COUNT(*) FROM study_thread_receipts"
            " WHERE command = 'generate_structured_practice_pack'"
        ).fetchone()[0]

    response = TestClient(app).post(
        f"/api/study-threads/{thread['id']}/practice-pack", json={}
    )

    assert response.status_code == 503, response.text
    assert response.json()["detail"]["code"] == "MODEL_NOT_CONFIGURED"
    assert _rows(services.store) == []
    with database.get_connection(db_path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM questions").fetchone()[0] == questions_before
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM study_thread_receipts"
                " WHERE command = 'generate_structured_practice_pack'"
            ).fetchone()[0]
            == pack_receipts_before
        )
        assert conn.execute("SELECT COUNT(*) FROM provider_calls").fetchone()[0] == 0


def test_direct_usage_evidence_report_is_complete(tmp_path: Path) -> None:
    from tests.support.direct_usage_replay import run_direct_usage_evidence

    report = run_direct_usage_evidence(tmp_path / "evidence")

    assert report["allSourcesRecorded"] is True
    assert set(report["sources"]) == set(SOURCE_BY_ACTION.values())
    assert set(report["tokensRecordedSources"]) == set(SOURCE_BY_ACTION.values())
    assert set(report["unknownUsageSamples"]) == set(SOURCE_BY_ACTION.values())
    for source in SOURCE_BY_ACTION.values():
        samples = report["samples"][source]
        assert [(sample["status"], sample["usageSource"]) for sample in samples] == [
            ("ok", "provider"),
            ("error", "unknown"),
            ("ok", "unknown"),
        ], source
        assert all(sample["sourceRecorded"] and sample["runId"] is None for sample in samples)
        assert samples[0]["promptTokens"] == 11
        assert samples[0]["completionTokens"] == 7
        assert samples[0]["totalTokens"] == 18
    assert report["probe"]["calls"] == 3
    assert report["probe"]["measuredCalls"] == 1
    assert report["probe"]["unknownCalls"] == 2
    assert report["report"]["replayStable"] is True
    assert report["report"]["directFilterPracticePackCalls"] == 3
    assert (tmp_path / "evidence" / "report.json").is_file()
