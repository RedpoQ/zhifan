"""Re-runnable direct-call usage samples and report for #826.

Runs each declared direct model action against the loopback fake gateway with a
successful measured reply, a failed call and a successful reply without usage,
plus the same three samples for document Q&A and the connection probe. Writes
one JSON report under the requested evidence directory and prints it.
"""

from __future__ import annotations

import argparse
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from app.main import app
from app.services import model_access, model_budget
from app.services.agent import wiring
from app.services.agent.direct_usage import PROBE_CALL_SOURCE, SOURCE_BY_ACTION
from app.services.agent.provider_service import ProviderDraft, ProviderModel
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

MODEL = "fixture-model"
CLIENT_ACTIONS = (
    model_budget.EXPLAINER.action,
    model_budget.QUESTION_GENERATION.action,
    model_budget.PRACTICE_PACK.action,
    model_budget.CHALLENGE_PROMPT.action,
    model_budget.RESPONSE_COMMENTARY.action,
    model_budget.AI_LEARNING_TASKS.action,
)
DOCUMENT_ASK = SOURCE_BY_ACTION[model_budget.DOCUMENT_ANSWER.action]
SUCCESS = reply_with_usage("回答", prompt_tokens=11, completion_tokens=7, total_tokens=18)
FAILURE = failure_reply(503, "controlled gateway failure")
NO_USAGE = missing_usage_reply("回答但没有 usage")


def _seed_document(db_path: Path) -> None:
    with database.get_connection(db_path) as conn:
        conn.execute(
            "INSERT INTO documents"
            " (id, title, file_name, file_path, page_count, status, created_at,"
            " updated_at, current_content_revision_id)"
            " VALUES ('doc-direct','学习资料','a.md','/tmp/a.md',1,'ready',"
            " '2026-01-01T00:00:00+00:00','2026-01-01T00:00:00+00:00','rev-direct')"
        )
        conn.execute(
            "INSERT INTO chunks"
            " (id, document_id, page_start, page_end, section, content, token_count, created_at)"
            " VALUES ('chunk-direct','doc-direct',1,1,'第一节','因果链展示条件之间的关系',10,"
            " '2026-01-01T00:00:00+00:00')"
        )


def _sample(row) -> dict[str, Any]:
    return {
        "source": row.source,
        "sourceRecorded": bool(row.source),
        "status": row.status,
        "usageSource": row.usage_source,
        "tokensRecorded": row.usage_source == "provider",
        "promptTokens": row.prompt_tokens,
        "completionTokens": row.completion_tokens,
        "totalTokens": row.total_tokens,
        "runId": row.run_id,
    }


def run_direct_usage_evidence(out_dir: Path) -> dict[str, Any]:
    out_dir = Path(out_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    db_path = out_dir / "data" / "index" / "zhifan.sqlite3"
    database.init_database(db_path)
    _seed_document(db_path)
    script = [item for _ in range(8) for item in (SUCCESS, FAILURE, NO_USAGE)]
    original_data_dir = database.get_default_data_dir
    original_db_path = database.get_default_database_path
    wiring.reset()
    try:
        with FakeOpenAIProvider(script=script) as gateway:
            services = build_services(store=build_store(db_path), db_path=db_path)
            services.providers._secret_dir = out_dir / "secrets"
            wiring.configure(services)
            services.providers.create(
                ProviderDraft(
                    id="magpie",
                    name="magpie",
                    kind="api_key",
                    protocol="openai-compatible",
                    base_url=gateway.base_url,
                    models=(ProviderModel(id=MODEL, name=MODEL),),
                    current_model_id=MODEL,
                    auth_mode="local_no_key",
                )
            )
            for action in CLIENT_ACTIONS:
                client, _provider = model_access.require_client()
                client.answer_with_context(
                    question="问题", context="资料", budget=model_budget.BY_ACTION[action]
                )
                try:
                    client.answer_with_context(
                        question="问题",
                        context="资料",
                        budget=model_budget.BY_ACTION[action],
                    )
                except LLMClientError:
                    pass
                client.answer_with_context(
                    question="问题", context="资料", budget=model_budget.BY_ACTION[action]
                )
            database.get_default_data_dir = lambda: out_dir / "data"
            database.get_default_database_path = lambda: db_path
            client = TestClient(app)
            for _ in range(3):
                client.post("/api/documents/doc-direct/ask", json={"question": "因果"})
            for _ in range(3):
                services.providers.test_connection("magpie")
            database.get_default_data_dir = original_data_dir
            database.get_default_database_path = original_db_path
            now = datetime.now(UTC)
            window = {"since": now - timedelta(hours=1), "until": now + timedelta(hours=1)}
            rows = list(
                services.store.list_provider_calls_between(
                    since=window["since"], until=window["until"]
                )
            )
            report = services.usage.report(
                since=window["since"], until=window["until"], include_non_run=True
            )
            again = services.usage.report(
                since=window["since"], until=window["until"], include_non_run=True
            )
            direct_filter = services.usage.report(
                since=window["since"],
                until=window["until"],
                source="practice_pack",
            )
    finally:
        database.get_default_data_dir = original_data_dir
        database.get_default_database_path = original_db_path
        wiring.reset()

    by_source: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        by_source.setdefault(row.source, []).append(_sample(row))
    expected_sources = set(SOURCE_BY_ACTION.values())
    summary = {
        "schema": "direct-usage-evidence-v1",
        "generatedAt": datetime.now(UTC).isoformat(),
        "database": str(db_path),
        "sources": sorted(by_source),
        "allSourcesRecorded": expected_sources <= set(by_source),
        "samples": {source: by_source[source] for source in sorted(by_source)},
        "tokensRecordedSources": sorted(
            source
            for source, samples in by_source.items()
            if any(sample["usageSource"] == "provider" for sample in samples)
        ),
        "unknownUsageSamples": sorted(
            {
                source
                for source, samples in by_source.items()
                if any(sample["usageSource"] == "unknown" for sample in samples)
            }
        ),
        "probe": report["probe"],
        "report": {
            "totals": report["totals"],
            "bySource": report["bySource"],
            "replayStable": report == again,
            "directFilterPracticePackCalls": direct_filter["totals"]["calls"],
        },
    }
    (out_dir / "report.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--out",
        type=Path,
        default=None,
        help="evidence directory under the worktree .logs tree",
    )
    args = parser.parse_args(argv)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    default = Path(__file__).resolve().parents[3] / ".logs" / "direct-usage" / stamp
    summary = run_direct_usage_evidence(args.out or default)
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0 if summary["allSourcesRecorded"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
