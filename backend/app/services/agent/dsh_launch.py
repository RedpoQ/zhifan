"""Launch material for one DSH run: home, patches, environment, routing, cleanup.

A run's launch has three parties: the adapter that wants a run, the DSH child
that needs a private home and a patch set, and the credential preparation that
owns a per-run directory. This module assembles that material and hands it over
with an explicit owner (:class:`RunResources`), so the failure path of ``start``
and the settle path of a live session run the *same* cleanup protocol instead of
two hand-written copies.

What stays in ``dsh_runtime`` is the adapter itself: it decides when a run is
allowed to exist, which tools may be called, and when the terminal outcome is
published.
"""

from __future__ import annotations

import hashlib
import logging
import os
import shutil
import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from app.services.agent.dsh_redaction import credential_env_values, redact_text
from app.services.agent.dsh_transport import DshError, RuntimeProcess
from app.services.agent.learning_profile import (
    MCP_CONFIG_FILENAME,
    MCP_READY_FILENAME,
    MODEL_TOOL_NAMES,
    READY_FILENAME,
    McpRunConfig,
    mcp_patch_text,
    mcp_public_tool_name,
    publish_run_skills,
    run_skill_patch_text,
    validate_mcp_receipt,
    validate_profile_receipt,
)
from app.services.agent.policy_snapshot import GRANT_FREE_WRITE_TOOL
from app.services.agent.prompt import (
    build_prompt,
    build_system_prompt,
    render_dsh_persona_patch,
)
from app.services.agent.provider_failures import (
    classify_provider_error,
    extract_http_status,
    with_provider_context,
)
from app.services.agent.run_credential_delivery import write_private_text
from app.services.agent.runtime_adapter import (
    RunPreparation,
    RunPreparationSource,
    RuntimeStartError,
    RuntimeStartRequest,
    RuntimeUnavailable,
)
from app.services.provider_headers import DEFAULT_SESSION_PREFIX, session_id_for

logger = logging.getLogger(__name__)

DEFAULT_PROFILE = "sdk"
DEFAULT_PROVIDER_ROUTE = "deepseek-official"


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class DshRuntimeConfig:
    """Launch configuration for one DSH runtime factory.

    ``home_root`` must be an absolute path: every run gets
    ``<home_root>/<run_id>`` as its ``DSH_HOME``, so the user's ``~/.dsh`` is
    never read or written (the SDK has the same rule).
    """

    home_root: Path
    dsh_bin: Path | None = None
    profile: str = DEFAULT_PROFILE
    patches: tuple[Path, ...] = ()
    env: Mapping[str, str] = field(default_factory=dict)
    #: Static Learning Profile assets. ``None`` preserves the convergence-only
    #: adapter used by focused tests and the rollback path.
    profile_root: Path | None = None
    #: Database the per-run MCP server may read. Required only when the run's
    #: policy allows domain tools.
    db_path: Path | str | None = None
    #: Per-run launch preparation (credential delivery). ``None`` means "launch
    #: with the static ``patches``/``env`` only" - the mode the adapter's own
    #: tests use, and the mode a future non-credential runtime would use.
    run_preparation: RunPreparationSource | None = None
    #: When False (the production default), the run's DSH home is removed when
    #: the run settles: it holds session transcripts, not product data. Set True
    #: only for a debugging session that needs to inspect the home afterwards.
    keep_home: bool = False
    initialize_timeout_seconds: float = 30.0
    request_timeout_seconds: float = 30.0
    shutdown_timeout_seconds: float = 2.0
    cancel_timeout_seconds: float = 3.0
    run_timeout_seconds: float = 900.0
    launch_args: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        root = Path(self.home_root)
        if not root.is_absolute():
            raise ValueError("home_root must be an absolute path")
        if self.profile_root is not None and not Path(self.profile_root).is_absolute():
            raise ValueError("profile_root must be an absolute path")
        if self.run_preparation is not None and not self.patches:
            # A credential-delivering runtime is a production runtime. Without a
            # static patch nothing replaces DSH's default tool roster (shell,
            # filesystem, web), which would bypass ActionDispatcher entirely.
            # This is the hard precondition behind the empty-patches guard in
            # ``PatchInventory.validated``: that guard can only check the patches
            # it is given, so the requirement is enforced here.
            raise ValueError(
                "a run-preparation runtime requires at least one static patch "
                "(the tool-roster convergence layer)"
            )


