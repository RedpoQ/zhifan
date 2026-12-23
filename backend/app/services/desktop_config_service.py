"""Desktop configuration service for the Tauri launcher."""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from hashlib import sha256
from pathlib import Path
from threading import RLock

import httpx

from app.models.desktop_config import (
    ConfigStatus,
    ConnectionTestResult,
    DesktopConfig,
    DesktopConfigRequest,
    DesktopConfigResponse,
    LLMProviderConfig,
    LLMProviderConfigRequest,
    MaskedLLMProviderConfig,
    ModelFetchResult,
    ProviderId,
    ProviderInfo,
)
from app.services import config_dir, secret_store
from app.services.config_dir import ensure_config_dir
from app.services.private_files import write_private_bytes, write_private_text
from app.services.provider_headers import request_headers

logger = logging.getLogger(__name__)

# Shared by sync route writers and async test completion. Never held across
# network I/O; nested read/merge/save calls use the same short critical section.
_CONFIG_LOCK = RLock()
_latest_connection_test_id: object | None = None


@dataclass(frozen=True)
class ConnectionTestIdentity:
    target: tuple[ProviderId, str]
    credential_digest: str = field(repr=False)
    test_id: object = field(repr=False)


PROVIDER_CATALOG: dict[ProviderId, ProviderInfo] = {
    "deepseek": ProviderInfo(
        id="deepseek",
        name="DeepSeek",
        default_base_url="https://api.deepseek.com/v1",
        default_model="deepseek-v4-flash",
        models=["deepseek-v4-flash", "deepseek-v4-pro"],
    ),
    "mimo": ProviderInfo(
        id="mimo",
        name="MiMo",
        default_base_url="https://api.xiaomimimo.com/v1",
        default_model="mimo-v2.5-pro",
        models=["mimo-v2.5-pro", "mimo-v2.5"],
    ),
}

def _ensure_config_dir() -> None:
    ensure_config_dir(config_dir.CONFIG_DIR)


def _sanitize_message(message: str, api_key: str) -> str:
    sanitized = message.strip()
    if api_key:
        sanitized = sanitized.replace(api_key, "***")
    return sanitized


def _masked_api_key(api_key: str) -> str | None:
    return "••••••••" if api_key.strip() else None


def _normalize_provider(provider: str) -> ProviderId:
    if provider not in PROVIDER_CATALOG:
        return "deepseek"
    return provider  # type: ignore[return-value]


def _normalize_llm_config(config: LLMProviderConfig) -> LLMProviderConfig:
    provider = _normalize_provider(config.provider)
    defaults = PROVIDER_CATALOG[provider]
    # Preserve explicitly saved model IDs, including legacy identifiers and
    # custom endpoints. Changing an existing choice requires an explicit edit.
    return LLMProviderConfig(
        provider=provider,
        api_key=config.api_key.strip(),
        base_url=(config.base_url.strip() or defaults.default_base_url).rstrip("/"),
        model=config.model.strip() or defaults.default_model,
        enabled=config.enabled,
        last_test_success=config.last_test_success,
        last_test_message=config.last_test_message,
    )


def _normalize_desktop_config(config: DesktopConfig) -> DesktopConfig:
    return DesktopConfig(
        llm=_normalize_llm_config(config.llm),
        backend_port=config.backend_port or 8010,
    )


def _credential_target(config: LLMProviderConfig) -> tuple[ProviderId, str]:
    normalized = _normalize_llm_config(config)
    return normalized.provider, normalized.base_url


def resolve_llm_config(current: LLMProviderConfig, request: LLMProviderConfigRequest) -> LLMProviderConfig:
    """Resolve request intent before any credential can be persisted or sent."""
    request_data = request.model_dump(exclude={"api_key"})
    request_data["provider"] = request.provider if "provider" in request.model_fields_set else current.provider
    request_data["base_url"] = request.base_url.strip() or (
        current.base_url if request_data["provider"] == current.provider else ""
    )
    request_data["model"] = request.model or current.model
    resolved = _normalize_llm_config(LLMProviderConfig(**request_data, api_key=""))
    if "api_key" in request.model_fields_set and request.api_key is None:
        return resolved
    incoming = (request.api_key or "").strip()
    if incoming:
        resolved.api_key = incoming
    elif _credential_target(current) == _credential_target(resolved):
        resolved.api_key = current.api_key.strip()
    return resolved


