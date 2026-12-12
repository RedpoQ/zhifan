"""R1-011: reading the credential must not delete anything.

``secret_store.load_record`` used to call ``_cleanup_stale_temp_files`` before
even checking whether the credential file existed, so ``GET /api/desktop/config``
and ``/config/status`` removed ``.secrets.json.<pid>.tmp`` leftovers. Cleanup is
now a write-path job; these tests pin both the purity of the read and the
survival of the cleanup.

The write-path cleanup only removes temp files older than
``secret_store.STALE_TEMP_FILE_AGE_SECONDS``: a fresh one may be an in-flight
save in another process, and unlinking it would break that save's ``os.replace``.
"""

from __future__ import annotations

import json
import os
import random
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services import desktop_config_service, secret_store
from app.services import config_dir as config_dir_module

client = TestClient(app)
ENV_NAMES = (
    "DEEPSEEK_API_KEY",
    "DEEPSEEK_BASE_URL",
    "DEEPSEEK_MODEL",
    "ZHIFAN_LLM_API_KEY",
    "ZHIFAN_LLM_BASE_URL",
    "ZHIFAN_LLM_MODEL",
    "ZHIFAN_LLM_ENABLED",
)
TARGET = {"provider": "deepseek", "base_url": "https://a.example/v1"}


@pytest.fixture(autouse=True)
def isolated_desktop_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Point the service at a throwaway config directory; never the real one."""
    config_dir = tmp_path / ".zhifan"
    config_file = config_dir / "config.json"
    monkeypatch.setattr(config_dir_module, "CONFIG_DIR", config_dir)
    for name in ENV_NAMES:
        monkeypatch.delenv(name, raising=False)
    config_dir.mkdir(parents=True, exist_ok=True)
    return config_file


def _secret_path() -> Path:
    return desktop_config_service._secret_file_path()


def _write_migrated_config() -> None:
    """A config whose key lives in the secret store, so reads load it."""
    config_dir_module.config_file().write_text(
        json.dumps({"llm": {"api_key": "", "base_url": TARGET["base_url"]}}),
        encoding="utf-8", newline="\n",
    )


def _stale_temp_file(age_seconds: float = 0.0) -> Path:
    """A ``write_private_text`` temp file, optionally aged with ``os.utime``."""
    leftover = _secret_path().parent / f".{_secret_path().name}.4242.tmp"
    leftover.write_text('{"schemaVersion": 1, "partial": ', encoding="utf-8", newline="\n")
    if age_seconds:
        past = time.time() - age_seconds
        os.utime(leftover, (past, past))
    return leftover


def _long_stale() -> float:
    """Comfortably beyond the cleanup age threshold."""
    return secret_store.STALE_TEMP_FILE_AGE_SECONDS + 3600


def _fingerprint(path: Path) -> tuple[bool, bytes, int]:
    if not path.exists():
        return (False, b"", 0)
    return (True, path.read_bytes(), path.stat().st_mtime_ns)


# ---------------------------------------------------------------------------
# Reads leave the leftover alone
# ---------------------------------------------------------------------------


def test_get_config_and_status_keep_the_stale_temp_file() -> None:
    _write_migrated_config()
    secret_store.save_secret(_secret_path(), "sk-live-secret", TARGET)
    leftover = _stale_temp_file(_long_stale())
    before = _fingerprint(leftover)
    secret_before = _fingerprint(_secret_path())

    config_response = client.get("/api/desktop/config")
    status_response = client.get("/api/desktop/config/status")

    assert config_response.status_code == 200, config_response.text
    # Projected from the provider configuration, not from the legacy file, so the
    # migrated key no longer makes this read say "configured" (intentional).
    assert config_response.json()["llm"]["has_api_key"] is False
    assert status_response.status_code == 200, status_response.text
    # The leftover and the credential are untouched: reads do not delete.
    assert leftover.exists()
    assert _fingerprint(leftover) == before
    assert _fingerprint(_secret_path()) == secret_before


def test_load_record_keeps_the_stale_temp_file_when_the_credential_is_absent() -> None:
    """The audit's case: cleanup ran before the exists() check."""
    leftover = _stale_temp_file(_long_stale())
    before = _fingerprint(leftover)
    assert not _secret_path().exists()

    assert secret_store.load_record(_secret_path()) is None
    assert secret_store.load_secret(_secret_path()) is None

    assert leftover.exists()
    assert _fingerprint(leftover) == before


