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
SHIPPED_0010_CHECKSUM = "c8138ca900c9204906c2cb174e491904654bbc98ae2f86b8ca9165f03aadf8d7"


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


def test_the_restored_migration_matches_the_checksum_users_hold() -> None:
    """The one literal that ties this tree to installed databases.

    ``SHIPPED_0010_CHECKSUM`` came from one machine's installed
    ``schema_migrations`` row for ``0010_note_links`` while the bug was open; this
    tree cannot re-derive that provenance. What the test does enforce is the
    value itself: if the file ever moves away from it, a database that already
    applied the step refuses to start.
    """
    live = hashlib.sha256((MIGRATIONS / "m0010_note_links.py").read_bytes()).hexdigest()

    assert live == SHIPPED_0010_CHECKSUM, (
        "m0010_note_links.py no longer matches the checksum installed databases "
        f"recorded ({SHIPPED_0010_CHECKSUM}): they will refuse to start."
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


def test_the_baseline_cannot_drop_entries_origin_main_already_freezes() -> None:
    """The remote copy is the only one that does not move when this tree does.

    It speaks for entries it already carries: dropping one, or re-describing it
    at other bytes, fails here. It cannot speak for this change while the file is
    still only here — that is what the self digest below covers. A run that
    cannot read ``origin/main`` itself proves nothing, so it fails instead of
    skipping; a baseline that is not upstream yet is the pre-merge case and skips.
    """
    import subprocess

    def git(*args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["git", *args], cwd=ROOT, capture_output=True, text=True, check=False
        )

    assert git("rev-parse", "--verify", "origin/main").returncode == 0, (
        "origin/main is unreadable, so this comparison proves nothing; "
        "run git fetch origin main and rerun"
    )
    recorded = git("show", f"origin/main:{RECORDED_BASELINE}")
    if recorded.returncode != 0:
        import pytest

        pytest.skip("origin/main has no baseline yet; this test guards after the merge")
    remote = json.loads(recorded.stdout)
    here = json.loads(BASELINE.read_text(encoding="utf-8"))
    remote_files = remote.get("files") or {}

    here_files = here.get("files") or {}
    missing = sorted(name for name in remote_files if name not in here_files)
    rewritten = sorted(
        name for name, digest in remote_files.items()
        if name in here_files and here_files[name] != digest
    )
    assert not missing, (
        f"these frozen migrations were dropped from the baseline: {missing}. "
        "A migration file must not lose its freeze entry."
    )
    assert not rewritten, (
        f"these frozen entries were rewritten: {rewritten}. The bytes already "
        "shipped to a database cannot be re-described here."
    )
    if remote.get("schema"):
        assert here.get("schema") == remote["schema"], (
            "the schema.sql freeze entry was rewritten; it may only change with a review "
            "that says so, and never because a database in the wild would refuse to start."
        )


def test_the_baseline_records_its_own_content() -> None:
    """A fixture that guards hashes needs a guard of its own, before any remote helps.

    Deleting one migration's entry makes that file look "new" to the freeze
    script. The self digest makes a hand edit visible without waiting for
    ``origin/main``; the script checks it too, so re-signing is a deliberate act.
    """
    data = json.loads(BASELINE.read_text(encoding="utf-8"))
    recorded = data.get("digest")
    payload = {key: value for key, value in data.items() if key != "digest"}
    live = hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode()).hexdigest()

    assert recorded, "the freeze baseline has no self digest"
    assert recorded == live, (
        "backend/tests/migration_source_freeze.json changed without re-running "
        "scripts/freeze-migrations.py; entries may only be added for new migrations"
    )
