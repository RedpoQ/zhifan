#!/usr/bin/env python3
"""Repeatable performance baselines for three learning paths (#1225).

Paths: start-learning, generate-explainer, consolidation-test. Each invocation
uses a private data root under ``--workdir``; the checked-out ``data/`` root and
any configured provider are never read or written. The network guard hooks the
synchronous httpx transport used by the current model client; it is not a
general all-protocol outbound sandbox. Real-provider measurements are reported
as ``NOT RUN`` unless a future run supplies an explicitly authorized provider.
"""
from __future__ import annotations

import argparse
import functools
import json
import math
import os
import platform
import sqlite3
import statistics
import subprocess
import sys
import threading
import time
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve()
ROOT = HERE.parents[3]
BACKEND = ROOT / "backend"
SCRIPT_PATH = str(HERE)

if str(BACKEND) not in sys.path[:1]:
    if str(BACKEND) in sys.path:
        sys.path.remove(str(BACKEND))
    sys.path.insert(0, str(BACKEND))

import app as _app  # noqa: E402

if not Path(_app.__file__).resolve().is_relative_to(BACKEND):
    raise SystemExit(
        f"refusing to run: app imported from {Path(_app.__file__).resolve()}, "
        f"expected the active worktree {BACKEND}"
    )

PATHS = ("start-learning", "generate-explainer", "consolidation-test")
PATH_SCENARIOS = {
    "start-learning": (
        "fresh_thread_create",
        "existing_thread_reuse",
    ),
    "generate-explainer": (
        "no_model_miss",
        "cache_hit",
        "isolated_fake_model_generate",
        "isolated_fake_model_retry",
        "isolated_fake_model_first_preview",
    ),
    "consolidation-test": (
        "no_model_miss",
        "cache_hit",
        "isolated_fake_model_generate_and_submit",
        "isolated_fake_model_retry",
        "isolated_fake_model_first_question",
    ),
}
KNOWN_SCENARIOS = {
    scenario
    for scenarios in PATH_SCENARIOS.values()
    for scenario in scenarios
} | {"real_provider"}
NETWORK_GUARD_SCOPE = (
    "sync_httpx_http_transport_blocked_in_process_asgi_allowed; "
    "other_protocols_not_intercepted"
)
STAGES = {
    "total": "totalMs",
    "pageRequestOrchestration": "orchestrationMs",
    "serialization": "serializationMs",
    "modelCall": "modelCallMs",
    "retry": "retryMs",
    "persistence": "persistenceMs",
    "httpRoundTrip": "httpMs",
}

#: How many fragments the fake provider splits its explainer reply into for the
#: first-preview baseline. 24 keeps the synthetic cadence (0.01 s each) short
#: enough to finish a run quickly while still separating "first block" from
#: "finished reply" by more than a single tick.
EXPLAINER_FRAGMENTS = 24

EXPLAINER_RESPONSE = {
    "title": "二分查找的边界",
    "summaryMarkdown": "## 二分查找的边界\n\n取中点比较，按结果缩小范围。",
    "complexity": "interactive",
    "steps": [
        {"label": "取中点", "text": "计算当前区间的中点。", "page": 1},
        {"label": "比较", "text": "把目标值与中点比较。", "page": 1},
        {"label": "缩小", "text": "按结果舍弃一半区间。", "page": 1},
    ],
}

VALID_PACK = {
    "hint": "先回想中点比较的步骤。",
    "items": [
        {
            "kind": "true_false",
            "prompt": "比较中点后只保留一半区间继续查找。",
            "options": [
                {
                    "key": "true",
                    "label": "正确",
                    "isCorrect": True,
                    "explanation": "每次比较后只保留有目标的一半区间。",
                },
                {
                    "key": "false",
                    "label": "错误",
                    "isCorrect": False,
                    "explanation": "区间会按比较结果舍弃一半，而不是全部保留。",
                },
            ],
            "noteTakeaway": "每次比较后区间减半。",
        },
        {
            "kind": "single_choice",
            "prompt": "有序数组查找时，第一步应该做什么？",
            "options": [
                {
                    "key": "A",
                    "label": "比较中点与目标",
                    "isCorrect": True,
                    "explanation": "先比较中点与目标，再决定保留哪一半。",
                },
                {
                    "key": "B",
                    "label": "从尾部逐个扫描",
                    "isCorrect": False,
                    "explanation": "逐个扫描会退化成线性查找。",
                },
                {
                    "key": "C",
                    "label": "打乱数组顺序",
                    "isCorrect": False,
                    "explanation": "打乱后无法利用有序性缩小范围。",
                },
            ],
            "noteTakeaway": "先比较中点。",
        },
    ],
}

INVALID_PACK = {
    "hint": "",
    "items": [
        {
            "kind": "true_false",
            "prompt": "比较中点后只保留一半区间继续查找。",
            "options": [
                {
                    "key": "true",
                    "label": "正确",
                    "isCorrect": True,
                    "explanation": "每次比较后只保留有目标的一半区间。",
                },
                {
                    "key": "false",
                    "label": "错误",
                    "isCorrect": False,
                    "explanation": "区间会按比较结果舍弃一半，而不是全部保留。",
                },
            ],
            "noteTakeaway": "每次比较后区间减半。",
        },
        {
            "kind": "true_false",
            "prompt": "有序数组从尾部扫描同样能每次排除一半？",
            "options": [
                {
                    "key": "true",
                    "label": "正确",
                    "isCorrect": True,
                    "explanation": "尾部扫描只能排除一个元素。",
                },
                {
                    "key": "false",
                    "label": "错误",
                    "isCorrect": False,
                    "explanation": "尾部扫描不能一次排除一半区间。",
                },
            ],
            "noteTakeaway": "两次判断题超过允许数量。",
        },
    ],
}


def utc_now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _nearest_rank(values: list[float], quantile: float) -> float:
    ordered = sorted(values)
    index = max(0, min(len(ordered) - 1, math.ceil(quantile * len(ordered)) - 1))
    return ordered[index]


def _ms(seconds: float) -> float:
    return round(seconds * 1000.0, 4)


def _cpu_model() -> str:
    try:
        for line in Path("/proc/cpuinfo").read_text(encoding="utf-8").splitlines():
            if line.startswith("model name"):
                return line.split(":", 1)[1].strip()
    except OSError:
        pass
    return platform.processor() or platform.machine()


def _meminfo(proc_root: Path = Path("/proc")) -> tuple[float | None, float | None]:
    values: dict[str, float] = {}
    try:
        for line in (proc_root / "meminfo").read_text(encoding="utf-8").splitlines():
            key, _, rest = line.partition(":")
            parts = rest.split()
            if parts:
                values[key] = float(parts[0])
    except OSError:
        pass
    return values.get("MemAvailable"), values.get("MemTotal")


def load_snapshot(
    *,
    proc_root: Path = Path("/proc"),
    loadavg_reader: Callable[[], tuple[float, float, float]] | None = None,
) -> dict[str, Any]:
    try:
        load1, load5, load15 = (loadavg_reader or os.getloadavg)()
    except (OSError, AttributeError, NotImplementedError):
        load1 = load5 = load15 = None
    available, total = _meminfo(proc_root)
    load_available = load1 is not None and load5 is not None and load15 is not None
    memory_available = available is not None and total is not None
    if load_available and memory_available:
        availability = "available"
    elif load_available or memory_available:
        availability = "partial"
    else:
        availability = "unavailable"
    return {
        "availability": availability,
        "load1": round(load1, 3) if load1 is not None else None,
        "load5": round(load5, 3) if load5 is not None else None,
        "load15": round(load15, 3) if load15 is not None else None,
        "cpuCount": os.cpu_count() or 1,
        "memAvailableKiB": available,
        "memTotalKiB": total,
        "capturedAt": utc_now(),
    }


def environment(data_root: Path, db_path: Path, network_guarded: bool) -> dict[str, Any]:
    try:
        head = subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True, check=True
        ).stdout.strip()
        tree = subprocess.run(
            ["git", "rev-parse", "HEAD^{tree}"], cwd=ROOT, capture_output=True, text=True, check=True
        ).stdout.strip()
        dirty = subprocess.run(
            ["git", "status", "--porcelain"], cwd=ROOT, capture_output=True, text=True, check=True
        ).stdout.strip()
    except (subprocess.CalledProcessError, FileNotFoundError):
        head, tree, dirty = "unknown", "unknown", "unknown"
    return {
        "gitHead": head,
        "gitTree": tree,
        "worktreeDirty": bool(dirty),
        "python": sys.version.split()[0],
        "sqlite": sqlite3.sqlite_version,
        "platform": platform.platform(),
        "cpu": _cpu_model(),
        "cpuCount": os.cpu_count() or 1,
        "dbPath": str(db_path),
        "dataRoot": str(data_root),
        "benchmarkScript": SCRIPT_PATH,
        "networkGuarded": network_guarded,
    }


# ---------------------------------------------------------------------------
# Instrumentation: server serialization / persistence / model seam
# ---------------------------------------------------------------------------


