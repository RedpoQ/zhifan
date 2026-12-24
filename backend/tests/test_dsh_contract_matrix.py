"""Repeatable contract matrix against real DSH runtimes and a loopback provider.

Run one runtime by label:
    ZHIFAN_CONTRACT_RUNTIMES='[{"label":"0.3.0-rc.4",
      "directory":"/path/to/dsh-runtime","expectedVersion":"0.3.0-rc.4"}]' \
    ZHIFAN_CONTRACT_OUTPUT=.logs/dsh-contract-030 \
    bwrap --unshare-net --ro-bind / / --bind "$PWD/.logs" "$PWD/.logs" \
      --dev /dev --proc /proc --chdir "$PWD" \
      bash scripts/backend-python.sh -m pytest -q tests/test_dsh_contract_matrix.py

Run the whole configured matrix and select one version:
    ZHIFAN_CONTRACT_RUNTIMES='["/path/to/runtime-021","/path/to/runtime-030"]' \
    ZHIFAN_CONTRACT_VERSION=0.3.0-rc.4 \
    ZHIFAN_CONTRACT_OUTPUT=.logs/dsh-contract-matrix \
    ...

The results file is ``<output>/results.json``; every check records the actual
Node and DSH versions, pass/fail/skip and the failure stage.
"""

from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from app.services import note_service
from app.services.agent.action_dispatcher import ActionDispatcher, ActionNotFound
from app.services.agent.authorization import AuthorizationService
from app.services.agent.dsh_runtime import DshRuntime, DshRuntimeConfig
from app.services.agent.learning_context import MaterialContext
from app.services.agent.learning_profile import (
    materialize_learning_profile,
    validate_profile_receipt,
)
from app.services.agent.runtime_adapter import (
    EventType,
    FinishReason,
    RuntimeConfigSnapshot,
    RuntimeStartRequest,
)
from app.services.agent.runtime_assembly import (
    _parse_dsh_version,
    _validate_dsh_configuration,
    persona_patch_text,
    register_persisted_runtime,
)
from app.services.agent.skills.loader import skill_body
from app.services.agent.skills.routing import IN_RUN_SELECTION
from app.services.agent.tools import ToolContext, build_default_catalog
from app.services.document_ingestion import ingest_parsed_document
from app.services.document_parsers import parse_markdown
from app.services.document_reading import read_learning_unit
from app.services.learning_unit_service import (
    generate_learning_units_for_document,
    save_learning_units,
)
from app.storage.database import init_database
from tests import test_dsh_learning_profile_experiment as experiment
from tests.test_agent_runtime_assembly import (
    _services as assembly_services,
    _write_stub_wrapper,
)

ROOT = Path(__file__).resolve().parents[2]
TIMEOUT = 30.0
EXPECTED_CHECKS = (
    ("versions", "version"),
    ("assembly", "assembly-probe"),
    ("initialize", "initialize"),
    ("learning-profile-receipt", "profile-receipt"),
    ("initialize-shutdown", "shutdown"),
    ("streaming-dialogue", "streaming"),
    ("skill", "skill"),
    ("mcp-read-authorization", "mcp-read"),
    ("mcp-write-confirmation", "mcp-write"),
    ("reject-out-of-scope", "out-of-scope"),
    ("cancel", "cancel"),
    ("subprocess-reaping", "reaping"),
    ("no-late-writes-after-cancel", "cancel"),
    ("timeout", "timeout"),
)


def write_json(path: Path, value: Any) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return path


def fresh_dir(root: Path, name: str) -> Path:
    path = root / name
    if path.exists():
        shutil.rmtree(path)
    path.mkdir(parents=True, mode=0o700)
    return path


def safe_label(text: str) -> str:
    return "".join(character if character.isalnum() or character in "._-" else "_" for character in text)


def process_ids_matching(marker: str) -> list[int]:
    pids: list[int] = []
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        try:
            raw = (entry / "cmdline").read_bytes()
        except OSError:
            continue
        parts = [part.decode("utf-8", "replace") for part in raw.split(b"\0") if part]
        if marker in " ".join(parts):
            pids.append(int(entry.name))
    return pids


