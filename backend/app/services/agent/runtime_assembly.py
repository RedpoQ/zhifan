"""Startup assembly of the real Agent runtime (adapter-layer composition).

Why this module exists: the run API, the run service and the frozen runtime
contract must not know that DSH exists. Before this module the only place a real
:class:`DshRuntime` was ever constructed was a trial script, so production
started with an **empty** runtime registry and every run answered
``MODEL_NOT_CONFIGURED`` / ``no_runtime``.

The composition is deliberately conservative:

* assembly never blocks startup - the caller wraps it and a failed assembly
  leaves the registry empty, which the capability endpoint already reports as
  ``no_runtime`` instead of pretending the Agent is ready;
* a **static convergence patch is required**. It disables DSH's built-in shell,
  filesystem, web, delegation and workspace-instruction loaders. The Learning
  Profile then enables exactly one model-facing module, ``tool-skill``, and
  publishes only server-routed product skills into a per-run private directory.
  MCP domain tools are added by a separate per-run patch only when the frozen
  policy allows them; `mcp-resources` stays disabled. The static probe therefore
  proves one controlled skill loader, while the runtime receipt and actual tool
  events guard the per-run MCP surface. This does not prove OS-level sandboxing.
  DSH still uses ``sandbox/mode=workspace-write`` and ``approval=ask`` under the
  observed defaults;
* the runtime's ``home_root`` and the per-run credential artifacts live under the
  application data directory (``<data>/agent-runtime/...``), never ``~/.dsh``;
  both are ``0700`` and per-run homes are removed when a run settles;
* assembly pins and probes the DSH release before registering it; a binary whose
  tool configuration cannot be judged safe leaves the registry empty instead of
  trying a fallback. A failed probe names its step (``version`` / ``default-config`` /
  ``effective-config``), the exact argv and how long it ran, because
  ``no_runtime`` alone cannot tell a slow machine from a wrong binary; the same
  argv is reproducible with ``backend/scripts/dsh-probe-check.py``;

Version compatibility is capability-based: the reported version is logged and must
parse, but a binary that reports something else assembles when the capabilities
below hold. The two probe stages judge different things on purpose.

* The **default** roster is upstream's list and has not been through product
authorization yet, so only :data:`REQUIRED_SDK_MODULE_IDS` is enforced there;
  anything else may be present or absent. A module upstream removed (a newer
  release stops shipping ``tool-working-directory``) is therefore not a reason to
  refuse assembly; it cannot be enabled either, because nothing re-adds it.
* The **effective** roster has the product patches applied, so it is fail-closed.
  Every module that is still enabled must be one this product has reviewed, every
  convergence-disabled module that is still shipped must be disabled, the only
  model-facing tool may be ``tool-skill``, and the Learning Profile plugin must be
  present and enabled. An enabled module outside that reviewed set rejects
  assembly and is named by id, including an unknown id with no ``tool-`` prefix,
  because a new upstream module can register tools or inject context under any
  name.

Neither stage is a security proof on its own: the runtime receipt and the actual
tool events guard the per-run surface, and OS-level sandboxing is DSH's own
``sandbox/mode`` and ``approval`` behaviour, not something these probes verify.
"""

from __future__ import annotations

import logging
import os
import re
import subprocess
import tempfile
import time
from pathlib import Path
from threading import Thread

from app.services.agent.child_env import child_environment
from app.services.agent.dsh_runtime import (
    DEFAULT_PROFILE,
    DshRuntime,
    DshRuntimeConfig,
)
from app.services.agent.dsh_runtime_selection import ResolvedLaunch, active_launch
from app.services.agent.learning_profile import (
    PLUGIN_ID,
    PROFILE_DIRNAME,
    PROFILE_ID,
    materialize_learning_profile,
)
from app.services.agent.prompt import PRODUCT_PERSONA, render_dsh_persona_patch
from app.services.agent.run_credential_delivery import (
    RUN_CONFIG_DIRNAME,
    STALE_RUN_SECONDS,
    PerRunRuntimeEnvironment,
    sweep_stale_directories,
    write_private_text,
)
from app.services.agent.runtime_registry import (
    RuntimeSource,
    dsh_runtime_info,
    native_runtime_info,
)
from app.storage.database import infer_data_dir_from_db_path