def _connection_target_changed(previous: LLMProviderConfig, current: LLMProviderConfig) -> bool:
    return (
        previous.provider != current.provider
        or previous.api_key != current.api_key
        or previous.base_url != current.base_url
        or previous.model != current.model
        or previous.enabled != current.enabled
    )


def list_providers() -> list[ProviderInfo]:
    return [PROVIDER_CATALOG["deepseek"], PROVIDER_CATALOG["mimo"]]


def get_provider_defaults(provider: str) -> ProviderInfo:
    return PROVIDER_CATALOG[_normalize_provider(provider)]


def _secret_file_path() -> Path:
    # Keep the credential beside the configuration so profile overrides of
    # config_file() isolates the credential file as well.
    return config_dir.config_file().parent / "secrets.json"


def _secret_target(llm: LLMProviderConfig) -> dict[str, str]:
    normalized = _normalize_llm_config(llm)
    return {"provider": normalized.provider, "base_url": normalized.base_url}


def _read_stored_secret(target: dict[str, str], *, strict: bool = False) -> str | None:
    """Read the stored credential for ``target``; never writes anything."""
    try:
        record = secret_store.load_record(_secret_file_path())
    except secret_store.SecretStoreError as exc:
        if strict:
            raise
        logger.warning("Desktop credential could not be loaded: %s", exc)
        return None
    if record is None:
        return None
    if record.target != target:
        logger.warning(
            "Desktop credential is bound to a different provider target; ignoring it"
        )
        return None
    return record.secret


def _upgrade_file_backend_secret(target: dict[str, str]) -> None:
    """Re-save a file-backend credential so Windows protects it with DPAPI.

    Moved out of the read path: the read must not write, so the upgrade runs as
    part of the explicit credential migration instead.
    """
    try:
        record = secret_store.load_record(_secret_file_path())
    except secret_store.SecretStoreError as exc:
        logger.warning("Desktop credential could not be loaded: %s", exc)
        return
    if record is None or record.target != target:
        return
    if not (secret_store.IS_WINDOWS and record.backend == secret_store.FILE_BACKEND):
        return
    try:
        secret_store.save_secret(_secret_file_path(), record.secret, record.target)
        logger.info("Desktop credential upgraded to DPAPI protection")
    except secret_store.SecretStoreError as exc:
        logger.warning("Desktop credential could not be upgraded: %s", exc)


def _write_config_file(config: DesktopConfig) -> None:
    data = config.model_dump()
    # The ordinary configuration never carries the credential.
    data["llm"]["api_key"] = ""
    write_private_text(config_dir.config_file(), json.dumps(data, ensure_ascii=False, indent=2) + "\n")


def _migrate_legacy_credential(config: DesktopConfig, target: dict[str, str]) -> str:
    """Move a plaintext key to protected storage, then blank the config copy.

    The secret is written and read back before the config is rewritten. If any
    step fails, the legacy plaintext stays intact and remains usable. A
    plaintext key in config.json always describes the current target, so it
    replaces any credential left by an earlier interrupted write.
    """

    legacy = config.llm.api_key.strip()
    if not legacy:
        return ""
    try:
        record = secret_store.load_record(_secret_file_path())
    except secret_store.SecretStoreError as exc:
        logger.warning("Desktop credential store is unreadable: %s", exc)
        record = None
    if not (record is not None and record.secret == legacy and record.target == target):
        try:
            secret_store.save_secret(_secret_file_path(), legacy, target)
            stored = secret_store.load_record(_secret_file_path())
            if stored is None or stored.secret != legacy or stored.target != target:
                raise secret_store.SecretStoreError("stored credential could not be verified")
        except secret_store.SecretStoreError as exc:
            logger.warning(
                "Desktop credential migration failed; keeping the existing config: %s", exc
            )
            return legacy
    if (
        record is not None
        and secret_store.IS_WINDOWS
        and record.backend == secret_store.FILE_BACKEND
    ):
        try:
            secret_store.save_secret(_secret_file_path(), legacy, target)
        except secret_store.SecretStoreError as exc:
            logger.warning("Desktop credential could not be upgraded: %s", exc)
    try:
        _write_config_file(config)
    except OSError as exc:
        logger.warning(
            "Desktop credential migration could not rewrite config; will retry: %s", exc
        )
    return legacy


@dataclass(frozen=True)
class _SecretFileSnapshot:
    existed: bool
    data: bytes | None


