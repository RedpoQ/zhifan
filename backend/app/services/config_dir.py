"""Where the desktop launcher keeps its local configuration and credentials.

``desktop_config_service`` binds the directory at import time because
``app.main`` imports it, so resolving it must never raise: the IPC worker would
die before it could answer ``/health``, and the shell would report only
"backend worker exited".

``Path.home()`` raises ``RuntimeError`` when neither ``USERPROFILE`` nor
``HOMEDRIVE``/``HOMEPATH`` is in the environment. An interactive desktop launch
always carries them, but service-like launchers and automation drivers do not.

Resolution is **sticky**, not "whatever is reachable right now". The candidate
set is fixed and the first directory that already exists wins, so a launch that
could not resolve a home directory and a later launch that can both read the
same settings. Choosing purely by reachability would give the second launch a
different directory, and the user would see their settings disappear.

Candidates, in order:

1. ``<home>/.zhifan`` when the home directory resolves **and** that directory
   exists;
2. ``<app data>/zhifan`` when the app data root resolves **and** that directory
   exists;
3. ``<home>/.zhifan`` when the home directory resolves;
4. ``<app data>/zhifan`` when it does not.

The app data root is ``%LOCALAPPDATA%`` (Windows) or ``$XDG_CONFIG_HOME``. A
temporary directory is deliberately **not** a candidate: configuration and
credentials must not live somewhere the OS may delete.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path

logger = logging.getLogger(__name__)

#: Directory name under the resolved home directory.
CONFIG_DIRNAME = ".zhifan"
#: Directory name under an app-data root, where ``.zhifan`` would be hidden.
APP_DATA_DIRNAME = "zhifan"
#: Directory name of the Agent provider credentials inside the config directory.
AGENT_CREDENTIALS_DIRNAME = "agent-providers"

#: Marker used when no per-user root can be resolved at all. Its parent is the
#: null device, so a write fails immediately instead of quietly landing in a
#: directory the OS is allowed to delete. No settings are stored there.
UNAVAILABLE_CONFIG_DIR = Path(os.devnull) / CONFIG_DIRNAME


class ConfigDirUnavailable(RuntimeError):
    """Neither a home directory nor a per-user app data root resolves."""


def _home_dir() -> Path | None:
    # ``HOME=""`` is present but empty, and Python then resolves ``~`` to the
    # filesystem root on POSIX (not to the current directory), which would put
    # the configuration in ``/.zhifan``. Treat it as missing instead.
    if os.name == "posix" and os.environ.get("HOME") == "":
        return None
    try:
        home = Path.home()
    except (RuntimeError, OSError):
        return None
    # A relative root (``Path('')`` for an empty home) is not a home directory.
    return home if home.is_absolute() else None


def _app_data_root() -> Path | None:
    for name in ("LOCALAPPDATA", "XDG_CONFIG_HOME"):
        raw = os.environ.get(name, "").strip()
        if not raw:
            continue
        root = Path(raw)
        if root.is_absolute():
            return root
    return None


def candidate_config_dirs() -> tuple[Path, ...]:
    """Return every config directory this machine may use, in fixed order."""
    home = _home_dir()
    app_data = _app_data_root()
    candidates: list[Path] = []
    if home is not None:
        candidates.append(home / CONFIG_DIRNAME)
    if app_data is not None:
        candidates.append(app_data / APP_DATA_DIRNAME)
    return tuple(candidates)


def resolve_config_dir() -> Path:
    """Return the config directory, preferring one that already exists."""
    candidates = candidate_config_dirs()
    if not candidates:
        raise ConfigDirUnavailable(
            "no home directory and no app data root: desktop configuration has "
            "no stable location"
        )
    for candidate in candidates:
        if candidate.is_dir():
            if candidate != candidates[0]:
                logger.warning(
                    "Desktop config directory resolved to the existing %s", candidate
                )
            return candidate
    return candidates[0]


def _import_time_config_dir() -> Path:
    try:
        return resolve_config_dir()
    except ConfigDirUnavailable:
        # Import must not raise; say loudly that this process has no config.
        logger.error(
            "Desktop configuration is unavailable for this process (%s); "
            "settings will not persist",
            UNAVAILABLE_CONFIG_DIR,
        )
        return UNAVAILABLE_CONFIG_DIR


def agent_credentials_dir() -> Path:
    """Provider credential directory, derived from the one config root."""
    return CONFIG_DIR / AGENT_CREDENTIALS_DIRNAME


#: Desktop configuration directory, resolved once at import.
CONFIG_DIR = _import_time_config_dir()
#: Desktop configuration file inside :data:`CONFIG_DIR`.
CONFIG_FILE = CONFIG_DIR / "config.json"