class RequestSink:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.model_calls: list[tuple[str, float]] = []
        self.persistence_statement_s = 0.0
        self.persistence_commit_s = 0.0
        self.statement_count = 0
        self.write_statement_count = 0
        self.server_request_parse_s = 0.0
        self.server_response_encode_s = 0.0

    def add_model_call(self, action: str, seconds: float) -> None:
        with self.lock:
            self.model_calls.append((action, seconds))

    def add_statement(self, sql: str, seconds: float) -> None:
        with self.lock:
            self.persistence_statement_s += seconds
            self.statement_count += 1
            if sql.lstrip().upper().startswith(
                ("INSERT", "UPDATE", "DELETE", "REPLACE", "CREATE", "ALTER", "DROP")
            ):
                self.write_statement_count += 1

    def add_commit(self, seconds: float) -> None:
        with self.lock:
            self.persistence_commit_s += seconds

    def add_request_parse(self, seconds: float) -> None:
        with self.lock:
            self.server_request_parse_s += seconds

    def add_response_encode(self, seconds: float) -> None:
        with self.lock:
            self.server_response_encode_s += seconds


_ACTIVE_SINK: RequestSink | None = None


def _current_sink() -> RequestSink | None:
    return _ACTIVE_SINK


class Instrumentation:
    """Wraps existing seams for measurement only; restored when the run ends."""

    def __init__(self) -> None:
        self._restore: list[tuple[Any, str, Any]] = []
        self.network_guarded = False

    def _patch(self, target: Any, name: str, replacement: Any) -> None:
        self._restore.append((target, name, getattr(target, name)))
        setattr(target, name, replacement)

    def install(self) -> None:
        import httpx
        from starlette.requests import Request
        from starlette.responses import JSONResponse

        from app.storage.write_scope import WriteGuardedConnection

        original_handle = httpx.HTTPTransport.handle_request

        def guarded_handle(transport: Any, request: Any) -> Any:
            raise AssertionError(
                f"network blocked by learning-path benchmark: {request.method} {request.url}"
            )

        self._patch(httpx.HTTPTransport, "handle_request", guarded_handle)
        self.network_guarded = httpx.HTTPTransport.handle_request is guarded_handle

        original_render = JSONResponse.render

        def timed_render(response: Any, content: Any) -> bytes:
            sink = _current_sink()
            if sink is None:
                return original_render(response, content)
            started = time.perf_counter()
            try:
                return original_render(response, content)
            finally:
                sink.add_response_encode(time.perf_counter() - started)

        self._patch(JSONResponse, "render", timed_render)

        original_json = Request.json

        async def timed_json(request: Any, *args: Any, **kwargs: Any) -> Any:
            sink = _current_sink()
            if sink is None:
                return await original_json(request, *args, **kwargs)
            started = time.perf_counter()
            try:
                return await original_json(request, *args, **kwargs)
            finally:
                sink.add_request_parse(time.perf_counter() - started)

        self._patch(Request, "json", timed_json)

        for method_name in ("execute", "executemany", "executescript"):
            original = getattr(WriteGuardedConnection, method_name)

            @functools.wraps(original)
            def timed_statement(
                connection: Any,
                sql: Any,
                *args: Any,
                __original: Any = original,
                __method: str = method_name,
                **kwargs: Any,
            ) -> Any:
                sink = _current_sink()
                if sink is None:
                    return __original(connection, sql, *args, **kwargs)
                started = time.perf_counter()
                try:
                    return __original(connection, sql, *args, **kwargs)
                finally:
                    sink.add_statement(str(sql), time.perf_counter() - started)

            self._patch(WriteGuardedConnection, method_name, timed_statement)

        original_commit = WriteGuardedConnection.commit

        @functools.wraps(original_commit)
        def timed_commit(connection: Any) -> None:
            sink = _current_sink()
            if sink is None:
                return original_commit(connection)
            started = time.perf_counter()
            try:
                return original_commit(connection)
            finally:
                sink.add_commit(time.perf_counter() - started)

        self._patch(WriteGuardedConnection, "commit", timed_commit)

        original_exit = WriteGuardedConnection.__exit__

        @functools.wraps(original_exit)
        def timed_exit(connection: Any, exc_type: Any, exc: Any, tb: Any) -> Any:
            sink = _current_sink()
            if sink is None:
                return original_exit(connection, exc_type, exc, tb)
            started = time.perf_counter()
            try:
                return original_exit(connection, exc_type, exc, tb)
            finally:
                sink.add_commit(time.perf_counter() - started)

        self._patch(WriteGuardedConnection, "__exit__", timed_exit)

    def restore(self) -> None:
        global _ACTIVE_SINK
        _ACTIVE_SINK = None
        for target, name, original in reversed(self._restore):
            setattr(target, name, original)
        self._restore.clear()


# ---------------------------------------------------------------------------
# Fake model seam (isolated; never network, never paid provider)
# ---------------------------------------------------------------------------


class FakeModel:
    def __init__(
        self, *, retry: bool = False, fragment_delay: float = 0.0
    ) -> None:
        self.retry = retry
        self.calls: list[str] = []
        self.fragment_delay = fragment_delay
        self.sink: Any = None

    def for_sink(self, sink: Any) -> "FakeModel":
        """A copy of this model that hands fragments to ``sink``, as a client would."""
        clone = FakeModel(retry=self.retry, fragment_delay=self.fragment_delay)
        clone.calls = self.calls
        clone.sink = sink
        return clone

    def answer_with_context(
        self,
        *,
        question: str,
        context: str,
        budget: Any,
        system: str | None = None,
    ) -> str:
        del question, context, system
        action = str(getattr(budget, "action", ""))
        call_number = sum(1 for item in self.calls if item == action) + 1
        self.calls.append(action)
        started = time.perf_counter()
        try:
            if action == "explainer" and self.fragment_delay:
                payload = (
                    {"title": ""}
                    if self.retry and call_number == 1
                    else EXPLAINER_RESPONSE
                )
                return self._fragmented_explainer(payload)
            if action == "explainer":
                if self.retry and call_number == 1:
                    return json.dumps({"title": ""}, ensure_ascii=False)
                return json.dumps(EXPLAINER_RESPONSE, ensure_ascii=False)
            if action == "practice_pack" and self.fragment_delay:
                payload = (
                    INVALID_PACK if self.retry and call_number == 1 else VALID_PACK
                )
                return self._fragmented_text(
                    json.dumps(payload, ensure_ascii=False)
                )
            if action == "practice_pack":
                if self.retry and call_number == 1:
                    return json.dumps(INVALID_PACK, ensure_ascii=False)
                return json.dumps(VALID_PACK, ensure_ascii=False)
            raise AssertionError(f"unexpected model action in baseline: {action}")
        finally:
            sink = _current_sink()
            if sink is not None:
                sink.add_model_call(action, time.perf_counter() - started)


    def _fragmented_explainer(self, payload: Any) -> str:
        """The reply as the fragments a streaming provider emits, one per tick."""
        if payload is None:
            return self._fragmented_text(json.dumps({"title": ""}, ensure_ascii=False))
        return self._fragmented_text(json.dumps(payload, ensure_ascii=False))

    def _fragmented_text(self, text: str) -> str:
        """Hand the reply over the way a stream would, one fragment per tick.

        The point of this mode is the *timing* of the first presentable block (or
        question), so the action's own reader sees prefixes of the reply exactly as
        the real adapter feeds them.
        """
        step = max(1, math.ceil(len(text) / EXPLAINER_FRAGMENTS))
        for index in range(0, len(text), step):
            fragment = text[index : index + step]
            if self.sink is not None:
                self.sink(fragment)
            time.sleep(self.fragment_delay)
        return text


class FakeModelPatch:
    def __init__(self, model: FakeModel) -> None:
        self.model = model
        self._restore: list[tuple[Any, str, Any]] = []

    def __enter__(self) -> FakeModel:
        from app.services import live_reply, model_access, study_thread_coaching

        def client_for_attempt(conversation_id: str | None = None) -> tuple[Any, str]:
            del conversation_id
            return self.model.for_sink(live_reply.running()), "isolated_fake"

        targets = (
            (model_access, "client_for_attempt", client_for_attempt),
            (model_access, "require_client", client_for_attempt),
            (study_thread_coaching, "client_for_attempt", client_for_attempt),
            (study_thread_coaching, "require_client", client_for_attempt),
        )
        for target, name, replacement in targets:
            if not hasattr(target, name):
                continue
            self._restore.append((target, name, getattr(target, name)))
            setattr(target, name, replacement)
        return self.model

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        for target, name, original in reversed(self._restore):
            setattr(target, name, original)
        self._restore.clear()


# ---------------------------------------------------------------------------
# Fixture through public API
# ---------------------------------------------------------------------------


def _fixture_markdown(sections: int) -> str:
    parts: list[str] = []
    for index in range(sections):
        paragraphs = "\n\n".join(
            f"第{index}节第{part}段：比较中点后缩小范围，形成可验证的来源事实。"
            for part in range(6)
        )
        parts.append(f"# 第{index}节 标题\n\n{paragraphs}")
    return "\n\n".join(parts) + "\n"


