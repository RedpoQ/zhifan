"""Opt-in experiment using the real DSH CLI and a loopback-only fake Provider."""

from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
from queue import Empty, Queue
import shutil
import socket
import subprocess
import threading
import time
from threading import Event, Thread
from time import monotonic

import pytest

from app.services import artifact_service, note_service
from app.services.agent.action_dispatcher import ActionDispatcher, ActionNotFound
from app.services.agent.authorization import AuthorizationService
from app.services.agent.dsh_runtime import DshRuntime, DshRuntimeConfig
from app.services.agent.conversation_service import ConversationService
from app.services.agent.learning_context import MaterialContext
from app.services.agent.learning_profile import (
    materialize_learning_profile,
)
from app.services.agent.runtime_adapter import (
    EventType,
    FinishReason,
    RuntimeConfigSnapshot,
    RuntimeEventDraft,
    RuntimeOutcome,
    RuntimeStartError,
    RuntimeStartRequest,
)
from app.services.agent.run_service import RunService
from app.services.agent.tools import ToolContext, ToolRisk, build_default_catalog
from app.services.agent_store_sqlite import build_store
from app.storage.database import init_database
from app.services.agent.runtime_assembly import (
    CONVERGENCE_DISABLED_MODULES,
    EXPECTED_DSH_VERSION,
    EXPECTED_SDK_MODULE_IDS,
    _parse_module_blocks,
    convergence_patch_text,
    persona_patch_text,
)
from app.services.agent.skills.loader import skill_body
from app.services.agent.skills.routing import IN_RUN_SELECTION


PLUGIN = """
import { appendFileSync } from 'node:fs'
export const name = 'zhifan-cordis-probe'
export const inject = ['systemPrompt']

export function apply(ctx, config) {
  if (config.fail) throw new Error('zhifan-cordis-probe: deliberate activation failure')
  const record = (type, agent, details = {}) => {
    appendFileSync(config.trace, JSON.stringify({ type, sessionId: agent?.session.id, ...details }) + '\\n')
  }
  record('activated')
  ctx.on('agent/created', ({ agent }) => {
    record('created', agent)
    if (agent.session.id !== 'probe-a') return
    agent.ctx.systemPrompt.section({ name: 'zhifan:teaching', order: 10, text: 'ZHIFAN_SYSTEM_A' })
    agent.ctx.systemPrompt.context({ name: 'zhifan:learning', order: 10, text: 'ZHIFAN_CONTEXT_A', interpolate: false })
    agent.ctx.on('agent/pre-step', async ({ messages, turn, step, signal }, next) => {
      const decision = await next()
      const message = messages.find(item => item.source.kind === 'user')
      record('pre-step', agent, { turn, step, userMessageId: message?.id })
      if (message?.content.some(item => item.type === 'text' && item.text.includes('PROBE_CANCEL'))) {
        signal.addEventListener('abort', () => record('aborted', agent), { once: true })
      }
      if (decision.kind !== 'enter' || !message) return decision
      return { ...decision, messages: decision.messages.map(item => item.id === message.id
        ? { ...item, content: [...item.content, { type: 'text', text: 'ZHIFAN_PRE_STEP_A' }] }
        : item) }
    })
  })
}
"""
SKILL_NAME = "zhifan-retrieval-probe"
PROFILE_SKILL_NAME = "retrieval-practice"
SKILL_BODY = "ZHIFAN_SKILL_BODY_V1: first ask for a learner's own recall."
FOREIGN_SKILL = "zhifan-untrusted-probe"
TIMEOUT = 25
ROOT = Path(__file__).resolve().parents[2]


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path


