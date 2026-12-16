"""L1 checks for the #835 desktop joint first-body / polling / layout measurement.

Controlled observation sequences cover same-request alignment, separated poll
duration and wait intervals, event-to-body paint, scroll displacement and
formula re-typesetting. No browser, desktop host or paid model is started.
"""
from __future__ import annotations

import copy
import importlib.util
import json
import shutil
import subprocess
from datetime import UTC, datetime
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SUPPORT_DIR = REPO_ROOT / "scripts" / "perf" / "desktop-first-body"
JOINT_BENCH = SUPPORT_DIR / "joint_bench.py"
JOINT_OBSERVER = SUPPORT_DIR / "joint_observer.js"
BASE_SAMPLE = SUPPORT_DIR / "sample.md"
MATH_SAMPLES = REPO_ROOT / "frontend" / "src" / "components" / "ui" / "math-rendering.samples.ts"


def load_module() -> object:
    spec = importlib.util.spec_from_file_location("desktop_joint_bench", JOINT_BENCH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def run_node(program: str) -> object:
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node is required to execute the joint observer")
    result = subprocess.run([node, "-e", program], capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def make_fixture() -> dict[str, object]:
    joint = load_module()
    bench = joint.bench
    sample = str(joint.load_joint_sample()["text"])
    base = 1_800_000_000_000.0
    prompt = bench.SESSION_PROMPT
    prompt_sha = joint.sha256_text(prompt)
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
            "char": "单",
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
    snapshots = [
        {
            "clock": "page-monotonic",
            "t": 10.0,
            "epochMs": base,
            "bodyChars": 0,
            "bodyTrimmedChars": 0,
            "scroll": {"scrollTop": 0.0, "scrollHeight": 100.0, "clientHeight": 50.0, "distanceFromBottom": 50.0},
            "math": [],
            "runState": "running",
        },
        {
            "clock": "page-monotonic",
            "t": 16.0,
            "epochMs": base + 6.0,
            "bodyChars": 20,
            "bodyTrimmedChars": 12,
            "scroll": {"scrollTop": 0.0, "scrollHeight": 120.0, "clientHeight": 50.0, "distanceFromBottom": 70.0},
            "math": [],
            "runState": "running",
        },
        {
            "clock": "page-monotonic",
            "t": 22.0,
            "epochMs": base + 12.0,
            "bodyChars": 60,
            "bodyTrimmedChars": 40,
            "scroll": {"scrollTop": 70.0, "scrollHeight": 120.0, "clientHeight": 50.0, "distanceFromBottom": 0.0},
            "math": [],
            "runState": "running",
        },
        {
            "clock": "page-monotonic",
            "t": 612.0,
            "epochMs": base + 602.0,
            "bodyChars": 200,
            "bodyTrimmedChars": 180,
            "scroll": {"scrollTop": 170.0, "scrollHeight": 220.0, "clientHeight": 50.0, "distanceFromBottom": 0.0},
            "math": [{"id": 1, "testId": "math-inline", "source": "x_n"}],
            "runState": "running",
        },
        {
            "clock": "page-monotonic",
            "t": 620.0,
            "epochMs": base + 610.0,
            "bodyChars": 300,
            "bodyTrimmedChars": 270,
            "scroll": {"scrollTop": 182.0, "scrollHeight": 232.0, "clientHeight": 50.0, "distanceFromBottom": 0.0},
            "math": [{"id": 1, "testId": "math-inline", "source": "x_n"}],
            "runState": "running",
        },
        {
            "clock": "page-monotonic",
            "t": 910.0,
            "epochMs": base + 900.0,
            "bodyChars": 380,
            "bodyTrimmedChars": 350,
            "scroll": {"scrollTop": 210.0, "scrollHeight": 260.0, "clientHeight": 50.0, "distanceFromBottom": 0.0},
            "math": [{"id": 2, "testId": "math-inline", "source": "x_n"}],
            "runState": "completed",
        },
    ]
    formula_events = [
        {"clock": "page-monotonic", "t": 300.0, "epochMs": base + 290.0, "kind": "added", "id": 10, "testId": "math-block", "source": "B", "retypeset": False, "flicker": False},
        {"clock": "page-monotonic", "t": 400.0, "epochMs": base + 390.0, "kind": "removed", "id": 10, "testId": "math-block", "source": "B"},
        {"clock": "page-monotonic", "t": 500.0, "epochMs": base + 490.0, "kind": "added", "id": 11, "testId": "math-block", "source": "B", "sourceAppearanceIndex": 2, "retypeset": True, "replacedId": 10, "gapMs": 100.0, "flicker": True},
        {"clock": "page-monotonic", "t": 600.0, "epochMs": base + 590.0, "kind": "added", "id": 1, "testId": "math-inline", "source": "A", "retypeset": False, "flicker": False},
        {"clock": "page-monotonic", "t": 620.0, "epochMs": base + 610.0, "kind": "height-changed", "id": 1, "testId": "math-inline", "source": "A", "fromHeight": 18.0, "toHeight": 22.0, "deltaHeight": 4.0},
        {"clock": "page-monotonic", "t": 880.0, "epochMs": base + 870.0, "kind": "removed", "id": 1, "testId": "math-inline", "source": "A"},
        {"clock": "page-monotonic", "t": 905.0, "epochMs": base + 895.0, "kind": "added", "id": 2, "testId": "math-inline", "source": "A", "sourceAppearanceIndex": 2, "retypeset": True, "replacedId": 1, "gapMs": 25.0, "flicker": True},
    ]
    scroll_events = [
        {"clock": "page-monotonic", "t": 22.0, "epochMs": base + 12.0, "scrollTop": 70.0, "scrollHeight": 120.0, "clientHeight": 50.0, "distanceFromBottom": 0.0},
        {"clock": "page-monotonic", "t": 612.0, "epochMs": base + 602.0, "scrollTop": 170.0, "scrollHeight": 220.0, "clientHeight": 50.0, "distanceFromBottom": 0.0},
        {"clock": "page-monotonic", "t": 620.0, "epochMs": base + 610.0, "scrollTop": 182.0, "scrollHeight": 232.0, "clientHeight": 50.0, "distanceFromBottom": 0.0},
        {"clock": "page-monotonic", "t": 910.0, "epochMs": base + 900.0, "scrollTop": 210.0, "scrollHeight": 260.0, "clientHeight": 50.0, "distanceFromBottom": 0.0},
    ]
    joint_trace = {
        "installedAt": {"clock": "page-monotonic", "t": 1.0, "epochMs": base - 9.0},
        "timeOriginMs": base,
        "armed": {
            "clock": "page-monotonic",
            "t": 5.0,
            "epochMs": base - 5.0,
            "requestId": "req-1",
            "promptSha256": prompt_sha,
            "promptLength": len(prompt),
        },
        "send": {"clock": "page-monotonic", "t": 10.0, "epochMs": base},
        "terminalFrame": {"clock": "page-monotonic", "t": 900.0, "epochMs": base + 900.0, "state": "completed", "text": "本轮回复已完成"},
        "baselineMathIds": [],
        "snapshots": snapshots,
        "droppedSnapshots": 0,
        "scrollEvents": scroll_events,
        "droppedScrollEvents": 0,
        "formulaEvents": formula_events,
        "formulaEventsDropped": 0,
        "formulaSourceAdds": {"A": 2, "B": 2},
        "location": "http://127.0.0.1:18835/",
        "userAgent": "node-test",
        "viewport": {"innerWidth": 1024, "innerHeight": 768, "devicePixelRatio": 1},
    }
    spec = bench.build_replay_spec(sample)
    proxy_rows = [
        {
            "dir": "host->worker",
            "monoMs": 1000.0,
            "epochMs": base + 10.0,
            "op": "call",
            "id": "c0",
            "method": "POST",
            "path": "/api/agent/runs",
            "inputSha256": prompt_sha,
            "inputChars": len(prompt),
            "bodySummary": {"jsonKeys": ["input"]},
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
    replay_rows = [
        {"mono": 900.025, "epoch": (base + 25.0) / 1000.0, "kind": "prompt", "sessionId": "replay-session"}
    ]
    spec_chunks = spec["chunks"]
    assert isinstance(spec_chunks, list)
    chunk0_epoch = base + 175.0
    first_body_epoch = base + 435.0
    for index in range(len(spec_chunks)):
        if index == 0:
            chunk_epoch = chunk0_epoch
        else:
            chunk_epoch = first_body_epoch + (index - 1) * 12.0
        replay_rows.append(
            {
                "mono": 900.2 + index * 0.012,
                "epoch": chunk_epoch / 1000.0,
                "kind": "chunk",
                "index": index,
                "delayMs": spec_chunks[index]["delayMs"],
                "chars": len(str(spec_chunks[index]["text"])),
            }
        )
    replay_rows.append(
        {
            "mono": 900.9,
            "epoch": (base + 700.0) / 1000.0,
            "kind": "turn-end",
            "chars": len(sample),
        }
    )
    screenshots = [
        {
            "kind": "burst",
            "index": 0,
            "path": "/tmp/placeholder.png",
            "started": {"monoMs": 1.0, "epochMs": base + 440.0},
            "ended": {"monoMs": 2.0, "epochMs": base + 450.0},
        }
    ]
    return {
        "trace": trace,
        "joint_trace": joint_trace,
        "proxy_rows": proxy_rows,
        "replay_rows": replay_rows,
        "spec": spec,
        "sample": sample,
        "prompt_sha256": prompt_sha,
        "request_id": "req-1",
        "base": base,
        "screenshots": screenshots,
    }


def analyze_fixture(fixture: dict[str, object]) -> dict[str, object]:
    joint = load_module()
    trace = fixture["trace"]
    proxy_rows = fixture["proxy_rows"]
    replay_rows = fixture["replay_rows"]
    base = float(fixture["base"])
    assert isinstance(trace, dict) and isinstance(proxy_rows, list) and isinstance(replay_rows, list)
    return joint.analyze_joint_run(
        group="cold",
        pair_index=1,
        run_index=0,
        trace=trace,
        joint_trace=fixture["joint_trace"],
        proxy_rows=proxy_rows,
        replay_rows=replay_rows,
        window_start_epoch_ms=base - 100.0,
        window_end_epoch_ms=base + 2000.0,
        sample=str(fixture["sample"]),
        spec=fixture["spec"],
        prompt_sha256=str(fixture["prompt_sha256"]),
        request_id=str(fixture["request_id"]),
        screenshots=fixture["screenshots"],
        diagnostics={"exists": True},
    )


def test_joint_sample_reuses_base_and_math_mixed_samples() -> None:
    joint = load_module()
    bundle = joint.load_joint_sample()
    base_sample = BASE_SAMPLE.read_text(encoding="utf-8")
    math_source = MATH_SAMPLES.read_text(encoding="utf-8")
    assert bundle["baseSample"] == base_sample
    assert "MATH_MIXED_SAMPLE" in math_source
    text = str(bundle["text"])
    assert text.startswith(base_sample.rstrip("\n") + "\n\n")
    assert str(bundle["mathMixed"]).startswith("## 配方与求根")
    assert "$12.50" in text and "\\frac{b}{2a}" in text
    assert bundle["sha256"] == joint.sha256_text(text)
    assert joint.bench.rendered_first_character(text) == "单"
    spec = joint.bench.build_replay_spec(text)
    chunks = spec["chunks"]
    assert chunks[0]["text"].strip() == ""
    assert "".join(item["text"] for item in chunks[1:]) == text


def test_joint_analysis_aligns_same_request_and_separates_stages() -> None:
    fixture = make_fixture()
    result = analyze_fixture(fixture)
    assert result["pass"] is True
    assert result["request"]["aligned"] is True
    assert result["request"]["runId"] == "run-1"
    assert result["request"]["replay"]["promptCount"] == 1
    assert result["request"]["replay"]["chunkCount"] == result["request"]["replay"]["expectedChunkCount"]
    assert result["request"]["replay"]["missingChunkIndexes"] == []
    stages = result["request"]["stagesWallClockMs"]
    assert stages["pageSendToProxyCreateCallMs"] == 10.0
    assert stages["proxyCreateCallToResultMs"] == 10.0
    assert stages["proxyCreateCallToResultMonoMs"] == 10.0
    assert stages["proxyCreateResultToReplayPromptMs"] == 5.0
    assert stages["replayPromptToFirstBodyChunkMs"] == 410.0
    assert stages["replayFirstBodyChunkToBackendEventMs"] == 65.0
    assert stages["backendEventToProxyDeliveryMs"] == 10.0
    assert stages["proxyDeliveryToPageDomMs"] == 90.0
    assert stages["pageDomToFrameTwoMs"] == 2.0
    assert result["sendToDomMs"] == 600.0
    assert result["eventToFrameTwoWallClockMs"] == 102.0


def test_polling_separates_call_durations_wait_intervals_and_cadence() -> None:
    joint = load_module()
    fixture = make_fixture()
    polling = joint.analyze_polling(fixture["proxy_rows"], "run-1")
    assert polling["eventPollCount"] == 2
    assert polling["pollCallDurationsMs"] == [20.0, 20.0]
    assert polling["pollWaitIntervalsMs"] == [480.0]
    assert polling["eventPollIntervalsMs"] == [500.0]
    assert polling["eventPollIntervalSummary"]["median"] == 500.0
    assert polling["pollCallDurationSummary"]["median"] == 20.0
    assert polling["pollWaitIntervalSummary"]["median"] == 480.0
    assert polling["missingClockRows"] == 0
    result = analyze_fixture(fixture)
    assert result["pollCallDurationMedianMs"] == 20.0
    assert result["pollWaitIntervalMedianMs"] == 480.0
    assert result["eventPollIntervalMedianMs"] == 500.0


def test_scroll_and_paint_analysis_report_displacement_and_sequence() -> None:
    joint = load_module()
    fixture = make_fixture()
    joint_trace = fixture["joint_trace"]
    assert isinstance(joint_trace, dict)
    scroll = joint.analyze_scroll(joint_trace["snapshots"], joint_trace["scrollEvents"])
    assert scroll["available"] is True
    assert scroll["readingCount"] == 6
    assert scroll["netDisplacementPx"] == 210.0
    assert scroll["totalVariationPx"] == 210.0
    assert scroll["maxJumpPx"] == 100.0
    assert scroll["jumpCount"] == 2
    assert scroll["directionReversals"] == 0
    assert scroll["scrollEventMaxJumpPx"] == 100.0
    assert scroll["distanceFromBottom"] == {"start": 50.0, "end": 0.0, "min": 0.0, "max": 70.0}
    paint = joint.analyze_paint(
        joint_trace["snapshots"], fixture["trace"]["send"], fixture["trace"]["first"], fixture["trace"]["terminal"]
    )
    assert paint["available"] is True
    assert paint["snapshotCount"] == 6
    assert paint["incrementalPaintChangeCount"] == 6
    sequence = paint["incrementalPaintSequence"]
    assert [item["bodyChars"] for item in sequence] == [0, 20, 60, 200, 300, 380]
    assert sequence[1]["tMsFromSend"] == 6.0
    assert paint["maxFrameGapMs"] == 590.0
    assert paint["snapshotsAfterTerminal"] == 1
    result = analyze_fixture(fixture)
    assert result["scroll"]["scrollJumpsNearFormulaEvents"] >= 1
    assert result["scroll"]["scrollJumpsNearTerminal"] == 0


def test_formula_analysis_separates_retypeset_flicker_and_terminal_phase() -> None:
    joint = load_module()
    fixture = make_fixture()
    joint_trace = fixture["joint_trace"]
    assert isinstance(joint_trace, dict)
    formula = joint.analyze_formula(joint_trace["formulaEvents"], joint_trace["snapshots"], 900.0)
    assert formula["available"] is True
    assert formula["addedCount"] == 4
    assert formula["removedCount"] == 2
    assert formula["uniqueSourceCount"] == 2
    assert formula["retypesetCount"] == 2
    assert formula["retypesetDuringStreamCount"] == 1
    assert formula["retypesetAtOrAfterTerminalCount"] == 1
    assert formula["flickerCount"] == 2
    assert formula["flickerDuringStreamCount"] == 1
    assert formula["flickerAtOrAfterTerminalCount"] == 1
    assert formula["heightChangeCount"] == 1
    assert formula["maxAbsHeightDeltaPx"] == 4.0
    assert formula["firstMathSnapshot"]["t"] == 612.0
    result = analyze_fixture(fixture)
    assert result["formulaRetypesetCount"] == 2
    assert result["formulaFlickerCount"] == 2
    assert result["formulaRetypesetDuringStreamCount"] == 1
    assert result["formulaRetypesetAtOrAfterTerminalCount"] == 1


def test_joint_rejects_misaligned_requests_and_missing_observations() -> None:
    fixture = make_fixture()
    bad_prompt = copy.deepcopy(fixture)
    bad_prompt["proxy_rows"][0]["inputSha256"] = "wrong"
    result = analyze_fixture(bad_prompt)
    assert result["pass"] is False
    assert result["request"]["aligned"] is False
    assert any("input digest" in item for item in result["failures"])

    bad_page = copy.deepcopy(fixture)
    bad_page["joint_trace"]["armed"]["requestId"] = "other"
    result = analyze_fixture(bad_page)
    assert result["pass"] is False
    assert any("request id" in item for item in result["failures"])

    missing_chunk = copy.deepcopy(fixture)
    missing_chunk["replay_rows"] = [
        row for row in missing_chunk["replay_rows"] if not (row.get("kind") == "chunk" and row.get("index") == 2)
    ]
    result = analyze_fixture(missing_chunk)
    assert result["pass"] is False
    assert any("replay chunks" in item or "missing chunk" in item for item in result["failures"])

    other_run = copy.deepcopy(fixture)
    other_run["proxy_rows"][1]["runId"] = "run-2"
    result = analyze_fixture(other_run)
    assert result["pass"] is False
    assert any("another run" in item or "runId" in item for item in result["failures"])

    no_scroll = copy.deepcopy(fixture)
    for snapshot in no_scroll["joint_trace"]["snapshots"]:
        snapshot["scroll"] = None
    no_scroll["joint_trace"]["scrollEvents"] = []
    result = analyze_fixture(no_scroll)
    assert result["pass"] is False
    assert any("scroll" in item for item in result["failures"])

    no_formula = copy.deepcopy(fixture)
    no_formula["joint_trace"]["formulaEvents"] = []
    for snapshot in no_formula["joint_trace"]["snapshots"]:
        snapshot["math"] = []
    result = analyze_fixture(no_formula)
    assert result["pass"] is False
    assert any("formula" in item for item in result["failures"])

    missing_proxy_clock = copy.deepcopy(fixture)
    del missing_proxy_clock["proxy_rows"][2]["monoMs"]
    result = analyze_fixture(missing_proxy_clock)
    assert result["pass"] is False
    assert any("monotonic clock" in item for item in result["failures"])


def test_joint_analysis_maps_evidence_screenshots_to_request_moments() -> None:
    fixture = make_fixture()
    result = analyze_fixture(fixture)
    shots = result["screenshots"]
    assert len(shots) == 1
    shot = shots[0]
    assert shot["sinceSendWallClockMs"] == 440.0
    assert shot["nearFormulaEventCount"] >= 1
    assert shot["nearestSnapshot"] is not None
    assert shot["nearestSnapshot"]["bodyChars"] == 200


def test_node_formula_ledger_records_retypeset_flicker_and_height_change() -> None:
    program = (
        "const api = require(" + json.dumps(str(JOINT_OBSERVER)) + ");\n"
        "const ledger = new api.FormulaLedger({heightThreshold: 0.5});\n"
        "const stamp = (t) => ({clock: 'page-monotonic', t, epochMs: 1000 + t});\n"
        "const e1 = ledger.update([{id: 1, testId: 'math-inline', source: 'x^2', height: 18}], stamp(0));\n"
        "const e2 = ledger.update([], stamp(10));\n"
        "const e3 = ledger.update([{id: 2, testId: 'math-inline', source: 'x^2', height: 18}], stamp(20));\n"
        "const e4 = ledger.update([{id: 2, testId: 'math-inline', source: 'x^2', height: 24}], stamp(30));\n"
        "const scroll = api.scrollReading({scrollTop: 10, scrollHeight: 100, clientHeight: 50});\n"
        "console.log(JSON.stringify({e1, e2, e3, e4, scroll, adds: Object.fromEntries(ledger.sourceAdds.entries())}));\n"
    )
    payload = run_node(program)
    assert isinstance(payload, dict)
    assert [item["kind"] for item in payload["e1"]] == ["added"]
    assert payload["e1"][0]["retypeset"] is False
    assert [item["kind"] for item in payload["e2"]] == ["removed"]
    added_again = [item for item in payload["e3"] if item["kind"] == "added"][0]
    assert added_again["retypeset"] is True
    assert added_again["flicker"] is True
    assert added_again["replacedId"] == 1
    assert added_again["gapMs"] == 10.0
    height_events = [item for item in payload["e4"] if item["kind"] == "height-changed"]
    assert len(height_events) == 1
    assert height_events[0]["deltaHeight"] == 6.0
    assert payload["adds"] == {"x^2": 2}
    assert payload["scroll"] == {
        "scrollTop": 10,
        "scrollHeight": 100,
        "clientHeight": 50,
        "distanceFromBottom": 40,
    }
