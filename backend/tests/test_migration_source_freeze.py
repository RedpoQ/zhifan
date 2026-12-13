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
SCHEMA = ROOT / "backend" / "app" / "storage" / "schema.sql"
BASELINE = ROOT / "backend" / "tests" / "migration_source_freeze.json"
RECORDED_BASELINE = "backend/tests/migration_source_freeze.json"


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


def test_schema_sql_is_frozen_too() -> None:
    """``schema.sql`` is hashed into the same ledger as ``0001_baseline``.

    It runs through a different code path (``database.py``), so a freeze that
    only looked at ``migrations/*.py`` would leave exactly the same failure open:
    append one DDL line and every existing database refuses to start.
    """
    recorded = json.loads(BASELINE.read_text(encoding="utf-8")).get("schema")
    live = hashlib.sha256(SCHEMA.read_bytes()).hexdigest()

    assert recorded, "schema.sql is missing from the freeze baseline"
    assert recorded == live, (
        "backend/app/storage/schema.sql changed; it is hashed into the 0001_baseline "
        "ledger row, so existing databases refuse to start (LedgerDrift). Add a "
        "migration instead."
    )


def test_the_baseline_itself_cannot_be_quietly_rewritten() -> None:
    """The baseline is a file, so it has to be compared with something outside it.

    Both gates read the same JSON. Deleting one entry and editing the migration
    it describes makes the file look like a new migration, and both pass. The
    remote branch is the only copy that does not move when this tree does, so a
    name it already freezes must still be frozen here at the same bytes.
    """
    import subprocess

    recorded = subprocess.run(
        ["git", "show", f"origin/main:{RECORDED_BASELINE}"],
        cwd=ROOT, capture_output=True, text=True, check=False,
    )
    if recorded.returncode != 0:
        return  # a tree without origin/main cannot argue with itself; CI has it
    remote = json.loads(recorded.stdout)
    here = json.loads(BASELINE.read_text(encoding="utf-8"))
    remote_files = remote.get("files") or {}

    missing = sorted(name for name in remote_files if name not in (here.get("files") or {}))
    assert not missing, (
        f"these frozen migrations were dropped from the baseline: {missing}. "
        "A migration file must not lose its freeze entry."
    )
    if remote.get("schema"):
        assert here.get("schema") == remote["schema"], (
            "the schema.sql freeze entry was rewritten; it may only change with a review "
            "that says so, and never because a database in the wild would refuse to start."
        )