def _snapshot_secret_file() -> _SecretFileSnapshot | None:
    """Capture the raw credential file so a failed save can restore it.

    Raw bytes are used deliberately: an unreadable credential may still be
    recoverable later, so a failed replacement must not destroy it.
    """

    path = _secret_file_path()
    try:
        if not path.exists():
            return _SecretFileSnapshot(existed=False, data=None)
        return _SecretFileSnapshot(existed=True, data=path.read_bytes())
    except OSError as exc:
        logger.warning("Desktop credential could not be snapshotted for rollback: %s", exc)
        return None


def _restore_secret_snapshot(snapshot: _SecretFileSnapshot | None) -> None:
    if snapshot is None:
        return
    path = _secret_file_path()
    try:
        if not snapshot.existed:
            secret_store.delete_secret(path)
        elif snapshot.data is not None:
            write_private_bytes(path, snapshot.data)
    except (OSError, secret_store.SecretStoreError) as exc:
        logger.warning("Desktop credential rollback failed: %s", exc)


def _delete_secret_if_readable(*, force: bool) -> None:
    path = _secret_file_path()
    if not path.exists():
        return
    if not force:
        try:
            secret_store.load_record(path)
        except secret_store.SecretStoreError as exc:
            # Keep a credential we cannot read: it can be recoverable after a
            # transient permissions or DPAPI failure, and an ordinary settings
            # save is not an instruction to destroy it.
            logger.warning("Keeping an unreadable credential instead of deleting it: %s", exc)
            return
    try:
        secret_store.delete_secret(path)
    except secret_store.SecretStoreError as exc:
        logger.warning("Desktop credential could not be removed: %s", exc)
        raise


def _explicitly_clears_key(config: DesktopConfig | DesktopConfigRequest) -> bool:
    return (
        isinstance(config, DesktopConfigRequest)
        and "api_key" in config.llm.model_fields_set
        and config.llm.api_key is None
    )


def _read_config_from_file(*, strict: bool = False) -> DesktopConfig | None:
    """Parse config.json. Strict reads distinguish absent and unreadable files."""
    try:
        data = json.loads(config_dir.config_file().read_text(encoding="utf-8"))
        return _normalize_desktop_config(DesktopConfig(**data))
    except FileNotFoundError:
        return None
    except Exception as exc:
        if strict:
            raise
        logger.warning("Failed to load desktop config, using defaults: %s", exc)
        return None


def load_config(*, strict: bool = False) -> DesktopConfig:
    """Read the desktop configuration without writing anything to disk.

    A GET must be side-effect free, so the legacy-credential migration no
    longer runs here: it used to write the secret store and rewrite config.json
    on the read path. ``migrate_legacy_credentials`` performs that work once at
    startup. A config that still holds a plaintext key is returned as-is here
    and keeps working until the next migration attempt. A strict read lets
    startup retry an unreadable config or credential on the next launch.
    """
    with _CONFIG_LOCK:
        config = _read_config_from_file(strict=strict)
        if config is None:
            return DesktopConfig()
        if not config.llm.api_key.strip():
            config.llm.api_key = _read_stored_secret(
                _secret_target(config.llm), strict=strict
            ) or ""
        return config


def migrate_legacy_credentials() -> bool:
    """Run the one-time credential migration outside the read path.

    Moves a plaintext ``api_key`` out of config.json into the protected secret
    store, then blanks the config copy (and upgrades a file-backend credential
    to DPAPI on Windows). Returns True when a plaintext key was found and
    migration was attempted, False when there was nothing to do.

    Failures are logged and swallowed: startup must continue, and until the
    next attempt ``load_config`` keeps returning the unmigrated value.
    """
    with _CONFIG_LOCK:
        config = _read_config_from_file()
        if config is None:
            return False
        target = _secret_target(config.llm)
        legacy = config.llm.api_key.strip()
        try:
            if legacy:
                _migrate_legacy_credential(config, target)
                return True
            _upgrade_file_backend_secret(target)
        except Exception as exc:  # noqa: BLE001 - migration must never block startup
            logger.warning(
                "Desktop credential migration failed; continuing with the stored config: %s",
                exc,
            )
        return False


def build_public_config(config: DesktopConfig) -> DesktopConfigResponse:
    llm = _normalize_llm_config(config.llm)
    return DesktopConfigResponse(
        llm=MaskedLLMProviderConfig(
            provider=llm.provider,
            base_url=llm.base_url,
            model=llm.model,
            enabled=llm.enabled,
            has_api_key=bool(llm.api_key),
            masked_api_key=_masked_api_key(llm.api_key),
            last_test_success=llm.last_test_success,
            last_test_message=llm.last_test_message,
        ),
        backend_port=config.backend_port,
    )


