#!/usr/bin/env python3
"""A stand-in DSH runtime for adapter tests.

It speaks the same stdio protocol as ``dsh --profile sdk`` (newline-delimited
JSON-RPC 2.0), accepts the same launch arguments and requires ``DSH_HOME``, so
the adapter under test runs its real spawn/handshake/notification/kill paths
without the SDK, a model or a credential.

Behaviour is selected with ``FAKE_DSH_MODE``:

``ok``                 two text deltas, a tool call/result pair, provider usage
                       on ``assistant/message.usage`` (the live shape),
                       ``turn/end`` completed, then ``session.status`` idle
``tool_error``        same turn, but the tool result message carries
                       ``isError = true`` (the live failure shape)
``message_only``      no deltas: only ``assistant/message`` (final-text path)
``missing_credential`` ``turn/end`` with ``error.code = MISSING_CREDENTIAL``
``auth401``           ``turn/end`` in the llm-pi-ai shape: code ``AUTH`` plus a
                       ``"401: {…}"`` message and no structured status field
``unreachable``       ``turn/end`` with a transport failure message and no code
``model_unknown``     ``initialize`` answers with a JSON-RPC error, the way
                       llm-pi-ai rejects a model that is not in its catalog
``hang``              replies to the prompt then never goes idle (cancel test)
``crash``             exits 1 right after the prompt acknowledgement
``pollute``           writes a non-JSON line to stdout before answering
``approval``          sends an ``approval/request`` server request mid-turn and
                       records the client's answer in ``$FAKE_DSH_LOG``
``profile_skill``     same turn, but the tool is the controlled native ``skill``
``profile_mcp``       same turn, but the tool is the controlled MCP unit read
``profile_not_ready`` ``initialize`` succeeds without a Learning Profile receipt
``mcp_not_ready``     ``initialize`` succeeds without an MCP readiness receipt
"""

from __future__ import annotations

import contextlib
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

MODE = os.environ.get("FAKE_DSH_MODE", "ok")
LOG = os.environ.get("FAKE_DSH_LOG")
SESSION = "unset"  # adopted from the session/prompt the adapter sends


def note(message: str) -> None:
    if LOG:
        with open(LOG, "a", encoding="utf-8", newline="\n") as handle:
            handle.write(message + "\n")


