"""Subprocess tests for the desktop IPC worker (NDJSON over stdio).

Most of this file drives ``python -u -m app.ipc_worker`` as a real subprocess.
The quit-path checks at the end drive ``Worker.run`` in process instead, because
they need a service composition the subprocess cannot be handed from outside.
"""

from __future__ import annotations

import asyncio
import base64
import io
import json
import os
import queue
import subprocess
import sys
import threading
import time
import types
from itertools import count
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


def test_study_thread_creation_and_resume_across_ipc_restart(tmp_path: Path) -> None:
    home = tmp_path / "home"
    data = tmp_path / "data"
    home.mkdir()
    data.mkdir()

    request_ids = count()

    def call(worker: WorkerProcess, method: str, path: str, *, status=200, body=None) -> dict:
        request_id = str(next(request_ids))
        request = {"op": "call", "id": request_id, "method": method, "path": path}
        if body is not None:
            request["json"] = body
        worker.send(request)
        frame = worker.read()
        assert frame.get("id") == request_id, frame
        assert frame.get("status") == status, frame
        return json.loads(frame["body"])

    first = WorkerProcess(home, data)
    try:
        read_ready(first)
        created = call(first, "POST", "/api/study-threads", status=201, body={
            "idempotencyKey": "ipc-report-thread",
            "problemStatement": "向同事讲清实验报告的结论",
        })["bundle"]
        thread_path = f"/api/study-threads/{created['thread']['id']}"
        assert created["artifactNoteState"]["status"] == "ready"
        assert created["sourceState"]["status"] == "none"
        assert created["thread"]["conversationId"]
        note = created["artifactNoteState"]["note"]
        call(first, "POST", f"{thread_path}/checkpoints", body={
            "idempotencyKey": "ipc-report-checkpoint",
            "expectedThreadRevision": created["thread"]["revision"],
            "entryKind": "correction",
            "learnerQuote": "观察到相关性",
            "nextAction": "换一张图再解释",
            "note": {
                "confirmed": True,
                "appendMarkdown": "先说明相关性，再讲证据的边界。",
                "expectedRevision": note["revision"],
            },
        })
        saved = call(first, "GET", thread_path)
    finally:
        first.close()

    restarted = WorkerProcess(home, data)
    try:
        read_ready(restarted)
        resumed = call(restarted, "GET", thread_path)
        assert resumed == saved
        assert resumed["artifactNoteState"]["note"]["revision"] == note["revision"] + 1
        assert "相关性" in resumed["artifactNoteState"]["note"]["bodyMarkdown"]
        assert resumed["thread"]["nextAction"] == "换一张图再解释"
        challenge = call(restarted, "POST", f"{thread_path}/challenges", body={
            "idempotencyKey": "ipc-report-challenge",
            "expectedThreadRevision": resumed["thread"]["revision"],
            "mode": "manual",
            "promptBody": "图 3 能支持什么结论？",
        })["challenge"]
        submit_path = f"{thread_path}/challenges/{challenge['promptId']}/submit"
        submission = {"idempotencyKey": "ipc-report-answer", "answerText": "图中只观察到相关性。"}
        answer = call(restarted, "POST", submit_path, body=submission)["submission"]
        replay = call(restarted, "POST", submit_path, body=submission)
        assert replay["status"] == "already_applied"
        assert replay["submission"] == answer
        assert answer["formalJudgement"]["source"] == "not_judged"
        recovered = call(restarted, "GET", thread_path)
        assert recovered["activeChallenge"] is None
        # The saved answer is one snapshot: the same facts the submit receipt
        # returned are readable through IPC after a restart, and by prompt id.
        assert recovered["latestSubmission"] == answer
        read_back = call(
            restarted,
            "GET",
            f"{thread_path}/challenges/{challenge['promptId']}",
        )
        assert read_back["answerText"] == answer["answerText"]
        assert read_back["responseId"] == answer["responseId"]
        assert read_back["formalJudgement"] == answer["formalJudgement"]
        # PATCH is the revision-guarded thread update; the IPC worker must carry
        # it (the browser transport is not the only way in).
        patched = call(restarted, "PATCH", thread_path, body={
            "idempotencyKey": "ipc-report-patch",
            "expectedThreadRevision": recovered["thread"]["revision"],
            "nextAction": "明天用 /26 迁移题再练一次",
        })
        assert patched["thread"]["nextAction"] == "明天用 /26 迁移题再练一次"
        conflict = call(restarted, "PATCH", thread_path, status=409, body={
            "idempotencyKey": "ipc-report-patch-stale",
            "expectedThreadRevision": recovered["thread"]["revision"],
            "nextAction": "用旧版本再改一次",
        })
        assert conflict["detail"]["code"] == "REVISION_CONFLICT"
    finally:
        restarted.close()