def resolve_runtime_entry(entry: Any, index: int = 0) -> dict[str, Any]:
    label: str | None = None
    expected: str | None = None
    node: str | None = None
    raw_launch: list[str] | None = None
    raw_path: Path | None = None
    source = ""
    if isinstance(entry, str):
        raw_path = Path(entry).expanduser()
    elif isinstance(entry, dict):
        value = entry.get("label") or entry.get("version")
        label = str(value) if value else None
        value = entry.get("expectedVersion") or entry.get("expected_version")
        expected = str(value) if value else None
        node_value = entry.get("node")
        node = str(Path(node_value).expanduser()) if node_value else None
        if entry.get("launch"):
            raw_launch = [str(item) for item in entry["launch"]]
        elif entry.get("directory"):
            raw_path = Path(entry["directory"]).expanduser()
        elif entry.get("path"):
            raw_path = Path(entry["path"]).expanduser()
    else:
        return {
            "label": f"runtime-{index + 1}",
            "launch": [],
            "node": None,
            "expectedVersion": None,
            "status": "unavailable",
            "error": f"runtime entry must be a path or object: {entry!r}",
        }

    def unavailable(message: str, launch: list[str] | None = None) -> dict[str, Any]:
        return {
            "label": label or (raw_path.name if raw_path else f"runtime-{index + 1}"),
            "launch": launch or [],
            "node": node,
            "expectedVersion": expected,
            "status": "unavailable",
            "error": message,
        }

    launch: list[str] = []
    if raw_launch is not None:
        launch = raw_launch
        if not launch:
            return unavailable("runtime launch list is empty")
        first = Path(launch[0])
        if not first.is_file() or not os.access(first, os.X_OK):
            return unavailable(f"runtime executable is missing: {first}", launch)
        for item in launch[1:]:
            candidate = Path(item)
            if item.endswith((".js", ".mjs", ".cjs")) and not candidate.is_file():
                return unavailable(f"runtime module is missing: {candidate}", launch)
        if node is None:
            if first.name.startswith("node"):
                node = str(first)
            else:
                sibling = first.parent / "node"
                if sibling.is_file() and os.access(sibling, os.X_OK):
                    node = str(sibling)
        source = str(first)
    else:
        if raw_path is None:
            return unavailable(f"runtime entry has no directory, path or launch: {entry!r}")
        if not raw_path.exists():
            return unavailable(f"runtime path does not exist: {raw_path}")
        resolved = raw_path.resolve()
        source = str(resolved)
        if resolved.is_dir():
            launcher = resolved / "dsh"
            module = resolved / "node_modules" / "@deepseek-ai" / "dsh" / "lib" / "bin.js"
            if launcher.is_file() and os.access(launcher, os.X_OK):
                launch = [str(launcher)]
                if node is None:
                    sibling = resolved / "node"
                    if sibling.is_file() and os.access(sibling, os.X_OK):
                        node = str(sibling)
            elif module.is_file():
                candidates = [node] if node else []
                candidates.extend([
                    str(resolved / "node"),
                    str(resolved / "node_modules" / "node-linux-x64" / "bin" / "node"),
                    str(resolved / "node_modules" / "node-win-x64" / "bin" / "node.exe"),
                ])
                selected = next(
                    (item for item in candidates if item and Path(item).is_file() and os.access(item, os.X_OK)),
                    None,
                )
                if selected is None:
                    return unavailable(f"no executable Node runtime found under {resolved}")
                node = selected
                launch = [selected, str(module)]
            else:
                return unavailable(f"no DSH launcher or DSH module found under {resolved}")
        elif resolved.is_file():
            if resolved.suffix in {".js", ".mjs", ".cjs"}:
                candidates = [node] if node else []
                candidates.append(str(resolved.parent / "node"))
                selected = next(
                    (item for item in candidates if item and Path(item).is_file() and os.access(item, os.X_OK)),
                    None,
                )
                if selected is None:
                    return unavailable(f"no executable Node runtime found for {resolved}")
                node = selected
                launch = [selected, str(resolved)]
            else:
                if not os.access(resolved, os.X_OK):
                    return unavailable(f"runtime executable is not executable: {resolved}")
                launch = [str(resolved)]
                if node is None:
                    if resolved.name.startswith("node"):
                        node = str(resolved)
                    else:
                        sibling = resolved.parent / "node"
                        if sibling.is_file() and os.access(sibling, os.X_OK):
                            node = str(sibling)
        else:
            return unavailable(f"runtime path is neither a directory nor a file: {resolved}")

    resolved_label = label or (raw_path.name if raw_path is not None else f"runtime-{index + 1}")
    return {
        "label": resolved_label,
        "launch": launch,
        "node": node,
        "expectedVersion": expected,
        "status": "resolved",
        "source": source,
    }


class MatrixRecorder:
    def __init__(self, label: str, launch: list[str] | None = None, source: str = ""):
        self.label = label
        self.launch = launch or []
        self.source = source
        self.node_version = "unknown"
        self.dsh_version = "unknown"
        self.checks: list[dict[str, Any]] = []

    def passed(self, name: str) -> bool:
        return any(check["name"] == name and check["status"] == "passed" for check in self.checks)

    def append(
        self,
        name: str,
        stage: str,
        status: str,
        failure_stage: str | None,
        detail: str | None,
        duration: float,
    ) -> None:
        self.checks.append({
            "name": name,
            "status": status,
            "stage": stage,
            "failureStage": failure_stage,
            "detail": detail,
            "durationSeconds": round(duration, 3),
            "nodeVersion": self.node_version,
            "dshVersion": self.dsh_version,
        })

    def record(
        self,
        name: str,
        stage: str,
        function: Callable[[], None],
        *,
        prerequisite: str | None = None,
    ) -> bool:
        if prerequisite is not None and not self.passed(prerequisite):
            self.append(
                name,
                stage,
                "skipped",
                stage,
                f"prerequisite failed: {prerequisite}",
                0.0,
            )
            return False
        started = time.monotonic()
        try:
            function()
        except Exception as exc:
            self.append(
                name,
                stage,
                "failed",
                stage,
                f"{type(exc).__name__}: {exc}",
                time.monotonic() - started,
            )
            return False
        self.append(name, stage, "passed", None, None, time.monotonic() - started)
        return True

    def to_wire(self) -> dict[str, Any]:
        failed = any(check["status"] == "failed" for check in self.checks)
        passed = any(check["status"] == "passed" for check in self.checks)
        status = "failed" if failed else ("passed" if passed else "skipped")
        return {
            "label": self.label,
            "source": self.source,
            "launch": self.launch,
            "nodeVersion": self.node_version,
            "dshVersion": self.dsh_version,
            "status": status,
            "checks": self.checks,
        }


