"""Guards that a backend test session can never write the repository data/ root.

These tests are deliberately self-contained: they compute the "real" default
root straight from ``database.__file__`` and read the app's currently resolved
root directly.  That means they still produce clean *assertion failures* (not
fixture-resolution errors) when the isolation fixture in ``conftest.py`` is
removed -- which is the mutation check for this change.

I1  app-resolved data root != backend/../data
I2  a real DB write lands in the isolated (temp) root and leaves a data file
I3  the real data/ file set + mtimes are unchanged across that write
I4  a subprocess that boots the app inherits the same isolated root
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from contextlib import closing
from pathlib import Path

from app.storage import database
from tests.env_isolation import isolated_test_data_directory


def _real_root() -> Path:
    # The one true default resolution point: app/storage/database.py:14 uses
    # Path(__file__).resolve().parents[3] / "data"  == backend/../data.
    return Path(database.__file__).resolve().parents[3] / "data"


def _fingerprint(root: Path):
    """Directory set + per-file (size, mtime_ns, sha256)."""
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


def _file_names(root: Path) -> set[str]:
    if not root.exists():
        return set()
    return {str(p.relative_to(root)) for p in root.rglob("*") if p.is_file()}


def _remove_new_files(root: Path, before: set[str]) -> None:
    """Remove ONLY files this probe created; never touch pre-existing data."""
    for name in _file_names(root) - before:
        try:
            (root / name).unlink()
        except OSError:
            pass


def _write_via_default_root() -> Path:
    """A genuine write through the default resolution path (the #116 pattern)."""
    db = database.get_default_database_path()
    database.init_database(db)
    with closing(database.get_connection(db)) as conn:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS test_data_isolation_probe "
            "(id INTEGER PRIMARY KEY, note TEXT)"
        )
        conn.execute(
            "INSERT INTO test_data_isolation_probe (note) VALUES (?)", ("probe",)
        )
        conn.commit()
    return db


# --- I1 --------------------------------------------------------------------
def test_I1_app_resolves_an_isolated_root_not_repo_data():
    resolved = database.get_default_data_dir().resolve()
    real = _real_root().resolve()
    assert resolved != real, (
        "I1: the app resolved the repository backend/../data root; "
        "session isolation is NOT active"
    )
    assert database.get_default_database_path().resolve() == (
        resolved / "index" / "zhifan.sqlite3"
    ), "I1: the derived DB path is not under the isolated root"


# --- I2 --------------------------------------------------------------------
def test_I2_writes_land_in_the_isolated_root():
    real = _real_root()
    before = _file_names(real)
    try:
        db = _write_via_default_root()
        root = database.get_default_data_dir().resolve()
        assert root != real.resolve(), (
            "I2: the write used the repository data/ root instead of an isolated root"
        )
        assert db.is_file() and db.stat().st_size > 0, (
            "I2: no database file was produced by the write"
        )
        assert any(
            p.suffix == ".sqlite3" for p in root.rglob("*") if p.is_file()
        ), "I2: the isolated root contains no data file"
        assert (root / "TEST_DATA_ISOLATION_MARKER.txt").is_file(), (
            "I2: isolated root has no traceability marker"
        )
    finally:
        _remove_new_files(real, before)


# --- I3 --------------------------------------------------------------------
def test_I3_real_data_fingerprint_unchanged():
    real = _real_root()
    before = _fingerprint(real)
    names_before = _file_names(real)
    try:
        _write_via_default_root()
        after = _fingerprint(real)
        assert after == before, (
            "I3: repository data/ changed during a DB write:\n"
            + _diff(before, after)
        )
    finally:
        _remove_new_files(real, names_before)


