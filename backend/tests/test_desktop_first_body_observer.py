"""L1 checks for the desktop first-visible-body observer and sampling contract.

The detector is executed by Node against controlled observation sequences: tool
status, placeholders and whitespace must never become the first body character,
and intervals across different clock domains must stay uncomputed.
"""
from __future__ import annotations

import importlib.util
import json
import shutil
import subprocess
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