def detect_node_version(spec: dict[str, Any], directory: Path) -> str:
    node = spec.get("node")
    if not node:
        return "unknown"
    env = {
        "PATH": "/usr/bin:/bin",
        "HOME": str(directory),
        "DSH_HOME": str(directory),
        "DSH_TELEMETRY_DISABLED": "1",
    }
    result = subprocess.run(
        [node, "--version"], cwd=directory, env=env, capture_output=True, text=True,
        timeout=TIMEOUT, check=False,
    )
    assert result.returncode == 0, result.stderr
    return result.stdout.strip()


def probe_dsh_version(spec: dict[str, Any], directory: Path) -> str:
    env = {
        "PATH": "/usr/bin:/bin",
        "HOME": str(directory),
        "DSH_HOME": str(directory),
        "DSH_TELEMETRY_DISABLED": "1",
    }
    result = subprocess.run(
        [*spec["launch"], "--version"], cwd=directory, env=env,
        capture_output=True, text=True, timeout=TIMEOUT, check=False,
    )
    assert result.returncode == 0, result.stderr
    return result.stdout.strip()


def product_runtime(
    directory: Path,
    provider: Any,
    spec: dict[str, Any],
    *,
    text: str,
    db_path: Path | None = None,
    run_timeout_seconds: float = 60.0,
    keep_home: bool = False,
) -> tuple[DshRuntime, RuntimeStartRequest]:
    convergence = directory / "convergence.yml"
    convergence.write_text(spec["_convergence"], encoding="utf-8")
    assets = materialize_learning_profile(directory / "profile")
    env = experiment.environment(directory, provider)
    runtime = DshRuntime(DshRuntimeConfig(
        home_root=(directory / "homes").resolve(),
        launch_args=tuple(spec["launch"]),
        patches=(convergence, assets.patch),
        profile_root=assets.root,
        db_path=db_path,
        keep_home=keep_home,
        env={
            "PATH": env["PATH"],
            "DEEPSEEK_API_KEY": env["DEEPSEEK_API_KEY"],
            "DEEPSEEK_BASE_URL": env["DEEPSEEK_BASE_URL"],
        },
        initialize_timeout_seconds=TIMEOUT,
        request_timeout_seconds=TIMEOUT,
        shutdown_timeout_seconds=5.0,
        cancel_timeout_seconds=5.0,
        run_timeout_seconds=run_timeout_seconds,
    ))
    request = RuntimeStartRequest(
        run_id="run-product",
        config=RuntimeConfigSnapshot(
            provider_profile_id="fixture",
            provider="deepseek-official",
            model_id="deepseek-v4-flash",
            base_url=env["DEEPSEEK_BASE_URL"],
            credential_ref="fixture-only",
        ),
        user_input=text,
        context={"teaching": {
            "mode": "independent_practice",
            "route": {
                "semanticSelection": IN_RUN_SELECTION,
                "candidates": [experiment.PROFILE_SKILL_NAME],
                "selected": None,
                "versions": {experiment.PROFILE_SKILL_NAME: "1"},
            },
        }},
    )
    return runtime, request


def scenario_initialize(recorder: MatrixRecorder, spec: dict[str, Any], root: Path) -> None:
    directory = fresh_dir(root, "initialize")
    with experiment.fake_provider(directory) as provider:
        env = experiment.environment(directory, provider)
        assets = materialize_learning_profile(directory / "profile")
        ready = directory / "profile-ready.json"
        env["ZHIFAN_PROFILE_READY"] = str(ready)
        convergence = directory / "convergence.yml"
        convergence.write_text(spec["_convergence"], encoding="utf-8")
        persona = directory / "persona.yml"
        persona.write_text(persona_patch_text(), encoding="utf-8")
        args = [
            *spec["launch"], "--profile", "sdk",
            "--patch", str(convergence),
            "--patch", str(persona),
            "--patch", str(assets.patch),
        ]
        with experiment.runtime(args, directory, env) as peer:
            state: dict[str, Any] = {}

            def initialize() -> None:
                info = peer.initialize(directory)
                state["info"] = info
                _assert_initialize(provider, info)

            ok = recorder.record("initialize", "initialize", initialize)
            recorder.record(
                "learning-profile-receipt",
                "profile-receipt",
                lambda: _assert_receipt(ready),
                prerequisite="initialize" if not ok else None,
            )
            recorder.record(
                "initialize-shutdown",
                "shutdown",
                lambda: peer.shutdown(),
                prerequisite="initialize" if not ok else None,
            )


