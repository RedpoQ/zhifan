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
* points ``HOME``/``USERPROFILE`` at a temporary home, so a subprocess that
  boots the app resolves the *same* isolated config root instead of the
  developer's real ``~/.zhifan``,
* snapshots the fingerprints of both real roots -- the repository ``data/`` and
  the real per-user config root -- at session start and asserts both are
  unchanged at session end, failing the whole session with a printed diff.

The production change that came with this guard is one resolution point:
``desktop_config_service`` used to bind ``CONFIG_DIR``/``CONFIG_FILE`` by value
at import, so the redirected module constant never reached it and a test wrote
the developer's real ``~/.zhifan``. It now reads them through ``config_dir`` at
call time, and ``backend/tests/test_architecture_gate_config_root.py`` (G14)
keeps the next copy from appearing.
The data-dir resolution point was verified as a plain module-level function (there is
no ``Settings`` singleton and no ``ZHIFAN_DATA_DIR`` env var in the app):
``get_default_database_path()``, ``get_connection()``, ``ensure_storage_dirs()``,
``init_database()`` and ``app.main`` all resolve ``get_default_data_dir`` at
call time, so patching that one function (plus its by-value re-export in
``app.storage``) covers every in-process path.
"""
from __future__ import annotations

import importlib
import os
import sqlite3
import tempfile
import uuid
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.services import config_dir
from app.storage import database
from tests.isolation_fingerprint import assert_unchanged, diff, fingerprint

# Baselines are taken here, at import, and not inside the fixture. pytest imports
# a conftest before it collects test modules, so a module that writes the real
# user data while being imported (collection time) is still caught. Taking the
# snapshot in the fixture ran after that window.
_REAL_REPO_ROOT = Path(database.__file__).resolve().parents[3]
_REAL_DATA_ROOT = _REAL_REPO_ROOT / "data"
_REAL_CONFIG_ROOT = Path(config_dir.CONFIG_DIR)
_DATA_BASELINE = fingerprint(_REAL_DATA_ROOT)
_CONFIG_BASELINE = fingerprint(_REAL_CONFIG_ROOT)

_ORIGINAL_INIT_DATABASE = database.init_database
_TEMPLATE_DB: Path | None = None
_REAL_MIGRATION_MODULES = frozenset(
    {
        "test_answer_attempt_idempotency",
        "test_backup_offline",
        "test_backup_service",
        "test_database_wal_conversion",
        "test_document_recovery",
        "test_external_record_source_fields",
        "test_fsrs_persistence_upgrade",
        "test_goal_completion_confirmations",
        "test_note_external_sources",
    }
)
_REAL_MIGRATIONS = False


def pytest_runtest_setup(item) -> None:
    global _REAL_MIGRATIONS
    module = Path(str(getattr(item, "path", getattr(item, "fspath", "")))).stem
    _REAL_MIGRATIONS = (
        item.get_closest_marker("real_migrations") is not None
        or module in _REAL_MIGRATION_MODULES
    )


def _init_database_from_template(db_path=None, *args, **kwargs):
    """Build the schema once per session, then copy it for each test.

    ``init_database`` replays the baseline DDL and all 38 migrations every time it
    is called, and 158 test modules call it once per case. A case that only needs
    a usable database pays that ~80ms again every time, which is about a third of
    the whole backend run.

    The copy goes through SQLite's backup API rather than ``shutil.copyfile``: a
    database written in WAL mode leaves its newest pages in the ``-wal`` sidecar,
    and copying only the main file produces a file SQLite reports as malformed.

    A case marked ``real_migrations`` keeps the real path: replaying migrations
    is exactly what it asserts, so a copy would make it pass for the wrong reason. The replacement is bound at import, not inside a fixture: a test
    module does ``from app.storage import init_database`` while it is being
    imported, which is before any fixture runs, so patching later left every
    module holding the original function and changed nothing.
    """
    global _TEMPLATE_DB
    current = os.environ.get("PYTEST_CURRENT_TEST", "").lower()
    if _REAL_MIGRATIONS or db_path is None or "migration" in current or "layer_propert" in current:
        return _ORIGINAL_INIT_DATABASE(db_path, *args, **kwargs)
    target = Path(db_path)
    if target.exists():
        return _ORIGINAL_INIT_DATABASE(db_path, *args, **kwargs)
    if _TEMPLATE_DB is None or not _TEMPLATE_DB.exists():
        template_root = Path(database.get_default_data_dir())
        template_root.mkdir(parents=True, exist_ok=True)
        scratch_root = Path(tempfile.mkdtemp(dir=template_root))
        template = scratch_root / "template.sqlite3"
        _ORIGINAL_INIT_DATABASE(template)
        _TEMPLATE_DB = template
    target.parent.mkdir(parents=True, exist_ok=True)
    database.ensure_storage_dirs(database.infer_data_dir_from_db_path(target))
    source = sqlite3.connect(f"file:{_TEMPLATE_DB}?mode=ro", uri=True)
    copy = sqlite3.connect(str(target))
    try:
        source.backup(copy)
    finally:
        copy.close()
        source.close()
    return target

database.init_database = _init_database_from_template
_storage_module = importlib.import_module("app.storage")
_storage_module.init_database = _init_database_from_template

@pytest.fixture(scope="session", autouse=True)
def test_data_isolation():
    storage_pkg = importlib.import_module("app.storage")

    repo_root = _REAL_REPO_ROOT
    real_root = _REAL_DATA_ROOT
    baseline = _DATA_BASELINE                          # taken at conftest import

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

    # The per-user config root is a second real root: credentials and desktop
    # settings live under it. It is bound at import, so a module that copied the
    # constant by value keeps writing the real one (G14 forbids new copies, but
    # the fingerprint below is what proves nothing else did it).
    real_config_root = _REAL_CONFIG_ROOT
    config_baseline = _CONFIG_BASELINE                 # taken at conftest import

    # A subprocess that boots the app resolves the config root from the home
    # directory, not from ``config_dir.CONFIG_DIR``. Point home at the isolated
    # root for the whole session; subprocesses inherit ``os.environ``.
    isolated_home = temp_root / "home"
    isolated_home.mkdir(parents=True, exist_ok=True)

    def isolated_data_dir() -> Path:
        return temp_root

    # Inject at the true resolution point. Save originals for a clean restore.
    saved = {
        "database_dir": database.get_default_data_dir,
        "storage_dir": storage_pkg.get_default_data_dir,
        "config_dir": config_dir.CONFIG_DIR,
        "env_had": "ZHIFAN_IPC_DATA_DIR" in os.environ,
        "env_old": os.environ.get("ZHIFAN_IPC_DATA_DIR"),
    }
    database.get_default_data_dir = isolated_data_dir
    storage_pkg.get_default_data_dir = isolated_data_dir   # by-value re-export
    # Credentials resolve through ``config_dir.CONFIG_DIR`` (bound at import), not
    # through the DB root. A test that calls ``providers.create(credential=...)``
    # without patching it writes into the developer's real ~/.zhifan.
    config_dir.CONFIG_DIR = temp_root / "zhifan-home"
    # Process-level guard: subprocesses inherit os.environ by default; the IPC
    # worker reads this and re-points its own default root at the same dir.
    os.environ["ZHIFAN_IPC_DATA_DIR"] = str(temp_root)
    saved_home = {
        name: os.environ.get(name)
        for name in ("HOME", "USERPROFILE", "HOMEDRIVE", "HOMEPATH")
    }
    os.environ["HOME"] = str(isolated_home)
    os.environ["USERPROFILE"] = str(isolated_home)
    drive = isolated_home.drive
    os.environ["HOMEDRIVE"] = (drive.rstrip(":") or "/") if drive else str(isolated_home.anchor)
    os.environ["HOMEPATH"] = str(isolated_home).removeprefix(isolated_home.anchor)

    info = SimpleNamespace(
        temp_root=temp_root,
        real_root=real_root,
        real_config_root=real_config_root,
        isolated_home=isolated_home,
        baseline=baseline,
        fingerprint=fingerprint,
        diff=diff,
    )
    try:
        yield info
    finally:
        after = fingerprint(real_root)
        after_config = fingerprint(real_config_root)
        for name, value in saved_home.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value
        database.get_default_data_dir = saved["database_dir"]
        storage_pkg.get_default_data_dir = saved["storage_dir"]
        config_dir.CONFIG_DIR = saved["config_dir"]
        if saved["env_had"]:
            os.environ["ZHIFAN_IPC_DATA_DIR"] = saved["env_old"]
        else:
            os.environ.pop("ZHIFAN_IPC_DATA_DIR", None)
        try:
            assert_unchanged(baseline, after, real_root, "repository data/")
            assert_unchanged(
                config_baseline,
                after_config,
                real_config_root,
                "per-user config (~/.zhifan)",
            )
        except AssertionError as exc:
            pytest.fail(str(exc))