def test_confirmed_note_recovers_original_after_keyless_ipc_restart(tmp_path: Path, monkeypatch) -> None:
    for name in ("DEEPSEEK_API_KEY", "ZHIFAN_LLM_API_KEY"):
        monkeypatch.delenv(name, raising=False)

    def call(worker: WorkerProcess, method: str, path: str, **payload) -> dict:
        worker.send({"op": "call", "id": path, "method": method, "path": path, **payload})
        frame = worker.read()
        assert frame["status"] == 200, frame
        return json.loads(frame["body"])

    records = "/api/external-learning-records"
    first = spawn_worker(tmp_path)
    try:
        first_pid = read_ready(first)["pid"]
        assert call(first, "GET", "/api/agent/providers")["activeProviderId"] is None
        raw_text = "\n学习者：怎么复习？\r\nAI：先试着回忆。\n"
        record = call(first, "POST", records, json={"rawText": raw_text, "dedupeKey": "ipc-note-original"})["record"]
        save = {
            "title": "从外部学习确认的笔记",
            "bodyMarkdown": "先回忆，再核对。",
            "idempotencyKey": "ipc-confirm-note",
            "externalRecordId": record["id"],
        }
        created = call(first, "POST", "/api/notes", json=save)
        assert created["status"] == "applied"
    finally:
        first.close()
    assert first.wait() == 0

    restarted = WorkerProcess(tmp_path / "home", tmp_path / "data")
    try:
        assert read_ready(restarted)["pid"] != first_pid
        note = call(restarted, "GET", f"/api/notes/{created['note']['id']}")
        assert note["revision"] == 1
        assert note["bodyMarkdown"] == save["bodyMarkdown"]
        assert note["externalSources"] == [{"recordId": record["id"], "status": "available"}]
        original = call(restarted, "GET", f"{records}/{note['externalSources'][0]['recordId']}")
        assert original == record
        assert original["rawText"] == raw_text
        assert call(restarted, "POST", "/api/notes", json=save) == {**created, "status": "already_applied"}
    finally:
        restarted.close()
    assert restarted.wait() == 0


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


def _seed_desktop_conversation(data_dir: Path) -> tuple[str, str]:
    """Write the SQLite file the worker will open (before it starts)."""

    from datetime import UTC, datetime

    from app.services.agent.agent_store import RunRecord
    from app.services.agent.conversation_service import ConversationService
    from app.services.agent_store_sqlite import build_store
    from app.storage import database

    db_path = data_dir / "index" / "zhifan.sqlite3"
    database.init_database(db_path)
    store = build_store(db_path)
    conversations = ConversationService(store)
    now = datetime.now(UTC)
    conversation = conversations.create(title="桌面历史")
    conversations.append(conversation.id, role="user", content="请出卡片")
    # New shape: artifact id lives on the assistant message refs.
    conversations.append(
        conversation.id,
        role="assistant",
        content="已为你生成卡片。",
        refs=[{"kind": "artifact", "artifactId": "art_ipc_new"}],
    )
    # Old shape: only run_events knows about this card.
    store.insert_run(
        RunRecord(
            id="run_ipc_old",
            conversation_id=conversation.id,
            state="running",
            runtime_kind="native",
            config={},
            user_input="旧卡片",
            created_at=now,
            updated_at=now,
        )
    )
    store.append_event(
        run_id="run_ipc_old",
        event_type="artifact_ready",
        timestamp=now,
        payload={"artifactId": "art_ipc_old", "kind": "openui", "rendererKind": "openui"},
    )
    return conversation.id


