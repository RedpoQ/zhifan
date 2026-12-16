"""Shared L2 fixtures: one real RunService path, two fixture runtimes.

Why a support module (and not per-test copies): the same launch has to be read two
ways — what Native posts over HTTP, and what DSH receives as ``--patch`` bytes plus
``session/prompt``. Keeping the request shape, the snapshot and the DSH launcher in
one place is what makes the two evidence sets comparable, and it lets the same
checks run against a *different* product worktree read-only (see
``.logs/fusion-02-qa/`` cross-worktree scripts) without importing test modules.

Nothing here needs a port, a credential or a real provider:

* the HTTP endpoint is ``tests/support/fake_openai_provider.py`` (loopback, OS-assigned port);
* the DSH binary is ``tests/fixtures/stub_dsh.py`` launched through a ``/bin/sh`` shim;
* the credential is an in-memory double; the request still goes through real
  ``httpx`` transport to the loopback fixture.
"""

from __future__ import annotations

import inspect
import json
import shlex
import sys
import time
from pathlib import Path

from app.services.agent.dsh_runtime import DshRuntime, DshRuntimeConfig
from app.services.agent.provider_service import (
    CREDENTIAL_OK,
    CREDENTIAL_REF_PREFIX,
    CredentialResolution,
)
from app.services.agent.run_service import RunService
from app.services.agent.runtime_adapter import RuntimeConfigSnapshot, RuntimeStartRequest
from app.services.agent.runtime_assembly import convergence_patch_text, persona_patch_text
from app.services.agent.teaching import TeachingMode
from app.services.agent.usage_service import ProviderProfile

TESTS_DIR = Path(__file__).resolve().parents[1]
STUB_DSH = TESTS_DIR / "fixtures" / "stub_dsh.py"

INPUT = "我不太懂二叉树的中序遍历，先给我讲讲"
#: The resolver's wire shape (``learning_context.LearningContext.to_wire``): the
#: material block is flat, so the rendered prompt really carries the excerpt.
LEARNING_CONTEXT = {
    "goal": {"name": "搞懂二叉树的三种遍历"},
    "material": {
        "documentTitle": "数据结构讲义",
        "unitTitle": "二叉树遍历",
        "excerpt": "中序遍历：左子树 → 根 → 右子树。",
        "truncated": False,
        "limitations": ["仅当前学习单元"],
    },
}
HISTORY_TURN = "先复习一下遍历的定义。"
TEACHING = TeachingMode.GUIDED.value

#: Product Native surface: read tools + ``artifact.create`` + the two note
#: tools that Native may only *propose* (their handler never runs until the
#: user confirms). Declared independently of the adapter expression so a
#: widening fails here first.
EXPECTED_NATIVE_TOOL_WIRE_NAMES = {
    "document_chunk_sources",
    "document_list",
    "document_read_unit",
    "document_search",
    "review_queue",
    "review_task",
    "artifact_create",
    "note_create",
    "note_patch",
}


class FakeCredentials:
    """In-memory credential resolution: the run still posts over real HTTP."""

    def __init__(self) -> None:
        self._resolution = CredentialResolution(
            status=CREDENTIAL_OK, secret="sk-fixture-not-a-key")

    def resolve_credential(self, provider_id: str, *, base_url: str) -> CredentialResolution:
        return self._resolution


def profile(base_url: str, *, protocol: str = "openai-compatible") -> ProviderProfile:
    return ProviderProfile(
        profile_id="profile-fixture",
        provider="fixture",
        model_id="fixture-model",
        base_url=base_url,
        protocol=protocol,
        credential_ref=f"{CREDENTIAL_REF_PREFIX}profile-fixture",
        capabilities=frozenset({"tools"}),
        max_output_tokens=512,
        timeout_seconds=20,
    )


def snapshot(
    base_url: str, *, protocol: str = "openai-compatible", provider: str = "fixture",
) -> RuntimeConfigSnapshot:
    return RuntimeConfigSnapshot(
        provider_profile_id="profile-fixture",
        provider=provider,
        model_id="fixture-model",
        base_url=base_url,
        credential_ref=f"{CREDENTIAL_REF_PREFIX}profile-fixture",
        capabilities=frozenset({"tools"}),
        max_output_tokens=512,
        timeout_seconds=20,
    )


def context(*, teaching: dict[str, object] | None = None) -> dict[str, object]:
    return {
        "teaching": teaching if teaching is not None else {"mode": TEACHING},
        "learningContext": LEARNING_CONTEXT,
        "history": {"omitted": 0, "truncated": False, "hasOlder": False},
    }


