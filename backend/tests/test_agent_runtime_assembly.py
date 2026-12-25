"""Runtime assembly and per-run credential delivery (task B + fix round).

What these tests prove, and why each one exists:

* ``credential_ref`` on the frozen snapshot is turned into an actual runtime
  credential **for one run only**, via a per-run patch file (0600 in a 0700
  directory) plus an environment variable handed to the child process, never to
  ``os.environ``;
* the patch file and argv never contain the secret, the run directory is removed
  when the run ends, and the DSH home (0700, session transcripts) is removed too;
* a provider with no credential (**keyless local gateway**) is a legal state: no
  credential is read and none is placed anywhere, while a reference whose file
  became unreadable, or whose stored target no longer matches the ``baseUrl``,
  fails explicitly;
* diagnostics are redacted: a credential echoed to stderr cannot reach a run
  row, an event, an HTTP response or a log line;
* a credential-delivering runtime is rejected unless it carries the static
  tool-roster convergence patch, and assembly writes that patch (disabling the
  full built-in tool roster) before registering the runtime;
* startup assembly registers the real DSH adapter only when a binary is usable,
  and reports nothing assembled otherwise (``no_runtime``).

The real gateway run is a separate script (``backend/scripts/
acceptance_agent_runtime.py``); nothing here needs network, a model or the SDK.
"""

from __future__ import annotations

import json
import logging
import os
import re
import shlex
import stat
import subprocess
import sys
import threading
import time
import types
from dataclasses import dataclass
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import agent as agent_api
from app.services import secret_store
from app.services.agent import (
    dsh_runtime as dsh_runtime_module,
    runtime_assembly as runtime_assembly_module,
    wiring,
)
from app.services.agent.dsh_runtime import DshRuntime, DshRuntimeConfig
from app.services.agent.learning_profile import (
    PLUGIN_ID,
    PROFILE_DIRNAME,
    PROFILE_ID,
    PROFILE_PATCH_FILENAME,
)
from app.services.agent.memory_store import MemoryAgentStore
from app.services.agent.provider_service import (
    CREDENTIAL_MISSING,
    CREDENTIAL_OK,
    CREDENTIAL_REF_PREFIX,
    CREDENTIAL_TARGET_MISMATCH,
    CredentialResolution,
    ProviderConfigService,
    ProviderDraft,
    ProviderInvalid,
    ProviderModel,
    is_local_endpoint,
)
from app.services.agent.run_credential_delivery import (
    CREDENTIAL_ENV_PREFIX,
    KEYLESS_AUTH_PLACEHOLDER,
    CredentialUnavailable,
    PerRunRuntimeEnvironment,
    PreparedRun,
    dsh_provider_patch,
    endpoint_label,
)
from app.services.agent.runtime_adapter import (
    RuntimeAssemblyState,
    RuntimeConfigSnapshot,
    RuntimeStartError,
    RuntimeStartRequest,
)
from app.services.agent.runtime_assembly import (
    CONVERGENCE_DISABLED_MODULES,
    CONVERGENCE_PATCH_FILENAME,
    REQUIRED_SDK_MODULE_IDS,
    _is_model_tool_module,
    convergence_patch_text,
    register_persisted_runtime,
    resolve_dsh_launch,
)
from app.services.agent.runtime_registry import RuntimeCompatibility, RuntimeSource
from app.services.agent.usage_service import ProviderProfileRegistry
from app.storage import database
from tests.agent_support import make_services

SECRET = "sk-unit-test-credential-value-0001"
GATEWAY = "http://192.168.208.1:3425/v1"
MODEL = "opencode-go/deepseek-v4.1-flash"
STATIC_PATCH_TEXT = "- id: tool-bash\n  disabled: true\n"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def snapshot(**overrides: object) -> RuntimeConfigSnapshot:
    values: dict[str, object] = {
        "provider_profile_id": "provider-a",
        "provider": "Magpie",
        "model_id": MODEL,
        "base_url": GATEWAY,
        "credential_ref": f"{CREDENTIAL_REF_PREFIX}provider-a",
        "max_output_tokens": 4096,
    }
    values.update(overrides)
    return RuntimeConfigSnapshot(**values)  # type: ignore[arg-type]


@dataclass
class FakeCredentialSource:
    resolution: CredentialResolution
    calls: list[tuple[str, str]]

    def resolve_credential(
        self, provider_id: str, *, base_url: str
    ) -> CredentialResolution:
        self.calls.append((provider_id, base_url))
        return self.resolution


def source_ok(secret: str = SECRET) -> FakeCredentialSource:
    return FakeCredentialSource(CredentialResolution(CREDENTIAL_OK, secret), [])


def static_patch(tmp_path: Path) -> Path:
    path = tmp_path / "convergence.patch.yml"
    path.write_text(STATIC_PATCH_TEXT, encoding="utf-8")
    return path


