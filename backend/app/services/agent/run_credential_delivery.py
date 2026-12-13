"""Per-run credential delivery for an agent runtime (adapter layer).

The frozen :class:`RuntimeConfigSnapshot` carries a ``credential_ref`` - a
reference, never a value. This module is the one place that turns that
reference into the credential a runtime launch needs, and it does so under
three rules:

1. **One run, one artifact.** Every run gets its own directory (``0700``) and
   its own patch file (``0600``), written through a same-directory staging file
   and an atomic ``os.replace``. The directory is removed when the run ends.
2. **No enumerable copy.** A credential value is never in argv, never in the
   patch text, never in ``os.environ``, never logged. The patch names an
   environment variable; the value is passed to the child process only
   (``env=``), with a name unique to the run so two concurrent runs cannot share
   it. The value is also reported as a *redaction* so the runtime can scrub it
   from diagnostics.
3. **Provider auth decides which launches are possible.** The frozen config
   carries the provider's keyless policy and a reference, when saved. The
   provider service resolves that same combination for readiness and launch.

DSH is replaceable: this module builds DSH's patch *text* and nothing else in
the domain layer imports it. The seam to the runtime is the
:class:`~app.services.agent.runtime_adapter.RunPreparationSource` protocol.
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import threading
import time
import uuid
from collections.abc import Mapping
from pathlib import Path

from app.services.agent.provider_failures import endpoint_label
from app.services.agent.provider_service import (
    CREDENTIAL_EMPTY,
    CREDENTIAL_KEYLESS,
    CREDENTIAL_REF_MISMATCH,
    CREDENTIAL_REF_PREFIX,
    CREDENTIAL_TARGET_MISMATCH,
    CredentialSource,
    resolve_authentication,
)
from app.services.agent.runtime_adapter import (
    RuntimeConfigSnapshot,
    RuntimeStartError,
)
from app.services.provider_headers import (
    DEFAULT_SESSION_PREFIX,
    KEYLESS_AUTH_PLACEHOLDER,
    keyless_auth_headers,
    request_headers,
)

logger = logging.getLogger(__name__)

#: The provider route the generated DSH patch declares. Fixed because the patch
#: and the ``initialize`` request are built together for one process; the
#: display name still comes from the user's provider configuration.
DSH_PROVIDER_ROUTE = "zhifan"
DSH_PROVIDER_API = "openai-completions"

#: provider ``protocol`` -> the pi-ai wire API that serves it. ``dsh-adapter`` is
#: this product's name for "route through the DSH adapter"; inside DSH that is an
#: OpenAI-completions endpoint. The mapping is explicit (not a silent default) so
#: a new protocol cannot be flattened by accident.
DSH_API_BY_PROTOCOL: Mapping[str, str] = {
    "openai-compatible": "openai-completions",
    "dsh-adapter": "openai-completions",
}

#: A keyless provider (local gateway) still has to satisfy pi-ai's request-auth
#: assertion, which accepts only a real key or one of three auth headers
#: (verified in the bundled runtime: ``assertRequestAuth`` / ``hasRequestAuth``).
#: "send no auth header at all".

CREDENTIAL_ENV_PREFIX = "ZHIFAN_RUN_KEY_"
PATCH_FILENAME = "provider.patch.yml"
RUN_CONFIG_DIRNAME = "run-config"
STALE_RUN_SECONDS = 24 * 60 * 60

_UNSAFE_RUN_ID = re.compile(r"[^A-Za-z0-9_-]")
_ENV_SAFE = re.compile(r"[^A-Za-z0-9_]")


class CredentialUnavailable(RuntimeStartError):
    """The run cannot be configured; nothing was launched and nothing was sent.

    Subclasses :class:`RuntimeStartError` so the run service records a failed
    run with a frozen domain code instead of a 500. The provider-level
    diagnostics call for different user action:

    * ``MISSING_CREDENTIAL`` - the reference points at a file that cannot be read;
    * ``CREDENTIAL_TARGET_MISMATCH`` - the saved key belongs to a previous
      ``baseUrl``; re-enter it;
    * ``CREDENTIAL_REF_MISMATCH`` - the reference does not name this provider;
    * ``CREDENTIAL_EMPTY`` - the file holds no key at all, so nothing was ever
      saved and re-saving is the whole fix.
    """

    code = "MODEL_NOT_CONFIGURED"

    def __init__(self, message: str, *, provider_code: str, reason: str) -> None:
        super().__init__(message, code=self.code, provider_code=provider_code)
        self.reason = reason


def _missing_credential(config: RuntimeConfigSnapshot) -> CredentialUnavailable:
    return CredentialUnavailable(
        "no_credential: the stored credential for provider "
        f"'{config.provider_profile_id}' could not be read; re-save the API key "
        "in settings before running the Agent",
        provider_code="MISSING_CREDENTIAL",
        reason="no_credential",
    )


def _empty_credential(config: RuntimeConfigSnapshot) -> CredentialUnavailable:
    return CredentialUnavailable(
        "empty_credential: the stored credential file for provider "
        f"'{config.provider_profile_id}' holds no key; save the API key in "
        "settings before running the Agent",
        provider_code="MISSING_CREDENTIAL",
        reason="empty_credential",
    )


def _endpoint_requires_credential(
    config: RuntimeConfigSnapshot,
) -> CredentialUnavailable:
    return CredentialUnavailable(
        "no_credential: provider "
        f"'{config.provider_profile_id}' at {endpoint_label(config.base_url)} requires "
        "a credential; save the API key in settings before running the Agent",
        provider_code="MISSING_CREDENTIAL",
        reason="remote_endpoint_requires_credential",
    )


def _foreign_credential_ref(config: RuntimeConfigSnapshot) -> CredentialUnavailable:
    return CredentialUnavailable(
        "credential_ref_mismatch: the saved credential reference does not belong "
        f"to provider '{config.provider_profile_id}'; re-save the API key in "
        "settings",
        provider_code="CREDENTIAL_REF_MISMATCH",
        reason="credential_ref_mismatch",
    )


def _credential_target_changed(config: RuntimeConfigSnapshot) -> CredentialUnavailable:
    return CredentialUnavailable(
        "credential_target_mismatch: the stored key for provider "
        f"'{config.provider_profile_id}' was saved for another base URL; "
        "re-enter the API key in settings",
        provider_code="CREDENTIAL_TARGET_MISMATCH",
        reason="credential_target_mismatch",
    )


def api_for_protocol(protocol: str) -> str:
    """Map a provider protocol to the runtime wire API, or fail explicitly."""

    api = DSH_API_BY_PROTOCOL.get(protocol)
    if api is None:
        raise RuntimeStartError(
            f"the runtime cannot serve provider protocol '{protocol}'; "
            f"supported: {sorted(DSH_API_BY_PROTOCOL)}",
            code="MODEL_CAPABILITY_UNSUPPORTED",
        )
    return api


def _safe_run_id(run_id: str) -> str:
    safe = _UNSAFE_RUN_ID.sub("-", run_id or "").strip("-")
    return safe or "run"


def _env_name(run_id: str) -> str:
    suffix = _ENV_SAFE.sub("_", _safe_run_id(run_id)).upper()
    return f"{CREDENTIAL_ENV_PREFIX}{suffix[-40:]}"


def _scalar(value: object) -> str:
    """A YAML double-quoted scalar (JSON strings are valid YAML strings)."""

    return json.dumps(str(value), ensure_ascii=False)


def dsh_provider_patch(
    config: RuntimeConfigSnapshot,
    *,
    route: str,
    env_name: str | None,
    run_id: str,
    protocol: str | None = None,
    conversation_id: str | None = None,
) -> str:
    """The ``llm-pi-ai`` patch that points the runtime at this run's provider.

    Pure text: no IO, no secret. With ``env_name`` the credential is referenced
    by the *name* of the environment variable the child process receives; with
    ``env_name=None`` the provider is keyless and the patch carries the fixed
    non-secret placeholder header pi-ai requires (see
    :data:`KEYLESS_AUTH_PLACEHOLDER`).

    ``run_id`` names the run, and stands in for a conversation the run is not in:
    a run is a conversation of its own, so its turns stay one session in a
    gateway's report instead of one session per turn. It is required rather than
    defaulted because the only other value available here is the process-wide
    session id, which would put every unnamed run in one session.
    """

    api = api_for_protocol(protocol or config.protocol)
    route_key = route if re.fullmatch(r"[A-Za-z0-9_-]+", route) else _scalar(route)
    lines = [
        "# Generated by Zhifan for one run; deleted when the run ends.",
        "- id: llm-pi-ai",
        "  config:",
        "    providers:",
        f"      {route_key}:",
        f"        api: {api}",
        f"        displayName: {_scalar(config.provider or config.provider_profile_id)}",
        f"        baseURL: {_scalar(config.base_url)}",
    ]
    headers: dict[str, str] = {}
    if env_name is not None:
        lines.append(f"        apiKeyEnv: {env_name}")
    else:
        headers.update(keyless_auth_headers())
    # Which fixed headers a request carries is owned by ``provider_headers``;
    # this function only supplies the conversation (or this run) it has.
    #
    # ``user_agent=False``: DSH's own attribution replaces a declared
    # ``user-agent`` on every provider request (``dsh-llm``'s
    # ``attributionHeaders`` filters the collision out of the profile's headers),
    # so a line here would be text the runtime never sends. A gateway still names
    # this app on the run path by the key ``apiKeyEnv`` carries.
    headers.update(
        request_headers(
            config.base_url,
            session_id=conversation_id,
            session_fallback=f"{DEFAULT_SESSION_PREFIX}{run_id}",
            user_agent=False,
        )
    )
    if headers:
        lines.append("        headers:")
        lines.extend(f"          {name}: {_scalar(value)}" for name, value in headers.items())
    lines += [
        "        models:",
        f"          - id: {_scalar(config.model_id)}",
        f"            name: {_scalar(config.model_id)}",
    ]
    if config.max_output_tokens:
        # Model ``maxTokens`` is a per-request output cap (verified: the provider
        # request carries ``max_completion_tokens``), not the context window.
        lines.append(f"            maxTokens: {int(config.max_output_tokens)}")
    return "\n".join(lines) + "\n"


class PreparedRun:
    """The artifacts of one prepared launch, with idempotent cleanup."""

    def __init__(
        self,
        *,
        run_id: str,
        directory: Path,
        patches: tuple[Path, ...],
        env: Mapping[str, str],
        provider_route: str,
        redactions: tuple[str, ...] = (),
    ) -> None:
        self.run_id = run_id
        self.directory = directory
        self.patches = patches
        self.env = dict(env)
        self.provider_route = provider_route
        self.redactions = tuple(value for value in redactions if value)
        self._cleaned = False

    def cleanup(self) -> None:
        if self._cleaned:
            return
        self._cleaned = True
        shutil.rmtree(self.directory, ignore_errors=True)

    def __repr__(self) -> str:
        # The env values may be credentials; a repr must not become a log line
        # that leaks them.
        return (
            f"PreparedRun(run_id={self.run_id!r}, directory={self.directory!r}, "
            f"patches={self.patches!r}, env_names={sorted(self.env)!r}, "
            f"provider_route={self.provider_route!r}, "
            f"redactions={len(self.redactions)})"
        )


def resolve_snapshot_credential(
    config: RuntimeConfigSnapshot, credentials: CredentialSource
) -> str | None:
    """Resolve one snapshot's credential reference or raise ``CredentialUnavailable``."""

    resolution = resolve_authentication(
        credentials,
        provider_id=config.provider_profile_id,
        base_url=config.base_url,
        credential_ref=config.credential_ref,
        keyless_allowed=config.keyless_allowed,
    )
    if resolution.status == CREDENTIAL_KEYLESS:
        return None
    if resolution.status == CREDENTIAL_REF_MISMATCH:
        raise _foreign_credential_ref(config)
    if resolution.status == CREDENTIAL_TARGET_MISMATCH:
        raise _credential_target_changed(config)
    if resolution.status == CREDENTIAL_EMPTY:
        raise _empty_credential(config)
    if not resolution.ok:
        if not config.credential_ref:
            raise _endpoint_requires_credential(config)
        raise _missing_credential(config)
    return resolution.secret


