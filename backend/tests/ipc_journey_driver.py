#!/usr/bin/env python3
"""The full learning journey driven through the real desktop IPC transport.

The Tauri shell talks to the backend over NDJSON frames on stdin/stdout of
``python -u -m app.ipc_worker``. ``backend/tests/test_ipc_worker.py`` already
starts that worker as a real subprocess, but it covers protocol scenarios; this
driver walks one complete user journey through the same frames: import a
document, organize teaching, start studying, save the draft, answer once, then
restart the worker on the same data root and read every fact back.

The transport is the subject, so every request below is a frame and every fact
comes from a frame response. Nothing here opens the database, mocks a route or
reaches the page.

Why this file sits in ``backend/tests/`` and not ``scripts/``: it drives the
same worker the subprocess tests drive, needs no frontend, and its pytest
wrapper (``test_ipc_journey.py``) belongs beside it so a backend test run picks
the journey up on its own. ``scripts/`` paths are classified one by one in
``docs/TEST_GATE.md``; a new file there would need a new selection row.

Usage (from the repository root):

    bash scripts/backend-python.sh backend/tests/ipc_journey_driver.py
    bash scripts/backend-python.sh backend/tests/ipc_journey_driver.py \\
        --inject-fault missing-thread

Exit codes separate the three ways this drive can break:

    0  every step and assertion passed
    1  a journey assertion failed (the software said something unexpected)
    2  a frame could not be parsed as NDJSON JSON
    3  the worker exited before answering an outstanding frame
    4  a request or the whole journey exceeded its deadline
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import queue
import shutil
import signal
import subprocess
import sys
import threading
import time
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Iterator

BACKEND_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = BACKEND_DIR.parent

PROTOCOL_VERSION = 1
#: One request may not hang longer than this; the whole drive may not exceed
#: JOURNEY_TIMEOUT. Both are the task's resource discipline, not tuning knobs.
REQUEST_TIMEOUT = 30.0
JOURNEY_TIMEOUT = 600.0
#: Frames kept for failure evidence. Enough to see the sequence that broke.
RAW_FRAME_TAIL = 20

EXIT_PASS = 0
EXIT_ASSERTION = 1
EXIT_FRAME = 2
EXIT_WORKER_EXIT = 3
EXIT_TIMEOUT = 4

#: Stripped from the worker's environment: this journey needs no model, so a
#: provider that happened to be configured on this machine must not be reachable.
PROVIDER_ENV_VARS = (
    "DEEPSEEK_API_KEY",
    "DEEPSEEK_BASE_URL",
    "DEEPSEEK_MODEL",
    "ZHIFAN_LLM_API_KEY",
    "ZHIFAN_LLM_BASE_URL",
    "ZHIFAN_LLM_MODEL",
    "OPENAI_API_KEY",
    "ZHIFAN_DSH_BIN",
    "ZHIFAN_MCP_CONFIG",
)

SAMPLE_MARKDOWN = """# Active recall

Spacing and retrieval practice are the two levers this workspace exercises.

## Why it works

