"""Re-runnable read-only reconciliation of Agent usage accounting.

Reads an isolated SQLite database through the production store and, when
supplied, a controlled gateway request ledger. It never opens a writable
connection and never copies prompts, bodies or credentials into its report.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services.agent.usage_reconcile import reconcile_agent_usage
from app.services.agent_store_sqlite import build_store


def _timestamp(value: str | None, *, default: datetime) -> datetime:
    if value is None:
        return default
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def _ledger_payload(payload: Any) -> list[dict[str, Any]]:
    if isinstance(payload, list):
        return [dict(item) for item in payload if isinstance(item, dict)]
    if isinstance(payload, dict):
        for key in ("attempts", "requests", "rows"):
            items = payload.get(key)
            if isinstance(items, list):
                return [dict(item) for item in items if isinstance(item, dict)]
        return [dict(payload)]
    raise ValueError("gateway ledger JSON must be an object or array")


def _gateway_records(path: Path | None) -> list[dict[str, Any]] | None:
    if path is None:
        return None
    stripped = path.read_text(encoding="utf-8").strip()
    if not stripped:
        return []
    try:
        return _ledger_payload(json.loads(stripped))
    except json.JSONDecodeError:
        records: list[dict[str, Any]] = []
        for line in stripped.splitlines():
            if not line.strip():
                continue
            item = json.loads(line)
            if isinstance(item, dict):
                records.append(dict(item))
        return records


def _print_json(payload: dict[str, Any]) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--db", type=Path)
    source.add_argument("--data-dir", type=Path)
    parser.add_argument("--gateway-ledger", type=Path)
    parser.add_argument("--conversation-id")
    parser.add_argument("--since")
    parser.add_argument("--until")
    parser.add_argument("--out", type=Path)
    parser.add_argument("--fail-on-discrepancy", action="store_true")
    args = parser.parse_args(argv)
    db_path = (
        args.db
        if args.db is not None
        else args.data_dir / "index" / "zhifan.sqlite3"
    )
    now = datetime.now(UTC)
    try:
        since = _timestamp(
            args.since,
            default=datetime(1970, 1, 1, tzinfo=UTC),
        )
        until = _timestamp(args.until, default=now + timedelta(seconds=1))
        store = build_store(db_path)
        report = reconcile_agent_usage(
            store,
            since=since,
            until=until,
            conversation_id=args.conversation_id,
            gateway_attempts=_gateway_records(args.gateway_ledger),
            now=now,
        )
        if args.out is not None:
            args.out.parent.mkdir(parents=True, exist_ok=True)
            args.out.write_text(
                json.dumps(report, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
        _print_json(report)
        if args.fail_on_discrepancy and any(
            run["discrepancies"] for run in report["runs"]
        ):
            return 3
        return 0
    except Exception as exc:
        _print_json({"status": "FAIL", "error": f"{type(exc).__name__}: {exc}"})
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
