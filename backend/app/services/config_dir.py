"""Where the desktop launcher keeps its local configuration.

``desktop_config_service`` binds the directory at import time because
``app.main`` imports it, so resolving it must never raise: the IPC worker would
die before it could answer ``/health``, and the shell would report only
"backend worker exited".

``Path.home()`` raises ``RuntimeError`` when neither ``USERPROFILE`` nor
``HOMEDRIVE``/``HOMEPATH`` is in the environment. An interactive desktop launch
always carries them, but service-like launchers and automation drivers do not.
The directory only holds optional desktop settings, so a missing home falls back
to a per-user app data root and says which one, instead of taking the local
service down with it.
"""

from __future__ import annotations

import logging
import os
import tempfile
from pathlib import Path

logger = logging.getLogger(__name__)

#: Directory name under the resolved home (or fallback root).
CONFIG_DIRNAME = ".zhifan"
#: Directory name under an app-data root, where ``.zhifan`` would be hidden.
APP_DATA_DIRNAME = "zhifan"


def _fallback_config_root() -> Path:
    """Per-user root used when the home directory cannot be resolved."""
    for name in ("LOCALAPPDATA", "XDG_CONFIG_HOME"):
        raw = os.environ.get(name)
        if raw:
            return Path(raw) / APP_DATA_DIRNAME
    return Path(tempfile.gettempdir()) / APP_DATA_DIRNAME


def resolve_config_dir() -> Path:
    """Return the desktop config directory: ``~/.zhifan`` when home is known."""
    try:
        return Path.home() / CONFIG_DIRNAME
    except (RuntimeError, OSError):
        fallback = _fallback_config_root()
        logger.warning(
            "Home directory unavailable; using %s for desktop config", fallback
        )
        return fallback


#: Desktop configuration directory, resolved once at import.
CONFIG_DIR = resolve_config_dir()
#: Desktop configuration file inside :data:`CONFIG_DIR`.
CONFIG_FILE = CONFIG_DIR / "config.json"