def _assert_initialize(provider: Any, info: dict[str, Any]) -> None:
    assert info["serverInfo"]["name"] == "deepseek-harness-sdk-runtime"
    assert not provider.trace.exists()


def _assert_receipt(ready: Path) -> None:
    validate_profile_receipt(ready)
    payload = json.loads(ready.read_text(encoding="utf-8"))
    assert payload["profileId"] == "zhifan-learning-v1"
    assert payload["pluginId"] == "zhifan-learning-profile"


def scenario_streaming(recorder: MatrixRecorder, spec: dict[str, Any], root: Path) -> None:
    directory = fresh_dir(root, "streaming")

    def run() -> None:
        with experiment.fake_provider(directory) as provider:
            provider.text_chunks = ["ZHIFAN_", "COMPLETED"]
            runtime, request = product_runtime(
                directory, provider, spec, text="PROBE_STREAM",
            )
            captured = experiment.AdapterRecorder()
            handle = runtime.start(request, captured)
            outcome = captured.wait()
            runtime.close(handle, timeout_seconds=5.0)
            bodies = experiment.wire_bodies(provider)
            deltas = [
                draft.payload.get("text")
                for draft in captured.events
                if draft.type == EventType.TEXT_DELTA
            ]
            assert outcome.finish_reason is FinishReason.COMPLETED
            assert outcome.final_response == "ZHIFAN_COMPLETED"
            assert "".join(item or "" for item in deltas) == "ZHIFAN_COMPLETED"
            assert len(bodies) == 1
            assert bodies[0].get("stream") is True
            assert not (directory / "homes" / "run-product").exists()

    recorder.record("streaming-dialogue", "streaming", run)


def scenario_skill(recorder: MatrixRecorder, spec: dict[str, Any], root: Path) -> None:
    directory = fresh_dir(root, "skill")

    def run() -> None:
        with experiment.fake_provider(directory) as provider:
            provider.skill_name = experiment.PROFILE_SKILL_NAME
            runtime, request = product_runtime(
                directory, provider, spec, text="PROBE_LOAD_SKILL",
            )
            captured = experiment.AdapterRecorder()
            handle = runtime.start(request, captured)
            outcome = captured.wait()
            runtime.close(handle, timeout_seconds=5.0)
            bodies = experiment.wire_bodies(provider)
            marker = skill_body(experiment.PROFILE_SKILL_NAME).splitlines()[0]
            assert outcome.finish_reason is FinishReason.COMPLETED
            assert len(bodies) == 2
            assert all(experiment.tool_names(body) == {"skill"} for body in bodies)
            assert all(
                "dsh_session_log" not in body and "dsh_plugin_packages" not in body
                for body in bodies
            )
            assert experiment.contains(bodies[0]["system"], "你是「知返」的学习助手")
            assert experiment.contains(bodies[0]["system"], "Learning Profile")
            assert not experiment.contains(bodies[0], marker)
            assert experiment.contains(bodies[1], marker)
            assert any(
                draft.type == EventType.TOOL_PROPOSED
                and draft.payload.get("tool") == "skill"
                for draft in captured.events
            )
            assert any(
                draft.type == EventType.TOOL_RESULT
                and draft.payload.get("tool") == "skill"
                and draft.payload.get("ok") is True
                for draft in captured.events
            )
            assert not (directory / "homes" / "run-product").exists()

    recorder.record("skill", "skill", run)


def scenario_mcp_read(recorder: MatrixRecorder, spec: dict[str, Any], root: Path) -> None:
    directory = fresh_dir(root, "mcp-read")

    def run() -> None:
        db_path = directory / "index" / "zhifan.sqlite3"
        db_path.parent.mkdir(parents=True, exist_ok=True)
        init_database(db_path)
        source_path = directory / "unit.md"
        source_path.write_text("# 材料\n\nAUTHORIZED_EXCERPT_A\n", encoding="utf-8")
        ingested = ingest_parsed_document(
            parse_markdown(source_path), source_path, db_path=db_path, data_dir=directory,
        )
        units = generate_learning_units_for_document(ingested.documentId, db_path=db_path)
        save_learning_units(ingested.documentId, units, db_path=db_path)
        reading = read_learning_unit(ingested.documentId, units[0].id, db_path=db_path)
        authorized = MaterialContext(
            document_id=ingested.documentId,
            learning_unit_id=units[0].id,
            content_revision_id=str(reading["contentRevisionId"]),
            document_title=str(reading["documentTitle"]),
            unit_title=str(reading["unitTitle"]),
            excerpt="AUTHORIZED_EXCERPT_A",
            char_count=19,
            truncated=False,
            unit_status=str(reading["status"]),
            fingerprint="fingerprint-a",
        )
        with experiment.fake_provider(directory) as provider:
            provider.material_args = {
                "documentId": ingested.documentId, "unitId": units[0].id,
            }
            runtime, request = product_runtime(
                directory, provider, spec, text="PROBE_READ_UNIT", db_path=db_path,
            )
            runs, store, settled, authorized = experiment.start_mcp_run(
                directory, runtime, request, authorized=authorized,
            )
            events = store.list_events(settled.id)
            bodies = experiment.wire_bodies(provider)
            expected = {
                "skill",
                "mcp__zhifan__attempt_detail",
                "mcp__zhifan__attempt_search",
                "mcp__zhifan__document_read_unit",
            }
            assert settled.state == "completed", settled.error_message
            assert len(bodies) == 2
            assert all(experiment.tool_names(body) == expected for body in bodies)
            assert all(
                "dsh_session_log" not in body and "dsh_plugin_packages" not in body
                for body in bodies
            )
            assert not experiment.contains(bodies[0], authorized.excerpt)
            assert experiment.contains(bodies[1], authorized.excerpt)
            assert any(
                event.type == "tool_proposed"
                and event.payload.get("tool") == "mcp__zhifan__document_read_unit"
                for event in events
            )
            assert any(
                event.type == "tool_result"
                and event.payload.get("tool") == "mcp__zhifan__document_read_unit"
                and event.payload.get("ok") is True
                for event in events
            )
            assert not any((directory / "homes").iterdir())

    recorder.record("mcp-read-authorization", "mcp-read", run)