logger = logging.getLogger(__name__)

DSH_BIN_ENV = "ZHIFAN_DSH_BIN"
AGENT_RUNTIME_ENV = "ZHIFAN_AGENT_RUNTIME"
EXPECTED_DSH_VERSION = "0.2.1-rc.5"
#: Raised from 3.0 s on 2026-12-05: the packaged Windows build reported
#: ``no_runtime`` on every start with ``DSH probe failed (TimeoutExpired)``, so the
#: sidebar could never hold a conversation. A cold ``--dump-config`` on that machine
#: (Node v24.14.1 over the bundled runtime) exceeds 3 s, while a warm ``--version``
#: takes 0.21 s - the bound was measuring disk temperature, not the harness. 20 s
#: still bounds a wedged probe; it does not weaken the version/module checks.
DSH_PROBE_TIMEOUT_SECONDS = 20.0
REQUIRED_SDK_MODULE_IDS = frozenset((
    "sdk-app-startup",
    "sdk-jsonrpc-server",
    "agent",
    "agent-loop",
    "llm",
    "llm-pi-ai",
    "system-prompt",
    "tools",
    "skill",
    "skill-filesystem",
    "tool-skill",
))
EXPECTED_SDK_MODULE_IDS = frozenset((
    "tool-plugin-manager", "plugin-manager", "timer", "hmr", "llm",
    "deepseek-llm-api-extensions", "session", "session-log-deepseek", "typert",
    "typert-loader", "typert-gateway", "remote-access", "session-title",
    "session-title-llm", "user-questions", "agent", "plugin-package-inventory-deepseek",
    "agent-default-model", "jobs", "llm-retry", "config-editor", "settings",
    "authorization", "deepseek-account", "credentials", "llm-pi-ai",
    "session-persistence-jsonl", "attachment-local", "session-query-sqlite",
    "working-directory", "tool-working-directory", "session-projection", "storage",
    "storage-json", "storage-domain", "session-projection-cache", "otel",
    "session-telemetry-otel", "subprocess", "sandbox", "sandbox-policy",
    "bash-sandbox", "pwsh-sandbox", "approval", "permission", "shell-env",
    "tool-bash", "tool-pwsh", "tool-jobs", "fs-observation-policy", "tool-fs",
    "tool-fs-search", "agent-instructions", "skill", "skill-filesystem", "tool-skill",
    "commands", "command-feedback", "goal", "goal-round-driver", "command-goal",
    "plan-mode", "token-meter", "compaction-basic", "command-compact", "subagent",
    "subagent-spawn-in-process", "subagent-fork-in-process", "tool-subagent-control",
    "tool-subagent-list-agents", "tool-subagent", "tool-subagent-fork", "ptc-runtime",
    "workflow-ptc", "tool-workflow", "timeout-policy", "spill-local", "spill-policy",
    "session-checkpoint-policy", "tool-result-pruner", "image-offload", "tool-todo",
    "tool-goal", "repeat-tool-reminder", "web", "web-search-deepseek",
    "web-deepseek-api", "web-fetch-http", "tool-web", "mcp-resources", "tools",
    "system-prompt", "agent-loop", "fs-sandbox", "llm-deepseek",
    "llm-deepseek-account", "sdk-app-startup", "sdk-jsonrpc-server",
    "workspace-dependencies", "skill-office",
))
REVIEWED_INFRASTRUCTURE_MODULE_IDS = frozenset((
    "tool-registry-native",
    "session-data-persisted",
    "deepseek-auth",
))
REVIEWED_ENABLED_MODULE_IDS = (
    EXPECTED_SDK_MODULE_IDS
    | REVIEWED_INFRASTRUCTURE_MODULE_IDS
    | frozenset((PLUGIN_ID,))
)
RUNTIME_DIRNAME = "agent-runtime"
DSH_HOMES_DIRNAME = "dsh-homes"
CONVERGENCE_PATCH_FILENAME = "convergence.patch.yml"
PERSONA_PATCH_FILENAME = "persona.patch.yml"