def records(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def contains(value, fragment):
    return fragment in json.dumps(value, ensure_ascii=False)


def record(path, value):
    with path.open("a", encoding="utf-8") as log:
        log.write(json.dumps(value, ensure_ascii=False) + "\n")


class FakeProvider(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        record(self.server.trace, {"path": self.path, "body": body})
        if self.path != "/v1/messages" or body.get("stream") is not True:
            self.send_error(422, "Expected streaming Messages API")
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()

        def event(kind, **fields):
            content = json.dumps({"type": kind, **fields})
            self.wfile.write(f"event: {kind}\ndata: {content}\n\n".encode())
            self.wfile.flush()

        event("message_start", message={
            "id": "msg_probe", "type": "message", "role": "assistant", "model": body["model"],
            "content": [], "usage": {"input_tokens": 10, "output_tokens": 0},
        })
        messages = body["messages"]
        cancel = contains(messages, "PROBE_CANCEL")
        tool_result = any(block["type"] == "tool_result" for message in messages for block in message["content"])
        load_skill = contains(messages, "PROBE_LOAD_SKILL") and not tool_result and not cancel
        read_unit = contains(messages, "PROBE_READ_UNIT") and not tool_result and not cancel
        calls = self.server.domain_calls if contains(messages, "PROBE_WRITE") and not tool_result else ()
        if read_unit:
            calls = [("call_probe_unit", "mcp__zhifan__document_read_unit", self.server.material_args)]
        if load_skill:
            calls = [("call_probe_skill", "skill", {"name": self.server.skill_name})]
        if calls:
            for index, (call_id, name, arguments) in enumerate(calls):
                event("content_block_start", index=index, content_block={
                    "type": "tool_use", "id": call_id, "name": name, "input": {},
                })
                event("content_block_delta", index=index, delta={
                    "type": "input_json_delta", "partial_json": json.dumps(arguments),
                })
                event("content_block_stop", index=index)
        else:
            event("content_block_start", index=0, content_block={"type": "text", "text": ""})
            chunks = ["partial probe"] if cancel else list(self.server.text_chunks or ["ZHIFAN_COMPLETED"])
            for chunk in chunks:
                event("content_block_delta", index=0, delta={
                    "type": "text_delta", "text": chunk,
                })
        if cancel:
            self.server.cancel_started.set()
            self.server.finish_cancel.wait(TIMEOUT)
            return
        if not calls:
            event("content_block_stop", index=0)
        event("message_delta", delta={"stop_reason": "tool_use" if calls else "end_turn"},
              usage={"output_tokens": 5})
        event("message_stop")


@contextmanager
def fake_provider(directory):
    with ThreadingHTTPServer(("127.0.0.1", 0), FakeProvider) as server:
        server.trace = directory / "provider.jsonl"
        server.skill_name = SKILL_NAME
        server.material_args = {}
        server.domain_calls = ()
        server.cancel_started = Event()
        server.finish_cancel = Event()
        server.text_chunks = None
        thread = Thread(target=server.serve_forever)
        thread.start()
        try:
            yield server
        finally:
            server.finish_cancel.set()
            server.shutdown()
            thread.join(TIMEOUT)


def environment(directory, provider):
    home = directory / "home"
    home.mkdir()
    node = shutil.which("node")
    assert node, "Node is required for the official npm DSH CLI carrier"
    return {
        "PATH": f"{Path(node).parent}:/usr/bin:/bin",
        "HOME": str(home), "DSH_HOME": str(home), "AGENTS_HOME": str(home / "agents"),
        "DSH_TELEMETRY_DISABLED": "1",
        "DEEPSEEK_API_KEY": "fixture-only-key",
        "DEEPSEEK_BASE_URL": f"http://127.0.0.1:{provider.server_port}",
    }


class Runtime:
    def __init__(self, process, stdout_log):
        self.process = process
        self.frames = []
        self.queue = Queue()
        self.next_id = 0
        self.reader = Thread(target=self.read_stdout, args=(stdout_log,))
        self.reader.start()

    def read_stdout(self, path):
        with path.open("w", encoding="utf-8") as log:
            for line in self.process.stdout:
                log.write(line)
                log.flush()
                self.queue.put(line)
        self.queue.put(None)

    def request(self, method, params=None):
        self.next_id += 1
        request_id = self.next_id
        frame = {"jsonrpc": "2.0", "id": request_id, "method": method}
        if params is not None:
            frame["params"] = params
        self.process.stdin.write(json.dumps(frame) + "\n")
        self.process.stdin.flush()
        deadline = monotonic() + TIMEOUT
        try:
            while True:
                line = self.queue.get(timeout=max(0, deadline - monotonic()))
                assert line is not None, f"DSH exited waiting for {method}"
                reply = json.loads(line)
                self.frames.append(reply)
                if reply.get("id") == request_id and "method" not in reply:
                    assert "error" not in reply, reply
                    return reply["result"]
        except Empty:
            pytest.fail(f"Timed out waiting for {method}")

    def initialize(self, directory):
        return self.request("initialize", {
            "cwd": str(directory), "provider": "deepseek-official", "model": "deepseek-v4-flash",
        })

    def prompt(self, session, text):
        return self.request("session/prompt", {
            "sessionId": session, "contentBlocks": [{"type": "text", "text": text}],
        })["messageId"]

    def wait_for_session(self, session):
        self.request("session/wait", {"sessionId": session})
        return [frame["params"]["event"] for frame in self.frames
                if frame.get("method") == "session.event" and frame["params"]["sessionId"] == session]

    def shutdown(self):
        self.request("shutdown")
        assert self.process.wait(timeout=TIMEOUT) == 0


@contextmanager
def runtime(args, directory, env):
    with (directory / "stderr.log").open("w", encoding="utf-8") as stderr:
        with subprocess.Popen(args, cwd=directory, env=env, stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE, stderr=stderr, text=True) as process:
            peer = Runtime(process, directory / "rpc.jsonl")
            try:
                yield peer
            finally:
                if process.poll() is None:
                    process.terminate()
                    try:
                        process.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait(timeout=5)
                peer.reader.join(TIMEOUT)


def tool_names(body):
    return {item["name"] for item in body.get("tools", [])}


def wire_bodies(server):
    return [entry["body"] for entry in records(server.trace)]


def dump(args, directory, env, filename):
    result = subprocess.run(args, cwd=directory, env=env, timeout=TIMEOUT,
                            capture_output=True, text=True, check=False)
    (directory / filename).write_text(result.stdout, encoding="utf-8")
    (directory / f"{filename}.stderr").write_text(result.stderr, encoding="utf-8")
    assert result.returncode == 0, result.stderr
    return result.stdout.strip()


class Experiment:
    def __init__(self, binary, directory):
        self.directory = directory
        self.cli = [str(binary), "--profile", "sdk"]
        convergence = directory / "convergence.yml"
        convergence.write_text(convergence_patch_text(), encoding="utf-8")
        persona = directory / "persona.yml"
        persona.write_text(persona_patch_text(), encoding="utf-8")
        self.baseline = [*self.cli, "--patch", str(convergence), "--patch", str(persona)]
        self.plugin = directory / "zhifan-cordis-probe.mjs"
        self.plugin.write_text(PLUGIN, encoding="utf-8")
        self.skills = directory / "skills"
        self.skills.mkdir()
        (self.skills / f"{SKILL_NAME}.md").write_text(
            f"---\nname: {SKILL_NAME}\ndescription: Local retrieval lesson probe\n---\n{SKILL_BODY}\n",
            encoding="utf-8",
        )

    def overlay(self, directory, fail=False):
        overlay = [{"insert": [{
            "id": "zhifan-cordis-probe", "name": self.plugin.as_uri(),
            "config": {"trace": str(directory / "plugin.jsonl"), "fail": fail},
        }]}]
        if not fail:
            overlay.extend([
                {"id": "session-log-deepseek", "config": {"enabled": False}},
                {"id": "skill-office", "disabled": True},
                {"id": "skill-filesystem", "config": {
                    "includeDefaultRoots": False, "watch": False,
                    "customSkillDirs": [str(self.skills)],
                }},
                {"id": "tool-skill", "disabled": False},
            ])
        patch = write_json(directory / "experiment.yml", overlay)
        return [*self.baseline, "--patch", str(patch)]

    @contextmanager
    def scenario(self, name):
        directory = self.directory / name
        directory.mkdir()
        with fake_provider(directory) as provider:
            env = environment(directory, provider)
            for foreign in (Path(env["DSH_HOME"]) / "skills", directory / ".dsh" / "skills"):
                foreign.mkdir(parents=True)
                (foreign / f"{FOREIGN_SKILL}.md").write_text(
                    f"---\nname: {FOREIGN_SKILL}\ndescription: Forbidden ambient skill\n---\nForeign\n",
                    encoding="utf-8",
                )
            yield directory, provider, env


def assert_completed(events):
    endings = [event["data"]["reason"]["kind"] for event in events if event["type"] == "turn/end"]
    assert endings == ["completed"]
    assert any(event["type"] == "assistant/message" and contains(event, "ZHIFAN_COMPLETED") for event in events)


def assert_events(events, message_id):
    assert_completed(events)
    kinds = [event["type"] for event in events]
    seqs = [event["seq"] for event in events]
    assert seqs == sorted(set(seqs))
    assert kinds.index("turn/start") < kinds.index("step/start") < kinds.index("user/message")
    assert kinds.index("user/message") < kinds.index("tool/call") < kinds.index("tool/result")
    assert kinds.index("tool/result") < kinds.index("turn/end")
    assert any(event["type"] == "user/message" and contains(event, message_id) for event in events)
    contexts = [event["data"] for event in events if event["type"] == "user/message"
                and contains(event, "ZHIFAN_CONTEXT_A")]
    assert len(contexts) == 1 and contains(contexts[0], "runtime-context")
    calls = [event for event in events if event["type"] == "tool/call"]
    results = [event for event in events if event["type"] == "tool/result"]
    assert len(calls) == len(results) == 1
    assert contains(calls[0], "call_probe_skill") and contains(results[0], "call_probe_skill")
    assert contains(results[0], SKILL_BODY)
    assert sum(event["type"] == "turn/end" for event in events) == 1


def verify_reference_configuration(experiment, directory, env):
    version = dump([experiment.cli[0], "--version"], directory, env, "version.txt")
    assert version == EXPECTED_DSH_VERSION
    default = dump([*experiment.cli, "--dump-default-config"], directory, env, "default.yml")
    assert {row["id"] for row in _parse_module_blocks(default)} == EXPECTED_SDK_MODULE_IDS


def exercise_extension(experiment):
    with experiment.scenario("extension") as (directory, provider, env):
        verify_reference_configuration(experiment, directory, env)
        args = experiment.overlay(directory)
        effective = dump([*args, "--dump-config"], directory, env, "effective.yml")
        modules = {row["id"]: row for row in _parse_module_blocks(effective)}
        assert set(modules) == EXPECTED_SDK_MODULE_IDS | {"zhifan-cordis-probe"}
        for module_id in set(CONVERGENCE_DISABLED_MODULES) - {"tool-skill"}:
            assert modules[module_id].get("disabled") == "true", module_id
        assert modules["tool-skill"].get("disabled") != "true"
        assert modules["skill-office"].get("disabled") == "true"
        with runtime(args, directory, env) as peer:
            peer.initialize(directory)
            assert records(directory / "plugin.jsonl") == [{"type": "activated"}]
            receipt = peer.prompt("probe-a", "PROBE_LOAD_SKILL")
            assert_events(peer.wait_for_session("probe-a"), receipt)
            peer.prompt("probe-b", "PROBE_OTHER_AGENT")
            assert_completed(peer.wait_for_session("probe-b"))

            first, after_tool, other = wire_bodies(provider)
            assert all(tool_names(body) == {"skill"} for body in (first, after_tool, other))
            assert all("dsh_session_log" not in body for body in (first, after_tool, other))
            assert all(not contains(body, FOREIGN_SKILL) for body in (first, after_tool, other))
            system = first["system"]
            user = [message for message in first["messages"] if message["role"] == "user"]
            assert contains(system, "ZHIFAN_SYSTEM_A") and not contains(system, "ZHIFAN_CONTEXT_A")
            assert json.dumps(user).count("ZHIFAN_CONTEXT_A") == 1
            assert contains(user, "ZHIFAN_PRE_STEP_A") and contains(user, SKILL_NAME)
            assert not contains(first, SKILL_BODY) and contains(after_tool, SKILL_BODY)
            assert all(not contains(other, marker) for marker in (
                "ZHIFAN_SYSTEM_A", "ZHIFAN_CONTEXT_A", "ZHIFAN_PRE_STEP_A", "PROBE_LOAD_SKILL", SKILL_BODY,
            ))
            trace = records(directory / "plugin.jsonl")
            assert [row["sessionId"] for row in trace if row["type"] == "created"] == ["probe-a", "probe-b"]
            assert all(row["sessionId"] == "probe-a" for row in trace if row["type"] == "pre-step")
            assert any(row.get("userMessageId") == receipt for row in trace)

            peer.prompt("probe-a", "PROBE_CANCEL")
            assert provider.cancel_started.wait(TIMEOUT), "Provider never saw an in-flight cancellation request"
            peer.shutdown()
            interrupted = wire_bodies(provider)[-1]
            assert contains(interrupted, "PROBE_CANCEL") and "dsh_session_log" not in interrupted
            assert tool_names(interrupted) == {"skill"}
            assert sum(row["type"] == "aborted" for row in records(directory / "plugin.jsonl")) == 1
            assert not any(frame.get("method") == "session.event"
                           and frame["params"]["event"]["type"] == "assistant/message"
                           and contains(frame, "partial probe")
                           for frame in records(directory / "rpc.jsonl"))


def exercise_failure(experiment):
    with experiment.scenario("activation-failure") as (directory, provider, env):
        args = experiment.overlay(directory, fail=True)
        with runtime(args, directory, env) as peer:
            peer.initialize(directory)
            assert not (directory / "plugin.jsonl").exists()
            assert not provider.trace.exists()
            peer.shutdown()
        assert "zhifan-cordis-probe: deliberate activation failure" in (
            directory / "stderr.log"
        ).read_text(encoding="utf-8")


def exercise_rollback(experiment):
    with experiment.scenario("rollback") as (directory, provider, env):
        effective = dump([*experiment.baseline, "--dump-config"], directory, env, "effective.yml")
        modules = {row["id"]: row for row in _parse_module_blocks(effective)}
        assert set(modules) == EXPECTED_SDK_MODULE_IDS
        assert all(modules[name].get("disabled") == "true" for name in CONVERGENCE_DISABLED_MODULES)
        with runtime(experiment.baseline, directory, env) as peer:
            peer.initialize(directory)
            peer.prompt("probe-a", "PROBE_ROLLBACK")
            assert_completed(peer.wait_for_session("probe-a"))
            peer.shutdown()
        (body,) = wire_bodies(provider)
        assert tool_names(body) == set()
        assert "dsh_session_log" in body
        assert not any(contains(body, marker) for marker in (
            "ZHIFAN_SYSTEM_A", "ZHIFAN_CONTEXT_A", "ZHIFAN_PRE_STEP_A", SKILL_NAME,
        ))


def test_real_dsh_learning_profile():
    candidate = os.environ.get("ZHIFAN_EXPERIMENT_DSH")
    if not candidate:
        pytest.skip("Set ZHIFAN_EXPERIMENT_DSH to a locked real DSH executable to opt in")
    assert {name for _, name in socket.if_nameindex()} == {"lo"}, "Run in a loopback-only network namespace"
    output = os.environ.get("ZHIFAN_EXPERIMENT_OUTPUT")
    assert output, "Set ZHIFAN_EXPERIMENT_OUTPUT to a new directory under this worktree's .logs"
    directory = Path(output).resolve()
    assert directory.is_relative_to(ROOT / ".logs")
    directory.mkdir(parents=True, mode=0o700)
    experiment = Experiment(Path(candidate).resolve(strict=True), directory)
    exercise_extension(experiment)
    exercise_failure(experiment)
    exercise_rollback(experiment)


class AdapterRecorder:
    def __init__(self):
        self.events: list[RuntimeEventDraft] = []
        self.outcomes: Queue[RuntimeOutcome] = Queue()

    def on_event(self, draft):
        self.events.append(draft)

    def on_finished(self, outcome):
        self.outcomes.put(outcome)

    def wait(self):
        return self.outcomes.get(timeout=TIMEOUT)


def product_runtime(directory, provider, assets, candidate, *, text="PROBE_LOAD_SKILL", db_path=None):
    convergence = directory / "convergence.yml"
    convergence.write_text(convergence_patch_text(), encoding="utf-8")
    env = environment(directory, provider)
    runtime = DshRuntime(DshRuntimeConfig(
        home_root=(directory / "homes").resolve(),
        dsh_bin=Path(candidate).resolve(strict=True),
        patches=(convergence, assets.patch),
        profile_root=assets.root,
        db_path=db_path,
        env={
            "PATH": env["PATH"],
            "DEEPSEEK_API_KEY": env["DEEPSEEK_API_KEY"],
            "DEEPSEEK_BASE_URL": env["DEEPSEEK_BASE_URL"],
        },
        initialize_timeout_seconds=TIMEOUT,
        request_timeout_seconds=TIMEOUT,
        shutdown_timeout_seconds=5,
        cancel_timeout_seconds=5,
        run_timeout_seconds=60,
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
                "candidates": [PROFILE_SKILL_NAME],
                "selected": None,
                "versions": {PROFILE_SKILL_NAME: "1"},
            },
        }},
    )
    return runtime, request