class PerRunRuntimeEnvironment:
    """Builds and owns the per-run launch artifacts of the DSH adapter."""

    def __init__(
        self,
        *,
        root: Path,
        credentials: CredentialSource,
        provider_route: str = DSH_PROVIDER_ROUTE,
    ) -> None:
        self._root = Path(root)
        self._credentials = credentials
        self._provider_route = provider_route

    # -- RunPreparationSource -------------------------------------------
    def prepare(
        self, config: RuntimeConfigSnapshot, *, run_id: str, conversation_id: str | None = None,
    ) -> PreparedRun:
        secret = resolve_snapshot_credential(config, self._credentials)
        env_name = _env_name(run_id) if secret is not None else None
        # Build the text before touching disk: an unsupported protocol must fail
        # without leaving an empty run directory behind.
        text = dsh_provider_patch(
            config,
            route=self._provider_route,
            env_name=env_name,
            conversation_id=conversation_id,
            run_id=run_id,
        )
        directory, patch = self._paths_for(run_id)
        self._ensure_root()
        self._ensure_directory(directory)
        write_private_text(patch, text)
        env = {} if secret is None else {env_name: secret}
        return PreparedRun(
            run_id=run_id,
            directory=directory,
            patches=(patch,),
            env=env,
            provider_route=self._provider_route,
            redactions=tuple(env.values()),
        )

    # -- startup hygiene -------------------------------------------------
    def sweep_stale(self, *, max_age_seconds: float = STALE_RUN_SECONDS) -> int:
        return sweep_stale_directories(
            self._root, max_age_seconds=max_age_seconds
        )

    # -- filesystem ------------------------------------------------------
    def _ensure_root(self) -> None:
        # The leaf holds the credential-bearing patch files, so it is 0700 from
        # the first byte; the parent (``agent-runtime``) is tightened too.
        self._root.parent.mkdir(parents=True, exist_ok=True)
        _chmod_directory(self._root.parent)
        self._root.mkdir(mode=0o700, parents=False, exist_ok=True)
        _chmod_directory(self._root)

    def _paths_for(self, run_id: str) -> tuple[Path, Path]:
        directory = (self._root / _safe_run_id(run_id)).resolve()
        root = self._root.resolve()
        if directory != root and root not in directory.parents:
            raise RuntimeStartError("refusing to prepare a run outside the run root")
        return directory, directory / PATCH_FILENAME

    def _ensure_directory(self, directory: Path) -> None:
        directory.mkdir(mode=0o700, parents=False, exist_ok=True)
        _chmod_directory(directory)


