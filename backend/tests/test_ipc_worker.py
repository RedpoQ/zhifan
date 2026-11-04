"""Subprocess tests for the desktop IPC worker (NDJSON over stdio)."""

from __future__ import annotations

import base64
import json
import os
import queue
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

BACKEND_DIR = Path(__file__).resolve().parents[1]
PYTHON = os.environ.get("ZHIFAN_TEST_PYTHON") or sys.executable
MAX_FRAME = 32 * 1024 * 1024


class WorkerProcess:
    def __init__(self, home: Path, data_dir: Path) -> None:
        env = os.environ.copy()
        env["PYTHONPATH"] = str(BACKEND_DIR) + os.pathsep + env.get("PYTHONPATH", "")
        env["HOME"] = str(home)
        env["ZHIFAN_IPC_DATA_DIR"] = str(data_dir)
        env.pop("ZHIFAN_DESKTOP_MODE", None)
        self.proc = subprocess.Popen(
            [PYTHON, "-u", "-m", "app.ipc_worker"],
            cwd=BACKEND_DIR,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=env,
        )
        self.lines: queue.Queue[str] = queue.Queue()
        self.raw_lines: list[bytes] = []
        self.stderr_chunks: list[bytes] = []
        threading.Thread(target=self._pump_stdout, daemon=True).start()
        threading.Thread(target=self._pump_stderr, daemon=True).start()

    def _pump_stdout(self) -> None:
        assert self.proc.stdout is not None
        for raw in self.proc.stdout:
            self.raw_lines.append(raw)
            self.lines.put(raw.decode("utf-8").rstrip("\n"))

    def _pump_stderr(self) -> None:
        assert self.proc.stderr is not None
        for raw in self.proc.stderr:
            self.stderr_chunks.append(raw)

    def stderr_text(self) -> str:
        return b"".join(self.stderr_chunks).decode("utf-8", errors="replace")

    def send(self, message: dict) -> None:
        assert self.proc.stdin is not None
        self.proc.stdin.write(json.dumps(message).encode("utf-8") + b"\n")
        self.proc.stdin.flush()

    def send_raw(self, data: bytes) -> None:
        assert self.proc.stdin is not None
        try:
            self.proc.stdin.write(data)
            self.proc.stdin.flush()
        except (BrokenPipeError, OSError):
            pass

    def read(self, timeout: float = 20.0) -> dict:
        try:
            line = self.lines.get(timeout=timeout)
        except queue.Empty as exc:
            code = self.proc.poll()
            raise AssertionError(
                f"worker produced no frame; exit={code}; stderr={self.stderr_text()}"
            ) from exc
        return json.loads(line)

    def read_many(self, count: int, timeout: float = 30.0) -> dict[str, dict]:
        frames: dict[str, dict] = {}
        deadline = time.monotonic() + timeout
        while len(frames) < count:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise AssertionError(
                    f"expected {count} frames, got {frames}; stderr={self.stderr_text()}"
                )
            frame = self.read(remaining)
            frames[frame["id"]] = frame
        return frames

    def wait(self, timeout: float = 30.0) -> int:
        return self.proc.wait(timeout=timeout)

    def close(self) -> None:
        if self.proc.poll() is None:
            try:
                self.send({"op": "shutdown"})
            except (BrokenPipeError, OSError):
                pass
            try:
                self.proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait(timeout=10)


def spawn_worker(tmp_path: Path) -> WorkerProcess:
    home = tmp_path / "home"
    data = tmp_path / "data"
    home.mkdir()
    data.mkdir()
    return WorkerProcess(home, data)


def read_ready(worker: WorkerProcess) -> dict:
    ready = worker.read()
    assert ready["op"] == "ready", ready
    assert ready["protocol"] == 1, ready
    assert isinstance(ready["pid"], int), ready
    return ready


@pytest.fixture
def worker(tmp_path: Path):
    process = spawn_worker(tmp_path)
    read_ready(process)
    try:
        yield process
    finally:
        process.close()


def test_ready_and_health_probe(worker: WorkerProcess) -> None:
    worker.send({"op": "call", "id": "health", "method": "GET", "path": "/health"})
    frame = worker.read()
    assert frame["op"] == "result", frame
    assert frame["id"] == "health"
    assert frame["status"] == 200
    assert frame["contentType"].startswith("application/json")
    body = json.loads(frame["body"])
    assert body["status"] == "ok"
    assert body["service"] == "zhifan-backend"


def test_documents_missing_route_and_business_error(worker: WorkerProcess) -> None:
    worker.send({"op": "call", "id": "list", "method": "GET", "path": "/api/documents"})
    worker.send(
        {"op": "call", "id": "missing", "method": "GET", "path": "/api/does-not-exist"}
    )
    worker.send(
        {
            "op": "call",
            "id": "bad-upload",
            "method": "POST",
            "path": "/api/documents/upload",
            "form": {
                "fields": {},
                "file": {
                    "name": "note.txt",
                    "contentType": "text/plain",
                    "base64": base64.b64encode(b"hello").decode("ascii"),
                },
            },
        }
    )
    frames = worker.read_many(3)
    assert frames["list"]["status"] == 200
    assert "documents" in json.loads(frames["list"]["body"])
    assert frames["missing"]["status"] == 404
    assert frames["bad-upload"]["status"] == 400
    detail = json.loads(frames["bad-upload"]["body"])["detail"]
    assert detail["code"] == "UNSUPPORTED_FILE_TYPE"