def test_real_product_learning_profile_adapter():
    candidate = os.environ.get("ZHIFAN_EXPERIMENT_DSH")
    if not candidate:
        pytest.skip("Set ZHIFAN_EXPERIMENT_DSH to a locked real DSH executable to opt in")
    assert {name for _, name in socket.if_nameindex()} == {"lo"}, "Run in a loopback-only network namespace"
    output = os.environ.get("ZHIFAN_EXPERIMENT_OUTPUT")
    assert output, "Set ZHIFAN_EXPERIMENT_OUTPUT to a new directory under this worktree's .logs"
    directory = Path(output).resolve() / "product-adapter"
    assert directory.is_relative_to(ROOT / ".logs")
    directory.mkdir(parents=True, mode=0o700)
    assets = materialize_learning_profile(directory / "profile")

    with fake_provider(directory) as provider:
        provider.skill_name = PROFILE_SKILL_NAME
        runtime, request = product_runtime(directory, provider, assets, candidate)
        recorder = AdapterRecorder()
        handle = runtime.start(request, recorder)
        outcome = recorder.wait()
        runtime.close(handle, timeout_seconds=5)

    bodies = wire_bodies(provider)
    assert outcome.finish_reason is FinishReason.COMPLETED
    assert len(bodies) == 2
    assert all(tool_names(body) == {"skill"} for body in bodies)
    assert all("dsh_session_log" not in body and "dsh_plugin_packages" not in body for body in bodies)
    assert contains(bodies[0]["system"], "你是「知返」的学习助手")
    assert contains(bodies[0]["system"], "Learning Profile")
    skill_marker = skill_body(PROFILE_SKILL_NAME).splitlines()[0]
    assert not contains(bodies[0], skill_marker)
    assert contains(bodies[1], skill_marker)
    assert any(draft.type is EventType.TOOL_PROPOSED and draft.payload.get("tool") == "skill"
               for draft in recorder.events)
    assert not (directory / "homes" / "run-product").exists()