Retrieving an answer strengthens the path used to retrieve it next time.
"""

DRAFT_BODY = (
    "主动回忆是先自己检索答案，再核对反馈。间隔练习把多次检索分散开，"
    "避免只在一次学习中制造熟悉感。"
)
DRAFT_TITLE = "坑点笔记（IPC 旅程）"
ANSWER_TEXT = "主动回忆：先合上资料自己复述一遍，再拿原文核对漏掉的条件。"
UNKNOWN_THREAD_ID = "thread-does-not-exist-in-this-run"


class JourneyFailure(Exception):
    """A step or assertion failed: the candidate said something unexpected."""

    exit_code = EXIT_ASSERTION
    kind = "assertion"


class FrameFailure(JourneyFailure):
    """stdout carried a line that is not a protocol frame."""

    exit_code = EXIT_FRAME
    kind = "frame"


class WorkerExitFailure(JourneyFailure):
    """The worker process ended while a frame was still outstanding."""

    exit_code = EXIT_WORKER_EXIT
    kind = "worker_exit"


class TimeoutFailure(JourneyFailure):
    """A request or the whole journey ran past its deadline."""

    exit_code = EXIT_TIMEOUT
    kind = "timeout"


def now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds")


def run_id() -> str:
    return f"{datetime.now(UTC).strftime('%Y%m%dT%H%M%SZ')}-{os.getpid()}"


def candidate_identity() -> dict[str, Any]:
    """Which commit this evidence belongs to. Unreadable git is not a SHA."""

    def read(*args: str) -> str | None:
        try:
            return subprocess.run(
                ["git", *args],
                cwd=REPO_ROOT,
                capture_output=True,
                text=True,
                check=True,
            ).stdout.strip()
        except (OSError, subprocess.CalledProcessError):
            return None

    dirty = read("status", "--porcelain")
    return {
        "candidateSha": read("rev-parse", "HEAD") or "unknown",
        "candidateTree": read("rev-parse", "HEAD^{tree}") or "unknown",
        # A run on a dirty worktree is not a run of HEAD; say so instead of
        # letting the SHA imply more than it proves.
        "worktreeDirty": dirty is None or bool(dirty),
    }


def is_secret_key(key: str) -> bool:
    """Keys whose value must never reach evidence.

    ``idempotencyKey`` is deliberately not one of them: it is how a rerun
    replays a committed write, and it carries nothing secret.
    """

    lowered = key.lower().replace("_", "").replace("-", "")
    return any(word in lowered for word in ("token", "secret", "password", "apikey", "authorization"))


def summarize(value: Any, *, depth: int = 0, limit: int = 140) -> Any:
    """Compact, log-safe view of a response body or request payload.

    Bodies are large and carry the uploaded base64; evidence keeps the shape and
    the ids, never the payload. Values under a secret-sounding key are redacted
    even though this journey should never see one.
    """

    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for index, (key, item) in enumerate(value.items()):
            if index >= 24:
                out["…"] = f"{len(value) - 24} more keys"
                break
            if is_secret_key(key):
                out[key] = "***"
            elif isinstance(item, (dict, list)) and depth < 3:
                out[key] = summarize(item, depth=depth + 1, limit=limit)
            else:
                out[key] = summarize(item, depth=depth + 1, limit=limit)
        return out
    if isinstance(value, list):
        head = [summarize(item, depth=depth + 1, limit=limit) for item in value[:2]]
        return {"len": len(value), "first": head} if len(value) > 2 else head
    if isinstance(value, str):
        return value if len(value) <= limit else f"{value[:limit]}… ({len(value)} chars)"
    return value


def upload_form(name: str, content: bytes) -> dict[str, Any]:
    """One base64 upload frame. The bytes are replaced by their size in evidence."""

    return {
        "fields": {},
        "file": {
            "name": name,
            "contentType": "text/markdown",
            "base64": base64.b64encode(content).decode("ascii"),
        },
    }


def frame_shape(frame: dict[str, Any]) -> dict[str, Any]:
    """What was asked, without the payload bytes."""

    shape = {key: value for key, value in frame.items() if key not in ("form", "json")}
    if "form" in frame:
        form = frame["form"]
        file_spec = form.get("file") or {}
        shape["form"] = {
            "fields": form.get("fields") or {},
            "file": {
                "name": file_spec.get("name"),
                "contentType": file_spec.get("contentType"),
                "base64Bytes": len(str(file_spec.get("base64") or "")),
            },
        }
    if "json" in frame:
        shape["json"] = summarize(frame["json"])
    return shape


class FrameChannel:
    """One worker process, driven frame by frame.

    stdout is the protocol stream only (the worker redirects fd 1 to stderr), so
    a line here must be JSON or the transport is broken. Every read is bounded.
    """

    def __init__(self, *, label: str, python: str, home: Path, data_dir: Path) -> None:
        self.label = label
        self.home = home
        self.data_dir = data_dir
        env = os.environ.copy()
        env["PYTHONPATH"] = os.pathsep.join(
            [str(BACKEND_DIR)] + ([env["PYTHONPATH"]] if env.get("PYTHONPATH") else [])
        )
        env["HOME"] = str(home)
        env["ZHIFAN_IPC_DATA_DIR"] = str(data_dir)
        env["ZHIFAN_LLM_ENABLED"] = "0"
        env.pop("ZHIFAN_DESKTOP_MODE", None)
        for name in PROVIDER_ENV_VARS:
            env.pop(name, None)
        self.started_at = time.monotonic()
        self.proc = subprocess.Popen(
            [python, "-u", "-m", "app.ipc_worker"],
            cwd=BACKEND_DIR,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=env,
        )
        self._frames: queue.Queue[bytes | None] = queue.Queue()
        self.raw_frames: list[str] = []
        self.stderr_chunks: list[bytes] = []
        self.calls: list[dict[str, Any]] = []
        self.ready_ms: float | None = None
        threading.Thread(target=self._pump_stdout, daemon=True).start()
        threading.Thread(target=self._pump_stderr, daemon=True).start()

    @property
    def pid(self) -> int:
        return self.proc.pid

    def _pump_stdout(self) -> None:
        assert self.proc.stdout is not None
        for raw in self.proc.stdout:
            self._frames.put(raw)
        # EOF is a state, not an empty read: the reader must be able to tell
        # "the worker closed stdout" from "nothing arrived yet".
        self._frames.put(None)

    def _pump_stderr(self) -> None:
        assert self.proc.stderr is not None
        for raw in self.proc.stderr:
            self.stderr_chunks.append(raw)

    def stderr_tail(self, lines: int = 15) -> str:
        text = b"".join(self.stderr_chunks).decode("utf-8", errors="replace")
        return "\n".join(text.strip().splitlines()[-lines:])

    def raw_tail(self, lines: int = RAW_FRAME_TAIL) -> list[str]:
        return self.raw_frames[-lines:]

    def send(self, frame: dict[str, Any]) -> None:
        assert self.proc.stdin is not None
        data = json.dumps(frame, ensure_ascii=False).encode("utf-8") + b"\n"
        try:
            self.proc.stdin.write(data)
            self.proc.stdin.flush()
        except (BrokenPipeError, OSError) as exc:
            raise WorkerExitFailure(
                f"{self.label}: stdin closed while sending {frame.get('id')!r} "
                f"({exc}); exit={self.proc.poll()}; stderr tail:\n{self.stderr_tail()}"
            ) from exc

    def read_frame(self, *, timeout: float, expect_id: str | None = None) -> dict[str, Any]:
        try:
            raw = self._frames.get(timeout=timeout)
        except queue.Empty:
            # A silent pipe has two causes and they need different answers.
            exit_code = self.proc.poll()
            if exit_code is not None:
                raise WorkerExitFailure(
                    f"{self.label}: worker exited ({exit_code}) with no frame for "
                    f"{expect_id!r}; stderr tail:\n{self.stderr_tail()}"
                ) from None
            raise TimeoutFailure(
                f"{self.label}: no frame for {expect_id!r} within {timeout:.0f}s; "
                f"worker pid {self.proc.pid} still alive; stderr tail:\n{self.stderr_tail()}"
            ) from None
        if raw is None:
            raise WorkerExitFailure(
                f"{self.label}: stdout closed before a frame for {expect_id!r}; "
                f"exit={self.proc.poll()}; stderr tail:\n{self.stderr_tail()}"
            )
        text = raw.decode("utf-8", errors="replace").rstrip("\n")
        self.raw_frames.append(text)
        try:
            frame = json.loads(text)
        except json.JSONDecodeError as exc:
            raise FrameFailure(
                f"{self.label}: stdout line is not JSON ({exc}); line starts "
                f"{text[:200]!r}. The protocol stream must carry frames only."
            ) from exc
        if not isinstance(frame, dict):
            raise FrameFailure(f"{self.label}: frame is not a JSON object: {text[:200]!r}")
        if expect_id is not None and frame.get("id") != expect_id:
            raise FrameFailure(
                f"{self.label}: answered {frame.get('id')!r} while {expect_id!r} was "
                f"outstanding; frame={summarize(frame)}"
            )
        return frame

    def wait_ready(self) -> dict[str, Any]:
        frame = self.read_frame(timeout=REQUEST_TIMEOUT, expect_id=None)
        self.ready_ms = round((time.monotonic() - self.started_at) * 1000, 1)
        if frame.get("op") != "ready":
            raise FrameFailure(f"{self.label}: first frame is not ready: {summarize(frame)}")
        if frame.get("protocol") != PROTOCOL_VERSION:
            raise JourneyFailure(
                f"{self.label}: protocol {frame.get('protocol')!r}, expected {PROTOCOL_VERSION}"
            )
        if frame.get("pid") != self.proc.pid:
            raise JourneyFailure(
                f"{self.label}: ready frame reports pid {frame.get('pid')!r}, "
                f"process pid is {self.proc.pid}"
            )
        return frame

    def stop(self) -> dict[str, Any]:
        """Terminate the worker the way the desktop shell would, and record it."""

        if self.proc.poll() is None:
            self.proc.send_signal(signal.SIGTERM)
        try:
            self.proc.wait(timeout=REQUEST_TIMEOUT)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait(timeout=REQUEST_TIMEOUT)
        return {
            "role": self.label,
            "pid": self.proc.pid,
            "signal": "SIGTERM",
            "exitCode": self.proc.returncode,
            "readyMs": self.ready_ms,
        }

    def record_call(
        self,
        frame: dict[str, Any] | None,
        response: dict[str, Any] | None,
        *,
        elapsed_ms: float | None = None,
    ) -> None:
        entry: dict[str, Any] = {}
        if frame is not None:
            entry["request"] = frame_shape(frame)
        if response is not None:
            body: Any = None
            if response.get("body"):
                try:
                    body = json.loads(response["body"])
                except json.JSONDecodeError:
                    body = response["body"]
            entry["response"] = {
                "op": response.get("op"),
                "status": response.get("status"),
                "contentType": response.get("contentType"),
                "body": summarize(body),
            }
        if elapsed_ms is not None:
            entry["elapsedMs"] = round(elapsed_ms, 1)
        self.calls.append(entry)


class Journey:
    """The nine steps, their assertions and the evidence they produce."""

    def __init__(self, options: argparse.Namespace, evidence: Path, data_root: Path) -> None:
        self.options = options
        self.evidence = evidence
        self.data_root = data_root
        self.data_dir = data_root / "data"
        self.home = data_root / "home"
        self.deadline = time.monotonic() + JOURNEY_TIMEOUT
        self.steps: list[dict[str, Any]] = []
        self.workers: list[dict[str, Any]] = []
        self.channel: FrameChannel | None = None
        self._call_seq = 0
        # The facts this run owns. They live on the journey, not in the body of
        # one ``with`` block, so the result writer can still name them when a
        # later step fails.
        self.document_id: str | None = None
        self.unit_id: str | None = None
        self.thread_id: str | None = None
        self.note_id: str | None = None
        self.unit_title: str | None = None
        self.unit_problem: str | None = None
        self.first_pid: int | None = None
        self.draft_revision: int | None = None
        self.attempt_id: str | None = None
        self.submitted_at: str | None = None
        self.baseline: dict[str, int] = {}

    # -- recording ---------------------------------------------------------
    @contextmanager
    def step(self, title: str) -> Iterator[dict[str, Any]]:
        if time.monotonic() > self.deadline:
            raise TimeoutFailure(
                f"journey exceeded {JOURNEY_TIMEOUT:.0f}s before step "
                f"{len(self.steps) + 1} ({title})"
            )
        record: dict[str, Any] = {
            "index": len(self.steps) + 1,
            "title": title,
            "startedAt": now_iso(),
            "assertions": [],
            "calls": [],
        }
        self.steps.append(record)
        started = time.perf_counter()
        try:
            yield record
        finally:
            record["elapsedMs"] = round((time.perf_counter() - started) * 1000, 1)

    def require(
        self,
        step: dict[str, Any],
        description: str,
        condition: bool,
        *,
        observed: Any = None,
        expected: Any = None,
    ) -> None:
        if condition:
            step["assertions"].append({"assertion": description, "passed": True})
            return
        self.fail(step, description, observed=observed, expected=expected)

    def fail(
        self,
        step: dict[str, Any],
        description: str,
        *,
        observed: Any = None,
        expected: Any = None,
    ) -> None:
        """Record a broken fact and stop the journey there.

        One place, so an unexpected HTTP status and a wrong field both leave a
        failed assertion in the evidence instead of only a stack trace.
        """

        entry: dict[str, Any] = {"assertion": description, "passed": False}
        if observed is not None:
            entry["observed"] = summarize(observed)
        if expected is not None:
            entry["expected"] = summarize(expected)
        step["assertions"].append(entry)
        detail = ""
        if expected is not None or observed is not None:
            detail = f" (expected {expected!r}, observed {observed!r})"
        raise JourneyFailure(
            f"step {step['index']} ({step['title']}): assertion failed: "
            f"{description}{detail}"
        )

    # -- transport ---------------------------------------------------------
    def start_worker(self, label: str) -> FrameChannel:
        channel = FrameChannel(
            label=label,
            python=self.options.python,
            home=self.home,
            data_dir=self.data_dir,
        )
        self.workers.append({"role": label, "pid": channel.pid, "pidRecordedAt": now_iso()})
        return channel

    def call(
        self,
        step: dict[str, Any],
        method: str,
        path: str,
        *,
        json_body: dict[str, Any] | None = None,
        form: dict[str, Any] | None = None,
        expect: tuple[int, ...] = (200,),
        timeout: float = REQUEST_TIMEOUT,
    ) -> Any:
        """One frame round trip. ``body`` is returned already decoded."""

        assert self.channel is not None, "no worker is running"
        self._call_seq += 1
        frame: dict[str, Any] = {
            "op": "call",
            "id": f"j{self._call_seq:03d}",
            "method": method,
            "path": path,
        }
        if json_body is not None:
            frame["json"] = json_body
        if form is not None:
            frame["form"] = form
        self.channel.send(frame)
        started = time.perf_counter()
        try:
            response = self.channel.read_frame(timeout=timeout, expect_id=frame["id"])
        except JourneyFailure:
            # Keep what was asked even when no frame came back: the failing
            # request is the first thing anyone needs from the evidence.
            self.channel.record_call(
                frame, None, elapsed_ms=(time.perf_counter() - started) * 1000
            )
            step["calls"].append(self.channel.calls[-1])
            raise
        self.channel.record_call(
            frame, response, elapsed_ms=(time.perf_counter() - started) * 1000
        )
        step["calls"].append(self.channel.calls[-1])
        if response.get("op") == "error":
            self.fail(
                step,
                f"{method} {path} answered a frame instead of a result",
                observed=response.get("error"),
            )
        status = response.get("status")
        body_text = response.get("body") or ""
        try:
            body = json.loads(body_text) if body_text else None
        except json.JSONDecodeError as exc:
            raise FrameFailure(
                f"step {step['index']} ({step['title']}): {method} {path} returned a "
                f"body that is not JSON ({exc}): {body_text[:200]!r}"
            ) from exc
        if status not in expect:
            self.fail(
                step,
                f"{method} {path} answered {status}",
                observed=body,
                expected=list(expect),
            )
        return body

    # -- public reads used by more than one step ---------------------------
    def list_threads(self, step: dict[str, Any]) -> list[dict[str, Any]]:
        threads: list[dict[str, Any]] = []
        cursor: str | None = None
        while True:
            query = "/api/study-threads?limit=100"
            if cursor:
                query = f"{query}&cursor={cursor}"
            body = self.call(step, "GET", query)
            threads.extend(body.get("threads") or [])
            cursor = body.get("nextCursor")
            if not cursor:
                return threads

    def unit_thread(self, threads: list[dict[str, Any]], document_id: str, unit_id: str) -> dict[str, Any] | None:
        """``findOrCreateUnitThread``'s "look first" half, verbatim."""

        for thread in threads:
            source = thread.get("sourceRef") or {}
            if source.get("documentId") == document_id and source.get("learningUnitId") == unit_id:
                return thread
        return None

    def read_counts(self, step: dict[str, Any]) -> dict[str, int]:
        documents = self.call(step, "GET", "/api/documents")
        learning_units = 0
        for document in documents.get("documents") or []:
            units = self.call(step, "GET", f"/api/documents/{document['id']}/learning-units")
            learning_units += len(units.get("units") or [])
        usage = self.call(step, "GET", "/api/agent/usage/daily")
        totals = usage.get("totals") or {}
        provider_calls = sum(
            int(totals.get(name) or 0)
            for name in ("measuredCalls", "unknownCalls", "partialCalls")
        )
        return {
            "documents": int(documents.get("total") or 0),
            "learningUnits": learning_units,
            "providerCalls": provider_calls,
            "studyThreads": len(self.list_threads(step)),
        }