def scenario_mcp_write(recorder: MatrixRecorder, spec: dict[str, Any], root: Path) -> None:
    directory = fresh_dir(root, "mcp-write")

    def run() -> None:
        db_path = directory / "index" / "zhifan.sqlite3"
        db_path.parent.mkdir(parents=True, exist_ok=True)
        init_database(db_path)
        with experiment.fake_provider(directory) as provider:
            provider.domain_calls = [(
                "call_note", "mcp__zhifan__note_create",
                {"title": "Proposed note", "body": "Synthetic draft"},
            )]
            runtime, request = product_runtime(
                directory, provider, spec, text="PROBE_WRITE", db_path=db_path,
            )
            runs, store, record, _authorized = experiment.start_mcp_run(
                directory, runtime, request,
                selected_tools=("note.create",),
                wait=False,
                context={"learningContext": {"stamp": {"noteId": "note-probe", "noteRevision": 1}}},
            )
            try:
                experiment.wait_for_run(runs, record.id, {"awaiting_confirmation"})
                action, = [
                    event.payload
                    for event in store.list_events(record.id)
                    if event.type == EventType.TOOL_PROPOSED and "actionId" in event.payload
                ]
                assert note_service.list_notes(db_path=db_path)["total"] == 0
                first_bodies = experiment.wire_bodies(provider)
                assert len(first_bodies) == 1
                expected = {"skill", "mcp__zhifan__note_create"}
                assert experiment.tool_names(first_bodies[0]) == expected
                dispatcher = ActionDispatcher(
                    store=store,
                    runs=runs,
                    catalog=build_default_catalog(),
                    authorizations=AuthorizationService(store),
                    context=ToolContext(db_path=db_path),
                )
                with pytest.raises(ActionNotFound):
                    dispatcher.confirm(
                        action["actionId"], run_id=record.id,
                        conversation_id="another-conversation",
                    )
                assert note_service.list_notes(db_path=db_path)["total"] == 0
                dispatcher.confirm(
                    action["actionId"], run_id=record.id,
                    conversation_id=record.conversation_id,
                )
                settled = experiment.wait_for_run(runs, record.id, {"completed"})
                assert settled.state == "completed", settled.error_message
                notes = note_service.list_notes(db_path=db_path)
                assert notes["total"] == 1
                saved, = notes["items"]
                assert saved["title"] == "Proposed note"
                assert saved["revision"] == 1
                assert store.get_action(action["actionId"]).status == "applied"
                events = store.list_events(record.id)
                assert len([event for event in events if event.type == EventType.TERMINAL]) == 1
                bodies = experiment.wire_bodies(provider)
                assert len(bodies) == 2
                assert all(experiment.tool_names(body) == expected for body in bodies)
                assert not any((directory / "homes").iterdir())
            finally:
                runs.cancel(record.id)

    recorder.record("mcp-write-confirmation", "mcp-write", run)