# ---------------------------------------------------------------------------
# Patch inventory (frozen at assembly time)
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class PatchSlot:
    """One static patch as it was when the adapter was assembled."""

    raw: Path
    resolved: Path
    digest: bytes | None


class PatchInventory:
    """The static convergence patches, frozen by slot position.

    Freezing happens once at adapter construction: assembly chooses the slots,
    so a slot that changes afterwards (different path, different bytes, a
    symlink where a file was) is a deployment defect, not a valid launch. Every
    run re-validates the frozen slots before it hands them to the child.
    """

    def __init__(self, patches: tuple[Path, ...]) -> None:
        records: list[PatchSlot] = []
        for patch in patches:
            raw_path = Path(patch).expanduser()
            resolved_path = raw_path.resolve()
            if raw_path.is_symlink():
                digest = None
            else:
                try:
                    digest = hashlib.sha256(raw_path.read_bytes()).digest()
                except OSError:
                    digest = None
            records.append(PatchSlot(raw=raw_path, resolved=resolved_path, digest=digest))
        self._loaded_from = tuple(patches)
        self._slots: tuple[PatchSlot, ...] = tuple(records)

    def validated(self, extra: tuple[Path, ...] = ()) -> tuple[Path, ...]:
        """The static patches plus this run's preparation patches, all checked."""

        if len(self._loaded_from) != len(self._slots):
            raise RuntimeStartError("DSH profile patch inventory changed after assembly")
        resolved: list[Path] = []
        for patch, slot in zip(self._loaded_from, self._slots, strict=True):
            raw_path = Path(patch).expanduser()
            if raw_path != slot.raw:
                raise RuntimeStartError("DSH profile patch slot changed after assembly")
            if raw_path.is_symlink():
                raise RuntimeStartError(f"DSH profile patch cannot be a symlink: {raw_path}")
            path = raw_path.resolve()
            if not path.is_file():
                # A missing convergence patch would silently restore the default
                # tool roster (shell, filesystem). Fail instead of running an
                # unexpectedly powerful runtime.
                raise RuntimeStartError(f"DSH profile patch does not exist: {path}")
            if path != slot.resolved:
                raise RuntimeStartError("DSH profile patch target changed after assembly")
            try:
                current_hash = hashlib.sha256(raw_path.read_bytes()).digest()
            except OSError:
                raise RuntimeStartError("DSH profile patch cannot be read") from None
            if slot.digest is None or current_hash != slot.digest:
                raise RuntimeStartError("DSH profile patch changed after assembly")
            resolved.append(path)
        for patch in extra:
            raw_path = Path(patch).expanduser()
            if raw_path.is_symlink():
                raise RuntimeStartError(f"DSH profile patch cannot be a symlink: {raw_path}")
            path = raw_path.resolve()
            if not path.is_file():
                raise RuntimeStartError(f"DSH profile patch does not exist: {path}")
            resolved.append(path)
        return tuple(resolved)


# ---------------------------------------------------------------------------
# Resources (one owner for everything a launch created)
# ---------------------------------------------------------------------------