def test_multipart_upload_reaches_the_real_endpoint(worker: WorkerProcess) -> None:
    content = b"# Heading\n\nA short note for the IPC upload test.\n"
    worker.send(
        {
            "op": "call",
            "id": "upload",
            "method": "POST",
            "path": "/api/documents/upload",
            "form": {
                "fields": {"title": "IPC upload"},
                "file": {
                    "name": "note.md",
                    "contentType": "text/markdown",
                    "base64": base64.b64encode(content).decode("ascii"),
                },
            },
        }
    )
    frame = worker.read(timeout=60)
    assert frame["op"] == "result", frame
    assert frame["status"] == 200, frame
    body = json.loads(frame["body"])
    assert body["documentId"]
    assert body["fileName"] == "note.md"

    worker.send({"op": "call", "id": "list", "method": "GET", "path": "/api/documents"})
    listed = json.loads(worker.read()["body"])
    assert listed["total"] == 1


def test_invalid_path_is_a_protocol_error_not_a_process_exit(worker: WorkerProcess) -> None:
    worker.send(
        {"op": "call", "id": "escape", "method": "GET", "path": "/etc/passwd"}
    )
    frame = worker.read()
    assert frame["op"] == "error", frame
    assert frame["id"] == "escape"
    assert frame["error"]["code"] == "IPC_INVALID_PATH"

    # The worker must still be alive and serving frames.
    worker.send({"op": "call", "id": "after", "method": "GET", "path": "/health"})
    assert worker.read()["status"] == 200


@pytest.mark.parametrize(
    "path", ["/api/../health", "/api/./documents", "/api/records/../../health"]
)
def test_dot_segments_cannot_escape_the_api_namespace(
    worker: WorkerProcess, path: str
) -> None:
    # The literal prefix is satisfied, but ASGITransport normalises the path, so
    # the prefix alone would let these reach routes outside /api/.
    worker.send({"op": "call", "id": "dots", "method": "GET", "path": path})
    frame = worker.read()
    assert frame["op"] == "error", frame
    assert frame["error"]["code"] == "IPC_INVALID_PATH"


def test_soft_timeout_returns_ipc_timeout(worker: WorkerProcess) -> None:
    worker.send(
        {
            "op": "call",
            "id": "slow",
            "method": "GET",
            "path": "/api/documents",
            "timeoutMs": 1,
        }
    )
    frame = worker.read()
    assert frame["op"] == "error", frame
    assert frame["error"]["code"] == "IPC_TIMEOUT"

    worker.send({"op": "call", "id": "after", "method": "GET", "path": "/health"})
    assert worker.read()["status"] == 200


def test_cancel_completes_the_same_id_with_499(worker: WorkerProcess) -> None:
    content = b"# Large\n\n" + b"line of markdown text\n" * 200_000
    worker.send(
        {
            "op": "call",
            "id": "cancel-me",
            "method": "POST",
            "path": "/api/documents/upload",
            "form": {
                "fields": {},
                "file": {
                    "name": "large.md",
                    "contentType": "text/markdown",
                    "base64": base64.b64encode(content).decode("ascii"),
                },
            },
        }
    )
    worker.send({"op": "cancel", "id": "cancel-me"})

    frame = worker.read(timeout=30)
    assert frame["id"] == "cancel-me"
    assert frame["op"] == "result", frame
    assert frame["status"] == 499, frame

    worker.send({"op": "call", "id": "after", "method": "GET", "path": "/health"})
    assert worker.read()["status"] == 200


def test_malformed_frame_exits_with_code_4(tmp_path: Path) -> None:
    process = spawn_worker(tmp_path)
    try:
        read_ready(process)
        process.send_raw(b"not json\n")
        assert process.wait(timeout=15) == 4
    finally:
        process.close()


def test_oversized_frame_exits_with_code_3(tmp_path: Path) -> None:
    process = spawn_worker(tmp_path)
    try:
        read_ready(process)
        process.send_raw(b"x" * (MAX_FRAME + 1))
        assert process.wait(timeout=60) == 3
    finally:
        process.close()


def test_shutdown_exits_zero_and_stdout_stays_protocol_only(tmp_path: Path) -> None:
    process = spawn_worker(tmp_path)
    try:
        read_ready(process)
        process.send({"op": "shutdown"})
        assert process.wait(timeout=15) == 0
        for raw in process.raw_lines:
            text = raw.decode("utf-8").rstrip("\n")
            frame = json.loads(text)
            assert frame["op"] in {"ready", "result", "error"}, frame
    finally:
        process.close()