@dataclass
class Fixture:
    client: Any
    document_id: str
    units: list[dict[str, Any]]
    consumed: int = 0
    opened_threads: dict[str, str] = field(default_factory=dict)

    def next_unit(self) -> dict[str, Any]:
        if self.consumed >= len(self.units):
            raise RuntimeError(
                f"fixture exhausted: {self.consumed}/{len(self.units)} units consumed"
            )
        unit = self.units[self.consumed]
        self.consumed += 1
        return unit

    def open_thread(self, unit: Mapping[str, Any], *, key: str | None = None) -> str:
        body = {
            "idempotencyKey": key or f"seed-open-{uuid.uuid4().hex}",
            "title": unit["title"],
            "problemStatement": unit.get("summary") or unit["title"],
            "sourceRef": {"documentId": self.document_id, "learningUnitId": unit["id"]},
        }
        response = self.client.post(
            "/api/study-threads/open-unit",
            content=json.dumps(body, ensure_ascii=False).encode("utf-8"),
            headers={"content-type": "application/json"},
        )
        if response.status_code not in (200, 201):
            raise RuntimeError(f"seed open-unit failed: {response.status_code} {response.text}")
        thread_id = response.json()["bundle"]["thread"]["id"]
        self.opened_threads[unit["id"]] = thread_id
        return thread_id


def seed_fixture(client: Any, workdir: Path, sections: int) -> Fixture:
    source = workdir / "fixture.md"
    source.write_text(_fixture_markdown(sections), encoding="utf-8", newline="\n")
    upload = client.post(
        "/api/documents/upload",
        files={"file": (source.name, source.read_bytes(), "application/octet-stream")},
    )
    if upload.status_code != 200:
        raise SystemExit(f"fixture upload failed: {upload.status_code} {upload.text}")
    document_id = upload.json()["documentId"]
    organized = client.post(
        f"/api/documents/{document_id}/generate-learning-units",
        content=b"{}",
        headers={"content-type": "application/json"},
    )
    if organized.status_code != 200:
        raise SystemExit(
            f"fixture unit organization failed: {organized.status_code} {organized.text}"
        )
    listed = client.get(f"/api/documents/{document_id}/learning-units")
    if listed.status_code != 200:
        raise SystemExit(f"fixture unit list failed: {listed.status_code} {listed.text}")
    units = listed.json()["units"]
    if len(units) < sections:
        raise SystemExit(
            f"fixture produced {len(units)} units, expected at least {sections}"
        )
    return Fixture(client=client, document_id=document_id, units=units)


def _seed_post(client: Any, path: str, body: Mapping[str, Any]) -> Any:
    return client.post(
        path,
        content=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        headers={"content-type": "application/json"},
    )


def seed_explainer(client: Any, thread_id: str) -> None:
    model = FakeModel()
    with FakeModelPatch(model):
        response = _seed_post(
            client, "/api/artifacts/explainers", {"studyThreadId": thread_id}
        )
    if response.status_code != 200 or response.json().get("status") != "generated":
        raise SystemExit(
            f"explainer seed failed: {response.status_code} {response.text}"
        )


def seed_pack(client: Any, thread_id: str) -> dict[str, Any]:
    model = FakeModel()
    with FakeModelPatch(model):
        response = _seed_post(
            client, f"/api/study-threads/{thread_id}/practice-pack", {}
        )
    if response.status_code != 200 or response.json().get("status") != "applied":
        raise SystemExit(f"pack seed failed: {response.status_code} {response.text}")
    return response.json()["pack"]


# ---------------------------------------------------------------------------
# Scenario driver
# ---------------------------------------------------------------------------


@dataclass
class StepResult:
    status_code: int
    payload: Any
    bytes_in: int
    bytes_out: int


@dataclass
class Step:
    """One request, or one measured unit of work expressed as a callable.

    A ``measure`` hook exists for a step whose interesting fact is a *moment
    inside* the work rather than the request's own duration: "when did the first
    readable block appear, and when did the row settle" cannot be read off one
    request/response pair. The hook owns the work and answers its milestones; the
    sample records them beside the ordinary stage timings.
    """

    method: str
    path: str | Callable[[dict[str, Any]], str]
    body: Mapping[str, Any] | Callable[[dict[str, Any]], Mapping[str, Any]] | None = None
    expected_status: tuple[int, ...] = (200,)
    validate: Callable[[Any, int], None] | None = None
    measure: Callable[[Any, dict[str, Any]], dict[str, float]] | None = None


@dataclass
class ScenarioSpec:
    name: str
    description: str
    cache_state: str
    status: str
    measurement_kind: str
    model_mode: str
    performance_claim: bool
    limitations: list[str]
    steps_for_run: Callable[[int, dict[str, Any]], list[Step]]
    expected_model_calls: int
    expected_retries: int
    expect_writes: str | None = None
    fake_retry: bool = False
    fake_fragment_delay: float = 0.0
    setup: Callable[[dict[str, Any]], None] | None = None


def _run_step(
    client: Any,
    step: Step,
    context: dict[str, Any],
    totals: dict[str, Any],
) -> tuple[StepResult, float, float, float, float]:
    if step.measure is not None:
        return _run_measured_step(client, step, context, totals)
    path = step.path(context) if callable(step.path) else step.path
    body = step.body(context) if callable(step.body) else step.body
    request_encode_s = 0.0
    body_bytes = b""
    if body is not None:
        started = time.perf_counter()
        body_bytes = json.dumps(body, ensure_ascii=False).encode("utf-8")
        request_encode_s = time.perf_counter() - started
    headers = {"content-type": "application/json"} if body is not None else {}
    sink = RequestSink()
    global _ACTIVE_SINK
    _ACTIVE_SINK = sink
    http_s = 0.0
    decode_s = 0.0
    response_bytes = 0
    result: StepResult | None = None
    try:
        started = time.perf_counter()
        try:
            response = client.request(
                step.method, path, content=body_bytes or None, headers=headers
            )
        finally:
            http_s = time.perf_counter() - started
            _ACTIVE_SINK = None
        payload: Any = None
        if response.content:
            started = time.perf_counter()
            try:
                payload = json.loads(response.content.decode("utf-8"))
            finally:
                decode_s = time.perf_counter() - started
        response_bytes = len(response.content)
        result = StepResult(
            response.status_code, payload, len(body_bytes), response_bytes
        )
        if response.status_code not in step.expected_status:
            raise AssertionError(
                f"{step.method} {path} returned {response.status_code}, "
                f"expected {step.expected_status}: {response.text[:300]}"
            )
        if step.validate is not None:
            step.validate(payload, response.status_code)
    finally:
        _ACTIVE_SINK = None
        with sink.lock:
            model_calls = len(sink.model_calls)
            retry_calls = max(0, model_calls - 1)
            retry_s = sum(seconds for _, seconds in sink.model_calls[1:])
            model_s = sum(seconds for _, seconds in sink.model_calls)
            persistence_s = sink.persistence_statement_s + sink.persistence_commit_s
            totals["modelCalls"] += model_calls
            totals["retries"] += retry_calls
            totals["modelCallMs"] += model_s * 1000.0
            totals["retryMs"] += retry_s * 1000.0
            totals["persistenceMs"] += persistence_s * 1000.0
            totals["writeStatements"] += sink.write_statement_count
            totals["serverRequestParseMs"] += sink.server_request_parse_s * 1000.0
            totals["serverResponseEncodeMs"] += (
                sink.server_response_encode_s * 1000.0
            )
        totals["clientRequestEncodeMs"] += request_encode_s * 1000.0
        totals["clientResponseDecodeMs"] += decode_s * 1000.0
        totals["requestBytes"] += len(body_bytes)
        totals["responseBytes"] += response_bytes
        totals["httpMs"] += http_s * 1000.0
    assert result is not None
    context["steps"].append(result)
    context["last"] = result
    return (
        result,
        http_s,
        request_encode_s,
        decode_s,
        sink.server_request_parse_s * 1000.0,
    )


def _run_measured_step(
    client: Any,
    step: Step,
    context: dict[str, Any],
    totals: dict[str, Any],
) -> tuple[StepResult, float, float, float, float]:
    """Run a step whose owner measures itself, and record its milestones."""
    assert step.measure is not None
    sink = RequestSink()
    global _ACTIVE_SINK
    _ACTIVE_SINK = sink
    started = time.perf_counter()
    try:
        milestones = step.measure(client, context)
    finally:
        http_s = time.perf_counter() - started
        _ACTIVE_SINK = None
        with sink.lock:
            model_calls = len(sink.model_calls)
            totals["modelCalls"] += model_calls
            totals["retries"] += max(0, model_calls - 1)
            totals["modelCallMs"] += sum(seconds for _, seconds in sink.model_calls) * 1000.0
            totals["retryMs"] += sum(seconds for _, seconds in sink.model_calls[1:]) * 1000.0
            totals["persistenceMs"] += sink.persistence_statement_s + sink.persistence_commit_s
            totals["writeStatements"] += sink.write_statement_count
            totals["serverRequestParseMs"] += sink.server_request_parse_s * 1000.0
            totals["serverResponseEncodeMs"] += sink.server_response_encode_s * 1000.0
    totals["httpMs"] += http_s * 1000.0
    totals["milestones"] = milestones
    result = StepResult(200, None, 0, 0)
    context["steps"].append(result)
    context["last"] = result
    return (result, http_s, 0.0, 0.0, sink.server_request_parse_s * 1000.0)