def test_conversation_history_returns_artifact_ids_over_desktop_ipc(tmp_path: Path) -> None:
    home = tmp_path / "home"
    data = tmp_path / "data"
    home.mkdir()
    data.mkdir()
    conversation_id = _seed_desktop_conversation(data)

    worker = WorkerProcess(home, data)
    try:
        read_ready(worker)
        worker.send(
            {
                "op": "call",
                "id": "messages",
                "method": "GET",
                "path": f"/api/conversations/{conversation_id}/messages",
            }
        )
        worker.send(
            {
                "op": "call",
                "id": "artifacts",
                "method": "GET",
                "path": f"/api/conversations/{conversation_id}/artifacts",
            }
        )
        frames = worker.read_many(2)
        messages = json.loads(frames["messages"]["body"])["messages"]
        refs = [
            ref
            for row in messages
            for ref in row["refs"]
            if isinstance(ref, dict) and ref.get("artifactId") == "art_ipc_new"
        ]
        assert len(refs) == 1, "desktop IPC must preserve the message's own artifact ref"
        artifacts = json.loads(frames["artifacts"]["body"])["artifacts"]
        assert [item["artifactId"] for item in artifacts] == ["art_ipc_old"]
    finally:
        worker.close()


# ---------------------------------------------------------------------------
# Quit path: stop accepting calls, converge live runs, then leave
# ---------------------------------------------------------------------------


class _ScriptedStdin:
    """The desktop shell's stdin pipe, already holding the frames it will send."""

    def __init__(self, frames: bytes) -> None:
        self.buffer = io.BytesIO(frames)


def _drive_worker(monkeypatch: pytest.MonkeyPatch, frames: bytes) -> list[dict]:
    """Run the real worker loop in process over scripted frames."""

    from app import ipc_worker
    from app.main import app

    out = io.BytesIO()
    monkeypatch.setattr(sys, "stdin", _ScriptedStdin(frames))
    asyncio.run(ipc_worker.Worker(app, ipc_worker.FrameWriter(out)).run())
    return [json.loads(line) for line in out.getvalue().splitlines()]


def _fake_services(shutdown) -> types.SimpleNamespace:
    return types.SimpleNamespace(runs=types.SimpleNamespace(shutdown=shutdown))


@pytest.mark.parametrize("frames", [b"", b'{"op": "shutdown"}\n'])
def test_quit_converges_live_runs_before_leaving(
    monkeypatch: pytest.MonkeyPatch, frames: bytes
) -> None:
    """EOF and ``shutdown`` both settle this session's runs before the exit.

    A POSIX DSH child is spawned with ``start_new_session=True``, so nothing
    else can stop it once the worker is gone.
    """

    from app import ipc_worker
    from app.services.agent import wiring

    calls: list[dict] = []
    monkeypatch.setattr(
        wiring, "peek_services", lambda: _fake_services(lambda **kwargs: calls.append(kwargs))
    )

    emitted = _drive_worker(monkeypatch, frames)

    assert [frame["op"] for frame in emitted] == ["ready"]
    assert calls == [
        {
            "reason": ipc_worker.SHUTDOWN_REASON,
            "timeout_seconds": ipc_worker.SHUTDOWN_TIMEOUT_SECONDS,
            # The desktop shell force-kills this process 5 s after asking it to
            # quit, so converging has to fit in a shorter total budget.
            "total_deadline_seconds": ipc_worker.SHUTDOWN_BUDGET_SECONDS,
        }
    ]
    # lib.rs waits IPC_STOP_TIMEOUT = 10 s before force-killing this process, and a
    # state write that waits on a locked database can eat several seconds on its own.
    assert ipc_worker.SHUTDOWN_BUDGET_SECONDS <= 8.0
    assert ipc_worker.SHUTDOWN_BUDGET_SECONDS < 10.0