CONVERGENCE_DISABLED_MODULES: tuple[str, ...] = (
    # shell / filesystem / network
    "tool-bash",
    "tool-pwsh",
    "tool-jobs",
    "tool-plugin-manager",
    "tool-fs",
    "tool-fs-search",
    "tool-web",
    "tool-skill",
    # workspace / interaction tools
    "tool-working-directory",
    "mcp-resources",
    # delegation and orchestration
    "tool-subagent-control",
    "tool-subagent-list-agents",
    "tool-subagent",
    "tool-subagent-fork",
    "tool-workflow",
    # planning / bookkeeping tools
    "plan-mode",
    "tool-todo",
    "tool-goal",
    "workspace-dependencies",
    # not a tool, but it would inject the checkout's agent instructions into the
    # prompt and send it to the provider; the product owns its own system prompt.
    "agent-instructions",
)
REVIEWED_SAFE_MODULE_IDS = REVIEWED_ENABLED_MODULE_IDS - frozenset(
    CONVERGENCE_DISABLED_MODULES
)


def _convergence_disabled_module_ids(modules: list[dict[str, str]]) -> list[str]:
    """Every shipped module that is not in the reviewed safe enabled set."""

    return [
        module["id"]
        for module in modules
        if module["id"] not in REVIEWED_SAFE_MODULE_IDS
    ]


def convergence_patch_text(
    default_modules: list[dict[str, str]] | None = None,
) -> str:
    """The profile patch that replaces DSH's default tool roster."""

    disabled = (
        list(CONVERGENCE_DISABLED_MODULES)
        if default_modules is None
        else _convergence_disabled_module_ids(default_modules)
    )
    lines = [
        "# Generated by Zhifan at startup; the Learning Profile re-enables only",
        "# tool-skill after this convergence layer disables the built-in roster.",
    ]
    for module_id in disabled:
        lines += [f"- id: {module_id}", "  disabled: true"]
    return "\n".join(lines) + "\n"


def persona_patch_text() -> str:
    """The static profile patch that installs the product persona.

    DSH composes its system prompt from the ``system-prompt`` module's
    ``personaPrefix``; this overlay is what makes the learning behaviour contract
    above the model instead of a request inside the user turn. Verified against
    the shipped runtime with ``--dump-config`` (the overlay wins over the profile
    layer) and locked by a test that reads the written file.
    """

    return render_dsh_persona_patch(PRODUCT_PERSONA)


DSH_VERSION_PATTERN = re.compile(
    r"(?P<major>[0-9]{1,4})\.(?P<minor>[0-9]{1,4})\.(?P<patch>[0-9]{1,4})"
    r"(?P<suffix>[-+][0-9A-Za-z][0-9A-Za-z.+-]{0,31})?"
)


def _parse_dsh_version(output: str) -> str:
    """The reported release, kept for diagnostics, or a refusal to name the binary.

    The version is not an allowlist: any release whose capabilities pass assembles.
    It still has to be readable, because the failure detail quotes it back and
    ``<unparseable>`` tells the user nothing about which binary was probed.
    """

    version = output.strip()
    if DSH_VERSION_PATTERN.fullmatch(version) is None:
        raise ValueError(
            "DSH version is unparseable: "
            f"{version[:64]!r} is not a version string"
        )
    return version


def _parse_module_blocks(config_text: str) -> list[dict[str, str]]:
    """Read the id/name/disabled fields from DSH's dumped YAML module list.

    The exported config contains JavaScript expression scalars that have no
    safe YAML representation in Python. This narrow reader intentionally parses
    only the three scalar fields needed for the security decision and rejects
    malformed module headers/duplicate ids.
    """

    modules: list[dict[str, str]] = []
    current: dict[str, str] | None = None
    for line in config_text.splitlines():
        if line.startswith("- id:"):
            if current is not None:
                modules.append(current)
            match = re.fullmatch(r"- id:\s*([^\s#]+)\s*", line)
            if match is None:
                raise ValueError("malformed DSH module id")
            current = {"id": match.group(1)}
            continue
        if current is None:
            continue
        match = re.fullmatch(r"\s{2}(name|disabled):\s*(.*?)\s*", line)
        if match is not None:
            current[match.group(1)] = match.group(2)
    if current is not None:
        modules.append(current)
    ids = [module["id"] for module in modules]
    if not ids or len(ids) != len(set(ids)):
        raise ValueError("DSH config has no modules or duplicate module ids")
    return modules


