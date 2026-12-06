#!/usr/bin/env python3
"""Soak the real learning flow: loop the real user path and classify what breaks.

Why this exists: `scripts/verify-real-flow.py` answers "can this flow work once,
with a real model?" for one combination of material, demo and practice. It cannot
answer the question a user actually asks — "if I use this every day, will it
break?" That question is about repetition, state that survives a restart, reads
that race a writer, and the materials people really import (chaptered, one block,
near-empty). Answering it by hand takes a day; this script loops it.

One round is one short study session, driven over HTTP exactly like the app:

  ensure material -> learning units -> open thread -> learning context ->
  coach run (real model) -> explainer -> practice pack -> practice submit

Dimensions rotate deterministically, so coverage is reported, not hoped for:

  material    chaptered / single-block / tiny (<200 chars)
  demo        default complexity / forceInteractive / same unit asked twice
  practice    correct / wrong / hint used / same idempotencyKey twice
  restart     every --restart-every rounds: stop the backend, start it, then read
              the same document, thread, pack and review rows back, and compare
              file-level facts (journal mode, migration ledger, row counts)
  concurrency every --concurrency-every rounds: two runs, both polled by two
              readers at once (the #421 shape), and every 5xx/dropped read counted

Design rules this script holds itself to:

  * Quota self-protection. Tokens and provider calls are read from the backend's
    own `provider_calls` totals after every round. Exceeding `--max-tokens` or
    `--max-model-calls`, or `--max-consecutive-fail` rounds in a row not `ok`,
    stops the run immediately. A failed round is never retried to burn quota; the
    only bounded retry is the read of an already-created run, which costs no
    tokens and whose retry count is reported as evidence, not hidden.
  * No busy loop. The optional `--load N` readers sleep between requests and are
    threads of this process, so nothing can be orphaned. Every child process this
    script starts is recorded in `processes.json` and its exit is confirmed before
    the summary is written.
  * Failures keep their evidence. Each failure directory carries the step, HTTP
    status, run id, elapsed time, the response body, and the last 40 lines of the
    backend log. "flake" is not a category.
  * Interruptible and resumable. One line per round is appended to
    `progress.jsonl`; `state.json` is rewritten after each round; `--resume DIR`
    continues from the last complete line, and a torn final line is ignored.

Usage:
  bash scripts/backend-python.sh "$PWD/scripts/soak-real-flow.py" --hours 6
  bash scripts/backend-python.sh "$PWD/scripts/soak-real-flow.py" --max-rounds 3
  bash scripts/backend-python.sh "$PWD/scripts/soak-real-flow.py" --resume .logs/soak/<stamp>

Exit status: 0 when the last round was `ok` and no failure category was recorded
by an interrupted run; 1 otherwise. A quota stop is exit 2. A blocked start
(missing key, missing venv) is exit 3, so a wrapper can tell "did not run" from
"ran and found something".
"""

from __future__ import annotations

import argparse
import json
import os
import signal
import socket
import sqlite3
import subprocess
import sys
import threading
import time
import traceback
import urllib.error
import urllib.request
import uuid
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BACKEND = ROOT / "backend"
VENV_PYTHON = BACKEND / ".venv" / "bin" / "python"
SOAK_ROOT = ROOT / ".logs" / "soak"

#: Enough build output to catch a stack trace, few enough to read in a report.
BACKEND_TAIL_LINES = 40
#: Label for rounds that predate --phase: they ran before the explainer fix.
PRE_FIX_PHASE = "A-pre-444"
#: The read retry budget for an already-created run. Costs no tokens.
READ_RETRIES = 5

# ---------------------------------------------------------------------------
# Materials: the three shapes people actually import
# ---------------------------------------------------------------------------

#: `chaptered` has three top-level headings, so the product must produce three
#: chapters. `single` is one block with no section headings: one chapter named by
#: the material. `tiny` is under 200 characters: one chapter, and the model path
#: is genuinely starved — it is here because users save notes like this.
MATERIALS: dict[str, dict[str, object]] = {
    "chaptered": {
        "expect_units": (3, 3),
        "text": """# TCP 建连与断连

## 一句话结论

三次握手让双方交换并确认各自的初始序列号（ISN），四次挥手让两个方向分别关闭。

## 为什么不是简单两步

如果只有两步，被动方无法确认自己的初始序列号是否已被对方确认。

## 常见误区

把 HTTP 持久连接和 TCP 连接状态混为一谈；认为 TIME_WAIT 是浪费。

# TCP 重传与超时

## 重传从何而来

发送方在 RTO 内没收到确认就重发，RTO 由 RTT 估计动态调整。

## 快速重传

收到三个重复 ACK 时不必等 RTO 到期，直接重发丢失的段。

# TCP 流量控制

## 接收窗口

接收方通过窗口字段告诉发送方自己还能收多少字节，避免把接收缓冲撑爆。

## 零窗口

窗口为零时发送方停止发送并定期探测，避免双方互相等待死锁。
""",
    },
    "single": {
        "expect_units": (1, 1),
        "text": """# 关掉一个长期拖延的项目的正确顺序

先写清楚这个项目当初要解决的那个具体问题，以及现在它是否还成立。如果问题已经
不成立，项目应该被关闭而不是被继续维护，因为维护成本会持续消耗你真正想做的事。

然后盘点已经投入的资源：时间、金钱、已经建立的关系。沉没成本不是继续投入的理由，
它只是已经花掉的账。把"我已经投入这么多"和"它现在还有价值吗"分开判断。

接着处理对人、对外的承诺。提前告知比拖延到截止日期更省成本，也更容易获得理解。
明确的结束时间点会让收尾变得可执行，而不是无限期挂着。

最后写一段复盘：为什么它没有变成你期望的样子，下次立项时你会提前确认什么。
这段复盘是这个项目留下的唯一长期资产，比代码或文档都重要。

把项目从所有活跃列表里移走，只保留一个明确的归档位置和一行说明，这样你不再每天
被它提醒。收尾完成的标准是：你不再需要为它做任何决定。
""",
    },
    "tiny": {
        "expect_units": (1, 1),
        "text": """# FSRS 间隔重复

卡片到期后按记忆强度给下一次复习时间；答错就缩短间隔，答对就拉长。
""",
    },
}
MATERIAL_ORDER = ("chaptered", "single", "tiny")

EXPLAINER_ORDER = ("default", "forceInteractive", "repeat")
PRACTICE_ORDER = ("correct", "wrong", "hint", "duplicate")


def dimensions_for(number: int) -> dict[str, str]:
    """The combination round `number` exercises.

    Material and practice have coprime cycle lengths (3 and 4), so every pair comes
    up within 12 rounds. Demo shares the material's cycle length, so a plain
    `number % 3` would pin it to the material and never test `repeat` against a
    chaptered import. The carry adds one step per material cycle, which walks demo
    through all three values for each material.
    """
    material_index = (number - 1) % len(MATERIAL_ORDER)
    demo_index = (
        (number - 1) + (number - 1) // len(MATERIAL_ORDER)
    ) % len(EXPLAINER_ORDER)
    return {
        "material": MATERIAL_ORDER[material_index],
        "demo": EXPLAINER_ORDER[demo_index],
        "practice": PRACTICE_ORDER[(number - 1) % len(PRACTICE_ORDER)],
    }

STEP_EXPECTED_KEYS = {
    "upload": ("documentId",),
    "units": ("units",),
}

# ---------------------------------------------------------------------------
# Failure classification
# ---------------------------------------------------------------------------

#: One category per cause a reader can act on. `unclassified` exists so no
#: failure can be dismissed by renaming it; it carries the raw message.
CATEGORIES = {
    "provider_error": "the model provider answered with an error (transport, credential, quota)",
    "generation_rejected": "the model answered, but its output broke one of the product's own content rules, so the request failed",
    "run_stalled": "the run was created but never reached a terminal state inside the timeout",
    "backend_5xx": "the backend answered 5xx outside a provider error",
    "read_contention": "a concurrent read of an existing run returned 5xx and the bounded retry budget ran out",
    "schema_mismatch": "a 2xx response was missing a field the flow needs",
    "idempotency_not_honored": "repeating an idempotencyKey did not replay the first result, or a regenerate returned answered items",
    "practice_item_locked": "an item the soak had not answered in this thread was refused as already submitted",
    "persistence_regression": "state read back after a restart differs from the state before it",
    "material_not_grounded": "the coach answered as if no material was selected while material was sent",
    "model_unavailable": "no usable model/runtime was configured, so the model path could not run",
    "backend_unavailable": "the backend did not become healthy, or exited during the round",
    "budget_exceeded": "a step took longer than its own budget",
    "unclassified": "cause not identified by the classifier; the raw message is the evidence",
}


def error_code(body: object) -> str | None:
    """The product's own error code, which says more than the HTTP status."""
    if isinstance(body, dict):
        detail = body.get("detail")
        if isinstance(detail, dict) and isinstance(detail.get("code"), str):
            return detail["code"]
        if isinstance(body.get("code"), str):
            return body["code"]
    return None


def classify_failure(
    *,
    step: str,
    message: str,
    http_status: int | None = None,
    run_state: str | None = None,
    hint: str | None = None,
    code: str | None = None,
) -> str:
    """Name the cause. Never returns a word that hides it.

    A step that already knows its cause passes `hint`. Otherwise the message, the
    product's error `code` and the HTTP status decide. The order matters: a 503
    whose code is MODEL_GENERATION_FAILED is the model's output being rejected by
    a product rule, which is a different job from a provider outage.
    """
    if hint:
        return hint
    text = f"{step} {message} {run_state or ''}".lower()
    if code in {"MODEL_GENERATION_FAILED", "INVALID_MODEL_RESPONSE"}:
        # The provider answered; the answer could not be used. That is the product's
        # generation budget/contract problem, not a transport failure.
        return "generation_rejected"
    if code == "MODEL_NOT_CONFIGURED":
        return "model_unavailable"
    if code in {
        "PROVIDER_REQUEST_FAILED",
        "PROVIDER_UNAVAILABLE",
        "AUTH_INVALID",
        "MODEL_NOT_ENTITLED",
        "RATE_LIMITED",
    }:
        return "provider_error"
    if code in {"STALE_CONTEXT", "REVISION_CONFLICT", "CONTENT_REVISION_SUPERSEDED"}:
        return "read_contention"
    if code == "PRACTICE_PACK_ITEM_ALREADY_SUBMITTED":
        return "practice_item_locked"
    if code == "IDEMPOTENCY_CONFLICT":
        return "idempotency_not_honored"
    if code == "RESOURCE_NOT_FOUND":
        return "persistence_regression"
    if http_status == 503 and ("not_configured" in text or "model" in text):
        return "model_unavailable"
    if any(word in text for word in ("401", "403", "quota", "rate limit", "429")):
        return "provider_error"
    if "provider" in text or "upstream" in text or "gateway" in text:
        return "provider_error"
    if "no material" in text or "not_grounded" in text:
        return "material_not_grounded"
    if http_status is not None and http_status >= 500:
        if step.startswith("poll") or "get-run" in text or run_state:
            return "read_contention"
        return "backend_5xx"
    if http_status == 409:
        return "read_contention"
    if "persistence" in text or "restart" in text:
        return "persistence_regression"
    if "missing" in text and "field" in text:
        return "schema_mismatch"
    if "stall" in text or "did not finish" in text or "timeout" in text:
        return "run_stalled"
    return "unclassified"


class StepFailure(RuntimeError):
    """A step's own verdict, carrying what the classifier and evidence need."""

    def __init__(
        self,
        message: str,
        *,
        hint: str | None = None,
        http_status: int | None = None,
        run_id: str | None = None,
        body: object = None,
        payload: dict | None = None,
    ) -> None:
        super().__init__(message)
        self.hint = hint
        self.http_status = http_status
        self.run_id = run_id
        self.body = body
        self.payload = payload or {}
        self.code = error_code(body)


# ---------------------------------------------------------------------------
# Small utilities
# ---------------------------------------------------------------------------


def read_tail(path: Path, lines: int = BACKEND_TAIL_LINES) -> list[str]:
    """The last `lines` lines of a log, without loading the whole file twice."""
    if not path.exists():
        return [f"<no log at {path}>"]
    with path.open("r", encoding="utf-8", errors="replace") as handle:
        return [line.rstrip("\n") for line in handle.readlines()[-lines:]]