class RunResources:
    """What one launch created, released in one order, exactly once.

    Order matters: the child is stopped before its home is deleted (it would be
    reading a vanishing directory), and the credential copy is dropped whether
    or not the child stopped cleanly. ``release`` is idempotent so the failure
    path, ``cancel``, ``close`` and the terminal callback can all call it.
    """

    def __init__(self, *, preparation: RunPreparation | None, keep_home: bool) -> None:
        self.preparation = preparation
        self.keep_home = keep_home
        self.home: Path | None = None
        self.process: RuntimeProcess | None = None
        self._preparation_dropped = False
        self._home_dropped = False
        self._stopped = False

    def release(self, *, timeout_seconds: float) -> None:
        if not self._stopped:
            self._stopped = True
            process = self.process
            if process is not None and process.proc.poll() is None:
                try:
                    process.terminate(timeout_seconds=timeout_seconds)
                except BaseException:  # noqa: BLE001 - stopping is best effort
                    pass
        if not self._preparation_dropped:
            self._preparation_dropped = True
            if self.preparation is not None:
                self.preparation.cleanup()
        self._drop_home()

    def _drop_home(self) -> None:
        if self._home_dropped or self.home is None or self.keep_home:
            return
        if self.process is not None and self.process.proc.poll() is None:
            # The runtime is still alive; deleting its home under it would be a
            # read/write against a vanishing directory. A leftover is swept by
            # the composition root, which removes homes older than a day.
            return
        self._home_dropped = True
        remove_runtime_home(self.home)


def remove_runtime_home(path: Path) -> None:
    """Remove one run's home, tolerating the handles Windows still holds."""

    # Windows can briefly retain directory handles after the launcher exits.
    for delay in (0, 0.05, 0.1, 0.2, 0.4):
        if delay:
            time.sleep(delay)
        try:
            shutil.rmtree(path)
            return
        except FileNotFoundError:
            if not path.exists():
                return
        except OSError as exc:
            if os.name != "nt" or getattr(exc, "winerror", None) not in {5, 32, 145}:
                break
    logger.warning("could not remove DSH runtime home %s", path.name)


# ---------------------------------------------------------------------------
# Launch preparation
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class LaunchPlan:
    """Everything the child needs, plus what the caller must hand to the session."""

    home: Path
    args: tuple[str, ...]
    env: Mapping[str, str]
    redactions: tuple[str, ...]
    session_id: str
    provider_route: str
    receipt: Path | None = None
    mcp_receipt: Path | None = None
    #: ``None`` for the convergence-only adapter (focused tests, rollback path):
    #: without a Learning Profile there is no roster for a model tool to leave.
    allowed_model_tools: frozenset[str] | None = None
    published_skills: tuple[str, ...] = ()


def resolve_launch_args(config: DshRuntimeConfig) -> tuple[str, ...]:
    """The executable argv prefix for the ``dsh`` child."""

    if config.launch_args:
        return config.launch_args
    if config.dsh_bin is not None:
        return (str(Path(config.dsh_bin).expanduser().resolve()),)
    try:
        from deepseek_harness_runtime import resolve_bundled_launch_args  # noqa: PLC0415
    except ImportError as exc:
        raise RuntimeUnavailable(
            "the DSH runtime is not installed: neither an explicit dsh binary "
            "nor the deepseek-harness-runtime-bin package is available"
        ) from exc
    return tuple(resolve_bundled_launch_args())


def home_for(home_root: Path, run_id: str) -> Path:
    """This run's ``DSH_HOME``, refusing anything outside ``home_root``."""

    safe = "".join(ch if ch.isalnum() or ch in {"-", "_"} else "-" for ch in run_id)
    home = (home_root / safe).resolve()
    root = home_root.resolve()
    if home != root and root not in home.parents:
        raise RuntimeStartError("refusing a DSH home outside home_root")
    return home


def prepare_run_preparation(
    config: DshRuntimeConfig, request: RuntimeStartRequest
) -> RunPreparation | None:
    """Resolve this run's credential before anything touches disk."""

    source = config.run_preparation
    if source is None:
        return None
    try:
        return source.prepare(
            request.config, run_id=request.run_id, conversation_id=request.conversation_id,
        )
    except RuntimeStartError:
        raise
    except Exception as exc:  # noqa: BLE001 - a local config failure, not a 500
        raise RuntimeStartError(
            "the run's runtime configuration could not be prepared",
            code="MODEL_NOT_CONFIGURED",
        ) from exc