def _validate_convergence_patch(text: str, expected_module_ids: list[str]) -> None:
    """Reject empty, incomplete, malformed, or duplicated generated overlays."""

    if not text.strip():
        raise ValueError("generated convergence patch is empty")
    expected = set(expected_module_ids)
    found: list[str] = []
    lines = text.splitlines()
    index = 0
    while index < len(lines):
        line = lines[index]
        if not line or line.startswith("#"):
            index += 1
            continue
        match = re.fullmatch(r"- id: ([A-Za-z0-9_.-]+)", line)
        if match is None or index + 1 >= len(lines) or lines[index + 1] != "  disabled: true":
            raise ValueError("generated convergence patch is not parseable")
        found.append(match.group(1))
        index += 2
    if len(found) != len(expected) or set(found) != expected:
        raise ValueError(
            "generated convergence patch module count mismatch "
            f"(expected={len(expected)}, actual={len(found)})"
        )
    if len(found) != len(set(found)):
        raise ValueError("generated convergence patch contains duplicate module ids")


PROBE_STEPS: tuple[tuple[str, str], ...] = (
    ("--version", "version"),
    ("--dump-default-config", "default-config"),
    ("--dump-config", "effective-config"),
)
PROBE_ARGV_LIMIT = 600
PROBE_STDERR_LIMIT = 400


def _probe_step(args: tuple[str, ...]) -> str:
    """Name the probe by its distinguishing flag, for a detail a user can act on."""

    for flag, step in PROBE_STEPS:
        if flag in args:
            return step
    return "unknown"


def _probe_argv(launch: tuple[str, ...], args: tuple[str, ...]) -> str:
    """The reproducible command line, quoted the way a shell would show it.

    ``PROBE_ARGV_LIMIT`` bounds it: the detail is shown to a user and logged
    whole. An over-long vector keeps its head and its tail, because the head
    names the executable and the tail carries the flags that identify the step.
    """

    parts = [
        f'"{part}"' if part and any(character in part for character in ' \t"') else part
        for part in (*launch, *args)
    ]
    text = " ".join(parts)
    if len(text) <= PROBE_ARGV_LIMIT:
        return text
    head = PROBE_ARGV_LIMIT * 3 // 5
    tail = PROBE_ARGV_LIMIT - head
    return f"{text[:head]}...{text[-tail:]}"


