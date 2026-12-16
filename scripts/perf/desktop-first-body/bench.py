#!/usr/bin/env python3
"""Desktop first-visible-body baseline sampler for issue #827.

Runs a real visible Linux MyGo desktop window against the real Python IPC
worker and a controlled DSH protocol replay. Measures page-clock send to first
visible body, DOM mutation to animation frames, worker-boundary polling and
call timings, and same-host wall-clock cross-process splits.
"""
from __future__ import annotations

import argparse
import hashlib
import http.server
import json
import os
import re
import shlex
import shutil
import signal
import socket
import statistics
import subprocess
import sys
import threading
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[3]
DESKTOP_DIR = REPO_ROOT / "desktop"
BACKEND_DIR = REPO_ROOT / "backend"
FRONTEND_DIST = REPO_ROOT / "frontend" / "dist"
SUPPORT_DIR = REPO_ROOT / "scripts" / "perf" / "desktop-first-body"
SAMPLE_PATH = SUPPORT_DIR / "sample.md"
OBSERVER_PATH = SUPPORT_DIR / "observer.js"
REPLAY_DSH_PATH = SUPPORT_DIR / "replay_dsh.py"
WORKER_PROXY_PATH = SUPPORT_DIR / "worker_proxy.py"
STUB_DSH_PATH = REPO_ROOT / "backend" / "tests" / "fixtures" / "stub_dsh.py"
SESSION_PROMPT = "请按固定样本讲解单调有界定理。"
PREAMBLE = " \n "
TERMINAL_STATES = {"completed", "failed", "cancelled", "interrupted"}
STAGE_MARKER_ENV = "ZHIFAN_FIRST_BODY_STAGE"
PAGE_CLOCK = "page-monotonic"
PROXY_CLOCK = "worker-proxy-monotonic"
FRAME_TWO_KIND = "page-raf-proxy-not-os-present"


def now_stamps() -> dict[str, float]:
    return {"monoMs": time.monotonic() * 1000.0, "epochMs": time.time() * 1000.0}


def comparable_interval_ms(
    left_clock: str | None,
    left_t: float | None,
    right_clock: str | None,
    right_t: float | None,
) -> float | None:
    if left_clock is None or right_clock is None:
        return None
    if left_t is None or right_t is None:
        return None
    if left_clock != right_clock:
        return None
    return round(float(right_t) - float(left_t), 3)


def wall_clock_interval_ms(left_epoch_ms: float | None, right_epoch_ms: float | None) -> float | None:
    if left_epoch_ms is None or right_epoch_ms is None:
        return None
    return round(float(right_epoch_ms) - float(left_epoch_ms), 3)


def entry_interval_ms(left: object, right: object, clock: str) -> float | None:
    if not isinstance(left, dict) or not isinstance(right, dict):
        return None
    if left.get("clock") != clock or right.get("clock") != clock:
        return None
    left_t = left.get("t")
    right_t = right.get("t")
    if not isinstance(left_t, (int, float)) or not isinstance(right_t, (int, float)):
        return None
    return comparable_interval_ms(clock, float(left_t), clock, float(right_t))


def parse_iso_epoch_ms(value: object) -> float | None:
    if not isinstance(value, str) or not value:
        return None
    text = value.replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.timestamp() * 1000.0


def first_sample_character(sample: str) -> str | None:
    trimmed = sample.lstrip()
    return trimmed[0] if trimmed else None


def rendered_first_character(sample: str) -> str | None:
    trimmed = sample.lstrip()
    if not trimmed:
        return None
    first_line = trimmed.split("\n", 1)[0]
    heading = re.match(r"^#{1,6}\s+(.*)$", first_line)
    if heading:
        text = re.sub(r"\s+#+\s*$", "", heading.group(1)).strip()
        if text:
            return text[0]
    return trimmed[0]


def split_sample_chunks(sample: str, chunk_chars: int = 72) -> list[str]:
    return [sample[index : index + chunk_chars] for index in range(0, len(sample), chunk_chars)]


def build_replay_spec(sample: str) -> dict[str, object]:
    chunks: list[dict[str, object]] = [{"delayMs": 150, "text": PREAMBLE}]
    sample_chunks = split_sample_chunks(sample)
    for index, text in enumerate(sample_chunks):
        chunks.append({"delayMs": 260 if index == 0 else 140, "text": text})
    return {
        "chunks": chunks,
        "finalDelayMs": 120,
        "sampleSha256": hashlib.sha256(sample.encode("utf-8")).hexdigest(),
        "preambleSha256": hashlib.sha256(PREAMBLE.encode("utf-8")).hexdigest(),
    }


def median_or_none(values: list[float]) -> float | None:
    return round(statistics.median(values), 3) if values else None


def summarize_values(values: list[float]) -> dict[str, object]:
    if not values:
        return {"count": 0, "min": None, "median": None, "max": None}
    return {
        "count": len(values),
        "min": round(min(values), 3),
        "median": round(statistics.median(values), 3),
        "max": round(max(values), 3),
    }


