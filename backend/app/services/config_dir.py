"""Where the desktop launcher keeps its local configuration and credentials.

``desktop_config_service`` binds the directory at import time because
``app.main`` imports it, so resolving it must never raise: the IPC worker would
die before it could answer ``/health``, and the shell would report only
"backend worker exited".

``Path.home()`` raises ``RuntimeError`` when neither ``USERPROFILE`` nor
``HOMEDRIVE``/``HOMEPATH`` is in the environment. That is what a launch with a
reduced environment passes down — a service-like launcher, an automation
driver, or a shell that filters the block.

A missing variable does not mean the user has no profile. Windows still knows
the current user's profile folder, so when ``Path.home()`` cannot answer, ask
the operating system (:func:`os_profile_dir`): ``SHGetKnownFolderPath`` with
``FOLDERID_Profile``, then ``SHGetFolderPathW`` with ``CSIDL_PROFILE``; on POSIX
the ``pwd`` database. Both read the profile from the OS, not from the
environment, and return the **same** directory an ordinary launch would use.

That is the whole rule, and there is exactly one candidate: ``<home>/.zhifan``.
Configuration and Agent credentials are both derived from it, so a stripped
launch and a normal launch read one configuration instead of two. Nothing here
falls back to app data or a temporary directory: another root would be a second
configuration that the next launch does not read.

When neither the environment nor the OS names a home directory, the module
still imports (the worker must answer ``/health``) but the state is named:
:data:`CONFIG_DIR` is a sentinel that never exists and
:func:`ensure_config_dir` raises :class:`ConfigDirUnavailable`, so a write fails
by name instead of landing in a guessed directory.
"""

from __future__ import annotations

import logging
import os
import uuid
from pathlib import Path

logger = logging.getLogger(__name__)

#: Directory name under the resolved home directory.
CONFIG_DIRNAME = ".zhifan"
#: Directory name of the Agent provider credentials inside the config directory.
AGENT_CREDENTIALS_DIRNAME = "agent-providers"

#: ``FOLDERID_Profile`` — the current user's profile folder since Vista.
FOLDERID_PROFILE = "{5e6c858f-0e22-4760-9afe-ea3317b67173}"
#: ``CSIDL_PROFILE`` — the same folder through the pre-Vista entry point.
CSIDL_PROFILE = 0x0028
#: ``SHGFP_TYPE_CURRENT`` — read the current value, not the default one.
SHGFP_TYPE_CURRENT = 0

#: Marker used when no per-user root can be resolved at all. Its parent is the
#: null device, so a write fails immediately instead of quietly landing in a
#: directory the OS is allowed to delete. No settings are stored there.
UNAVAILABLE_CONFIG_DIR = Path(os.devnull) / CONFIG_DIRNAME


class ConfigDirUnavailable(RuntimeError):
    """No home directory resolves, so configuration has no stable location."""


def _guid_bytes(folder_id: str) -> bytes:
    """GUID in the little-endian layout ``ctypes`` structures expect."""
    return uuid.UUID(folder_id).bytes_le


def _windows_profile_dir() -> Path | None:
    """Ask Windows for the current user's profile folder.

    Neither entry point reads ``USERPROFILE``: the shell resolves the folder
    from the per-user profile registration and returns the same path an
    interactive logon uses. ``SHGetKnownFolderPath`` is the current API;
    ``SHGetFolderPathW`` is kept as the fallback for shells that predate it.
    """
    try:
        import ctypes
        from ctypes import wintypes
    except ImportError:  # pragma: no cover - not Windows
        return None

    class Guid(ctypes.Structure):
        _fields_ = [
            ("Data1", ctypes.c_uint32),
            ("Data2", ctypes.c_uint16),
            ("Data3", ctypes.c_uint16),
            ("Data4", ctypes.c_ubyte * 8),
        ]

    raw_guid = _guid_bytes(FOLDERID_PROFILE)
    folder_id = Guid(
        int.from_bytes(raw_guid[0:4], "little"),
        int.from_bytes(raw_guid[4:6], "little"),
        int.from_bytes(raw_guid[6:8], "little"),
        (ctypes.c_ubyte * 8)(*raw_guid[8:]),
    )

    try:
        shell32 = ctypes.WinDLL("shell32", use_last_error=True)
        ole32 = ctypes.WinDLL("ole32", use_last_error=True)
        shell32.SHGetKnownFolderPath.argtypes = [
            ctypes.POINTER(Guid),
            wintypes.DWORD,
            wintypes.HANDLE,
            ctypes.POINTER(ctypes.c_wchar_p),
        ]
        shell32.SHGetKnownFolderPath.restype = ctypes.c_long
        ole32.CoTaskMemFree.argtypes = [ctypes.c_void_p]
        resolved = ctypes.c_wchar_p()
        status = shell32.SHGetKnownFolderPath(
            ctypes.byref(folder_id), 0, None, ctypes.byref(resolved)
        )
        try:
            if status == 0 and resolved.value:
                return Path(resolved.value)
        finally:
            if resolved:
                ole32.CoTaskMemFree(resolved)
    except (AttributeError, OSError, ValueError):
        pass

    try:
        shell32 = ctypes.WinDLL("shell32", use_last_error=True)
        shell32.SHGetFolderPathW.argtypes = [
            wintypes.HWND,
            ctypes.c_int,
            wintypes.HANDLE,
            wintypes.DWORD,
            wintypes.LPWSTR,
        ]
        shell32.SHGetFolderPathW.restype = ctypes.c_long
        buffer = ctypes.create_unicode_buffer(wintypes.MAX_PATH)
        status = shell32.SHGetFolderPathW(
            None, CSIDL_PROFILE, None, SHGFP_TYPE_CURRENT, buffer
        )
        if status == 0 and buffer.value:
            return Path(buffer.value)
    except (AttributeError, OSError, ValueError):
        pass
    return None