def _merge_request_into_config(current: DesktopConfig, request: DesktopConfigRequest) -> DesktopConfig:
    merged = _normalize_desktop_config(
        DesktopConfig(
            llm=resolve_llm_config(current.llm, request.llm),
            backend_port=request.backend_port or current.backend_port,
        )
    )

    # Keep existing test state until target changes.
    if merged.llm.last_test_success is None:
        merged.llm.last_test_success = current.llm.last_test_success
    if merged.llm.last_test_message is None:
        merged.llm.last_test_message = current.llm.last_test_message

    return merged


def save_config(config: DesktopConfig | DesktopConfigRequest, *, preserve_test_state: bool = False) -> DesktopConfig:
    with _CONFIG_LOCK:
        current = load_config()
        if isinstance(config, DesktopConfigRequest):
            normalized = _merge_request_into_config(current, config)
        else:
            normalized = _normalize_desktop_config(config)

        if not preserve_test_state and _connection_target_changed(current.llm, normalized.llm):
            normalized.llm.last_test_success = None
            normalized.llm.last_test_message = None

        _ensure_config_dir()
        secret = normalized.llm.api_key.strip()
        explicit_clear = _explicitly_clears_key(config)
        if secret:
            snapshot = _snapshot_secret_file()
            if snapshot is None:
                # An existing credential could not be captured for rollback.
                # Replacing it now could destroy a recoverable key on failure.
                raise secret_store.SecretStoreError(
                    "existing credential could not be snapshotted; refusing to replace it"
                )
            try:
                # Store, verify, and only then rewrite config.json. Any failure,
                # including a post-replace verification failure inside
                # save_secret, restores the raw credential file from before.
                secret_store.save_secret(
                    _secret_file_path(), secret, _secret_target(normalized.llm)
                )
                _write_config_file(normalized)
            except BaseException:
                _restore_secret_snapshot(snapshot)
                raise
        else:
            _write_config_file(normalized)
            # Drop the credential only when the config no longer references it.
            _delete_secret_if_readable(force=explicit_clear)
        logger.info("Desktop config saved to %s", config_dir.config_file())
        return normalized


class DesktopConfigUnreadable(RuntimeError):
    """The configuration file exists but cannot be safely rewritten.

    Raised instead of replacing it: the file may still hold the migration source
    and the only configuration a rolled-back binary can read, so a broken parse
    must never be "fixed" by writing a smaller document over it.
    """


def _top_level_member_span(text: str, key: str) -> tuple[int, int] | None:
    """The ``(start, end)`` span of the value of top-level ``key`` in valid JSON.

    Used to change exactly one value and leave every other byte alone (a
    load/dump round trip would rewrite indentation, key order and unknown keys).
    Raises ``ValueError`` when the text is not a well-formed object; the caller
    refuses in that case.
    """

    decoder = json.JSONDecoder()
    length = len(text)
    index = 0
    while index < length and text[index].isspace():
        index += 1
    if index >= length or text[index] != "{":
        raise ValueError("the configuration root is not an object")
    index += 1
    while True:
        while index < length and text[index].isspace():
            index += 1
        if index >= length:
            raise ValueError("the configuration object is truncated")
        if text[index] == "}":
            return None
        if text[index] != '"':
            raise ValueError("a configuration member name is malformed")
        name, index = json.decoder.scanstring(text, index + 1)
        while index < length and text[index].isspace():
            index += 1
        if index >= length or text[index] != ":":
            raise ValueError("a configuration member is malformed")
        index += 1
        while index < length and text[index].isspace():
            index += 1
        start = index
        _value, index = decoder.raw_decode(text, index)
        if name == key:
            return start, index
        while index < length and text[index].isspace():
            index += 1
        if index < length and text[index] == ",":
            index += 1
            continue
        if index < length and text[index] == "}":
            return None
        raise ValueError("a configuration member separator is malformed")


def _with_top_level_integer(text: str, key: str, value: int) -> str:
    """Return ``text`` with top-level integer ``key`` set to ``value``.

    Only that value changes: the ``llm`` section, unknown keys, indentation and
    the file's own formatting survive byte for byte.
    """

    span = _top_level_member_span(text, key)
    if span is not None:
        start, end = span
        return f"{text[:start]}{value}{text[end:]}"
    closing = text.rstrip()
    if not closing.endswith("}"):
        raise ValueError("the configuration object is truncated")
    offset = len(closing) - 1
    head = text[:offset].rstrip()
    separator = "" if head.endswith("{") else ","
    trailing = text[offset:]
    return f"{head}{separator}\n  {json.dumps(key)}: {value}\n{trailing}"