def prepare(run: Journey) -> None:
    """Create the isolated data root and the evidence directory."""

    for path in (run.evidence, run.data_root, run.data_dir, run.home):
        path.mkdir(parents=True, exist_ok=True)
    print(f"data root: {run.data_root}", flush=True)


def journey(run: Journey) -> None:
    """Walk the nine steps on an already-built run. Raises on the first broken fact.

    The caller owns ``run``, so a step that fails still leaves its partial steps,
    assertions and frames behind for the result file. Each step is its own
    function: they share facts through ``run``, not through a 400-line body.
    """

    prepare(run)
    for step in (
        step_health,
        step_upload,
        step_organize,
        step_start_learning,
        step_draft,
        step_answer,
        step_shutdown,
        step_restart,
        step_increments,
    ):
        step(run)
    stopped = run.channel.stop()
    run.workers[-1].update(stopped)


def step_health(run: Journey) -> None:
    """Step: the worker starts and the app answers over the frames."""

    with run.step("1 health: worker ready and /health over frames") as step:
        run.channel = run.start_worker("first")
        ready = run.channel.wait_ready()
        step["readyFrame"] = summarize(ready)
        step["readyMs"] = run.channel.ready_ms
        health = run.call(step, "GET", "/health")
        run.require(step, "ready frame carries protocol 1", ready.get("protocol") == 1)
        run.require(step, "ready frame pid is the process pid", ready.get("pid") == run.channel.pid)
        run.require(step, "/health reports status ok", health.get("status") == "ok", observed=health.get("status"))
        run.require(
            step,
            "/health names the zhifan backend",
            health.get("service") == "zhifan-backend",
            observed=health.get("service"),
        )
        step["version"] = health.get("version")
        run.baseline = run.read_counts(step)
        step["baseline"] = run.baseline
        run.require(
            step,
            "the isolated data root starts empty",
            run.baseline == {"documents": 0, "learningUnits": 0, "providerCalls": 0, "studyThreads": 0},
            observed=run.baseline,
        )
        print(f"PASS 1 ready in {run.channel.ready_ms} ms, /health ok, counts {run.baseline}", flush=True)


