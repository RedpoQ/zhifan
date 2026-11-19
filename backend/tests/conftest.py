"""Session-wide test-data isolation for the backend test suite.

Historically this suite had no ``conftest.py`` at all, so every test that
reached the default storage root wrote into the checked-out ``data/``
directory (``backend/../data``) -- the ``#116`` residue of 1 goal / 1 note /
1 backup directory came from exactly that.

This module installs one autouse, session-scoped fixture that:

* creates a temporary data root for the whole session,
* redirects the *single* real resolution point --
  ``app.storage.database.get_default_data_dir`` -- to it (in-process), and
  exports ``ZHIFAN_IPC_DATA_DIR`` so subprocesses that boot the app isolate
  themselves through the existing ``app.ipc_worker._install_test_data_dir``
  hook,
* snapshots the real ``data/`` fingerprint at session start and asserts it is
  unchanged at session end, failing the whole session with a printed diff.

Only test-infrastructure files are touched; no production code is changed.
The resolution point was verified as a plain module-level function (there is
no ``Settings`` singleton and no ``ZHIFAN_DATA_DIR`` env var in the app):
``get_default_database_path()``, ``get_connection()``, ``ensure_storage_dirs()``,
``init_database()`` and ``app.main`` all resolve ``get_default_data_dir`` at
call time, so patching that one function (plus its by-value re-export in
``app.storage``) covers every in-process path.
"""
from __future__ import annotations

import hashlib
import importlib
import os
import uuid
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

# Aliased: the fixture below shares the name of the helper it drives.
from tests.env_isolation import (
    restore_llm_environment as _restore_llm_environment,
    snapshot_llm_environment as _snapshot_llm_environment,
)


def _fingerprint(root: Path):
    """Comparable snapshot: directory set + per-file (size, mtime_ns, sha256).

    Directory *mtimes* are intentionally not compared (they are noisy); the
    directory name set still catches a newly created backup directory.
    """
    root = Path(root)
    dirs: set[str] = set()
    files: dict[str, tuple[int, int, str]] = {}
    if root.exists():
        for dirpath, dirnames, filenames in os.walk(root):
            for d in dirnames:
                dirs.add(str((Path(dirpath) / d).relative_to(root)))
            for f in filenames:
                p = Path(dirpath) / f
                st = p.stat()
                files[str(p.relative_to(root))] = (
                    st.st_size,
                    st.st_mtime_ns,
                    hashlib.sha256(p.read_bytes()).hexdigest(),
                )
    return (tuple(sorted(dirs)), tuple(sorted(files.items())))


def _diff(before, after) -> str:
    bd, ad = set(before[0]), set(after[0])
    bf, af = dict(before[1]), dict(after[1])
    lines = []
    for name in sorted(set(af) - set(bf)):
        lines.append(f"  + file {name}: {af[name]}")
    for name in sorted(set(bf) - set(af)):
        lines.append(f"  - file {name}: {bf[name]}")
    for name in sorted(set(bf) & set(af)):
        if bf[name] != af[name]:
            lines.append(f"  ~ file {name}: {bf[name]} -> {af[name]}")
    for name in sorted(bd ^ ad):
        lines.append(f"  {'+' if name in ad else '-'} dir  {name}")
    return "\n".join(lines) if lines else "  (no structural difference)"


@pytest.fixture(autouse=True)
def restore_llm_environment():
    """Undo the process-wide env the legacy LLM config writes, in any order.

    ``desktop_config_service.save_config`` / ``apply_saved_config_to_env`` write
    ``DEEPSEEK_*`` / ``ZHIFAN_LLM_*`` directly into ``os.environ``. A test that
    only deletes them on setup leaves them behind for the next test, which made
    ``test_agent_dsh_runtime.py`` fail under a hand-picked ordering (the
    alphabetical full suite hid it). ``monkeypatch`` cannot record those writes:
    they happen inside product code, not through its setters. Snapshot before,
    restore after - the names come from the product's own list
    (``tests/env_isolation.py``).
    """

    snapshot = _snapshot_llm_environment()
    yield
    _restore_llm_environment(snapshot)


@pytest.fixture(scope="session", autouse=True)
def test_data_isolation():
    from app.storage import database

    storage_pkg = importlib.import_module("app.storage")

    repo_root = Path(database.__file__).resolve().parents[3]
    real_root = repo_root / "data"                    # backend/../data
    baseline = _fingerprint(real_root)                # BEFORE any test writes

    # A unique, gitignored, worktree-local temp root (never /tmp, per AGENTS.md).
    logs_dir = repo_root / ".logs"
    logs_dir.mkdir(parents=True, exist_ok=True)
    temp_root = logs_dir / f"test-data-{os.getpid()}-{uuid.uuid4().hex[:10]}"
    temp_root.mkdir(parents=True)

    # Traceability: a marker inside the isolated root + a persistent run log.
    stamp = datetime.now(UTC).isoformat(timespec="seconds")
    (temp_root / "TEST_DATA_ISOLATION_MARKER.txt").write_text(
        "Zhifan backend test session - ISOLATED data root\n"
        f"created_at : {stamp}\n"
        f"temp_root  : {temp_root}\n"
        f"real_root  : {real_root}  (must never be written)\n"
        "owner      : backend/tests/conftest.py::test_data_isolation\n",
        encoding="utf-8",
    )
    with (logs_dir / "test-data-isolation-runs.log").open("a", encoding="utf-8") as fh:
        fh.write(f"{stamp}\t{temp_root}\t{real_root}\n")

    def isolated_data_dir() -> Path:
        return temp_root

    # Inject at the true resolution point. Save originals for a clean restore.
    saved = {
        "database_dir": database.get_default_data_dir,
        "storage_dir": storage_pkg.get_default_data_dir,
        "env_had": "ZHIFAN_IPC_DATA_DIR" in os.environ,
        "env_old": os.environ.get("ZHIFAN_IPC_DATA_DIR"),
    }
    database.get_default_data_dir = isolated_data_dir
    storage_pkg.get_default_data_dir = isolated_data_dir   # by-value re-export
    # Process-level guard: subprocesses inherit os.environ by default; the IPC
    # worker reads this and re-points its own default root at the same dir.
    os.environ["ZHIFAN_IPC_DATA_DIR"] = str(temp_root)

    info = SimpleNamespace(
        temp_root=temp_root,
        real_root=real_root,
        baseline=baseline,
        fingerprint=_fingerprint,
        diff=_diff,
    )
    try:
        yield info
    finally:
        after = _fingerprint(real_root)
        database.get_default_data_dir = saved["database_dir"]
        storage_pkg.get_default_data_dir = saved["storage_dir"]
        if saved["env_had"]:
            os.environ["ZHIFAN_IPC_DATA_DIR"] = saved["env_old"]
        else:
            os.environ.pop("ZHIFAN_IPC_DATA_DIR", None)
        if after != baseline:
            pytest.fail(
                "TEST DATA ISOLATION VIOLATION: the repository data/ directory "
                f"({real_root}) changed during the test session.\n"
                + _diff(baseline, after)
                + "\nRefusing to pass the session. These are user-data files: "
                  "do NOT clean them up yourself - stop and report."
            )