def _inject_validation_failure(
    step: Step, scenario: str, run_index: int, step_index: int
) -> Step:
    def validate(payload: Any, status_code: int) -> None:
        del payload, status_code
        raise AssertionError(
            "injected response validation failure at "
            f"{scenario} run {run_index} step {step_index}"
        )

    return Step(
        method=step.method,
        path=step.path,
        body=step.body,
        expected_status=step.expected_status,
        validate=validate,
    )


def _scenario_result(
    spec: ScenarioSpec,
    samples: list[dict[str, Any]],
    *,
    machine_start: dict[str, Any],
    machine_end: dict[str, Any],
) -> dict[str, Any]:
    errors = sum(sample["errors"] for sample in samples)
    valid_samples = [sample for sample in samples if sample["errors"] == 0]
    failed_runs = len(samples) - len(valid_samples)
    failed = failed_runs > 0
    model_calls = sum(sample["modelCalls"] for sample in samples)
    retries = sum(sample["retries"] for sample in samples)
    successful = (
        0 if spec.status == "EXPECTED_UNAVAILABLE" else len(valid_samples)
    )
    result: dict[str, Any] = {
        "status": "FAILED" if failed else spec.status,
        "description": spec.description,
        "measurementKind": spec.measurement_kind,
        "performanceClaim": bool(spec.performance_claim and not failed),
        "cacheState": spec.cache_state,
        "modelMode": spec.model_mode,
        "runs": len(samples),
        "validRuns": len(valid_samples),
        "failedRuns": failed_runs,
        "errors": errors,
        "modelCalls": model_calls,
        "retries": retries,
        "successfulRuns": successful,
        "expectedUnavailableRuns": (
            len(samples)
            if spec.status == "EXPECTED_UNAVAILABLE" and not failed
            else 0
        ),
        "samples": samples,
        "limitations": spec.limitations,
    }
    if valid_samples:
        result["stageMetrics"] = {
            stage_name: _metric_block(
                valid_samples,
                key,
                spec.cache_state,
                machine_start,
                machine_end,
                excluded_samples=failed_runs,
                errors=errors,
            )
            for stage_name, key in STAGES.items()
        }
        milestones = _milestone_metrics(valid_samples, spec.cache_state)
        if milestones:
            result["milestones"] = milestones
    return result


def _milestone_metrics(
    samples: list[dict[str, Any]], cache_state: str
) -> dict[str, dict[str, float]]:
    """p50/p95 of every named milestone any sample recorded.

    A milestone is a moment inside the work (``previewMs`` - the first block a
    learner could read; ``finishMs`` - the row that landed), so it is summarised
    with the same nearest-rank rule as a stage and kept beside it rather than
    folded into one number: the difference between the two is the whole point.
    """
    names = sorted(
        {name for sample in samples for name in (sample.get("milestones") or {})}
    )
    summary: dict[str, dict[str, float]] = {}
    for name in names:
        values = sorted(
            float(sample["milestones"][name])
            for sample in samples
            if name in (sample.get("milestones") or {})
        )
        if not values:
            continue
        summary[name] = {
            "runs": len(values),
            "p50Ms": round(statistics.median(values), 4),
            "p95Ms": round(_nearest_rank(values, 0.95), 4),
            "minMs": round(values[0], 4),
            "maxMs": round(values[-1], 4),
            "cacheState": cache_state,
        }
    return summary


def _metric_block(
    samples: list[dict[str, Any]],
    key: str,
    cache_state: str,
    machine_start: dict[str, Any],
    machine_end: dict[str, Any],
    *,
    excluded_samples: int = 0,
    errors: int = 0,
) -> dict[str, Any]:
    values = [float(sample[key]) for sample in samples]
    ordered = sorted(values)
    p50 = round(statistics.median(ordered), 4)
    p95 = round(_nearest_rank(ordered, 0.95), 4)
    minimum = round(ordered[0], 4)
    maximum = round(ordered[-1], 4)
    return {
        "runs": len(samples),
        "excludedSamples": excluded_samples,
        "p50Ms": p50,
        "p95Ms": p95,
        "minMs": minimum,
        "maxMs": maximum,
        "rangeMs": round(maximum - minimum, 4),
        "errors": errors,
        "cacheState": cache_state,
        "modelCalls": sum(sample["modelCalls"] for sample in samples),
        "retries": sum(sample["retries"] for sample in samples),
        "machineLoad": {"start": machine_start, "end": machine_end},
    }


def run_scenario(
    client: Any,
    spec: ScenarioSpec,
    runs: int,
    *,
    simulate_failures: Mapping[int, tuple[int, str]] | None = None,
) -> dict[str, Any]:
    machine_start = load_snapshot()
    samples: list[dict[str, Any]] = []
    for run_index in range(1, runs + 1):
        context: dict[str, Any] = {"steps": [], "last": None, "run": run_index}
        run_load = load_snapshot()
        totals: dict[str, Any] = {
            "modelCalls": 0,
            "retries": 0,
            "modelCallMs": 0.0,
            "retryMs": 0.0,
            "persistenceMs": 0.0,
            "writeStatements": 0,
            "clientRequestEncodeMs": 0.0,
            "clientResponseDecodeMs": 0.0,
            "serverRequestParseMs": 0.0,
            "serverResponseEncodeMs": 0.0,
            "requestBytes": 0,
            "responseBytes": 0,
            "httpMs": 0.0,
            "milestones": {},
        }
        run_errors = 0
        error_text: str | None = None
        started: float | None = None
        try:
            if spec.setup is not None:
                spec.setup(context)
            steps = spec.steps_for_run(run_index, context)
            injected = (
                simulate_failures.get(run_index)
                if simulate_failures is not None
                else None
            )
            if injected is not None and not 1 <= injected[0] <= len(steps):
                raise RuntimeError(
                    f"simulated failure target {spec.name} run {run_index} "
                    f"requested step {injected[0]}, but scenario has "
                    f"{len(steps)} step(s)"
                )
            started = time.perf_counter()
            fake_context: Any = None
            if spec.model_mode == "isolated_fake":
                fake_context = FakeModelPatch(
                    FakeModel(
                        retry=spec.fake_retry,
                        fragment_delay=spec.fake_fragment_delay,
                    )
                )
                fake_context.__enter__()
            try:
                for step_index, step in enumerate(steps, start=1):
                    if injected is not None and injected[0] == step_index:
                        if injected[1] == "before":
                            raise RuntimeError(
                                "injected benchmark failure at run "
                                f"{run_index} step {step_index}"
                            )
                        step = _inject_validation_failure(
                            step, spec.name, run_index, step_index
                        )
                    _run_step(client, step, context, totals)
            finally:
                if fake_context is not None:
                    fake_context.__exit__(None, None, None)
            if totals["modelCalls"] != spec.expected_model_calls:
                raise AssertionError(
                    f"model calls {totals['modelCalls']} != expected {spec.expected_model_calls}"
                )
            if totals["retries"] != spec.expected_retries:
                raise AssertionError(
                    f"retries {totals['retries']} != expected {spec.expected_retries}"
                )
            if spec.expect_writes == "zero" and totals["writeStatements"] != 0:
                raise AssertionError(
                    f"expected zero writes, observed {totals['writeStatements']}"
                )
            if spec.expect_writes == "nonzero" and totals["writeStatements"] == 0:
                raise AssertionError("expected persistence writes, observed zero")
        except Exception as exc:  # noqa: BLE001 - one failed run is evidence
            run_errors = 1
            error_text = f"{type(exc).__name__}: {exc}"
        total_s = time.perf_counter() - started if started is not None else 0.0
        total_ms = total_s * 1000.0
        http_ms = totals["httpMs"]
        client_serialization_ms = (
            totals["clientRequestEncodeMs"] + totals["clientResponseDecodeMs"]
        )
        orchestration_ms = max(0.0, total_ms - http_ms - client_serialization_ms)
        serialization_ms = (
            client_serialization_ms
            + totals["serverRequestParseMs"]
            + totals["serverResponseEncodeMs"]
        )
        sample = {
            "run": run_index,
            "cacheState": spec.cache_state,
            "status": "error" if run_errors else spec.status,
            "errors": run_errors,
            "excludedFromStatistics": bool(run_errors),
            "totalMs": round(total_ms, 4),
            "httpMs": round(http_ms, 4),
            "orchestrationMs": round(orchestration_ms, 4),
            "serializationMs": round(serialization_ms, 4),
            "modelCallMs": round(totals["modelCallMs"], 4),
            "retryMs": round(totals["retryMs"], 4),
            "persistenceMs": round(totals["persistenceMs"], 4),
            "modelCalls": totals["modelCalls"],
            "retries": totals["retries"],
            "writeStatements": totals["writeStatements"],
            "requestBytes": totals["requestBytes"],
            "responseBytes": totals["responseBytes"],
            "clientRequestEncodeMs": round(totals["clientRequestEncodeMs"], 4),
            "serverRequestParseMs": round(totals["serverRequestParseMs"], 4),
            "serverResponseEncodeMs": round(totals["serverResponseEncodeMs"], 4),
            "clientResponseDecodeMs": round(totals["clientResponseDecodeMs"], 4),
            "machineLoad": run_load,
            "error": error_text,
        }
        if totals.get("milestones"):
            sample["milestones"] = dict(totals["milestones"])
        samples.append(sample)
    machine_end = load_snapshot()
    return _scenario_result(
        spec,
        samples,
        machine_start=machine_start,
        machine_end=machine_end,
    )