def percentile(values: list[float], fraction: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(len(ordered) - 1, int(len(ordered) * fraction))
    return ordered[index]


def free_port(start: int) -> int:
    for port in range(start, start + 40):
        with socket.socket() as sock:
            if sock.connect_ex(("127.0.0.1", port)) != 0:
                return port
    raise SystemExit(f"BLOCKED: no free port from {start}")


def resolve_api_key(explicit: str | None) -> str:
    if explicit:
        return explicit
    if os.environ.get("ZHIFAN_REAL_API_KEY"):
        return os.environ["ZHIFAN_REAL_API_KEY"]
    models = Path.home() / ".pi" / "agent" / "models.json"
    if models.exists():
        data = json.loads(models.read_text())
        key = (data.get("providers") or {}).get("magpie", {}).get("apiKey")
        if key:
            return str(key)
    raise SystemExit(
        "BLOCKED: no provider key. Pass --api-key or set ZHIFAN_REAL_API_KEY."
    )


def redact(key: str) -> str:
    return f"[{len(key)} chars]" if key else "[]"


def thread_id_of(body: object) -> str | None:
    """The thread id, from an envelope or its nested bundle — never a bare `id`.

    A replayed `open-unit` answers with a view whose generic `id` is the thread's
    note. Chasing the first `id` anywhere in the body returns the wrong object on
    exactly the replay path this soak exercises on purpose.
    """
    if not isinstance(body, dict):
        return None
    if isinstance(body.get("threadId"), str) and body["threadId"]:
        return body["threadId"]
    for container in ("thread", "bundle"):
        inner = body.get(container)
        if isinstance(inner, dict):
            if isinstance(inner.get("threadId"), str) and inner["threadId"]:
                return inner["threadId"]
            if isinstance(inner.get("id"), str) and inner["id"]:
                return inner["id"]
            nested = inner.get("thread")
            if isinstance(nested, dict) and isinstance(nested.get("id"), str):
                return nested["id"]
    return None


def find_id(body: object, keys: tuple[str, ...], depth: int = 3) -> str | None:
    """First non-empty string under any of `keys`, searched a few levels deep.

    The API's envelopes differ per resource (`{thread:{id}}`, `{threadId}`,
    `{bundle:{thread:{id}}}`), and a soak must follow the shape that exists rather
    than insist on one.
    """
    if depth < 0 or not isinstance(body, dict):
        return None
    for key in keys:
        value = body.get(key)
        if isinstance(value, str) and value:
            return value
    for value in body.values():
        found = find_id(value, keys, depth - 1)
        if found:
            return found
    return None


# ---------------------------------------------------------------------------
# HTTP
# ---------------------------------------------------------------------------


class Http:
    """Minimal JSON client. Keeps the whole body so failures stay diagnosable."""

    def __init__(self, base: str, timeout: float) -> None:
        self.base = base.rstrip("/")
        self.timeout = timeout

    def request(
        self,
        method: str,
        path: str,
        body: object | None = None,
        *,
        timeout: float | None = None,
    ) -> tuple[int, object]:
        data = None
        headers = {"accept": "application/json"}
        if body is not None:
            data = json.dumps(body).encode()
            headers["content-type"] = "application/json"
        request = urllib.request.Request(
            f"{self.base}{path}", data=data, headers=headers, method=method
        )
        try:
            with urllib.request.urlopen(
                request, timeout=timeout or self.timeout
            ) as response:
                raw = response.read()
                status = response.status
        except urllib.error.HTTPError as exc:
            raw = exc.read()
            status = exc.code
        text = raw.decode("utf-8", "replace")
        try:
            return status, json.loads(text) if text else None
        except ValueError:
            return status, text

    def upload(self, path: str, file_path: Path) -> tuple[int, object]:
        boundary = f"----zhifan{uuid.uuid4().hex}"
        content = file_path.read_bytes()
        head = (
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="file"; '
            f'filename="{file_path.name}"\r\n'
            f"Content-Type: text/markdown\r\n\r\n"
        ).encode()
        tail = f"\r\n--{boundary}--\r\n".encode()
        request = urllib.request.Request(
            f"{self.base}{path}",
            data=head + content + tail,
            headers={
                "accept": "application/json",
                "content-type": f"multipart/form-data; boundary={boundary}",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                return response.status, json.loads(response.read() or b"null")
        except urllib.error.HTTPError as exc:
            text = exc.read().decode("utf-8", "replace")
            try:
                return exc.code, json.loads(text)
            except ValueError:
                return exc.code, text


# ---------------------------------------------------------------------------
# Read load (no busy loop, nothing to orphan)
# ---------------------------------------------------------------------------


class ReadLoad:
    """Background readers that prove reads stay correct while writes happen.

    Threads, not processes: a killed soak cannot leave one behind, so the machine
    discipline is structural instead of a cleanup promise. Between requests each
    reader sleeps `interval`, so the loop is paced — a soak must never be the
    reason a machine is pegged at 83% CPU.

    `pause()` quiesces; it does not merely raise a flag and return. A reader that
    already passed the flag check still finishes the request pair it started, so a
    request lands after the caller believes reads have stopped — and the backend
    restart this pause exists to make safe then races the read it was supposed to
    keep out. A caller can only treat "no read is in flight" as true once `pause()`
    has returned, so `pause()` waits for the in-flight iteration to finish and
    `_begin_iteration` claims the next one under the same lock.
    """

    def __init__(self, http: Http, count: int, interval: float = 0.25) -> None:
        self.http = http
        self.count = count
        self.interval = interval
        self.requests = 0
        self.errors = 0
        self.paused_windows = 0
        self._stop = threading.Event()
        self._pause = threading.Event()
        self._threads: list[threading.Thread] = []
        # One lock owns the pause handshake *and* the counters: with `--load N`
        # several readers increment them, and an unsynchronised `+=` undercounts.
        self._lock = threading.Condition()
        self._in_flight = 0

    def start(self) -> bool:
        if self.count <= 0:
            return False
        for index in range(self.count):
            thread = threading.Thread(
                target=self._worker, name=f"read-load-{index}", daemon=True
            )
            thread.start()
            self._threads.append(thread)
        return True

    def pause(self) -> None:
        """Stop issuing requests and return only once none is in flight.

        Bounded by the transport timeout of a request already running: that is the
        only work the wait can be stuck on.
        """
        with self._lock:
            self.paused_windows += 1
            self._pause.set()
            while self._in_flight:
                self._lock.wait()

    def resume(self) -> None:
        with self._lock:
            self._pause.clear()
            self._lock.notify_all()

    def _begin_iteration(self) -> bool:
        """Wait out a pause, then claim the next iteration. False means stop."""
        with self._lock:
            while self._pause.is_set() and not self._stop.is_set():
                self._lock.wait(0.1)
            if self._stop.is_set():
                return False
            self._in_flight += 1
            return True

    def _end_iteration(self) -> None:
        with self._lock:
            self._in_flight -= 1
            self._lock.notify_all()

    def _worker(self) -> None:
        while not self._stop.is_set():
            if not self._begin_iteration():
                return
            try:
                for path in ("/health", "/api/documents"):
                    if self._stop.is_set():
                        return
                    try:
                        status, _ = self.http.request("GET", path, timeout=20)
                    except Exception:
                        with self._lock:
                            self.errors += 1
                    else:
                        with self._lock:
                            self.requests += 1
                            if status >= 400:
                                self.errors += 1
            finally:
                self._end_iteration()
            # Pacing is the whole point: no request without a sleep.
            self._stop.wait(self.interval)

    def stop(self) -> dict[str, object]:
        with self._lock:
            self._stop.set()
            self._lock.notify_all()
        for thread in self._threads:
            thread.join(timeout=30)
        alive = [thread.name for thread in self._threads if thread.is_alive()]
        return {
            "threads": len(self._threads),
            "requests": self.requests,
            "errors": self.errors,
            "pausedWindows": self.paused_windows,
            "aliveAfterJoin": alive,
        }


class StepSkipped(Exception):
    """A step that cannot run because an earlier step in this round already failed.

    Counting the cascade as separate failures would inflate the failure rate and
    hide the one cause a reader has to act on.
    """


# ---------------------------------------------------------------------------
# Quota guard
# ---------------------------------------------------------------------------


class QuotaGuard:
    """Stop the run before it becomes the thing that broke the budget.

    Three ceilings stop the run: cumulative tokens, model requests this soak issued,
    and consecutive rounds in which *no model step succeeded*. Only one has to fire.

    The third one is deliberately about a dead pipeline rather than about a round's
    status. A round whose explainer fails every time produces the evidence the run
    exists for; counting it as a reason to stop would end a soak after three rounds
    and answer nothing. What must stop the run is spending on a loop where nothing
    model-facing works any more. Rounds that are `failed` and rounds that are dead
    are both reported, so the difference is visible rather than argued.

    The request ceiling counts the model calls *this soak asked for*, not the rows
    the backend recorded them as: `/api/agent/usage` only accounts for Agent runs,
    so a recorded-call ceiling alone would let explainer and practice-pack calls
    spend quota invisibly.
    """

    def __init__(
        self,
        *,
        max_tokens: int,
        max_model_calls: int,
        max_consecutive_failures: int = 3,
    ) -> None:
        self.max_tokens = max_tokens
        self.max_model_calls = max_model_calls
        self.max_consecutive_failures = max_consecutive_failures
        self.tokens = 0
        self.model_calls = 0
        self.model_requests = 0
        self.unknown_calls = 0
        self.consecutive_failures = 0
        self.consecutive_dead = 0
        self.stopped_because: str | None = None

    def observe(
        self,
        *,
        tokens: int | None,
        model_calls: int,
        model_requests: int,
        model_ok: int,
        unknown_calls: int,
        ok: bool,
    ) -> str | None:
        """Account for one finished round and answer "must we stop?"."""
        self.tokens += int(tokens or 0)
        self.model_calls += int(model_calls or 0)
        self.model_requests += int(model_requests or 0)
        self.unknown_calls += int(unknown_calls or 0)
        self.consecutive_failures = 0 if ok else self.consecutive_failures + 1
        self.consecutive_dead = 0 if model_ok else self.consecutive_dead + 1
        if self.stopped_because:
            return self.stopped_because
        if self.max_tokens and self.tokens > self.max_tokens:
            self.stopped_because = (
                f"token ceiling: {self.tokens} > {self.max_tokens}"
            )
        elif self.max_model_calls and self.model_requests > self.max_model_calls:
            self.stopped_because = (
                f"provider-request ceiling: {self.model_requests} > "
                f"{self.max_model_calls}"
            )
        elif self.consecutive_dead >= self.max_consecutive_failures:
            self.stopped_because = (
                f"{self.consecutive_dead} consecutive rounds had no successful model "
                "step"
            )
        return self.stopped_because

    def as_dict(self) -> dict[str, object]:
        return {
            "tokens": self.tokens,
            "modelCallsRecorded": self.model_calls,
            "modelRequestsIssued": self.model_requests,
            "unknownUsageCalls": self.unknown_calls,
            "maxTokens": self.max_tokens,
            "maxModelCalls": self.max_model_calls,
            "consecutiveFailures": self.consecutive_failures,
            "consecutiveDeadRounds": self.consecutive_dead,
            "stoppedBecause": self.stopped_because,
        }


# ---------------------------------------------------------------------------
# Backend process
# ---------------------------------------------------------------------------


class Backend:
    """The isolated backend, restartable, with every start recorded in one log."""

    def __init__(self, *, port: int, env: dict[str, str], log_path: Path) -> None:
        self.port = port
        self.env = env
        self.log_path = log_path
        self.http = Http(f"http://127.0.0.1:{port}", timeout=60)
        self.proc: subprocess.Popen | None = None
        self.starts = 0
        self.pid_history: list[int] = []

    def start(self, timeout: float = 90.0) -> int:
        self.starts += 1
        log = self.log_path.open("a", encoding="utf-8")
        log.write(
            f"\n=== soak: backend start #{self.starts} "
            f"at {time.strftime('%Y-%m-%dT%H:%M:%S')} ===\n"
        )
        log.flush()
        self.proc = subprocess.Popen(
            [
                str(VENV_PYTHON),
                "-m",
                "uvicorn",
                "app.main:app",
                "--host",
                "127.0.0.1",
                "--port",
                str(self.port),
                "--log-level",
                "info",
            ],
            cwd=BACKEND,
            env=self.env,
            stdout=log,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        self.pid_history.append(self.proc.pid)
        self._log = log
        self._wait_health(timeout)
        return self.proc.pid

    def _wait_health(self, seconds: float) -> None:
        deadline = time.time() + seconds
        while time.time() < deadline:
            if self.proc is None or self.proc.poll() is not None:
                code = self.proc.returncode if self.proc else "no process"
                raise StepFailure(
                    f"backend exited during startup with {code}",
                    hint="backend_unavailable",
                )
            try:
                status, body = self.http.request("GET", "/health", timeout=3)
                if status == 200 and isinstance(body, dict) and body.get("status") == "ok":
                    return
            except Exception:
                pass
            time.sleep(0.5)
        raise StepFailure(
            f"backend did not become healthy in {seconds:.0f}s",
            hint="backend_unavailable",
        )

    def stop(self, why: str = "stop") -> None:
        """Terminate the process group and confirm it is gone."""
        if self.proc is None:
            return
        pid = self.proc.pid
        try:
            os.killpg(os.getpgid(pid), signal.SIGTERM)
        except ProcessLookupError:
            self.proc = None
            return
        try:
            self.proc.wait(timeout=25)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(os.getpgid(pid), signal.SIGKILL)
            except ProcessLookupError:
                pass
            try:
                self.proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                pass
        try:
            if self._log:
                self._log.flush()
                self._log.close()
        except Exception:
            pass
        self.proc = None
        self._log = None

    def restart(self) -> int:
        self.stop("restart")
        return self.start()

    def alive(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def as_dict(self) -> dict[str, object]:
        return {
            "port": self.port,
            "starts": self.starts,
            "pidHistory": self.pid_history,
            "aliveAtExit": self.alive(),
        }


# ---------------------------------------------------------------------------
# Persistence snapshot (what is really in the file)
# ---------------------------------------------------------------------------

#: Counted after a restart to prove writes landed on disk, not in a cache.
SNAPSHOT_TABLES = (
    "documents",
    "learning_units",
    "study_threads",
    "agent_runs",
    "provider_calls",
    "artifacts",
    "fsrs_cards",
    "review_schedules",
)


def submitted_option_keys(
    db_path: Path, question_id: str
) -> tuple[str | None, str | None]:
    """``(correct key, a wrong key)`` for one committed pack question.

    The pack read deliberately no longer sends the answer key (#524 F1), so this
    driver reads its own database read-only instead of asking the product to
    reveal it. Nothing here writes; a missing row is reported, not guessed.
    """

    uri = f"file:{db_path}?mode=ro"
    connection = sqlite3.connect(uri, uri=True, timeout=20)
    try:
        row = connection.execute(
            "SELECT options_json, correct_answers_json FROM questions WHERE id = ?;",
            (question_id,),
        ).fetchone()
    finally:
        connection.close()
    if row is None:
        raise StepFailure(
            f"no committed question for item {question_id}",
            hint="persistence_regression",
        )
    options = [str(option.get("key") or "") for option in json.loads(row[0] or "[]")]
    correct = [str(key) for key in json.loads(row[1] or "[]")]
    if not options or not correct:
        raise StepFailure(
            f"question {question_id} declares no option set",
            hint="persistence_regression",
        )
    correct_key = correct[0]
    wrong_key = next((key for key in options if key not in correct), None)
    return correct_key, wrong_key


def sqlite_snapshot(db_path: Path) -> dict[str, object]:
    """Read the data file from outside the backend, without writing to it."""
    if not db_path.exists():
        raise StepFailure(
            f"no database file at {db_path}", hint="persistence_regression"
        )
    uri = f"file:{db_path}?mode=ro"
    connection = sqlite3.connect(uri, uri=True, timeout=20)
    try:
        facts: dict[str, object] = {}
        facts["journal_mode"] = connection.execute(
            "PRAGMA journal_mode;"
        ).fetchone()[0]
        integrity = connection.execute("PRAGMA integrity_check;").fetchone()[0]
        facts["integrity"] = integrity
        facts["migrations"] = [
            row[0]
            for row in connection.execute(
                "SELECT version FROM schema_migrations ORDER BY version;"
            )
        ]
        counts: dict[str, int] = {}
        for table in SNAPSHOT_TABLES:
            try:
                counts[table] = int(
                    connection.execute(f"SELECT COUNT(*) FROM {table};").fetchone()[0]
                )
            except sqlite3.Error as exc:
                counts[table] = -1
                facts.setdefault("missingTables", []).append(table)  # type: ignore[union-attr]
                facts.setdefault("tableErrors", {})[table] = str(exc)  # type: ignore[union-attr]
        facts["counts"] = counts
        return facts
    finally:
        connection.close()


# ---------------------------------------------------------------------------
# Resume
# ---------------------------------------------------------------------------


@dataclass
class ResumeState:
    """What a resumed run must not recreate: ids, and how far it got."""

    last_round: int = 0
    documents: dict[str, str] = field(default_factory=dict)
    units: dict[str, str] = field(default_factory=dict)
    threads: dict[str, str] = field(default_factory=dict)
    packs: dict[str, str] = field(default_factory=dict)
    artifacts: dict[str, str] = field(default_factory=dict)
    answered: dict[str, list[str]] = field(default_factory=dict)
    last_sqlite: dict[str, object] = field(default_factory=dict)
    torn_line: bool = False
    lines: int = 0

    @classmethod
    def load(cls, run_dir: Path) -> "ResumeState":
        """Last complete progress line wins; a torn trailing line is ignored."""
        state = cls()
        progress = run_dir / "progress.jsonl"
        if progress.exists():
            raw = progress.read_text(encoding="utf-8", errors="replace")
            lines = raw.splitlines()
            complete = 0
            for line in lines:
                if not line.strip():
                    continue
                try:
                    record = json.loads(line)
                except ValueError:
                    # An interrupted write leaves at most the final line torn.
                    state.torn_line = True
                    continue
                complete += 1
                state.last_round = max(state.last_round, int(record.get("round") or 0))
                for index, document_id in (record.get("documents") or {}).items():
                    if document_id:
                        state.documents[index] = document_id
                for index, unit_id in (record.get("units") or {}).items():
                    if unit_id:
                        state.units[index] = unit_id
                for index, thread_id in (record.get("threads") or {}).items():
                    if thread_id:
                        state.threads[index] = thread_id
                for index, pack_id in (record.get("packs") or {}).items():
                    if pack_id:
                        state.packs[index] = pack_id
                for index, artifact_id in (record.get("artifacts") or {}).items():
                    if artifact_id:
                        state.artifacts[index] = artifact_id
                for thread_id, item_ids in (record.get("answered") or {}).items():
                    if thread_id and item_ids:
                        merged = list(dict.fromkeys(
                            state.answered.get(thread_id, []) + list(item_ids)
                        ))
                        state.answered[thread_id] = merged
                if record.get("sqlite"):
                    state.last_sqlite = dict(record["sqlite"])
            state.lines = complete
        cached = run_dir / "state.json"
        if cached.exists():
            # state.json is a cache of the same facts, written after each round.
            try:
                data = json.loads(cached.read_text(encoding="utf-8"))
            except ValueError:
                data = {}
            for key in ("documents", "units", "threads", "packs", "artifacts", "answered"):
                merged = dict(data.get(key) or {})
                merged.update(getattr(state, key))
                setattr(state, key, merged)
            state.last_round = max(state.last_round, int(data.get("lastRound") or 0))
        return state

    def as_dict(self) -> dict[str, object]:
        return {
            "lastRound": self.last_round,
            "documents": self.documents,
            "units": self.units,
            "threads": self.threads,
            "packs": self.packs,
            "artifacts": self.artifacts,
            "answered": self.answered,
            "lastSqlite": self.last_sqlite,
        }


# ---------------------------------------------------------------------------
# One round's bookkeeping
# ---------------------------------------------------------------------------


@dataclass
class RoundResult:
    number: int
    dimensions: dict[str, str]
    steps: list[dict[str, object]] = field(default_factory=list)
    failures: list[dict[str, object]] = field(default_factory=list)
    seconds: float = 0.0
    tokens: int | None = None
    model_calls: int = 0
    model_requests: int = 0
    model_ok: int = 0
    unknown_calls: int = 0
    contention: int = 0
    restarted: bool = False
    sqlite: dict[str, object] = field(default_factory=dict)
    ids: dict[str, str] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return not self.failures

    @property
    def status(self) -> str:
        return "ok" if self.ok else "failed"

# ---------------------------------------------------------------------------
# The soak
# ---------------------------------------------------------------------------


class Soak:
    def __init__(self, options: argparse.Namespace, run_dir: Path) -> None:
        self.options = options
        self.dir = run_dir
        self.fixture_dir = run_dir / "fixtures"
        self.failures_dir = run_dir / "failures"
        self.data_dir = run_dir / "data"
        self.home_dir = run_dir / "home"
        self.log_path = run_dir / "backend.log"
        self.progress_path = run_dir / "progress.jsonl"
        self.summary_path = run_dir / "summary.json"
        self.state_path = run_dir / "state.json"
        self.processes_path = run_dir / "processes.json"

        for directory in (self.fixture_dir, self.failures_dir, self.data_dir, self.home_dir):
            directory.mkdir(parents=True, exist_ok=True)

        self.resume = ResumeState.load(run_dir)
        self.db_path = self.data_dir / "index" / "zhifan.sqlite3"
        self.env = {
            **os.environ,
            "HOME": str(self.home_dir),
            "ZHIFAN_IPC_DATA_DIR": str(self.data_dir),
            "ZHIFAN_LLM_ENABLED": "1",
            "PYTHONUNBUFFERED": "1",
        }
        if options.dsh_bin.exists():
            self.env["ZHIFAN_DSH_BIN"] = str(options.dsh_bin)
            self.env["ZHIFAN_DSH_HOME"] = str(self.home_dir / ".dsh")

        port = options.port or free_port(3211)
        self.backend = Backend(port=port, env=self.env, log_path=self.log_path)
        self.http = self.backend.http
        self.guard = QuotaGuard(
            max_tokens=options.max_tokens,
            max_model_calls=options.max_model_calls,
            max_consecutive_failures=options.max_consecutive_fail,
        )
        self.load = ReadLoad(self.http, options.load)
        self.stop_requested = False
        self.rounds: list[RoundResult] = []
        self.previous_totals: dict[str, object] | None = None
        # A resume must not hand itself a second budget: the ceilings count the whole
        # night, so the totals a previous process spent are seeded before the first
        # round of this one.
        self.seed_guard_from_progress()
        self.started_at = time.time()
        self.stop_reason: str | None = None
        self._backend_was_up = False

    # -- interruption ------------------------------------------------------
    def install_signal_handlers(self) -> None:
        def handler(signum, frame):  # noqa: ANN001 - signal signature
            self.stop_requested = True
            print(
                f"\nsoak: signal {signum} received; finishing this round then writing "
                f"summary (send it again to stop immediately).",
                flush=True,
            )

        signal.signal(signal.SIGINT, handler)
        signal.signal(signal.SIGTERM, handler)

    # -- dimensions --------------------------------------------------------
    def dimensions_for(self, number: int) -> dict[str, str]:
        return dimensions_for(number)

    def due(self, number: int, every: int) -> bool:
        """`every=0` means the dimension is off, not that every round runs it."""
        return bool(every) and number % every == 0

    # -- evidence ----------------------------------------------------------
    def write_failure(
        self,
        round_number: int,
        step: str,
        failure: StepFailure,
        *,
        elapsed: float,
        payload: dict | None = None,
        category: str | None = None,
    ) -> dict[str, object]:
        """Every failure keeps what a reader needs to reproduce it."""
        name = f"{round_number:04d}-{step}"
        directory = self.failures_dir / name
        directory.mkdir(parents=True, exist_ok=True)
        classified = category or classify_failure(
            step=step,
            message=str(failure),
            http_status=failure.http_status,
            hint=failure.hint,
            code=failure.code,
        )
        (directory / "error.txt").write_text(
            "\n".join(
                [
                    f"round      {round_number}",
                    f"step       {step}",
                    f"category   {classified}",
                    f"message    {failure}",
                    f"errorCode  {failure.code}",
                    f"httpStatus {failure.http_status}",
                    f"runId      {failure.run_id}",
                    f"elapsed    {elapsed:.1f}s",
                    f"at         {time.strftime('%Y-%m-%dT%H:%M:%S')}",
                ]
            )
            + "\n",
            encoding="utf-8",
        )
        if failure.body is not None:
            (directory / "http.txt").write_text(
                json.dumps(failure.body, ensure_ascii=False, indent=2)[:20000]
                if not isinstance(failure.body, str)
                else failure.body[:20000],
                encoding="utf-8",
            )
        if payload:
            (directory / "payload.json").write_text(
                json.dumps(payload, ensure_ascii=False, indent=2)[:20000],
                encoding="utf-8",
            )
        (directory / "backend-tail.log").write_text(
            "\n".join(read_tail(self.log_path, BACKEND_TAIL_LINES)) + "\n",
            encoding="utf-8",
        )
        (directory / "context.json").write_text(
            json.dumps(
                {
                    "round": round_number,
                    "step": step,
                    "dimensions": self.dimensions_for(round_number),
                    "ids": {
                        "documents": self.resume.documents,
                        "threads": self.resume.threads,
                        "units": self.resume.units,
                        "packs": self.resume.packs,
                    },
                    "backendPid": self.backend.proc.pid if self.backend.proc else None,
                    "backendStarts": self.backend.starts,
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
        return {
            "round": round_number,
            "step": step,
            "category": classified,
            "message": str(failure)[:600],
            "httpStatus": failure.http_status,
            "runId": failure.run_id,
            "seconds": round(elapsed, 1),
            "evidence": str(directory.relative_to(self.dir)),
        }

    # -- step runner -------------------------------------------------------
    def step(
        self,
        result: RoundResult,
        name: str,
        fn,
    ) -> bool:
        """Run one step; a failure is recorded, never swallowed and never retried."""
        started = time.time()
        try:
            detail = fn()
            payload = detail if isinstance(detail, dict) else {}
            description = (
                payload.pop("_detail", "") if isinstance(payload, dict) else ""
            )
        except StepSkipped as skipped:
            result.steps.append(
                {
                    "name": name,
                    "result": "SKIP",
                    "seconds": round(time.time() - started, 1),
                    "detail": str(skipped)[:300],
                }
            )
            print(f"  SKIP  {name}  {str(skipped)[:140]}", flush=True)
            return False
        except StepFailure as failure:
            elapsed = time.time() - started
            evidence = self.write_failure(
                result.number,
                name,
                failure,
                elapsed=elapsed,
                payload=failure.payload,
            )
            result.failures.append(evidence)
            result.steps.append(
                {
                    "name": name,
                    "result": "FAIL",
                    "seconds": round(elapsed, 1),
                    "detail": str(failure)[:300],
                    "category": evidence["category"],
                    "evidence": evidence["evidence"],
                }
            )
            print(
                f"  FAIL  {name}  {elapsed:6.1f}s  [{evidence['category']}] "
                f"{str(failure)[:140]}",
                flush=True,
            )
            return False
        except Exception as exc:
            elapsed = time.time() - started
            wrapped = StepFailure(f"{type(exc).__name__}: {exc}")
            wrapped.body = traceback.format_exc()
            evidence = self.write_failure(
                result.number, name, wrapped, elapsed=elapsed
            )
            result.failures.append(evidence)
            result.steps.append(
                {
                    "name": name,
                    "result": "FAIL",
                    "seconds": round(elapsed, 1),
                    "detail": str(wrapped)[:300],
                    "category": evidence["category"],
                    "evidence": evidence["evidence"],
                }
            )
            print(
                f"  FAIL  {name}  {elapsed:6.1f}s  [{evidence['category']}] "
                f"{str(wrapped)[:140]}",
                flush=True,
            )
            return False
        elapsed = time.time() - started
        result.steps.append(
            {
                "name": name,
                "result": "PASS",
                "seconds": round(elapsed, 1),
                "detail": description or "",
            }
        )
        print(f"  PASS  {name}  {elapsed:6.1f}s  {description or ''}", flush=True)
        return True

    # -- setup -------------------------------------------------------------
    def configure_provider(self) -> str:
        name = "soak-provider"
        status, listing = self.http.request("GET", "/api/agent/providers")
        provider_id = None
        if status < 400 and isinstance(listing, dict):
            for row in listing.get("providers") or []:
                if row.get("name") == name:
                    # The list view calls it `providerId`; a create response calls it
                    # `id`. Following whichever shape is present is the point.
                    provider_id = row.get("providerId") or row.get("id")
                    break
        if provider_id is None:
            status, body = self.http.request(
                "POST",
                "/api/agent/providers",
                {
                    "name": name,
                    "baseUrl": self.options.base_url,
                    "models": [
                        {"id": self.options.model, "name": self.options.model}
                    ],
                    "currentModelId": self.options.model,
                    "authMode": "api_key",
                    "apiKey": self.options.api_key,
                },
            )
            if status == 409:
                # A resumed run finds its own provider already persisted; the
                # conflict names it, so continue with that one instead of failing.
                provider_id = find_id(body, ("providerId", "id"))
            elif status >= 400:
                raise StepFailure(
                    f"create-provider -> HTTP {status}: {body}",
                    hint="model_unavailable",
                    body=body,
                )
            else:
                provider_id = find_id(body, ("providerId", "id"))
        if not provider_id:
            raise StepFailure("provider created but no id returned", hint="model_unavailable")
        status, active = self.http.request(
            "PUT", "/api/agent/active-provider", {"providerId": provider_id}
        )
        if status >= 400:
            raise StepFailure(
                f"activate-provider -> HTTP {status}: {active}", hint="model_unavailable"
            )
        return str(provider_id)

    def wait_capability(self, seconds: float = 120.0) -> dict[str, object]:
        deadline = time.time() + seconds
        body: dict[str, object] = {}
        while True:
            status, body = self.http.request("GET", "/api/agent/capability")
            if status >= 400:
                raise StepFailure(
                    f"capability -> HTTP {status}: {body}", hint="model_unavailable"
                )
            state = body.get("runtime_state") or "unknown"
            if state != "assembling" or time.time() >= deadline:
                break
            time.sleep(1.0)
        if body.get("runtime_state") != "ready":
            raise StepFailure(
                f"runtime not ready: {json.dumps(body, ensure_ascii=False)[:300]}",
                hint="model_unavailable",
            )
        return body

    # -- usage -------------------------------------------------------------
    def totals(self) -> dict[str, object]:
        status, body = self.http.request("GET", "/api/agent/usage/daily")
        if status >= 400 or not isinstance(body, dict):
            raise StepFailure(f"usage/daily -> HTTP {status}", hint="schema_mismatch")
        return dict(body.get("totals") or {})

    def totals_settled(self, attempts: int = 12) -> dict[str, object]:
        """Read the totals after the recorder has settled.

        `provider_calls` rows are written around a run's terminal state, so a read
        taken the instant a run completes can see the row without its usage (the
        tokens then land in the *next* round's delta). Waiting until the counters
        stop moving keeps each number attached to the round that spent it.
        """
        totals = self.totals()
        for _ in range(attempts):
            calls = int(totals.get("calls") or 0)
            measured = int(totals.get("measuredCalls") or 0)
            if measured >= calls:
                # Every recorded call has a measurement: nothing is still landing.
                return totals
            time.sleep(0.5)
            totals = self.totals()
        return totals

    def round_tokens(self) -> tuple[int | None, int, int]:
        """Tokens and provider calls this round, from `provider_calls` totals.

        A provider that reports no usage leaves `totalTokens` null; that is
        reported as unknown calls instead of being counted as zero.
        """
        totals = self.totals_settled()
        previous = self.previous_totals
        self.previous_totals = totals
        calls = int(totals.get("calls") or 0)
        previous_calls = int((previous or {}).get("calls") or 0)
        total_tokens = totals.get("totalTokens")
        previous_tokens = (previous or {}).get("totalTokens")
        unknown = int(totals.get("unknownCalls") or 0) - int(
            (previous or {}).get("unknownCalls") or 0
        )
        delta_calls = max(0, calls - previous_calls)
        if total_tokens is None:
            return None, delta_calls, max(0, unknown)
        # A fresh backend's first read has no calls at all, so its token baseline is
        # zero even though `_totals` (correctly) refuses to state a zero total for it.
        previous_calls_total = (
            0 if previous is None else int(previous.get("calls") or 0)
        )
        base_tokens = 0 if previous_calls_total == 0 else previous_tokens
        if base_tokens is None:
            return None, delta_calls, max(0, unknown)
        return max(0, int(total_tokens) - int(base_tokens)), delta_calls, max(0, unknown)

    @staticmethod
    def need(state: dict[str, object], key: str, what: str) -> str:
        """A required id from this round, or a skip that names why it is missing."""
        value = state.get(key)
        if not value:
            raise StepSkipped(f"no {what} this round because an earlier step failed")
        return str(value)

    # -- material ----------------------------------------------------------
    def fixture_for(self, kind: str, number: int) -> Path:
        spec = MATERIALS[kind]
        path = self.fixture_dir / f"{kind}-{number:04d}.md"
        path.write_text(str(spec["text"]), encoding="utf-8")
        return path

    def ensure_material(self, result: RoundResult, kind: str, number: int) -> str:
        """Reuse the library most rounds; import a new file every --upload-every."""
        known = self.resume.documents.get(kind)
        upload = known is None or (
            self.options.upload_every
            and number % self.options.upload_every == 0
        )
        if upload:
            path = self.fixture_for(kind, number)
            status, body = self.http.upload("/api/documents/upload", path)
            if status >= 400:
                raise StepFailure(
                    f"upload -> HTTP {status}",
                    http_status=status,
                    body=body,
                )
            document_id = find_id(body, ("documentId", "id"))
            if not document_id:
                raise StepFailure(
                    "upload returned no documentId", body=body, hint="schema_mismatch"
                )
            chunks = body.get("chunkCount") or body.get("chunks") or 0
            self.resume.documents[kind] = document_id
            return f"uploaded {kind} document={document_id} chunks={chunks}"

        status, body = self.http.request("GET", f"/api/documents/{known}")
        if status >= 400:
            raise StepFailure(
                f"read-document -> HTTP {status}", http_status=status, body=body
            )
        chunks = body.get("chunkCount") or len(body.get("chunks") or [])
        return f"reused {kind} document={known} chunks={chunks}"

    # -- units -------------------------------------------------------------
    def ensure_units(self, result: RoundResult, kind: str, document_id: str) -> list[dict]:
        status, body = self.http.request(
            "POST", f"/api/documents/{document_id}/generate-learning-units", {}
        )
        if status >= 400:
            raise StepFailure(
                f"generate-units -> HTTP {status}", http_status=status, body=body
            )
        units = body.get("units") or []
        low, high = MATERIALS[kind]["expect_units"]  # type: ignore[misc]
        if not (low <= len(units) <= high):
            raise StepFailure(
                f"units={len(units)} for a {kind} material, expected {low}..{high}: "
                f"{[unit.get('title') for unit in units][:5]}",
                body=body,
                hint="schema_mismatch",
            )
        for unit in units:
            unit_id = unit.get("id")
            if unit_id and kind not in self.resume.units:
                self.resume.units[kind] = str(unit_id)
        return units

    # -- thread ------------------------------------------------------------
    def open_thread(
        self,
        *,
        document_id: str,
        unit_id: str,
        key: str,
        title: str,
        statement: str,
    ) -> str:
        status, body = self.http.request(
            "POST",
            "/api/study-threads/open-unit",
            {
                "problemStatement": statement,
                "idempotencyKey": key,
                "title": title,
                "sourceRef": {
                    "documentId": document_id,
                    "learningUnitId": unit_id,
                },
            },
        )
        if status >= 400:
            raise StepFailure(
                f"open-unit -> HTTP {status}", http_status=status, body=body
            )
        thread_id = thread_id_of(body)
        if not thread_id:
            raise StepFailure(
                "open-unit returned no thread id", body=body, hint="schema_mismatch"
            )
        return thread_id

    # -- learning context + coach run --------------------------------------
    def learning_context(self, thread_id: str) -> dict[str, object]:
        status, body = self.http.request(
            "GET", f"/api/agent/learning-context?studyThreadId={thread_id}"
        )
        if status >= 400 or not isinstance(body, dict):
            raise StepFailure(
                f"learning-context -> HTTP {status}", http_status=status, body=body
            )
        material = body.get("material") or {}
        excerpt = str(material.get("excerpt") or "")
        if not excerpt:
            raise StepFailure(
                "learning-context carried no material excerpt, so the coach cannot "
                "ground its answer",
                body=body,
                hint="material_not_grounded",
            )
        return {
            "stamp": dict(body.get("stamp") or {}),
            "excerptChars": len(excerpt),
            "fingerprint": material.get("fingerprint"),
        }

    def create_run(
        self,
        *,
        thread_id: str,
        document_id: str,
        unit_id: str,
        prompt: str,
        key: str,
        context: dict[str, object],
    ) -> str:
        stamp = dict(context.get("stamp") or {})
        payload: dict[str, object] = {k: v for k, v in stamp.items()}
        payload["studyThreadId"] = stamp.get("studyThreadId") or thread_id
        payload.setdefault("documentId", document_id)
        payload.setdefault("learningUnitId", unit_id)
        status, body = self.http.request(
            "POST",
            "/api/agent/runs",
            {
                "input": prompt,
                "teachingMode": "guided",
                "context": payload,
                "idempotencyKey": key,
            },
        )
        if status >= 400:
            raise StepFailure(
                f"create-run -> HTTP {status}",
                http_status=status,
                body=body,
            )
        run_id = find_id(body, ("runId", "id"))
        if not run_id:
            raise StepFailure(
                "create-run returned no runId", body=body, hint="schema_mismatch"
            )
        return run_id

    def poll_run(
        self,
        run_id: str,
        *,
        deadline: float,
        contention: list[int],
    ) -> dict[str, object]:
        """Wait for a run to settle. A 5xx read is retried (no tokens) and counted."""
        detail: dict[str, object] = {}
        retries = 0
        while time.time() < deadline:
            try:
                status, detail = self.http.request("GET", f"/api/agent/runs/{run_id}")
            except Exception as exc:
                contention[0] += 1
                status, detail = 0, {"error": str(exc)}
            if status >= 500:
                contention[0] += 1
                if retries >= READ_RETRIES:
                    raise StepFailure(
                        f"poll run {run_id} -> HTTP {status} after {retries} retries",
                        http_status=status,
                        run_id=run_id,
                        body=detail,
                        hint="read_contention",
                    )
                retries += 1
                time.sleep(1.0)
                continue
            if status >= 400:
                raise StepFailure(
                    f"poll run {run_id} -> HTTP {status}",
                    http_status=status,
                    run_id=run_id,
                    body=detail,
                    hint="provider_error",
                )
            if isinstance(detail, dict) and detail.get("state") in {
                "completed",
                "failed",
                "cancelled",
                "interrupted",
            }:
                return detail
            time.sleep(2)
        raise StepFailure(
            f"run {run_id} did not finish before the deadline",
            run_id=run_id,
            body=detail,
            hint="run_stalled",
        )

    def run_text(self, run_id: str, detail: dict[str, object]) -> str:
        status, events = self.http.request(
            "GET", f"/api/agent/runs/{run_id}/events?limit=200"
        )
        text = ""
        if status < 400 and isinstance(events, dict):
            for event in events.get("events") or []:
                payload = event.get("payload") or {}
                for key in ("text", "delta", "content"):
                    value = payload.get(key)
                    if isinstance(value, str):
                        text += value
        if text.strip():
            return text
        conversation_id = detail.get("conversationId")
        if conversation_id:
            status, messages = self.http.request(
                "GET", f"/api/conversations/{conversation_id}/messages"
            )
            if status < 400 and isinstance(messages, dict):
                for message in messages.get("messages") or []:
                    if message.get("role") == "assistant":
                        text = message.get("content") or message.get("text") or ""
        return str(text)

    # -- the round ---------------------------------------------------------
    def play_round(self, number: int) -> RoundResult:
        dimensions = self.dimensions_for(number)
        result = RoundResult(number=number, dimensions=dimensions)
        started = time.time()
        kind = dimensions["material"]
        state: dict[str, object] = {}

        def dmaterial() -> dict[str, object]:
            document_id = self.ensure_material(result, kind, number)
            state["documentId"] = self.resume.documents[kind]
            return {"_detail": document_id}

        def dunits() -> dict[str, object]:
            if not state.get("documentId"):
                raise StepSkipped("material failed, so this round has no document")
            units = self.ensure_units(result, kind, str(state["documentId"]))
            state["units"] = units
            state["unitId"] = units[0].get("id") if units else None
            return {
                "_detail": f"units={len(units)} titles="
                f"{[unit.get('title') for unit in units][:3]}",
                "units": [
                    {"id": unit.get("id"), "title": unit.get("title")}
                    for unit in units[:5]
                ],
            }

        def dthread() -> dict[str, object]:
            unit_id = str(state.get("unitId") or "")
            if not unit_id:
                raise StepSkipped("no learning unit this round, so no thread to open")
            key = f"soak-{self.run_stamp}-thread-{number}"
            thread_id = self.open_thread(
                document_id=str(state["documentId"]),
                unit_id=unit_id,
                key=key,
                title=f"第 {number} 轮：把这一章讲清楚",
                statement="我想确认自己真的理解了这一章，而不是只记住结论。",
            )
            if dimensions["practice"] == "duplicate":
                # The same key twice must land on the same thread: a duplicated
                # click in the UI is the shape this dimension exists for.
                again = self.open_thread(
                    document_id=str(state["documentId"]),
                    unit_id=unit_id,
                    key=key,
                    title=f"第 {number} 轮：把这一章讲清楚",
                    statement="我想确认自己真的理解了这一章，而不是只记住结论。",
                )
                if again != thread_id:
                    raise StepFailure(
                        f"same idempotencyKey produced thread {again} != {thread_id}",
                        body={"first": thread_id, "second": again},
                        hint="schema_mismatch",
                    )
            state["threadId"] = thread_id
            self.resume.threads[kind] = thread_id
            return {"_detail": f"thread={thread_id}"}

        def dcontext() -> dict[str, object]:
            if not state.get("threadId"):
                raise StepSkipped("thread failed, so there is no context to read")
            context = self.learning_context(str(state["threadId"]))
            state["context"] = context
            return {
                "_detail": f"material={context['excerptChars']}c "
                f"fingerprint={context['fingerprint']}",
                "context": context,
            }

        def dcoach() -> dict[str, object]:
            context = dict(state.get("context") or {})
            if not context:
                raise StepSkipped("learning context missing, so the coach cannot be asked")
            result.model_requests += 1
            run_id = self.create_run(
                thread_id=str(state["threadId"]),
                document_id=str(state["documentId"]),
                unit_id=str(state.get("unitId") or ""),
                prompt="我从哪里开始想才对？请不要直接给答案，用问题引导我。",
                key=f"soak-{self.run_stamp}-run-{number}",
                context=context,
            )
            state["runId"] = run_id
            contention = [result.contention]
            detail = self.poll_run(
                run_id, deadline=time.time() + self.options.timeout, contention=contention
            )
            result.contention = contention[0]
            text = self.run_text(run_id, detail)
            if detail.get("state") != "completed":
                raise StepFailure(
                    f"run {run_id} ended {detail.get('state')} "
                    f"({detail.get('errorCode')}: {detail.get('errorMessage')})",
                    run_id=run_id,
                    body=detail,
                    hint="provider_error",
                )
            if not text.strip():
                raise StepFailure(
                    f"run {run_id} completed with no assistant text",
                    run_id=run_id,
                    body=detail,
                    hint="schema_mismatch",
                )
            claims_no_material = any(
                phrase in text
                for phrase in (
                    "没有你的材料",
                    "本次你没选材料",
                    "不来自你上传的资料",
                    "不是你上传的资料",
                    "没有选择学习目标或材料",
                )
            )
            if claims_no_material:
                raise StepFailure(
                    f"coach answered as if no material was selected: {text.strip()[:200]!r}",
                    run_id=run_id,
                    body={"text": text[:4000]},
                    hint="material_not_grounded",
                )
            result.model_ok += 1
            return {
                "_detail": f"run={run_id} state=completed chars={len(text.strip())}",
                "run": detail,
                "text": text[:2000],
            }

        def dexplainer() -> dict[str, object]:
            mode = dimensions["demo"]
            unit_id = self.need(state, "unitId", "learning unit")
            before = self.totals().get("calls")
            body = {
                "learningUnitId": unit_id,
                "forceInteractive": mode == "forceInteractive",
            }
            status, response = self.http.request(
                "POST", "/api/artifacts/explainers", body
            )
            if mode == "repeat" and status < 400:
                # The dimension is "the same unit clicked twice": the second request
                # in the same round must be a cache hit, not a second generation.
                settled = response if isinstance(response, dict) else {}
                status, replay = self.http.request(
                    "POST", "/api/artifacts/explainers", body
                )
                if status >= 400:
                    raise StepFailure(
                        f"repeated explainer -> HTTP {status}",
                        http_status=status,
                        body=replay,
                    )
                first_artifact = find_id(settled.get("artifact") or {}, ("artifactId", "id"))
                replay_artifact = find_id(
                    (replay or {}).get("artifact") or {}, ("artifactId", "id")
                )
                if not first_artifact:
                    raise StepFailure(
                        "first explainer returned no artifact id",
                        body=settled,
                        hint="schema_mismatch",
                    )
                if replay_artifact != first_artifact:
                    raise StepFailure(
                        f"clicking the same unit twice produced two artifacts: "
                        f"{first_artifact} then {replay_artifact}",
                        body={"first": settled, "replay": replay},
                        hint="schema_mismatch",
                    )
                if (replay or {}).get("status") in {"generated", "regenerated"}:
                    raise StepFailure(
                        "the second request for a unit the first one just generated "
                        f"was not a cache hit: status={(replay or {}).get('status')}",
                        body=replay,
                        hint="budget_exceeded",
                    )
                response = replay
            if status >= 400:
                raise StepFailure(
                    f"explainer -> HTTP {status}",
                    http_status=status,
                    body=response,
                )
            if not isinstance(response, dict):
                raise StepFailure(
                    "explainer returned a non-object body",
                    body=response,
                    hint="schema_mismatch",
                )
            artifact = response.get("artifact") or {}
            artifact_id = find_id(artifact, ("artifactId", "id"))
            if response.get("status") not in {
                "generated",
                "cached",
                "cache_hit",
                "regenerated",
            }:
                raise StepFailure(
                    f"explainer status={response.get('status')} "
                    f"provenance={response.get('provenance')}",
                    body=response,
                    hint="schema_mismatch",
                )
            if not artifact_id:
                raise StepFailure(
                    "explainer returned no artifact id", body=response,
                    hint="schema_mismatch",
                )
            if mode == "repeat":
                previous = self.resume.artifacts.get(unit_id)
                if previous and previous != artifact_id:
                    raise StepFailure(
                        f"a re-request of {previous} returned {artifact_id}",
                        body=response,
                        hint="schema_mismatch",
                    )
            self.resume.artifacts[unit_id] = str(artifact_id)
            if response.get("status") == "generated":
                result.model_requests += 1
            # `provider_calls` only accounts for Agent runs, so an explainer's own model
            # call never appears there; the delta is reported as a fact, not as a check.
            after = self.totals().get("calls")
            recorded_delta = None
            if isinstance(after, int) and isinstance(before, int):
                recorded_delta = after - before
            result.model_ok += 1
            return {
                "_detail": f"mode={mode} status={response.get('status')} "
                f"kind={artifact.get('kind')} "
                f"providerCallsDelta={recorded_delta}",
                "artifact": artifact_id,
                "recordedCallsDuringStep": recorded_delta,
            }

        def dpack() -> dict[str, object]:
            thread_id = self.need(state, "threadId", "study thread")

            def request(regenerate: bool) -> tuple[int, object]:
                payload: dict[str, object] = {"regenerate": regenerate}
                if regenerate:
                    payload["idempotencyKey"] = (
                        f"soak-{self.run_stamp}-regen-{number}"
                    )
                return self.http.request(
                    "POST", f"/api/study-threads/{thread_id}/practice-pack", payload
                )

            def items_of(body: object) -> tuple[dict, list[dict], str | None]:
                pack = (body or {}).get("pack") or body or {}
                if not isinstance(pack, dict):
                    raise StepFailure(
                        "practice-pack returned a non-object pack",
                        body=body,
                        hint="schema_mismatch",
                    )
                return pack, list(pack.get("items") or []), pack.get("packId")

            previous_pack_id = state.get("packId")
            answered = set(self.resume.answered.get(thread_id) or [])
            status, body = request(False)
            if status >= 400:
                raise StepFailure(
                    f"practice-pack -> HTTP {status}",
                    http_status=status,
                    body=body,
                )
            pack, items, pack_id = items_of(body)
            regenerated = False
            fresh = [
                item
                for item in items
                if str(item.get("itemId") or item.get("id")) not in answered
            ]
            # A revisit gets the committed pack back, but an item can be answered
            # only once per thread. A user who wants to practise again presses
            # 重新生成; with fewer than two unanswered items that is the only way
            # forward, so the soak takes the same lever.
            if items and len(fresh) < 2:
                status, body = request(True)
                if status >= 400:
                    raise StepFailure(
                        f"practice-pack(regenerate) -> HTTP {status}",
                        http_status=status,
                        body=body,
                    )
                pack, items, pack_id = items_of(body)
                regenerated = True
                reused = [
                    str(item.get("itemId") or item.get("id"))
                    for item in items
                    if str(item.get("itemId") or item.get("id")) in answered
                ]
                if reused:
                    raise StepFailure(
                        "regenerate returned items this thread has already answered",
                        body={"pack": pack, "alreadyAnswered": reused[:3]},
                        hint="idempotency_not_honored",
                    )
                fresh = list(items)
            # A new pack id means the model generated one; the same id is a replay
            # and costs nothing.
            generated = regenerated or (pack_id is not None and pack_id != previous_pack_id)
            if generated:
                result.model_requests += 1
            if len(items) < 2:
                raise StepFailure(
                    f"pack has {len(items)} item(s); the practice path needs at least two",
                    body=body,
                    hint="schema_mismatch",
                )
            state["items"] = items
            state["fresh"] = fresh
            state["packId"] = pack_id
            if pack_id:
                self.resume.packs[kind] = str(pack_id)
            result.model_ok += 1
            return {
                "_detail": f"items={len(items)} unanswered={len(fresh)} "
                f"generated={generated} "
                f"kinds={[item.get('kind') for item in items[:4]]}",
                "packId": pack_id,
                "generated": generated,
            }

        def dpractice() -> dict[str, object]:
            items = state.get("fresh") or []
            if len(items) < 2:
                # The pack step already recorded the cause; counting this as a second
                # failure would turn one broken pack into three.
                raise StepSkipped("fewer than two unanswered pack items this round")
            mode = dimensions["practice"]
            thread_id = self.need(state, "threadId", "study thread")

            def submit(
                item: dict,
                *,
                selected: str | None,
                hint: bool,
                key: str,
                replay: bool = False,
            ):
                item_id = str(item.get("itemId") or item.get("id") or "")
                body = {"idempotencyKey": key, "hintUsed": hint}
                if selected is not None:
                    body["selectedKey"] = selected
                status, response = self.http.request(
                    "POST",
                    f"/api/study-threads/{thread_id}/practice-pack/items/"
                    f"{item_id}/submit",
                    body,
                )
                if status >= 400:
                    # The product answers a repeated key with a conflict instead of
                    # the first result, which is what an idempotency key exists to
                    # prevent; name it here so the classifier does not have to guess.
                    raise StepFailure(
                        f"submit({mode}{',replay' if replay else ''}) -> HTTP {status}",
                        http_status=status,
                        body=response,
                        hint="idempotency_not_honored" if replay else None,
                    )
                answered = self.resume.answered.setdefault(thread_id, [])
                if item_id and item_id not in answered:
                    answered.append(item_id)
                return response

            def options(item: dict) -> tuple[str | None, str | None]:
                question_id = str(item.get("questionId") or "")
                return submitted_option_keys(self.db_path, question_id)

            first = items[0]
            correct_key, _wrong_key = options(first)
            hit = submit(
                first,
                selected=correct_key,
                hint=False,
                key=f"soak-{self.run_stamp}-baseline-{number}",
            )
            if hit.get("result") != "correct":
                raise StepFailure(
                    f"a correct answer graded {hit.get('result')!r}", body=hit
                )
            if hit.get("review"):
                raise StepFailure(
                    "a clean correct answer was queued for review", body=hit
                )

            second = items[1]
            # One key per submitted answer: reusing a key for different content is
            # the product correctly refusing an ambiguous replay, not a finding.
            key = f"soak-{self.run_stamp}-{mode}-{number}"
            if mode == "correct":
                if second is first:
                    # A one-item pack cannot take a second distinct answer; asking
                    # again with the same key is the duplicate shape instead.
                    response = submit(second, selected=correct_key, hint=False, key=key)
                else:
                    response = submit(
                        second, selected=options(second)[0], hint=False, key=key
                    )
                if response.get("result") != "correct":
                    raise StepFailure(
                        f"graded {response.get('result')!r}, expected correct",
                        body=response,
                    )
            elif mode == "wrong":
                response = submit(
                    second, selected=options(second)[1], hint=False, key=key
                )
                if response.get("result") != "wrong" or not response.get("review"):
                    raise StepFailure(
                        f"wrong answer graded {response.get('result')!r} with "
                        f"review={response.get('review')!r}",
                        body=response,
                    )
            elif mode == "hint":
                response = submit(
                    second, selected=options(second)[0], hint=True, key=key
                )
                if response.get("wrongOrHint") is not True:
                    raise StepFailure(
                        "a hint-assisted answer was not marked wrongOrHint",
                        body=response,
                    )
            else:  # duplicate: the same key twice must not double-book
                response = submit(
                    second, selected=options(second)[1], hint=False, key=key
                )
                replay = submit(
                    second,
                    selected=options(second)[1],
                    hint=False,
                    key=key,
                    replay=True,
                )
                if replay.get("result") != response.get("result"):
                    raise StepFailure(
                        f"replaying the same idempotencyKey re-graded: "
                        f"{response.get('result')} -> {replay.get('result')}",
                        body={"first": response, "replay": replay},
                    )
                first_due = (response.get("review") or {}).get("dueAt")
                replay_due = (replay.get("review") or {}).get("dueAt")
                if first_due != replay_due:
                    raise StepFailure(
                        f"replay re-scheduled the review: {first_due} -> {replay_due}",
                        body={"first": response, "replay": replay},
                    )
                response = replay
            return {
                "_detail": f"mode={mode} result={response.get('result')} "
                f"wrongOrHint={response.get('wrongOrHint')} "
                f"review={(response.get('review') or {}).get('dueAt')}",
                "response": response,
            }

        def dconcurrency() -> dict[str, object]:
            """Two runs, polled by two readers at the same time (#421 shape)."""
            thread_a = self.need(state, "threadId", "study thread")
            units = state.get("units") or []
            unit_b = units[1].get("id") if len(units) > 1 else state.get("unitId")
            thread_b = thread_a
            shape = "one-thread-two-runs"
            if unit_b and unit_b != state.get("unitId"):
                try:
                    thread_b = self.open_thread(
                        document_id=str(state["documentId"]),
                        unit_id=str(unit_b),
                        key=f"soak-{self.run_stamp}-concurrent-thread-{number}",
                        title=f"第 {number} 轮：并发读第二个单元",
                        statement="同时打开第二个单元，验证并发读取。",
                    )
                    shape = "two-threads-two-runs"
                except StepFailure:
                    thread_b = thread_a

            context_a = self.learning_context(thread_a)
            context_b = (
                context_a
                if thread_b == thread_a
                else self.learning_context(thread_b)
            )
            created: dict[str, str] = {}
            create_errors: list[str] = []

            def create(slot: str, thread_id: str, context: dict) -> None:
                try:
                    created[slot] = self.create_run(
                        thread_id=thread_id,
                        document_id=str(state["documentId"]),
                        unit_id=str(state.get("unitId") or ""),
                        prompt="并发这一轮：请先问我一个诊断问题。",
                        key=f"soak-{self.run_stamp}-concurrent-{slot}-{number}",
                        context=context,
                    )
                except StepFailure as failure:
                    create_errors.append(
                        f"{slot}: {failure} [{failure.code or 'no-code'}]"
                    )

            creators = [
                threading.Thread(target=create, args=("a", thread_a, context_a)),
                threading.Thread(target=create, args=("b", thread_b, context_b)),
            ]
            for thread in creators:
                thread.start()
            for thread in creators:
                thread.join(timeout=self.options.timeout)
            if not created:
                raise StepFailure(
                    f"neither concurrent run was created: {create_errors}",
                    hint="provider_error",
                )
            result.model_requests += len(created)
            if create_errors:
                shape += "+create-rejected"

            contention = [result.contention]
            settled: dict[str, dict[str, object]] = {}
            errors: list[str] = []

            def watch(slot: str) -> None:
                run_id = created[slot]
                try:
                    settled[slot] = self.poll_run(
                        run_id,
                        deadline=time.time() + self.options.timeout,
                        contention=contention,
                    )
                except StepFailure as failure:
                    errors.append(f"{slot}: {failure}")

            # Two readers per run, so the #421 shape still happens when the product
            # refuses a second run on the same conversation (CONVERSATION_BUSY).
            slots = sorted(created)
            if len(slots) == 1:
                slots = slots * 2
            watchers = [
                threading.Thread(target=watch, args=(slot,)) for slot in slots
            ]
            for thread in watchers:
                thread.start()
            for thread in watchers:
                thread.join(timeout=self.options.timeout + 30)
            result.contention = contention[0]
            if errors:
                raise StepFailure(
                    f"a concurrent run did not settle: {errors}",
                    hint="run_stalled",
                    body={"settled": {k: v.get("state") for k, v in settled.items()}},
                )
            not_completed = {
                slot: detail.get("state")
                for slot, detail in settled.items()
                if detail.get("state") != "completed"
            }
            if not_completed:
                raise StepFailure(
                    f"concurrent runs ended {not_completed}",
                    hint="provider_error",
                    body={"runs": {k: v for k, v in settled.items()}},
                )
            result.model_ok += 1
            result.ids["concurrentRuns"] = ",".join(sorted(created.values()))
            return {
                "_detail": f"shape={shape} runs={len(created)} "
                f"createErrors={create_errors[:1]} lockRetries={result.contention}",
                "shape": shape,
                "runs": created,
                "createErrors": create_errors,
            }

        def drestart() -> dict[str, object]:
            """Stop, start, then read the same rows back and compare the file."""
            document_id = self.need(state, "documentId", "document")
            thread_id = self.need(state, "threadId", "study thread")
            before_http = {
                "documents": self.http_count("/api/documents", "documents"),
                "document": self.document_facts(document_id),
                "thread": self.thread_facts(thread_id),
                "pack": self.pack_facts(thread_id),
                "capability": self.capability_facts(),
            }
            before_sqlite = sqlite_snapshot(self.db_path)
            result.sqlite = before_sqlite
            self.load.pause()
            try:
                self.backend.restart()
                result.restarted = True
                # A restarted backend assembles its runtime again; comparing
                # capability while it is still `assembling` would report our own
                # timing as a bug.
                self.wait_capability()
            finally:
                self.load.resume()
            after_http = {
                "documents": self.http_count("/api/documents", "documents"),
                "document": self.document_facts(document_id),
                "thread": self.thread_facts(thread_id),
                "pack": self.pack_facts(thread_id),
                "capability": self.capability_facts(),
            }
            after_sqlite = sqlite_snapshot(self.db_path)
            differences = {
                key: {"before": before_http[key], "after": after_http[key]}
                for key in before_http
                if before_http[key] != after_http[key]
            }
            if after_sqlite.get("integrity") != "ok":
                differences["integrity"] = after_sqlite.get("integrity")
            if after_sqlite.get("journal_mode") != "wal":
                differences["journal_mode"] = after_sqlite.get("journal_mode")
            for table in SNAPSHOT_TABLES:
                before_count = (before_sqlite.get("counts") or {}).get(table)  # type: ignore[union-attr]
                after_count = (after_sqlite.get("counts") or {}).get(table)  # type: ignore[union-attr]
                if before_count != after_count:
                    differences[f"count:{table}"] = {
                        "before": before_count,
                        "after": after_count,
                    }
            before_migrations = before_sqlite.get("migrations")
            if before_migrations != after_sqlite.get("migrations"):
                differences["migrations"] = {
                    "before": before_migrations,
                    "after": after_sqlite.get("migrations"),
                }
            if differences:
                raise StepFailure(
                    f"restart changed {len(differences)} fact(s)",
                    hint="persistence_regression",
                    body=differences,
                )
            migrations = after_sqlite.get("migrations") or []
            return {
                "_detail": f"restart start #{self.backend.starts} pid={self.backend.proc.pid} "
                f"documents={(after_sqlite.get('counts') or {}).get('documents')} "  # type: ignore[union-attr]
                f"migrations={len(migrations)} journal={after_sqlite.get('journal_mode')}",
                "sqlite": after_sqlite,
                "before": before_http,
            }

        # Order matters: the concurrency shape needs a pack-free thread, so it
        # runs after the coach path has already proved the thread works.
        steps: list[tuple[str, object]] = [
            ("material", dmaterial),
            ("units", dunits),
            ("thread", dthread),
            ("context", dcontext),
            ("coach", dcoach),
            ("explainer", dexplainer),
            ("pack", dpack),
            ("practice", dpractice),
        ]
        if self.due(number, self.options.concurrency_every):
            steps.append(("concurrency", dconcurrency))
        if self.due(number, self.options.restart_every):
            steps.append(("restart", drestart))

        for name, fn in steps:
            if self.stop_requested and name != "restart":
                # Finishing a restart mid-flight would leave the backend down.
                break
            self.step(result, name, fn)
        result.seconds = time.time() - started
        result.ids = {
            "documentId": str(state.get("documentId") or ""),
            "threadId": str(state.get("threadId") or ""),
            "unitId": str(state.get("unitId") or ""),
            "runId": str(state.get("runId") or ""),
        }
        try:
            result.sqlite = result.sqlite or sqlite_snapshot(self.db_path)
        except StepFailure:
            pass
        return result

    # -- small HTTP reads used by the restart step -------------------------
    def http_count(self, path: str, key: str) -> int:
        status, body = self.http.request("GET", path)
        if status >= 400 or not isinstance(body, dict):
            raise StepFailure(
                f"read {path} -> HTTP {status}", http_status=status, body=body
            )
        rows = body.get(key) or body.get("items") or []
        return len(rows) if isinstance(rows, list) else int(body.get("total") or 0)

    def document_facts(self, document_id: str) -> dict[str, object]:
        status, body = self.http.request("GET", f"/api/documents/{document_id}")
        if status >= 400 or not isinstance(body, dict):
            raise StepFailure(
                f"read document -> HTTP {status}", http_status=status, body=body
            )
        return {
            "id": find_id(body, ("documentId", "id")),
            "title": body.get("title"),
            "chunks": body.get("chunkCount") or len(body.get("chunks") or []),
        }

    def thread_facts(self, thread_id: str) -> dict[str, object]:
        status, body = self.http.request("GET", f"/api/study-threads/{thread_id}")
        if status >= 400 or not isinstance(body, dict):
            raise StepFailure(
                f"read thread -> HTTP {status}", http_status=status, body=body
            )
        thread = body.get("thread")
        thread = thread if isinstance(thread, dict) else body
        return {
            "id": find_id(body, ("threadId", "id")),
            "title": thread.get("title"),
            "status": thread.get("status"),
        }

    def pack_facts(self, thread_id: str) -> dict[str, object]:
        status, body = self.http.request(
            "GET", f"/api/study-threads/{thread_id}/practice-pack"
        )
        if status >= 400:
            # A thread whose pack was never generated has nothing to compare.
            return {"status": status}
        pack = (body or {}).get("pack") or body or {}
        return {
            "packId": pack.get("packId"),
            "items": len(pack.get("items") or []),
        }

    def capability_facts(self) -> dict[str, object]:
        status, body = self.http.request("GET", "/api/agent/capability")
        if status >= 400 or not isinstance(body, dict):
            raise StepFailure(
                f"capability -> HTTP {status}", http_status=status, body=body
            )
        return {
            "runtime": body.get("runtime_state"),
            "credential": body.get("credential_configured")
            or body.get("credentialConfigured"),
        }

    # -- progress ----------------------------------------------------------
    def append_progress(self, result: RoundResult) -> None:
        record = {
            "round": result.number,
            "phase": self.options.phase,
            "at": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "status": result.status,
            "seconds": round(result.seconds, 1),
            "dimensions": result.dimensions,
            "steps": len(result.steps),
            "failedSteps": [failure["step"] for failure in result.failures],
            "categories": [failure["category"] for failure in result.failures],
            "failures": [
                {
                    "step": failure["step"],
                    "category": failure["category"],
                    "evidence": failure["evidence"],
                    "message": failure["message"],
                    "httpStatus": failure["httpStatus"],
                    "runId": failure["runId"],
                }
                for failure in result.failures
            ],
            "tokens": result.tokens,
            "modelCalls": result.model_calls,
            "modelRequests": result.model_requests,
            "unknownUsageCalls": result.unknown_calls,
            "contention": result.contention,
            "restarted": result.restarted,
            "concurrency": self.due(number_of(result), self.options.concurrency_every),
            "restartPlanned": self.due(number_of(result), self.options.restart_every),
            "documents": dict(self.resume.documents),
            "units": dict(self.resume.units),
            "threads": dict(self.resume.threads),
            "packs": dict(self.resume.packs),
            "artifacts": dict(self.resume.artifacts),
            "answered": {k: list(v) for k, v in self.resume.answered.items() if v},
            "sqlite": result.sqlite,
        }
        with self.progress_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        self.resume.last_round = result.number
        self.state_path.write_text(
            json.dumps(self.resume.as_dict(), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    def seed_guard_from_progress(self) -> None:
        rows = self.load_progress()
        if not rows:
            return
        self.guard.tokens = sum(
            int(row.get("tokens") or 0)
            for row in rows
            if row.get("tokens") is not None
        )
        self.guard.model_requests = sum(
            int(row.get("modelRequests") or 0) for row in rows
        )
        self.guard.model_calls = sum(int(row.get("modelCalls") or 0) for row in rows)

    def load_progress(self) -> list[dict[str, object]]:
        """Every complete round line, across resumes. Torn lines are skipped."""
        rows: list[dict[str, object]] = []
        if not self.progress_path.exists():
            return rows
        for line in self.progress_path.read_text(
            encoding="utf-8", errors="replace"
        ).splitlines():
            if not line.strip():
                continue
            try:
                rows.append(json.loads(line))
            except ValueError:
                continue
        return rows

    # -- the loop ----------------------------------------------------------
    def execute(self) -> int:
        options = self.options
        self.run_stamp = time.strftime("%Y%m%d-%H%M%S")
        self.install_signal_handlers()
        self.load.start()
        number = self.resume.last_round
        print(
            f"soak dir   {self.dir}\n"
            f"resume     {'from round ' + str(number) if number else 'fresh'}\n"
            f"budget     {options.hours}h / {options.max_rounds or '∞'} rounds / "
            f"{options.max_tokens} tokens / {options.max_model_calls} provider calls\n"
            f"provider   {options.base_url} model={options.model} key={redact(options.api_key)}\n"
            f"runtime    {options.dsh_bin} "
            f"({'present' if options.dsh_bin.exists() else 'MISSING'})\n"
            f"load       {options.load} reader thread(s)\n",
            flush=True,
        )
        try:
            self.backend.start()
            self._backend_was_up = True
            self.configure_provider()
            capability = self.wait_capability()
            print(
                f"capability runtime={capability.get('runtime_state')} "
                f"credential={capability.get('credential_configured')}",
                flush=True,
            )
            self.previous_totals = self.totals()
            deadline = time.time() + options.hours * 3600
            while True:
                if self.stop_requested:
                    self.stop_reason = "interrupted"
                    break
                if options.max_rounds and number >= options.max_rounds:
                    self.stop_reason = "max_rounds"
                    break
                if time.time() >= deadline:
                    self.stop_reason = "hours"
                    break
                number += 1
                print(f"\n-- round {number} "
                      f"{json.dumps(self.dimensions_for(number), ensure_ascii=False)}",
                      flush=True)
                result = self.play_round(number)
                try:
                    tokens, calls, unknown = self.round_tokens()
                except StepFailure as failure:
                    tokens, calls, unknown = None, 0, 0
                    print(f"  WARN  usage read failed: {failure}", flush=True)
                result.tokens, result.model_calls, result.unknown_calls = (
                    tokens,
                    calls,
                    unknown,
                )
                self.append_progress(result)
                self.rounds.append(result)
                stop = self.guard.observe(
                    tokens=tokens,
                    model_calls=calls,
                    model_requests=result.model_requests,
                    model_ok=result.model_ok,
                    unknown_calls=unknown,
                    ok=result.ok,
                )
                print(
                    f"   round {number} {result.status} {result.seconds:.0f}s "
                    f"tokens={tokens} recorded={calls} "
                    f"issued={result.model_requests} modelOk={result.model_ok} "
                    f"cum={self.guard.tokens} requests={self.guard.model_requests}",
                    flush=True,
                )
                if stop:
                    self.stop_reason = f"quota: {stop}"
                    break
        except StepFailure as failure:
            # A blocked start or a backend that died outside a round.
            self.stop_reason = f"blocked: {failure}"
            self.write_failure(number + 1 if number else 1, "setup", failure, elapsed=0)
        except Exception as exc:  # pragma: no cover - last resort
            self.stop_reason = f"crashed: {type(exc).__name__}: {exc}"
            failure = StepFailure(str(exc))
            failure.body = traceback.format_exc()
            self.write_failure(number + 1 if number else 1, "soak", failure, elapsed=0)
        finally:
            load_stats = self.load.stop()
            self.backend.stop("shutdown")
            self.write_processes(load_stats)
            summary = self.summarize()
            self.write_summary(summary)
            self.write_report(summary)
            print(self.render_summary(summary), flush=True)
        if self.stop_reason and self.stop_reason.startswith("quota:"):
            return 2
        if self.stop_reason and self.stop_reason.startswith("blocked:"):
            return 3
        return 0 if (self.rounds and self.rounds[-1].ok) else 1

    def write_processes(self, load_stats: dict[str, object]) -> None:
        """Every child this run started, and its confirmed exit."""
        data = {
            "backend": self.backend.as_dict(),
            "load": load_stats,
            "selfPid": os.getpid(),
            "leftoverCandidates": [
                pid for pid in self.backend.pid_history if pid_alive(pid)
            ],
        }
        self.processes_path.write_text(
            json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
        )

    # -- summary -----------------------------------------------------------
    def summarize(self) -> dict[str, object]:
        """The whole run, including rounds an earlier process wrote.

        `progress.jsonl` is the authority: a resumed run must report the night, not
        just the part it watched.
        """
        rows = self.load_progress()
        categories: dict[str, dict[str, object]] = {}
        coverage: dict[str, dict[str, int]] = {
            "material": {},
            "demo": {},
            "practice": {},
        }
        tokens: list[int] = []
        durations: list[float] = []
        steps_total = steps_failed = 0
        contention = restarts = concurrency_rounds = 0
        model_calls = model_requests = unknown_calls = 0
        for row in rows:
            durations.append(float(row.get("seconds") or 0))
            steps_total += int(row.get("steps") or 0)
            steps_failed += len(row.get("failedSteps") or [])
            contention += int(row.get("contention") or 0)
            restarts += 1 if row.get("restarted") else 0
            # Rounds written before this field existed fall back to the configured
            # cadence, so an old dir is not silently reported as having run fewer
            # concurrency rounds than it did.
            scheduled = bool(self.options.concurrency_every) and (
                int(row.get("round") or 0) % self.options.concurrency_every == 0
            )
            concurrency_rounds += 1 if (row.get("concurrency") or scheduled) else 0
            model_calls += int(row.get("modelCalls") or 0)
            model_requests += int(row.get("modelRequests") or 0)
            unknown_calls += int(row.get("unknownUsageCalls") or 0)
            if row.get("tokens") is not None:
                tokens.append(int(row["tokens"]))
            for dimension, buckets in coverage.items():
                value = (row.get("dimensions") or {}).get(dimension)
                if value:
                    buckets[str(value)] = buckets.get(str(value), 0) + 1
            failures = list(row.get("failures") or [])
            if not failures:
                failures = [
                    {
                        "step": step,
                        "category": category,
                        "evidence": f"failures/{int(row.get('round') or 0):04d}-{step}",
                        "message": "",
                    }
                    for step, category in zip(
                        row.get("failedSteps") or [], row.get("categories") or []
                    )
                ]
            for failure in failures:
                name = str(failure.get("category") or "unclassified")
                entry = categories.setdefault(
                    name,
                    {
                        "category": name,
                        "description": CATEGORIES.get(name, ""),
                        "count": 0,
                        "rounds": [],
                        "example": failure.get("evidence"),
                        "messages": [],
                    },
                )
                entry["count"] = int(entry["count"]) + 1
                entry["rounds"].append(row.get("round"))  # type: ignore[union-attr]
                if failure.get("message") and len(entry["messages"]) < 3:  # type: ignore[arg-type]
                    entry["messages"].append(str(failure["message"])[:200])  # type: ignore[union-attr]
        phases: dict[str, dict[str, object]] = {}
        for row in rows:
            label = str(row.get("phase") or PRE_FIX_PHASE)
            phase = phases.setdefault(
                label,
                {"phase": label, "rounds": 0, "ok": 0, "failed": 0,
                 "tokens": 0, "categories": {}},
            )
            phase["rounds"] = int(phase["rounds"]) + 1
            if row.get("status") == "ok":
                phase["ok"] = int(phase["ok"]) + 1
            else:
                phase["failed"] = int(phase["failed"]) + 1
            if row.get("tokens") is not None:
                phase["tokens"] = int(phase["tokens"]) + int(row["tokens"])
            buckets = phase["categories"]
            for step, category in zip(
                row.get("failedSteps") or [], row.get("categories") or []
            ):
                key = f"{step}:{category}"
                buckets[key] = int(buckets.get(key) or 0) + 1  # type: ignore[index]

        failed_rounds = sum(1 for row in rows if row.get("status") != "ok")
        # The wall clock comes from the log, so a resumed night reports the night and
        # not just the last process's share of it.
        started = (
            str(rows[0]["at"])
            if rows and rows[0].get("at")
            else time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(self.started_at))
        )
        ended = (
            str(rows[-1]["at"])
            if rows and rows[-1].get("at")
            else time.strftime("%Y-%m-%dT%H:%M:%S")
        )
        elapsed = time.time() - self.started_at
        try:
            elapsed = (
                time.mktime(time.strptime(ended, "%Y-%m-%dT%H:%M:%S"))
                - time.mktime(time.strptime(started, "%Y-%m-%dT%H:%M:%S"))
                + float(rows[-1].get("seconds") or 0)
            )
        except (ValueError, IndexError):
            pass
        return {
            "dir": str(self.dir),
            "startedAt": started,
            "endedAt": ended,
            "elapsedSeconds": round(elapsed, 1),
            "stopReason": self.stop_reason or "unknown",
            "processes": {
                "backendsStarted": self.backend.starts,
                "resumed": self.resume.last_round - len(rows) > 0,
            },
            "rounds": {
                "total": len(rows),
                "ok": len(rows) - failed_rounds,
                "failed": failed_rounds,
                "firstRound": rows[0]["round"] if rows else None,
                "lastRound": rows[-1]["round"] if rows else None,
            },
            "steps": {
                "total": steps_total,
                "failed": steps_failed,
                "passRate": round((steps_total - steps_failed) / steps_total, 4)
                if steps_total
                else None,
            },
            "tokens": {
                "measuredTotal": sum(tokens) if tokens else None,
                "measuredRounds": len(tokens),
                "unknownUsageCalls": unknown_calls,
                "modelCallsRecorded": model_calls,
                "modelRequestsIssued": model_requests,
            },
            "roundSeconds": {
                "mean": round(sum(durations) / len(durations), 1) if durations else None,
                "p50": round(percentile(durations, 0.5), 1) if durations else None,
                "max": round(max(durations), 1) if durations else None,
            },
            "contention": contention,
            "restarts": restarts,
            "concurrencyRounds": concurrency_rounds,
            "coverage": coverage,
            "phases": [phases[key] for key in sorted(phases)],
            "categories": sorted(
                categories.values(), key=lambda entry: -int(entry["count"])  # type: ignore[arg-type]
            ),
            "quota": {
                "tokens": sum(tokens) if tokens else 0,
                "modelCallsRecorded": model_calls,
                "modelRequestsIssued": model_requests,
                "maxTokens": self.options.max_tokens,
                "maxModelCalls": self.options.max_model_calls,
                "maxConsecutiveDeadRounds": self.options.max_consecutive_fail,
                "stoppedBecause": self.guard.stopped_because,
            },
            "backend": self.backend.as_dict(),
        }

    def write_summary(self, summary: dict[str, object]) -> None:
        self.summary_path.write_text(
            json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
        )

    def render_summary(self, summary: dict[str, object]) -> str:
        rounds = summary["rounds"]
        steps = summary["steps"]
        tokens = summary["tokens"]
        lines = [
            "",
            f"rounds   {rounds['ok']}/{rounds['total']} ok, {rounds['failed']} failed "
            f"({summary['stopReason']})",  # type: ignore[index]
            f"steps    {steps['total'] - steps['failed']}/{steps['total']} passed",
            f"tokens   {tokens['measuredTotal']} over {tokens['measuredRounds']} measured "
            f"rounds, {tokens['modelRequestsIssued']} model request(s) issued "
            f"({tokens['modelCallsRecorded']} recorded by the backend)",  # type: ignore[index]
            f"elapsed  {summary['elapsedSeconds']}s, restarts {summary['restarts']}, "
            f"contention retries {summary['contention']}",
        ]
        for entry in summary["categories"]:  # type: ignore[union-attr]
            lines.append(
                f"  {entry['category']:<24} {entry['count']:>4}  {entry['example']}"
            )
        lines.append(f"evidence {summary['dir']}")
        return "\n".join(lines)

    def write_report(self, summary: dict[str, object]) -> None:
        """The artefact a reader needs: numbers, categories, and where to look."""
        rounds = summary["rounds"]  # type: ignore[index]
        steps = summary["steps"]  # type: ignore[index]
        tokens = summary["tokens"]  # type: ignore[index]
        lines = [
            "# 真实链路长跑报告",
            "",
            f"- 目录：`{summary['dir']}`",
            f"- 时间：{summary['startedAt']} → {summary['endedAt']}"
            f"（{summary['elapsedSeconds']}s，{summary['elapsedSeconds'] / 3600:.2f}h）",
            f"- 停止原因：{summary['stopReason']}",
            f"- 轮数：{rounds['total']}（ok {rounds['ok']} / failed {rounds['failed']}）",
            f"- 步骤：{steps['total']}（failed {steps['failed']}，通过率 {steps['passRate']}）",
            f"- token：{tokens['measuredTotal']}（{tokens['measuredRounds']} 轮可测，"
            f"{tokens['unknownUsageCalls']} 次调用无用量）；"
            f"本脚本发起的模型请求 {tokens['modelRequestsIssued']} 次，"
            f"后端 provider_calls 记录 {tokens['modelCallsRecorded']} 次",
            f"- 单轮耗时：mean {summary['roundSeconds']['mean']}s / "
            f"p50 {summary['roundSeconds']['p50']}s / max {summary['roundSeconds']['max']}s",
            f"- 重启 {summary['restarts']} 次，并发轮 {summary['concurrencyRounds']} 次，"
            f"读竞争重试 {summary['contention']} 次",
            "",
            "## 覆盖",
            "",
            "| 维度 | 值 | 轮数 |",
            "| --- | --- | --- |",
        ]
        for dimension, buckets in summary["coverage"].items():  # type: ignore[union-attr]
            for value, count in buckets.items():  # type: ignore[union-attr]
                lines.append(f"| {dimension} | {value} | {count} |")
        lines += ["", "## 失败分类", ""]
        if not summary["categories"]:  # type: ignore[operator]
            lines.append("没有失败。")
        else:
            lines += [
                "| 类别 | 次数 | 说明 | 代表证据 |",
                "| --- | --- | --- | --- |",
            ]
            for entry in summary["categories"]:  # type: ignore[union-attr]
                lines.append(
                    f"| {entry['category']} | {entry['count']} | "
                    f"{entry['description']} | `{entry['example']}` |"
                )
            lines += ["", "代表信息：", ""]
            for entry in summary["categories"]:  # type: ignore[union-attr]
                for message in entry["messages"]:  # type: ignore[union-attr]
                    lines.append(f"- `{entry['category']}`：{message}")
        lines += ["", "## 按阶段", ""]
        if summary["phases"]:  # type: ignore[operator]
            lines += [
                "| 阶段 | 轮数 | ok | failed | token | 失败分类 |",
                "| --- | --- | --- | --- | --- | --- |",
            ]
            for phase in summary["phases"]:  # type: ignore[union-attr]
                buckets = ", ".join(
                    f"{key}×{count}" for key, count in sorted(
                        phase["categories"].items(), key=lambda item: -item[1]
                    )
                )
                lines.append(
                    f"| {phase['phase']} | {phase['rounds']} | {phase['ok']} | "
                    f"{phase['failed']} | {phase['tokens']} | {buckets or '—'} |"
                )
        lines += ["", "## 结论", ""]
        conclusion = self.dir / "CONCLUSION.md"
        if conclusion.is_file():
            lines.append(conclusion.read_text(encoding="utf-8").strip())
        else:
            lines.append("（数据见上；结论段由人工在通读失败证据后撰写。）")
        lines.append("")
        (self.dir / "REPORT.md").write_text("\n".join(lines), encoding="utf-8")


def pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def self_processes(pattern: str = "soak-real-flow") -> list[str]:
    """Our own processes still on the box, excluding this interpreter."""
    try:
        listing = subprocess.run(
            ["pgrep", "-af", pattern], capture_output=True, text=True, timeout=20
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    mine = str(os.getpid())
    rows = []
    for line in listing.splitlines():
        pid = line.split(" ", 1)[0]
        if pid == mine:
            continue
        if "pgrep -af" in line or "self_processes" in line:
            continue
        rows.append(line.strip())
    return rows


def number_of(result: "RoundResult") -> int:
    return result.number


def coverage_plan(options: argparse.Namespace, count: int) -> list[dict[str, object]]:
    """The coverage table the run will follow — the same rules `play_round` uses."""
    plan = []
    for number in range(1, count + 1):
        plan.append(
            {
                "round": number,
                **dimensions_for(number),
                "restart": bool(options.restart_every)
                and number % options.restart_every == 0,
                "concurrency": bool(options.concurrency_every)
                and number % options.concurrency_every == 0,
            }
        )
    return plan


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Loop the real learning flow and classify what breaks.",
    )
    parser.add_argument("--hours", type=float, default=6.0, help="wall-clock budget")
    parser.add_argument("--max-rounds", type=int, default=0, help="0 = no round cap")
    parser.add_argument("--resume", default=None, help="continue an existing soak dir")
    parser.add_argument("--dir", default=None, help="explicit soak dir")
    parser.add_argument("--base-url", default=os.environ.get(
        "ZHIFAN_REAL_BASE_URL", "http://192.168.208.1:3425/v1"))
    parser.add_argument("--api-key", default=None)
    parser.add_argument("--model", default=os.environ.get(
        "ZHIFAN_REAL_MODEL", "opencode-go/deepseek-v4.1-flash"))
    parser.add_argument("--dsh-bin", default=os.environ.get(
        "ZHIFAN_DSH_BIN", str(Path.home() / ".cache" / "zf" / "dsh-linux" / "dsh")))
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--timeout", type=float, default=300.0, help="per model step")
    parser.add_argument("--max-tokens", type=int, default=1_500_000,
                        help="stop when cumulative measured tokens exceed this")
    parser.add_argument("--max-model-calls", type=int, default=900,
                        help="stop when cumulative provider calls exceed this")
    parser.add_argument("--max-consecutive-fail", type=int, default=3,
                        help="stop after this many rounds in a row that are not ok")
    parser.add_argument("--restart-every", type=int, default=4,
                        help="restart the backend every N rounds (0 = never)")
    parser.add_argument("--concurrency-every", type=int, default=5,
                        help="run the two-runner read race every N rounds (0 = never)")
    parser.add_argument("--upload-every", type=int, default=6,
                        help="import a new material every N rounds (0 = reuse only)")
    parser.add_argument("--load", type=int, default=0,
                        help="background reader threads (paced, never a busy loop)")
    parser.add_argument("--dry-plan", type=int, metavar="ROUNDS", default=0,
                        help="print the coverage plan for N rounds and exit")
    parser.add_argument("--phase", default="default",
                        help="label written to every round (e.g. A-before-fix, "
                             "B-after-444) so a resumed run reports both phases")
    parser.add_argument("--report-only", metavar="DIR", default=None,
                        help="rebuild summary.json and REPORT.md from an existing "
                             "soak dir without running any round")
    args = parser.parse_args(argv)
    if args.restart_every < 0 or args.concurrency_every < 0:
        parser.error("--restart-every/--concurrency-every must be >= 0")
    args.dsh_bin = Path(args.dsh_bin).expanduser()
    return args


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if args.dry_plan:
        print(json.dumps(coverage_plan(args, args.dry_plan), ensure_ascii=False, indent=2))
        return 0

    if args.report_only:
        run_dir = Path(args.report_only).expanduser().resolve()
        if not (run_dir / "progress.jsonl").is_file():
            raise SystemExit(f"BLOCKED: no progress.jsonl under {run_dir}")
        args.api_key = "report-only"
        soak = Soak(args, run_dir)
        previous = {}
        if (run_dir / "summary.json").is_file():
            try:
                previous = json.loads((run_dir / "summary.json").read_text())
            except ValueError:
                previous = {}
        soak.stop_reason = str(previous.get("stopReason") or "report-only")
        summary = soak.summarize()
        soak.write_summary(summary)
        soak.write_report(summary)
        print(soak.render_summary(summary))
        return 0

    root = SOAK_ROOT
    if args.resume:
        run_dir = Path(args.resume).expanduser().resolve()
        if not run_dir.is_dir():
            raise SystemExit(f"BLOCKED: no soak dir at {run_dir}")
    else:
        run_dir = Path(args.dir).expanduser().resolve() if args.dir else (
            root / time.strftime("%Y%m%d-%H%M%S")
        )
        run_dir.mkdir(parents=True, exist_ok=True)

    if not VENV_PYTHON.exists():
        raise SystemExit(
            f"BLOCKED: no backend venv at {VENV_PYTHON}. "
            "Run `bash scripts/backend-python.sh --version` once."
        )
    args.api_key = resolve_api_key(args.api_key)
    soak = Soak(args, run_dir)
    return soak.execute()


if __name__ == "__main__":
    sys.exit(main())