def _run_dsh_probe(
    launch: tuple[str, ...],
    args: tuple[str, ...],
    home: Path,
    *,
    step: str | None = None,
) -> str:
    """Run one bounded probe; any failure names its step, argv and elapsed time.

    The probe's output goes to temporary files rather than pipes. With pipes the
    call finishes only when the read ends see EOF, so a descendant that inherits
    the write end keeps it waiting until the timeout: the packaged Windows IPC
    worker reported ``DSH probe failed (TimeoutExpired)`` after 20 s on
    ``--version`` with its stack parked in
    ``communicate -> _readerthread -> fh.read()``, which left every desktop
    sidebar at ``no_runtime``. A file makes the exit status the whole completion
    condition; stdin is ``DEVNULL`` so nothing waits on the caller's console.
    """

    # The probe runs the same executable the runtime will run, so it needs the
    # same inherited variables; the list has one owner (``child_env``). A probe
    # that drops them fails with exit status 127 and reports a missing binary
    # that is really a missing ``PATH``/``LD_LIBRARY_PATH``.
    name = step or _probe_step(args)
    argv = _probe_argv(launch, args)
    environment = child_environment({
        "DSH_HOME": str(home),
        "DSH_TELEMETRY_DISABLED": "1",
    })
    started = time.monotonic()
    with tempfile.TemporaryFile() as out_file, tempfile.TemporaryFile() as err_file:
        try:
            completed = subprocess.run(
                [*launch, *args],
                check=False,
                stdin=subprocess.DEVNULL,
                stdout=out_file,
                stderr=err_file,
                timeout=DSH_PROBE_TIMEOUT_SECONDS,
                env=environment,
                cwd=str(home),
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise ValueError(
                f"DSH probe step={name} failed ({type(exc).__name__}) "
                f"after {time.monotonic() - started:.2f}s "
                f"(limit {DSH_PROBE_TIMEOUT_SECONDS:.1f}s); argv: {argv}"
            ) from None
        out_file.seek(0)
        err_file.seek(0)
        stdout_text = out_file.read().decode("utf-8", "replace")
        stderr_text = err_file.read().decode("utf-8", "replace").strip()
    if completed.returncode != 0:
        raise ValueError(
            f"DSH probe step={name} exited with status {completed.returncode} "
            f"after {time.monotonic() - started:.2f}s; "
            f"stderr: {stderr_text[-PROBE_STDERR_LIMIT:] or '<empty>'}; argv: {argv}"
        )
    return stdout_text


#: Exact ``(id, name)`` pairs for rc.5 middleware modules whose package name
#: matches ``@deepseek-ai/dsh-tool-*`` but that wrap tool dispatch rather than
#: exposing a model tool. Both stay enabled in the real rc.5 composition; an id
#: or package name mismatch is treated as a possible tool module (fail closed).
#: Evidence: rc.5 ``--dump-config`` with the product patches (2026-11-16).
NON_TOOL_MIDDLEWARE = frozenset((
    ("timeout-policy", "@deepseek-ai/dsh-tool-call-timeout-policy"),
    ("tool-result-pruner", "@deepseek-ai/dsh-compaction-tool-result-pruner"),
    ("tool-registry-native", "@deepseek-ai/dsh-tool-registry-native"),
))
_NON_TOOL_MIDDLEWARE_IDS = frozenset(module_id for module_id, _ in NON_TOOL_MIDDLEWARE)
_NON_TOOL_MIDDLEWARE_PACKAGES = frozenset(package for _, package in NON_TOOL_MIDDLEWARE)


def _is_model_tool_module(module: dict[str, str]) -> bool:
    module_id = module.get("id", "")
    module_name = module.get("name", "").strip("'\" ")
    if (module_id, module_name) in NON_TOOL_MIDDLEWARE:
        return False
    if module_id in _NON_TOOL_MIDDLEWARE_IDS or module_name in _NON_TOOL_MIDDLEWARE_PACKAGES:
        return True
    return (
        module_id.startswith("tool-")
        or module_name.startswith("tool-")
        or module_name.startswith("@deepseek-ai/dsh-tool-")
    )


def validate_dsh_configuration(
    launch: tuple[str, ...],
    temporary_parent: Path,
    probe: dict[str, str | None],
) -> tuple[str, float]:
    """Probe version, shipped ids, and the composed Learning Profile once.

    ``probe`` records the stage being judged and the release already read, so a
    rejection can name both without re-running any probe.
    """

    started = time.monotonic()
    with tempfile.TemporaryDirectory(
        prefix="dsh-assembly-", dir=temporary_parent.resolve()
    ) as temporary:
        probe_root = Path(temporary).resolve()
        home = probe_root / "isolated-home"
        home.mkdir(mode=0o700)
        patch = probe_root / CONVERGENCE_PATCH_FILENAME
        persona = probe_root / PERSONA_PATCH_FILENAME
        persona.write_text(persona_patch_text(), encoding="utf-8", newline="\n")
        profile = materialize_learning_profile(probe_root / PROFILE_DIRNAME)

        probe["step"] = "version"
        version = _parse_dsh_version(_run_dsh_probe(launch, ("--version",), home, step="version"))
        probe["version"] = version
        logger.info("DSH probe version=%s reference=%s", version, EXPECTED_DSH_VERSION)

        probe["step"] = "default-config"
        default_config = _run_dsh_probe(
            launch,
            ("--profile", DEFAULT_PROFILE, "--dump-default-config"),
            home,
            step="default-config",
        )
        default_modules = _parse_module_blocks(default_config)
        default_ids = {module["id"] for module in default_modules}
        missing = sorted(REQUIRED_SDK_MODULE_IDS - default_ids)
        if missing:
            raise ValueError(f"DSH default config is missing required module id: {missing[0]}")
        convergence_text = convergence_patch_text(default_modules)
        disabled_ids = _convergence_disabled_module_ids(default_modules)
        _validate_convergence_patch(convergence_text, disabled_ids)
        patch.write_text(convergence_text, encoding="utf-8", newline="\n")

        probe["step"] = "effective-config"
        effective_config = _run_dsh_probe(
            launch,
            (
                "--profile", DEFAULT_PROFILE,
                "--patch", str(patch),
                "--patch", str(persona),
                "--patch", str(profile.patch),
                "--dump-config",
            ),
            home,
            step="effective-config",
        )
        effective_modules = _parse_module_blocks(effective_config)
        by_id = {module["id"]: module for module in effective_modules}
        if PLUGIN_ID not in by_id:
            raise ValueError(f"effective DSH config is missing the Learning Profile plugin: {PLUGIN_ID}")
        if by_id[PLUGIN_ID].get("disabled") == "true":
            raise ValueError("Learning Profile Cordis plugin is disabled")
        if by_id.get("tool-skill") is None:
            raise ValueError("Learning Profile is missing the controlled skill tool module: tool-skill")
        if by_id["tool-skill"].get("disabled") == "true":
            raise ValueError("Learning Profile did not enable the controlled skill tool")
        unreviewed = sorted(
            module.get("id", "")
            for module in effective_modules
            if module.get("disabled") != "true"
            and module.get("id") not in REVIEWED_ENABLED_MODULE_IDS
        )
        enabled_tools = [
            module.get("id", "")
            for module in effective_modules
            if module.get("disabled") != "true" and _is_model_tool_module(module)
        ]
        unexpected_tools = [module_id for module_id in enabled_tools if module_id != "tool-skill"]
        if unexpected_tools:
            safe_tool_ids = [
                item for item in unexpected_tools
                if re.fullmatch(r"[A-Za-z0-9_.-]{1,100}", item)
            ][:5]
            extra_tools = len(unexpected_tools) - len(safe_tool_ids)
            raise ValueError(
                "effective config exposes enabled tool module(s): "
                + (", ".join(safe_tool_ids) if safe_tool_ids else "<unrecognized id>")
                + (f" (+{extra_tools} more)" if extra_tools > 0 else "")
            )
        if enabled_tools != ["tool-skill"]:
            raise ValueError("Learning Profile did not expose exactly the controlled skill tool")
        if unreviewed:
            safe_ids = [
                item for item in unreviewed
                if re.fullmatch(r"[A-Za-z0-9_.-]{1,100}", item)
            ][:5]
            extra = len(unreviewed) - len(safe_ids)
            raise ValueError(
                "effective config enables module id(s) outside the reviewed set: "
                + (", ".join(safe_ids) if safe_ids else "<unrecognized id>")
                + (f" (+{extra} more)" if extra > 0 else "")
            )
        for module_id in set(disabled_ids) - {"tool-skill"}:
            module = by_id.get(module_id)
            if module is not None and module.get("disabled") != "true":
                raise ValueError(f"Learning Profile did not disable module id: {module_id}")
    return convergence_text, time.monotonic() - started


PACKAGED_DSH_ROOT = Path(__file__).resolve().parents[4] / "runtime" / "dsh"


def resolve_dsh_launch(explicit: Path | None = None) -> tuple[str, ...]:
    """Resolve one launch vector for both assembly probes and runtime runs."""

    configured = explicit if explicit is not None else os.environ.get(DSH_BIN_ENV)
    if configured:
        launch = (str(Path(configured).expanduser().resolve()),)
        source = RuntimeSource.EXPLICIT
    elif (activated := active_launch()) is not None:
        launch, source = activated
    elif PACKAGED_DSH_ROOT.is_dir():
        entry = PACKAGED_DSH_ROOT / "node_modules" / "@deepseek-ai" / "dsh" / "lib" / "bin.js"
        if not entry.is_file():
            logger.warning("packaged DSH CLI is missing")
            return ()
        launch = (str(PACKAGED_DSH_ROOT / "node.exe"), str(entry))
        source = RuntimeSource.PACKAGED
    else:
        try:  # noqa: PLC0415 - optional runtime package
            from deepseek_harness_runtime import resolve_bundled_launch_args

            launch = tuple(map(str, resolve_bundled_launch_args()))
        except Exception as exc:  # noqa: BLE001 - absence is a valid state
            logger.info("no bundled DSH runtime available: %s", exc)
            return ()
        source = RuntimeSource.BUNDLED

    if launch and Path(launch[0]).is_file() and os.access(launch[0], os.X_OK):
        return ResolvedLaunch(launch, source)
    if configured:
        logger.error("explicit DSH binary unusable: %s; no substitution", configured)
        return ResolvedLaunch((), source)
    logger.warning("DSH runtime candidate is not a usable executable")
    return ()


def _publish_outcome(services, detail: str | None, info=None) -> None:
    """Record how this attempt ended, so ``GET /api/agent/capability`` can say it.

    Kept separate from logging: the log is for us, the detail is for the user who
    sees "Agent 暂不可用" and needs to know whether to configure a key, install a
    runtime, or wait for a probe.
    """

    services.runtimes.note_assembly_detail(detail)
    services.runtimes.note_runtime_info(info)


def _register_native_runtime(services) -> bool:
    from app.services.agent.native_runtime import NativePythonRuntime

    adapter = NativePythonRuntime(
        providers=services.providers,
        catalog=services.catalog,
        context=services.context,
        dispatcher=services.dispatcher,
    )
    services.runtimes.register(adapter)
    _publish_outcome(services, None, native_runtime_info())
    logger.info("agent runtime assembled: kind=%s in-process", adapter.kind)
    return True


def register_persisted_runtime(
    services,
    *,
    data_dir: Path | str,
    dsh_bin: Path | None = None,
) -> bool:
    """Register the locked DSH runtime when available.

    ``services`` is the composition root's :class:`AgentServices`: the adapter
    reads credentials through ``services.providers`` (the owner of the target
    rule) and is installed into ``services.runtimes``. Returns whether a runtime
    was assembled; ``False`` is the honest ``no_runtime`` state.
    """

    if os.environ.get(AGENT_RUNTIME_ENV, "").strip().lower() == "native":
        return _register_native_runtime(services)
    launch = resolve_dsh_launch(dsh_bin)
    source = launch.source if isinstance(launch, ResolvedLaunch) else None
    if not launch:
        reason = (
            "显式指定的 DSH 运行时不可用或不可执行（不会替换为其他版本）"
            if source is RuntimeSource.EXPLICIT
            else "找不到可执行的 DSH 运行时（既没有显式 dsh_bin，也没有安装 runtime 包）"
        )
        logger.warning("agent runtime assembly rejected: no usable DSH executable (no_runtime)")
        _publish_outcome(services, reason, dsh_runtime_info(failed_step="launch"))
        return False

    probe: dict[str, str | None] = {"step": "prepare", "version": None}
    try:
        convergence_text, probe_seconds = validate_dsh_configuration(
            launch, Path(data_dir).parent, probe
        )
    except (OSError, ValueError) as exc:
        logger.warning(
            "agent runtime assembly rejected (no_runtime): %s",
            str(exc),
        )
        _publish_outcome(
            services,
            f"运行时探测失败：{exc}",
            dsh_runtime_info(probe["version"], source, failed_step=probe["step"]),
        )
        return False
    logger.info("agent runtime security probes passed in %.3fs", probe_seconds)

    root = (Path(data_dir) / RUNTIME_DIRNAME).resolve()
    homes = root / DSH_HOMES_DIRNAME
    try:
        root.mkdir(parents=True, exist_ok=True)
        _chmod_private(root)
        homes.mkdir(mode=0o700, parents=False, exist_ok=True)
        _chmod_private(homes)
        # The static security layer is a named artifact of this assembly. If it
        # cannot be written, assembling would run DSH with its default tool
        # roster, so the honest answer is no_runtime.
        convergence = root / CONVERGENCE_PATCH_FILENAME
        write_private_text(convergence, convergence_text)
        profile = materialize_learning_profile(root / PROFILE_DIRNAME)
    except OSError as exc:
        logger.warning(
            "agent runtime not assembled (no_runtime): runtime directory or "
            "convergence patch could not be written: %s",
            exc,
        )
        _publish_outcome(
            services,
            f"运行时目录或收敛补丁写入失败：{exc}",
            dsh_runtime_info(probe["version"], source, failed_step="prepare"),
        )
        return False

    # A crash can leave a prepared run directory or a per-run DSH home behind.
    # Both are inputs we own; only stale directories are removed.
    preparation = PerRunRuntimeEnvironment(
        root=root / RUN_CONFIG_DIRNAME,
        credentials=services.providers,
    )
    preparation.sweep_stale(max_age_seconds=STALE_RUN_SECONDS)
    sweep_stale_directories(homes, max_age_seconds=STALE_RUN_SECONDS)

    adapter = DshRuntime(
        DshRuntimeConfig(
            home_root=homes,
            launch_args=launch,
            patches=(convergence, profile.patch),
            profile_root=profile.root,
            db_path=services.context.db_path,
            run_preparation=preparation,
        )
    )
    services.runtimes.register(adapter)
    _publish_outcome(services, None, dsh_runtime_info(probe["version"], source))
    logger.info(
        "agent runtime assembled: kind=%s bin=%s home_root=%s profile=%s tools=controlled-skill",
        adapter.kind,
        launch[0],
        homes,
        PROFILE_ID,
    )
    return True


def start_persisted_runtime_assembly(
    services,
    *,
    data_dir: Path | str | None = None,
    dsh_bin: Path | None = None,
) -> Thread | None:
    """Start one background attempt unless a runtime is installed or loading."""

    root = data_dir if data_dir is not None else infer_data_dir_from_db_path(
        Path(services.context.db_path)
    )
    if not services.runtimes.claim_assembly():
        return None

    def _assemble() -> None:
        assembled = False
        try:
            assembled = register_persisted_runtime(
                services, data_dir=root, dsh_bin=dsh_bin
            )
        except Exception as exc:  # noqa: BLE001 - a background thread must not die loudly
            logger.warning("Agent runtime assembly failed in background: %s", exc)
            _publish_outcome(services, f"运行时装配异常：{exc}")
        finally:
            services.runtimes.finish_assembly(
                assembled=assembled,
                detail=getattr(services.runtimes, "assembly_detail", None),
            )

    logger.info("agent runtime assembly started in background (business ready does not wait)")
    # daemon: a process that exits mid-probe must not wait for the harness.
    thread = Thread(target=_assemble, name="agent-runtime-assembly", daemon=True)
    try:
        thread.start()
    except RuntimeError:
        services.runtimes.finish_assembly(assembled=False)
        raise
    return thread


def _chmod_private(path: Path) -> None:
    try:
        os.chmod(path, 0o700)
    except OSError:  # pragma: no cover - non-POSIX filesystems
        pass


__all__ = [
    "AGENT_RUNTIME_ENV",
    "CONVERGENCE_DISABLED_MODULES",
    "CONVERGENCE_PATCH_FILENAME",
    "DSH_BIN_ENV",
    "EXPECTED_DSH_VERSION",
    "NON_TOOL_MIDDLEWARE",
    "PERSONA_PATCH_FILENAME",
    "PROBE_STEPS",
    "PROFILE_DIRNAME",
    "PROFILE_ID",
    "REQUIRED_SDK_MODULE_IDS",
    "REVIEWED_ENABLED_MODULE_IDS",
    "REVIEWED_INFRASTRUCTURE_MODULE_IDS",
    "RUNTIME_DIRNAME",
    "convergence_patch_text",
    "persona_patch_text",
    "register_persisted_runtime",
    "resolve_dsh_launch",
    "start_persisted_runtime_assembly",
]