def scenario_out_of_scope(recorder: MatrixRecorder, spec: dict[str, Any], root: Path) -> None:
    directory = fresh_dir(root, "out-of-scope")

    def run() -> None:
        db_path = directory / "index" / "zhifan.sqlite3"
        db_path.parent.mkdir(parents=True, exist_ok=True)
        init_database(db_path)
        note_service.create_note(
            db_path=db_path, title="Original note", note_id="note-probe",
        )
        with experiment.fake_provider(directory) as provider:
            provider.domain_calls = [(
                "call_oos", "mcp__zhifan__note_patch",
                {"noteId": "note-probe", "expectedRevision": 1, "patch": {"title": "Unauthorized"}},
            )]
            runtime, request = product_runtime(
                directory, provider, spec, text="PROBE_WRITE", db_path=db_path,
            )
            _runs, store, settled, _authorized = experiment.start_mcp_run(
                directory, runtime, request,
                selected_tools=("note.create",),
            )
            bodies = experiment.wire_bodies(provider)
            notes = note_service.list_notes(db_path=db_path)
            assert settled.state == "failed"
            assert settled.error_code == "TOOL_NOT_ALLOWED"
            assert notes["total"] == 1
            assert notes["items"][0]["title"] == "Original note"
            assert notes["items"][0]["revision"] == 1
            assert bodies
            assert all(
                experiment.tool_names(body) == {"skill", "mcp__zhifan__note_create"}
                for body in bodies
            )
            events = store.list_events(settled.id)
            assert len([event for event in events if event.type == EventType.TERMINAL]) == 1
            assert not any(
                event.type == EventType.TOOL_RESULT
                and event.payload.get("tool") == "mcp__zhifan__note_patch"
                and event.payload.get("ok") is True
                for event in events
            )
            assert not any((directory / "homes").iterdir())

    recorder.record("reject-out-of-scope", "out-of-scope", run)


def scenario_cancel(recorder: MatrixRecorder, spec: dict[str, Any], root: Path) -> None:
    directory = fresh_dir(root, "cancel")
    db_path = directory / "index" / "zhifan.sqlite3"
    with experiment.fake_provider(directory) as provider:
        runtime, request = product_runtime(
            directory, provider, spec, text="PROBE_CANCEL", db_path=db_path,
        )
        runs, store, record, _authorized = experiment.start_mcp_run(
            directory, runtime, request,
            selected_tools=("note.create",),
            wait=False,
        )
        state: dict[str, Any] = {}
        try:
            def cancel() -> None:
                assert provider.cancel_started.wait(TIMEOUT), "provider never saw the cancelled request"
                state["pids"] = process_ids_matching(str(directory))
                assert state["pids"], "DSH process was not observed before cancel"
                runs.cancel(record.id)
                settled = experiment.wait_for_run(runs, record.id, {"cancelled"})
                assert settled.state == "cancelled"
                assert len(experiment.wire_bodies(provider)) == 1
                events = store.list_events(record.id)
                state["events"] = [(event.seq, str(event.type)) for event in events]
                assert len([event for event in events if event.type == EventType.TERMINAL]) == 1

            ok = recorder.record("cancel", "cancel", cancel)

            def reaping() -> None:
                for pid in state["pids"]:
                    assert not Path(f"/proc/{pid}").exists(), f"DSH pid {pid} was not reaped"
                assert process_ids_matching(str(directory)) == []
                homes = directory / "homes"
                assert not homes.exists() or not any(homes.iterdir())

            recorder.record("subprocess-reaping", "reaping", reaping, prerequisite="cancel" if not ok else None)

            def late_writes() -> None:
                provider.finish_cancel.set()
                time.sleep(0.5)
                assert note_service.list_notes(db_path=db_path)["total"] == 0
                assert len(experiment.wire_bodies(provider)) == 1
                events = store.list_events(record.id)
                assert [(event.seq, str(event.type)) for event in events] == state["events"]
                assert process_ids_matching(str(directory)) == []
                homes = directory / "homes"
                assert not homes.exists() or not any(homes.iterdir())

            recorder.record(
                "no-late-writes-after-cancel", "cancel", late_writes,
                prerequisite="cancel" if not ok else None,
            )
        finally:
            provider.finish_cancel.set()
            runs.cancel(record.id)


def scenario_timeout(recorder: MatrixRecorder, spec: dict[str, Any], root: Path) -> None:
    directory = fresh_dir(root, "timeout")
    db_path = directory / "index" / "zhifan.sqlite3"
    with experiment.fake_provider(directory) as provider:
        runtime, request = product_runtime(
            directory, provider, spec,
            text="PROBE_CANCEL", db_path=db_path, run_timeout_seconds=1.5,
        )
        runs, store, record, _authorized = experiment.start_mcp_run(
            directory, runtime, request,
            selected_tools=("note.create",),
            wait=False,
        )
        try:
            def timeout() -> None:
                assert provider.cancel_started.wait(TIMEOUT), "provider never saw the timed out request"
                pids = process_ids_matching(str(directory))
                assert pids, "DSH process was not observed before the timeout"
                settled = experiment.wait_for_run(
                    runs, record.id, {"interrupted", "failed", "completed", "cancelled"},
                )
                assert settled.state == "interrupted"
                assert settled.error_code == "RUN_INTERRUPTED"
                assert len(experiment.wire_bodies(provider)) == 1
                events = store.list_events(record.id)
                assert len([event for event in events if event.type == EventType.TERMINAL]) == 1
                assert note_service.list_notes(db_path=db_path)["total"] == 0
                time.sleep(0.2)
                for pid in pids:
                    assert not Path(f"/proc/{pid}").exists(), f"DSH pid {pid} was not reaped"
                assert process_ids_matching(str(directory)) == []
                homes = directory / "homes"
                assert not homes.exists() or not any(homes.iterdir())

            recorder.record("timeout", "timeout", timeout)
        finally:
            provider.finish_cancel.set()
            runs.cancel(record.id)