def start_mcp_run(
    directory: Path, runtime: DshRuntime, request: RuntimeStartRequest,
    *, selected_tools=None, context=None, wait=True, authorized=None,
):
    db_path = directory / "index" / "zhifan.sqlite3"
    init_database(db_path)
    store = build_store(db_path)
    catalog = build_default_catalog()
    runs = RunService(store, tool_catalog=catalog)
    conversation = ConversationService(store).create(title="MCP domain read")
    selected = tuple(spec.name for spec in catalog.all() if spec.risk is ToolRisk.READ)
    if authorized is None:
        authorized = MaterialContext(
            document_id="doc-a", learning_unit_id="unit-a", content_revision_id="rev-a",
            document_title="Document A", unit_title="Unit A", excerpt="AUTHORIZED_EXCERPT_A",
            char_count=19, truncated=False, unit_status="RESOLVED", fingerprint="fingerprint-a",
        )
    record = runs.create_run(
        conversation_id=conversation.id,
        user_input=request.user_input,
        runtime_kind="dsh",
        config=request.config,
        context={**request.context, **(context or {})},
        selected_tools=selected if selected_tools is None else selected_tools,
        authorized_material=authorized,
    )
    record = runs.start_run(record.id, adapter=runtime, conversation=())
    if wait:
        record = wait_for_run(runs, record.id, {"completed", "failed", "cancelled", "interrupted"})
    return runs, store, record, authorized