def _not_run_scenario(name: str, description: str, reason: str) -> dict[str, Any]:
    return {
        "status": "NOT RUN",
        "description": description,
        "measurementKind": "not_run",
        "performanceClaim": False,
        "cacheState": "not_run",
        "modelMode": "none",
        "runs": 0,
        "validRuns": 0,
        "failedRuns": 0,
        "errors": 0,
        "modelCalls": 0,
        "retries": 0,
        "successfulRuns": 0,
        "expectedUnavailableRuns": 0,
        "samples": [],
        "limitations": [reason],
    }


COMMON_LIMITATION = (
    "Measured in-process through FastAPI TestClient/ASGI on an isolated data root; "
    "excludes browser rendering, desktop IPC, and external network transport."
)


# ---------------------------------------------------------------------------
# Path implementations
# ---------------------------------------------------------------------------


def _validate_open_unit(expected_status: str, expected_thread: str | None = None):
    def validate(payload: Any, status_code: int) -> None:
        del status_code
        if not isinstance(payload, Mapping):
            raise AssertionError("open-unit response is not an object")
        if payload.get("status") != expected_status:
            raise AssertionError(f"open-unit status {payload.get('status')} != {expected_status}")
        bundle = payload.get("bundle")
        thread = (bundle or {}).get("thread") if isinstance(bundle, Mapping) else None
        thread_id = thread.get("id") if isinstance(thread, Mapping) else None
        if not isinstance(thread_id, str) or not thread_id:
            raise AssertionError("open-unit response has no thread id")
        if expected_thread is not None and thread_id != expected_thread:
            raise AssertionError(f"thread {thread_id} != expected {expected_thread}")

    return validate


def _validate_bundle(expected_thread: str | None = None):
    def validate(payload: Any, status_code: int) -> None:
        del status_code
        if not isinstance(payload, Mapping):
            raise AssertionError("bundle response is not an object")
        thread = payload.get("thread")
        thread_id = thread.get("id") if isinstance(thread, Mapping) else None
        if not isinstance(thread_id, str) or not thread_id:
            raise AssertionError("bundle response has no thread id")
        if expected_thread is not None and thread_id != expected_thread:
            raise AssertionError(f"bundle thread {thread_id} != expected {expected_thread}")

    return validate


def build_start_learning_path(
    client: Any,
    fixture: Fixture,
    runs: int,
    *,
    faults: Mapping[str, Mapping[int, int]] | None = None,
) -> dict[str, Any]:
    fresh_spec = ScenarioSpec(
        name="fresh_thread_create",
        description=(
            "点击「开始学习」打开一个尚无线程的资料单元：POST open-unit 创建线程，"
            "随后页面读取 GET /api/study-threads/{id}。"
        ),
        cache_state="fresh_thread_create",
        status="MEASURED",
        measurement_kind="deterministic",
        model_mode="none",
        performance_claim=True,
        limitations=[COMMON_LIMITATION],
        expected_model_calls=0,
        expected_retries=0,
        expect_writes="nonzero",
        setup=lambda ctx: ctx.update(unit=fixture.next_unit()),
        steps_for_run=lambda run, ctx: [
            Step(
                "POST",
                "/api/study-threads/open-unit",
                body=lambda c: {
                    "idempotencyKey": f"open-fresh-{run}-{c['unit']['id']}",
                    "title": c["unit"]["title"],
                    "problemStatement": c["unit"].get("summary") or c["unit"]["title"],
                    "sourceRef": {
                        "documentId": fixture.document_id,
                        "learningUnitId": c["unit"]["id"],
                    },
                },
                expected_status=(201,),
                validate=_validate_open_unit("applied"),
            ),
            Step(
                "GET",
                lambda c: f"/api/study-threads/{c['steps'][0].payload['bundle']['thread']['id']}",
                validate=_validate_bundle(
                    None
                ),
            ),
        ],
    )

    reuse_unit = fixture.next_unit()
    reuse_thread = fixture.open_thread(reuse_unit, key=f"seed-reuse-{reuse_unit['id']}")

    reuse_spec = ScenarioSpec(
        name="existing_thread_reuse",
        description=(
            "同一资料单元再次点击「开始学习」：POST open-unit 复用已有线程（reused），"
            "随后页面读取 GET /api/study-threads/{id}。"
        ),
        cache_state="existing_thread_reuse",
        status="MEASURED",
        measurement_kind="deterministic",
        model_mode="none",
        performance_claim=True,
        limitations=[COMMON_LIMITATION],
        expected_model_calls=0,
        expected_retries=0,
        expect_writes="zero",
        steps_for_run=lambda run, ctx: [
            Step(
                "POST",
                "/api/study-threads/open-unit",
                body=lambda c: {
                    "idempotencyKey": f"open-reuse-{run}-{uuid.uuid4().hex}",
                    "title": reuse_unit["title"],
                    "problemStatement": reuse_unit.get("summary") or reuse_unit["title"],
                    "sourceRef": {
                        "documentId": fixture.document_id,
                        "learningUnitId": reuse_unit["id"],
                    },
                },
                expected_status=(200,),
                validate=_validate_open_unit("reused", reuse_thread),
            ),
            Step(
                "GET",
                f"/api/study-threads/{reuse_thread}",
                validate=_validate_bundle(reuse_thread),
            ),
        ],
    )

    return {
        "title": "开始学习",
        "entry": [
            "POST /api/study-threads/open-unit",
            "GET /api/study-threads/{thread_id}",
        ],
        "scenarios": {
            fresh_spec.name: run_scenario(
                client,
                fresh_spec,
                runs,
                simulate_failures=(faults or {}).get(fresh_spec.name),
            ),
            reuse_spec.name: run_scenario(
                client,
                reuse_spec,
                runs,
                simulate_failures=(faults or {}).get(reuse_spec.name),
            ),
        },
        "realProvider": {
            "status": "NOT APPLICABLE",
            "reason": "开始学习路径不调用模型。",
        },
    }


def _validate_detail_code(expected_code: str):
    def validate(payload: Any, status_code: int) -> None:
        del status_code
        detail = payload.get("detail") if isinstance(payload, Mapping) else None
        code = detail.get("code") if isinstance(detail, Mapping) else None
        if code != expected_code:
            raise AssertionError(f"error code {code!r} != {expected_code!r}")

    return validate


def _validate_status_value(*values: str):
    def validate(payload: Any, status_code: int) -> None:
        del status_code
        status = payload.get("status") if isinstance(payload, Mapping) else None
        if status not in values:
            raise AssertionError(f"status {status!r} not in {values!r}")

    return validate


def _validate_bundle_explainer_ready(payload: Any, status_code: int) -> None:
    del status_code
    if not isinstance(payload, Mapping):
        raise AssertionError("bundle response is not an object")
    explainer_state = payload.get("explainerState")
    if not isinstance(explainer_state, Mapping) or explainer_state.get("status") != "ready":
        raise AssertionError("bundle explainerState is not ready")


def _explainer_get_path(context: dict[str, Any]) -> str:
    return f"/api/artifacts/explainers?studyThreadId={context['threadId']}"