def step_upload(run: Journey) -> None:
    """Step: import one Markdown document as an upload frame."""

    with run.step("2 upload: Markdown arrives as a base64 form frame") as step:
        sample = run.evidence / "sample.md"
        sample.write_text(SAMPLE_MARKDOWN, encoding="utf-8")
        uploaded = run.call(
            step,
            "POST",
            "/api/documents/upload",
            form=upload_form("sample.md", sample.read_bytes()),
            expect=(200, 201),
        )
        run.document_id = uploaded.get("documentId")
        run.require(
            step,
            "upload returns a documentId",
            isinstance(run.document_id, str) and bool(run.document_id),
            observed=run.document_id,
        )
        run.require(step, "upload keeps the file name", uploaded.get("fileName") == "sample.md", observed=uploaded.get("fileName"))
        run.require(step, "upload reached status ready", uploaded.get("status") == "ready", observed=uploaded.get("status"))
        listed = run.call(step, "GET", "/api/documents")
        ids = [item.get("id") for item in listed.get("documents") or []]
        run.require(step, "the document is listed once", ids == [run.document_id], observed=ids)
        step["documentId"] = run.document_id
        print(f"PASS 2 uploaded document {run.document_id} (ready)", flush=True)


def step_organize(run: Journey) -> None:
    """Step: organize teaching units through the same public endpoint."""

    with run.step("3 organize: explicit teaching organization then read units") as step:
        generated = run.call(
            step,
            "POST",
            f"/api/documents/{run.document_id}/generate-learning-units",
            json_body={},
            expect=(200, 201),
        )
        run.require(
            step,
            "organizing teaching generated at least one unit",
            int(generated.get("generated") or 0) > 0,
            observed=generated.get("generated"),
        )
        units = run.call(step, "GET", f"/api/documents/{run.document_id}/learning-units")
        unit_rows = units.get("units") or []
        run.require(step, "the document reads back its units", len(unit_rows) > 0, observed=len(unit_rows))
        run.require(
            step,
            "every unit belongs to this document",
            all(row.get("documentId") == run.document_id for row in unit_rows),
            observed=[row.get("documentId") for row in unit_rows],
        )
        run.unit_id = unit_rows[0].get("id")
        run.require(
            step,
            "the first unit has an id",
            isinstance(run.unit_id, str) and bool(run.unit_id),
            observed=run.unit_id,
        )
        # The explicit start action needs the unit's own words, so they travel
        # on the run rather than only inside this step.
        run.unit_title = unit_rows[0].get("title")
        run.unit_problem = unit_rows[0].get("summary") or run.unit_title
        step["documentId"] = run.document_id
        step["unitId"] = run.unit_id
        step["unitCount"] = len(unit_rows)
        print(f"PASS 3 organized {len(unit_rows)} unit(s); first is {run.unit_id}", flush=True)