def test_load_record_keeps_the_stale_temp_file_when_the_credential_exists() -> None:
    secret_store.save_secret(_secret_path(), "sk-live-secret", TARGET)
    leftover = _stale_temp_file(_long_stale())
    before = _fingerprint(leftover)

    record = secret_store.load_record(_secret_path())

    assert record is not None and record.secret == "sk-live-secret"
    assert leftover.exists()
    assert _fingerprint(leftover) == before


# ---------------------------------------------------------------------------
# The age threshold: a concurrent save's temp file must survive
# ---------------------------------------------------------------------------


def test_fresh_temp_file_survives_a_concurrent_save() -> None:
    """Regression for the write-write race the write-path cleanup introduced.

    Another process creates its temp file with mkstemp and is about to
    os.replace() it; if our save unlinked it, that save would fail.
    """
    fresh = _stale_temp_file()  # mtime is "now"
    before = _fingerprint(fresh)

    secret_store.save_secret(_secret_path(), "sk-our-secret", TARGET)

    assert fresh.exists()
    assert _fingerprint(fresh) == before
    # Our own save still succeeded.
    assert secret_store.load_secret(_secret_path()) == "sk-our-secret"


# ---------------------------------------------------------------------------
# The write path still cleans it up
# ---------------------------------------------------------------------------


def test_aged_temp_file_is_removed_by_save_secret() -> None:
    leftover = _stale_temp_file(_long_stale())

    secret_store.save_secret(_secret_path(), "sk-new-secret", TARGET)

    assert not leftover.exists()
    record = secret_store.load_record(_secret_path())
    assert record is not None and record.secret == "sk-new-secret"


def test_delete_secret_removes_the_stale_temp_file() -> None:
    secret_store.save_secret(_secret_path(), "sk-live-secret", TARGET)
    leftover = _stale_temp_file(_long_stale())

    secret_store.delete_secret(_secret_path())

    assert not leftover.exists()
    assert not _secret_path().exists()


def test_saving_the_desktop_config_removes_the_stale_temp_file() -> None:
    """The legacy writer still cleans up, and the API no longer reaches it.

    ``PUT /api/desktop/config`` refuses an ``llm`` body (``llm_config_moved``),
    so the write-path cleanup is exercised through the service that the legacy
    startup migration still uses. Keeping the assertion at both levels documents
    which one exists: a request may not write the retired section at all.
    """
    _write_migrated_config()
    leftover = _stale_temp_file(_long_stale())

    refused = client.put(
        "/api/desktop/config",
        json={"llm": {"provider": "deepseek", "api_key": "sk-put-secret"}},
    )
    assert refused.status_code == 409
    assert refused.json()["detail"]["code"] == "llm_config_moved"

    desktop_config_service.save_config(
        desktop_config_service.DesktopConfigRequest(
            llm=desktop_config_service.LLMProviderConfigRequest(
                provider="deepseek", api_key="sk-put-secret"
            )
        )
    )

    assert not leftover.exists()
    assert secret_store.load_secret(_secret_path()) == "sk-put-secret"


def test_temp_cleanup_ignores_unrelated_files() -> None:
    """Only ``.{name}.*.tmp`` siblings are candidates, and only on a write."""
    _write_migrated_config()
    secret_store.save_secret(_secret_path(), "sk-live-secret", TARGET)
    unrelated = _secret_path().parent / "notes.tmp"
    unrelated.write_text("keep me", encoding="utf-8", newline="\n")

    client.get("/api/desktop/config")
    secret_store.save_secret(_secret_path(), "sk-next-secret", TARGET)

    assert unrelated.read_text(encoding="utf-8") == "keep me"
    assert os.path.exists(unrelated)



PROPERTY_SEED = 20261211


class _FrozenClock:
    """Stands in for the ``time`` module inside ``secret_store`` only."""

    def __init__(self, now: float) -> None:
        self._now = now

    def time(self) -> float:
        return self._now


