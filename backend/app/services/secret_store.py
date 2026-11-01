"""Protected storage for the Desktop LLM API key.

Windows uses DPAPI (CurrentUser) through ctypes, so the ciphertext is bound to
the current Windows logon and is stored outside the ordinary configuration
file. Other platforms keep the credential in a separate 0600 file; that is
filesystem permission protection, not encryption, and the docs say so.

No custom cryptography and no fixed key are used. Errors never include the
secret or its ciphertext.
"""

from __future__ import annotations

import base64
import ctypes
import ctypes.wintypes
import json
import os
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


class _DataBlob(ctypes.Structure):
    _fields_ = [
        ("cbData", ctypes.wintypes.DWORD),
        ("pbData", ctypes.POINTER(ctypes.c_char)),
    ]


def load_secret(path: Path) -> str | None:
    """Return the stored secret, or None when the store does not exist."""

    _cleanup_stale_temp_files(path)
    if not path.exists():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise SecretStoreError("credential file is unreadable") from exc
    if not isinstance(payload, dict) or payload.get("schemaVersion") != SCHEMA_VERSION:
        raise SecretStoreError("credential file has an unsupported format")

    backend = payload.get("backend")
    if backend == DPAPI_BACKEND:
        if not IS_WINDOWS:
            raise SecretStoreError("credential file requires Windows DPAPI")
        return _dpapi_unprotect(payload.get("ciphertext"))
    if backend == FILE_BACKEND:
        secret = payload.get("secret")
        if not isinstance(secret, str) or not secret:
            raise SecretStoreError("credential file is malformed")
        return secret
    raise SecretStoreError("credential file has an unknown backend")


def save_secret(path: Path, secret: str) -> None:
    """Persist and verify one secret, replacing any previous credential."""

    if not isinstance(secret, str) or not secret:
        raise SecretStoreError("refusing to store an empty credential")
    _cleanup_stale_temp_files(path)
    if IS_WINDOWS:
        payload = {
            "schemaVersion": SCHEMA_VERSION,
            "backend": DPAPI_BACKEND,
            "ciphertext": _dpapi_protect(secret),
        }
    else:
        payload = {
            "schemaVersion": SCHEMA_VERSION,
            "backend": FILE_BACKEND,
            "secret": secret,
        }
    try:
        write_private_text(path, json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
    except OSError as exc:
        raise SecretStoreError("credential file could not be written") from exc
    if load_secret(path) != secret:
        raise SecretStoreError("stored credential could not be verified")


def delete_secret(path: Path) -> None:
    _cleanup_stale_temp_files(path)
    try:
        path.unlink(missing_ok=True)
    except OSError as exc:
        raise SecretStoreError("credential file could not be removed") from exc


def _cleanup_stale_temp_files(path: Path) -> None:
    """Remove leftovers from a write interrupted by a crash.

    write_private_text writes through a same-directory temp file; a hard exit
    can leave that file behind. Removing it on the next access prevents a
    credential copy from lingering in the profile.
    """

    try:
        candidates = path.parent.glob(f".{path.name}.*.tmp")
    except OSError:
        return
    for candidate in candidates:
        try:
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