def save_backend_port(backend_port: int) -> DesktopConfig:
    """Write the non-``llm`` desktop setting without rewriting the ``llm`` section.

    ``PUT /api/desktop/config`` still accepts a body that carries no ``llm`` field
    (a port change); everything else is refused by the API because the ``llm``
    section is a migration source now.

    The file is treated as someone else's document: read it, change the one value,
    write it back atomically. Everything else — the ``llm`` object, unknown keys,
    formatting — keeps its exact bytes. A file that exists but cannot be parsed is
    **refused** (``DesktopConfigUnreadable``) rather than replaced, because it may
    be the only copy of the configuration a rolled-back binary can still read.
    """

    with _CONFIG_LOCK:
        original: str | None = None
        if config_dir.config_file().exists():
            try:
                original = config_dir.config_file().read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError) as exc:
                raise DesktopConfigUnreadable(
                    "the desktop configuration file cannot be read"
                ) from exc
            try:
                parsed = json.loads(original)
            except ValueError as exc:
                raise DesktopConfigUnreadable(
                    "the desktop configuration file is not valid JSON"
                ) from exc
            if not isinstance(parsed, dict):
                raise DesktopConfigUnreadable(
                    "the desktop configuration file is not a JSON object"
                )
            try:
                updated = _with_top_level_integer(original, "backend_port", backend_port)
            except ValueError as exc:
                raise DesktopConfigUnreadable(
                    "the desktop configuration file cannot be updated in place"
                ) from exc
            # Verification guard: whatever the surgical edit produced must parse to
            # exactly the old document plus the new value. A scanner mistake then
            # refuses instead of corrupting the file.
            try:
                verified = json.loads(updated) == {**parsed, "backend_port": backend_port}
            except ValueError:
                verified = False
            if not verified:
                raise DesktopConfigUnreadable(
                    "the desktop configuration file cannot be updated in place"
                )
        else:
            updated = json.dumps({"backend_port": backend_port}, indent=2) + "\n"

        if original != updated:
            _ensure_config_dir()
            write_private_text(config_dir.config_file(), updated)
            logger.info("Desktop backend port saved to %s", config_dir.config_file())
        return load_config()


def update_llm_config(
    provider: str | None = None,
    api_key: str | None = None,
    base_url: str | None = None,
    model: str | None = None,
    enabled: bool | None = None,
) -> DesktopConfig:
    with _CONFIG_LOCK:
        config = load_config()
        llm = config.llm.model_copy()

        if provider is not None:
            llm.provider = _normalize_provider(provider)
            defaults = get_provider_defaults(llm.provider)
            if base_url is None:
                llm.base_url = defaults.default_base_url
            if model is None:
                llm.model = defaults.default_model

        if base_url is not None:
            llm.base_url = base_url
        if model is not None:
            llm.model = model
        if enabled is not None:
            llm.enabled = enabled

        request_data = llm.model_dump(exclude={"api_key"})
        if api_key is not None:
            request_data["api_key"] = api_key
        return save_config(DesktopConfigRequest(
            llm=LLMProviderConfigRequest(**request_data),
            backend_port=config.backend_port,
        ))


def build_config_status(config: DesktopConfig) -> ConfigStatus:
    llm = _normalize_llm_config(config.llm)
    configured = bool(llm.api_key)
    if not configured:
        state = "unconfigured"
    elif llm.last_test_success is True:
        state = "connected"
    elif llm.last_test_success is False:
        state = "failed"
    else:
        state = "configured"

    return ConfigStatus(
        configured=configured,
        provider=llm.provider if configured else None,
        has_api_key=configured,
        base_url=llm.base_url if configured else None,
        model=llm.model if configured else None,
        llm_enabled=llm.enabled,
        state=state,
        last_test_message=llm.last_test_message,
    )


def _models_endpoint(base_url: str) -> str:
    return f"{base_url.rstrip('/')}/models"