def launch_redactions(
    preparation: RunPreparation | None, env: Mapping[str, str]
) -> tuple[str, ...]:
    """Every value that must never reach a log line, event or response.

    The per-run preparation reports its credential; static config ``env`` can
    also carry a credential in experiment mode, so a credential-looking name
    contributes its value too.
    """

    values: list[str] = []
    if preparation is not None:
        values.extend(preparation.redactions)
    values.extend(credential_env_values(env))
    return tuple(dict.fromkeys(values))


def prepare_launch(
    config: DshRuntimeConfig,
    request: RuntimeStartRequest,
    patches: PatchInventory,
    launch_args: tuple[str, ...],
    resources: RunResources,
) -> LaunchPlan:
    """Create this run's home, patches, environment and argv.

    Records the home on ``resources`` as soon as it exists, so a failure here
    still releases it through the same protocol a settled run uses.
    """

    preparation = resources.preparation
    resolved_patches = patches.validated(() if preparation is None else preparation.patches)
    # The home holds session transcripts (user input / model output), so it is
    # private from creation and removed when the run settles.
    home = home_for(config.home_root, request.run_id)
    resources.home = home
    home.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(home, 0o700)

    policy = request.tool_policy
    include_artifacts = bool(
        config.profile_root is not None
        and policy is not None
        and GRANT_FREE_WRITE_TOOL in policy.allowed_tools
    )
    persona = home / "zhifan-teaching.yaml"
    write_private_text(
        persona,
        render_dsh_persona_patch(build_system_prompt()),
    )
    resolved_patches = (*resolved_patches, persona)

    receipt: Path | None = None
    mcp_receipt: Path | None = None
    published_skills: tuple[str, ...] = ()
    allowed_model_tools = set(MODEL_TOOL_NAMES)
    if config.profile_root is not None:
        skills = home / "skills"
        # A reused run id must not retain candidates from an older route.
        shutil.rmtree(skills, ignore_errors=True)
        allowed_skills = publish_run_skills(
            request, skills, include_artifacts=include_artifacts
        )
        published_skills = tuple(allowed_skills)
        profile_run_patch = home / "zhifan-learning-profile-run.json"
        write_private_text(
            profile_run_patch,
            run_skill_patch_text(skills, enabled=bool(allowed_skills)),
        )
        resolved_patches = (*resolved_patches, profile_run_patch)
        receipt = home / READY_FILENAME
        # A reused run id must never satisfy readiness with a stale file.
        receipt.unlink(missing_ok=True)
        if policy is not None and policy.allowed_tools:
            if config.db_path is None:
                raise RuntimeStartError(
                    "MCP domain tools require a run database",
                    code="MODEL_NOT_CONFIGURED",
                )
            mcp_receipt = home / MCP_READY_FILENAME
            mcp_receipt.unlink(missing_ok=True)
            mcp_config = home / MCP_CONFIG_FILENAME
            write_private_text(mcp_config, McpRunConfig(
                Path(config.db_path).resolve(),
                request.run_id,
                policy,
                mcp_receipt,
            ).to_text())
            mcp_patch = home / "zhifan-mcp.patch.json"
            write_private_text(mcp_patch, mcp_patch_text(
                mcp_config, timeout_ms=int(config.run_timeout_seconds * 1000),
            ))
            resolved_patches = (*resolved_patches, mcp_patch)
            allowed_model_tools.update(
                mcp_public_tool_name(name) for name in policy.allowed_tools
            )

    env = {
        "DSH_HOME": str(home),
        "DSH_TELEMETRY_DISABLED": "1",
        **dict(config.env),
    }
    if receipt is not None:
        env["ZHIFAN_PROFILE_READY"] = str(receipt)
    provider_route = request.config.provider or DEFAULT_PROVIDER_ROUTE
    if preparation is not None:
        # Child-process environment only: never os.environ. The value is the
        # credential; the preparation's name is unique per run.
        env.update(preparation.env)
        if preparation.provider_route:
            provider_route = preparation.provider_route

    args = (*launch_args, "--profile", config.profile)
    for patch in resolved_patches:
        args = (*args, "--patch", str(patch))

    return LaunchPlan(
        home=home,
        args=args,
        env=env,
        redactions=launch_redactions(preparation, env),
        session_id=_session_id(request),
        provider_route=provider_route,
        receipt=receipt,
        mcp_receipt=mcp_receipt,
        allowed_model_tools=(
            frozenset(allowed_model_tools) if config.profile_root is not None else None
        ),
        published_skills=published_skills,
    )


