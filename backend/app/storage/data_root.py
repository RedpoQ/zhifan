"""Where the app keeps its data: the one place that decides the root.

Split out of ``database.py`` for two reasons. A file-size gate caps that module,
and "where storage lives" is a different question from "how the database is
opened". Keeping the rule here also lets the tests exercise the
installed/portable distinction without stubbing the seam the suite isolates.

An installed app keeps its data in the user profile because the NSIS uninstaller
removes the install directory outright (``RMDir /r "$INSTDIR"``), which would
delete a user's notes, review history and documents. A portable package has no
``Uninstall.exe`` and keeps its data beside itself, so copying the folder keeps
the data.
"""

from __future__ import annotations

import os
from pathlib import Path

#: What an NSIS install puts beside the executable. A portable package has none.
INSTALLED_MARKER = "Uninstall.exe"

#: The per-user directory an installed app keeps learning data in.
APP_DATA_DIR_NAME = "zhifan"


def package_root() -> Path:
    """The directory the app was unpacked into: `<root>/backend/app/storage`."""
    return Path(__file__).resolve().parents[3]


def installed_data_dir(root: Path | None = None) -> Path | None:
    """Where an installed app keeps its data, or ``None`` for a checkout or a portable package.

    The installer's uninstaller removes the install directory outright
    (``RMDir /r "$INSTDIR"`` in the generated NSIS script), so a database stored
    beside the executable is deleted by an uninstall - the user loses notes,
    review history and documents without asking for it. An installed app
    therefore keeps data under the user's roaming profile.

    A portable package has no ``Uninstall.exe`` and keeps its data beside
    itself, which is what makes "copy the folder, keep your data" true.
    """
    resolved_root = Path(root) if root is not None else package_root()
    try:
        if not (resolved_root / INSTALLED_MARKER).is_file():
            return None
    except OSError:
        return None
    appdata = os.environ.get("APPDATA", "").strip()
    base = Path(appdata) if appdata else Path.home() / "AppData" / "Roaming"
    return base / APP_DATA_DIR_NAME / "data"


def resolve_data_root(package_root: Path) -> Path:
    """The data root of a package directory, before any isolated override.

    Split out because the test suite replaces ``get_default_data_dir`` wholesale
    to isolate the checkout's ``data/``: the installed/portable distinction has
    to stay testable through a seam that isolation does not stub out.
    """
    installed = installed_data_dir(package_root)
    return installed if installed is not None else Path(package_root) / "data"


def infer_data_dir_from_db_path(db_path: Path) -> Path:
    """The data root that owns ``db_path`` (``<root>/index/zhifan.sqlite3``).

    Public because backup/restore has to copy the sibling file resources from the
    same root; it is a path rule, not a second source of truth for the layout.
    """
    if db_path.parent.name == "index":
        return db_path.parent.parent
    return db_path.parent




def resolve_data_root(package_root: Path) -> Path:
    """The data root of a package directory, before any isolated override.

    Split out because the test suite replaces ``get_default_data_dir`` wholesale
    to isolate the checkout's ``data/``: the installed/portable distinction has
    to stay testable through a seam that isolation does not stub out.
    """
    installed = installed_data_dir(package_root)
    return installed if installed is not None else Path(package_root) / "data"


def get_default_data_dir() -> Path:
    """Resolve the data root, honoring only an explicit isolated override.

    ``ZHIFAN_IPC_DATA_DIR`` is test-only. It must be absolute and must never
    point into the repository's real ``data/`` tree, so a launcher that forgets
    the IPC helper cannot silently fall back to user data.

    Without it, an installed app resolves into the user profile and everything
    else - a checkout, a portable package - beside the executable; see
    ``installed_data_dir`` for why the two differ.
    """
    default = package_root() / "data"
    raw = os.environ.get("ZHIFAN_IPC_DATA_DIR", "").strip()
    if not raw:
        return resolve_data_root(package_root())
    configured = Path(raw)
    if not configured.is_absolute():
        raise RuntimeError("ZHIFAN_IPC_DATA_DIR must be an absolute path")
    resolved = configured.resolve()
    real = default.resolve()
    if resolved == real or real in resolved.parents:
        raise RuntimeError(
            "ZHIFAN_IPC_DATA_DIR must not point into the repository data/ root"
        )
    return resolved


def get_default_database_path() -> Path:
    return get_default_data_dir() / "index" / "zhifan.sqlite3"


def ensure_storage_dirs(data_dir: Path | None = None) -> Path:
    storage_root = Path(data_dir) if data_dir is not None else get_default_data_dir()
    storage_root.mkdir(parents=True, exist_ok=True)
    (storage_root / "documents").mkdir(parents=True, exist_ok=True)
    (storage_root / "index").mkdir(parents=True, exist_ok=True)
    (storage_root / "wrong_questions").mkdir(parents=True, exist_ok=True)
    return storage_root


def infer_data_dir_from_db_path(db_path: Path) -> Path:
    """The data root that owns ``db_path`` (``<root>/index/zhifan.sqlite3``).

    Public because backup/restore has to copy the sibling file resources from the
    same root; it is a path rule, not a second source of truth for the layout.
    """
    if db_path.parent.name == "index":
        return db_path.parent.parent
    return db_path.parent


def deduplicate_roots(roots: list[Path], normalize) -> list[Path]:
    """Keep the first occurrence of each root, compared the way SQLite compares paths."""
    unique: list[Path] = []
    seen: set[str] = set()
    for root in roots:
        key = normalize(root)
        if key not in seen:
            seen.add(key)
            unique.append(root)
    return unique