async def fetch_models(llm: LLMProviderConfig) -> ModelFetchResult:
    normalized = _normalize_llm_config(llm)
    builtin_models = list(get_provider_defaults(normalized.provider).models)

    if not normalized.api_key or not normalized.base_url:
        return ModelFetchResult(
            provider=normalized.provider,
            models=builtin_models,
            source="builtin",
            success=False,
            message="无法获取远端模型列表，已显示内置推荐模型",
        )

    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            response = await client.get(
                _models_endpoint(normalized.base_url),
                # 哪些端点要哪个固定请求头、头上取哪个值，都归 provider_headers（#512、
                # #520）。这里只交 base URL 与 key；没有对话，因此用进程内默认 session id。
                headers=request_headers(normalized.base_url, api_key=normalized.api_key),
            )
    except httpx.HTTPError:
        return ModelFetchResult(
            provider=normalized.provider,
            models=builtin_models,
            source="builtin",
            success=False,
            message="无法获取远端模型列表，已显示内置推荐模型",
        )

    if response.status_code != 200:
        return ModelFetchResult(
            provider=normalized.provider,
            models=builtin_models,
            source="builtin",
            success=False,
            message="无法获取远端模型列表，已显示内置推荐模型",
        )

    try:
        payload = response.json()
        models = sorted(
            {
                str(item.get("id", "")).strip()
                for item in payload.get("data", [])
                if str(item.get("id", "")).strip()
            }
        )
    except Exception:
        models = []

    if not models:
        return ModelFetchResult(
            provider=normalized.provider,
            models=builtin_models,
            source="builtin",
            success=False,
            message="无法获取远端模型列表，已显示内置推荐模型",
        )

    return ModelFetchResult(
        provider=normalized.provider,
        models=models,
        source="remote",
        success=True,
        message="已获取远端模型列表",
    )


async def test_connection(llm: LLMProviderConfig) -> ConnectionTestResult:
    normalized = _normalize_llm_config(llm)

    if not normalized.api_key:
        return ConnectionTestResult(
            success=False,
            message="未配置 API Key",
            provider=normalized.provider,
            model=normalized.model,
        )

    if not normalized.base_url:
        return ConnectionTestResult(
            success=False,
            message="未配置 Base URL",
            provider=normalized.provider,
            model=normalized.model,
        )

    model_result = await fetch_models(normalized)
    if model_result.success:
        message = "连接成功"
    else:
        message = model_result.message

    return ConnectionTestResult(
        success=model_result.success,
        message=_sanitize_message(message, normalized.api_key),
        provider=normalized.provider,
        model=normalized.model,
    )


def begin_connection_test(
    request: LLMProviderConfigRequest | None,
) -> tuple[LLMProviderConfig, ConnectionTestIdentity]:
    """Apply explicit request edits, then capture identity without a writable snapshot."""
    global _latest_connection_test_id
    with _CONFIG_LOCK:
        current = load_config()
        if request is not None:
            current = save_config(DesktopConfigRequest(llm=request, backend_port=current.backend_port))
        llm = _normalize_llm_config(current.llm)
        _latest_connection_test_id = object()
        identity = ConnectionTestIdentity(
            target=_credential_target(llm),
            credential_digest=sha256(llm.api_key.encode("utf-8")).hexdigest(),
            test_id=_latest_connection_test_id,
        )
        return llm, identity


def save_test_result(identity: ConnectionTestIdentity, result: ConnectionTestResult) -> bool:
    """Return whether this completion was applied to the latest config."""
    with _CONFIG_LOCK:
        current = load_config()
        # GET /models is model-agnostic. A changed credential invalidates its
        # authentication result even when provider + URL remain unchanged.
        if (
            identity.test_id is not _latest_connection_test_id
            or identity.target != _credential_target(current.llm)
            or identity.credential_digest != sha256(current.llm.api_key.encode("utf-8")).hexdigest()
        ):
            return False
        current.llm.last_test_success = result.success
        current.llm.last_test_message = result.message
        save_config(current, preserve_test_state=True)
        return True


def project_status(view) -> ConfigStatus:
    """One desktop-config status, wherever it is asked for.

    `GET /desktop/config/status` answers it, and `GET /agent/capability` carries
    the same block so the two reads a page makes at startup can be one. Keeping
    the projection here is what stops the second caller from re-deriving it.

    ``state`` is ``configured`` or ``unconfigured`` only: ``connected`` and
    ``failed`` came from a persisted probe result, which the unified model does
    not keep, so ``configured`` reflects authentication readiness instead.
    """

    return ConfigStatus(
        configured=view.configured,
        provider=view.provider_id,
        has_api_key=bool(view.credential_configured),
        base_url=view.base_url if view.provider_id is not None else None,
        model=view.model if view.provider_id is not None else None,
        llm_enabled=view.provider_id is not None,
        state="configured" if view.configured else "unconfigured",
        last_test_message=None,
    )