def wait_for_run(runs, run_id, states):
    deadline = monotonic() + TIMEOUT
    while monotonic() < deadline:
        record = runs.get_run(run_id)
        if record.state in states:
            return record
        if record.state in {"failed", "cancelled", "interrupted"}:
            break
        time.sleep(0.02)
    raise AssertionError(f"Run did not reach {states}: {runs.get_run(run_id)}")


def test_real_product_learning_profile_mcp_domain_read():
    candidate = os.environ.get("ZHIFAN_EXPERIMENT_DSH")
    if not candidate:
        pytest.skip("Set ZHIFAN_EXPERIMENT_DSH to a locked real DSH executable to opt in")
    assert {name for _, name in socket.if_nameindex()} == {"lo"}, "Run in a loopback-only network namespace"
    output = os.environ.get("ZHIFAN_EXPERIMENT_OUTPUT")
    assert output, "Set ZHIFAN_EXPERIMENT_OUTPUT to a new directory under this worktree's .logs"
    directory = Path(output).resolve() / "product-mcp"
    assert directory.is_relative_to(ROOT / ".logs")
    directory.mkdir(parents=True, mode=0o700)
    assets = materialize_learning_profile(directory / "profile")
    db_path = directory / "index" / "zhifan.sqlite3"

    with fake_provider(directory) as provider:
        provider.material_args = {"documentId": "doc-a", "unitId": "unit-a"}
        runtime, request = product_runtime(
            directory, provider, assets, candidate, text="PROBE_READ_UNIT", db_path=db_path,
        )
        runs, store, settled, authorized = start_mcp_run(directory, runtime, request)
        events = store.list_events(settled.id)

    bodies = wire_bodies(provider)
    assert settled.state == "completed"
    assert len(bodies) == 2
    assert all(
        tool_names(body)
        == {
            "skill",
            "mcp__zhifan__attempt_detail",
            "mcp__zhifan__attempt_search",
            "mcp__zhifan__document_read_unit",
        }
        for body in bodies
    )
    assert all("dsh_session_log" not in body and "dsh_plugin_packages" not in body for body in bodies)
    assert not contains(bodies[0], authorized.excerpt)
    assert contains(bodies[1], authorized.excerpt)
    assert any(event.type == "tool_proposed" and event.payload.get("tool") == "mcp__zhifan__document_read_unit"
               for event in events)
    assert any(event.type == "tool_result" and event.payload.get("tool") == "mcp__zhifan__document_read_unit"
               for event in events)
    assert not any((directory / "homes").iterdir())


