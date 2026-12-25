"""Protected storage for the Desktop LLM API key.

Windows uses DPAPI (CurrentUser) through ctypes, so the ciphertext is bound to
the current Windows logon and is stored outside the ordinary configuration
file. Other platforms keep the credential in a separate 0600 file; that is
filesystem permission protection, not encryption, and the docs say so.

A stored credential carries the provider target it belongs to. The config
service only uses it when that target still matches, so a failed or interrupted
save cannot silently attach a new key to an old service address.

No custom cryptography and no fixed key are used. Errors never include the
secret or its ciphertext.
"""

from __future__ import annotations

import base64
import ctypes
import ctypes.wintypes
import json
import os
import time
from dataclasses import dataclass
from pathlib import Path

from app.services.private_files import write_private_text

SCHEMA_VERSION = 1
DPAPI_BACKEND = "dpapi-current-user"
FILE_BACKEND = "file-0600"
IS_WINDOWS = os.name == "nt"

_CRYPTPROTECT_UI_FORBIDDEN = 0x1
_CRYPT32 = None


class SecretStoreError(RuntimeError):
    """Credential storage failure with a sanitized message."""


class EmptySecret(SecretStoreError):
    """The file is readable and well formed, but it stores no key value.

    This is not the same fact as "the file is missing or corrupt": nothing was
    ever saved under this reference, so the user's action is to enter a key, not
    to repair a key that already exists (#712). ``save_secret`` refuses to write
    this state for that reason; only an import from an older configuration
    leaves it behind.
    """


@dataclass(frozen=True)
class StoredSecret:
    secret: str
    target: dict[str, str]
    backend: str


class _DataBlob(ctypes.Structure):
    _fields_ = [
        ("cbData", ctypes.wintypes.DWORD),
        ("pbData", ctypes.POINTER(ctypes.c_char)),
    ]


def load_record(path: Path) -> StoredSecret | None:
    """Return the stored credential and its target, or None when absent.

    Pure read: it never creates, rewrites, or deletes a file. Cleaning up
    leftovers from an interrupted write is a write-path job (``save_secret`` /
    ``delete_secret``), because a GET that removed files would be a side effect
    of reading.
    """

    if not path.exists():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise SecretStoreError("credential file is unreadable") from exc
    if not isinstance(payload, dict) or payload.get("schemaVersion") != SCHEMA_VERSION:
        raise SecretStoreError("credential file has an unsupported format")

    target = _normalize_target(payload.get("target"))
    backend = payload.get("backend")
    if backend == DPAPI_BACKEND:
        if not IS_WINDOWS:
            raise SecretStoreError("credential file requires Windows DPAPI")
        secret = _dpapi_unprotect(payload.get("ciphertext"))
    elif backend == FILE_BACKEND:
        secret = payload.get("secret")
        if not isinstance(secret, str):
            raise SecretStoreError("credential file is malformed")
    else:
        raise SecretStoreError("credential file has an unknown backend")
    if not isinstance(secret, str) or not secret.strip():
        raise EmptySecret("credential file stores no key value")
    return StoredSecret(secret=secret, target=target, backend=backend)


def load_secret(path: Path) -> str | None:
    record = load_record(path)
    return None if record is None else record.secret