# --- I4 --------------------------------------------------------------------
def test_I4_subprocess_inherits_the_same_isolated_root():
    # There IS a subprocess path that boots the app: `python -m app.ipc_worker`.
    # Its _install_test_data_dir() reads ZHIFAN_IPC_DATA_DIR (inherited from the
    # pytest process env via os.environ) and redirects the default root.  The
    # helper HTTP servers (ai_learning_server.py / reading_server.py) instead
    # use isolated_test_data_directory and are separately isolated, so this
    # check targets the real app subprocess entry point.
    real = _real_root().resolve()
    in_process = database.get_default_data_dir().resolve()
    code = (
        "import json, os\n"
        "from app import ipc_worker\n"
        "ipc_worker._install_test_data_dir()\n"
        "from app.storage import database\n"
        "print(json.dumps({'env': os.environ.get('ZHIFAN_IPC_DATA_DIR'),"
        " 'root': str(database.get_default_data_dir()),"
        " 'db': str(database.get_default_database_path())}))\n"
    )
    backend_dir = str(Path(database.__file__).resolve().parents[2])
    env = os.environ.copy()                       # inherits the isolation env var
    env["PYTHONPATH"] = backend_dir + os.pathsep + env.get("PYTHONPATH", "")
    proc = subprocess.run(
        [sys.executable, "-c", code],
        cwd=backend_dir,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert proc.returncode == 0, f"I4: subprocess failed:\n{proc.stderr}"
    info = json.loads(proc.stdout.strip().splitlines()[-1])
    assert info["env"] is not None, (
        "I4: ZHIFAN_IPC_DATA_DIR was not exported to subprocesses"
    )
    assert Path(info["env"]).resolve() == in_process, (
        "I4: env var does not point at the in-process isolated root"
    )
    assert Path(info["root"]).resolve() == in_process, (
        "I4: subprocess did not inherit the SAME isolated root"
    )
    assert Path(info["root"]).resolve() != real, (
        "I4: subprocess resolved the repository data/ root (isolation lost)"
    )


def test_I6_subprocess_env_isolates_without_helper_call(tmp_path: Path):
    backend_dir = str(Path(database.__file__).resolve().parents[2])
    isolated = tmp_path / "isolated-data"
    code = (
        "import json\n"
        "from app.storage import database\n"
        "print(json.dumps({'root': str(database.get_default_data_dir()),"
        " 'db': str(database.get_default_database_path())}))\n"
    )
    env = os.environ.copy()
    env["PYTHONPATH"] = backend_dir + os.pathsep + env.get("PYTHONPATH", "")
    env["ZHIFAN_IPC_DATA_DIR"] = str(isolated)
    proc = subprocess.run(
        [sys.executable, "-c", code],
        cwd=backend_dir,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert proc.returncode == 0, f"I6: subprocess failed:\n{proc.stderr}"
    info = json.loads(proc.stdout.strip().splitlines()[-1])
    assert Path(info["root"]).resolve() == isolated.resolve(), (
        "I6: ZHIFAN_IPC_DATA_DIR was ignored without the helper call"
    )
    assert Path(info["db"]).resolve() == (isolated / "index" / "zhifan.sqlite3").resolve()


def test_I7_subprocess_env_rejects_formal_data_root():
    backend_dir = str(Path(database.__file__).resolve().parents[2])
    code = "from app.storage import database; print(database.get_default_data_dir())"
    env = os.environ.copy()
    env["PYTHONPATH"] = backend_dir + os.pathsep + env.get("PYTHONPATH", "")
    env["ZHIFAN_IPC_DATA_DIR"] = str(_real_root().resolve())
    proc = subprocess.run(
        [sys.executable, "-c", code],
        cwd=backend_dir,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert proc.returncode != 0, "I7: formal data root was accepted"
    assert "must not point" in proc.stderr, proc.stderr


def test_I8_subprocess_env_rejects_relative_data_root():
    backend_dir = str(Path(database.__file__).resolve().parents[2])
    code = "from app.storage import database; print(database.get_default_data_dir())"
    env = os.environ.copy()
    env["PYTHONPATH"] = backend_dir + os.pathsep + env.get("PYTHONPATH", "")
    env["ZHIFAN_IPC_DATA_DIR"] = ".logs/relative-data"
    proc = subprocess.run(
        [sys.executable, "-c", code],
        cwd=backend_dir,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert proc.returncode != 0, "I8: relative data root was accepted"
    assert "absolute path" in proc.stderr, proc.stderr


# --- I5 --------------------------------------------------------------------
def test_I5_standalone_server_data_stays_under_worktree_logs():
    repo_root = Path(__file__).resolve().parents[2]
    with isolated_test_data_directory("isolation-probe-") as root:
        resolved = root.resolve()
        assert resolved.is_relative_to((repo_root / ".logs" / "test-data").resolve())
        assert resolved != _real_root().resolve()
        assert resolved.is_dir()
    assert not resolved.exists()
