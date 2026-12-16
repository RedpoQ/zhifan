"""L1 checks for the desktop first-visible-body observer and sampling contract.

The detector is executed by Node against controlled observation sequences: tool
status, placeholders and whitespace must never become the first body character,
and intervals across different clock domains must stay uncomputed.
"""
from __future__ import annotations

import copy
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
OBSERVER = REPO_ROOT / "scripts" / "perf" / "desktop-first-body" / "observer.js"
BENCH = REPO_ROOT / "scripts" / "perf" / "desktop-first-body" / "bench.py"
SAMPLE = REPO_ROOT / "scripts" / "perf" / "desktop-first-body" / "sample.md"


def run_node(program: str) -> object:
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node is required to execute the desktop observer")
    result = subprocess.run([node, "-e", program], capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def load_bench() -> object:
    spec = importlib.util.spec_from_file_location("desktop_first_body_bench", BENCH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_tool_status_placeholder_and_whitespace_never_trigger_the_first_body_character() -> None:
    program = (
        "const api = require(" + json.dumps(str(OBSERVER)) + ");\n"
        "const detector = new api.FirstBodyDetector();\n"
        "const observations = [\n"
        "  {t: 0, source: 'status-only', bodyText: '', statusText: '正在准备回复…', toolText: null},\n"
        "  {t: 1, source: 'status-only', bodyText: '', statusText: '教练正在思考并回复…', toolText: 'document_list 读取资料'},\n"
        "  {t: 2, source: 'agent-reply', bodyText: '正在等待教练回复…', statusText: '教练正在思考并回复…', toolText: null},\n"
        "  {t: 3, source: 'agent-reply', bodyText: ' \\n\\t ', statusText: '教练正在思考并回复…', toolText: null},\n"
        "  {t: 4, source: 'status-only', bodyText: '', statusText: null, toolText: 'note_patch 等待确认'},\n"
        "  {t: 5, source: 'agent-reply', bodyText: '  \\n# 单调有界定理的读法', statusText: '教练正在思考并回复…', toolText: null},\n"
        "];\n"
        "const verdicts = observations.map((item) => detector.observe(item));\n"
        "const after = detector.observe({t: 6, source: 'agent-reply', bodyText: '# 单调有界定理的读法\\n更多', statusText: null, toolText: null});\n"
        "console.log(JSON.stringify({verdicts, after, first: detector.first, ignored: detector.ignored}));\n"
    )
    payload = run_node(program)
    assert isinstance(payload, dict)
    verdicts = payload["verdicts"]
    assert [item["triggered"] for item in verdicts] == [False, False, False, False, False, True]
    assert [item["kind"] for item in verdicts] == [
        "empty",
        "empty",
        "placeholder",
        "whitespace",
        "empty",
        "body",
    ]
    first = payload["first"]
    assert first["t"] == 5
    assert first["char"] == "#"
    assert first["source"] == "agent-reply"
    assert payload["after"]["triggered"] is False
    assert payload["after"]["existing"] is True
    ignored_kinds = {item["kind"] for item in payload["ignored"]}
    assert {"empty", "placeholder", "whitespace"} <= ignored_kinds
    tool_observations = [item for item in payload["ignored"] if item["toolText"]]
    assert any("note_patch" in item["toolText"] for item in tool_observations)
    assert any("document_list" in item["toolText"] for item in tool_observations)


def test_cross_clock_domains_are_not_subtracted() -> None:
    program = (
        "const api = require(" + json.dumps(str(OBSERVER)) + ");\n"
        "const same = api.comparableIntervalMs({clock: 'page-monotonic', t: 10.5}, {clock: 'page-monotonic', t: 18.25});\n"
        "const cross = api.comparableIntervalMs({clock: 'page-monotonic', t: 10.5}, {clock: 'worker-proxy-monotonic', t: 18.25});\n"
        "const missing = api.comparableIntervalMs({clock: 'page-monotonic', t: 10.5}, null);\n"
        "console.log(JSON.stringify({same, cross, missing}));\n"
    )
    payload = run_node(program)
    assert payload == {"same": 7.75, "cross": None, "missing": None}


def test_observer_selects_only_rendered_body_containers() -> None:
    source = OBSERVER.read_text(encoding="utf-8")
    for selector in (
        "[data-testid=agent-reply]",
        "[data-testid=agent-message-assistant]",
        "[data-testid=agent-run-state]",
        "[data-testid=agent-tool-actions]",
    ):
        assert selector in source
    assert "正在等待教练回复…" in source


def test_fixed_sample_contains_title_table_formula_and_code() -> None:
    sample = SAMPLE.read_text(encoding="utf-8")
    assert sample.startswith("# ")
    assert "| --- |" in sample
    assert "\\(" in sample and "\\[" in sample
    assert "```ts" in sample and "function converges" in sample
    bench = load_bench()
    assert bench.first_sample_character(sample) == "#"
    assert bench.rendered_first_character(sample) == "单"
    assert bench.rendered_first_character("\n# 标题\n\n正文") == "标"
    assert bench.rendered_first_character("普通段落") == "普"
    spec = bench.build_replay_spec(sample)
    chunks = spec["chunks"]
    assert chunks[0]["text"].strip() == ""
    assert "".join(item["text"] for item in chunks[1:]) == sample


def test_bench_clock_helpers_keep_local_and_wall_clock_intervals_separate() -> None:
    bench = load_bench()
    assert bench.comparable_interval_ms("page-monotonic", 10.0, "page-monotonic", 25.5) == 15.5
    assert bench.comparable_interval_ms("page-monotonic", 10.0, "worker-proxy-monotonic", 25.5) is None
    assert bench.comparable_interval_ms(None, 10.0, "page-monotonic", 25.5) is None
    assert bench.wall_clock_interval_ms(1000.0, 1042.5) == 42.5
    assert bench.wall_clock_interval_ms(None, 1042.5) is None


def test_wait_for_first_body_resolves_on_frame_two_and_marks_timeout_true() -> None:
    program = (
        "const api = require(" + json.dumps(str(OBSERVER)) + ");\n"
        "let now = 100;\n"
        "let replyText = '';\n"
        "let runStateValue = 'running';\n"
        "const raf = [];\n"
        "let submitHandler = null;\n"
        "let mutationCallback = null;\n"
        "globalThis.performance = {timeOrigin: 1000, now: () => now};\n"
        "globalThis.location = {href: 'http://localhost/'};\n"
        "globalThis.navigator = {userAgent: 'node-test'};\n"
        "globalThis.innerWidth = 800;\n"
        "globalThis.innerHeight = 600;\n"
        "globalThis.devicePixelRatio = 1;\n"
        "globalThis.getComputedStyle = () => ({display: 'block', visibility: 'visible', opacity: '1'});\n"
        "globalThis.requestAnimationFrame = (cb) => { raf.push(cb); return raf.length };\n"
        "globalThis.MutationObserver = class { constructor(cb) { mutationCallback = cb } observe() {} };\n"
        "const reply = () => replyText ? {isConnected: true, innerText: replyText, textContent: replyText,\n"
        "  closest: () => null, getAttribute: () => null, getClientRects: () => [{}]} : null;\n"
        "const runState = () => ({getAttribute: () => runStateValue, innerText: runStateValue, textContent: runStateValue});\n"
        "globalThis.document = {\n"
        "  addEventListener: (kind, cb) => { if (kind === 'submit') submitHandler = cb },\n"
        "  documentElement: {},\n"
        "  querySelector: (selector) => {\n"
        "    if (selector === '[data-testid=agent-reply]') return reply();\n"
        "    if (selector === '[data-testid=agent-run-state]') return runState();\n"
        "    return null;\n"
        "  },\n"
        "  querySelectorAll: () => [],\n"
        "};\n"
        "const flushFrames = () => { while (raf.length) { const cb = raf.shift(); now += 1; cb(); } };\n"
        "const flushOneFrame = () => { const cb = raf.shift(); if (cb) { now += 1; cb(); } };\n"
        "(async () => {\n"
        "  api.installBrowserObserver();\n"
        "  const obs = globalThis.__zhifanFirstBody;\n"
        "  obs.arm({prompt: 'hi'});\n"
        "  submitHandler();\n"
        "  await Promise.resolve();\n"
        "  replyText = '# 单调有界定理的读法';\n"
        "  mutationCallback();\n"
        "  const started = Date.now();\n"
        "  const pending = obs.waitForFirstBody(500);\n"
        "  flushOneFrame();\n"
        "  flushOneFrame();\n"
        "  const resolved = await pending;\n"
        "  const elapsed = Date.now() - started;\n"
        "  const immediate = await obs.waitForFirstBody(500);\n"
        "  obs.arm({prompt: 'hi'});\n"
        "  submitHandler();\n"
        "  await Promise.resolve();\n"
        "  mutationCallback();\n"
        "  const timedOut = await obs.waitForFirstBody(40);\n"
        "  flushFrames();\n"
        "  console.log(JSON.stringify({resolved, elapsed, immediate, timedOut}));\n"
        "})().catch((error) => { console.error(error); process.exit(1) });\n"
    )
    payload = run_node(program)
    assert isinstance(payload, dict)
    resolved = payload["resolved"]
    assert resolved["timedOut"] is False
    assert resolved["complete"] is True
    assert resolved["frameTwoKind"] == "page-raf-proxy-not-os-present"
    assert resolved["frameTwo"]["t"] > resolved["t"]
    assert payload["elapsed"] < 400
    assert payload["immediate"]["timedOut"] is False
    assert payload["timedOut"]["timedOut"] is True
    assert payload["timedOut"].get("complete") is not True


def make_analyze_fixture() -> dict[str, object]:
    bench = load_bench()
    sample = SAMPLE.read_text(encoding="utf-8")
    base = 1_800_000_000_000.0
    from datetime import UTC, datetime

    event_epoch = base + 500.0
    event_timestamp = datetime.fromtimestamp(event_epoch / 1000.0, tz=UTC).isoformat()
    event = {
        "seq": 1,
        "type": "text_delta",
        "timestamp": event_timestamp,
        "nonWhitespace": True,
        "text": bench.PREAMBLE + sample,
    }
    trace = {
        "send": {"clock": "page-monotonic", "t": 10.0, "epochMs": base},
        "first": {
            "clock": "page-monotonic",
            "t": 610.0,
            "epochMs": base + 600.0,
            "source": "agent-reply",
            "char": bench.rendered_first_character(sample),
            "trimmedLength": len(sample),
            "frameOne": {"clock": "page-monotonic", "t": 610.0, "epochMs": base + 600.0},
            "frameTwo": {"clock": "page-monotonic", "t": 612.0, "epochMs": base + 602.0},
            "frameTwoKind": "page-raf-proxy-not-os-present",
            "complete": True,
        },
        "terminal": {
            "clock": "page-monotonic",
            "t": 900.0,
            "epochMs": base + 900.0,
            "state": "completed",
            "text": "本轮回复已完成",
        },
        "trace": [],
        "ignored": [],
    }
    proxy_rows = [
        {
            "dir": "host->worker",
            "monoMs": 1000.0,
            "epochMs": base + 10.0,
            "op": "call",
            "id": "c0",
            "method": "POST",
            "path": "/api/agent/runs",
        },
        {
            "dir": "worker->host",
            "monoMs": 1010.0,
            "epochMs": base + 20.0,
            "op": "result",
            "id": "c0",
            "status": 200,
            "runId": "run-1",
        },
        {
            "dir": "host->worker",
            "monoMs": 1100.0,
            "epochMs": base + 100.0,
            "op": "call",
            "id": "c1",
            "method": "GET",
            "path": "/api/agent/runs/run-1/events",
        },
        {
            "dir": "worker->host",
            "monoMs": 1120.0,
            "epochMs": base + 510.0,
            "op": "result",
            "id": "c1",
            "status": 200,
            "events": [copy.deepcopy(event)],
            "eventCount": 1,
        },
        {
            "dir": "host->worker",
            "monoMs": 1600.0,
            "epochMs": base + 700.0,
            "op": "call",
            "id": "c2",
            "method": "GET",
            "path": "/api/agent/runs/run-1/events",
        },
        {
            "dir": "worker->host",
            "monoMs": 1620.0,
            "epochMs": base + 720.0,
            "op": "result",
            "id": "c2",
            "status": 200,
            "events": [copy.deepcopy(event)],
            "eventCount": 1,
        },
    ]
    return {"trace": trace, "proxy_rows": proxy_rows, "base": base}


def analyze_fixture(fixture: dict[str, object]) -> dict[str, object]:
    bench = load_bench()
    sample = SAMPLE.read_text(encoding="utf-8")
    trace = fixture["trace"]
    proxy_rows = fixture["proxy_rows"]
    base = float(fixture["base"])
    assert isinstance(trace, dict) and isinstance(proxy_rows, list)
    return bench.analyze_run(
        group="cold",
        pair_index=1,
        run_index=0,
        trace=trace,
        proxy_rows=proxy_rows,
        window_start_epoch_ms=base - 100.0,
        window_end_epoch_ms=base + 2000.0,
        sample=sample,
        diagnostics={"exists": True},
    )


def test_analyze_accepts_complete_clocked_observation_and_rejects_empty_text_events() -> None:
    fixture = make_analyze_fixture()
    results = analyze_fixture(fixture)
    assert results["pass"] is True
    assert results["sendToDomMs"] == 600.0
    assert results["sendToFrameTwoMs"] == 602.0
    assert results["eventToProxyResponseWallClockMs"] == 10.0
    assert results["eventToFrameTwoWallClockMs"] == 102.0
    assert results["pollIntervalMedianMs"] == 500.0
    assert results["presentationBoundary"]["frameTwo"] == "page-raf-proxy-not-os-present"

    empty = copy.deepcopy(fixture)
    for row in empty["proxy_rows"]:
        if row.get("id") in {"c1", "c2"} and row.get("op") == "result":
            row["events"] = []
    empty_result = analyze_fixture(empty)
    assert empty_result["pass"] is False
    assert any("text_delta" in item for item in empty_result["failures"])

    missing_text = copy.deepcopy(fixture)
    for row in missing_text["proxy_rows"]:
        if row.get("id") in {"c1", "c2"} and row.get("op") == "result":
            for item in row["events"]:
                item.pop("text", None)
    missing_text_result = analyze_fixture(missing_text)
    assert missing_text_result["pass"] is False
    assert any("text" in item for item in missing_text_result["failures"])


def test_analyze_rejects_missing_clocks_and_incomplete_frames() -> None:
    fixture = make_analyze_fixture()
    missing_send_clock = copy.deepcopy(fixture)
    del missing_send_clock["trace"]["send"]["clock"]
    send_result = analyze_fixture(missing_send_clock)
    assert send_result["pass"] is False
    assert send_result["sendToDomMs"] is None
    assert any("clock" in item or "unavailable" in item for item in send_result["failures"])

    missing_frame_clock = copy.deepcopy(fixture)
    del missing_frame_clock["trace"]["first"]["frameTwo"]["clock"]
    frame_result = analyze_fixture(missing_frame_clock)
    assert frame_result["pass"] is False
    assert frame_result["sendToFrameTwoMs"] is None
    assert any("frameTwo" in item for item in frame_result["failures"])

    missing_proxy_clock = copy.deepcopy(fixture)
    for row in missing_proxy_clock["proxy_rows"]:
        if row.get("id") == "c2" and row.get("op") == "call":
            del row["monoMs"]
    proxy_result = analyze_fixture(missing_proxy_clock)
    assert proxy_result["pass"] is False
    assert any("monotonic clock" in item or "poll intervals" in item for item in proxy_result["failures"])

    incomplete = copy.deepcopy(fixture)
    incomplete["trace"]["first"]["complete"] = False
    del incomplete["trace"]["first"]["frameTwo"]
    incomplete_result = analyze_fixture(incomplete)
    assert incomplete_result["pass"] is False
    assert any("incomplete" in item or "frameTwo" in item for item in incomplete_result["failures"])


def test_stage_process_identity_matches_only_exact_stage_marker_or_home(tmp_path: Path) -> None:
    bench = load_bench()
    stage = tmp_path / "stage"
    home = stage / "home"
    home.mkdir(parents=True)
    marker = "first-body:test:pair-1"
    proc = tmp_path / "proc"
    proc.mkdir()

    def make_pid(pid: int, entries: list[bytes]) -> None:
        directory = proc / str(pid)
        directory.mkdir()
        (directory / "environ").write_bytes(b"\0".join(entries) + b"\0")

    make_pid(101, [f"ZHIFAN_FIRST_BODY_STAGE={marker}".encode(), b"PATH=/bin"])
    make_pid(102, [f"HOME={home.as_posix()}".encode(), b"PATH=/bin"])
    make_pid(103, [b"HOME=/tmp/unrelated", b"PATH=/bin"])
    make_pid(104, [f"HOME={home.as_posix()}-other".encode()])
    make_pid(os.getpid(), [f"ZHIFAN_FIRST_BODY_STAGE={marker}".encode()])
    assert bench.stage_process_pids(stage, marker, proc_root=proc) == [101, 102]


def test_terminate_stage_processes_cleans_only_marked_processes(tmp_path: Path) -> None:
    bench = load_bench()
    stage = tmp_path / "stage"
    (stage / "home").mkdir(parents=True)
    marker = "first-body:test:pair-cleanup"
    unrelated_env = {**os.environ, "HOME": str(tmp_path / "unrelated-home")}
    unrelated_env.pop(bench.STAGE_MARKER_ENV, None)
    marked_env = {**os.environ, "HOME": str(stage / "home"), bench.STAGE_MARKER_ENV: marker}
    unrelated = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(30)"],
        env=unrelated_env,
        start_new_session=True,
    )
    marked = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(30)"],
        env=marked_env,
        start_new_session=True,
    )
    try:
        deadline = time.monotonic() + 2.0
        while marked.pid not in bench.stage_process_pids(stage, marker) and time.monotonic() < deadline:
            time.sleep(0.02)
        assert marked.pid in bench.stage_process_pids(stage, marker)
        assert unrelated.pid not in bench.stage_process_pids(stage, marker)
        cleanup = bench.terminate_stage_processes(
            stage, marker, grace_seconds=1.0, hard_kill_seconds=1.0
        )
        assert marked.pid in cleanup["initialPids"]
        assert cleanup["remainingPids"] == []
        marked.wait(timeout=2)
        assert marked.poll() is not None
        assert unrelated.poll() is None
    finally:
        for process in (marked, unrelated):
            if process.poll() is None:
                process.kill()
                process.wait(timeout=2)