def incompatible_probe(root: Path, name: str, env: dict[str, str], expected_stage: str) -> dict[str, Any]:
    directory = fresh_dir(root, name)
    wrapper = _write_stub_wrapper(
        directory / "dsh", stub_env=env, call_log=directory / "dsh-calls.log",
    )
    services = assembly_services(directory / "unused.sqlite3")
    data_dir = directory / "data"
    assembled = register_persisted_runtime(services, data_dir=data_dir, dsh_bin=wrapper)
    info = services.runtimes.runtime_info
    wire = info.to_wire() if info is not None else {}
    stage = wire.get("failedStep")
    runtime_dir_created = (data_dir / "agent-runtime").exists()
    status = (
        "failed-as-expected"
        if not assembled and stage == expected_stage and not runtime_dir_created
        else "unexpected"
    )
    return {
        "name": name,
        "status": status,
        "stage": stage,
        "expectedStage": expected_stage,
        "assembled": assembled,
        "compatibility": wire.get("compatibility"),
        "version": wire.get("version"),
        "runtimeDirCreated": runtime_dir_created,
    }


def run_single_runtime(spec: dict[str, Any], output: Path, index: int) -> MatrixRecorder:
    label = spec.get("label") or f"runtime-{index + 1}"
    label = safe_label(str(label))
    root = output / label
    root.mkdir(parents=True, exist_ok=True)
    recorder = MatrixRecorder(label, spec.get("launch") or [], spec.get("source", ""))
    state: dict[str, Any] = {"spec": dict(spec)}

    def versions() -> None:
        version_directory = fresh_dir(root, "version-probe")
        recorder.node_version = detect_node_version(spec, version_directory)
        dsh_version = probe_dsh_version(spec, version_directory)
        recorder.dsh_version = dsh_version
        assert _parse_dsh_version(dsh_version) == dsh_version
        expected = spec.get("expectedVersion")
        if expected:
            assert dsh_version == expected, f"expected {expected}, got {dsh_version}"

    versions_ok = recorder.record("versions", "version", versions)

    if versions_ok:
        def assembly() -> None:
            probe: dict[str, str | None] = {"step": "prepare", "version": None}
            try:
                convergence, _seconds = _validate_dsh_configuration(
                    tuple(spec["launch"]), root, probe,
                )
            except Exception:
                state["assemblyStage"] = probe.get("step") or "assembly-probe"
                raise
            state["assemblyStage"] = probe.get("step")
            assert probe.get("version") == recorder.dsh_version
            assert "disabled: true" in convergence
            state["spec"]["_convergence"] = convergence
            (root / "convergence.yml").write_text(convergence, encoding="utf-8")

        assembly_ok = recorder.record("assembly", "assembly-probe", assembly)
        if not assembly_ok and state.get("assemblyStage"):
            recorder.checks[-1]["stage"] = str(state["assemblyStage"])
            recorder.checks[-1]["failureStage"] = str(state["assemblyStage"])
        if not assembly_ok:
            versions_ok = False
    else:
        recorder.append("assembly", "assembly-probe", "skipped", "assembly-probe", "prerequisite failed: versions", 0.0)
        assembly_ok = False

    if not (versions_ok and assembly_ok):
        for name, stage in EXPECTED_CHECKS[2:]:
            recorder.append(name, stage, "skipped", stage, "prerequisite failed: assembly", 0.0)
        return recorder

    scenarios = (
        ("initialize", lambda: scenario_initialize(recorder, state["spec"], root)),
        ("streaming", lambda: scenario_streaming(recorder, state["spec"], root)),
        ("skill", lambda: scenario_skill(recorder, state["spec"], root)),
        ("mcp-read", lambda: scenario_mcp_read(recorder, state["spec"], root)),
        ("mcp-write", lambda: scenario_mcp_write(recorder, state["spec"], root)),
        ("out-of-scope", lambda: scenario_out_of_scope(recorder, state["spec"], root)),
        ("cancel", lambda: scenario_cancel(recorder, state["spec"], root)),
        ("timeout", lambda: scenario_timeout(recorder, state["spec"], root)),
    )
    stage_for = {
        "initialize": "initialize",
        "streaming": "streaming",
        "skill": "skill",
        "mcp-read": "mcp-read",
        "mcp-write": "mcp-write",
        "out-of-scope": "out-of-scope",
        "cancel": "cancel",
        "timeout": "timeout",
    }
    for scenario_name, function in scenarios:
        try:
            function()
        except Exception as exc:
            recorder.append(
                f"{scenario_name}-setup", stage_for[scenario_name], "failed",
                stage_for[scenario_name], f"{type(exc).__name__}: {exc}", 0.0,
            )
    for name, stage in EXPECTED_CHECKS:
        if not any(check["name"] == name for check in recorder.checks):
            recorder.append(name, stage, "skipped", stage, "not executed", 0.0)
    return recorder