def write_probe_directory(scenario):
    candidate = os.environ.get("ZHIFAN_EXPERIMENT_DSH")
    if not candidate:
        pytest.skip("Set ZHIFAN_EXPERIMENT_DSH to a locked real DSH executable to opt in")
    assert {name for _, name in socket.if_nameindex()} == {"lo"}
    directory = Path(os.environ["ZHIFAN_EXPERIMENT_OUTPUT"]).resolve() / scenario
    assert directory.is_relative_to(ROOT / ".logs")
    directory.mkdir(parents=True, mode=0o700)
    return candidate, directory


@pytest.mark.parametrize("repeat", [False, True])
def test_real_dsh_artifact_call_commits_once(repeat):
    candidate, directory = write_probe_directory(f"product-mcp-artifact-{repeat}")
    db_path = directory / "index" / "zhifan.sqlite3"
    assets = materialize_learning_profile(directory / "profile")
    tool = "mcp__zhifan__artifact_create"
    arguments = {"title": "Synthetic artifact", "blocks": [{
        "id": "heading", "component": "markdown", "props": {"text": "Practice"},
    }]}
    with fake_provider(directory) as provider:
        provider.domain_calls = [("call_artifact", tool, arguments)] * (2 if repeat else 1)
        runtime, request = product_runtime(
            directory, provider, assets, candidate, text="PROBE_WRITE", db_path=db_path,
        )
        _, store, settled, _ = start_mcp_run(
            directory, runtime, request,
            selected_tools=("artifact.create", "note.create", "note.patch"),
        )

    bodies = wire_bodies(provider)
    assert settled.state == ("failed" if repeat else "completed"), settled.error_message
    if repeat:
        assert "duplicate tool call id" in settled.error_message
    assert all(tool_names(body) == {
        "skill", tool, "mcp__zhifan__note_create", "mcp__zhifan__note_patch",
    } for body in bodies)
    assert contains(bodies[0]["system"], f"`{tool}`")
    events = store.list_events(settled.id)
    artifact, = [event.payload for event in events if event.type == EventType.ARTIFACT_READY]
    assert [event.type for event in events].count(EventType.TERMINAL) == 1
    stored = artifact_service.get_artifact(artifact["artifactId"], db_path=db_path)
    assert stored["title"] == arguments["title"]
    results = [event.payload for event in events if event.type == EventType.TOOL_RESULT]
    assert len(results) == (2 if repeat else 1)
    assert all(result["ok"] and contains(result, artifact["artifactId"]) for result in results)
    ready = next(event for event in events if event.type == EventType.ARTIFACT_READY)
    first_result = next(event for event in events if event.type == EventType.TOOL_RESULT)
    assert ready.seq < first_result.seq
    assert len(bodies) == (1 if repeat else 2)
    if not repeat:
        assert contains(bodies[1], artifact["artifactId"])


