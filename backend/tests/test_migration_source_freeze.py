"""A migration that already ran must keep its exact bytes.

The ledger row stores the sha256 of the migration module. Edit the file — even a
pure import reorder, which a package-wide linter did — and every database that
already applied it refuses to start with ``LedgerDrift`` before serving anything.
No test failed for that, because every test starts from an empty database whose
ledger records the *current* bytes.

So the freeze lives here: every migration file must be listed, and its hash must
still match. Adding a migration means running ``scripts/freeze-migrations.py``
after its bytes are final; changing a released one means adding a new migration.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MIGRATIONS = ROOT / "backend" / "app" / "storage" / "migrations"
BASELINE = ROOT / "backend" / "tests" / "migration_source_freeze.json"


def frozen() -> dict[str, str]:
    return json.loads(BASELINE.read_text(encoding="utf-8"))["files"]


def current() -> dict[str, str]:
    return {
        path.name: hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(MIGRATIONS.glob("m*.py"))
    }


def test_no_released_migration_source_changed() -> None:
    frozen_bytes, live = frozen(), current()
    changed = sorted(
        name for name, digest in frozen_bytes.items() if live.get(name) not in (None, digest)
    )
    removed = sorted(name for name in frozen_bytes if name not in live)

    assert not changed, (
        "these migrations already ran somewhere and their bytes changed: "
        f"{changed}. An existing database refuses to start (LedgerDrift). "
        "Restore the file and add a new migration instead."
    )
    assert not removed, f"migrations are missing from the tree: {removed}"


def test_every_migration_is_frozen() -> None:
    live, frozen_bytes = current(), frozen()
    unfrozen = sorted(name for name in live if name not in frozen_bytes)

    assert not unfrozen, (
        "new migrations must be frozen after their bytes are final: "
        f"{unfrozen}. Run: python3 scripts/freeze-migrations.py"
    )