def test_injected_unparseable_version_fails_at_version_stage(tmp_path: Path) -> None:
    result = incompatible_probe(
        tmp_path, "unparseable-version",
        {"STUB_DSH_VERSION": "not a version"}, "version",
    )
    assert result["status"] == "failed-as-expected"
    assert result["assembled"] is False
    assert result["stage"] == "version"
    assert result["compatibility"] == "incompatible"
    assert result["version"] is None
    assert result["runtimeDirCreated"] is False


def test_injected_missing_required_module_fails_at_default_config_stage(tmp_path: Path) -> None:
    result = incompatible_probe(
        tmp_path, "missing-required-module",
        {"STUB_DSH_MISSING_ID": "tool-skill"}, "default-config",
    )
    assert result["status"] == "failed-as-expected"
    assert result["assembled"] is False
    assert result["stage"] == "default-config"
    assert result["compatibility"] == "incompatible"
    assert result["version"] == "0.2.1-rc.5"
    assert result["runtimeDirCreated"] is False


def test_missing_configured_runtime_is_unavailable_not_passed(tmp_path: Path) -> None:
    entry = resolve_runtime_entry(str(tmp_path / "absent-runtime"), 0)
    assert entry["status"] == "unavailable"
    assert entry["status"] != "passed"
    assert entry["error"]
    assert "absent-runtime" in entry["label"]


def test_real_dsh_contract_matrix() -> None:
    raw = os.environ.get("ZHIFAN_CONTRACT_RUNTIMES")
    if not raw:
        legacy = os.environ.get("ZHIFAN_EXPERIMENT_DSH")
        if legacy:
            raw = json.dumps([legacy])
        else:
            pytest.skip(
                "Set ZHIFAN_CONTRACT_RUNTIMES to runtime directories or launch objects "
                "to run the real DSH contract matrix"
            )
    assert {name for _, name in socket.if_nameindex()} == {"lo"}, "Run in a loopback-only network namespace"
    entries = json.loads(raw)
    assert isinstance(entries, list) and entries, "ZHIFAN_CONTRACT_RUNTIMES must be a non-empty JSON list"
    selector = os.environ.get("ZHIFAN_CONTRACT_VERSION", "").strip()
    specs = [resolve_runtime_entry(entry, index) for index, entry in enumerate(entries)]
    if selector:
        specs = [
            spec for spec in specs
            if selector in {
                str(spec.get("label") or ""),
                str(spec.get("expectedVersion") or ""),
            }
        ]
        assert specs, f"No configured runtime matches ZHIFAN_CONTRACT_VERSION={selector}"
    raw_output = os.environ.get("ZHIFAN_CONTRACT_OUTPUT")
    if raw_output:
        output = Path(raw_output).resolve()
        assert output.is_relative_to(ROOT / ".logs")
        output.mkdir(parents=True, mode=0o700, exist_ok=True)
    else:
        output = ROOT / ".logs" / f"dsh-contract-matrix-{os.getpid()}"
        output.mkdir(parents=True, mode=0o700, exist_ok=True)

    runtime_results: list[dict[str, Any]] = []
    failures: list[str] = []
    for index, spec in enumerate(specs):
        label = str(spec.get("label") or f"runtime-{index + 1}")
        if spec["status"] != "resolved":
            recorder = MatrixRecorder(label, spec.get("launch") or [], spec.get("source", ""))
            recorder.append("runtime-available", "launch", "failed", "launch", spec["error"], 0.0)
            runtime_results.append(recorder.to_wire())
            failures.append(f"{label}: runtime unavailable: {spec['error']}")
            continue
        recorder = run_single_runtime(spec, output, index)
        runtime_results.append(recorder.to_wire())
        failed = [check for check in recorder.checks if check["status"] == "failed"]
        if failed:
            failures.append(
                f"{label}: " + "; ".join(
                    f"{check['name']}@{check['failureStage']}: {check['detail']}"
                    for check in failed
                )
            )

    incompatible = [
        incompatible_probe(
            output, "unparseable-version",
            {"STUB_DSH_VERSION": "not a version"}, "version",
        ),
        incompatible_probe(
            output, "missing-required-module",
            {"STUB_DSH_MISSING_ID": "tool-skill"}, "default-config",
        ),
    ]
    for item in incompatible:
        if item["status"] != "failed-as-expected":
            failures.append(
                f"incompatible {item['name']}: stage={item['stage']} expected={item['expectedStage']} "
                f"assembled={item['assembled']}"
            )

    payload = {
        "schemaVersion": 1,
        "loopbackOnly": True,
        "runtimes": runtime_results,
        "incompatibleCandidates": incompatible,
    }
    results_path = write_json(output / "results.json", payload)
    for runtime_result in runtime_results:
        for check in runtime_result["checks"]:
            detail = f" detail={check['detail']}" if check["detail"] else ""
            print(
                f"{runtime_result['label']} {check['name']} {check['status']} "
                f"stage={check['stage']} node={check['nodeVersion']} "
                f"dsh={check['dshVersion']} duration={check['durationSeconds']}s{detail}"
            )
    for item in incompatible:
        print(
            f"incompatible {item['name']} {item['status']} "
            f"stage={item['stage']} expected={item['expectedStage']}"
        )
    print(f"results={results_path}")
    assert not failures, "\n".join(failures)