def step_start_learning(run: Journey) -> None:
    """Step: explicit start: look first, then create one thread."""

    options = run.options
    with run.step("4 start learning: explicit action creates one thread") as step:
        before_start = run.list_threads(step)
        run.require(step, "no thread exists before the explicit action", before_start == [], observed=len(before_start))
        created = run.call(
            step,
            "POST",
            "/api/study-threads",
            json_body={
                "idempotencyKey": f"ipc-journey-thread-{options.run_id}",
                "title": run.unit_title,
                "problemStatement": run.unit_problem,
                "sourceRef": {"documentId": run.document_id, "learningUnitId": run.unit_id},
            },
            expect=(200, 201),
        )
        bundle = created.get("bundle") or {}
        thread = bundle.get("thread") or {}
        run.thread_id = thread.get("id")
        run.require(
            step,
            "the thread has an id",
            isinstance(run.thread_id, str) and bool(run.thread_id),
            observed=run.thread_id,
        )
        source_state = bundle.get("sourceState") or {}
        run.require(
            step,
            "the thread is bound to ready source material",
            source_state.get("status") == "ready",
            observed=source_state.get("status"),
        )
        source = source_state.get("source") or {}
        run.require(
            step,
            "the bound source is the unit that was started",
            (source.get("documentId"), source.get("learningUnitId")) == (run.document_id, run.unit_id),
            observed=source,
        )
        note = (bundle.get("artifactNoteState") or {}).get("note") or {}
        run.note_id = note.get("id")
        run.require(
            step,
            "the thread owns a draft note",
            isinstance(run.note_id, str) and bool(run.note_id),
            observed=run.note_id,
        )
        run.require(step, "the draft starts at revision 1", note.get("revision") == 1, observed=note.get("revision"))
        found = run.unit_thread(run.list_threads(step), run.document_id, run.unit_id) or {}
        run.require(
            step,
            "the look-first half of 开始学习 now finds this thread",
            found.get("id") == run.thread_id,
            observed=found.get("id"),
            expected=run.thread_id,
        )
        step.update(
            threadId=run.thread_id,
            noteId=run.note_id,
            threadRevision=thread.get("revision"),
        )
        print(
            f"PASS 4 started thread {run.thread_id} on unit {run.unit_id} "
            f"(draft {run.note_id} rev {note.get('revision')})",
            flush=True,
        )


