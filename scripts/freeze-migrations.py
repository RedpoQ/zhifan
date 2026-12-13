"""Record the byte hash of every migration source, on purpose.

A migration's ledger row stores the sha256 of the module file, so editing a file
that has already been applied makes existing databases refuse to start with
``LedgerDrift``: the schema they hold was built from other bytes. Import sorters
over the whole package have done exactly that.

Run this only when a migration is new and has never shipped. Editing a released
migration is not a formatting change: add a new migration instead.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MIGRATIONS = ROOT / "backend" / "app" / "storage" / "migrations"
BASELINE = ROOT / "backend" / "tests" / "migration_source_freeze.json"
SCHEMA = ROOT / "backend" / "app" / "storage" / "schema.sql"


def main() -> int:
    data = json.loads(BASELINE.read_text(encoding="utf-8"))
    frozen = data["files"]
    current = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(MIGRATIONS.glob("m*.py"))}
    changed = [name for name in frozen if name in current and frozen[name] != current[name]]
    removed = [name for name in frozen if name not in current]
    added = [name for name in current if name not in frozen]
    if changed or removed:
        print("refusing to re-freeze bytes that are already released:")
        for name in changed + removed:
            print(f"  {name}")
        print("add a new migration instead of editing this one")
        return 1
    schema = hashlib.sha256(SCHEMA.read_bytes()).hexdigest()
    if data.get("schema") not in (None, schema):
        print("refusing to re-freeze backend/app/storage/schema.sql: it is released too")
        return 1
    data["schema"] = schema
    data["files"] = current
    data.pop("digest", None)
    data["digest"] = hashlib.sha256(
        json.dumps(data, sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()
    BASELINE.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"froze {len(added)} new migration(s): {', '.join(added) or '-'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