def _first_preview_step(fragment_count: int) -> Step:
    """One generation measured at two milestones: first block and finished row.

    The step's own wall clock is the request, so it cannot express "when the first
    sentence became readable". The milestones are recorded from the two facts a
    panel actually sees - the preview route answering with a block, and the
    session row reaching ``completed`` - and attached to the sample as
    ``milestones`` (seconds after this step started).
    """
    def measure(client: Any, context: dict[str, Any]) -> dict[str, float]:
        started = time.perf_counter()
        opened = client.post(
            "/api/artifacts/explainers/sessions",
            content=json.dumps(
                {"studyThreadId": context["threadId"]}, ensure_ascii=False
            ).encode("utf-8"),
            headers={"content-type": "application/json"},
        )
        if opened.status_code != 200:
            raise AssertionError(
                f"explainer session start returned {opened.status_code}: {opened.text[:200]}"
            )
        session_id = opened.json().get("sessionId")
        if not isinstance(session_id, str) or not session_id:
            raise AssertionError("explainer session start returned no sessionId")
        preview_ms: float | None = None
        deadline = started + 120.0
        while time.perf_counter() < deadline:
            read = client.get(
                f"/api/artifacts/explainers/sessions/{session_id}/preview"
            )
            if read.status_code != 200:
                raise AssertionError(
                    f"preview read returned {read.status_code}: {read.text[:200]}"
                )
            body = read.json()
            if preview_ms is None and body.get("preview"):
                preview_ms = (time.perf_counter() - started) * 1000.0
            if body.get("state") != "running":
                if body["state"] != "completed":
                    raise AssertionError(
                        f"generation settled {body['state']}: {body.get('errorCode')}"
                    )
                break
            time.sleep(0.005)
        else:
            raise AssertionError("explainer generation did not settle before the deadline")
        if preview_ms is None:
            raise AssertionError("no first presentable block was offered")
        return {
            "previewMs": round(preview_ms, 4),
            "finishMs": round((time.perf_counter() - started) * 1000.0, 4),
        }

    return Step(
        "GET",
        f"/api/artifacts/explainers/sessions?studyThreadId={{threadId}}",
        measure=measure,
    )


def _first_question_step() -> Step:
    """One pack generation measured at two milestones: first question and pack.

    The pane's own two facts, read from the routes it polls: the preview route
    answering with a question the learner may read, and the session row reaching
    ``completed``. The difference between the two milestones is the whole point -
    it is how much earlier the first question is readable (#1231). Milestones are
    recorded in ms after this step started, like every other milestone.
    """
    def measure(client: Any, context: dict[str, Any]) -> dict[str, float]:
        started = time.perf_counter()
        base = f"/api/study-threads/{context['threadId']}/practice-pack/sessions"
        opened = client.post(
            base,
            content=json.dumps({}, ensure_ascii=False).encode("utf-8"),
            headers={"content-type": "application/json"},
        )
        if opened.status_code != 200:
            raise AssertionError(
                f"pack session start returned {opened.status_code}: {opened.text[:200]}"
            )
        session_id = opened.json().get("sessionId")
        if not isinstance(session_id, str) or not session_id:
            raise AssertionError("pack session start returned no sessionId")
        first_item_ms: float | None = None
        deadline = started + 120.0
        while time.perf_counter() < deadline:
            read = client.get(f"{base}/{session_id}/preview")
            if read.status_code != 200:
                raise AssertionError(
                    f"preview read returned {read.status_code}: {read.text[:200]}"
                )
            body = read.json()
            if first_item_ms is None and body.get("preview"):
                first_item_ms = (time.perf_counter() - started) * 1000.0
            if body.get("state") != "running":
                if body["state"] != "completed":
                    raise AssertionError(
                        f"generation settled {body['state']}: {body.get('errorCode')}"
                    )
                break
            time.sleep(0.005)
        else:
            raise AssertionError("pack generation did not settle before the deadline")
        if first_item_ms is None:
            raise AssertionError("no first question was offered")
        return {
            "firstItemMs": round(first_item_ms, 4),
            "finishMs": round((time.perf_counter() - started) * 1000.0, 4),
        }

    return Step(
        "GET",
        "/api/study-threads/{threadId}/practice-pack/sessions",
        measure=measure,
    )


def build_generate_explainer_path(
    client: Any,
    fixture: Fixture,
    runs: int,
    *,
    faults: Mapping[str, Mapping[int, int]] | None = None,
) -> dict[str, Any]:
    no_model_unit = fixture.next_unit()
    no_model_thread = fixture.open_thread(no_model_unit)

    no_model_spec = ScenarioSpec(
        name="no_model_miss",
        description=(
            "无缓存且无可用模型时点击「生成本节讲解」：POST /api/artifacts/explainers "
            "返回预期 MODEL_NOT_CONFIGURED，不写占位讲解。"
        ),
        cache_state="miss_no_cache",
        status="EXPECTED_UNAVAILABLE",
        measurement_kind="error_path",
        model_mode="no_provider",
        performance_claim=False,
        limitations=[
            COMMON_LIMITATION,
            "No provider configured: measures the expected MODEL_NOT_CONFIGURED fast-fail, not explanation generation performance.",
        ],
        expected_model_calls=0,
        expected_retries=0,
        expect_writes="zero",
        setup=lambda ctx: ctx.update(threadId=no_model_thread),
        steps_for_run=lambda run, ctx: [
            Step(
                "POST",
                "/api/artifacts/explainers",
                body={"studyThreadId": ctx["threadId"]},
                expected_status=(503,),
                validate=_validate_detail_code("MODEL_NOT_CONFIGURED"),
            )
        ],
    )

    cache_unit = fixture.next_unit()
    cache_thread = fixture.open_thread(cache_unit)
    seed_explainer(client, cache_thread)
    cache_spec = ScenarioSpec(
        name="cache_hit",
        description=(
            "已有本节讲解缓存时读取页面与重放生成请求：GET bundle + GET explainers + "
            "POST explainers（cache_hit），零模型调用、零写入。"
        ),
        cache_state="cache_hit",
        status="CACHE_HIT_MEASURED",
        measurement_kind="cache_read",
        model_mode="none",
        performance_claim=False,
        limitations=[
            COMMON_LIMITATION,
            "Cache row is seeded outside the timed window by an isolated fake-model call; this measures cache read/replay cost only, not model generation speed.",
        ],
        expected_model_calls=0,
        expected_retries=0,
        expect_writes="zero",
        setup=lambda ctx: ctx.update(threadId=cache_thread),
        steps_for_run=lambda run, ctx: [
            Step(
                "GET",
                f"/api/study-threads/{ctx['threadId']}",
                validate=_validate_bundle_explainer_ready,
            ),
            Step(
                "GET",
                _explainer_get_path,
                validate=_validate_status_value("cache_hit"),
            ),
            Step(
                "POST",
                "/api/artifacts/explainers",
                body={"studyThreadId": ctx["threadId"]},
                validate=_validate_status_value("cache_hit"),
            ),
        ],
    )

    generate_spec = ScenarioSpec(
        name="isolated_fake_model_generate",
        description=(
            "无缓存线程经隔离假模型完成一次本节讲解生成：初始 GET 404、POST 生成落盘、"
            "随后 GET bundle 看到 explainerState ready。"
        ),
        cache_state="miss_generated_isolated",
        status="ISOLATED_MEASURED",
        measurement_kind="isolated_fake_model",
        model_mode="isolated_fake",
        performance_claim=False,
        limitations=[
            COMMON_LIMITATION,
            "Deterministic isolated fake model at model_access.require_client; full backend path minus provider network and model latency; not real provider performance.",
        ],
        expected_model_calls=1,
        expected_retries=0,
        expect_writes="nonzero",
        setup=lambda ctx: ctx.update(
            threadId=fixture.open_thread(fixture.next_unit())
        ),
        steps_for_run=lambda run, ctx: [
            Step(
                "GET",
                _explainer_get_path,
                expected_status=(404,),
                validate=_validate_detail_code("RESOURCE_NOT_FOUND"),
            ),
            Step(
                "POST",
                "/api/artifacts/explainers",
                body={"studyThreadId": ctx["threadId"]},
                validate=_validate_status_value("generated"),
            ),
            Step(
                "GET",
                f"/api/study-threads/{ctx['threadId']}",
                validate=_validate_bundle_explainer_ready,
            ),
        ],
    )

    retry_spec = ScenarioSpec(
        name="isolated_fake_model_retry",
        description=(
            "隔离假模型首次返回无效结构触发既有一次重试，第二次成功落盘并刷新 bundle。"
        ),
        cache_state="miss_generated_isolated_retry",
        status="ISOLATED_MEASURED",
        measurement_kind="isolated_fake_model",
        model_mode="isolated_fake",
        performance_claim=False,
        limitations=[
            COMMON_LIMITATION,
            "Deterministic isolated fake model at model_access.require_client; retry path excludes real provider latency; not real provider performance.",
        ],
        expected_model_calls=2,
        expected_retries=1,
        expect_writes="nonzero",
        fake_retry=True,
        setup=lambda ctx: ctx.update(
            threadId=fixture.open_thread(fixture.next_unit())
        ),
        steps_for_run=lambda run, ctx: [
            Step(
                "POST",
                "/api/artifacts/explainers",
                body={"studyThreadId": ctx["threadId"]},
                validate=_validate_status_value("generated"),
            ),
            Step(
                "GET",
                f"/api/study-threads/{ctx['threadId']}",
                validate=_validate_bundle_explainer_ready,
            ),
        ],
    )

    preview_spec = ScenarioSpec(
        name="isolated_fake_model_first_preview",
        description=(
            "隔离假模型分片答复一次本节讲解生成：量 previewMs（发起到首个可展示块）"
            "与 finishMs（发起到完整落盘），两者同一请求同一预算。"
        ),
        cache_state="miss_generated_isolated_first_preview",
        status="ISOLATED_MEASURED",
        measurement_kind="isolated_fake_model",
        model_mode="isolated_fake",
        performance_claim=False,
        limitations=[
            COMMON_LIMITATION,
            "Isolated fake model streams the same reply shape with a fixed per-fragment "
            "delay; fragment cadence and first-block latency are synthetic, not a real "
            "provider's time-to-first-token.",
            "Measures 'first presentable block vs. complete reply' for one generation; "
            "it is not a provider benchmark and not a token-throughput measurement.",
        ],
        expected_model_calls=1,
        expected_retries=0,
        expect_writes="nonzero",
        fake_fragment_delay=0.01,
        setup=lambda ctx: ctx.update(
            threadId=fixture.open_thread(fixture.next_unit())
        ),
        steps_for_run=lambda run, ctx: [
            _first_preview_step(EXPLAINER_FRAGMENTS),
        ],
    )

    real_reason = (
        "Real provider calls are disallowed by the task, no provider is configured, "
        "and outbound HTTP is blocked by the benchmark network guard."
    )
    return {
        "title": "生成本节讲解",
        "entry": [
            "GET /api/artifacts/explainers",
            "POST /api/artifacts/explainers",
            "GET /api/study-threads/{thread_id}",
        ],
        "scenarios": {
            no_model_spec.name: run_scenario(
                client,
                no_model_spec,
                runs,
                simulate_failures=(faults or {}).get(no_model_spec.name),
            ),
            cache_spec.name: run_scenario(
                client,
                cache_spec,
                runs,
                simulate_failures=(faults or {}).get(cache_spec.name),
            ),
            generate_spec.name: run_scenario(
                client,
                generate_spec,
                runs,
                simulate_failures=(faults or {}).get(generate_spec.name),
            ),
            retry_spec.name: run_scenario(
                client,
                retry_spec,
                runs,
                simulate_failures=(faults or {}).get(retry_spec.name),
            ),
            preview_spec.name: run_scenario(
                client,
                preview_spec,
                runs,
                simulate_failures=(faults or {}).get(preview_spec.name),
            ),
            "real_provider": _not_run_scenario(
                "real_provider", "真实 Provider 生成本节讲解", real_reason
            ),
        },
        "realProvider": {"status": "NOT RUN", "reason": real_reason},
    }