def mode_of(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


@pytest.fixture()
def provider_db(tmp_path: Path) -> Path:
    path = tmp_path / "data" / "index" / "zhifan.sqlite3"
    database.init_database(path)
    return path


def make_provider_service(provider_db: Path, tmp_path: Path) -> ProviderConfigService:
    return ProviderConfigService(
        db_path=provider_db,
        registry=ProviderProfileRegistry(),
        secret_dir=tmp_path / "secrets",
    )


def create_provider(
    service: ProviderConfigService, *, credential: str | None
) -> str:
    service.create(
        ProviderDraft(
            id="provider-a",
            name="Magpie",
            kind="api_key",
            protocol="openai-compatible",
            base_url=GATEWAY,
            models=(ProviderModel(id=MODEL, name=MODEL, max_tokens=4096),),
            current_model_id=MODEL,
            credential=credential,
        )
    )
    return "provider-a"


# ---------------------------------------------------------------------------
# Per-run artifacts
# ---------------------------------------------------------------------------


def test_prepare_writes_a_private_per_run_patch_without_the_secret(
    tmp_path: Path,
) -> None:
    environment = PerRunRuntimeEnvironment(
        root=tmp_path / "run-config", credentials=source_ok()
    )
    prepared = environment.prepare(snapshot(), run_id="run-1")

    assert prepared.patches, "a runtime patch must be produced"
    patch = prepared.patches[0]
    assert patch.is_file()
    assert mode_of(patch.parent) == 0o700, "the per-run directory must be 0700"
    assert mode_of(patch) == 0o600, "the per-run patch must be 0600"

    text = patch.read_text(encoding="utf-8")
    assert GATEWAY in text and MODEL in text
    assert SECRET not in text, "the patch must reference the credential, never hold it"
    env_names = list(prepared.env)
    assert len(env_names) == 1
    env_name = env_names[0]
    assert env_name.startswith(CREDENTIAL_ENV_PREFIX)
    assert env_name in text, "the patch must name the child-only environment variable"
    assert prepared.env[env_name] == SECRET
    assert prepared.redactions == (SECRET,)
    assert prepared.provider_route and prepared.provider_route in text
    # Nothing is exported to the parent process.
    assert env_name not in os.environ

    run_dir = patch.parent
    prepared.cleanup()
    assert not run_dir.exists(), "the per-run directory must be removed at the end"
    prepared.cleanup()  # idempotent


def test_prepare_keeps_the_opencode_session_header_in_the_patch(
    tmp_path: Path,
) -> None:
    """#512: the per-run patch keeps the header the run path already sent.

    The gateway refuses a request without ``x-opencode-session``; the rule that
    says which endpoints need it is owned by ``app.services.provider_headers``,
    and this asserts the artifact still carries it after the rule moved there.
    The value is the conversation id, never the run id.
    """

    environment = PerRunRuntimeEnvironment(
        root=tmp_path / "run-config", credentials=source_ok()
    )
    prepared = environment.prepare(
        snapshot(base_url="https://opencode.ai/inference/go/openai/v1"),
        run_id="run-1",
        conversation_id="conversation-42",
    )
    try:
        text = prepared.patches[0].read_text(encoding="utf-8")
        assert 'x-opencode-session: "conversation-42"' in text
        assert SECRET not in text
    finally:
        prepared.cleanup()


def test_prepare_isolates_two_runs(tmp_path: Path) -> None:
    environment = PerRunRuntimeEnvironment(
        root=tmp_path / "run-config", credentials=source_ok()
    )
    first = environment.prepare(snapshot(), run_id="run-1")
    second = environment.prepare(snapshot(), run_id="run-2")
    try:
        assert first.patches != second.patches
        assert set(first.env) != set(second.env), "each run gets its own variable name"
        assert first.env != second.env
    finally:
        first.cleanup()
        second.cleanup()


def test_keyless_provider_prepares_a_run_without_reading_a_credential(
    tmp_path: Path,
) -> None:
    """Keyless is legal for a loopback endpoint (migration 0015).

    No credential source is consulted. The base URL is loopback on purpose: a
    remote endpoint with no reference is refused before launch (#173), because
    the request would otherwise be sent without an ``Authorization`` header.
    """

    source = source_ok()
    environment = PerRunRuntimeEnvironment(
        root=tmp_path / "run-config", credentials=source
    )
    prepared = environment.prepare(
        snapshot(base_url="http://127.0.0.1:11434/v1", credential_ref="", keyless_allowed=True),
        run_id="run-keyless",
    )
    try:
        assert source.calls == [], "a keyless provider must not read a credential"
        assert prepared.env == {}, "no credential value is placed in the child env"
        assert prepared.redactions == ()
        text = prepared.patches[0].read_text(encoding="utf-8")
        assert "apiKeyEnv" not in text
        assert f'authorization: "{KEYLESS_AUTH_PLACEHOLDER}"' in text
    finally:
        prepared.cleanup()


def test_remote_endpoint_without_a_reference_is_refused_before_preparing(
    tmp_path: Path,
) -> None:
    """#173: no reference + a remote endpoint must not be sent unauthenticated."""

    source = source_ok()
    environment = PerRunRuntimeEnvironment(
        root=tmp_path / "run-config", credentials=source
    )
    with pytest.raises(CredentialUnavailable) as caught:
        environment.prepare(snapshot(credential_ref=""), run_id="run-remote-keyless")
    error = caught.value
    assert error.code == "MODEL_NOT_CONFIGURED"
    assert error.provider_code == "MISSING_CREDENTIAL"
    assert error.reason == "remote_endpoint_requires_credential"
    # The message says which endpoint and what to do, and carries no secret.
    assert "192.168.208.1:3425/v1" in str(error)
    assert "save the API key" in str(error)
    assert SECRET not in str(error)
    assert source.calls == [], "no credential is read when the reference is empty"
    # Nothing was prepared: no run directory, no patch file, nothing to leak.
    assert not (tmp_path / "run-config").exists()


def test_local_endpoint_rule_is_loopback_only() -> None:
    """Loopback inference is owned by the provider configuration."""

    for local in (
        "http://127.0.0.1:3425/v1",
        "http://127.8.9.10/v1",
        "http://localhost:11434/v1",
        "http://LOCALHOST/v1",
        "http://ollama.localhost/v1",
        "http://[::1]:8080/v1",
        "localhost:11434/v1",  # scheme-less, as a provider may store it
    ):
        assert is_local_endpoint(local) is True, local
    for remote in (
        GATEWAY,  # a LAN gateway: keyless requires an explicit authMode
        "https://api.xiaomimimo.com/v1",
        "https://example.invalid",
        "",
        "http://127.0.0.1.invalid/v1",  # a name that only looks local
    ):
        assert is_local_endpoint(remote) is False, remote


def test_endpoint_label_never_carries_userinfo_query_or_fragment() -> None:
    label = endpoint_label("https://user:pw@api.example.invalid:8443/v1/?api_key=secret#frag")
    assert label == "api.example.invalid:8443/v1"
    assert "pw" not in label
    assert "secret" not in label
    assert "frag" not in label
    assert endpoint_label("http://[::1]:8080/v1") == "[::1]:8080/v1"
    assert endpoint_label("") == "<invalid base_url>"


def test_prepare_rejects_a_reference_whose_file_is_unreadable(tmp_path: Path) -> None:
    environment = PerRunRuntimeEnvironment(
        root=tmp_path / "run-config",
        credentials=FakeCredentialSource(CredentialResolution(CREDENTIAL_MISSING), []),
    )
    with pytest.raises(CredentialUnavailable) as caught:
        environment.prepare(snapshot(), run_id="run-1")
    error = caught.value
    assert isinstance(error, RuntimeStartError)
    assert error.code == "MODEL_NOT_CONFIGURED"
    assert error.provider_code == "MISSING_CREDENTIAL"
    assert "no_credential" in str(error)
    assert SECRET not in str(error)
    # Nothing was prepared, so there is nothing to leak or clean up.
    assert not (tmp_path / "run-config").exists()


def test_prepare_refuses_a_key_stored_for_another_endpoint(tmp_path: Path) -> None:
    environment = PerRunRuntimeEnvironment(
        root=tmp_path / "run-config",
        credentials=FakeCredentialSource(
            CredentialResolution(CREDENTIAL_TARGET_MISMATCH), []
        ),
    )
    with pytest.raises(CredentialUnavailable) as caught:
        environment.prepare(
            snapshot(base_url="http://127.0.0.1:9/v1"), run_id="run-1"
        )
    error = caught.value
    assert error.code == "MODEL_NOT_CONFIGURED"
    assert error.provider_code == "CREDENTIAL_TARGET_MISMATCH"
    assert "re-enter" in str(error)
    assert SECRET not in str(error)
    assert not (tmp_path / "run-config").exists()


def test_prepare_rejects_a_foreign_credential_ref(tmp_path: Path) -> None:
    source = source_ok()
    environment = PerRunRuntimeEnvironment(
        root=tmp_path / "run-config", credentials=source
    )
    with pytest.raises(CredentialUnavailable) as caught:
        environment.prepare(
            snapshot(credential_ref=f"{CREDENTIAL_REF_PREFIX}another-provider"),
            run_id="run-1",
        )
    assert source.calls == [], "a reference to another provider must never be resolved"
    assert caught.value.provider_code == "CREDENTIAL_REF_MISMATCH"
    assert "does not belong" in str(caught.value)


def test_patch_maps_protocol_and_rejects_unknown_values(tmp_path: Path) -> None:
    text = dsh_provider_patch(
        snapshot(provider="Magpie 网关: main", model_id="auto/hy3", protocol="dsh-adapter"),
        route="zhifan",
        env_name="ZHIFAN_RUN_KEY_X",
        run_id="run-1",
    )
    assert f'baseURL: "{GATEWAY}"' in text
    assert 'id: "auto/hy3"' in text
    assert "apiKeyEnv: ZHIFAN_RUN_KEY_X" in text
    assert "api: openai-completions" in text
    assert "      zhifan:" in text

    with pytest.raises(RuntimeStartError) as caught:
        dsh_provider_patch(
            snapshot(protocol="anthropic"),
            route="zhifan",
            env_name="ZHIFAN_RUN_KEY_X",
            run_id="run-1",
        )
    assert caught.value.code == "MODEL_CAPABILITY_UNSUPPORTED"
    assert "anthropic" in str(caught.value)


# ---------------------------------------------------------------------------
# Provider credential resolution (the owner of the target rule)
# ---------------------------------------------------------------------------


def test_provider_service_resolves_only_for_the_stored_target(
    provider_db: Path, tmp_path: Path
) -> None:
    service = make_provider_service(provider_db, tmp_path)
    provider_id = create_provider(service, credential=SECRET)

    resolution = service.resolve_credential(provider_id, base_url=GATEWAY)
    assert resolution.status == CREDENTIAL_OK
    assert resolution.secret == SECRET
    assert SECRET not in repr(resolution), "the value must not appear in a repr"

    # The user changes the endpoint without re-entering the key: the save is
    # refused, because the old key is bound to the old target (#75/#153).
    with pytest.raises(ProviderInvalid):
        service.update(
            provider_id,
            ProviderDraft(
                id=provider_id,
                name="Magpie",
                kind="api_key",
                protocol="openai-compatible",
                base_url="http://127.0.0.1:9/v1",
                models=(ProviderModel(id=MODEL, name=MODEL, max_tokens=4096),),
                current_model_id=MODEL,
            ),
        )
    kept = service.resolve_credential(provider_id, base_url=GATEWAY)
    assert kept.status == CREDENTIAL_OK
    assert kept.secret == SECRET

    # A row whose address was moved by an earlier build still binds its file to
    # the old target, and that key is never sent to the new address.
    secret_store.save_secret(
        service._secret_path(provider_id),
        SECRET,
        service.credential_target(provider_id, "http://127.0.0.1:9/v1"),
    )
    moved = service.resolve_credential(provider_id, base_url=GATEWAY)
    assert moved.status == CREDENTIAL_TARGET_MISMATCH
    assert moved.secret is None

    service.update(
        provider_id,
        ProviderDraft(
            id=provider_id,
            name="Magpie",
            kind="api_key",
            protocol="openai-compatible",
            base_url=GATEWAY,
            models=(ProviderModel(id=MODEL, name=MODEL, max_tokens=4096),),
            current_model_id=MODEL,
            clear_credential=True,
        ),
    )
    cleared = service.resolve_credential(provider_id, base_url=GATEWAY)
    assert cleared.status == CREDENTIAL_MISSING
    assert cleared.secret is None


# ---------------------------------------------------------------------------
# DSH adapter integration: patch, child-only env, argv, cleanup
# ---------------------------------------------------------------------------


class _StubProcessHandle:
    def __init__(self) -> None:
        self.returncode: int | None = None

    def poll(self) -> int | None:
        return self.returncode


class RecordingProcess:
    """Stands in for the spawned runtime; records exactly what it was given."""

    instances: list["RecordingProcess"] = []

    def __init__(self, args, *, env, cwd, redactions=()) -> None:
        self.args = tuple(args)
        self.env = dict(env)
        self.cwd = cwd
        self.redactions = tuple(redactions)
        self.pid = 424242
        self.proc = _StubProcessHandle()
        self.closed = False
        self.terminated = False
        self.stdout_violations: tuple[str, ...] = ()
        RecordingProcess.instances.append(self)

    def request(self, method, params=None, *, timeout_seconds=None):
        return {}

    def notify(self, method, params=None) -> None:
        return None

    def next_notification(self, timeout: float):
        # Stay alive long enough for the assertions; then report EOF so the
        # worker settles without waiting for the run timeout.
        self._polls = getattr(self, "_polls", 0) + 1
        if self._polls > 50:
            self.proc.returncode = 0
            return dsh_runtime_module._EOF
        time.sleep(0.01)
        return None

    def diagnostics(self) -> str:
        return "stub"

    def terminate(self, *, timeout_seconds: float) -> None:
        self.terminated = True
        self.proc.returncode = 0

    def shutdown(self, *, timeout_seconds: float) -> None:
        self.terminated = True
        self.proc.returncode = 0


class NullRecorder:
    def on_event(self, draft) -> None:
        return None

    def on_finished(self, outcome) -> None:
        return None


def _write_stub_wrapper(
    path: Path,
    *,
    stub_env: dict[str, str] | None = None,
    call_log: Path | None = None,
) -> Path:
    fixture = Path(__file__).parent / "fixtures" / "stub_dsh.py"
    exports = "".join(
        f"export {name}={shlex.quote(value)}\n"
        for name, value in (stub_env or {}).items()
    )
    logged = ""
    if call_log is not None:
        logged = f"export STUB_DSH_CALL_LOG={shlex.quote(str(call_log))}\n"
    path.write_text(
        f"#!/bin/sh\n{exports}{logged}"
        f"exec {shlex.quote(sys.executable)} {shlex.quote(str(fixture))} \"$@\"\n",
        encoding="utf-8",
        newline="\n",
    )
    path.chmod(0o755)
    return path


def _executable(tmp_path: Path, *, stub_env: dict[str, str] | None = None) -> Path:
    return _write_stub_wrapper(
        tmp_path / "dsh", stub_env=stub_env, call_log=tmp_path / "dsh-calls.log"
    )


def _runtime(
    tmp_path: Path,
    *,
    run_preparation: PerRunRuntimeEnvironment | None,
    patches: tuple[Path, ...],
    dsh_bin: Path | None | object = ...,
) -> DshRuntime:
    return DshRuntime(
        DshRuntimeConfig(
            home_root=(tmp_path / "homes").resolve(),
            dsh_bin=_executable(tmp_path) if dsh_bin is ... else dsh_bin,
            patches=patches,
            run_preparation=run_preparation,
            initialize_timeout_seconds=1.0,
            request_timeout_seconds=1.0,
            shutdown_timeout_seconds=0.2,
            cancel_timeout_seconds=0.2,
            run_timeout_seconds=5.0,
        )
    )


def test_dsh_start_uses_prepared_patch_and_child_only_env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    RecordingProcess.instances.clear()
    monkeypatch.setattr(dsh_runtime_module, "_RuntimeProcess", RecordingProcess)
    # A key in the parent process env must never reach the child.
    monkeypatch.setenv("DEEPSEEK_API_KEY", "parent-process-key-must-not-leak")
    environment = PerRunRuntimeEnvironment(
        root=tmp_path / "run-config", credentials=source_ok()
    )
    runtime = _runtime(
        tmp_path, run_preparation=environment, patches=(static_patch(tmp_path),)
    )

    handle = runtime.start(
        RuntimeStartRequest(run_id="run-abc", config=snapshot(), user_input="hi"),
        NullRecorder(),
    )
    process = RecordingProcess.instances[0]
    prepared_env_names = [
        name for name in process.env if name.startswith(CREDENTIAL_ENV_PREFIX)
    ]
    assert len(prepared_env_names) == 1, "the run's credential is passed to the child"
    assert process.env[prepared_env_names[0]] == SECRET
    # Env whitelist regression lock: exactly DSH_HOME, DSH_TELEMETRY_DISABLED and
    # the preparation's variable. Never ``{**os.environ, **env}``.
    assert set(process.env) == {
        "DSH_HOME",
        "DSH_TELEMETRY_DISABLED",
        prepared_env_names[0],
    }
    assert "DEEPSEEK_API_KEY" not in process.env
    assert process.redactions == (SECRET,)
    patch_args = [
        Path(value)
        for index, value in enumerate(process.args)
        if index > 0 and process.args[index - 1] == "--patch"
    ]
    assert len(patch_args) == 3, "convergence, provider route, then teaching persona"
    patch = patch_args[1]
    persona = patch_args[2].read_text(encoding="utf-8")
    assert "personaPrefix: |-" in persona
    assert "教学方式由你每轮自行判断" in persona
    assert "artifact_create" not in persona
    assert patch.is_file()
    assert SECRET not in " ".join(process.args), "argv must never carry the secret"
    assert SECRET not in str(patch), "the patch path must not carry the secret"
    run_dir = patch.parent
    home = Path(process.env["DSH_HOME"])
    assert mode_of(home) == 0o700, "the DSH home holds transcripts and is private"

    runtime.close(handle, timeout_seconds=0.2)
    assert not run_dir.exists(), "closing the run removes the per-run directory"
    assert not home.exists(), "closing the run removes the per-run DSH home"


def test_a_ready_lan_keyless_provider_starts_dsh_without_a_child_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    RecordingProcess.instances.clear()
    monkeypatch.setattr(dsh_runtime_module, "_RuntimeProcess", RecordingProcess)
    db_path = tmp_path / "index" / "zhifan.sqlite3"
    database.init_database(db_path)
    services = _services(db_path)
    provider = services.providers.create(
        ProviderDraft(
            id="lan-gateway",
            name="LAN gateway",
            kind="api_key",
            protocol="openai-compatible",
            base_url="http://192.168.1.10:11434/v1",
            models=(ProviderModel(MODEL, MODEL),),
            auth_mode="local_no_key",
        )
    )
    runtime = _runtime(
        tmp_path,
        run_preparation=PerRunRuntimeEnvironment(
            root=tmp_path / "run-config", credentials=services.providers
        ),
        patches=(static_patch(tmp_path),),
    )
    assert services.providers.authentication_ready(provider.id) is True

    handle = runtime.start(
        RuntimeStartRequest(run_id="keyless", config=provider.profile().snapshot(), user_input="hi"),
        NullRecorder(),
    )
    try:
        process = RecordingProcess.instances[0]
        assert not any(name.startswith(CREDENTIAL_ENV_PREFIX) for name in process.env)
        patch = Path(process.args[process.args.index("--patch") + 3])
        assert f'authorization: "{KEYLESS_AUTH_PLACEHOLDER}"' in patch.read_text(encoding="utf-8")
    finally:
        runtime.close(handle, timeout_seconds=0.2)


def test_dsh_start_cleans_up_when_spawn_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def failing(args, *, env, cwd, redactions=()):
        raise OSError("spawn denied")

    monkeypatch.setattr(dsh_runtime_module, "_RuntimeProcess", failing)
    environment = PerRunRuntimeEnvironment(
        root=tmp_path / "run-config", credentials=source_ok()
    )
    runtime = _runtime(
        tmp_path, run_preparation=environment, patches=(static_patch(tmp_path),)
    )

    with pytest.raises(RuntimeStartError):
        runtime.start(
            RuntimeStartRequest(run_id="run-fail", config=snapshot(), user_input="hi"),
            NullRecorder(),
        )
    assert list((tmp_path / "run-config").rglob("*")) == []
    assert list((tmp_path / "homes").rglob("*")) == []


def test_dsh_start_rejects_a_missing_per_run_patch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class MissingPatchPreparation:
        def __init__(self, directory: Path) -> None:
            self.directory = directory
            self.cleaned = False

        def prepare(self, config, *, run_id, conversation_id=None):
            return PreparedRun(
                run_id=run_id,
                directory=self.directory,
                patches=(self.directory / "does-not-exist.yml",),
                env={},
                provider_route="zhifan",
            )

        def sweep_stale(self, **kwargs):
            return 0

    monkeypatch.setattr(dsh_runtime_module, "_RuntimeProcess", RecordingProcess)
    runtime = _runtime(
        tmp_path,
        run_preparation=MissingPatchPreparation(tmp_path / "run-config" / "run-x"),
        patches=(static_patch(tmp_path),),
    )
    with pytest.raises(RuntimeStartError) as caught:
        runtime.start(
            RuntimeStartRequest(run_id="run-x", config=snapshot(), user_input="hi"),
            NullRecorder(),
        )
    assert "patch does not exist" in str(caught.value)


def test_credential_delivering_configuration_requires_a_static_patch(
    tmp_path: Path,
) -> None:
    environment = PerRunRuntimeEnvironment(
        root=tmp_path / "run-config", credentials=source_ok()
    )
    with pytest.raises(ValueError) as caught:
        DshRuntimeConfig(
            home_root=(tmp_path / "homes").resolve(),
            dsh_bin=_executable(tmp_path),
            patches=(),
            run_preparation=environment,
        )
    assert "static patch" in str(caught.value)


def test_two_runs_start_concurrently_without_sharing_artifacts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    RecordingProcess.instances.clear()
    monkeypatch.setattr(dsh_runtime_module, "_RuntimeProcess", RecordingProcess)
    environment = PerRunRuntimeEnvironment(
        root=tmp_path / "run-config", credentials=source_ok()
    )
    runtime = _runtime(
        tmp_path, run_preparation=environment, patches=(static_patch(tmp_path),)
    )
    handles = []
    failures: list[BaseException] = []

    def worker(run_id: str) -> None:
        try:
            handles.append(
                runtime.start(
                    RuntimeStartRequest(
                        run_id=run_id, config=snapshot(), user_input="hi"
                    ),
                    NullRecorder(),
                )
            )
        except BaseException as exc:  # noqa: BLE001 - surfaced below
            failures.append(exc)

    threads = [
        threading.Thread(target=worker, args=(f"run-{index}",)) for index in range(2)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=10)
    assert failures == []
    assert len(RecordingProcess.instances) == 2
    env_names = {
        name
        for process in RecordingProcess.instances
        for name in process.env
        if name.startswith(CREDENTIAL_ENV_PREFIX)
    }
    assert len(env_names) == 2, "each concurrent run has its own credential variable"
    patches = {
        Path(
            [
                value
                for index, value in enumerate(process.args)
                if index > 0 and process.args[index - 1] == "--patch"
            ][-1]
        )
        for process in RecordingProcess.instances
    }
    assert len(patches) == 2
    assert all(path.is_file() for path in patches), "one run cannot overwrite the other"

    for handle in handles:
        runtime.close(handle, timeout_seconds=0.2)
    assert not any(path.parent.exists() for path in patches)
    assert list((tmp_path / "homes").rglob("*")) == []


# ---------------------------------------------------------------------------
# Diagnostic redaction (H2)
# ---------------------------------------------------------------------------


def test_credential_echoed_to_stderr_never_reaches_row_event_response_or_log(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    script = tmp_path / "echo_env_runtime.py"
    script.write_text(
        "import os, sys\n"
        "for name, value in os.environ.items():\n"
        "    if any(token in name.upper() for token in ('KEY', 'SECRET', 'TOKEN')):\n"
        "        sys.stderr.write(f'{name}={value}\\n')\n"
        "sys.stderr.flush()\n"
        "raise SystemExit(3)\n",
        encoding="utf-8",
        newline="\n",
    )
    module = types.ModuleType("deepseek_harness_runtime")
    module.resolve_bundled_launch_args = lambda: (sys.executable, str(script))  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "deepseek_harness_runtime", module)

    services, _store, _clock = make_services(
        profile=make_profile(credential_ref=f"{CREDENTIAL_REF_PREFIX}profile-test")
    )
    environment = PerRunRuntimeEnvironment(
        root=tmp_path / "run-config", credentials=source_ok()
    )
    runtime = _runtime(
        tmp_path,
        run_preparation=environment,
        patches=(static_patch(tmp_path),),
        dsh_bin=None,
    )
    services.runtimes.register(runtime)
    wiring.configure(services)
    app = FastAPI()
    app.include_router(agent_api.router, prefix="/api")
    client = TestClient(app)
    caplog.set_level(logging.DEBUG)
    try:
        response = client.post(
            "/api/agent/runs", json={"input": "hi", "profileId": "profile-test"}
        )
        assert response.status_code == 202
        body = response.json()
        assert body["state"] == "failed"
        assert SECRET not in response.text
        run = services.runs.get_run(body["runId"])
        assert SECRET not in (run.error_message or "")
        assert REDACTION_MARK in (run.error_message or ""), "the channel was redacted"
        events = client.get(f"/api/agent/runs/{body['runId']}/events")
        assert SECRET not in events.text
        assert SECRET not in caplog.text
    finally:
        wiring.reset()


REDACTION_MARK = "***"


def make_profile(**overrides: object):
    from tests.agent_support import default_profile

    return default_profile(**overrides)


# ---------------------------------------------------------------------------
# Startup assembly
# ---------------------------------------------------------------------------


def _services(db_path: Path):
    return wiring.build_services(store=MemoryAgentStore(), db_path=db_path)


def test_portable_runtime_uses_the_bundled_executable_and_entry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = tmp_path / "runtime" / "dsh"
    entry = root / "node_modules" / "@deepseek-ai" / "dsh" / "lib" / "bin.js"
    entry.parent.mkdir(parents=True)
    entry.write_text("", encoding="utf-8")
    node = root / "node.exe"
    node.touch()
    node.chmod(0o700)
    monkeypatch.setattr("app.services.agent.runtime_assembly.PACKAGED_DSH_ROOT", root)
    monkeypatch.delenv("ZHIFAN_DSH_BIN", raising=False)

    assert resolve_dsh_launch() == (str(node), str(entry))


def test_assembly_rejects_empty_patch_before_creating_runtime_or_registering(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    services = _services(tmp_path / "unused.sqlite3")
    monkeypatch.setattr(
        "app.services.agent.runtime_assembly.convergence_patch_text",
        lambda *_args: "",
    )

    assembled = register_persisted_runtime(
        services, data_dir=tmp_path / "data", dsh_bin=_executable(tmp_path)
    )

    assert assembled is False
    assert services.runtimes.kinds() == ()
    assert not (tmp_path / "data" / "agent-runtime").exists()
    calls = (tmp_path / "dsh-calls.log").read_text(encoding="utf-8")
    assert "--dump-config" not in calls
    assert "generated convergence patch is empty" in caplog.text


def test_assembly_rejects_patch_with_wrong_module_count(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    services = _services(tmp_path / "unused.sqlite3")
    monkeypatch.setattr(
        "app.services.agent.runtime_assembly.convergence_patch_text",
        lambda *_args: "- id: tool-bash\n  disabled: true\n",
    )

    assert register_persisted_runtime(
        services, data_dir=tmp_path / "data", dsh_bin=_executable(tmp_path)
    ) is False
    assert services.runtimes.kinds() == ()
    assert not (tmp_path / "data" / "agent-runtime").exists()


def test_assembly_accepts_a_version_string_other_than_the_reference(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    services = _services(tmp_path / "unused.sqlite3")
    caplog.set_level(logging.INFO)

    assert register_persisted_runtime(
        services,
        data_dir=tmp_path / "data",
        dsh_bin=_executable(tmp_path, stub_env={"STUB_DSH_VERSION": "0.3.0-rc.4"}),
    ) is True
    assert services.runtimes.kinds() == ("dsh",)
    assert "0.3.0-rc.4" in caplog.text


def test_assembly_rejects_an_unparseable_version_and_names_it(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    services = _services(tmp_path / "unused.sqlite3")

    assert register_persisted_runtime(
        services,
        data_dir=tmp_path / "data",
        dsh_bin=_executable(tmp_path, stub_env={"STUB_DSH_VERSION": "not a version"}),
    ) is False
    assert services.runtimes.kinds() == ()
    assert "DSH version is unparseable" in caplog.text
    assert "not a version" in caplog.text
    assert not (tmp_path / "data" / "agent-runtime").exists()


@pytest.mark.parametrize("missing_id", sorted(REQUIRED_SDK_MODULE_IDS))
def test_assembly_rejects_missing_required_module_id_and_names_it(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
    missing_id: str,
) -> None:
    services = _services(tmp_path / "unused.sqlite3")

    assert register_persisted_runtime(
        services,
        data_dir=tmp_path / "data",
        dsh_bin=_executable(tmp_path, stub_env={"STUB_DSH_MISSING_ID": missing_id}),
    ) is False
    assert services.runtimes.kinds() == ()
    assert "DSH default config is missing required module id" in caplog.text
    assert missing_id in caplog.text
    assert not (tmp_path / "data" / "agent-runtime").exists()


def test_assembly_accepts_a_default_roster_that_removed_non_required_modules(
    tmp_path: Path,
) -> None:
    services = _services(tmp_path / "unused.sqlite3")
    removed = ("tool-working-directory", "tool-subagent-list-agents")

    assert register_persisted_runtime(
        services,
        data_dir=tmp_path / "data",
        dsh_bin=_executable(
            tmp_path,
            stub_env={
                "STUB_DSH_MISSING_IDS": ",".join(removed),
                "STUB_DSH_VERSION": "0.3.0-rc.4",
            },
        ),
    ) is True
    assert services.runtimes.kinds() == ("dsh",)
    patch_text = (
        tmp_path / "data" / "agent-runtime" / CONVERGENCE_PATCH_FILENAME
    ).read_text(encoding="utf-8")
    for module_id in removed:
        assert f"- id: {module_id}" not in patch_text


def test_assembly_dynamically_disables_an_unreviewed_enabled_tool_module(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    services = _services(tmp_path / "unused.sqlite3")

    assert register_persisted_runtime(
        services,
        data_dir=tmp_path / "data",
        dsh_bin=_executable(
            tmp_path,
            stub_env={
                "STUB_DSH_ROSTER": "new",
                "STUB_DSH_VERSION": "0.3.0-rc.4",
            },
        ),
    ) is True
    assert services.runtimes.kinds() == ("dsh",)
    patch_text = (
        tmp_path / "data" / "agent-runtime" / CONVERGENCE_PATCH_FILENAME
    ).read_text(encoding="utf-8")
    assert "- id: tool-schedule\n  disabled: true" in patch_text
    assert "outside the reviewed set" not in caplog.text


def test_assembly_dynamically_disables_an_unreviewed_non_tool_module(
    tmp_path: Path,
) -> None:
    services = _services(tmp_path / "unused.sqlite3")

    assert register_persisted_runtime(
        services,
        data_dir=tmp_path / "data",
        dsh_bin=_executable(
            tmp_path,
            stub_env={
                "STUB_DSH_MISSING_IDS": "tool-working-directory,tool-subagent-list-agents",
                "STUB_DSH_EXTRA_IDS": "workspace,time-context",
                "STUB_DSH_VERSION": "0.3.0-rc.4",
            },
        ),
    ) is True
    assert services.runtimes.kinds() == ("dsh",)
    patch_text = (
        tmp_path / "data" / "agent-runtime" / CONVERGENCE_PATCH_FILENAME
    ).read_text(encoding="utf-8")
    for module_id in ("workspace", "time-context"):
        assert f"- id: {module_id}\n  disabled: true" in patch_text


def test_assembly_assembles_new_roster_and_dynamically_disables_new_modules(
    tmp_path: Path,
) -> None:
    services = _services(tmp_path / "unused.sqlite3")

    assert register_persisted_runtime(
        services,
        data_dir=tmp_path / "data",
        dsh_bin=_executable(
            tmp_path,
            stub_env={
                "STUB_DSH_ROSTER": "new",
                "STUB_DSH_EXTRA_IDS": "future-context",
                "STUB_DSH_VERSION": "0.3.0-rc.4",
            },
        ),
    ) is True
    assert services.runtimes.kinds() == ("dsh",)
    patch_text = (
        tmp_path / "data" / "agent-runtime" / CONVERGENCE_PATCH_FILENAME
    ).read_text(encoding="utf-8")
    for module_id in (
        "tool-schedule",
        "tool-cordis",
        "tool-document",
        "tool-ask-user",
        "tool-agent-team",
        "tool-plugin-manager",
        "present",
        "upstream-skills",
        "working-directory-context",
        "cordis-host-runner",
        "mcp-manager",
        "future-context",
        "tool-skill",
    ):
        assert f"- id: {module_id}\n  disabled: true" in patch_text
    for module_id in (
        "tool-registry-native",
        "session-data-persisted",
        "deepseek-auth",
    ):
        assert f"- id: {module_id}" not in patch_text
    for module_id in ("tool-working-directory", "tool-subagent-list-agents"):
        assert f"- id: {module_id}" not in patch_text


def test_dynamic_convergence_patch_disables_unknown_and_tool_modules() -> None:
    text = convergence_patch_text([
        {"id": "new-context", "name": "@example/new-context"},
        {"id": "present", "name": "@deepseek-ai/dsh-tool-present"},
        {"id": "tool-skill", "name": "@deepseek-ai/dsh-tool-skill"},
        {"id": "tool-registry-native", "name": "@deepseek-ai/dsh-tool-registry-native"},
    ])
    for module_id in ("new-context", "present", "tool-skill"):
        assert f"- id: {module_id}\n  disabled: true" in text
    assert "- id: tool-registry-native" not in text


def test_probe_timeout_names_the_step_the_argv_and_the_elapsed_time(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """超时的探针必须说清是哪一步、用什么 argv、跑了多久。

    安装版只留下 `DSH probe failed (TimeoutExpired)`，`--version`、
    `--dump-default-config` 和带三个 patch 的 `--dump-config` 三条探针看起来
    一模一样，所以没法判断是二进制不对、harness 卡死，还是磁盘冷。
    耗时用假时钟：这里断言的是"报出来了"，不是这台机器多快。
    """

    ticks = iter([100.0, 120.25])
    monkeypatch.setattr(
        runtime_assembly_module,
        "time",
        types.SimpleNamespace(monotonic=lambda: next(ticks)),
    )

    def timed_out(*_args: object, **_kwargs: object):
        raise subprocess.TimeoutExpired(cmd="dsh", timeout=20.0)

    monkeypatch.setattr(runtime_assembly_module.subprocess, "run", timed_out)

    with pytest.raises(ValueError) as raised:
        runtime_assembly_module._run_dsh_probe(
            ("/opt/dsh/node", "/opt/dsh/lib/bin.js"),
            ("--profile", "sdk", "--dump-config"),
            tmp_path,
        )

    detail = str(raised.value)
    assert "step=effective-config" in detail
    assert "TimeoutExpired" in detail
    assert "after 20.25s" in detail
    assert "limit 20.0s" in detail
    assert "/opt/dsh/node /opt/dsh/lib/bin.js" in detail
    assert "--dump-config" in detail
    assert "--version" not in detail


def test_probe_nonzero_exit_names_the_step_the_argv_and_the_elapsed_time(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ticks = iter([7.0, 8.5])
    monkeypatch.setattr(
        runtime_assembly_module,
        "time",
        types.SimpleNamespace(monotonic=lambda: next(ticks)),
    )

    class _Exited:
        returncode = 2
        stdout = ""

    monkeypatch.setattr(
        runtime_assembly_module.subprocess, "run", lambda *_a, **_k: _Exited()
    )

    with pytest.raises(ValueError) as raised:
        runtime_assembly_module._run_dsh_probe(
            ("/opt/dsh/node",), ("--version",), tmp_path
        )

    detail = str(raised.value)
    assert "step=version" in detail
    assert "exited with status 2" in detail
    assert "after 1.50s" in detail
    assert "--version" in detail


def test_assembly_reports_the_probe_step_that_timed_out(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """失败的装配必须把卡住的那一步交给 ``reasonDetail`` 和日志。

    前两条探针真的跑 stub 二进制（版本与默认清单校验仍然生效），第三条
    （带三个 patch 的 ``--dump-config``）进来就跑超时，正是安装版卡住的位置。
    """

    services = _services(tmp_path / "unused.sqlite3")
    real_run = subprocess.run

    def timed_out_on_the_effective_config(args, **kwargs):
        if "--dump-config" in args:
            raise subprocess.TimeoutExpired(cmd=list(args), timeout=kwargs["timeout"])
        return real_run(args, **kwargs)

    monkeypatch.setattr(
        runtime_assembly_module.subprocess, "run", timed_out_on_the_effective_config
    )

    assert register_persisted_runtime(
        services, data_dir=tmp_path / "data", dsh_bin=_executable(tmp_path)
    ) is False

    assert services.runtimes.kinds() == ()
    detail = services.runtimes.assembly_detail or ""
    assert "step=effective-config" in detail
    assert "TimeoutExpired" in detail
    assert re.search(r"after \d+\.\d{2}s \(limit 20\.0s\)", detail)
    assert "argv:" in detail
    assert "--patch" in detail
    assert "--dump-config" in detail
    assert "step=effective-config" in caplog.text
    assert not (tmp_path / "data" / "agent-runtime").exists()


def test_only_module_tools_count_as_model_tools() -> None:
    # Enabled middleware of the pinned rc.5 composition, captured from a real
    # --dump-config on 2026-11-16. Treating them as tools rejects the runtime.
    assert not _is_model_tool_module({
        "id": "timeout-policy",
        "name": "'@deepseek-ai/dsh-tool-call-timeout-policy'",
    })
    assert not _is_model_tool_module({
        "id": "tool-result-pruner",
        "name": "'@deepseek-ai/dsh-compaction-tool-result-pruner'",
    })
    assert _is_model_tool_module({"id": "tool-fs", "name": "'@deepseek-ai/dsh-tool-fs'"})
    assert _is_model_tool_module({"id": "tool-new-danger", "name": "'x'"})
    assert not _is_model_tool_module({
        "id": "tool-registry-native",
        "name": "'@deepseek-ai/dsh-tool-registry-native'",
    })


def test_model_tool_check_rejects_mismatched_middleware_id_and_package() -> None:
    assert _is_model_tool_module({
        "id": "tool-plugin-manager",
        "name": "'@deepseek-ai/dsh-tool-call-timeout-policy'",
    })
    assert _is_model_tool_module({
        "id": "timeout-policy",
        "name": "'@deepseek-ai/dsh-compaction-tool-result-pruner'",
    })
    assert _is_model_tool_module({
        "id": "timeout-policy",
        "name": "'@deepseek-ai/dsh-unexpected'",
    })
    assert _is_model_tool_module({
        "id": "plugin-manager",
        "name": "'@deepseek-ai/dsh-tool-call-timeout-policy'",
    })


def test_model_tool_check_rejects_mismatched_native_registry_package() -> None:
    assert _is_model_tool_module({
        "id": "tool-registry-native",
        "name": "'@deepseek-ai/dsh-tool-fs'",
    })
    assert _is_model_tool_module({
        "id": "tool-fs",
        "name": "'@deepseek-ai/dsh-tool-registry-native'",
    })


def test_assembly_rejects_native_registry_module_with_tool_package_name(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    services = _services(tmp_path / "unused.sqlite3")
    assert register_persisted_runtime(
        services,
        data_dir=tmp_path / "data",
        dsh_bin=_executable(
            tmp_path,
            stub_env={
                "STUB_DSH_ROSTER": "new",
                "STUB_DSH_OVERRIDE_ID": "tool-registry-native",
                "STUB_DSH_OVERRIDE_NAME": "@deepseek-ai/dsh-tool-fs",
            },
        ),
    ) is False
    assert services.runtimes.kinds() == ()
    assert "effective config exposes enabled tool module(s): tool-registry-native" in caplog.text
    assert not (tmp_path / "data" / "agent-runtime").exists()


def test_assembly_rejects_mismatched_middleware_id_and_package(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    services = _services(tmp_path / "unused.sqlite3")
    assert register_persisted_runtime(
        services,
        data_dir=tmp_path / "data",
        dsh_bin=_executable(
            tmp_path,
            stub_env={
                "STUB_DSH_FORCE_ENABLED_ID": "tool-plugin-manager",
                "STUB_DSH_OVERRIDE_ID": "tool-plugin-manager",
                "STUB_DSH_OVERRIDE_NAME": "@deepseek-ai/dsh-tool-call-timeout-policy",
            },
        ),
    ) is False
    assert services.runtimes.kinds() == ()
    assert "effective config exposes enabled tool module(s): tool-plugin-manager" in caplog.text
    assert not (tmp_path / "data" / "agent-runtime").exists()


def test_assembly_rejects_non_tool_roster_module_with_tool_package_name(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    assert _is_model_tool_module({
        "id": "plugin-manager",
        "name": "'@deepseek-ai/dsh-tool-fs'",
    })
    services = _services(tmp_path / "unused.sqlite3")
    assert register_persisted_runtime(
        services,
        data_dir=tmp_path / "data",
        dsh_bin=_executable(
            tmp_path,
            stub_env={
                "STUB_DSH_OVERRIDE_ID": "plugin-manager",
                "STUB_DSH_OVERRIDE_NAME": "@deepseek-ai/dsh-tool-fs",
            },
        ),
    ) is False
    assert services.runtimes.kinds() == ()
    assert "effective config exposes enabled tool module(s): plugin-manager" in caplog.text
    assert not (tmp_path / "data" / "agent-runtime").exists()


def test_assembly_rejects_effective_config_with_enabled_tool_id_prefix(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    services = _services(tmp_path / "unused.sqlite3")

    assert register_persisted_runtime(
        services,
        data_dir=tmp_path / "data",
        dsh_bin=_executable(
            tmp_path,
            stub_env={
                "STUB_DSH_EXTRA_TOOL": "tool-new-danger",
                "STUB_DSH_EXTRA_TOOL_NAME": "@deepseek-ai/dsh-plugin-manager/tools",
                "STUB_DSH_FORCE_ENABLED_ID": "tool-new-danger",
            },
        ),
    ) is False
    assert services.runtimes.kinds() == ()
    assert "effective config exposes enabled tool module(s): tool-new-danger" in caplog.text
    assert not (tmp_path / "data" / "agent-runtime").exists()


def test_assembly_rejects_unknown_enabled_module_without_tool_prefix(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    services = _services(tmp_path / "unused.sqlite3")
    binary = _executable(tmp_path, stub_env={
        "STUB_DSH_EXTRA_TOOL": "unexpected-provider",
        "STUB_DSH_EXTRA_TOOL_NAME": "@example/registered-tools",
        "STUB_DSH_FORCE_ENABLED_ID": "unexpected-provider",
    })

    assert register_persisted_runtime(services, data_dir=tmp_path / "data", dsh_bin=binary) is False
    assert services.runtimes.kinds() == ()
    assert "effective config enables module id(s) outside the reviewed set" in caplog.text
    assert "unexpected-provider" in caplog.text
    assert not (tmp_path / "data" / "agent-runtime").exists()


def test_assembly_rejects_enabled_tool_id_with_non_tool_package_name(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    services = _services(tmp_path / "unused.sqlite3")

    assert register_persisted_runtime(
        services,
        data_dir=tmp_path / "data",
        dsh_bin=_executable(
            tmp_path,
            stub_env={"STUB_DSH_FORCE_ENABLED_ID": "tool-plugin-manager"},
        ),
    ) is False
    assert services.runtimes.kinds() == ()
    assert "effective config exposes enabled tool module(s): tool-plugin-manager" in caplog.text
    assert not (tmp_path / "data" / "agent-runtime").exists()


def test_assembly_runtime_satisfies_runtime_adapter_contract(tmp_path: Path) -> None:
    services = _services(tmp_path / "unused.sqlite3")
    assembled = register_persisted_runtime(
        services,
        data_dir=tmp_path / "data",
        dsh_bin=_executable(tmp_path),
    )

    assert assembled is True
    assert services.runtimes.kinds() == ("dsh",)
    adapter = services.runtimes.get(None)
    assert adapter is not None and adapter.kind == "dsh"
    assert callable(adapter.start) and callable(adapter.cancel)
    assert callable(adapter.close) and callable(adapter.is_alive)
    config = getattr(adapter, "_config")
    data_root = (tmp_path / "data").resolve()
    assert data_root in config.home_root.resolve().parents
    assert config.run_preparation is not None
    # B1: the static convergence patch is mandatory and present.
    assert config.patches, "assembly must pass the static convergence patch"
    convergence = Path(config.patches[0])
    assert convergence.is_file()
    assert mode_of(convergence) == 0o600
    assert mode_of(convergence.parent) == 0o700
    assert mode_of(config.home_root) == 0o700
    text = convergence.read_text(encoding="utf-8")
    for module_id in CONVERGENCE_DISABLED_MODULES:
        assert f"- id: {module_id}\n  disabled: true" in text
    profile_patch = Path(config.patches[1])
    assert profile_patch.name == PROFILE_PATCH_FILENAME
    assert profile_patch.is_file()
    assert config.profile_root is not None
    assert config.profile_root.name == PROFILE_DIRNAME
    assert (config.profile_root / "zhifan-learning-profile.mjs").is_file()
    assert PLUGIN_ID in profile_patch.read_text(encoding="utf-8")
    assert PROFILE_ID in profile_patch.read_text(encoding="utf-8")


def test_assembly_convergence_patch_matches_the_default_tool_roster() -> None:
    text = convergence_patch_text()
    # The seven trial-proven shell/fs/web/skill tools plus the rest of the sdk
    # profile's model-facing modules.
    for required in (
        "tool-bash",
        "tool-pwsh",
        "tool-jobs",
        "tool-fs",
        "tool-fs-search",
        "tool-web",
        "tool-skill",
        "tool-subagent",
        "tool-subagent-fork",
        "tool-workflow",
        "tool-todo",
        "tool-goal",
        "tool-working-directory",
        "mcp-resources",
        "plan-mode",
        "agent-instructions",
    ):
        assert required in CONVERGENCE_DISABLED_MODULES
    disabled = text.count("  disabled: true")
    assert disabled == len(CONVERGENCE_DISABLED_MODULES)


def test_assembly_reports_nothing_assembled_without_a_binary(tmp_path: Path) -> None:
    services = _services(tmp_path / "unused.sqlite3")
    assembled = register_persisted_runtime(
        services,
        data_dir=tmp_path / "data",
        dsh_bin=tmp_path / "missing-dsh",
    )
    assert assembled is False
    assert services.runtimes.kinds() == (), "no_runtime must be reported honestly"
    assert not (tmp_path / "data").exists(), "a failed assembly creates no runtime tree"


def test_assembly_is_idempotent(tmp_path: Path) -> None:
    services = _services(tmp_path / "unused.sqlite3")
    first = register_persisted_runtime(
        services, data_dir=tmp_path / "data", dsh_bin=_executable(tmp_path)
    )
    second = register_persisted_runtime(
        services, data_dir=tmp_path / "data", dsh_bin=_executable(tmp_path)
    )
    assert (first, second) == (True, True)
    assert services.runtimes.kinds() == ("dsh",)
    assert (tmp_path / "data" / "agent-runtime" / CONVERGENCE_PATCH_FILENAME).is_file()


# ---------------------------------------------------------------------------
# The real startup hook (main.init_app_state)
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _reset_wiring():
    wiring.reset()
    yield
    wiring.reset()


def _settle(services, timeout: float = 60.0):
    """Wait for the background assembly to publish its outcome.

    Assembly runs off the startup path on purpose, so a test that asserts on its
    result has to wait for it. Bounded and reported: a hung probe fails here
    instead of hanging the process.
    """
    deadline = time.monotonic() + timeout
    while services.runtimes.assembly_state is RuntimeAssemblyState.LOADING:
        if time.monotonic() > deadline:
            raise AssertionError("agent runtime assembly never settled")
        time.sleep(0.01)
    return services.runtimes.assembly_state


def _capability() -> dict:
    app = FastAPI()
    app.include_router(agent_api.router, prefix="/api")
    return TestClient(app).get("/api/agent/capability").json()


def test_startup_hook_assembles_when_a_binary_is_configured(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app import main

    db_path = tmp_path / "data" / "index" / "zhifan.sqlite3"
    database.init_database(db_path)
    monkeypatch.setattr(main, "get_default_database_path", lambda: db_path)
    monkeypatch.setenv("ZHIFAN_DSH_BIN", str(_executable(tmp_path)))
    monkeypatch.delenv("ZHIFAN_DESKTOP_MODE", raising=False)

    main.init_app_state()

    services = wiring.peek_services()
    assert services is not None
    assert _settle(services) is RuntimeAssemblyState.READY
    assert services.runtimes.kinds() == ("dsh",)
    runtime_root = tmp_path / "data" / "agent-runtime"
    assert (runtime_root / CONVERGENCE_PATCH_FILENAME).is_file()


def test_startup_hook_reports_no_runtime_when_dsh_is_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app import main

    db_path = tmp_path / "data" / "index" / "zhifan.sqlite3"
    database.init_database(db_path)
    monkeypatch.setattr(main, "get_default_database_path", lambda: db_path)
    monkeypatch.delenv("ZHIFAN_DSH_BIN", raising=False)
    monkeypatch.setattr("app.services.agent.runtime_assembly.resolve_dsh_launch", lambda _: ())
    monkeypatch.delenv("ZHIFAN_DESKTOP_MODE", raising=False)

    main.init_app_state()

    services = wiring.peek_services()
    assert services is not None
    assert _settle(services) is RuntimeAssemblyState.FAILED
    assert services.runtimes.kinds() == ()
    assert not (tmp_path / "data" / "agent-runtime").exists()


def test_startup_ready_does_not_wait_for_the_assembly_probe(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Business readiness is independent of how long the DSH probes take.

    The probe here is a function that blocks until this test releases it, so a
    synchronous startup would hang: the elapsed time and the ``loading``
    capability answer are the observable facts, not a sleep.
    """

    from app import main

    db_path = tmp_path / "data" / "index" / "zhifan.sqlite3"
    database.init_database(db_path)
    monkeypatch.setattr(main, "get_default_database_path", lambda: db_path)
    monkeypatch.delenv("ZHIFAN_DESKTOP_MODE", raising=False)

    probing = threading.Event()
    release = threading.Event()

    def blocked_probe(services, *, data_dir: Path | str, dsh_bin: Path | None = None) -> bool:
        probing.set()
        assert release.wait(30), "the test never released the probe"
        return False

    monkeypatch.setattr(
        "app.services.agent.runtime_assembly.register_persisted_runtime", blocked_probe
    )

    started = time.monotonic()
    main.init_app_state()
    startup_seconds = time.monotonic() - started

    assert probing.wait(10), "startup must still request the assembly"
    assert startup_seconds < 5.0, (
        f"startup waited for the runtime probe ({startup_seconds:.2f}s)"
    )
    # The probe is still blocked, so this read lands inside the assembly window.
    body = _capability()
    assert body["runtime_state"] == "assembling"
    assert body["reason"] == "no_runtime"
    assert release.is_set() is False

    release.set()
    services = wiring.peek_services()
    assert services is not None
    assert _settle(services) is RuntimeAssemblyState.FAILED
    body = _capability()
    assert body["runtime_ready"] is False
    assert body["runtime_state"] == "unavailable"
    assert body["reason"] == "no_runtime"


def test_assembly_success_becomes_available_without_a_restart(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app import main
    from app.services.agent.fake_runtime import FakeRuntime

    db_path = tmp_path / "data" / "index" / "zhifan.sqlite3"
    database.init_database(db_path)
    monkeypatch.setattr(main, "get_default_database_path", lambda: db_path)
    monkeypatch.delenv("ZHIFAN_DESKTOP_MODE", raising=False)

    release = threading.Event()

    def late_assembly(services, *, data_dir: Path | str, dsh_bin: Path | None = None) -> bool:
        assert release.wait(30), "the test never released the probe"
        services.runtimes.register(FakeRuntime())
        return True

    monkeypatch.setattr(
        "app.services.agent.runtime_assembly.register_persisted_runtime", late_assembly
    )

    main.init_app_state()
    assert _capability()["runtime_ready"] is False

    release.set()
    services = wiring.peek_services()
    assert services is not None
    assert _settle(services) is RuntimeAssemblyState.READY

    body = _capability()
    assert body["runtime_ready"] is True
    # No restart, no second startup hook: the same composition serves the adapter.
    assert body["runtime_state"] == "ready"


def test_assembly_failure_stays_fail_closed_and_names_the_cause(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    from app import main

    db_path = tmp_path / "data" / "index" / "zhifan.sqlite3"
    database.init_database(db_path)
    monkeypatch.setattr(main, "get_default_database_path", lambda: db_path)
    monkeypatch.delenv("ZHIFAN_DESKTOP_MODE", raising=False)

    def broken_assembly(services, *, data_dir: Path | str, dsh_bin: Path | None = None) -> bool:
        raise RuntimeError("probe exploded")

    monkeypatch.setattr(
        "app.services.agent.runtime_assembly.register_persisted_runtime", broken_assembly
    )

    caplog.set_level(logging.WARNING)
    main.init_app_state()
    services = wiring.peek_services()
    assert services is not None
    assert _settle(services) is RuntimeAssemblyState.FAILED

    body = _capability()
    assert body["runtime_ready"] is False
    assert body["reason"] == "no_runtime"
    assert "probe exploded" in caplog.text


def test_failed_runtime_assembly_can_retry_within_the_same_composition(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.services.agent.runtime_assembly import start_persisted_runtime_assembly

    db_path = tmp_path / "index" / "zhifan.sqlite3"
    database.init_database(db_path)
    services = _services(db_path)
    with monkeypatch.context() as missing_binary:
        missing_binary.setattr("app.services.agent.runtime_assembly.resolve_dsh_launch", lambda _: ())
        first = start_persisted_runtime_assembly(services, data_dir=tmp_path / "data")
        assert first is not None
        first.join(timeout=10)
    assert services.runtimes.assembly_state is RuntimeAssemblyState.FAILED
    assert services.runtimes.assembly_detail

    retry = start_persisted_runtime_assembly(
        services, data_dir=tmp_path / "data", dsh_bin=_executable(tmp_path)
    )
    assert retry is not None, "a failed assembly must release the slot for retry"
    retry.join(timeout=10)
    assert services.runtimes.assembly_state is RuntimeAssemblyState.READY
    assert services.runtimes.kinds() == ("dsh",)
    assert services.runtimes.assembly_detail is None


def test_retry_endpoint_reassembles_after_startup_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app import main

    db_path = tmp_path / "data" / "index" / "zhifan.sqlite3"
    database.init_database(db_path)
    monkeypatch.setattr(main, "get_default_database_path", lambda: db_path)
    monkeypatch.delenv("ZHIFAN_DESKTOP_MODE", raising=False)
    with monkeypatch.context() as missing_binary:
        missing_binary.setattr("app.services.agent.runtime_assembly.resolve_dsh_launch", lambda _: ())
        main.init_app_state()
        services = wiring.get_services()
        assert _settle(services) is RuntimeAssemblyState.FAILED
    assert _capability()["runtime_state"] == "unavailable"

    monkeypatch.setenv("ZHIFAN_DSH_BIN", str(_executable(tmp_path)))
    app = FastAPI()
    app.include_router(agent_api.router, prefix="/api")
    client = TestClient(app)
    response = client.post("/api/agent/runtime/retry")
    assert response.status_code == 202
    assert response.json() == {"started": True}
    assert _settle(services, timeout=10) is RuntimeAssemblyState.READY
    assert _capability()["runtime_state"] == "ready"
    assert client.post("/api/agent/runtime/retry").json() == {"started": False}


def test_concurrent_assembly_requests_register_one_adapter(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.services.agent.fake_runtime import FakeRuntime
    from app.services.agent.runtime_assembly import start_persisted_runtime_assembly

    services = _services(tmp_path / "unused.sqlite3")
    release = threading.Event()
    calls: list[Path | str] = []

    def slow_assembly(services, *, data_dir: Path | str, dsh_bin: Path | None = None) -> bool:
        calls.append(data_dir)
        assert release.wait(30), "the test never released the probe"
        services.runtimes.register(FakeRuntime())
        return True

    monkeypatch.setattr(
        "app.services.agent.runtime_assembly.register_persisted_runtime", slow_assembly
    )

    barrier = threading.Barrier(2)
    started: list[object] = []

    def request_assembly() -> None:
        barrier.wait(10)
        started.append(start_persisted_runtime_assembly(services, data_dir=tmp_path / "data"))

    racers = [threading.Thread(target=request_assembly) for _ in range(2)]
    for racer in racers:
        racer.start()
    for racer in racers:
        racer.join(10)

    owners = [thread for thread in started if thread is not None]
    assert len(owners) == 1, "exactly one caller may own the assembly slot"
    release.set()
    owners[0].join(30)

    assert calls == [tmp_path / "data"], "the probe must run once"
    assert services.runtimes.kinds() == ("fake",), "one adapter, not two"
    assert services.runtimes.assembly_state is RuntimeAssemblyState.READY


def test_capability_reads_after_startup_write_no_database_bytes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Invariant 4: the readiness read path is read-only.

    The capability endpoint answers from the runtime registry and the provider
    table; nothing about the background assembly may turn one of its reads into a
    write.
    """

    from app import main

    db_path = tmp_path / "data" / "index" / "zhifan.sqlite3"
    database.init_database(db_path)
    monkeypatch.setattr(main, "get_default_database_path", lambda: db_path)
    monkeypatch.delenv("ZHIFAN_DSH_BIN", raising=False)
    monkeypatch.setattr("app.services.agent.runtime_assembly.resolve_dsh_launch", lambda _: ())
    monkeypatch.delenv("ZHIFAN_DESKTOP_MODE", raising=False)

    main.init_app_state()
    services = wiring.peek_services()
    assert services is not None
    _settle(services)

    def snapshot() -> tuple[bytes, int]:
        return db_path.read_bytes(), db_path.stat().st_mtime_ns

    before = snapshot()
    for _ in range(3):
        assert _capability()["runtime_ready"] is False
    assert snapshot() == before, "a capability read must not write the database"


def test_probe_completes_when_a_descendant_holds_the_output_open(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """探针的完成只看子进程退出，不看输出管道什么时候 EOF。

    安装版 IPC worker 里 ``--version`` 卡满 20 秒超时，线程栈停在
    ``communicate -> _readerthread -> fh.read()``：写端被继承该管道的后代进程
    继续握着，读端等不到 EOF。探针改成把输出落到文件，完成条件就只剩退出码。
    """

    stub = tmp_path / "dsh_stub.py"
    marker = tmp_path / "holder.pid"
    stub.write_text(
        "import subprocess, sys\n"
        "print('0.2.1-rc.5')\n"
        "sys.stdout.flush()\n"
        "holder = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
        f"open({str(marker)!r}, 'w').write(str(holder.pid))\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(runtime_assembly_module, "DSH_PROBE_TIMEOUT_SECONDS", 5.0)

    started = time.monotonic()
    try:
        output = runtime_assembly_module._run_dsh_probe(
            (sys.executable, str(stub)), ("--version",), tmp_path
        )
    finally:
        if marker.exists():
            try:
                os.kill(int(marker.read_text(encoding="utf-8")), 9)
            except (OSError, ValueError):
                pass

    assert output.strip() == "0.2.1-rc.5"
    assert time.monotonic() - started < 5.0


# ---------------------------------------------------------------------------
# Runtime diagnostics in GET /api/agent/capability (#1270)
# ---------------------------------------------------------------------------


def test_capability_reuses_the_recorded_summary_without_reprobing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    services = _services(tmp_path / "unused.sqlite3")
    assert register_persisted_runtime(
        services,
        data_dir=tmp_path / "data",
        dsh_bin=_executable(tmp_path, stub_env={"STUB_DSH_VERSION": "0.3.0-rc.4"}),
    ) is True
    wiring.configure(services)

    probes: list[list[str]] = []
    real_run = runtime_assembly_module.subprocess.run

    def record_run(args, **kwargs):
        probes.append(list(args))
        return real_run(args, **kwargs)

    monkeypatch.setattr(runtime_assembly_module.subprocess, "run", record_run)

    first = _capability()
    second = _capability()

    assert probes == [], "a capability read must not rerun the DSH probes"
    assert first == second
    assert first["runtime_ready"] is True
    assert first["runtime_state"] == "ready"
    assert first["runtimeInfo"] == {
        "kind": "dsh",
        "version": "0.3.0-rc.4",
        "source": "explicit",
        "compatibility": "compatible",
        "failedStep": None,
    }
    assert str(tmp_path) not in json.dumps(first, ensure_ascii=False)


def test_assembly_summary_names_the_packaged_source_category(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "runtime" / "dsh"
    entry = root / "node_modules" / "@deepseek-ai" / "dsh" / "lib" / "bin.js"
    entry.parent.mkdir(parents=True)
    entry.write_text("", encoding="utf-8")
    _write_stub_wrapper(root / "node.exe", call_log=tmp_path / "dsh-calls.log")
    monkeypatch.setattr("app.services.agent.runtime_assembly.PACKAGED_DSH_ROOT", root)
    monkeypatch.delenv("ZHIFAN_DSH_BIN", raising=False)

    services = _services(tmp_path / "unused.sqlite3")
    assert register_persisted_runtime(services, data_dir=tmp_path / "data") is True
    wiring.configure(services)

    body = _capability()

    assert body["runtimeInfo"] == {
        "kind": "dsh",
        "version": "0.2.1-rc.5",
        "source": "packaged",
        "compatibility": "compatible",
        "failedStep": None,
    }
    assert str(tmp_path) not in json.dumps(body, ensure_ascii=False)


def test_assembly_summary_names_the_bundled_source_category(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("ZHIFAN_DSH_BIN", raising=False)
    monkeypatch.setattr(
        "app.services.agent.runtime_assembly.PACKAGED_DSH_ROOT", tmp_path / "absent"
    )
    fixture = Path(__file__).parent / "fixtures" / "stub_dsh.py"
    module = types.ModuleType("deepseek_harness_runtime")
    module.resolve_bundled_launch_args = lambda: (sys.executable, str(fixture))  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "deepseek_harness_runtime", module)

    services = _services(tmp_path / "unused.sqlite3")
    assert register_persisted_runtime(services, data_dir=tmp_path / "data") is True

    info = services.runtimes.runtime_info
    assert info is not None
    assert info.source is RuntimeSource.BUNDLED
    assert info.compatibility is RuntimeCompatibility.COMPATIBLE
    assert str(tmp_path) not in json.dumps(info.to_wire(), ensure_ascii=False)


def test_assembly_summary_keeps_an_unparseable_version_unknown(
    tmp_path: Path,
) -> None:
    services = _services(tmp_path / "unused.sqlite3")
    assert register_persisted_runtime(
        services,
        data_dir=tmp_path / "data",
        dsh_bin=_executable(tmp_path, stub_env={"STUB_DSH_VERSION": "not a version"}),
    ) is False

    info = services.runtimes.runtime_info
    assert info is not None
    assert info.to_wire() == {
        "kind": "dsh",
        "version": None,
        "source": "explicit",
        "compatibility": "incompatible",
        "failedStep": "version",
    }
    assert "not a version" not in json.dumps(info.to_wire(), ensure_ascii=False)


def test_assembly_summary_reports_the_default_config_stage(tmp_path: Path) -> None:
    services = _services(tmp_path / "unused.sqlite3")
    assert register_persisted_runtime(
        services,
        data_dir=tmp_path / "data",
        dsh_bin=_executable(tmp_path, stub_env={"STUB_DSH_MISSING_ID": "tool-skill"}),
    ) is False

    info = services.runtimes.runtime_info
    assert info is not None
    assert info.to_wire() == {
        "kind": "dsh",
        "version": "0.2.1-rc.5",
        "source": "explicit",
        "compatibility": "incompatible",
        "failedStep": "default-config",
    }
    assert str(tmp_path) not in json.dumps(info.to_wire(), ensure_ascii=False)


def test_assembly_summary_names_the_timed_out_probe_stage(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    services = _services(tmp_path / "unused.sqlite3")
    real_run = subprocess.run

    def timed_out_on_the_effective_config(args, **kwargs):
        if "--dump-config" in args:
            raise subprocess.TimeoutExpired(cmd=list(args), timeout=kwargs["timeout"])
        return real_run(args, **kwargs)

    monkeypatch.setattr(
        runtime_assembly_module.subprocess, "run", timed_out_on_the_effective_config
    )

    assert register_persisted_runtime(
        services, data_dir=tmp_path / "data", dsh_bin=_executable(tmp_path)
    ) is False

    info = services.runtimes.runtime_info
    assert info is not None
    assert info.to_wire() == {
        "kind": "dsh",
        "version": "0.2.1-rc.5",
        "source": "explicit",
        "compatibility": "incompatible",
        "failedStep": "effective-config",
    }


def test_assembly_summary_reports_a_prepare_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    services = _services(tmp_path / "unused.sqlite3")

    def refuse_write(*_args: object, **_kwargs: object) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(runtime_assembly_module, "write_private_text", refuse_write)

    assert register_persisted_runtime(
        services, data_dir=tmp_path / "data", dsh_bin=_executable(tmp_path)
    ) is False

    info = services.runtimes.runtime_info
    assert info is not None
    assert info.to_wire() == {
        "kind": "dsh",
        "version": "0.2.1-rc.5",
        "source": "explicit",
        "compatibility": "unavailable",
        "failedStep": "prepare",
    }
    assert str(tmp_path) not in json.dumps(info.to_wire(), ensure_ascii=False)


def test_assembly_summary_never_carries_raw_probe_output_or_paths(
    tmp_path: Path,
) -> None:
    script = tmp_path / "leaky_runtime.py"
    script.write_text(
        "import sys\n"
        "sys.stderr.write('SECRET=sk-live-0001 /home/private/.dsh\\n')\n"
        "sys.stderr.flush()\n"
        "raise SystemExit(3)\n",
        encoding="utf-8",
        newline="\n",
    )
    binary = tmp_path / "leaky-dsh"
    binary.write_text(
        f"#!/bin/sh\nexec {shlex.quote(sys.executable)} {shlex.quote(str(script))} \"$@\"\n",
        encoding="utf-8",
        newline="\n",
    )
    binary.chmod(0o755)
    services = _services(tmp_path / "unused.sqlite3")

    assert register_persisted_runtime(
        services, data_dir=tmp_path / "data", dsh_bin=binary
    ) is False

    info = services.runtimes.runtime_info
    assert info is not None
    wire = json.dumps(info.to_wire(), ensure_ascii=False)
    assert info.compatibility is RuntimeCompatibility.INCOMPATIBLE
    assert info.failed_step == "version"
    assert info.version is None
    for forbidden in ("sk-live-0001", "SECRET", "/home/private", str(tmp_path)):
        assert forbidden not in wire


# ---------------------------------------------------------------------------
# Independent DSH runtime selection, rollback and recovery (#1271)
# ---------------------------------------------------------------------------


def _selection_candidate(
    root: Path,
    version: str,
    *,
    platform: str = "linux-x64",
    stub_env: dict[str, str] | None = None,
) -> Path:
    from app.services.agent import dsh_runtime_selection as selection_module

    candidate = root / platform / version
    node_dir = candidate / "node" / "bin"
    node_dir.mkdir(parents=True)
    entry = candidate / "node_modules" / "@deepseek-ai" / "dsh" / "lib" / "bin.js"
    entry.parent.mkdir(parents=True)
    entry.write_text("// stub entry\n", encoding="utf-8")
    fixture = Path(__file__).parent / "fixtures" / "stub_dsh.py"
    env = {"STUB_DSH_VERSION": version, **(stub_env or {})}
    exports = "".join(
        f"export {name}={shlex.quote(value)}\n" for name, value in env.items()
    )
    node = node_dir / "node"
    node.write_text(
        "#!/bin/sh\n"
        "shift\n"
        f"{exports}"
        f"exec {shlex.quote(sys.executable)} {shlex.quote(str(fixture))} \"$@\"\n",
        encoding="utf-8",
        newline="\n",
    )
    node.chmod(0o755)
    launcher_name = "dsh.cmd" if platform.startswith("win32") else "dsh"
    (candidate / launcher_name).write_text(
        "#!/bin/sh\n", encoding="utf-8", newline="\n"
    )
    (candidate / launcher_name).chmod(0o755)
    receipt = {
        "schemaVersion": 1,
        "package": "@deepseek-ai/dsh",
        "version": version,
        "profile": "sdk",
        "platform": platform,
        "entry": "node_modules/@deepseek-ai/dsh/lib/bin.js",
        "launcher": launcher_name,
        "integrity": "sha512-" + "A" * 86 + "==",
        "tarball": f"https://registry.npmjs.org/@deepseek-ai/dsh/-/dsh-{version}.tgz",
        "lock": f"locks/{version}",
        "node": {
            "package": "node-linux-x64",
            "version": "24.22.3",
            "integrity": "sha512-" + "B" * 86 + "==",
            "binary": "bin/node",
        },
    }
    (candidate / selection_module.RECEIPT_NAME).write_text(
        json.dumps(receipt), encoding="utf-8"
    )
    return candidate


def _selection_packaged_root(tmp_path: Path) -> tuple[Path, Path, Path]:
    root = tmp_path / "runtime" / "dsh"
    entry = root / "node_modules" / "@deepseek-ai" / "dsh" / "lib" / "bin.js"
    entry.parent.mkdir(parents=True)
    entry.write_text("", encoding="utf-8")
    node = root / "node.exe"
    node.touch()
    node.chmod(0o755)
    return root, node, entry


def test_runtime_selection_priority_is_explicit_then_activated_then_packaged_then_bundled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.services.agent import dsh_runtime_selection as selection_module

    root = tmp_path / "dsh-runtime"
    _selection_candidate(root, "0.2.1-rc.5")
    _selection_candidate(root, "0.3.0-rc.4")
    monkeypatch.setattr(
        selection_module, "runtime_root", lambda root_override=None: root
    )
    monkeypatch.delenv("ZHIFAN_DSH_BIN", raising=False)
    packaged_root, packaged_node, packaged_entry = _selection_packaged_root(tmp_path)
    monkeypatch.setattr(
        runtime_assembly_module, "PACKAGED_DSH_ROOT", packaged_root
    )
    bundled = tmp_path / "bundled-dsh"
    bundled.write_text("#!/bin/sh\n", encoding="utf-8", newline="\n")
    bundled.chmod(0o755)
    module = types.ModuleType("deepseek_harness_runtime")
    module.resolve_bundled_launch_args = lambda: (str(bundled),)  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "deepseek_harness_runtime", module)

    packaged_launch = resolve_dsh_launch()
    assert tuple(packaged_launch) == (str(packaged_node), str(packaged_entry))
    assert packaged_launch.source is RuntimeSource.PACKAGED

    selection_module.activate("0.3.0-rc.4", root=root)
    active = root / "linux-x64" / "0.3.0-rc.4"
    active_launch = resolve_dsh_launch()
    assert tuple(active_launch) == (
        str(active / "node" / "bin" / "node"),
        str(active / "node_modules" / "@deepseek-ai" / "dsh" / "lib" / "bin.js"),
    )
    assert active_launch.source is RuntimeSource.ACTIVATED

    explicit = _executable(tmp_path)
    monkeypatch.setenv("ZHIFAN_DSH_BIN", str(explicit))
    explicit_launch = resolve_dsh_launch()
    assert tuple(explicit_launch) == (str(explicit.resolve()),)
    assert explicit_launch.source is RuntimeSource.EXPLICIT

    monkeypatch.delenv("ZHIFAN_DSH_BIN", raising=False)
    selection_module.rollback(root=root)
    monkeypatch.setattr(
        runtime_assembly_module, "PACKAGED_DSH_ROOT", tmp_path / "absent"
    )
    bundled_launch = resolve_dsh_launch()
    assert tuple(bundled_launch) == (str(bundled),)
    assert bundled_launch.source is RuntimeSource.BUNDLED


def test_explicit_invalid_is_reported_and_not_replaced_by_activated_runtime(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    from app.services.agent import dsh_runtime_selection as selection_module

    root = tmp_path / "dsh-runtime"
    _selection_candidate(root, "0.3.0-rc.4")
    selection_module.activate("0.3.0-rc.4", root=root)
    monkeypatch.setattr(
        selection_module, "runtime_root", lambda root_override=None: root
    )
    missing = tmp_path / "missing-dsh"
    caplog.set_level(logging.WARNING)

    assert resolve_dsh_launch(missing) == ()
    assert str(missing) in caplog.text
    assert "explicit" in caplog.text.lower()

    monkeypatch.setenv("ZHIFAN_DSH_BIN", str(missing))
    assert resolve_dsh_launch() == ()

    services = _services(tmp_path / "unused.sqlite3")
    assert register_persisted_runtime(
        services, data_dir=tmp_path / "data", dsh_bin=missing
    ) is False
    assert "显式" in (services.runtimes.assembly_detail or "")


def test_only_a_verified_candidate_can_be_activated_and_failure_keeps_selection(
    tmp_path: Path,
) -> None:
    from app.services.agent import dsh_runtime_selection as selection_module

    root = tmp_path / "dsh-runtime"
    _selection_candidate(root, "0.3.0-rc.4")
    _selection_candidate(
        root, "0.3.0-rc.9", stub_env={"STUB_DSH_MISSING_ID": "agent"}
    )
    _selection_candidate(
        root,
        "0.3.0-rc.8",
        stub_env={
            "STUB_DSH_EXTRA_TOOL": "tool-new-danger",
            "STUB_DSH_EXTRA_TOOL_NAME": "@deepseek-ai/dsh-plugin-manager/tools",
            "STUB_DSH_FORCE_ENABLED_ID": "tool-new-danger",
        },
    )
    selection_module.activate("0.3.0-rc.4", root=root)
    state_file = root / selection_module.SELECTION_FILENAME
    before = state_file.read_bytes()

    with pytest.raises(selection_module.SelectionError):
        selection_module.activate("0.3.0-rc.9", root=root)
    assert state_file.read_bytes() == before

    with pytest.raises(selection_module.SelectionError):
        selection_module.activate("0.3.0-rc.8", root=root)
    assert state_file.read_bytes() == before

    with pytest.raises(selection_module.SelectionError):
        selection_module.activate("9.9.9", root=root)
    assert state_file.read_bytes() == before

    state = selection_module.read_selection(root=root)
    assert state.current is not None
    assert state.current.version == "0.3.0-rc.4"


def test_selection_state_is_written_atomically_and_recovers_from_interruption(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.services.agent import dsh_runtime_selection as selection_module

    root = tmp_path / "dsh-runtime"
    _selection_candidate(root, "0.2.1-rc.5")
    _selection_candidate(root, "0.3.0-rc.4")
    selection_module.activate("0.2.1-rc.5", root=root)
    state_file = root / selection_module.SELECTION_FILENAME
    document = json.loads(state_file.read_text(encoding="utf-8"))
    assert document["schemaVersion"] == 1
    assert document["current"]["version"] == "0.2.1-rc.5"
    assert document["previous"] is None
    assert list(root.glob(".*.tmp")) == []

    stale = root / f".{selection_module.SELECTION_FILENAME}.999-1-dead.tmp"
    stale.write_text("{half", encoding="utf-8")
    selection_module.activate("0.3.0-rc.4", root=root)
    assert not stale.exists()
    assert list(root.glob(".*.tmp")) == []
    state = selection_module.read_selection(root=root)
    assert state.current.version == "0.3.0-rc.4"
    assert state.previous is not None and state.previous.version == "0.2.1-rc.5"

    before = state_file.read_bytes()
    real_replace = os.replace

    def failing_replace(source: object, destination: object) -> None:
        if Path(destination) == state_file:
            raise OSError("disk full")
        real_replace(source, destination)

    with monkeypatch.context() as patch:
        patch.setattr(os, "replace", failing_replace)
        with pytest.raises(OSError):
            selection_module.activate("0.2.1-rc.5", root=root)
    assert state_file.read_bytes() == before
    assert list(root.glob(".*.tmp")) == []

    state_file.write_text("{truncated", encoding="utf-8")
    assert selection_module.read_selection(root=root).current is None
    selection_module.activate("0.2.1-rc.5", root=root)
    recovered = json.loads(state_file.read_text(encoding="utf-8"))
    assert recovered["current"]["version"] == "0.2.1-rc.5"


def test_concurrent_selection_operations_serialize_and_recover(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.services.agent import dsh_runtime_selection as selection_module
    from app.services.os_file_lock import ExclusiveFileLock

    root = tmp_path / "dsh-runtime"
    _selection_candidate(root, "0.2.1-rc.5")
    _selection_candidate(root, "0.3.0-rc.4")
    barrier = threading.Barrier(2)
    errors: list[BaseException] = []

    def activate(version: str) -> None:
        barrier.wait(10)
        try:
            selection_module.activate(version, root=root)
        except BaseException as exc:  # noqa: BLE001 - surfaced by the assertion
            errors.append(exc)

    threads = [
        threading.Thread(target=activate, args=(version,))
        for version in ("0.2.1-rc.5", "0.3.0-rc.4")
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30)
    assert errors == []
    state = selection_module.read_selection(root=root)
    versions = {
        entry.version
        for entry in (state.current, state.previous)
        if entry is not None
    }
    assert versions == {"0.2.1-rc.5", "0.3.0-rc.4"}
    document = json.loads(
        (root / selection_module.SELECTION_FILENAME).read_text(encoding="utf-8")
    )
    assert document["schemaVersion"] == 1

    lock = ExclusiveFileLock.acquire(root / selection_module.LOCK_FILENAME)
    try:
        with monkeypatch.context() as patch:
            patch.setattr(selection_module, "LOCK_TIMEOUT_SECONDS", 0.05)
            with pytest.raises(selection_module.SelectionError):
                selection_module.activate("0.3.0-rc.4", root=root)
    finally:
        lock.release()

    recovered = selection_module.activate("0.3.0-rc.4", root=root)
    assert recovered.current.version == "0.3.0-rc.4"


def test_rollback_restores_previous_and_without_previous_falls_back_to_builtin(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.services.agent import dsh_runtime_selection as selection_module

    root = tmp_path / "dsh-runtime"
    old = _selection_candidate(root, "0.2.1-rc.5")
    _selection_candidate(root, "0.3.0-rc.4")
    packaged_root, packaged_node, packaged_entry = _selection_packaged_root(tmp_path)
    monkeypatch.setattr(
        runtime_assembly_module, "PACKAGED_DSH_ROOT", packaged_root
    )
    monkeypatch.setattr(
        selection_module, "runtime_root", lambda root_override=None: root
    )
    monkeypatch.delenv("ZHIFAN_DSH_BIN", raising=False)

    initial = resolve_dsh_launch()
    assert initial.source is RuntimeSource.PACKAGED
    assert tuple(initial) == (str(packaged_node), str(packaged_entry))

    selection_module.activate("0.2.1-rc.5", root=root)
    selection_module.activate("0.3.0-rc.4", root=root)
    restored = selection_module.rollback(root=root)
    assert restored.current is not None
    assert restored.current.version == "0.2.1-rc.5"
    assert restored.previous is None
    launch = resolve_dsh_launch()
    assert launch.source is RuntimeSource.ACTIVATED
    assert tuple(launch)[0] == str(old / "node" / "bin" / "node")

    cleared = selection_module.rollback(root=root)
    assert cleared.current is None
    assert cleared.previous is None
    fallback = resolve_dsh_launch()
    assert fallback.source is RuntimeSource.PACKAGED
    assert tuple(fallback) == (str(packaged_node), str(packaged_entry))

    selection_module.activate("0.2.1-rc.5", root=root)
    selection_module.activate("0.3.0-rc.4", root=root)
    (old / "runtime.json").unlink()
    broken_previous = selection_module.rollback(root=root)
    assert broken_previous.current is None
    assert resolve_dsh_launch().source is RuntimeSource.PACKAGED


def test_list_selection_marks_current_and_previous_without_writing(
    tmp_path: Path,
) -> None:
    from app.services.agent import dsh_runtime_selection as selection_module

    root = tmp_path / "dsh-runtime"
    _selection_candidate(root, "0.2.1-rc.5")
    _selection_candidate(root, "0.3.0-rc.4")
    first = selection_module.list_candidates(root=root)
    assert first["current"] is None
    assert first["previous"] is None
    assert {item["version"] for item in first["candidates"]} == {
        "0.2.1-rc.5",
        "0.3.0-rc.4",
    }
    assert not (root / selection_module.SELECTION_FILENAME).exists()
    assert not (root / selection_module.LOCK_FILENAME).exists()

    selection_module.activate("0.2.1-rc.5", root=root)
    selection_module.activate("0.3.0-rc.4", root=root)
    listing = selection_module.list_candidates(root=root)
    assert listing["current"]["version"] == "0.3.0-rc.4"
    assert listing["previous"]["version"] == "0.2.1-rc.5"
    by_version = {item["version"]: item for item in listing["candidates"]}
    assert by_version["0.3.0-rc.4"]["current"] is True
    assert by_version["0.2.1-rc.5"]["previous"] is True


def test_selection_survives_a_restart_and_a_new_process_resolves_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.services.agent import dsh_runtime_selection as selection_module

    data_root = tmp_path / "user-data"
    root = data_root / "dsh-runtime"
    candidate = _selection_candidate(root, "0.3.0-rc.4")
    selection_module.activate("0.3.0-rc.4", root=root)

    backend = Path(__file__).resolve().parents[1]
    environment = os.environ.copy()
    environment["ZHIFAN_IPC_DATA_DIR"] = str(data_root)
    environment.pop("ZHIFAN_DSH_BIN", None)
    script = (
        "import sys\n"
        f"sys.path.insert(0, {str(backend)!r})\n"
        "from app.services.agent.runtime_assembly import resolve_dsh_launch\n"
        "launch = resolve_dsh_launch()\n"
        "print('\\n'.join((*launch, launch.source.value)))\n"
    )
    completed = subprocess.run(
        [sys.executable, "-c", script],
        cwd=str(backend),
        env=environment,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    lines = completed.stdout.strip().splitlines()
    assert lines == [
        str(candidate / "node" / "bin" / "node"),
        str(candidate / "node_modules" / "@deepseek-ai" / "dsh" / "lib" / "bin.js"),
        "activated",
    ]


def test_activating_a_new_version_does_not_change_existing_launch_vector(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.services.agent import dsh_runtime_selection as selection_module

    root = tmp_path / "dsh-runtime"
    old = _selection_candidate(root, "0.2.1-rc.5")
    selection_module.activate("0.2.1-rc.5", root=root)
    monkeypatch.setattr(
        selection_module, "runtime_root", lambda root_override=None: root
    )
    monkeypatch.delenv("ZHIFAN_DSH_BIN", raising=False)
    existing = resolve_dsh_launch()
    assert existing.source is RuntimeSource.ACTIVATED
    assert tuple(existing)[0] == str(old / "node" / "bin" / "node")

    _selection_candidate(root, "0.3.0-rc.4")
    selection_module.activate("0.3.0-rc.4", root=root)

    assert tuple(existing)[0] == str(old / "node" / "bin" / "node")
    assert resolve_dsh_launch().source is RuntimeSource.ACTIVATED
    assert tuple(resolve_dsh_launch())[0] == str(
        root / "linux-x64" / "0.3.0-rc.4" / "node" / "bin" / "node"
    )


def test_assembly_summary_names_the_activated_source_category(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.services.agent import dsh_runtime_selection as selection_module

    root = tmp_path / "dsh-runtime"
    _selection_candidate(root, "0.3.0-rc.4")
    selection_module.activate("0.3.0-rc.4", root=root)
    monkeypatch.setattr(
        selection_module, "runtime_root", lambda root_override=None: root
    )
    monkeypatch.delenv("ZHIFAN_DSH_BIN", raising=False)

    services = _services(tmp_path / "unused.sqlite3")
    assert register_persisted_runtime(services, data_dir=tmp_path / "data") is True
    info = services.runtimes.runtime_info
    assert info is not None
    assert info.source is RuntimeSource.ACTIVATED
    assert info.version == "0.3.0-rc.4"
    assert info.compatibility is RuntimeCompatibility.COMPATIBLE


def test_selection_cli_lists_activates_and_rolls_back(tmp_path: Path) -> None:
    root = tmp_path / "dsh-runtime"
    _selection_candidate(root, "0.2.1-rc.5")
    _selection_candidate(root, "0.3.0-rc.4")
    backend = Path(__file__).resolve().parents[1]
    repo_root = backend.parent
    script = backend / "scripts" / "dsh-runtime-select.py"

    def run(*args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(script), *args, "--root", str(root)],
            cwd=str(backend),
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )

    listed = run("list")
    assert listed.returncode == 0, listed.stderr
    assert "0.3.0-rc.4" in listed.stdout

    activated = run("activate", "0.2.1-rc.5")
    assert activated.returncode == 0, activated.stderr
    activated = run("activate", "0.3.0-rc.4")
    assert activated.returncode == 0, activated.stderr
    assert "0.3.0-rc.4" in run("list").stdout

    rolled = run("rollback")
    assert rolled.returncode == 0, rolled.stderr
    assert "0.2.1-rc.5" in rolled.stdout

    refused = run("activate", "9.9.9")
    assert refused.returncode != 0

    delegated = subprocess.run(
        [
            sys.executable,
            str(repo_root / "scripts" / "dsh-runtime.py"),
            "list",
            "--root",
            str(root),
        ],
        cwd=str(repo_root),
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert delegated.returncode == 0, delegated.stderr
    assert "0.2.1-rc.5" in delegated.stdout