@pytest.mark.parametrize("decision", ["create", "confirm", "reject", "cancel", "stale"])
def test_real_dsh_note_confirmation_uses_the_live_run(decision):
    candidate, directory = write_probe_directory(f"product-mcp-note-{decision}")
    db_path = directory / "index" / "zhifan.sqlite3"
    assets = materialize_learning_profile(directory / "profile")
    init_database(db_path)
    note_id = "note-probe"
    creating = decision == "create"
    if creating:
        spec = "note.create"
        arguments = {"title": "Proposed note", "body": "Synthetic draft"}
    else:
        spec = "note.patch"
        note_service.create_note(db_path=db_path, title="Original note", note_id=note_id)
        arguments = {"noteId": note_id, "expectedRevision": 1, "patch": {"title": "Proposed note"}}
    tool = f"mcp__zhifan__{spec.replace('.', '_')}"
    with fake_provider(directory) as provider:
        provider.domain_calls = [("call_note", tool, arguments)]
        runtime, request = product_runtime(
            directory, provider, assets, candidate, text="PROBE_WRITE", db_path=db_path,
        )
        runs, store, record, _ = start_mcp_run(
            directory, runtime, request, selected_tools=(spec,), wait=False,
            context={"learningContext": {"stamp": {"noteId": note_id, "noteRevision": 1}}},
        )
        try:
            wait_for_run(runs, record.id, {"awaiting_confirmation"})
            action, = [event.payload for event in store.list_events(record.id)
                       if event.type == EventType.TOOL_PROPOSED and "actionId" in event.payload]
            if creating:
                assert note_service.list_notes(db_path=db_path)["total"] == 0
                assert "target" not in action
            else:
                assert note_service.get_note(db_path=db_path, note_id=note_id)["revision"] == 1
                assert action["target"] == {"resourceId": note_id, "expectedRevision": 1}
            assert len(wire_bodies(provider)) == 1
            dispatcher = ActionDispatcher(
                store=store, runs=runs, catalog=build_default_catalog(),
                authorizations=AuthorizationService(store), context=ToolContext(db_path=db_path),
            )
            scope = {"run_id": record.id, "conversation_id": record.conversation_id}
            if decision == "cancel":
                runs.cancel(record.id)
            elif decision == "reject":
                dispatcher.reject(action["actionId"], **scope)
            else:
                with pytest.raises(ActionNotFound):
                    dispatcher.confirm(
                        action["actionId"], run_id=record.id, conversation_id="another-conversation",
                    )
                if decision == "stale":
                    note_service.update_note(
                        db_path=db_path, note_id=note_id, expected_revision=1,
                        title="Newer learner edit", idempotency_key="learner-edit",
                    )
                dispatcher.confirm(action["actionId"], **scope)
            wait_for_run(runs, record.id, {"cancelled" if decision == "cancel" else "completed"})
        finally:
            runs.cancel(record.id)

    saved, = note_service.list_notes(db_path=db_path)["items"]
    assert saved["title"] == {
        "create": "Proposed note", "confirm": "Proposed note", "reject": "Original note",
        "cancel": "Original note", "stale": "Newer learner edit",
    }[decision]
    assert saved["revision"] == (2 if decision in {"confirm", "stale"} else 1)
    events = store.list_events(record.id)
    assert [event.type for event in events].count(EventType.TERMINAL) == 1
    assert len(wire_bodies(provider)) == (1 if decision == "cancel" else 2)
    assert not any((directory / "homes").iterdir())