def _validate_pack_applied(payload: Any, status_code: int) -> None:
    del status_code
    if not isinstance(payload, Mapping) or payload.get("status") != "applied":
        raise AssertionError("practice-pack generation did not return applied")
    pack = payload.get("pack")
    items = pack.get("items") if isinstance(pack, Mapping) else None
    if not isinstance(items, list) or not items or not items[0].get("itemId"):
        raise AssertionError("practice-pack response has no itemId")


def _validate_submit_correct(payload: Any, status_code: int) -> None:
    del status_code
    if not isinstance(payload, Mapping) or payload.get("status") != "applied":
        raise AssertionError("practice-pack submit did not return applied")
    if payload.get("result") != "correct":
        raise AssertionError(f"practice-pack submit result {payload.get('result')!r} != 'correct'")


def build_consolidation_path(
    client: Any,
    fixture: Fixture,
    runs: int,
    *,
    faults: Mapping[str, Mapping[int, int]] | None = None,
) -> dict[str, Any]:
    no_model_unit = fixture.next_unit()
    no_model_thread = fixture.open_thread(no_model_unit)
    no_model_spec = ScenarioSpec(
        name="no_model_miss",
        description=(
            "无题包且无可用模型时打开「巩固测试」并请求出题：GET bundle、GET practice-pack 返回 "
            "missing，POST practice-pack 返回预期 MODEL_NOT_CONFIGURED 且不落库。"
        ),
        cache_state="miss_no_cache",
        status="EXPECTED_UNAVAILABLE",
        measurement_kind="error_path",
        model_mode="no_provider",
        performance_claim=False,
        limitations=[
            COMMON_LIMITATION,
            "No provider configured: measures the expected MODEL_NOT_CONFIGURED fast-fail, not practice-pack generation performance.",
        ],
        expected_model_calls=0,
        expected_retries=0,
        expect_writes="zero",
        setup=lambda ctx: ctx.update(threadId=no_model_thread),
        steps_for_run=lambda run, ctx: [
            Step("GET", f"/api/study-threads/{ctx['threadId']}", validate=_validate_bundle()),
            Step(
                "GET",
                f"/api/study-threads/{ctx['threadId']}/practice-pack",
                validate=_validate_status_value("missing"),
            ),
            Step(
                "POST",
                f"/api/study-threads/{ctx['threadId']}/practice-pack",
                body={},
                expected_status=(503,),
                validate=_validate_detail_code("MODEL_NOT_CONFIGURED"),
            ),
        ],
    )

    cache_unit = fixture.next_unit()
    cache_thread = fixture.open_thread(cache_unit)
    seed_pack(client, cache_thread)
    cache_spec = ScenarioSpec(
        name="cache_hit",
        description=(
            "已有巩固题包时打开页面并重放出题：GET bundle、GET practice-pack（ready）、"
            "POST practice-pack（already_applied），零模型调用、零写入。"
        ),
        cache_state="cache_hit",
        status="CACHE_HIT_MEASURED",
        measurement_kind="cache_read",
        model_mode="none",
        performance_claim=False,
        limitations=[
            COMMON_LIMITATION,
            "Pack is seeded outside the timed window by an isolated fake-model call; this measures cache read/replay cost only, not practice-pack generation speed.",
        ],
        expected_model_calls=0,
        expected_retries=0,
        expect_writes="zero",
        setup=lambda ctx: ctx.update(threadId=cache_thread),
        steps_for_run=lambda run, ctx: [
            Step("GET", f"/api/study-threads/{ctx['threadId']}", validate=_validate_bundle()),
            Step(
                "GET",
                f"/api/study-threads/{ctx['threadId']}/practice-pack",
                validate=_validate_status_value("ready"),
            ),
            Step(
                "POST",
                f"/api/study-threads/{ctx['threadId']}/practice-pack",
                body={},
                validate=_validate_status_value("already_applied"),
            ),
        ],
    )

    def pack_steps(run: int, ctx: dict[str, Any]) -> list[Step]:
        thread_base = f"/api/study-threads/{ctx['threadId']}/practice-pack"
        return [
            Step("GET", f"/api/study-threads/{ctx['threadId']}", validate=_validate_bundle()),
            Step(
                "GET",
                thread_base,
                validate=_validate_status_value("missing"),
            ),
            Step(
                "POST",
                thread_base,
                body={},
                validate=_validate_pack_applied,
            ),
            Step(
                "POST",
                lambda c: (
                    f"/api/study-threads/{c['threadId']}/practice-pack/items/"
                    f"{c['steps'][2].payload['pack']['items'][0]['itemId']}/submit"
                ),
                body={
                    "idempotencyKey": f"submit-pack-{run}-{uuid.uuid4().hex}",
                    "selectedKeys": ["true"],
                },
                validate=_validate_submit_correct,
            ),
        ]

    generate_spec = ScenarioSpec(
        name="isolated_fake_model_generate_and_submit",
        description=(
            "无题包线程经隔离假模型生成巩固题包，再提交一道判断题：覆盖一次模型调用、"
            "出题落盘与正式作答持久化。"
        ),
        cache_state="miss_generated_isolated",
        status="ISOLATED_MEASURED",
        measurement_kind="isolated_fake_model",
        model_mode="isolated_fake",
        performance_claim=False,
        limitations=[
            COMMON_LIMITATION,
            "Deterministic isolated fake model at model_access.require_client/study_thread_coaching.require_client; excludes provider network and model latency; not real provider performance.",
        ],
        expected_model_calls=1,
        expected_retries=0,
        expect_writes="nonzero",
        setup=lambda ctx: ctx.update(
            threadId=fixture.open_thread(fixture.next_unit())
        ),
        steps_for_run=pack_steps,
    )

    retry_spec = ScenarioSpec(
        name="isolated_fake_model_retry",
        description=(
            "隔离假模型首次返回违反题型组合规则的题包触发既有一次反馈重试，第二次成功"
            "落盘并提交作答。"
        ),
        cache_state="miss_generated_isolated_retry",
        status="ISOLATED_MEASURED",
        measurement_kind="isolated_fake_model",
        model_mode="isolated_fake",
        performance_claim=False,
        limitations=[
            COMMON_LIMITATION,
            "Deterministic isolated fake model at model_access.require_client/study_thread_coaching.require_client; retry path excludes real provider latency; not real provider performance.",
        ],
        expected_model_calls=2,
        expected_retries=1,
        expect_writes="nonzero",
        fake_retry=True,
        setup=lambda ctx: ctx.update(
            threadId=fixture.open_thread(fixture.next_unit())
        ),
        steps_for_run=pack_steps,
    )

    preview_spec = ScenarioSpec(
        name="isolated_fake_model_first_question",
        description=(
            "隔离假模型分片答复一次巩固题包生成：量 firstItemMs（发起到首题可读）与"
            " finishMs（发起到整套题包落盘），同一请求同一预算。"
        ),
        cache_state="miss_generated_isolated_first_question",
        status="ISOLATED_MEASURED",
        measurement_kind="isolated_fake_model",
        model_mode="isolated_fake",
        performance_claim=False,
        limitations=[
            COMMON_LIMITATION,
            "Isolated fake model streams the same reply shape with a fixed per-fragment "
            "delay; fragment cadence and first-question latency are synthetic, not a real "
            "provider's time-to-first-token.",
            "Measures 'first admitted question vs. published pack' for one generation; it "
            "is not a provider benchmark and not a token-throughput measurement.",
        ],
        expected_model_calls=1,
        expected_retries=0,
        expect_writes="nonzero",
        fake_fragment_delay=0.01,
        setup=lambda ctx: ctx.update(
            threadId=fixture.open_thread(fixture.next_unit())
        ),
        steps_for_run=lambda run, ctx: [_first_question_step()],
    )

    real_reason = (
        "Real provider calls are disallowed by the task, no provider is configured, "
        "and outbound HTTP is blocked by the benchmark network guard."
    )
    return {
        "title": "巩固测试",
        "entry": [
            "GET /api/study-threads/{thread_id}",
            "GET /api/study-threads/{thread_id}/practice-pack",
            "POST /api/study-threads/{thread_id}/practice-pack",
            "POST /api/study-threads/{thread_id}/practice-pack/items/{item_id}/submit",
            "POST /api/study-threads/{thread_id}/practice-pack/sessions",
            "GET /api/study-threads/{thread_id}/practice-pack/sessions/{session_id}/preview",
        ],
        "scenarios": {
            no_model_spec.name: run_scenario(
                client,
                no_model_spec,
                runs,
                simulate_failures=(faults or {}).get(no_model_spec.name),
            ),
            cache_spec.name: run_scenario(
                client,
                cache_spec,
                runs,
                simulate_failures=(faults or {}).get(cache_spec.name),
            ),
            generate_spec.name: run_scenario(
                client,
                generate_spec,
                runs,
                simulate_failures=(faults or {}).get(generate_spec.name),
            ),
            retry_spec.name: run_scenario(
                client,
                retry_spec,
                runs,
                simulate_failures=(faults or {}).get(retry_spec.name),
            ),
            preview_spec.name: run_scenario(
                client,
                preview_spec,
                runs,
                simulate_failures=(faults or {}).get(preview_spec.name),
            ),
            "real_provider": _not_run_scenario(
                "real_provider", "真实 Provider 生成巩固题包", real_reason
            ),
        },
        "realProvider": {"status": "NOT RUN", "reason": real_reason},
    }


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--path", choices=(*PATHS, "all"), default="all")
    parser.add_argument("--runs", type=int, default=5)
    parser.add_argument("--workdir", required=True)
    parser.add_argument("--output", default="")
    parser.add_argument(
        "--simulate-failure",
        action="append",
        default=[],
        metavar="SCENARIO:RUN:STEP[:before|validate]",
        help=(
            "test-only fault injection: fail at the 1-based STEP of the 1-based "
            "RUN in SCENARIO; before raises before the step, validate fails "
            "response validation after the response (repeatable)"
        ),
    )
    return parser.parse_args(argv)