def _session_id(request: RuntimeStartRequest) -> str:
    # DSH derives OpenCode's affinity header from the SDK session ID. Each run
    # has its own DSH_HOME even when the ID follows the conversation.
    # The value rule is ``provider_headers.session_id_for`` -- the same one a
    # direct HTTP call follows -- with this run's own id as its fallback, so the
    # run path and a direct call in one conversation cannot drift apart (#520).
    return session_id_for(
        request.config.base_url,
        request.conversation_id,
        fallback=f"{DEFAULT_SESSION_PREFIX}{request.run_id}",
    )


def handshake(
    process: RuntimeProcess,
    plan: LaunchPlan,
    request: RuntimeStartRequest,
    config: DshRuntimeConfig,
) -> None:
    """Initialize, verify the readiness receipts, then send the first prompt.

    The order is the protocol's: the child must answer ``initialize`` before it
    publishes receipts, and nothing may be prompted before the receipts prove
    the patch set took effect.
    """

    try:
        process.request(
            "initialize",
            {
                "cwd": str(plan.home),
                "provider": plan.provider_route,
                "model": request.config.model_id,
                **(
                    {"maxTokens": request.config.max_output_tokens}
                    if request.config.max_output_tokens
                    else {}
                ),
            },
            timeout_seconds=config.initialize_timeout_seconds,
        )
        if plan.receipt is not None:
            validate_profile_receipt(plan.receipt)
        if plan.mcp_receipt is not None and request.tool_policy is not None:
            validate_mcp_receipt(
                plan.mcp_receipt,
                run_id=request.run_id,
                tools=frozenset(
                    name.replace(".", "_")
                    for name in request.tool_policy.allowed_tools
                ),
            )
        process.request(
            "session/prompt",
            {
                "sessionId": plan.session_id,
                "contentBlocks": [
                    {
                        "type": "text",
                        "text": build_prompt(
                            request, published_skills=plan.published_skills
                        ),
                    }
                ],
            },
            timeout_seconds=config.request_timeout_seconds,
        )
    except DshError as exc:
        process.terminate(timeout_seconds=config.cancel_timeout_seconds)
        message = redact_text(str(exc), plan.redactions)
        failure = classify_provider_error(
            message=message,
            http_status=extract_http_status(message),
            model_id=request.config.model_id,
        )
        raise RuntimeStartError(
            with_provider_context(
                message,
                provider=request.config.provider,
                provider_id=request.config.provider_profile_id,
                model_id=request.config.model_id,
                base_url=request.config.base_url,
            ),
            code=failure.domain_code,
            http_status=failure.http_status,
            provider_code=failure.provider_code,
        ) from exc


__all__ = [
    "DEFAULT_PROFILE",
    "DEFAULT_PROVIDER_ROUTE",
    "DshRuntimeConfig",
    "LaunchPlan",
    "PatchInventory",
    "RunResources",
    "handshake",
    "home_for",
    "launch_redactions",
    "prepare_launch",
    "prepare_run_preparation",
    "remove_runtime_home",
    "resolve_launch_args",
]