def save_secret(path: Path, secret: str, target: dict[str, str]) -> None:
    """Persist and verify one credential for an explicit provider target."""

    if not isinstance(secret, str) or not secret:
        raise SecretStoreError("refusing to store an empty credential")
    normalized_target = _normalize_target(target)
    # Explicit cleanup point: the leftover belongs to a failed write, and a
    # write is the only place that may remove it (a read must not).
    _cleanup_stale_temp_files(path)
    if IS_WINDOWS:
        payload = {
            "schemaVersion": SCHEMA_VERSION,
            "backend": DPAPI_BACKEND,
            "target": normalized_target,
            "ciphertext": _dpapi_protect(secret),
        }
    else:
        payload = {
            "schemaVersion": SCHEMA_VERSION,
            "backend": FILE_BACKEND,
            "target": normalized_target,
            "secret": secret,
        }
    try:
        write_private_text(path, json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
    except OSError as exc:
        raise SecretStoreError("credential file could not be written") from exc
    stored = load_record(path)
    if stored is None or stored.secret != secret or stored.target != normalized_target:
        raise SecretStoreError("stored credential could not be verified")


def delete_secret(path: Path) -> None:
    _cleanup_stale_temp_files(path)
    try:
        path.unlink(missing_ok=True)
    except OSError as exc:
        raise SecretStoreError("credential file could not be removed") from exc


def _normalize_target(target: object) -> dict[str, str]:
    if not isinstance(target, dict):
        raise SecretStoreError("credential target is missing")
    provider = target.get("provider")
    base_url = target.get("base_url")
    if (
        not isinstance(provider, str)
        or not provider
        or not isinstance(base_url, str)
        or not base_url
    ):
        raise SecretStoreError("credential target is malformed")
    return {"provider": provider, "base_url": base_url}


# Only a temp file this old is treated as a leftover. write_private_text creates
# its temp file with mkstemp and replaces the target a moment later, so a fresh
# ``.{name}.*.tmp`` is most likely an in-flight write of another process:
# deleting it would make that writer fail between its write and its os.replace.
# Ten minutes is orders of magnitude longer than one small credential write,
# while still reclaiming real crash leftovers on the next save.
STALE_TEMP_FILE_AGE_SECONDS = 10 * 60


def _cleanup_stale_temp_files(path: Path) -> None:
    """Remove leftovers from a write interrupted by a crash.

    write_private_text writes through a same-directory temp file; a hard exit
    can leave that file behind. Removing it on the next write (``save_secret`` /
    ``delete_secret``) prevents a credential copy from lingering in the profile.

    Only files older than ``STALE_TEMP_FILE_AGE_SECONDS`` are removed: a younger
    temp file may belong to a concurrent save in another process, and unlinking
    it would break that save's ``os.replace``. No lock is taken - the age window
    is what separates "leftover" from "in flight".

    Never called from ``load_record``: reading the credential must not delete
    anything, even when the credential file itself is absent.
    """

    try:
        candidates = path.parent.glob(f".{path.name}.*.tmp")
    except OSError:
        return
    cutoff = time.time() - STALE_TEMP_FILE_AGE_SECONDS
    for candidate in candidates:
        try:
            if candidate.stat().st_mtime > cutoff:
                continue  # possibly an in-flight write; leave it alone
            candidate.unlink()
        except OSError:
            pass


def _crypt32():
    global _CRYPT32
    if not IS_WINDOWS:
        raise SecretStoreError("DPAPI is unavailable on this platform")
    if _CRYPT32 is None:
        lib = ctypes.WinDLL("crypt32", use_last_error=True)
        lib.CryptProtectData.argtypes = [
            ctypes.POINTER(_DataBlob),
            ctypes.c_wchar_p,
            ctypes.POINTER(_DataBlob),
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.wintypes.DWORD,
            ctypes.POINTER(_DataBlob),
        ]
        lib.CryptProtectData.restype = ctypes.c_int
        lib.CryptUnprotectData.argtypes = [
            ctypes.POINTER(_DataBlob),
            ctypes.POINTER(ctypes.c_wchar_p),
            ctypes.POINTER(_DataBlob),
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.wintypes.DWORD,
            ctypes.POINTER(_DataBlob),
        ]
        lib.CryptUnprotectData.restype = ctypes.c_int
        _CRYPT32 = lib
    return _CRYPT32


def _local_free(pointer) -> None:
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p
    kernel32.LocalFree(pointer)


def _input_blob(data: bytes) -> tuple[_DataBlob, ctypes.Array]:
    buffer = ctypes.create_string_buffer(data, len(data))
    blob = _DataBlob(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_char)))
    return blob, buffer


def _dpapi_protect(secret: str) -> str:
    data = secret.encode("utf-8")
    in_blob, _buffer = _input_blob(data)
    out_blob = _DataBlob()
    ok = _crypt32().CryptProtectData(
        ctypes.byref(in_blob),
        None,
        None,
        None,
        None,
        _CRYPTPROTECT_UI_FORBIDDEN,
        ctypes.byref(out_blob),
    )
    if not ok:
        raise SecretStoreError(f"DPAPI encryption failed (error {ctypes.get_last_error()})")
    try:
        ciphertext = ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        _local_free(out_blob.pbData)
    return base64.b64encode(ciphertext).decode("ascii")


def _dpapi_unprotect(ciphertext: object) -> str:
    if not isinstance(ciphertext, str) or not ciphertext:
        raise SecretStoreError("credential ciphertext is missing")
    try:
        data = base64.b64decode(ciphertext, validate=True)
    except (ValueError, TypeError) as exc:
        raise SecretStoreError("credential ciphertext is corrupt") from exc
    in_blob, _buffer = _input_blob(data)
    out_blob = _DataBlob()
    ok = _crypt32().CryptUnprotectData(
        ctypes.byref(in_blob),
        None,
        None,
        None,
        None,
        _CRYPTPROTECT_UI_FORBIDDEN,
        ctypes.byref(out_blob),
    )
    if not ok:
        raise SecretStoreError(f"DPAPI decryption failed (error {ctypes.get_last_error()})")
    try:
        plaintext = ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        _local_free(out_blob.pbData)
    try:
        return plaintext.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise SecretStoreError("credential plaintext is invalid") from exc