def _parse_simulated_failures(
    values: list[str], *, runs: int, selected_paths: list[str]
) -> dict[str, dict[int, tuple[int, str]]]:
    failures: dict[str, dict[int, tuple[int, str]]] = {}
    allowed_scenarios = {
        scenario
        for path_name in selected_paths
        for scenario in PATH_SCENARIOS[path_name]
    }
    for raw in values:
        parts = raw.split(":")
        if len(parts) not in (3, 4):
            raise SystemExit(
                "--simulate-failure must be "
                f"SCENARIO:RUN:STEP[:before|validate], got {raw!r}"
            )
        scenario, run_text, step_text = parts[:3]
        mode = parts[3] if len(parts) == 4 else "before"
        if mode not in ("before", "validate"):
            raise SystemExit(
                f"unknown --simulate-failure mode {mode!r}; expected before or validate"
            )
        if scenario not in KNOWN_SCENARIOS:
            raise SystemExit(f"unknown scenario in --simulate-failure: {scenario!r}")
        if scenario not in allowed_scenarios:
            raise SystemExit(
                f"scenario {scenario!r} is not run by selected path(s): "
                f"{', '.join(selected_paths)}"
            )
        try:
            run_number = int(run_text)
            step_number = int(step_text)
        except ValueError as exc:
            raise SystemExit(
                f"--simulate-failure must use integers, got {raw!r}"
            ) from exc
        if not 1 <= run_number <= runs:
            raise SystemExit(
                f"--simulate-failure run {run_number} is outside 1..{runs}"
            )
        if step_number < 1:
            raise SystemExit("--simulate-failure step must be >= 1")
        failures.setdefault(scenario, {})[run_number] = (step_number, mode)
    return failures


def main(argv: list[str]) -> int:
    args = parse_args(argv)
    if args.runs < 1:
        raise SystemExit("--runs must be >= 1")
    selected = list(PATHS) if args.path == "all" else [args.path]
    failures = _parse_simulated_failures(
        args.simulate_failure, runs=args.runs, selected_paths=selected
    )
    workdir = Path(args.workdir).resolve()
    if (workdir / "data").exists() and any((workdir / "data").iterdir()):
        raise SystemExit(
            f"{workdir / 'data'} is not empty; use a fresh --workdir for a clean baseline"
        )
    data_root = workdir / "data"
    workdir.mkdir(parents=True, exist_ok=True)
    data_root.mkdir(parents=True, exist_ok=True)
    os.environ["ZHIFAN_IPC_DATA_DIR"] = str(data_root)
    os.environ.pop("ZHIFAN_ALLOW_EMPTY_DATA", None)

    from fastapi.testclient import TestClient

    from app.main import app
    from app.storage import database

    if database.get_default_data_dir().resolve() != data_root.resolve():
        raise SystemExit(
            f"data root is {database.get_default_data_dir()}, expected {data_root}"
        )
    db_path = database.get_default_database_path()
    database.init_database(db_path)

    sections_needed = max(12, 6 * args.runs + 4)
    instrumentation = Instrumentation()
    instrumentation.install()
    try:
        client = TestClient(app, raise_server_exceptions=False)
        fixture = seed_fixture(client, workdir, sections_needed)
        builders = {
            "start-learning": build_start_learning_path,
            "generate-explainer": build_generate_explainer_path,
            "consolidation-test": build_consolidation_path,
        }
        paths: dict[str, Any] = {}
        for path_name in selected:
            paths[path_name] = builders[path_name](
                client, fixture, args.runs, faults=failures
            )
    finally:
        instrumentation.restore()

    limitations = [
        "真实 Provider 未调用（任务禁止付费 Provider 且网络守卫开启）；"
        "带模型的真实路径结果为 NOT RUN，不是产品性能。",
        "隔离 fake model 只覆盖本机后端请求编排、序列化、重试与正式持久化，"
        "不包含真实 Provider 网络/生成耗时。",
        "缓存命中只代表缓存读取/回放成本，不代表模型生成速度。",
        "网络守卫仅拦截同步 httpx.HTTPTransport（当前模型客户端路径），"
        "不拦截 asyncio/urllib/socket 等其它协议；未调用付费 Provider 同时依赖"
        "未配置 Provider 与隔离数据根，不能把该守卫当作全协议出站沙箱。",
        COMMON_LIMITATION,
    ]
    result = {
        "schemaVersion": 1,
        "issue": 1225,
        "generatedAt": utc_now(),
        "environment": environment(data_root, db_path, instrumentation.network_guarded),
        "settings": {
            "paths": selected,
            "runs": args.runs,
            "paidProviderCallsAllowed": False,
            "database": "isolated_workdir",
        },
        "guards": {
            "paidProvider": "disabled; no provider configured and fake seam only",
            "network": NETWORK_GUARD_SCOPE,
            "formalUserData": "untouched; private ZHIFAN_IPC_DATA_DIR under --workdir",
        },
        "paths": paths,
        "limitations": limitations,
    }
    payload = json.dumps(result, ensure_ascii=False, indent=2)
    output = Path(args.output).resolve() if args.output else workdir / "result.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(payload + "\n", encoding="utf-8")
    print(f"wrote {output}", file=sys.stderr)
    print(payload)
    failed_scenarios = [
        f"{path_name}.{scenario_name}"
        for path_name, path_entry in paths.items()
        for scenario_name, scenario in path_entry["scenarios"].items()
        if scenario.get("status") == "FAILED" or scenario.get("failedRuns", 0) > 0
    ]
    if failed_scenarios:
        print(
            "benchmark FAILED: " + ", ".join(failed_scenarios),
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