def step_draft(run: Journey) -> None:
    """Step: save the draft through the note write the workbench uses."""

    options = run.options
    with run.step("5 draft: revision-guarded note write then read it back") as step:
        saved = run.call(
            step,
            "PUT",
            f"/api/notes/{run.note_id}",
            json_body={
                "expectedRevision": 1,
                "idempotencyKey": f"ipc-journey-draft-{options.run_id}",
                "title": DRAFT_TITLE,
                "bodyMarkdown": DRAFT_BODY,
            },
        )
        saved_note = saved.get("note") or {}
        run.draft_revision = saved_note.get("revision")
        run.require(
            step,
            "saving the draft wrote exactly one revision",
            run.draft_revision == 2,
            observed=run.draft_revision,
            expected=2,
        )
        run.require(
            step,
            "the saved body is the draft body",
            saved_note.get("bodyMarkdown") == DRAFT_BODY,
            observed=saved_note.get("bodyMarkdown"),
        )
        reread = run.call(step, "GET", f"/api/study-threads/{run.thread_id}")
        reread_note = (reread.get("artifactNoteState") or {}).get("note") or {}
        run.require(
            step,
            "the thread bundle reads the same revision",
            reread_note.get("revision") == run.draft_revision,
            observed=reread_note.get("revision"),
        )
        run.require(step, "the thread bundle reads the same body", reread_note.get("bodyMarkdown") == DRAFT_BODY)
        step["noteRevision"] = run.draft_revision
        print(f"PASS 5 draft saved at revision {run.draft_revision} and read back from the bundle", flush=True)


def step_answer(run: Journey) -> None:
    """Step: one recorded answer, with the judgement the backend gives."""

    options = run.options
    with run.step("6 answer: one Attempt with its recorded judgement") as step:
        question = run.call(
            step,
            "POST",
            f"/api/documents/{run.document_id}/learning-units/{run.unit_id}/recall",
        )
        question_id = question.get("questionId")
        run.require(
            step,
            "the recall question has an id",
            isinstance(question_id, str) and bool(question_id),
            observed=question_id,
        )
        run.require(
            step,
            "the question is the model-free source-bound recall instrument",
            question.get("generationPath") == "source_bound_recall_v1",
            observed=question.get("generationPath"),
        )
        record = run.call(
            step,
            "POST",
            f"/api/recall/questions/{question_id}/answer",
            json_body={
                "idempotencyKey": f"ipc-journey-answer-{options.run_id}",
                "answer": ANSWER_TEXT,
                "action": "answer",
            },
        )
        run.attempt_id = record.get("attemptId")
        run.require(
            step,
            "the answer produced an Attempt",
            isinstance(run.attempt_id, str) and bool(run.attempt_id),
            observed=run.attempt_id,
        )
        run.require(
            step,
            "the Attempt keeps the submitted text",
            record.get("rawAnswer") == ANSWER_TEXT,
            observed=record.get("rawAnswer"),
        )
        evaluation = record.get("systemEvaluation") or {}
        run.require(
            step,
            "no rubric judged it (no model ran): result unknown",
            evaluation.get("result") == "unknown",
            observed=evaluation.get("result"),
        )
        run.require(
            step,
            "the Attempt records how it was observed",
            isinstance(record.get("observationKind"), str) and bool(record.get("observationKind")),
            observed=record.get("observationKind"),
        )
        history = run.call(step, "GET", f"/api/documents/{run.document_id}/history")
        attempt_ids = [row.get("attemptId") for row in history.get("attempts") or []]
        run.require(step, "the document history lists this Attempt", attempt_ids == [run.attempt_id], observed=attempt_ids)
        run.submitted_at = record.get("answerSubmittedAt")
        step.update(
            questionId=question_id,
            attemptId=run.attempt_id,
            judgement={
                "result": evaluation.get("result"),
                "observationKind": record.get("observationKind"),
                "activity": record.get("activity"),
                "generationPath": record.get("generationPath"),
                "submittedAt": run.submitted_at,
            },
        )
        print(
            f"PASS 6 Attempt {run.attempt_id} recorded "
            f"({record.get('observationKind')}/{evaluation.get('result')})",
            flush=True,
        )