def write_frame(payload: dict) -> None:
    sys.stdout.write(json.dumps(payload, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def result(request_id, payload) -> None:
    write_frame({"jsonrpc": "2.0", "id": request_id, "result": payload})


def error(request_id, code, message) -> None:
    write_frame(
        {"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}}
    )


def notify(method: str, params: dict) -> None:
    write_frame({"jsonrpc": "2.0", "method": method, "params": params})


def event(event_type: str, seq: int, data: dict) -> None:
    notify(
        "session.event",
        {"sessionId": SESSION, "event": {"type": event_type, "seq": seq, "time": 1, "data": data}},
    )


def status(value: str) -> None:
    notify("session.status", {"sessionId": SESSION, "status": value})


def gateway_post(url: str, session_id: str) -> tuple[int | None, dict]:
    payload = {
        "model": os.environ.get("STUB_DSH_GATEWAY_MODEL", "fixture-model"),
        "messages": [{"role": "user", "content": "fixture gateway replay"}],
        "tools": [
            {
                "type": "function",
                "function": {
                    "name": "document_list",
                    "parameters": {"type": "object", "properties": {}},
                },
            }
        ],
        "stream": False,
    }
    request = urllib.request.Request(
        url,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "X-Magpie-Session": session_id,
            "x-opencode-session": session_id,
        },
        method="POST",
    )
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(request, timeout=15) as response:
            body = json.loads(response.read().decode("utf-8"))
            return int(response.status), body if isinstance(body, dict) else {}
    except urllib.error.HTTPError as exc:
        try:
            body = json.loads(exc.read().decode("utf-8"))
        except (ValueError, OSError):
            body = {}
        return int(exc.code), body if isinstance(body, dict) else {}
    except (urllib.error.URLError, TimeoutError, OSError, ValueError):
        return None, {}


def emit_gateway_turn(session_id: str) -> None:
    seq = 1

    def emit(event_type: str, data: dict) -> None:
        nonlocal seq
        event(event_type, seq, data)
        seq += 1

    url = os.environ.get("STUB_DSH_GATEWAY_URL", "")
    retries = int(os.environ.get("STUB_DSH_GATEWAY_RETRIES", "1"))
    max_steps = int(os.environ.get("STUB_DSH_GATEWAY_MAX_STEPS", "4"))
    emit("turn/start", {"turn": 1})
    if not url:
        emit(
            "turn/end",
            {
                "turn": 1,
                "reason": {
                    "kind": "error",
                    "error": {
                        "code": "PROVIDER_UNAVAILABLE",
                        "message": "gateway URL missing",
                    },
                },
            },
        )
        return
    for step in range(1, max_steps + 1):
        emit("step/start", {"turn": 1, "step": step})
        status_code: int | None = None
        body: dict = {}
        for _attempt in range(retries + 1):
            status_code, body = gateway_post(url, session_id)
            if status_code is not None and 200 <= status_code < 300:
                break
        if status_code is None or not 200 <= status_code < 300:
            emit(
                "turn/end",
                {
                    "turn": 1,
                    "reason": {
                        "kind": "error",
                        "error": {
                            "code": "PROVIDER_UNAVAILABLE",
                            "message": f"gateway HTTP {status_code}",
                        },
                    },
                },
            )
            return
        choices = body.get("choices")
        first_choice = choices[0] if isinstance(choices, list) and choices else {}
        message = first_choice.get("message") if isinstance(first_choice, dict) else {}
        if not isinstance(message, dict):
            message = {}
        content = message.get("content")
        blocks: list[dict] = []
        if isinstance(content, str) and content:
            blocks = [{"type": "text", "text": content}]
        message_payload: dict[str, object] = {
            "turn": 1,
            "step": step,
            "message": {"role": "assistant", "content": blocks},
        }
        usage = body.get("usage")
        if isinstance(usage, dict):
            measured: dict[str, int] = {}
            for source_key, target_key in (
                ("prompt_tokens", "inputTokens"),
                ("completion_tokens", "outputTokens"),
                ("total_tokens", "totalTokens"),
            ):
                value = usage.get(source_key)
                if (
                    isinstance(value, int)
                    and not isinstance(value, bool)
                    and value >= 0
                ):
                    measured[target_key] = value
            if measured:
                message_payload["usage"] = measured
        emit("assistant/message", message_payload)
        tool_calls = message.get("tool_calls")
        if isinstance(tool_calls, list) and tool_calls:
            for call in tool_calls:
                if not isinstance(call, dict):
                    continue
                call_id = str(call.get("id") or f"call-{step}")
                raw_function = call.get("function")
                function = raw_function if isinstance(raw_function, dict) else {}
                name = str(function.get("name") or "document_list")
                raw_arguments = function.get("arguments")
                arguments = (
                    raw_arguments
                    if isinstance(raw_arguments, str)
                    else json.dumps(raw_arguments or {}, ensure_ascii=False)
                )
                emit(
                    "tool/call",
                    {
                        "turn": 1,
                        "step": step,
                        "callId": call_id,
                        "name": name,
                        "arguments": arguments,
                    },
                )
                emit(
                    "tool/result",
                    {
                        "turn": 1,
                        "step": step,
                        "message": {
                            "id": f"tool-{step}-{call_id}",
                            "role": "tool",
                            "toolCallId": call_id,
                            "content": [{"type": "text", "text": "{}"}],
                            "isError": False,
                        },
                    },
                )
            emit("step/end", {"turn": 1, "step": step})
            continue
        emit("step/end", {"turn": 1, "step": step})
        emit("turn/end", {"turn": 1, "reason": {"kind": "completed"}})
        return
    emit(
        "turn/end",
        {
            "turn": 1,
            "reason": {
                "kind": "error",
                "error": {
                    "code": "PROVIDER_UNAVAILABLE",
                    "message": "gateway replay exceeded step budget",
                },
            },
        },
    )


def emit_turn(with_deltas: bool = True) -> None:
    event("agent/inbox/spliced", 1, {"target": SESSION, "start": 0, "inserted": [{"id": "m-1"}]})
    event("turn/start", 2, {"turn": 1})
    event("step/start", 3, {"turn": 1, "step": 1})
    event("system/message", 4, {"turn": 1, "step": 1, "message": {"role": "system", "content": []}})
    event("user/message", 5, {"role": "user", "content": [{"type": "text", "text": "ping"}]})
    event("request/header", 6, {"config": {"provider": "deepseek-official", "model": "fake"}})
    event("request/context", 7, {"provider": "deepseek-official", "model": "fake"})
    if with_deltas:
        event(
            "assistant/attempt",
            8,
            {
                "turn": 1,
                "step": 1,
                "stream": [
                    {"type": "chunk", "chunk": {"type": "text", "text": "二分"}},
                    {"type": "chunk", "chunk": {"type": "text", "text": "查找"}},
                ],
            },
        )
    message_payload: dict[str, object] = {
        "turn": 1,
        "message": {"role": "assistant", "content": [{"type": "text", "text": "二分查找"}]},
    }
    if MODE in {"ok", "tool_error", "profile_skill", "profile_mcp"}:
        # Live DSH shape: a real session reports the step's provider usage on the
        # committed assistant message, spelled ``inputTokens``/``outputTokens``/
        # ``totalTokens``. The fake used to emit a separate ``llm/usage`` event
        # with snake_case keys, which let the adapter and the accounting read a
        # shape no provider ever sends.
        message_payload["usage"] = {
            "inputTokens": 10,
            "outputTokens": 3,
            "totalTokens": 15,
            # A cached prompt token is still part of the prompt; accounting adds
            # it, so this fixture's prompt comes out as 12.
            "cacheReadTokens": 2,
        }
    event("assistant/message", 9, message_payload)
    if MODE in {"ok", "tool_error", "profile_skill", "profile_mcp"}:
        # Live DSH shapes (dsh-session): the call carries ``callId``/``name``/
        # ``arguments``; the answer is a first-class tool-role message whose call
        # id, failure flag and model-facing text live inside ``message`` — there
        # is no top-level ``callId``/``name``/``result``.
        event(
            "tool/call",
            10,
            {"turn": 1, "step": 1, "callId": "c-1", "name": (
                "mcp__zhifan__document_read_unit" if MODE == "profile_mcp"
                else "skill" if MODE == "profile_skill" else "document_list"
            ), "arguments": "{}"},
        )
        event(
            "tool/result",
            11,
            {
                "turn": 1,
                "step": 1,
                "message": {
                    "id": "m-tool-1",
                    "role": "tool",
                    "source": {"kind": "tool", "callId": "c-1"},
                    "toolCallId": "c-1",
                    "content": [{"type": "text", "text": '{"documents": [], "total": 0}'}],
                    "isError": MODE == "tool_error",
                },
            },
        )
    if MODE == "approval":
        request_id = "srv-approval-1"
        write_frame(
            {
                "jsonrpc": "2.0",
                "id": request_id,
                "method": "approval/request",
                "params": {"sessionId": SESSION, "toolName": "document_list", "reason": "test"},
            }
        )
        answer = json.loads(sys.stdin.readline() or "{}")
        note("approval_answer=" + json.dumps(answer.get("result"), ensure_ascii=False))
    if MODE == "auth401":
        event(
            "turn/end",
            13,
            {
                "turn": 1,
                "reason": {
                    "kind": "error",
                    "error": {
                        "code": "AUTH",
                        "message": (
                            '401: {"code":null,"message":"the API key is not an '
                            'enabled magpie gateway key","param":null,'
                            '"type":"authentication_error"}'
                        ),
                    },
                },
            },
        )
    elif MODE == "unreachable":
        event(
            "turn/end",
            13,
            {
                "turn": 1,
                "reason": {
                    "kind": "error",
                    "error": {
                        "message": "fetch failed: connect ECONNREFUSED 192.168.1.173:3425",
                    },
                },
            },
        )
    elif MODE == "missing_credential":
        event(
            "turn/end",
            13,
            {
                "turn": 1,
                "reason": {
                    "kind": "error",
                    "error": {"code": "MISSING_CREDENTIAL", "message": "no API key"},
                },
            },
        )
    else:
        event("turn/end", 13, {"turn": 1, "reason": {"kind": "completed"}})
    event("step/end", 14, {"turn": 1, "step": 1})



def mcp_tool_call(tool: str, arguments: dict) -> tuple[bool, str]:
    config_path = os.environ.get("ZHIFAN_MCP_CONFIG")
    if not config_path:
        return True, "missing mcp config"
    python = os.environ.get("STUB_DSH_MCP_PYTHON", sys.executable)
    cwd = os.environ.get("STUB_DSH_MCP_BACKEND")
    env = {**os.environ, "ZHIFAN_MCP_CONFIG": config_path}
    proc = subprocess.Popen(
        [python, "-m", "app.services.agent.mcp_stdio"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        bufsize=1,
        cwd=cwd,
        env=env,
    )

    def send(message: dict) -> None:
        assert proc.stdin is not None
        proc.stdin.write(json.dumps(message, ensure_ascii=False) + "\n")
        proc.stdin.flush()

    def read() -> dict:
        assert proc.stdout is not None
        line = proc.stdout.readline()
        if not line:
            return {}
        try:
            value = json.loads(line)
        except ValueError:
            return {}
        return value if isinstance(value, dict) else {}

    try:
        send({
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "fake-dsh", "version": "0"},
            },
        })
        read()
        send({"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}})
        send({
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {"name": tool, "arguments": arguments},
        })
        response = read()
        result = response.get("result")
        if not isinstance(result, dict):
            error = response.get("error")
            return True, json.dumps(error or {"error": "no response"}, ensure_ascii=False)
        content = result.get("content")
        parts = []
        if isinstance(content, list):
            for block in content:
                if isinstance(block, dict) and isinstance(block.get("text"), str):
                    parts.append(block["text"])
        text = "".join(parts) or json.dumps(result, ensure_ascii=False)
        return bool(result.get("isError")), text
    finally:
        if proc.stdin is not None:
            with contextlib.suppress(Exception):
                proc.stdin.close()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)



def emit_mcp_call_turn() -> None:
    seq = 1

    def emit(event_type: str, data: dict) -> None:
        nonlocal seq
        event(event_type, seq, data)
        seq += 1

    tool = os.environ.get("STUB_DSH_MCP_TOOL", "note_create")
    try:
        arguments = json.loads(os.environ.get("STUB_DSH_MCP_ARGS", "{}"))
    except ValueError:
        arguments = {}
    call_id = os.environ.get("STUB_DSH_MCP_CALL_ID", "call-1")
    emit("turn/start", {"turn": 1})
    emit("step/start", {"turn": 1, "step": 1})
    emit("tool/call", {
        "turn": 1,
        "step": 1,
        "callId": call_id,
        "name": f"mcp__zhifan__{tool}",
        "arguments": json.dumps(arguments, ensure_ascii=False),
    })
    is_error, text = mcp_tool_call(tool, arguments)
    emit("tool/result", {
        "turn": 1,
        "step": 1,
        "message": {
            "id": "m-tool-1",
            "role": "tool",
            "toolCallId": call_id,
            "content": [{"type": "text", "text": text}],
            "isError": is_error,
        },
    })
    final = os.environ.get("STUB_DSH_MCP_FINAL", "已完成。")
    emit("assistant/message", {
        "turn": 1,
        "step": 1,
        "message": {"role": "assistant", "content": [{"type": "text", "text": final}]},
        "usage": {"inputTokens": 10, "outputTokens": 3, "totalTokens": 13},
    })
    emit("turn/end", {"turn": 1, "reason": {"kind": "completed"}})
    emit("step/end", {"turn": 1, "step": 1})


def main(argv: list[str]) -> int:
    # The adapter speaks UTF-8 over the pipe and decodes with encoding="utf-8".
    # Python's console streams use the locale encoding instead (cp1252, cp936,
    # ...) and translate newlines, so pin both streams before any frame is
    # written: otherwise the non-ASCII payload either raises on encode or
    # arrives as mojibake on Windows.
    for stream in (sys.stdin, sys.stdout):
        stream.reconfigure(encoding="utf-8")
    sys.stdout.reconfigure(newline="\n")
    profile = None
    patches: list[str] = []
    index = 0
    while index < len(argv):
        arg = argv[index]
        if arg == "--profile" and index + 1 < len(argv):
            profile = argv[index + 1]
            index += 2
            continue
        if arg == "--patch" and index + 1 < len(argv):
            patches.append(argv[index + 1])
            index += 2
            continue
        index += 1
    home = os.environ.get("DSH_HOME", "")
    note(f"launch profile={profile} patches={len(patches)} home={home}")
    # One line per patch with the raw path. A list repr escapes Windows
    # backslashes (and the home path is never repr-ed), so the launch line
    # cannot be compared against a real path.
    for patch in patches:
        note(f"patch={patch}")
    if not home:
        sys.stderr.write("fake-dsh: DSH_HOME is required\n")
        return 2
    if profile != "sdk":
        sys.stderr.write(f"fake-dsh: unsupported profile {profile!r}\n")
        return 2
    for patch in patches:
        if not os.path.isfile(patch):
            sys.stderr.write(f"fake-dsh: missing patch {patch}\n")
            return 2
    # Test-only capture (QA-COACH-EVAL-02): the *content* of every --patch file
    # exactly as the launch saw it. The DSH trusted layer is that YAML overlay, so
    # a wiring test has to read the bytes, not the flags. Unset = no behaviour
    # change.
    prompt_log = os.environ.get("STUB_DSH_PROMPT_LOG")
    if prompt_log:
        records = []
        for patch in patches:
            try:
                text = Path(patch).read_text(encoding="utf-8")
            except OSError:
                text = ""
            records.append({"path": patch, "text": text})
        with open(prompt_log, "a", encoding="utf-8", newline="\n") as handle:
            handle.write(json.dumps({"method": "launch/patches", "patches": records},
                                    ensure_ascii=False) + "\n")

    if MODE == "pollute":
        sys.stdout.write("this line is not a JSON-RPC frame\n")
        sys.stdout.flush()

    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            message = json.loads(line)
        except json.JSONDecodeError:
            sys.stderr.write("fake-dsh: bad client frame\n")
            continue
        method = message.get("method")
        request_id = message.get("id")
        if method == "initialize":
            if MODE == "model_unknown":
                error(
                    request_id,
                    -32603,
                    'pi-ai provider "magpie" has no configured model "opencode-go/nope"',
                )
                continue
            ready_path = os.environ.get("ZHIFAN_PROFILE_READY")
            if ready_path and MODE != "profile_not_ready":
                Path(ready_path).write_text(json.dumps({
                    "profileId": "zhifan-learning-v1",
                    "version": 1,
                    "pluginId": "zhifan-learning-profile",
                }), encoding="utf-8")
            mcp_config_path = os.environ.get("ZHIFAN_MCP_CONFIG")
            if mcp_config_path and MODE != "mcp_not_ready":
                config = json.loads(Path(mcp_config_path).read_text(encoding="utf-8"))
                tools = sorted(
                    name.replace(".", "_")
                    for name in config["policy"]["allowedTools"]
                )
                Path(config["readyPath"]).write_text(json.dumps({
                    "serverName": "zhifan",
                    "runId": config["runId"],
                    "tools": tools,
                }), encoding="utf-8")
            result(
                request_id,
                {
                    "serverInfo": {"name": "deepseek-harness-sdk-runtime", "version": "fake"},
                    "protocolVersion": 1,
                },
            )
            continue
        if method == "session/prompt":
            global SESSION
            params = message.get("params") or {}
            # Test-only capture (QA-COACH-EVAL-01): the prompt text is what the
            # adapter actually put on the wire, so a wiring test can read it
            # instead of trusting build_prompt(). Behavior is unchanged when the
            # variable is unset.
            prompt_log = os.environ.get("STUB_DSH_PROMPT_LOG")
            if prompt_log:
                with open(prompt_log, "a", encoding="utf-8", newline="\n") as handle:
                    handle.write(json.dumps({"method": method, "params": params},
                                            ensure_ascii=False) + "\n")
            if isinstance(params.get("sessionId"), str):
                SESSION = params["sessionId"]
            if MODE == "crash":
                result(request_id, {"messageId": "m-1"})
                sys.stdout.flush()
                sys.exit(1)
            result(request_id, {"messageId": "m-1"})
            status("running")
            if MODE == "hang":
                # Stay alive and never report idle: the test must cancel us.
                while True:
                    time.sleep(0.2)
            if MODE == "gateway_replay":
                emit_gateway_turn(SESSION)
            elif MODE == "mcp_call":
                emit_mcp_call_turn()
            else:
                emit_turn(with_deltas=MODE != "message_only")
            status("idle")
            continue
        if method == "session/wait":
            note("session_wait")
            result(request_id, {})
            continue
        if method == "shutdown":
            result(request_id, {})
            return 0
        error(request_id, -32601, f"unsupported method {method!r}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