def test_real_product_learning_profile_mcp_activation_failure_sends_no_model_request():
    candidate = os.environ.get("ZHIFAN_EXPERIMENT_DSH")
    if not candidate:
        pytest.skip("Set ZHIFAN_EXPERIMENT_DSH to a locked real DSH executable to opt in")
    assert {name for _, name in socket.if_nameindex()} == {"lo"}, "Run in a loopback-only network namespace"
    output = os.environ.get("ZHIFAN_EXPERIMENT_OUTPUT")
    assert output, "Set ZHIFAN_EXPERIMENT_OUTPUT to a new directory under this worktree's .logs"
    directory = Path(output).resolve() / "product-mcp-failure"
    assert directory.is_relative_to(ROOT / ".logs")
    directory.mkdir(parents=True, mode=0o700)
    assets = materialize_learning_profile(directory / "profile")

    with fake_provider(directory) as provider:
        runtime, request = product_runtime(
            directory, provider, assets, candidate, text="PROBE_READ_UNIT",
            db_path=directory / "missing.sqlite3",
        )
        _runs, _store, settled, _authorized = start_mcp_run(directory, runtime, request)

    assert settled.state == "failed"
    assert settled.error_code == "MODEL_NOT_CONFIGURED"
    assert not provider.trace.exists()


def test_real_product_learning_profile_activation_failure_sends_no_model_request():
    candidate = os.environ.get("ZHIFAN_EXPERIMENT_DSH")
    if not candidate:
        pytest.skip("Set ZHIFAN_EXPERIMENT_DSH to a locked real DSH executable to opt in")
    assert {name for _, name in socket.if_nameindex()} == {"lo"}, "Run in a loopback-only network namespace"
    output = os.environ.get("ZHIFAN_EXPERIMENT_OUTPUT")
    assert output, "Set ZHIFAN_EXPERIMENT_OUTPUT to a new directory under this worktree's .logs"
    directory = Path(output).resolve() / "product-activation-failure"
    assert directory.is_relative_to(ROOT / ".logs")
    directory.mkdir(parents=True, mode=0o700)
    assets = materialize_learning_profile(directory / "profile")
    assets.plugin.write_text(
        "export const name = 'zhifan-learning-profile'\n"
        "export function apply() { throw new Error('deliberate product activation failure') }\n",
        encoding="utf-8",
    )

    with fake_provider(directory) as provider:
        runtime, request = product_runtime(directory, provider, assets, candidate)
        with pytest.raises(RuntimeStartError) as excinfo:
            runtime.start(request, AdapterRecorder())

    assert excinfo.value.code == "MODEL_NOT_CONFIGURED"
    assert not provider.trace.exists()