def test_call_after_the_quit_frame_is_not_served(monkeypatch: pytest.MonkeyPatch) -> None:
    """The loop stops accepting calls before it converges anything."""

    from app.services.agent import wiring

    calls: list[dict] = []
    monkeypatch.setattr(
        wiring, "peek_services", lambda: _fake_services(lambda **kwargs: calls.append(kwargs))
    )

    emitted = _drive_worker(
        monkeypatch,
        b'{"op": "shutdown"}\n'
        b'{"op": "call", "id": "after-quit", "method": "GET", "path": "/health"}\n',
    )

    assert [frame["op"] for frame in emitted] == ["ready"]
    assert len(calls) == 1


def test_quit_survives_runs_that_fail_to_converge(monkeypatch: pytest.MonkeyPatch) -> None:
    """A failing convergence is logged, never a reason to keep the process alive.

    The next startup reconcile is the fallback, so the quit must not be blocked
    by a store that is already gone.
    """

    from app.services.agent import wiring

    def explode(**kwargs: object) -> None:
        raise RuntimeError("the store is already closed")

    monkeypatch.setattr(wiring, "peek_services", lambda: _fake_services(explode))

    emitted = _drive_worker(monkeypatch, b'{"op": "shutdown"}\n')

    assert [frame["op"] for frame in emitted] == ["ready"]


def test_quit_without_wired_services_is_a_no_op(monkeypatch: pytest.MonkeyPatch) -> None:
    """Agent wiring can legitimately be absent (failed startup); the quit still quits."""

    from app.services.agent import wiring

    monkeypatch.setattr(wiring, "peek_services", lambda: None)

    emitted = _drive_worker(monkeypatch, b'{"op": "shutdown"}\n')

    assert [frame["op"] for frame in emitted] == ["ready"]


def test_cancel_that_arrives_before_its_call_is_never_executed(
    worker: WorkerProcess,
) -> None:
    """A cancel may reach the wire before the call frame it belongs to.

    ``ipc_cancel`` and ``ipc_send`` are two commands from two threads, so the
    cancel frame can land first. A worker that only looks up live tasks drops it
    and happily runs the call that arrives next — the write the user cancelled.
    """
    worker.send({"op": "cancel", "id": "cancelled-goal"})
    worker.send(
        {
            "op": "call",
            "id": "cancelled-goal",
            "method": "POST",
            "path": "/api/goals",
            "json": {"name": "Ghost goal", "goalKind": "exam"},
        }
    )
    frame = worker.read()
    assert frame["id"] == "cancelled-goal"
    assert frame["op"] == "result", frame
    assert frame["status"] == 499, frame

    worker.send({"op": "call", "id": "list", "method": "GET", "path": "/api/goals"})
    goals = json.loads(worker.read()["body"])["goals"]
    assert goals == [], f"a cancelled request still wrote {goals}"


# ---------------------------------------------------------------------------
# Answer ordering: the flag is set before the answer can leave, not after
# ---------------------------------------------------------------------------


class _AnswerGate:
    """The writer side of the caller's observation point.

    The sink is what ``FrameWriter`` writes to, so parking a frame here parks it
    exactly where the desktop's stdout pipe would receive it: the event loop
    cannot get past ``await FrameWriter.send(...)`` while this blocks, so
    "the frame is written but not yet readable" is a deterministic state rather
    than a race the test hopes to hit.
    """

    def __init__(self) -> None:
        self.armed = False
        self.writing = threading.Event()
        self.release = threading.Event()
        self.frame: dict | None = None

    def arm(self) -> None:
        self.armed = True

    def park(self, frame: dict) -> None:
        if not self.armed or frame.get("op") not in ("result", "error"):
            return
        self.frame = frame
        self.writing.set()
        if not self.release.wait(timeout=30):
            raise AssertionError("the test never released the parked answer frame")