def wait_terminal(runs: RunService, run_id: str, timeout: float = 30.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        record = runs.get_run(run_id)
        if record.state in {"completed", "failed", "cancelled", "interrupted"}:
            return record
        time.sleep(0.01)
    raise AssertionError(f"run {run_id} did not settle within {timeout}s")


#: Version strategy: the per-run read authorization added ``authorized_material``
#: to ``create_run``. A build without it is still testable, it just cannot scope
#: reads, so the stamp is only passed when the target supports it.
SUPPORTS_AUTHORIZED_MATERIAL = (
    "authorized_material" in inspect.signature(RunService.create_run).parameters)


def material_context():
    """One explicitly selected learning unit, frozen at its revision."""

    from app.services.agent.learning_context import MaterialContext

    return MaterialContext(
        document_id="d1",
        learning_unit_id="d1-u1",
        content_revision_id="r1",
        document_title="数据结构讲义",
        unit_title="二叉树遍历",
        excerpt="中序遍历：左子树 → 根 → 右子树。",
        char_count=len("中序遍历：左子树 → 根 → 右子树。"),
        truncated=False,
        unit_status="ready",
        fingerprint="a" * 64,
    )


def start_run(
    runtime, *, db_path: Path, config: RuntimeConfigSnapshot, catalog,
    conversation=(), teaching: dict[str, object] | None = None,
    authorized_material=None,
) -> tuple[RunService, object, object]:
    from app.services.agent.memory_store import MemoryAgentStore

    runs = RunService(MemoryAgentStore(), tool_catalog=catalog)
    extra = {}
    if authorized_material is not None and SUPPORTS_AUTHORIZED_MATERIAL:
        extra["authorized_material"] = authorized_material
    record = runs.create_run(
        conversation_id="conv-fixture",
        user_input=INPUT,
        runtime_kind=runtime.kind,
        config=config,
        context=context(teaching=teaching),
        selected_tools=tuple(catalog.names()),
        **extra,
    )
    runs.start_run(record.id, adapter=runtime, conversation=tuple(conversation))
    settled = wait_terminal(runs, record.id)
    return runs, record, settled


def expected_request(record, config, catalog) -> RuntimeStartRequest:
    """The request RunService froze for this run (same fields, same order)."""

    from app.services.agent.policy_snapshot import create_tool_policy_snapshot

    policy = create_tool_policy_snapshot(
        catalog, selected_tools=tuple(catalog.names()), source="run_creation")
    return RuntimeStartRequest(
        run_id=record.id,
        config=config,
        user_input=record.user_input,
        conversation=(),
        tool_names=tuple(sorted(policy.allowed_tools)),
        context=dict(record.context),
        conversation_id="conv-fixture",
    )


def write_stub_binary(directory: Path) -> Path:
    """A ``dsh``-shaped executable that runs the stdio fixture."""

    binary = directory / "dsh-stub"
    binary.write_text(
        "#!/bin/sh\n"
        f"exec {shlex.quote(sys.executable)} {shlex.quote(str(STUB_DSH))} \"$@\"\n",
        encoding="utf-8", newline="\n",
    )
    binary.chmod(0o755)
    return binary


def dsh_patches(directory: Path) -> tuple[Path, Path]:
    directory.mkdir(mode=0o700, exist_ok=True)
    convergence = directory / "convergence.patch.yml"
    convergence.write_text(convergence_patch_text(), encoding="utf-8", newline="\n")
    persona = directory / "persona.patch.yml"
    persona.write_text(persona_patch_text(), encoding="utf-8", newline="\n")
    return convergence, persona


def dsh_logs(tmp_path: Path) -> tuple[Path, Path]:
    return tmp_path / "dsh-prompts.jsonl", tmp_path / "dsh-calls.log"


def dsh_runtime(
    tmp_path: Path, *, prompt_log: Path, call_log: Path,
    extra_env: dict[str, str] | None = None,
) -> tuple[DshRuntime, tuple[Path, Path]]:
    patches = dsh_patches(tmp_path / "runtime")
    environment = {
        "STUB_DSH_PROMPT_LOG": str(prompt_log),
        "STUB_DSH_CALL_LOG": str(call_log),
        "FAKE_DSH_MODE": "ok",
    }
    if extra_env:
        environment.update(extra_env)
    runtime = DshRuntime(DshRuntimeConfig(
        home_root=(tmp_path / "homes").resolve(),
        dsh_bin=write_stub_binary(tmp_path),
        patches=patches,
        env=environment,
        initialize_timeout_seconds=10.0,
        request_timeout_seconds=10.0,
        shutdown_timeout_seconds=1.0,
        cancel_timeout_seconds=1.0,
        run_timeout_seconds=30.0,
    ))
    return runtime, patches


def dump_json(value: object) -> str:
    return json.dumps(value, ensure_ascii=False)


__all__ = [
    "EXPECTED_NATIVE_TOOL_WIRE_NAMES", "FakeCredentials", "HISTORY_TURN", "INPUT",
    "LEARNING_CONTEXT", "STUB_DSH", "TEACHING", "context", "dsh_logs", "dsh_patches",
    "dsh_runtime", "dump_json", "expected_request", "profile", "snapshot", "start_run",
    "material_context", "wait_terminal", "write_stub_binary",
]
