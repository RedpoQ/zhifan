#!/usr/bin/env python3
"""Transparent IPC worker proxy that records NDJSON boundary timings.

The desktop host launches this file as its ZHIFAN_PYTHON. It relays bytes
between the host and the real app.ipc_worker and writes frame metadata to the
observation JSONL file without changing protocol frames or request bodies.
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

MAX_BODY_PARSE_BYTES = 4 * 1024 * 1024


def stamps() -> dict[str, object]:
    return {"monoMs": time.monotonic() * 1000.0, "epochMs": time.time() * 1000.0}


def encoder(payload: dict[str, object]) -> str:
    return json.dumps(payload, ensure_ascii=False) + "\n"


def summarize_call(message: dict[str, Any]) -> dict[str, object]:
    query = message.get("query")
    query_keys = sorted(str(key) for key in query) if isinstance(query, dict) else []
    body_summary: dict[str, object] = {}
    input_sha256 = None
    input_chars = None
    if isinstance(message.get("json"), dict):
        body = message["json"]
        body_summary["jsonKeys"] = sorted(str(key) for key in body)
        input_text = body.get("input")
        if isinstance(input_text, str):
            input_sha256 = hashlib.sha256(input_text.encode("utf-8")).hexdigest()
            input_chars = len(input_text)
    if isinstance(message.get("form"), dict):
        body_summary["formKeys"] = sorted(str(key) for key in message["form"])
    summary: dict[str, object] = {
        "op": "call",
        "id": message.get("id"),
        "method": message.get("method"),
        "path": message.get("path"),
        "queryKeys": query_keys,
        "timeoutMs": message.get("timeoutMs"),
        "bodySummary": body_summary,
    }
    if input_sha256 is not None:
        summary["inputSha256"] = input_sha256
        summary["inputChars"] = input_chars
    return summary


def parse_body(body: object, encoding: object) -> object:
    if not isinstance(body, str) or encoding == "base64":
        return None
    if len(body.encode("utf-8", "replace")) > MAX_BODY_PARSE_BYTES:
        return None
    try:
        return json.loads(body)
    except ValueError:
        return None


def summarize_result(message: dict[str, Any]) -> dict[str, object]:
    summary: dict[str, object] = {
        "op": message.get("op"),
        "id": message.get("id"),
        "status": message.get("status"),
    }
    if message.get("op") == "error":
        err = message.get("error") if isinstance(message.get("error"), dict) else {}
        summary["code"] = err.get("code")
        return summary
    parsed = parse_body(message.get("body"), message.get("encoding"))
    if isinstance(parsed, dict):
        if isinstance(parsed.get("runId"), str):
            summary["runId"] = parsed["runId"]
        if isinstance(parsed.get("createdAt"), str):
            summary["createdAt"] = parsed["createdAt"]
        if isinstance(parsed.get("state"), str):
            summary["state"] = parsed["state"]
        if isinstance(parsed.get("events"), list):
            events: list[dict[str, object]] = []
            texts: list[str] = []
            for event in parsed["events"]:
                if not isinstance(event, dict):
                    continue
                payload = event.get("payload") if isinstance(event.get("payload"), dict) else {}
                entry: dict[str, object] = {
                    "seq": event.get("seq"),
                    "type": event.get("type"),
                    "timestamp": event.get("timestamp"),
                }
                if event.get("type") == "text_delta":
                    text = payload.get("text")
                    if isinstance(text, str):
                        texts.append(text)
                        entry["chars"] = len(text)
                        entry["nonWhitespace"] = bool(text.strip())
                        if text.strip():
                            entry["firstChar"] = text.strip()[0]
                        if os.environ.get("ZHIFAN_OBSERVATION_BODY_TEXT") == "1":
                            entry["text"] = text
                events.append(entry)
                if len(events) >= 500:
                    break
            summary["events"] = events
            summary["eventCount"] = len(parsed["events"])
            if texts:
                summary["textSha256"] = hashlib.sha256(
                    "".join(texts).encode("utf-8")
                ).hexdigest()
            if parsed.get("nextCursor") is not None:
                summary["nextCursor"] = parsed.get("nextCursor")
            if parsed.get("hasMore") is not None:
                summary["hasMore"] = parsed.get("hasMore")
        if isinstance(parsed.get("activeProviderId"), str):
            summary["activeProviderId"] = parsed["activeProviderId"]
        if isinstance(parsed.get("runtime_state"), str):
            summary["runtimeState"] = parsed["runtime_state"]
    return summary


def record(handle: object, payload: dict[str, object]) -> None:
    if handle is None:
        return
    line = json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n"
    handle.write(line)
    handle.flush()


def decode_line(line: bytes) -> dict[str, Any] | None:
    try:
        value = json.loads(line.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def pump_worker_to_host(source, sink, log_handle) -> None:
    try:
        for raw in iter(source.readline, b""):
            ts = stamps()
            message = decode_line(raw)
            if message is not None:
                payload = {"dir": "worker->host", **ts, **summarize_result(message)}
                record(log_handle, payload)
            sink.write(raw)
            sink.flush()
    finally:
        try:
            sink.close()
        except OSError:
            pass


def pump_host_to_worker(source, sink, log_handle) -> None:
    try:
        for raw in iter(source.readline, b""):
            ts = stamps()
            message = decode_line(raw)
            if message is not None:
                op = message.get("op")
                if op == "call":
                    payload = {"dir": "host->worker", **ts, **summarize_call(message)}
                else:
                    payload = {
                        "dir": "host->worker",
                        **ts,
                        "op": op,
                        "id": message.get("id"),
                    }
                record(log_handle, payload)
            sink.write(raw)
            sink.flush()
    finally:
        try:
            sink.close()
        except OSError:
            pass


def main() -> int:
    real_python = os.environ.get("ZHIFAN_REAL_PYTHON", sys.executable)
    log_path_raw = os.environ.get("ZHIFAN_OBSERVATION_LOG", "")
    log_handle = (
        open(Path(log_path_raw), "a", encoding="utf-8", newline="\n")
        if log_path_raw
        else None
    )
    record(log_handle, {"dir": "proxy", **stamps(), "op": "start"})
    process = subprocess.Popen(
        [real_python, *sys.argv[1:]],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=None,
        bufsize=0,
    )
    assert process.stdin is not None
    assert process.stdout is not None
    upstream = threading.Thread(
        target=pump_host_to_worker,
        args=(sys.stdin.buffer, process.stdin, log_handle),
        daemon=True,
    )
    downstream = threading.Thread(
        target=pump_worker_to_host,
        args=(process.stdout, sys.stdout.buffer, log_handle),
        daemon=True,
    )
    upstream.start()
    downstream.start()
    upstream.join()
    downstream.join()
    code = process.wait()
    record(log_handle, {"dir": "proxy", **stamps(), "op": "exit", "returncode": code})
    if log_handle is not None:
        log_handle.close()
    return int(code)


if __name__ == "__main__":
    raise SystemExit(main())
