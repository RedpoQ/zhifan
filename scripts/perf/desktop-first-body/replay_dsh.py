#!/usr/bin/env python3
"""Controlled DSH protocol replay for desktop first-body measurements.

Speaks the pinned DSH JSON-RPC stdio protocol enough for runtime assembly and
one scripted assistant turn. Event text comes from the fixed sample, never from
a real provider or credential.
"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path


def write_frame(payload: dict[str, object]) -> None:
    sys.stdout.write(json.dumps(payload, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def result(request_id: object, payload: dict[str, object]) -> None:
    write_frame({"jsonrpc": "2.0", "id": request_id, "result": payload})


def error(request_id: object, code: int, message: str) -> None:
    write_frame(
        {"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}}
    )


def notify(method: str, params: dict[str, object]) -> None:
    write_frame({"jsonrpc": "2.0", "method": method, "params": params})


def log_event(path: Path | None, payload: dict[str, object]) -> None:
    if path is None:
        return
    record = {"mono": time.monotonic(), "epoch": time.time(), **payload}
    with path.open("a", encoding="utf-8", newline="\n") as handle:
        handle.write(json.dumps(record, ensure_ascii=False) + "\n")


def patch_paths(argv: list[str]) -> list[Path]:
    paths: list[Path] = []
    index = 0
    while index < len(argv):
        if argv[index] == "--patch" and index + 1 < len(argv):
            paths.append(Path(argv[index + 1]))
            index += 2
            continue
        index += 1
    return paths


def profile_ready(home: Path) -> None:
    receipt = os.environ.get("ZHIFAN_PROFILE_READY")
    if not receipt:
        return
    Path(receipt).write_text(
        json.dumps(
            {
                "profileId": "zhifan-learning-v1",
                "version": 1,
                "pluginId": "zhifan-learning-profile",
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )


def mcp_ready(home: Path) -> None:
    config_path = home / "zhifan-mcp-run.json"
    if not config_path.is_file():
        return
    config = json.loads(config_path.read_text(encoding="utf-8"))
    ready_path = Path(config["readyPath"])
    policy = config.get("policy") if isinstance(config.get("policy"), dict) else {}
    allowed = policy.get("allowedTools") if isinstance(policy.get("allowedTools"), list) else []
    tools = sorted(str(name).replace(".", "_") for name in allowed)
    ready_path.write_text(
        json.dumps(
            {"serverName": "zhifan", "runId": config["runId"], "tools": tools},
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )


def emit_session_event(session_id: str, seq: int, event_type: str, data: dict[str, object]) -> None:
    notify(
        "session.event",
        {
            "sessionId": session_id,
            "event": {"type": event_type, "seq": seq, "time": int(time.time() * 1000), "data": data},
        },
    )


def send_status(session_id: str, status: str) -> None:
    notify("session.status", {"sessionId": session_id, "status": status})


def emit_turn(session_id: str, spec: dict[str, object], replay_log: Path | None) -> None:
    chunks = spec.get("chunks") if isinstance(spec.get("chunks"), list) else []
    full_parts: list[str] = []
    seq = 1
    for index, item in enumerate(chunks):
        if not isinstance(item, dict):
            continue
        delay_ms = item.get("delayMs")
        if isinstance(delay_ms, (int, float)) and delay_ms > 0:
            time.sleep(delay_ms / 1000.0)
        text = item.get("text")
        if not isinstance(text, str):
            text = ""
        full_parts.append(text)
        emit_session_event(
            session_id,
            seq,
            "assistant/attempt",
            {
                "turn": 1,
                "step": 1,
                "stream": [{"type": "chunk", "chunk": {"type": "text", "text": text}}],
            },
        )
        log_event(
            replay_log,
            {"kind": "chunk", "index": index, "delayMs": delay_ms, "chars": len(text)},
        )
        seq += 1
    final_delay = spec.get("finalDelayMs")
    if isinstance(final_delay, (int, float)) and final_delay > 0:
        time.sleep(final_delay / 1000.0)
    final_text = "".join(full_parts)
    emit_session_event(
        session_id,
        seq,
        "assistant/message",
        {
            "turn": 1,
            "step": 1,
            "message": {
                "role": "assistant",
                "content": [{"type": "text", "text": final_text}],
            },
            "usage": {
                "inputTokens": 12,
                "outputTokens": 8,
                "totalTokens": 20,
            },
        },
    )
    seq += 1
    emit_session_event(
        session_id,
        seq,
        "turn/end",
        {"turn": 1, "reason": {"kind": "completed"}},
    )
    emit_session_event(
        session_id,
        seq + 1,
        "step/end",
        {"turn": 1, "step": 1},
    )
    send_status(session_id, "idle")
    log_event(replay_log, {"kind": "turn-end", "chars": len(final_text)})


def main(argv: list[str]) -> int:
    for stream in (sys.stdin, sys.stdout):
        stream.reconfigure(encoding="utf-8")
    sys.stdout.reconfigure(newline="\n")
    home = Path(os.environ.get("DSH_HOME", ""))
    if not home.is_dir():
        sys.stderr.write("replay-dsh: DSH_HOME is required\n")
        return 2
    spec_path_raw = os.environ.get("ZHIFAN_REPLAY_SPEC", "")
    spec: dict[str, object] = {}
    if spec_path_raw:
        spec = json.loads(Path(spec_path_raw).read_text(encoding="utf-8"))
    replay_log_raw = os.environ.get("ZHIFAN_REPLAY_LOG", "")
    replay_log = Path(replay_log_raw) if replay_log_raw else None
    log_event(
        replay_log,
        {
            "kind": "start",
            "argv": argv[1:],
            "patches": [str(item) for item in patch_paths(argv)],
            "spec": spec_path_raw,
        },
    )
    session_id = "replay-session"
    for line in sys.stdin:
        text = line.strip()
        if not text:
            continue
        try:
            message = json.loads(text)
        except json.JSONDecodeError:
            sys.stderr.write("replay-dsh: invalid client frame\n")
            continue
        method = message.get("method")
        request_id = message.get("id")
        if method == "initialize":
            profile_ready(home)
            mcp_ready(home)
            log_event(replay_log, {"kind": "initialize"})
            result(
                request_id,
                {
                    "serverInfo": {"name": "zhifan-replay-dsh", "version": "0.2.1-rc.5"},
                    "protocolVersion": 1,
                },
            )
            continue
        if method == "session/prompt":
            params = message.get("params") if isinstance(message.get("params"), dict) else {}
            if isinstance(params.get("sessionId"), str):
                session_id = params["sessionId"]
            log_event(replay_log, {"kind": "prompt", "sessionId": session_id})
            result(request_id, {"messageId": "m-1"})
            send_status(session_id, "running")
            emit_turn(session_id, spec, replay_log)
            continue
        if method == "session/wait":
            log_event(replay_log, {"kind": "session-wait"})
            result(request_id, {})
            continue
        if method == "shutdown":
            log_event(replay_log, {"kind": "shutdown"})
            result(request_id, {})
            return 0
        error(request_id, -32601, f"unsupported method {method!r}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