def _fail(property_name: str, case: object) -> None:
    raise AssertionError(
        f"property {property_name} violated · seed={PROPERTY_SEED} · case={case!r}"
    )


def _cleanup_cases(count: int = 16) -> list[dict]:
    """Leftovers on both sides of the threshold, plus names that must not match."""

    rng = random.Random(PROPERTY_SEED)
    threshold = secret_store.STALE_TEMP_FILE_AGE_SECONDS
    ages = (
        0,
        1,
        threshold // 2,
        threshold - 1,
        threshold,
        threshold + 1,
        2 * threshold,
        7 * threshold,
    )
    cases = []
    for case_index in range(1, count + 1):
        files = []
        for age in rng.sample(ages, rng.randint(3, 5)):
            files.append((age, f".secrets.json.{rng.randint(1000, 9999)}.tmp"))
        extra = [
            (rng.choice(ages), "secrets.json.4242.tmp"),
            (rng.choice(ages), ".other.json.4242.tmp"),
            (rng.choice(ages), ".secrets.json.tmp"),
        ]
        cases.append({"caseIndex": case_index, "tempFiles": files, "extra": extra})
    return cases


def _stale_temp_files(path: Path, entries: list[tuple[float, str]], frozen: float) -> None:
    for age, name in entries:
        leftover = path.parent / name
        leftover.write_text('{"schemaVersion": 1, "partial": ', encoding="utf-8", newline="\n")
        stamp = frozen - age
        os.utime(leftover, (stamp, stamp))


def test_temp_cleanup_reclaims_only_what_is_past_the_safety_window(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A temp file is removed exactly when its age reaches the threshold."""

    frozen = 1_800_000_000.0
    threshold = secret_store.STALE_TEMP_FILE_AGE_SECONDS
    monkeypatch.setattr(secret_store, "time", _FrozenClock(frozen))
    kept = removed = 0

    for case in _cleanup_cases():
        target = tmp_path / f"case-{case['caseIndex']}" / "secrets.json"
        target.parent.mkdir(parents=True)
        _stale_temp_files(target, case["tempFiles"], frozen)
        _stale_temp_files(target, case["extra"], frozen)

        secret_store._cleanup_stale_temp_files(target)

        for age, name in case["tempFiles"]:
            exists = (target.parent / name).exists()
            should_remove = frozen - age <= frozen - threshold
            if exists == should_remove:
                _fail(
                    "a temp file is reclaimed exactly at the age threshold",
                    {**case, "age": age, "name": name, "threshold": threshold,
                     "exists": exists},
                )
            kept += 0 if should_remove else 1
            removed += 1 if should_remove else 0
        for age, name in case["extra"]:
            if not (target.parent / name).exists():
                _fail(
                    "only .<name>.*.tmp siblings are candidates",
                    {**case, "age": age, "name": name},
                )

    if not kept or not removed:
        raise AssertionError(
            f"property domain is vacuous · seed={PROPERTY_SEED} · kept={kept} removed={removed}"
        )


def test_save_secret_applies_the_same_window(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The write-path cleanup is where the rule runs, not only a helper call."""

    frozen = 1_800_000_000.0
    threshold = secret_store.STALE_TEMP_FILE_AGE_SECONDS
    monkeypatch.setattr(secret_store, "time", _FrozenClock(frozen))

    for case in _cleanup_cases(count=8):
        target = tmp_path / f"save-{case['caseIndex']}" / "secrets.json"
        target.parent.mkdir(parents=True)
        _stale_temp_files(target, case["tempFiles"], frozen)

        secret_store.save_secret(target, "sk-property-secret", TARGET)

        for age, name in case["tempFiles"]:
            exists = (target.parent / name).exists()
            should_remove = frozen - age <= frozen - threshold
            if exists == should_remove:
                _fail(
                    "save_secret reclaims exactly past the threshold",
                    {**case, "age": age, "name": name, "threshold": threshold,
                     "exists": exists},
                )
        if secret_store.load_secret(target) != "sk-property-secret":
            _fail("the save still commits its own secret", case)