@pytest.mark.parametrize("answer", ["cancel", "timeout"])
def test_the_answer_leaves_only_after_the_call_is_abandoned(
    answer: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """置位在后、回答在前 is refused: no write may land once the caller can see the answer.

    Both answers — the 499 of a cancel and the ``IPC_TIMEOUT`` of a declared
    budget — are written by ``Worker._await_call`` while the handler thread is
    still inside its own transaction. The subprocess drives in
    ``test_ipc_cancelled_write.py`` cannot see the order, because they read the
    frame and only then let the handler continue; by then the answer is out.

    This drive holds the answer *inside the writer* and releases the handler's
    COMMIT while it is still held. Nothing has reached the caller, so a write
    that lands now is a write that committed after the caller was answered:
    with ``abandon()`` after the ``send``, the row appears here.

    Both ``WriteScope`` set points are covered: ``Worker._cancel`` abandons
    before it cancels the task (whose 499 is sent from ``_await_call``), and the
    timeout branch abandons before it writes ``IPC_TIMEOUT``.
    """

    from tests.ipc_write_support import (  # deferred: this module is its importee
        CommitBarrier,
        InProcessWorker,
        booted_data_root,
        call,
        note_app,
        note_facts,
    )

    database = booted_data_root(tmp_path)
    app = note_app(monkeypatch, database)
    barrier = CommitBarrier(monkeypatch)
    gate = _AnswerGate()
    note_id = f"note-answer-{answer}"
    call_id = f"answer-{answer}"
    baseline_key = f"baseline-{answer}"
    update_key = f"update-{answer}"
    baseline = {"currentRevision": 1, "revisions": [(1, baseline_key)]}

    with InProcessWorker(app, monkeypatch, on_frame=gate.park) as worker:
        ids = count()
        call(
            worker,
            ids,
            "POST",
            "/api/notes",
            json={
                "noteId": note_id,
                "title": "取消前的草稿",
                "bodyMarkdown": "基线正文。",
                "idempotencyKey": baseline_key,
            },
        )
        assert note_facts(database, note_id) == baseline

        barrier.arm()
        gate.arm()
        request = {
            "op": "call",
            "id": call_id,
            "method": "PUT",
            "path": f"/api/notes/{note_id}",
            "json": {
                "expectedRevision": 1,
                "idempotencyKey": update_key,
                "title": "取消后的标题",
                "bodyMarkdown": "这条正文只有在这次调用没有被放弃时才应该出现。",
            },
        }
        if answer == "timeout":
            request["timeoutMs"] = 250
        worker.send(request)

        assert barrier.arrived.wait(timeout=30), (
            "the handler never reached its commit, so this drive proved nothing"
        )
        if answer == "cancel":
            worker.send({"op": "cancel", "id": call_id})
        # The declared budget answers on its own.

        # The answer is written and the caller still cannot have read it.
        assert gate.writing.wait(timeout=30), "the worker never wrote an answer"
        assert gate.frame is not None
        assert gate.frame["id"] == call_id, gate.frame

        # Let the parked COMMIT run while the answer is still held. If the flag
        # were set only after the send returned, this commit would land.
        barrier.release.set()
        assert barrier.finished.wait(timeout=30), "the parked commit never settled"
        barrier.disarm()
        landed = note_facts(database, note_id)

        gate.release.set()
        frame = worker.read(timeout=30)
        assert frame["id"] == call_id, frame
        if answer == "cancel":
            assert frame["op"] == "result" and frame["status"] == 499, frame
        else:
            assert frame["op"] == "error", frame
            assert frame["error"]["code"] == "IPC_TIMEOUT", frame

    assert landed == baseline, (
        "a write committed while the caller was being answered; the abandon flag "
        f"is set after the frame left: {landed}"
    )
    assert barrier.outcome == "WriteAbandoned", barrier.outcome
    assert barrier.calls == 1, barrier.calls