def _chmod_directory(path: Path) -> None:
    try:
        os.chmod(path, 0o700)
    except OSError:  # pragma: no cover - non-POSIX filesystems
        pass


def write_private_text(path: Path, text: str) -> None:
    """Stage, then atomically name a file with mode 0600.

    A random staging suffix keeps a crash leftover from a previous process with
    the same pid/thread id from making the next preparation fail. The file is
    created 0600 before any byte is written.
    """

    staging = path.with_name(
        f".{path.name}.{os.getpid()}-{threading.get_ident()}-{uuid.uuid4().hex[:8]}.tmp"
    )
    try:
        fd = os.open(staging, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(staging, 0o600)
        os.replace(staging, path)
    except OSError:
        try:
            staging.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def sweep_stale_directories(root: Path, *, max_age_seconds: float) -> int:
    """Remove stale per-run directories, never a live one.

    A hard exit can leave a prepared run directory or a DSH home behind. Only
    directories older than ``max_age_seconds`` are removed: a younger one may
    belong to a run in this or another process.
    """

    try:
        children = list(root.iterdir()) if root.is_dir() else []
    except OSError:
        return 0
    now = time.time()
    removed = 0
    for child in children:
        try:
            if not child.is_dir() or (now - child.stat().st_mtime) <= max_age_seconds:
                continue
            shutil.rmtree(child, ignore_errors=True)
            removed += 1
        except OSError:
            continue
    if removed:
        logger.info("removed %d stale agent runtime director(y/ies) under %s", removed, root)
    return removed


__all__ = [
    "CREDENTIAL_ENV_PREFIX",
    "CREDENTIAL_REF_PREFIX",
    "DSH_API_BY_PROTOCOL",
    "DSH_PROVIDER_API",
    "DSH_PROVIDER_ROUTE",
    "KEYLESS_AUTH_PLACEHOLDER",
    "PATCH_FILENAME",
    "RUN_CONFIG_DIRNAME",
    "CredentialSource",
    "CredentialUnavailable",
    "PerRunRuntimeEnvironment",
    "PreparedRun",
    "api_for_protocol",
    "dsh_provider_patch",
    "endpoint_label",
    "resolve_snapshot_credential",
    "sweep_stale_directories",
    "write_private_text",
]
