from __future__ import annotations

import json
import os
import stat
import time

import pytest

from app.services import secret_store
from app.services.secret_store import SecretStoreError

SECRET = "sk-test-credential-not-a-real-key"
TARGET = {"provider": "deepseek", "base_url": "https://api.deepseek.com/v1"}


def test_missing_store_returns_none(tmp_path) -> None:
    assert secret_store.load_secret(tmp_path / "secrets.json") is None
    assert secret_store.load_record(tmp_path / "secrets.json") is None


@pytest.mark.skipif(os.name != "nt", reason="DPAPI CurrentUser is Windows-only")
def test_dpapi_roundtrip_does_not_store_plaintext(tmp_path) -> None:
    path = tmp_path / "secrets.json"
    secret_store.save_secret(path, SECRET, TARGET)

    text = path.read_text(encoding="utf-8")
    payload = json.loads(text)

    assert payload["backend"] == secret_store.DPAPI_BACKEND
    assert payload["target"] == TARGET
    assert SECRET not in text
    assert payload["ciphertext"]
    record = secret_store.load_record(path)
    assert record is not None
    assert record.secret == SECRET
    assert record.target == TARGET


@pytest.mark.skipif(os.name != "nt", reason="DPAPI CurrentUser is Windows-only")
def test_corrupt_dpapi_ciphertext_fails_with_sanitized_error(tmp_path) -> None:
    path = tmp_path / "secrets.json"
    path.write_text(
        json.dumps(
            {
                "schemaVersion": secret_store.SCHEMA_VERSION,
                "backend": secret_store.DPAPI_BACKEND,
                "target": TARGET,
                "ciphertext": "not-base64!!",
            }
        ),
        encoding="utf-8", newline="\n",
    )

    with pytest.raises(SecretStoreError) as excinfo:
        secret_store.load_record(path)

    message = str(excinfo.value)
    assert SECRET not in message
    assert "not-base64" not in message


def test_file_backend_roundtrip_when_dpapi_unavailable(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(secret_store, "IS_WINDOWS", False)
    path = tmp_path / "secrets.json"

    secret_store.save_secret(path, SECRET, TARGET)
    payload = json.loads(path.read_text(encoding="utf-8"))

    assert payload["backend"] == secret_store.FILE_BACKEND
    assert payload["target"] == TARGET
    assert secret_store.load_secret(path) == SECRET
    if os.name == "posix":
        assert stat.S_IMODE(path.stat().st_mode) == 0o600


@pytest.mark.parametrize(
    "payload",
    [
        {"schemaVersion": 99, "backend": "dpapi-current-user", "ciphertext": "x"},
        {"schemaVersion": 1, "backend": "unknown", "target": TARGET, "secret": SECRET},
        {"schemaVersion": 1, "backend": "file-0600", "target": TARGET, "secret": ""},
        {"schemaVersion": 1, "backend": "file-0600", "secret": SECRET},
        {"schemaVersion": 1, "backend": "file-0600", "target": {"provider": ""}, "secret": SECRET},
    ],
)
def test_malformed_or_unknown_store_is_rejected(tmp_path, payload) -> None:
    path = tmp_path / "secrets.json"
    path.write_text(json.dumps(payload), encoding="utf-8", newline="\n")

    with pytest.raises(SecretStoreError):
        secret_store.load_record(path)


def test_invalid_utf8_store_is_a_sanitized_error(tmp_path) -> None:
    path = tmp_path / "secrets.json"
    path.write_bytes(b'{"schemaVersion": 1, "backend": "file-0600", "target": {"provider": "\xff"}}')

    with pytest.raises(SecretStoreError) as excinfo:
        secret_store.load_record(path)

    assert "credential file is unreadable" in str(excinfo.value)


def test_empty_secret_is_refused(tmp_path) -> None:
    with pytest.raises(SecretStoreError):
        secret_store.save_secret(tmp_path / "secrets.json", "", TARGET)


def test_failed_write_keeps_previous_credential(tmp_path, monkeypatch) -> None:
    path = tmp_path / "secrets.json"
    secret_store.save_secret(path, "previous-key", TARGET)

    def fail(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(secret_store, "write_private_text", fail)

    with pytest.raises(SecretStoreError):
        secret_store.save_secret(path, "replacement-key", TARGET)

    assert secret_store.load_secret(path) == "previous-key"


def test_stale_temp_file_is_removed_on_the_next_write(tmp_path) -> None:
    path = tmp_path / "secrets.json"
    stale = tmp_path / ".secrets.json.crash.tmp"
    stale.write_text("leftover", encoding="utf-8", newline="\n")
    # Only an old leftover is reclaimed: a fresh one may be an in-flight save.
    past = time.time() - (secret_store.STALE_TEMP_FILE_AGE_SECONDS + 60)
    os.utime(stale, (past, past))

    # R1-011: reading is pure, so the read keeps the leftover...
    assert secret_store.load_secret(path) is None
    assert stale.exists()

    # ...and the cleanup moved to the write path.
    secret_store.save_secret(path, SECRET, TARGET)

    assert not stale.exists()