def step_shutdown(run: Journey) -> None:
    """Step: the desktop shell goes away; the process dies."""

    with run.step("7 shutdown: SIGTERM ends the worker") as step:
        assert run.channel is not None
        stopped = run.channel.stop()
        run.workers[0].update(stopped)
        run.require(step, "the worker process ended", run.channel.proc.poll() is not None, observed=run.channel.proc.returncode)
        run.require(
            step,
            "SIGTERM is what ended it (negative exit code)",
            stopped["exitCode"] is not None and stopped["exitCode"] < 0,
            observed=stopped["exitCode"],
        )
        step["worker"] = stopped
        step["stderrTail"] = run.channel.stderr_tail(5)
        run.first_pid = stopped["pid"]
        print(f"PASS 7 worker pid {stopped['pid']} stopped by SIGTERM (exit {stopped['exitCode']})", flush=True)


def step_restart(run: Journey) -> None:
    """Step: a new worker on the same data root must see every fact."""

    with run.step("8 restart: same data root, new worker, same facts") as step:
        run.channel = run.start_worker("restarted")
        ready = run.channel.wait_ready()
        run.require(
            step,
            "the restarted worker is a different process",
            run.channel.pid != run.first_pid,
            observed=run.channel.pid,
            expected=f"!= {run.first_pid}",
        )
        run.require(step, "the restarted worker speaks protocol 1", ready.get("protocol") == 1)
        step["readyMs"] = run.channel.ready_ms
        step["pids"] = {"before": run.first_pid, "after": run.channel.pid}
        step["dataRoot"] = str(run.data_dir)

        # Negative control: read a thread that cannot exist. This must fail with
        # a named assertion instead of passing on a resource nobody read.
        read_thread_id = (
            UNKNOWN_THREAD_ID if run.options.inject_fault == "missing-thread" else run.thread_id
        )
        step["threadReadId"] = read_thread_id
        bundle = run.call(step, "GET", f"/api/study-threads/{read_thread_id}")
        reread_thread = bundle.get("thread") or {}
        run.require(
            step,
            "the same thread reads back",
            reread_thread.get("id") == run.thread_id,
            observed=reread_thread.get("id"),
            expected=run.thread_id,
        )
        reread_note = (bundle.get("artifactNoteState") or {}).get("note") or {}
        run.require(
            step,
            "the draft is the same note",
            reread_note.get("id") == run.note_id,
            observed=reread_note.get("id"),
            expected=run.note_id,
        )
        run.require(
            step,
            "the draft revision did not move across the restart",
            reread_note.get("revision") == run.draft_revision,
            observed=reread_note.get("revision"),
            expected=run.draft_revision,
        )
        run.require(step, "the draft body is what was saved", reread_note.get("bodyMarkdown") == DRAFT_BODY)

        attempt = run.call(step, "GET", f"/api/documents/{run.document_id}/history/{run.attempt_id}")
        run.require(
            step,
            "the Attempt reads back unchanged",
            attempt.get("attemptId") == run.attempt_id,
            observed=attempt.get("attemptId"),
            expected=run.attempt_id,
        )
        run.require(step, "the Attempt keeps its submitted text", attempt.get("rawAnswer") == ANSWER_TEXT)
        run.require(
            step,
            "the Attempt keeps the judgement it was recorded with",
            (attempt.get("systemEvaluation") or {}).get("result") == "unknown",
            observed=(attempt.get("systemEvaluation") or {}).get("result"),
        )
        run.require(
            step,
            "the Attempt keeps its submit time",
            attempt.get("answerSubmittedAt") == run.submitted_at,
            observed=attempt.get("answerSubmittedAt"),
        )

        # 开始学习 again: the look-first half must find the thread, so the same
        # unit cannot gain a second one.
        threads = run.list_threads(step)
        found = run.unit_thread(threads, run.document_id, run.unit_id) or {}
        run.require(
            step,
            "the same unit still resolves to the original thread",
            found.get("id") == run.thread_id,
            observed=found.get("id"),
            expected=run.thread_id,
        )
        run.require(step, "the unit did not gain a second thread", len(threads) == 1, observed=len(threads))
        print(
            f"PASS 8 restarted pid {run.first_pid} -> {run.channel.pid} on the same data root; "
            f"thread {run.thread_id}, draft rev {reread_note.get('revision')}, "
            f"Attempt {attempt.get('attemptId')}",
            flush=True,
        )


def step_increments(run: Journey) -> None:
    """Step: side effects the journey is allowed to have."""

    with run.step("9 increments: what the journey wrote, and what it did not") as step:
        after = run.read_counts(step)
        deltas = {key: after[key] - run.baseline[key] for key in after}
        step["baseline"] = run.baseline
        step["after"] = after
        step["deltas"] = deltas
        run.require(step, "documents grew by exactly this one upload", deltas["documents"] == 1, observed=deltas["documents"], expected=1)
        run.require(step, "study_threads grew by exactly one", deltas["studyThreads"] == 1, observed=deltas["studyThreads"], expected=1)
        run.require(step, "no model call was made", deltas["providerCalls"] == 0, observed=deltas["providerCalls"], expected=0)
        run.require(step, "organizing teaching created units", deltas["learningUnits"] > 0, observed=deltas["learningUnits"])
        print(f"PASS 9 increments {deltas}", flush=True)