def _posix_profile_dir() -> Path | None:
    """The ``pwd`` entry for this user, the POSIX answer to "where is home"."""
    try:
        import pwd
    except ImportError:  # pragma: no cover - Windows
        return None
    try:
        entry = pwd.getpwuid(os.getuid())
    except (KeyError, OSError):
        return None
    return Path(entry.pw_dir) if entry.pw_dir else None


def os_profile_dir() -> Path | None:
    """The current user's profile directory, read from the operating system.

    Independent of ``HOME``/``USERPROFILE``/``HOMEDRIVE``/``HOMEPATH``, so a
    launch with a reduced environment still finds the directory the user's
    settings are already in. ``None`` when the OS cannot answer either.
    """
    directory = _windows_profile_dir() if os.name == "nt" else _posix_profile_dir()
    if directory is None or not directory.is_absolute():
        return None
    return directory


def _env_home_dir() -> Path | None:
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


def home_dir() -> Path | None:
    """The home directory configuration lives under, environment first.

    The environment wins so that a launch can still point the configuration
    somewhere else explicitly (tests, portable runs). The OS profile is the
    answer when the environment does not name a home directory; on a normal
    interactive launch both name the same directory.
    """
    home = _env_home_dir()
    if home is not None:
        return home
    home = os_profile_dir()
    if home is not None:
        logger.warning(
            "PATH RESOLUTION: no home directory in the environment; using the "
            "operating system's profile directory %s",
            home,
        )
    return home


def resolve_config_dir() -> Path:
    """Return ``<home>/.zhifan``, the only configuration directory."""
    home = home_dir()
    if home is None:
        raise ConfigDirUnavailable(
            "no home directory: neither the environment nor the operating system "
            "names the current user's profile, so the desktop configuration has "
            "no stable location"
        )
    return home / CONFIG_DIRNAME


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


def ensure_config_dir(directory: Path | None = None) -> Path:
    """Create the configuration directory, or fail by name when it is absent.

    Passing the path the caller reads keeps the module-level constant and a
    caller's own binding in agreement. A genuine filesystem error (permissions,
    a file in the way) stays an ``OSError``; only "there is no root at all"
    becomes :class:`ConfigDirUnavailable`.
    """
    target = CONFIG_DIR if directory is None else directory
    if target == UNAVAILABLE_CONFIG_DIR:
        raise ConfigDirUnavailable(
            "desktop configuration directory is unavailable for this process; "
            "settings will not persist"
        )
    target.mkdir(parents=True, exist_ok=True)
    return target


def agent_credentials_dir() -> Path:
    """Provider credential directory, derived from the one config root."""
    return CONFIG_DIR / AGENT_CREDENTIALS_DIRNAME


def require_agent_credentials_dir() -> Path:
    """The credential directory, or :class:`ConfigDirUnavailable` by name.

    Reading asks :func:`agent_credentials_dir`, which may answer with the
    sentinel: the settings list still has to load in a process with no root.
    A caller about to **remove** a credential asks this one instead, because
    "nowhere to remove it from" is a fact it must stop on rather than turn into
    a success the user would read as "deleted".
    """
    if CONFIG_DIR == UNAVAILABLE_CONFIG_DIR:
        raise ConfigDirUnavailable(
            "desktop configuration directory is unavailable for this process, so "
            "the provider credential has no directory to be removed from"
        )
    return CONFIG_DIR / AGENT_CREDENTIALS_DIRNAME


#: Desktop configuration directory, resolved once at import.
CONFIG_DIR = _import_time_config_dir()
#: File name of the desktop configuration inside :data:`CONFIG_DIR`.
CONFIG_FILENAME = "config.json"


def config_file(directory: Path | None = None) -> Path:
    """The desktop configuration file, derived from the config root on each call.

    There used to be a ``CONFIG_FILE = CONFIG_DIR / "config.json"`` constant
    here. It froze the *real* path at import, so a process that moved
    ``CONFIG_DIR`` (the backend test session does, to keep the developer's
    ``~/.zhifan`` untouched) still wrote the real file through the constant.
    Deriving it per call keeps one root with one answer.
    """
    return (CONFIG_DIR if directory is None else directory) / CONFIG_FILENAME