def write_json(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    rows: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        if not line.strip():
            continue
        try:
            value = json.loads(line)
        except ValueError:
            continue
        if isinstance(value, dict):
            rows.append(value)
    return rows


class ActionLog:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.lock = threading.Lock()

    def append(self, kind: str, detail: object) -> None:
        record = {"kind": kind, **now_stamps(), "detail": detail}
        with self.lock:
            with self.path.open("a", encoding="utf-8", newline="\n") as handle:
                handle.write(json.dumps(record, ensure_ascii=False) + "\n")


def read_proc_environ(entry: Path) -> list[bytes] | None:
    try:
        return (entry / "environ").read_bytes().split(b"\0")
    except OSError:
        return None


def stage_identity_entries(stage: Path, marker: str) -> tuple[bytes, bytes]:
    home = (stage.resolve() / "home").as_posix()
    return (
        f"{STAGE_MARKER_ENV}={marker}".encode(),
        f"HOME={home}".encode(),
    )


def stage_process_pids(stage: Path, marker: str, proc_root: Path = Path("/proc")) -> list[int]:
    if not proc_root.is_dir():
        return []
    marker_entry, home_entry = stage_identity_entries(stage, marker)
    pids: list[int] = []
    for entry in proc_root.iterdir():
        if not entry.name.isdigit():
            continue
        pid = int(entry.name)
        if pid == os.getpid():
            continue
        environ = read_proc_environ(entry)
        if environ is None:
            continue
        if marker_entry in environ or home_entry in environ:
            pids.append(pid)
    return sorted(pids)


def signal_stage_pids(
    stage: Path,
    marker: str,
    pids: list[int],
    sig: int,
    proc_root: Path = Path("/proc"),
) -> list[int]:
    marker_entry, home_entry = stage_identity_entries(stage, marker)
    signaled: list[int] = []
    for pid in pids:
        entry = proc_root / str(pid)
        environ = read_proc_environ(entry)
        if environ is None or not (marker_entry in environ or home_entry in environ):
            continue
        try:
            os.kill(pid, sig)
        except (ProcessLookupError, PermissionError):
            continue
        signaled.append(pid)
    return sorted(set(signaled))


def terminate_stage_processes(
    stage: Path,
    marker: str,
    *,
    grace_seconds: float = 3.0,
    hard_kill_seconds: float = 2.0,
    proc_root: Path = Path("/proc"),
) -> dict[str, object]:
    initial = stage_process_pids(stage, marker, proc_root)
    terminated: set[int] = set()
    killed: set[int] = set()
    deadline = time.monotonic() + max(0.0, grace_seconds)
    while True:
        current = stage_process_pids(stage, marker, proc_root)
        if not current:
            break
        terminated.update(signal_stage_pids(stage, marker, current, signal.SIGTERM, proc_root))
        if time.monotonic() >= deadline:
            break
        time.sleep(0.05)
    if stage_process_pids(stage, marker, proc_root):
        hard_deadline = time.monotonic() + max(0.0, hard_kill_seconds)
        while True:
            survivors = stage_process_pids(stage, marker, proc_root)
            if not survivors:
                break
            killed.update(signal_stage_pids(stage, marker, survivors, signal.SIGKILL, proc_root))
            if time.monotonic() >= hard_deadline:
                break
            time.sleep(0.05)
    remaining = stage_process_pids(stage, marker, proc_root)
    return {
        "marker": marker,
        "initialPids": initial,
        "terminatedPids": sorted(terminated),
        "killedPids": sorted(killed),
        "remainingPids": remaining,
    }


class ModelEndpointHandler(http.server.BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        payload = json.dumps(
            {"object": "list", "data": [{"id": "replay-model", "object": "model"}]}
        ).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length", "0") or "0")
        if length > 0:
            self.rfile.read(length)
        payload = json.dumps({"error": "replay runtime owns model events"}).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, format: str, *args: object) -> None:
        return


class ReplayEndpointServer:
    def __init__(self, port: int) -> None:
        self.port = port
        self.httpd: http.server.ThreadingHTTPServer | None = None
        self.thread: threading.Thread | None = None

    def start(self) -> None:
        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", self.port), ModelEndpointHandler)
        self.httpd.daemon_threads = True
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    def stop(self) -> None:
        if self.httpd is not None:
            self.httpd.shutdown()
            self.httpd.server_close()
            self.httpd = None
        if self.thread is not None:
            self.thread.join(timeout=2)
            self.thread = None


class AutomationClient:
    def __init__(
        self,
        *,
        socket_path: Path,
        session: str,
        cache_dir: Path,
        actions: ActionLog,
        go_cache: str,
        go_module_cache: str,
    ) -> None:
        self.socket_path = socket_path
        self.session = session
        self.cache_dir = cache_dir
        self.actions = actions
        self.go_cache = go_cache
        self.go_module_cache = go_module_cache

    def environment(self) -> dict[str, str]:
        return {
            "PATH": os.environ.get("PATH", ""),
            "HOME": os.environ.get("HOME", ""),
            "LANG": "C.UTF-8",
            "GOCACHE": self.go_cache,
            "GOMODCACHE": self.go_module_cache,
            "XDG_CACHE_HOME": str(self.cache_dir),
        }

    def run(self, args: list[str], input_text: str | None = None, timeout: float = 30.0) -> subprocess.CompletedProcess[str]:
        command = ["go", "tool", "mygo-automation", *args, "--session", self.session]
        started = now_stamps()
        result = subprocess.run(
            command,
            cwd=str(DESKTOP_DIR),
            env=self.environment(),
            input=input_text,
            text=True,
            capture_output=True,
            timeout=timeout,
        )
        ended = now_stamps()
        self.actions.append(
            "automation",
            {
                "args": args,
                "started": started,
                "ended": ended,
                "returncode": result.returncode,
                "stdoutBytes": len(result.stdout.encode("utf-8")),
                "stderrTail": result.stderr[-500:],
            },
        )
        return result

    def eval(self, script: str, timeout: float = 30.0) -> Any:
        result = self.run(["eval", "-"], input_text=script, timeout=timeout)
        if result.returncode != 0:
            raise RuntimeError(f"eval failed ({result.returncode}): {result.stderr.strip()}\n{script[:500]}")
        output = result.stdout.strip()
        try:
            return json.loads(output)
        except ValueError:
            return output

    def open(self, timeout: float = 20.0) -> None:
        deadline = time.monotonic() + timeout
        last = ""
        while time.monotonic() < deadline:
            result = self.run(["open", "--socket", str(self.socket_path)], timeout=10)
            if result.returncode == 0:
                return
            last = result.stderr.strip()
            time.sleep(0.15)
        raise RuntimeError(f"automation open failed: {last}")

    def screenshot(self, target: Path) -> tuple[dict[str, float], dict[str, float]]:
        target.parent.mkdir(parents=True, exist_ok=True)
        started = now_stamps()
        result = self.run(["screenshot", str(target)], timeout=20)
        ended = now_stamps()
        if result.returncode != 0:
            raise RuntimeError(f"screenshot failed: {result.stderr.strip()}")
        return started, ended

    def close(self) -> None:
        try:
            self.run(["close"], timeout=5)
        except Exception:
            return

    def wait_until(self, label: str, script: str, timeout: float, interval: float = 0.12) -> Any:
        deadline = time.monotonic() + timeout
        last: Any = None
        while time.monotonic() < deadline:
            try:
                last = self.eval(script)
            except Exception as exc:
                last = {"error": str(exc)}
            if isinstance(last, dict) and last.get("ready") is True:
                self.actions.append("wait_until", {"label": label, "result": last})
                return last
            if last is True:
                self.actions.append("wait_until", {"label": label, "result": True})
                return True
            time.sleep(interval)
        raise RuntimeError(f"wait timed out for {label}: {last}")


def run_command(command: list[str], cwd: Path, log_path: Path, env: dict[str, str] | None = None) -> None:
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open("w", encoding="utf-8") as log:
        result = subprocess.run(
            command,
            cwd=str(cwd),
            env=env,
            stdout=log,
            stderr=subprocess.STDOUT,
            text=True,
        )
    if result.returncode != 0:
        tail = log_path.read_text(encoding="utf-8", errors="replace")[-2000:]
        raise RuntimeError(f"command failed ({result.returncode}): {' '.join(command)}\n{tail}")


def git_output(*args: str) -> str:
    result = subprocess.run(
        ["git", *args],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        check=False,
    )
    return result.stdout.strip()


def command_output(command: list[str]) -> str | None:
    if shutil.which(command[0]) is None:
        return None
    result = subprocess.run(command, capture_output=True, text=True, check=False)
    if result.returncode != 0:
        return None
    return result.stdout.strip()


def environment_facts(port: int) -> dict[str, object]:
    return {
        "capturedAt": datetime.now(UTC).isoformat(),
        "platform": sys.platform,
        "sessionType": os.environ.get("XDG_SESSION_TYPE"),
        "waylandDisplay": bool(os.environ.get("WAYLAND_DISPLAY")),
        "display": bool(os.environ.get("DISPLAY")),
        "node": command_output(["node", "--version"]),
        "python": sys.version.split()[0],
        "go": command_output(["go", "version"]),
        "gtk4": command_output(["pkg-config", "--modversion", "gtk4"]),
        "webkitgtk6": command_output(["pkg-config", "--modversion", "webkitgtk-6.0"]),
        "headSha": git_output("rev-parse", "HEAD"),
        "headTree": git_output("rev-parse", "HEAD^{tree}"),
        "dirty": bool(git_output("status", "--short", "--untracked-files=no")),
        "dirtyPaths": git_output("status", "--short", "--untracked-files=no").splitlines(),
        "mygoPin": git_output("grep", "-m1", "egoist/mygo ", "--", "desktop/go.mod"),
        "reservedPort": port,
        "hostMode": "release-built-tags-e2e",
        "replay": {
            "runtime": "controlled DSH stdio protocol replay",
            "providerEndpoint": f"http://127.0.0.1:{port}/v1",
            "realModelCalls": 0,
        },
    }


def run_meta_command(command: list[str]) -> tuple[str, int]:
    result = subprocess.run(command, capture_output=True, text=True, check=False)
    return (result.stdout + result.stderr).strip(), result.returncode


def build_artifacts(output: Path, actions: ActionLog, skip_build: bool) -> Path:
    host_binary = output / "zhifan-desktop"
    if not skip_build:
        run_command(
            ["bash", str(REPO_ROOT / "scripts" / "frontend-node.sh"), "npm", "run", "build"],
            REPO_ROOT / "frontend",
            output / "build-frontend.log",
        )
        run_command(
            ["go", "build", "-tags", "e2e", "-o", str(host_binary), "."],
            DESKTOP_DIR,
            output / "build-host.log",
        )
        actions.append("build", {"hostBinary": str(host_binary), "dist": str(FRONTEND_DIST)})
    if not host_binary.is_file():
        raise RuntimeError(f"host binary missing: {host_binary}")
    if not (FRONTEND_DIST / "index.html").is_file():
        raise RuntimeError(f"frontend dist missing: {FRONTEND_DIST / 'index.html'}")
    return host_binary


def write_stage_files(stage: Path, spec: dict[str, object], port: int) -> tuple[Path, Path]:
    home = stage / "home"
    xdg_config = stage / "xdg_config"
    xdg_data = stage / "xdg_data"
    xdg_cache = stage / "xdg_cache"
    data_dir = stage / "data"
    logs_dir = stage / "logs"
    for directory in (home, xdg_config, xdg_data, xdg_cache, data_dir, logs_dir, stage / "traces", stage / "screenshots"):
        directory.mkdir(parents=True, exist_ok=True)
    spec_path = stage / "replay-spec.json"
    write_json(spec_path, spec)
    replay_log = logs_dir / "replay-dsh.jsonl"
    proxy_log = logs_dir / "worker-observation.jsonl"
    shim = stage / "dsh-replay"
    python_path = str(BACKEND_DIR / ".venv" / "bin" / "python")
    shim_text = (
        "#!/bin/sh\n"
        f"export ZHIFAN_REPLAY_SPEC={shlex.quote(str(spec_path))}\n"
        f"export ZHIFAN_REPLAY_LOG={shlex.quote(str(replay_log))}\n"
        'case "$*" in\n'
        "  *--version*|*--dump-default-config*|*--dump-config*)\n"
        f"    exec {shlex.quote(python_path)} {shlex.quote(str(STUB_DSH_PATH))} \"$@\" ;;\n"
        "esac\n"
        f"exec {shlex.quote(python_path)} {shlex.quote(str(REPLAY_DSH_PATH))} \"$@\"\n"
    )
    shim.write_text(shim_text, encoding="utf-8", newline="\n")
    shim.chmod(0o755)
    return shim, proxy_log


def parse_diagnostics(path: Path) -> dict[str, object]:
    if not path.is_file():
        return {"path": str(path), "exists": False}
    events: list[dict[str, object]] = []
    seen: set[str] = set()
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        parts = line.split(" ", 3)
        if len(parts) < 3:
            continue
        timestamp, level, code = parts[0], parts[1], parts[2]
        epoch_ms = parse_iso_epoch_ms(timestamp)
        events.append({"timestamp": timestamp, "epochMs": epoch_ms, "level": level, "code": code})
        seen.add(code)
    def first_at(code: str) -> float | None:
        for item in events:
            if item["code"] == code:
                epoch = item["epochMs"]
                return float(epoch) if isinstance(epoch, (int, float)) else None
        return None
    process_start = first_at("process.start")
    segments: dict[str, object] = {}
    def since_start(code: str) -> float | None:
        return comparable_interval_ms("host-diagnostics-wall-clock", process_start, "host-diagnostics-wall-clock", first_at(code))
    for code in (
        "process.start",
        "setup.window.shown",
        "backend.autostart.finished",
        "frontend.workspace_visible",
        "frontend.settled",
        "window.close_requested",
        "app.exit_requested",
        "process.exit",
    ):
        segments[code] = since_start(code)
    return {
        "path": str(path),
        "exists": True,
        "segmentsFromProcessStartMs": segments,
        "lineCount": len(events),
        "lastEvent": events[-1]["code"] if events else None,
        "processExitRecorded": "process.exit" in seen,
    }


def parse_proxy_run(send_epoch_ms: float, window_end_epoch_ms: float, proxy_rows: list[dict[str, Any]]) -> dict[str, object]:
    calls: dict[str, dict[str, Any]] = {}
    results: dict[str, dict[str, Any]] = {}
    ordered_calls: list[dict[str, Any]] = []
    for row in proxy_rows:
        direction = row.get("dir")
        op = row.get("op")
        call_id = row.get("id")
        if direction == "host->worker" and op == "call" and isinstance(call_id, str):
            record = dict(row)
            calls[call_id] = record
            ordered_calls.append(record)
        elif direction == "worker->host" and op in {"result", "error"} and isinstance(call_id, str):
            results[call_id] = dict(row)
    run_create = None
    for call in ordered_calls:
        stamp = call.get("epochMs")
        if not isinstance(stamp, (int, float)):
            continue
        if stamp < send_epoch_ms - 120 or stamp > window_end_epoch_ms + 2000:
            continue
        if call.get("method") != "POST" or call.get("path") != "/api/agent/runs":
            continue
        result = results.get(str(call.get("id")))
        if result is not None and isinstance(result.get("runId"), str):
            run_create = {"call": call, "result": result}
            break
    if run_create is None:
        return {"error": "run create call not found in worker observation window"}
    run_id = str(run_create["result"]["runId"])
    event_path = f"/api/agent/runs/{run_id}/events"
    run_path = f"/api/agent/runs/{run_id}"
    event_polls: list[dict[str, Any]] = []
    run_polls: list[dict[str, Any]] = []
    for call in sorted(
        ordered_calls,
        key=lambda item: float(item["monoMs"]) if isinstance(item.get("monoMs"), (int, float)) else 0.0,
    ):
        path = call.get("path")
        result = results.get(str(call.get("id")))
        if result is None:
            continue
        if path == event_path:
            event_polls.append({"call": call, "result": result})
        elif path == run_path:
            run_polls.append({"call": call, "result": result})
    def mono(call_or_result: dict[str, Any]) -> float | None:
        value = call_or_result.get("monoMs")
        if not isinstance(value, (int, float)):
            return None
        return float(value)
    missing_monotonic_rows = 0
    for entry in event_polls + run_polls:
        for side in ("call", "result"):
            if mono(entry[side]) is None:
                missing_monotonic_rows += 1
    event_intervals: list[float] = []
    for left, right in zip(event_polls, event_polls[1:]):
        value = comparable_interval_ms(PROXY_CLOCK, mono(left["call"]), PROXY_CLOCK, mono(right["call"]))
        if value is not None:
            event_intervals.append(value)
    event_response_to_next: list[float] = []
    for left, right in zip(event_polls, event_polls[1:]):
        value = comparable_interval_ms(PROXY_CLOCK, mono(left["result"]), PROXY_CLOCK, mono(right["call"]))
        if value is not None:
            event_response_to_next.append(value)
    poll_cycle_intervals: list[float] = []
    poll_entries = sorted(
        event_polls + run_polls,
        key=lambda item: mono(item["call"]) if mono(item["call"]) is not None else 0.0,
    )
    for left, right in zip(poll_entries, poll_entries[1:]):
        value = comparable_interval_ms(PROXY_CLOCK, mono(left["call"]), PROXY_CLOCK, mono(right["call"]))
        if value is not None:
            poll_cycle_intervals.append(value)
    poll_durations: list[float] = []
    for entry in poll_entries:
        value = comparable_interval_ms(PROXY_CLOCK, mono(entry["call"]), PROXY_CLOCK, mono(entry["result"]))
        if value is not None:
            poll_durations.append(value)
    unique_events: dict[int, dict[str, Any]] = {}
    for poll in event_polls:
        events = poll["result"].get("events")
        if not isinstance(events, list):
            continue
        for event in events:
            if not isinstance(event, dict):
                continue
            seq = event.get("seq")
            if isinstance(seq, int):
                unique_events[seq] = event
    ordered_events = [unique_events[seq] for seq in sorted(unique_events)]
    first_body_event = None
    first_body_delivery = None
    for event in ordered_events:
        if event.get("type") != "text_delta" or not event.get("nonWhitespace"):
            continue
        first_body_event = event
        seq = event.get("seq")
        for poll in event_polls:
            events = poll["result"].get("events")
            if isinstance(events, list) and any(isinstance(item, dict) and item.get("seq") == seq for item in events):
                first_body_delivery = poll["result"]
                break
        break
    texts = [str(event.get("text", "")) for event in ordered_events if event.get("type") == "text_delta"]
    concatenated = "".join(texts)
    run_created_at = run_create["result"].get("createdAt") or run_create["call"].get("epochMs")
    response_epoch = first_body_delivery.get("epochMs") if first_body_delivery else None
    event_timestamp = first_body_event.get("timestamp") if first_body_event else None
    event_epoch = parse_iso_epoch_ms(event_timestamp)
    return {
        "runId": run_id,
        "runCreateCall": run_create["call"],
        "runCreateResult": run_create["result"],
        "serverRunCreatedAt": run_created_at,
        "eventPollCount": len(event_polls),
        "runPollCount": len(run_polls),
        "eventPollIntervalsMs": event_intervals,
        "eventResponseToNextEventPollMs": event_response_to_next,
        "allPollCallIntervalsMs": poll_cycle_intervals,
        "pollCallDurationsMs": poll_durations,
        "eventPollSummary": summarize_values(event_intervals),
        "pollCycleSummary": summarize_values(poll_cycle_intervals),
        "pollDurationSummary": summarize_values(poll_durations),
        "proxyClockMissingRows": missing_monotonic_rows,
        "firstBodyEvent": first_body_event,
        "firstBodyEventDelivery": {
            "call": next(
                (
                    poll["call"]
                    for poll in event_polls
                    if first_body_delivery is not None and poll["result"] is first_body_delivery
                ),
                None,
            ),
            "result": {
                "id": first_body_delivery.get("id"),
                "status": first_body_delivery.get("status"),
                "monoMs": first_body_delivery.get("monoMs"),
                "epochMs": first_body_delivery.get("epochMs"),
            }
            if first_body_delivery is not None
            else None,
        },
        "firstBodyEventEpochMs": event_epoch,
        "firstBodyEventResponseEpochMs": response_epoch,
        "eventToResponseWallClockMs": wall_clock_interval_ms(event_epoch, response_epoch),
        "events": ordered_events,
        "deliveredTextChars": len(concatenated),
        "deliveredTextSha256": hashlib.sha256(concatenated.encode("utf-8")).hexdigest(),
    }


def analyze_run(
    *,
    group: str,
    pair_index: int,
    run_index: int,
    trace: dict[str, Any],
    proxy_rows: list[dict[str, Any]],
    window_start_epoch_ms: float,
    window_end_epoch_ms: float,
    sample: str,
    diagnostics: dict[str, object],
) -> dict[str, Any]:
    send = trace.get("send")
    first = trace.get("first")
    terminal = trace.get("terminal")
    expected_char = rendered_first_character(sample)
    result: dict[str, Any] = {
        "group": group,
        "pair": pair_index,
        "runIndex": run_index,
        "traceSend": send,
        "traceFirst": first,
        "traceTerminal": terminal,
        "expectedFirstChar": expected_char,
        "expectedRawFirstChar": first_sample_character(sample),
        "hostDiagnostics": diagnostics,
        "presentationBoundary": {
            "frameTwo": FRAME_TWO_KIND,
            "osCompositorPresent": "NOT_MEASURED",
        },
    }
    failures: list[str] = []
    if not isinstance(send, dict):
        failures.append("missing page submit timestamp")
    else:
        if send.get("clock") != PAGE_CLOCK or not isinstance(send.get("t"), (int, float)):
            failures.append("page submit clock or t missing")
        if not isinstance(send.get("epochMs"), (int, float)):
            failures.append("page submit wall-clock epochMs missing")
    if not isinstance(first, dict):
        failures.append("first visible body was not observed")
    else:
        if first.get("clock") != PAGE_CLOCK or not isinstance(first.get("t"), (int, float)):
            failures.append("first body clock or t missing")
        if not isinstance(first.get("epochMs"), (int, float)):
            failures.append("first body wall-clock epochMs missing")
        if first.get("complete") is not True:
            failures.append("first body paint frames incomplete")
        if first.get("frameTwoKind") != FRAME_TWO_KIND:
            failures.append("second rAF presentation proxy kind missing")
        for name in ("frameOne", "frameTwo"):
            frame = first.get(name)
            if not isinstance(frame, dict):
                failures.append(f"first body {name} missing")
                continue
            if frame.get("clock") != PAGE_CLOCK or not isinstance(frame.get("t"), (int, float)):
                failures.append(f"first body {name} clock or t missing")
            if not isinstance(frame.get("epochMs"), (int, float)):
                failures.append(f"first body {name} wall-clock epochMs missing")
    if not isinstance(terminal, dict):
        failures.append("terminal run state was not observed")
    if isinstance(first, dict) and first.get("char") != expected_char:
        failures.append(f"first char {first.get('char')!r} != expected {expected_char!r}")
    if isinstance(terminal, dict) and terminal.get("state") != "completed":
        failures.append(f"terminal state {terminal.get('state')!r} != completed")
    if isinstance(send, dict) and isinstance(first, dict):
        frame_one = first.get("frameOne")
        frame_two = first.get("frameTwo")
        result["sendToDomMs"] = entry_interval_ms(send, first, PAGE_CLOCK)
        result["sendToFrameOneMs"] = entry_interval_ms(send, frame_one, PAGE_CLOCK)
        result["domToFrameOneMs"] = entry_interval_ms(first, frame_one, PAGE_CLOCK)
        result["sendToFrameTwoMs"] = entry_interval_ms(send, frame_two, PAGE_CLOCK)
        result["domToFrameTwoMs"] = entry_interval_ms(first, frame_two, PAGE_CLOCK)
        result["sendEpochMs"] = send.get("epochMs")
        result["firstBodyEpochMs"] = first.get("epochMs")
        if isinstance(frame_two, dict):
            result["firstBodyFrameTwoEpochMs"] = frame_two.get("epochMs")
        result["sendToFrameTwoWallClockMs"] = wall_clock_interval_ms(
            send.get("epochMs"),
            frame_two.get("epochMs") if isinstance(frame_two, dict) else None,
        )
        for metric in (
            "sendToDomMs",
            "sendToFrameOneMs",
            "domToFrameOneMs",
            "sendToFrameTwoMs",
            "domToFrameTwoMs",
            "sendToFrameTwoWallClockMs",
        ):
            if not isinstance(result.get(metric), (int, float)):
                failures.append(f"{metric} unavailable")
    if isinstance(send, dict) and isinstance(send.get("epochMs"), (int, float)):
        proxy = parse_proxy_run(
            float(send["epochMs"]),
            window_end_epoch_ms,
            proxy_rows,
        )
        result["proxy"] = proxy
        if "error" in proxy:
            failures.append(str(proxy["error"]))
        else:
            event_epoch = proxy.get("firstBodyEventEpochMs")
            response_epoch = proxy.get("firstBodyEventResponseEpochMs")
            if proxy.get("firstBodyEvent") is None:
                failures.append("no non-whitespace text_delta event delivered")
            if not isinstance(event_epoch, (int, float)):
                failures.append("first body event timestamp missing")
            if not isinstance(response_epoch, (int, float)):
                failures.append("first body event delivery epoch missing")
            result["eventToProxyResponseWallClockMs"] = wall_clock_interval_ms(event_epoch, response_epoch)
            if isinstance(first, dict):
                result["proxyResponseToPageDomWallClockMs"] = wall_clock_interval_ms(
                    response_epoch, first.get("epochMs")
                )
                frame_two = first.get("frameTwo")
                if isinstance(frame_two, dict):
                    result["eventToFrameTwoWallClockMs"] = wall_clock_interval_ms(
                        event_epoch, frame_two.get("epochMs")
                    )
            for metric in (
                "eventToProxyResponseWallClockMs",
                "proxyResponseToPageDomWallClockMs",
                "eventToFrameTwoWallClockMs",
            ):
                if not isinstance(result.get(metric), (int, float)):
                    failures.append(f"{metric} unavailable")
            delivered = proxy.get("events")
            if not isinstance(delivered, list):
                failures.append("proxy delivered events list missing")
            else:
                text_events = [
                    item
                    for item in delivered
                    if isinstance(item, dict) and item.get("type") == "text_delta"
                ]
                if not text_events:
                    failures.append("no text_delta events in proxy observation")
                elif not all(isinstance(item.get("text"), str) for item in text_events):
                    failures.append("text_delta event missing text in proxy observation")
                else:
                    concatenated = "".join(str(item.get("text", "")) for item in text_events)
                    expected = PREAMBLE + sample
                    result["replayedTextMatchesSample"] = concatenated == expected
                    result["replayedTextSha256"] = hashlib.sha256(
                        concatenated.encode("utf-8")
                    ).hexdigest()
                    if not result["replayedTextMatchesSample"]:
                        failures.append("replayed text differs from fixed sample plus preamble")
            poll_intervals = proxy.get("eventPollIntervalsMs")
            result["pollIntervalsMs"] = poll_intervals if isinstance(poll_intervals, list) else []
            result["pollIntervalMedianMs"] = median_or_none(
                [float(value) for value in result["pollIntervalsMs"] if isinstance(value, (int, float))]
            )
            if not result["pollIntervalsMs"]:
                failures.append("proxy event poll intervals missing")
            if result["pollIntervalMedianMs"] is None:
                failures.append("poll interval median unavailable")
            missing_clock_rows = proxy.get("proxyClockMissingRows")
            if not isinstance(missing_clock_rows, int) or missing_clock_rows > 0:
                failures.append("proxy rows missing monotonic clock")
    elif isinstance(send, dict):
        failures.append("proxy analysis skipped: send wall-clock timestamp unavailable")
    trace_list = trace.get("trace")
    ignored = trace.get("ignored")
    if isinstance(ignored, list):
        counts: dict[str, int] = {}
        for item in ignored:
            if isinstance(item, dict):
                kind = str(item.get("kind"))
                counts[kind] = counts.get(kind, 0) + 1
        result["ignoredKinds"] = counts
        result["ignoredEventCount"] = len(ignored)
    if isinstance(trace_list, list):
        result["traceEventCount"] = len(trace_list)
    result["failures"] = failures
    result["pass"] = not failures
    return result


def run_stage(
    *,
    pair_index: int,
    output: Path,
    host_binary: Path,
    spec: dict[str, object],
    sample: str,
    port: int,
    timeout_seconds: float,
    actions: ActionLog,
    proxy_rows_all: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], dict[str, object]]:
    stage = output / "stages" / f"pair-{pair_index}"
    if stage.exists():
        raise RuntimeError(f"stage already exists: {stage}")
    shim, proxy_log = write_stage_files(stage, spec, port)
    session = f"bench-first-body-p{pair_index}"
    socket_path = stage / "app.sock"
    stage_marker = f"first-body:{output.resolve()}:pair-{pair_index}"
    diagnostics_path = stage / "xdg_config" / "知返" / "logs" / "zhifan-desktop.log"
    host_env = {
        "PATH": os.environ.get("PATH", ""),
        "LANG": "C.UTF-8",
        "DISPLAY": os.environ.get("DISPLAY", ""),
        "WAYLAND_DISPLAY": os.environ.get("WAYLAND_DISPLAY", ""),
        "XDG_RUNTIME_DIR": os.environ.get("XDG_RUNTIME_DIR", ""),
        "DBUS_SESSION_BUS_ADDRESS": os.environ.get("DBUS_SESSION_BUS_ADDRESS", ""),
        "HOME": str(stage / "home"),
        "XDG_CONFIG_HOME": str(stage / "xdg_config"),
        "XDG_DATA_HOME": str(stage / "xdg_data"),
        "XDG_CACHE_HOME": str(stage / "xdg_cache"),
        "MYGO_AUTOMATION": str(socket_path),
        "MYGO_AUTOMATION_SESSION": session,
        "ZHIFAN_HOST_MODE": "release",
        "ZHIFAN_DESKTOP_DIST": str(FRONTEND_DIST),
        "ZHIFAN_BACKEND_DIR": str(BACKEND_DIR),
        "ZHIFAN_PYTHON": str(WORKER_PROXY_PATH),
        "ZHIFAN_REAL_PYTHON": str(BACKEND_DIR / ".venv" / "bin" / "python"),
        "ZHIFAN_IPC_DATA_DIR": str(stage / "data"),
        "ZHIFAN_DSH_BIN": str(shim),
        "ZHIFAN_OBSERVATION_LOG": str(proxy_log),
        "ZHIFAN_OBSERVATION_BODY_TEXT": "1",
        STAGE_MARKER_ENV: stage_marker,
    }
    stdout_log = stage / "logs" / "host.out"
    stderr_log = stage / "logs" / "host.err"
    go_cache = command_output(["go", "env", "GOCACHE"]) or os.environ.get("GOCACHE", "")
    go_module_cache = command_output(["go", "env", "GOMODCACHE"]) or os.environ.get("GOMODCACHE", "")
    with stdout_log.open("wb") as stdout_handle, stderr_log.open("wb") as stderr_handle:
        process = subprocess.Popen(
            [str(host_binary)],
            cwd=str(stage),
            env=host_env,
            stdout=stdout_handle,
            stderr=stderr_handle,
            start_new_session=True,
        )
    started = now_stamps()
    actions.append("host_start", {"pair": pair_index, "pid": process.pid, "started": started})
    client = AutomationClient(
        socket_path=socket_path,
        session=session,
        cache_dir=stage / "xdg_cache",
        actions=actions,
        go_cache=go_cache,
        go_module_cache=go_module_cache,
    )
    runs: list[dict[str, Any]] = []
    stage_info: dict[str, object] = {
        "pair": pair_index,
        "stage": str(stage),
        "pid": process.pid,
        "started": started,
    }
    try:
        client.open(timeout=20)
        client.wait_until(
            "page-ready",
            "return JSON.stringify({ready: document.readyState === 'complete' && !!document.querySelector('[data-testid=today-quick-start]') && typeof window.mygo === 'object'})",
            timeout=30,
        )
        provider_script = (
            "const payload = "
            + json.dumps(
                {
                    "name": "Replay Local",
                    "kind": "api_key",
                    "protocol": "openai-compatible",
                    "baseUrl": f"http://127.0.0.1:{port}/v1",
                    "models": [{"id": "replay-model", "name": "replay-model", "maxTokens": 512}],
                    "currentModelId": "replay-model",
                    "authMode": "local_no_key",
                },
                ensure_ascii=False,
            )
            + ";\n"
            "const existing = await window.mygo.call('Desktop.IpcSend', 'bench-list-providers', {method:'GET', path:'/api/agent/providers'});\n"
            "const listed = JSON.parse(existing.body || '{}');\n"
            "if (!Array.isArray(listed.providers) || listed.providers.length === 0) {\n"
            "  const created = await window.mygo.call('Desktop.IpcSend', 'bench-create-provider', {method:'POST', path:'/api/agent/providers', json: payload});\n"
            "  if (created.status < 200 || created.status >= 300) return JSON.stringify({ready:false, status: created.status, body: created.body.slice(0,300)});\n"
            "}\n"
            "return JSON.stringify({ready:true});\n"
        )
        client.eval(provider_script, timeout=20)
        client.wait_until(
            "capability-ready",
            "const result = await window.mygo.call('Desktop.IpcSend', 'bench-capability', {method:'GET', path:'/api/agent/capability'});\n"
            "const body = JSON.parse(result.body || '{}');\n"
            "return JSON.stringify({ready: result.status === 200 && body.runtime_ready === true && body.runtime_state === 'ready' && body.selectionReady === true && body.activeProviderId === 'replay-local', body});\n",
            timeout=30,
        )
        open_panel = (
            "const buttons = Array.from(document.querySelectorAll('button[aria-controls=agent-dock]'));\n"
            "const visible = buttons.find((button) => button.offsetParent !== null);\n"
            "if (!document.querySelector('#agent-dock')?.innerText?.includes('给教练的消息') && visible) visible.click();\n"
            "return JSON.stringify({ready: true, clicked: !!visible});\n"
        )
        composer_script = (
            "const ta = document.querySelector('#agent-input');\n"
            "const loading = document.querySelector('[data-testid=agent-context-loading]');\n"
            "const blocked = document.querySelector('[data-testid=agent-runtime-unavailable]') || document.querySelector('[data-testid=agent-unconfigured]');\n"
            "const ready = !!ta && !loading && !blocked;\n"
            "return JSON.stringify({ready, hasInput: !!ta, loading: !!loading, blocked: !!blocked});\n"
        )
        composed = False
        for compose_attempt in range(2):
            client.eval(open_panel)
            try:
                client.wait_until("composer-ready", composer_script, timeout=3)
                composed = True
                break
            except RuntimeError as exc:
                actions.append(
                    "composer_retry",
                    {"pair": pair_index, "attempt": compose_attempt, "error": str(exc)},
                )
                client.eval(
                    "const close = document.querySelector('button[aria-label=\"关闭教练\"]');\n"
                    "if (close) close.click();\n"
                    "return JSON.stringify({ready: true, closed: !!close});\n"
                )
                time.sleep(0.25)
        if not composed:
            raise RuntimeError("agent composer context preview did not settle")
        observer_source = OBSERVER_PATH.read_text(encoding="utf-8")
        install_script = (
            "window.__zhifanFirstBodyAutoInstall = true;\n"
            + observer_source
            + "\nreturn JSON.stringify({ready: !!(window.__zhifanFirstBody && window.__zhifanFirstBody.installed)});\n"
        )
        installed = client.eval(install_script)
        if not isinstance(installed, dict) or not installed.get("ready"):
            raise RuntimeError(f"observer injection failed: {installed}")
        focus_script = (
            "try { await window.mygo.window.focus(); } catch (error) {}\n"
            "return JSON.stringify({ready: !!(window.__zhifanFirstBody && window.__zhifanFirstBody.installed)});\n"
        )
        client.eval(focus_script)
        windows_result = client.run(["windows", "--json"], timeout=15)
        stage_info["windows"] = windows_result.stdout.strip()
        stage_info["windowsExit"] = windows_result.returncode
        stage_proxy_cursor = 0
        for run_index, group in enumerate(("cold", "warm")):
            marker = now_stamps()
            prompt_json = json.dumps(SESSION_PROMPT, ensure_ascii=False)
            before = client.eval(
                "await new Promise((resolve) => requestAnimationFrame(resolve));\n"
                "const buttons = Array.from(document.querySelectorAll('button[aria-controls=agent-dock]'));\n"
                "if (!document.querySelector('#agent-input')) { const visible = buttons.find((button) => button.offsetParent !== null); if (visible) visible.click(); await new Promise((resolve) => requestAnimationFrame(resolve)); }\n"
                "return JSON.stringify({ready: !!document.querySelector('#agent-input')});\n"
            )
            if not isinstance(before, dict) or not before.get("ready"):
                raise RuntimeError("agent composer was not ready before send")
            send_script = (
                f"const prompt = {prompt_json};\n"
                "const ta = document.querySelector('#agent-input');\n"
                "const setter = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value').set;\n"
                "setter.call(ta, prompt);\n"
                "ta.dispatchEvent(new Event('input', {bubbles: true}));\n"
                "const deadline = performance.now() + 4000;\n"
                "while (performance.now() < deadline) {\n"
                "  await new Promise((resolve) => requestAnimationFrame(resolve));\n"
                "  const form = ta.closest('form');\n"
                "  const button = form ? form.querySelector('button[type=submit]') : null;\n"
                "  if (button && !button.disabled) {\n"
                "    window.__zhifanFirstBody.arm({prompt});\n"
                "    button.click();\n"
                "    return JSON.stringify({ready:true});\n"
                "  }\n"
                "}\n"
                "const form = ta.closest('form');\n"
                "const button = form ? form.querySelector('button[type=submit]') : null;\n"
                "return JSON.stringify({ready:false, hasButton: !!button, disabled: button ? button.disabled : null, dock: document.querySelector('#agent-dock')?.innerText?.replace(/\\s+/g, ' ').slice(0, 300)});\n"
            )
            sent = client.eval(send_script, timeout=20)
            if not isinstance(sent, dict) or not sent.get("ready"):
                raise RuntimeError(f"send failed: {sent}")
            actions.append("run_sent", {"pair": pair_index, "group": group, "marker": marker, "sent": sent})
            first_body_started = now_stamps()
            first_body = client.eval(
                f"const result = await window.__zhifanFirstBody.waitForFirstBody({int(timeout_seconds * 1000)});\n"
                "return JSON.stringify(result);\n",
                timeout=timeout_seconds + 5,
            )
            first_body_ended = now_stamps()
            actions.append(
                "first_body",
                {
                    "pair": pair_index,
                    "group": group,
                    "waitStarted": first_body_started,
                    "waitEnded": first_body_ended,
                    "result": first_body,
                },
            )
            screenshot_info: dict[str, object] | None = None
            if isinstance(first_body, dict) and not first_body.get("timedOut"):
                screenshot_path = stage / "screenshots" / f"{pair_index}-{group}-after-frame-two.png"
                try:
                    shot_started, shot_ended = client.screenshot(screenshot_path)
                    frame_two = first_body.get("frameTwo")
                    screenshot_info = {
                        "path": str(screenshot_path),
                        "capturedStarted": shot_started,
                        "capturedEnded": shot_ended,
                        "afterFirstBodyWallClockMs": wall_clock_interval_ms(
                            first_body.get("epochMs"), shot_started["epochMs"]
                        ),
                        "afterFrameTwoWallClockMs": wall_clock_interval_ms(
                            frame_two.get("epochMs") if isinstance(frame_two, dict) else None,
                            shot_started["epochMs"],
                        ),
                        "limitation": (
                            "mygo-automation page screenshot taken after waitForFirstBody resolved at the "
                            "second requestAnimationFrame; not the first painted frame and not OS compositor present"
                        ),
                    }
                    actions.append(
                        "screenshot_timing",
                        {"pair": pair_index, "group": group, "screenshot": screenshot_info},
                    )
                except Exception as exc:
                    actions.append("screenshot_error", {"pair": pair_index, "group": group, "error": str(exc)})
            else:
                actions.append(
                    "screenshot_skipped",
                    {
                        "pair": pair_index,
                        "group": group,
                        "timedOut": isinstance(first_body, dict) and first_body.get("timedOut"),
                    },
                )
            terminal = client.eval(
                f"const result = await window.__zhifanFirstBody.waitForTerminal({int(timeout_seconds * 1000)});\n"
                "return JSON.stringify(result);\n",
                timeout=timeout_seconds + 5,
            )
            actions.append("terminal", {"pair": pair_index, "group": group, "result": terminal})
            trace_raw = client.eval("return JSON.stringify(window.__zhifanFirstBody.exportTrace());", timeout=20)
            trace = trace_raw if isinstance(trace_raw, dict) else json.loads(str(trace_raw))
            trace_path = stage / "traces" / f"{group}.json"
            write_json(trace_path, trace)
            final_text = client.eval(
                "const reply = document.querySelector('[data-testid=agent-reply]') || document.querySelector('[data-testid=agent-message-assistant]');\n"
                "return JSON.stringify({reply: reply ? (reply.innerText || reply.textContent || '').slice(0, 400) : null});\n"
            )
            write_json(stage / "traces" / f"{group}-final-text.json", final_text)
            ended = now_stamps()
            stage_proxy_rows = read_jsonl(proxy_log)
            proxy_rows = stage_proxy_rows[stage_proxy_cursor:]
            stage_proxy_cursor = len(stage_proxy_rows)
            proxy_rows_all.extend(proxy_rows)
            trace_path.write_text(json.dumps(trace, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            diagnostics = parse_diagnostics(diagnostics_path)
            run_result = analyze_run(
                group=group,
                pair_index=pair_index,
                run_index=run_index,
                trace=trace,
                proxy_rows=proxy_rows,
                window_start_epoch_ms=float(marker["epochMs"]),
                window_end_epoch_ms=float(ended["epochMs"]),
                sample=sample,
                diagnostics=diagnostics,
            )
            run_result["markerEpochMs"] = marker["epochMs"]
            run_result["endedEpochMs"] = ended["epochMs"]
            run_result["tracePath"] = str(trace_path)
            run_result["proxyLogPath"] = str(proxy_log)
            run_result["firstBodyWait"] = {
                "started": first_body_started,
                "ended": first_body_ended,
                "timedOut": first_body.get("timedOut") if isinstance(first_body, dict) else None,
            }
            run_result["screenshot"] = screenshot_info
            runs.append(run_result)
            actions.append(
                "run_complete",
                {
                    "pair": pair_index,
                    "group": group,
                    "pass": run_result.get("pass"),
                    "failures": run_result.get("failures"),
                },
            )
    finally:
        try:
            client.eval("window.mygo.window.close(); return JSON.stringify({ready:true});", timeout=4)
        except Exception as exc:
            actions.append("close_eval_error", {"pair": pair_index, "error": str(exc)})
        close_timed_out = False
        try:
            process.wait(timeout=6)
        except subprocess.TimeoutExpired:
            close_timed_out = True
            actions.append("host_close_timeout", {"pair": pair_index, "pid": process.pid})
            try:
                os.killpg(process.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
            try:
                process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                try:
                    process.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    actions.append("host_wait_timeout", {"pair": pair_index, "pid": process.pid})
        client.close()
        cleanup = terminate_stage_processes(stage, stage_marker)
        diagnostics_after_close = parse_diagnostics(diagnostics_path)
        stage_info["exitCode"] = process.returncode
        stage_info["ended"] = now_stamps()
        stage_info["closeTimedOut"] = close_timed_out
        stage_info["diagnostics"] = diagnostics_after_close
        stage_info["cleanup"] = cleanup
        diagnostics_record = {
            "pair": pair_index,
            "stage": str(stage),
            "processExitCode": process.returncode,
            "closeTimedOut": close_timed_out,
            "diagnostics": diagnostics_after_close,
            "cleanup": cleanup,
        }
        write_json(stage / "logs" / "diagnostics-after-close.json", diagnostics_record)
        actions.append("host_exit", {"pair": pair_index, "exitCode": process.returncode, "ended": stage_info["ended"]})
        actions.append("process_cleanup", {"pair": pair_index, "cleanup": cleanup})
        if cleanup["remainingPids"]:
            raise RuntimeError(
                f"stage pair-{pair_index} left marked processes after close: {cleanup['remainingPids']}"
            )
    return runs, stage_info


def summarize_runs(runs: list[dict[str, Any]]) -> dict[str, object]:
    summary: dict[str, object] = {}
    for group in ("cold", "warm"):
        group_runs = [run for run in runs if run.get("group") == group]
        metrics: list[str] = [
            "sendToDomMs",
            "sendToFrameOneMs",
            "sendToFrameTwoMs",
            "domToFrameOneMs",
            "domToFrameTwoMs",
            "sendToFrameTwoWallClockMs",
            "eventToProxyResponseWallClockMs",
            "proxyResponseToPageDomWallClockMs",
            "eventToFrameTwoWallClockMs",
            "pollIntervalMedianMs",
        ]
        values: dict[str, object] = {}
        for metric in metrics:
            samples = [
                float(run[metric])
                for run in group_runs
                if isinstance(run.get(metric), (int, float))
            ]
            values[metric] = summarize_values(samples)
        poll_intervals: list[float] = []
        for run in group_runs:
            for value in run.get("pollIntervalsMs") or []:
                if isinstance(value, (int, float)):
                    poll_intervals.append(float(value))
        values["pollIntervalsMs"] = summarize_values(poll_intervals)
        summary[group] = {
            "runs": len(group_runs),
            "passing": sum(1 for run in group_runs if run.get("pass") is True),
            "metrics": values,
        }
    return summary


def render_summary(result: dict[str, object]) -> str:
    lines = [
        f"head={result['environment']['headSha']} tree={result['environment']['headTree']} dirty={result['environment']['dirty']}",
        f"platform={result['environment']['platform']} gtk4={result['environment']['gtk4']} webkitgtk6={result['environment']['webkitgtk6']}",
        f"sample={result['sample']['path']} sha256={result['sample']['sha256']} rawFirstChar={result['sample']['firstChar']} expectedRenderedFirstChar={result['sample']['renderedFirstChar']}",
        f"runs={len(result['runs'])}",
    ]
    for group, group_summary in result["summary"].items():
        lines.append(f"[{group}] runs={group_summary['runs']} passing={group_summary['passing']}")
        for metric in (
            "sendToDomMs",
            "sendToFrameTwoMs",
            "domToFrameTwoMs",
            "eventToProxyResponseWallClockMs",
            "proxyResponseToPageDomWallClockMs",
            "eventToFrameTwoWallClockMs",
            "pollIntervalMedianMs",
            "pollIntervalsMs",
        ):
            item = group_summary["metrics"].get(metric, {})
            lines.append(
                f"  {metric}: count={item.get('count')} min={item.get('min')} median={item.get('median')} max={item.get('max')}"
            )
    for run in result["runs"]:
        status = "PASS" if run.get("pass") else "FAIL"
        lines.append(
            f"run pair={run['pair']} group={run['group']} {status} sendToDomMs={run.get('sendToDomMs')} "
            f"sendToFrameTwoMs={run.get('sendToFrameTwoMs')} pollMedianMs={run.get('pollIntervalMedianMs')} "
            f"failures={run.get('failures')}"
        )
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, default=None)
    parser.add_argument("--pairs", type=int, default=3)
    parser.add_argument("--port", type=int, default=18827)
    parser.add_argument("--timeout-seconds", type=float, default=20.0)
    parser.add_argument("--sample", type=Path, default=SAMPLE_PATH)
    parser.add_argument("--skip-build", action="store_true")
    parser.add_argument("--allow-dirty", action="store_true")
    args = parser.parse_args(argv)
    timestamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
    output = (args.output or REPO_ROOT / ".logs" / "perf" / "desktop-first-body" / f"{timestamp}-{os.getpid()}").resolve()
    output.mkdir(parents=True, exist_ok=True)
    actions = ActionLog(output / "actions.jsonl")
    sample = args.sample.read_text(encoding="utf-8")
    environment = environment_facts(args.port)
    if environment["dirty"] and not args.allow_dirty:
        raise RuntimeError("tracked worktree is dirty; commit before measuring or pass --allow-dirty")
    actions.append("start", {"output": str(output), "pairs": args.pairs, "port": args.port})
    host_binary = build_artifacts(output, actions, args.skip_build)
    spec = build_replay_spec(sample)
    endpoint = ReplayEndpointServer(args.port)
    endpoint.start()
    all_proxy_rows: list[dict[str, Any]] = []
    runs: list[dict[str, Any]] = []
    stages: list[dict[str, object]] = []
    try:
        for pair_index in range(1, args.pairs + 1):
            pair_runs, stage_info = run_stage(
                pair_index=pair_index,
                output=output,
                host_binary=host_binary,
                spec=spec,
                sample=sample,
                port=args.port,
                timeout_seconds=args.timeout_seconds,
                actions=actions,
                proxy_rows_all=all_proxy_rows,
            )
            runs.extend(pair_runs)
            stages.append(stage_info)
    finally:
        endpoint.stop()
    result = {
        "environment": environment,
        "sample": {
            "path": str(args.sample.resolve()),
            "sha256": hashlib.sha256(sample.encode("utf-8")).hexdigest(),
            "firstChar": first_sample_character(sample),
            "renderedFirstChar": rendered_first_character(sample),
            "chars": len(sample),
            "preamble": PREAMBLE,
            "chunks": spec["chunks"],
        },
        "measurementBoundaries": {
            "frameTwo": FRAME_TWO_KIND,
            "osCompositorPresent": "NOT_MEASURED",
            "screenshot": "captured after second rAF wait completes; not first painted frame",
            "dshHandshake": "NOT_MEASURED (no independent run_events boundary)",
        },
        "stages": stages,
        "runs": runs,
        "summary": summarize_runs(runs),
    }
    result["allPassed"] = all(run.get("pass") is True for run in runs) and len(runs) == args.pairs * 2
    write_json(output / "result.json", result)
    summary_text = render_summary(result)
    (output / "summary.txt").write_text(summary_text, encoding="utf-8")
    print(summary_text, end="")
    print(f"evidence={output}")
    return 0 if result["allPassed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