def write_result(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--evidence",
        type=Path,
        default=None,
        help="evidence directory (default: .logs/ipc-journey/<run-id>)",
    )
    parser.add_argument(
        "--data-root",
        type=Path,
        default=None,
        help="isolated data root (default: .logs/test-data/ipc-journey-<run-id>)",
    )
    parser.add_argument(
        "--python",
        default=os.environ.get("ZHIFAN_TEST_PYTHON") or sys.executable,
        help="interpreter that runs the IPC worker",
    )
    parser.add_argument(
        "--inject-fault",
        choices=("none", "missing-thread"),
        default="none",
        help=(
            "negative control: 'missing-thread' makes step 8 read a thread that "
            "cannot exist, so the drive must fail with a named assertion"
        ),
    )
    options = parser.parse_args(argv)
    options.run_id = run_id()
    if options.evidence is None:
        options.evidence = REPO_ROOT / ".logs" / "ipc-journey" / options.run_id
    options.evidence = options.evidence.resolve()
    options.owns_data_root = options.data_root is None
    if options.data_root is None:
        options.data_root = REPO_ROOT / ".logs" / "test-data" / f"ipc-journey-{options.run_id}"
    options.data_root = options.data_root.resolve()
    return options


def main(argv: list[str] | None = None) -> int:
    options = parse_args(argv)
    result_path = options.evidence / "result.json"
    outcome: dict[str, Any] = {
        "result": "RUNNING",
        "scope": "full learning journey over the desktop IPC transport (NDJSON frames)",
        "runId": options.run_id,
        "startedAt": now_iso(),
        "injectedFault": options.inject_fault,
        **candidate_identity(),
        "python": options.python,
        "evidence": str(options.evidence),
        "dataRoot": str(options.data_root),
        "journeyTimeoutSeconds": JOURNEY_TIMEOUT,
        "requestTimeoutSeconds": REQUEST_TIMEOUT,
    }
    run: Journey | None = None
    exit_code = EXIT_PASS
    try:
        run = Journey(options, options.evidence, options.data_root)
        journey(run)
        if options.inject_fault != "none":
            # Reaching the end with an injected fault means the drive did not
            # notice the missing resource; that is a failure, not a pass.
            exit_code = EXIT_ASSERTION
            outcome["result"] = "FAIL"
            outcome["failure"] = {
                "kind": "injection_not_detected",
                "message": f"injected fault {options.inject_fault!r} did not fail any step",
            }
        else:
            outcome["result"] = "PASS"
    except JourneyFailure as failure:
        exit_code = failure.exit_code
        outcome["result"] = "FAIL"
        outcome["failure"] = {
            "kind": failure.kind,
            "exitCode": failure.exit_code,
            "message": str(failure),
            "rawFrames": run.channel.raw_tail() if run and run.channel else [],
            "stderrTail": run.channel.stderr_tail() if run and run.channel else "",
        }
        print(f"FAIL {failure.kind}: {failure}", file=sys.stderr, flush=True)
    except Exception as failure:  # noqa: BLE001 - the drive must always leave evidence
        exit_code = EXIT_ASSERTION
        outcome["result"] = "FAIL"
        outcome["failure"] = {
            "kind": "unexpected_error",
            "exitCode": exit_code,
            "message": f"{type(failure).__name__}: {failure}",
            "rawFrames": run.channel.raw_tail() if run and run.channel else [],
            "stderrTail": run.channel.stderr_tail() if run and run.channel else "",
        }
        print(f"FAIL unexpected {type(failure).__name__}: {failure}", file=sys.stderr, flush=True)
    finally:
        if run is not None:
            if run.channel is not None and run.channel.proc.poll() is None:
                run.channel.stop()
            outcome["steps"] = run.steps
            outcome["workers"] = run.workers
            outcome["pidBefore"] = run.workers[0].get("pid") if run.workers else None
            outcome["pidAfter"] = run.workers[-1].get("pid") if run.workers else None
            outcome["threadId"] = run.thread_id
            outcome["documentId"] = run.document_id
            outcome["unitId"] = run.unit_id
            outcome["noteId"] = run.note_id
            outcome["noteRevision"] = run.draft_revision
            outcome["attemptId"] = run.attempt_id
            outcome["submittedAt"] = run.submitted_at
            outcome["assertions"] = {
                "total": sum(len(step["assertions"]) for step in run.steps),
                "failed": sum(
                    1 for step in run.steps for item in step["assertions"] if not item["passed"]
                ),
            }
        outcome["finishedAt"] = now_iso()
        outcome["exitCode"] = exit_code
        write_result(result_path, outcome)
        print(f"evidence={result_path}", flush=True)
        if exit_code == EXIT_PASS and options.owns_data_root:
            shutil.rmtree(options.data_root, ignore_errors=True)
        elif exit_code != EXIT_PASS:
            print(f"data root kept for diagnosis: {options.data_root}", file=sys.stderr, flush=True)
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
