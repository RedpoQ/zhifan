#!/usr/bin/env python3
"""Joint desktop measurement for issue #835.

Replays one mixed answer (the #827 fixed sample plus the #834 math mixed
sample) in a visible isolated Linux MyGo window and aligns the same request
across page, worker proxy and DSH replay clocks. It separates first-body wait,
poll call duration, poll wait interval, event-to-body paint, scroll
displacement and formula re-typesetting, and keeps raw per-run evidence.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import re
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
SUPPORT_DIR = REPO_ROOT / "scripts" / "perf" / "desktop-first-body"
BENCH_PATH = SUPPORT_DIR / "bench.py"
SAMPLE_PATH = SUPPORT_DIR / "sample.md"
MATH_SAMPLES_PATH = REPO_ROOT / "frontend" / "src" / "components" / "ui" / "math-rendering.samples.ts"
JOINT_OBSERVER_PATH = SUPPORT_DIR / "joint_observer.js"
DEFAULT_PORT = 18835
PAGE_CLOCK = "page-monotonic"
PROXY_CLOCK = "worker-proxy-monotonic"
SCROLL_JUMP_THRESHOLD_PX = 32.0
FORMULA_EVENT_WINDOW_MS = 100.0
SCREENSHOT_WINDOW_MS = 150.0


def _load_bench() -> Any:
    spec = importlib.util.spec_from_file_location("desktop_first_body_bench", BENCH_PATH)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load {BENCH_PATH}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


bench = _load_bench()


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _unescape_js_single(raw: str) -> str:
    out: list[str] = []
    index = 0
    mapping = {"n": "\n", "r": "\r", "t": "\t", "'": "'", '"': '"', "\\": "\\"}
    while index < len(raw):
        char = raw[index]
        if char != "\\" or index + 1 >= len(raw):
            out.append(char)
            index += 1
            continue
        nxt = raw[index + 1]
        if nxt in mapping:
            out.append(mapping[nxt])
            index += 2
            continue
        out.append(char)
        out.append(nxt)
        index += 2
    return "".join(out)


def extract_ts_string_array(source: str, name: str) -> str:
    pattern = re.compile(
        r"export\s+const\s+" + re.escape(name) + r"\s*=\s*\[(.*?)\]\.join\(['\"]\\n['\"]\)",
        re.S,
    )
    match = pattern.search(source)
    if match is None:
        raise RuntimeError(f"cannot extract {name} from {MATH_SAMPLES_PATH}")
    body = match.group(1)
    parts: list[str] = []
    for item in re.finditer(r"'((?:\\.|[^'\\])*)'", body):
        parts.append(_unescape_js_single(item.group(1)))
    if not parts:
        raise RuntimeError(f"{name} has no string items")
    return "\n".join(parts)


def load_joint_sample(
    sample_path: Path = SAMPLE_PATH,
    math_samples_path: Path = MATH_SAMPLES_PATH,
) -> dict[str, object]:
    base_sample = sample_path.read_text(encoding="utf-8")
    math_source = math_samples_path.read_text(encoding="utf-8")
    math_mixed = extract_ts_string_array(math_source, "MATH_MIXED_SAMPLE")
    joint = base_sample.rstrip("\n") + "\n\n" + math_mixed + "\n"
    return {
        "text": joint,
        "baseSample": base_sample,
        "mathMixed": math_mixed,
        "baseSampleSha256": sha256_text(base_sample),
        "mathMixedSha256": sha256_text(math_mixed),
        "sha256": sha256_text(joint),
    }


def now_stamps() -> dict[str, float]:
    return {"monoMs": time.monotonic() * 1000.0, "epochMs": time.time() * 1000.0}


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


def row_epoch_ms(row: object) -> float | None:
    if not isinstance(row, dict):
        return None
    value = row.get("epochMs")
    if isinstance(value, (int, float)):
        return float(value)
    value = row.get("epoch")
    if isinstance(value, (int, float)):
        number = float(value)
        return number * 1000.0 if number < 1e11 else number
    return None


def summarize_numbers(values: list[float]) -> dict[str, object]:
    rounded = [round(float(value), 3) for value in values]
    if not rounded:
        return {"count": 0, "min": None, "median": None, "max": None, "values": []}
    return {
        "count": len(rounded),
        "min": round(min(rounded), 3),
        "median": round(statistics.median(rounded), 3),
        "max": round(max(rounded), 3),
        "values": rounded,
    }


def median_or_none(values: list[float]) -> float | None:
    return round(statistics.median(values), 3) if values else None


def parse_replay_rows(
    rows: list[dict[str, Any]],
    window_start_epoch_ms: float,
    window_end_epoch_ms: float,
    spec: dict[str, object],
) -> dict[str, object]:
    in_window: list[dict[str, Any]] = []
    for row in rows:
        epoch = row_epoch_ms(row)
        if epoch is None:
            continue
        if epoch < window_start_epoch_ms - 50 or epoch > window_end_epoch_ms + 50:
            continue
        in_window.append({**row, "epochMs": epoch})
    in_window.sort(key=lambda item: float(item["epochMs"]))
    prompts = [row for row in in_window if row.get("kind") == "prompt"]
    chunks = [row for row in in_window if row.get("kind") == "chunk"]
    turn_ends = [row for row in in_window if row.get("kind") == "turn-end"]
    spec_chunks = spec.get("chunks") if isinstance(spec.get("chunks"), list) else []
    first_body_index = None
    for index, item in enumerate(spec_chunks):
        if isinstance(item, dict) and str(item.get("text", "")).strip() != "":
            first_body_index = index
            break
    chunk_indexes = {
        int(row["index"]) for row in chunks if isinstance(row.get("index"), int)
    }
    expected_indexes = set(range(len(spec_chunks)))
    first_body_chunk = None
    if first_body_index is not None:
        for row in chunks:
            if row.get("index") == first_body_index:
                first_body_chunk = row
                break
    return {
        "rowCount": len(in_window),
        "promptCount": len(prompts),
        "promptRows": prompts,
        "chunkCount": len(chunks),
        "expectedChunkCount": len(spec_chunks),
        "chunkRows": chunks,
        "missingChunkIndexes": sorted(expected_indexes - chunk_indexes),
        "firstBodyChunkIndex": first_body_index,
        "firstBodyChunkRow": first_body_chunk,
        "turnEndCount": len(turn_ends),
        "promptEpochMs": row_epoch_ms(prompts[0]) if len(prompts) == 1 else None,
        "firstBodyChunkEpochMs": row_epoch_ms(first_body_chunk),
        "turnEndEpochMs": row_epoch_ms(turn_ends[0]) if len(turn_ends) == 1 else None,
    }


def analyze_polling(proxy_rows: list[dict[str, Any]], run_id: str | None) -> dict[str, object]:
    calls: dict[str, dict[str, Any]] = {}
    results: dict[str, dict[str, Any]] = {}
    ordered_calls: list[dict[str, Any]] = []
    for row in proxy_rows:
        direction = row.get("dir")
        op = row.get("op")
        call_id = row.get("id")
        if direction == "host->worker" and op == "call" and isinstance(call_id, str):
            calls[call_id] = row
            ordered_calls.append(row)
        elif direction == "worker->host" and op in {"result", "error"} and isinstance(call_id, str):
            results[call_id] = row
    event_path = f"/api/agent/runs/{run_id}/events" if run_id else None
    run_path = f"/api/agent/runs/{run_id}" if run_id else None
    poll_entries: list[dict[str, Any]] = []
    run_entries: list[dict[str, Any]] = []
    for call in sorted(
        ordered_calls,
        key=lambda item: float(item["monoMs"]) if isinstance(item.get("monoMs"), (int, float)) else 0.0,
    ):
        result = results.get(str(call.get("id")))
        if result is None:
            continue
        entry = {"call": call, "result": result}
        if event_path and call.get("method") == "GET" and call.get("path") == event_path:
            poll_entries.append(entry)
        elif run_path and call.get("method") == "GET" and call.get("path") == run_path:
            run_entries.append(entry)
    missing_clock_rows = 0
    for entry in poll_entries + run_entries:
        for side in ("call", "result"):
            if not isinstance(entry[side].get("monoMs"), (int, float)):
                missing_clock_rows += 1
    call_intervals: list[float] = []
    for left, right in zip(poll_entries, poll_entries[1:]):
        value = bench.comparable_interval_ms(
            PROXY_CLOCK,
            left["call"].get("monoMs"),
            PROXY_CLOCK,
            right["call"].get("monoMs"),
        )
        if value is not None:
            call_intervals.append(value)
    durations: list[float] = []
    for entry in poll_entries:
        value = bench.comparable_interval_ms(
            PROXY_CLOCK,
            entry["call"].get("monoMs"),
            PROXY_CLOCK,
            entry["result"].get("monoMs"),
        )
        if value is not None:
            durations.append(value)
    wait_intervals: list[float] = []
    for left, right in zip(poll_entries, poll_entries[1:]):
        value = bench.comparable_interval_ms(
            PROXY_CLOCK,
            left["result"].get("monoMs"),
            PROXY_CLOCK,
            right["call"].get("monoMs"),
        )
        if value is not None:
            wait_intervals.append(value)
    run_durations: list[float] = []
    for entry in run_entries:
        value = bench.comparable_interval_ms(
            PROXY_CLOCK,
            entry["call"].get("monoMs"),
            PROXY_CLOCK,
            entry["result"].get("monoMs"),
        )
        if value is not None:
            run_durations.append(value)
    return {
        "eventPollCount": len(poll_entries),
        "runPollCount": len(run_entries),
        "eventPollIntervalsMs": call_intervals,
        "pollCallDurationsMs": durations,
        "pollWaitIntervalsMs": wait_intervals,
        "runPollDurationsMs": run_durations,
        "eventPollIntervalSummary": summarize_numbers(call_intervals),
        "pollCallDurationSummary": summarize_numbers(durations),
        "pollWaitIntervalSummary": summarize_numbers(wait_intervals),
        "runPollDurationSummary": summarize_numbers(run_durations),
        "missingClockRows": missing_clock_rows,
    }


def analyze_scroll(
    snapshots: list[dict[str, Any]] | None,
    scroll_events: list[dict[str, Any]] | None,
) -> dict[str, object]:
    readings: list[dict[str, Any]] = []
    for snapshot in snapshots or []:
        if not isinstance(snapshot, dict):
            continue
        scroll = snapshot.get("scroll")
        if not isinstance(scroll, dict):
            continue
        scroll_top = scroll.get("scrollTop")
        scroll_height = scroll.get("scrollHeight")
        client_height = scroll.get("clientHeight")
        if not all(isinstance(value, (int, float)) for value in (scroll_top, scroll_height, client_height)):
            continue
        readings.append(
            {
                "t": snapshot.get("t"),
                "epochMs": snapshot.get("epochMs"),
                "scrollTop": float(scroll_top),
                "scrollHeight": float(scroll_height),
                "clientHeight": float(client_height),
                "distanceFromBottom": float(scroll.get("distanceFromBottom", 0.0)),
            }
        )
    if not readings:
        return {
            "available": False,
            "reason": "no scroll container readings in snapshots",
            "scrollJumpEvents": [],
            "deltasPx": [],
        }
    deltas: list[dict[str, object]] = []
    for left, right in zip(readings, readings[1:]):
        delta = round(right["scrollTop"] - left["scrollTop"], 3)
        deltas.append(
            {
                "t": right.get("t"),
                "epochMs": right.get("epochMs"),
                "from": round(left["scrollTop"], 3),
                "to": round(right["scrollTop"], 3),
                "delta": delta,
                "absDelta": round(abs(delta), 3),
                "scrollHeightDelta": round(right["scrollHeight"] - left["scrollHeight"], 3),
            }
        )
    abs_deltas = [float(item["absDelta"]) for item in deltas]
    jump_events = [item for item in deltas if float(item["absDelta"]) >= SCROLL_JUMP_THRESHOLD_PX]
    direction_reversals = 0
    previous_sign = 0
    for item in deltas:
        delta = float(item["delta"])
        if delta == 0:
            continue
        sign = 1 if delta > 0 else -1
        if previous_sign != 0 and sign != previous_sign:
            direction_reversals += 1
        previous_sign = sign
    height_growth = [
        round(right["scrollHeight"] - left["scrollHeight"], 3)
        for left, right in zip(readings, readings[1:])
    ]
    event_readings: list[dict[str, Any]] = []
    for event in scroll_events or []:
        if not isinstance(event, dict):
            continue
        scroll_top = event.get("scrollTop")
        if not isinstance(scroll_top, (int, float)):
            continue
        event_readings.append(
            {
                "t": event.get("t"),
                "epochMs": event.get("epochMs"),
                "scrollTop": float(scroll_top),
                "scrollHeight": float(event.get("scrollHeight", 0.0)),
                "distanceFromBottom": float(event.get("distanceFromBottom", 0.0)),
            }
        )
    event_deltas = [
        round(right["scrollTop"] - left["scrollTop"], 3)
        for left, right in zip(event_readings, event_readings[1:])
    ]
    event_abs = [abs(value) for value in event_deltas]
    distances = [item["distanceFromBottom"] for item in readings]
    return {
        "available": True,
        "readingCount": len(readings),
        "scrollStartPx": round(readings[0]["scrollTop"], 3),
        "scrollEndPx": round(readings[-1]["scrollTop"], 3),
        "netDisplacementPx": round(readings[-1]["scrollTop"] - readings[0]["scrollTop"], 3),
        "totalVariationPx": round(sum(abs_deltas), 3),
        "maxJumpPx": round(max(abs_deltas) if abs_deltas else 0.0, 3),
        "jumpThresholdPx": SCROLL_JUMP_THRESHOLD_PX,
        "jumpCount": len(jump_events),
        "scrollJumpEvents": jump_events,
        "deltasPx": deltas,
        "directionReversals": direction_reversals,
        "maxScrollHeightGrowthPx": round(max(height_growth) if height_growth else 0.0, 3),
        "distanceFromBottom": {
            "start": distances[0],
            "end": distances[-1],
            "min": min(distances),
            "max": max(distances),
        },
        "scrollEventReadingCount": len(event_readings),
        "scrollEventDeltasPx": event_deltas,
        "scrollEventMaxJumpPx": round(max(event_abs) if event_abs else 0.0, 3),
        "scrollEventTotalVariationPx": round(sum(event_abs), 3),
    }


def analyze_formula(
    formula_events: list[dict[str, Any]] | None,
    snapshots: list[dict[str, Any]] | None,
    terminal_t: float | None,
) -> dict[str, object]:
    events: list[dict[str, Any]] = []
    for event in formula_events or []:
        if isinstance(event, dict):
            events.append(event)
    events.sort(
        key=lambda item: float(item["t"])
        if isinstance(item.get("t"), (int, float))
        else float("inf")
    )

    def phase_of(event: dict[str, Any]) -> str:
        t = event.get("t")
        if terminal_t is not None and isinstance(t, (int, float)) and float(t) >= float(terminal_t):
            return "at-or-after-terminal"
        if isinstance(t, (int, float)):
            return "during-stream"
        return "unknown"

    counts: dict[str, int] = {}
    unique_sources: list[str] = []
    unique_seen: set[str] = set()
    source_adds: dict[str, int] = {}
    removed_sources: set[str] = set()
    retypeset_events: list[dict[str, object]] = []
    flicker_events: list[dict[str, object]] = []
    height_events: list[dict[str, object]] = []
    removed_before_terminal: list[dict[str, object]] = []
    source_changed_count = 0
    for event in events:
        kind = str(event.get("kind"))
        counts[kind] = counts.get(kind, 0) + 1
        source = str(event.get("source", ""))
        phase = phase_of(event)
        if kind == "added":
            if source and source not in unique_seen:
                unique_seen.add(source)
                unique_sources.append(source)
            adds = source_adds.get(source, 0) + 1
            source_adds[source] = adds
            entry = {
                "source": source,
                "id": event.get("id"),
                "testId": event.get("testId"),
                "t": event.get("t"),
                "epochMs": event.get("epochMs"),
                "phase": phase,
                "sourceAppearanceIndex": adds,
            }
            prior_removed = event.get("replacedId") is not None or source in removed_sources
            if adds > 1:
                entry["gapMs"] = event.get("gapMs")
                entry["replacedId"] = event.get("replacedId")
                entry["flicker"] = bool(prior_removed or event.get("flicker"))
                retypeset_events.append(entry)
            if prior_removed:
                entry["flicker"] = True
                flicker_events.append(entry)
            if source in removed_sources:
                removed_sources.discard(source)
        elif kind == "removed":
            removed_sources.add(source)
            entry = {
                "source": source,
                "id": event.get("id"),
                "testId": event.get("testId"),
                "t": event.get("t"),
                "epochMs": event.get("epochMs"),
                "phase": phase,
            }
            if phase == "during-stream":
                removed_before_terminal.append(entry)
        elif kind == "height-changed":
            entry = {
                "source": source,
                "id": event.get("id"),
                "t": event.get("t"),
                "epochMs": event.get("epochMs"),
                "phase": phase,
                "fromHeight": event.get("fromHeight"),
                "toHeight": event.get("toHeight"),
                "deltaHeight": event.get("deltaHeight"),
            }
            height_events.append(entry)
        elif kind == "source-changed":
            source_changed_count += 1
    snapshot_math_frames = 0
    first_math_snapshot = None
    max_math_nodes = 0
    snapshot_sources: set[str] = set()
    for snapshot in snapshots or []:
        if not isinstance(snapshot, dict):
            continue
        math = snapshot.get("math")
        if not isinstance(math, list) or not math:
            continue
        snapshot_math_frames += 1
        if first_math_snapshot is None:
            first_math_snapshot = {
                "t": snapshot.get("t"),
                "epochMs": snapshot.get("epochMs"),
                "mathCount": len(math),
            }
        max_math_nodes = max(max_math_nodes, len(math))
        for node in math:
            if isinstance(node, dict) and isinstance(node.get("source"), str):
                snapshot_sources.add(node["source"])
    flicker_during = sum(1 for item in flicker_events if item.get("phase") == "during-stream")
    flicker_terminal = sum(1 for item in flicker_events if item.get("phase") == "at-or-after-terminal")
    retypeset_during = sum(1 for item in retypeset_events if item.get("phase") == "during-stream")
    retypeset_terminal = sum(
        1 for item in retypeset_events if item.get("phase") == "at-or-after-terminal"
    )
    height_abs = [
        abs(float(item["deltaHeight"]))
        for item in height_events
        if isinstance(item.get("deltaHeight"), (int, float))
    ]
    return {
        "available": bool(events or snapshot_math_frames > 0),
        "eventCountsByKind": counts,
        "eventCount": len(events),
        "addedCount": counts.get("added", 0),
        "removedCount": counts.get("removed", 0),
        "uniqueSourceCount": len(unique_sources),
        "uniqueSources": unique_sources,
        "sourceAdds": source_adds,
        "retypesetCount": len(retypeset_events),
        "retypesetDuringStreamCount": retypeset_during,
        "retypesetAtOrAfterTerminalCount": retypeset_terminal,
        "retypesetEvents": retypeset_events,
        "flickerCount": len(flicker_events),
        "flickerDuringStreamCount": flicker_during,
        "flickerAtOrAfterTerminalCount": flicker_terminal,
        "flickerEvents": flicker_events,
        "removedDuringStreamEvents": removed_before_terminal,
        "heightChangeCount": len(height_events),
        "heightChangeEvents": height_events,
        "maxAbsHeightDeltaPx": round(max(height_abs) if height_abs else 0.0, 3),
        "sourceChangedCount": source_changed_count,
        "snapshotMathFrameCount": snapshot_math_frames,
        "snapshotMathSourceCount": len(snapshot_sources),
        "maxMathNodesInSnapshot": max_math_nodes,
        "firstMathSnapshot": first_math_snapshot,
    }


def analyze_paint(
    snapshots: list[dict[str, Any]] | None,
    send: dict[str, Any] | None,
    first: dict[str, Any] | None,
    terminal: dict[str, Any] | None,
) -> dict[str, object]:
    ordered: list[dict[str, Any]] = []
    for snapshot in snapshots or []:
        if isinstance(snapshot, dict) and isinstance(snapshot.get("t"), (int, float)):
            ordered.append(snapshot)
    ordered.sort(key=lambda item: float(item["t"]))
    if not ordered:
        return {
            "available": False,
            "reason": "no joint paint snapshots",
            "incrementalPaintSequence": [],
        }
    send_t = send.get("t") if isinstance(send, dict) else None
    first_t = first.get("t") if isinstance(first, dict) else None
    frame_intervals: list[float] = []
    changed_sequence: list[dict[str, object]] = []
    previous_signature: tuple[object, ...] | None = None
    previous_body_chars = 0
    for snapshot in ordered:
        scroll = snapshot.get("scroll") if isinstance(snapshot.get("scroll"), dict) else {}
        math = snapshot.get("math") if isinstance(snapshot.get("math"), list) else []
        math_ids = ",".join(
            str(node.get("id")) for node in math if isinstance(node, dict)
        )
        signature = (
            snapshot.get("bodyChars"),
            snapshot.get("bodyTrimmedChars"),
            scroll.get("scrollTop") if isinstance(scroll, dict) else None,
            scroll.get("scrollHeight") if isinstance(scroll, dict) else None,
            math_ids,
            snapshot.get("runState"),
        )
        changed = signature != previous_signature
        if changed:
            body_chars = int(snapshot.get("bodyChars", 0) or 0)
            t_value = float(snapshot["t"])
            since_send = (
                bench.comparable_interval_ms(PAGE_CLOCK, send_t, PAGE_CLOCK, t_value)
                if isinstance(send_t, (int, float))
                else None
            )
            changed_sequence.append(
                {
                    "t": snapshot.get("t"),
                    "epochMs": snapshot.get("epochMs"),
                    "tMsFromSend": since_send,
                    "bodyChars": body_chars,
                    "bodyTrimmedChars": int(snapshot.get("bodyTrimmedChars", 0) or 0),
                    "deltaBodyChars": body_chars - previous_body_chars,
                    "scrollTop": scroll.get("scrollTop") if isinstance(scroll, dict) else None,
                    "scrollHeight": scroll.get("scrollHeight") if isinstance(scroll, dict) else None,
                    "distanceFromBottom": scroll.get("distanceFromBottom") if isinstance(scroll, dict) else None,
                    "mathCount": len(math),
                    "runState": snapshot.get("runState"),
                }
            )
            previous_body_chars = body_chars
            previous_signature = signature
    for left, right in zip(ordered, ordered[1:]):
        value = bench.comparable_interval_ms(PAGE_CLOCK, left.get("t"), PAGE_CLOCK, right.get("t"))
        if value is not None:
            frame_intervals.append(value)
    nearest_first = None
    if first_t is not None and ordered:
        nearest = min(ordered, key=lambda item: abs(float(item["t"]) - float(first_t)))
        nearest_first = {
            "t": nearest.get("t"),
            "tMsFromSend": bench.comparable_interval_ms(
                PAGE_CLOCK, send_t, PAGE_CLOCK, nearest.get("t")
            )
            if isinstance(send_t, (int, float))
            else None,
            "tMsFromFirstBody": bench.comparable_interval_ms(
                PAGE_CLOCK, first_t, PAGE_CLOCK, nearest.get("t")
            ),
            "bodyChars": nearest.get("bodyChars"),
            "bodyTrimmedChars": nearest.get("bodyTrimmedChars"),
            "mathCount": len(nearest.get("math") or []),
        }
    terminal_t = terminal.get("t") if isinstance(terminal, dict) else None
    return {
        "available": True,
        "snapshotCount": len(ordered),
        "firstSnapshotT": ordered[0].get("t"),
        "lastSnapshotT": ordered[-1].get("t"),
        "firstSnapshotMsFromSend": bench.comparable_interval_ms(
            PAGE_CLOCK, send_t, PAGE_CLOCK, ordered[0].get("t")
        )
        if isinstance(send_t, (int, float))
        else None,
        "lastSnapshotMsFromSend": bench.comparable_interval_ms(
            PAGE_CLOCK, send_t, PAGE_CLOCK, ordered[-1].get("t")
        )
        if isinstance(send_t, (int, float))
        else None,
        "frameIntervalSummary": summarize_numbers(frame_intervals),
        "maxFrameGapMs": round(max(frame_intervals) if frame_intervals else 0.0, 3),
        "incrementalPaintChangeCount": len(changed_sequence),
        "bodyGrowthStepCount": sum(
            1 for item in changed_sequence if int(item.get("deltaBodyChars", 0)) > 0
        ),
        "incrementalPaintSequence": changed_sequence,
        "nearestSnapshotToFirstBody": nearest_first,
        "snapshotsAfterTerminal": sum(
            1
            for snapshot in ordered
            if terminal_t is not None
            and isinstance(snapshot.get("t"), (int, float))
            and float(snapshot["t"]) >= float(terminal_t)
        ),
    }


def analyze_request_alignment(
    *,
    trace: dict[str, Any],
    joint_trace: dict[str, Any],
    proxy_rows: list[dict[str, Any]],
    replay_rows: list[dict[str, Any]],
    base_proxy: dict[str, Any],
    window_start_epoch_ms: float,
    window_end_epoch_ms: float,
    prompt_sha256: str,
    request_id: str,
    spec: dict[str, object],
) -> dict[str, object]:
    failures: list[str] = []
    armed = joint_trace.get("armed") if isinstance(joint_trace.get("armed"), dict) else {}
    page_prompt_sha = armed.get("promptSha256")
    page_request_id = armed.get("requestId")
    if page_prompt_sha != prompt_sha256:
        failures.append(
            f"request alignment: page prompt digest {page_prompt_sha!r} != expected {prompt_sha256!r}"
        )
    if page_request_id != request_id:
        failures.append(
            f"request alignment: page request id {page_request_id!r} != expected {request_id!r}"
        )
    calls = [
        row
        for row in proxy_rows
        if row.get("dir") == "host->worker" and row.get("op") == "call"
    ]
    results = {
        str(row.get("id")): row
        for row in proxy_rows
        if row.get("dir") == "worker->host" and row.get("op") in {"result", "error"} and row.get("id")
    }
    create_calls = [
        row
        for row in calls
        if row.get("method") == "POST" and row.get("path") == "/api/agent/runs"
    ]
    create_call = None
    create_result = None
    run_id = None
    if len(create_calls) != 1:
        failures.append(
            f"request alignment: expected 1 POST /api/agent/runs in window, got {len(create_calls)}"
        )
    else:
        create_call = create_calls[0]
        create_result = results.get(str(create_call.get("id")))
        if create_result is None:
            failures.append("request alignment: POST /api/agent/runs result frame missing")
        else:
            run_id = create_result.get("runId") if isinstance(create_result.get("runId"), str) else None
            if run_id is None:
                failures.append("request alignment: POST /api/agent/runs result has no runId")
        input_sha = create_call.get("inputSha256")
        if input_sha != prompt_sha256:
            failures.append(
                f"request alignment: proxy run create input digest {input_sha!r} != page prompt digest"
            )
    base_run_id = base_proxy.get("runId") if isinstance(base_proxy, dict) else None
    if isinstance(base_run_id, str) and run_id is not None and base_run_id != run_id:
        failures.append(
            f"request alignment: proxy analysis runId {base_run_id!r} != create runId {run_id!r}"
        )
    forbidden_paths: list[str] = []
    if run_id is not None:
        event_path = f"/api/agent/runs/{run_id}/events"
        run_path = f"/api/agent/runs/{run_id}"
        for call in calls:
            path = call.get("path")
            if not isinstance(path, str):
                continue
            if call.get("method") == "GET" and path.startswith("/api/agent/runs/"):
                if path not in {event_path, run_path}:
                    forbidden_paths.append(path)
        if forbidden_paths:
            failures.append(
                f"request alignment: poll paths for another run: {sorted(set(forbidden_paths))}"
            )
    replay = parse_replay_rows(replay_rows, window_start_epoch_ms, window_end_epoch_ms, spec)
    if replay["promptCount"] != 1:
        failures.append(
            f"request alignment: expected 1 replay prompt row in window, got {replay['promptCount']}"
        )
    if replay["chunkCount"] != replay["expectedChunkCount"]:
        failures.append(
            f"request alignment: replay chunks {replay['chunkCount']} != expected {replay['expectedChunkCount']}"
        )
    if replay["missingChunkIndexes"]:
        failures.append(
            f"request alignment: replay missing chunk indexes {replay['missingChunkIndexes']}"
        )
    if replay["firstBodyChunkRow"] is None:
        failures.append("request alignment: replay first body chunk row missing")
    if replay["turnEndCount"] < 1:
        failures.append("request alignment: replay turn-end row missing")
    send = trace.get("send") if isinstance(trace.get("send"), dict) else {}
    first = trace.get("first") if isinstance(trace.get("first"), dict) else {}
    frame_two = first.get("frameTwo") if isinstance(first.get("frameTwo"), dict) else {}
    page_send_epoch = send.get("epochMs") if isinstance(send.get("epochMs"), (int, float)) else None
    page_first_epoch = first.get("epochMs") if isinstance(first.get("epochMs"), (int, float)) else None
    frame_two_epoch = frame_two.get("epochMs") if isinstance(frame_two.get("epochMs"), (int, float)) else None
    create_call_epoch = row_epoch_ms(create_call)
    create_result_epoch = row_epoch_ms(create_result)
    replay_prompt_epoch = replay.get("promptEpochMs")
    replay_chunk_epoch = replay.get("firstBodyChunkEpochMs")
    event_epoch = base_proxy.get("firstBodyEventEpochMs") if isinstance(base_proxy, dict) else None
    delivery_epoch = (
        base_proxy.get("firstBodyEventResponseEpochMs") if isinstance(base_proxy, dict) else None
    )
    proxy_mono_interval = (
        bench.comparable_interval_ms(
            PROXY_CLOCK,
            create_call.get("monoMs") if isinstance(create_call, dict) else None,
            PROXY_CLOCK,
            create_result.get("monoMs") if isinstance(create_result, dict) else None,
        )
        if isinstance(create_call, dict) and isinstance(create_result, dict)
        else None
    )
    wall = bench.wall_clock_interval_ms
    stages = {
        "pageSendToProxyCreateCallMs": wall(page_send_epoch, create_call_epoch),
        "proxyCreateCallToResultMs": wall(create_call_epoch, create_result_epoch),
        "proxyCreateCallToResultMonoMs": proxy_mono_interval,
        "proxyCreateResultToReplayPromptMs": wall(create_result_epoch, replay_prompt_epoch),
        "replayPromptToFirstBodyChunkMs": wall(replay_prompt_epoch, replay_chunk_epoch),
        "replayFirstBodyChunkToBackendEventMs": wall(replay_chunk_epoch, event_epoch),
        "backendEventToProxyDeliveryMs": wall(event_epoch, delivery_epoch),
        "proxyDeliveryToPageDomMs": wall(delivery_epoch, page_first_epoch),
        "pageDomToFrameTwoMs": (
            bench.comparable_interval_ms(
                PAGE_CLOCK, first.get("t"), PAGE_CLOCK, frame_two.get("t")
            )
            if isinstance(first.get("t"), (int, float)) and isinstance(frame_two.get("t"), (int, float))
            else None
        ),
        "pageSendToFrameTwoWallClockMs": wall(page_send_epoch, frame_two_epoch),
    }
    return {
        "aligned": not failures,
        "requestId": request_id,
        "pageRequestId": page_request_id,
        "promptSha256": prompt_sha256,
        "pagePromptSha256": page_prompt_sha,
        "runId": run_id,
        "baseProxyRunId": base_run_id,
        "runCreateCallId": create_call.get("id") if isinstance(create_call, dict) else None,
        "runCreateCallEpochMs": create_call_epoch,
        "runCreateResultEpochMs": create_result_epoch,
        "replay": {
            "rowCount": replay["rowCount"],
            "promptCount": replay["promptCount"],
            "chunkCount": replay["chunkCount"],
            "expectedChunkCount": replay["expectedChunkCount"],
            "missingChunkIndexes": replay["missingChunkIndexes"],
            "turnEndCount": replay["turnEndCount"],
            "firstBodyChunkIndex": replay["firstBodyChunkIndex"],
            "promptEpochMs": replay_prompt_epoch,
            "firstBodyChunkEpochMs": replay_chunk_epoch,
            "turnEndEpochMs": replay.get("turnEndEpochMs"),
        },
        "stageTimestampsEpochMs": {
            "pageSend": page_send_epoch,
            "proxyRunCreateCall": create_call_epoch,
            "proxyRunCreateResult": create_result_epoch,
            "replayPrompt": replay_prompt_epoch,
            "replayFirstBodyChunk": replay_chunk_epoch,
            "backendFirstBodyEvent": event_epoch,
            "proxyFirstBodyDelivery": delivery_epoch,
            "pageFirstBodyDom": page_first_epoch,
            "pageFrameTwo": frame_two_epoch,
        },
        "stagesWallClockMs": stages,
        "failures": failures,
    }


def map_screenshots(
    screenshots: list[dict[str, Any]] | None,
    trace: dict[str, Any],
    joint_trace: dict[str, Any],
    scroll: dict[str, object],
    formula: dict[str, object],
    terminal: dict[str, Any] | None,
) -> list[dict[str, object]]:
    send = trace.get("send") if isinstance(trace.get("send"), dict) else {}
    first = trace.get("first") if isinstance(trace.get("first"), dict) else {}
    snapshots = [item for item in (joint_trace.get("snapshots") or []) if isinstance(item, dict)]
    formula_events = [item for item in (joint_trace.get("formulaEvents") or []) if isinstance(item, dict)]
    jump_events = scroll.get("scrollJumpEvents") if isinstance(scroll.get("scrollJumpEvents"), list) else []
    terminal_epoch = (
        terminal.get("epochMs")
        if isinstance(terminal, dict) and isinstance(terminal.get("epochMs"), (int, float))
        else None
    )
    mapped: list[dict[str, object]] = []
    for shot in screenshots or []:
        if not isinstance(shot, dict):
            continue
        started = shot.get("started") if isinstance(shot.get("started"), dict) else {}
        ended = shot.get("ended") if isinstance(shot.get("ended"), dict) else {}
        started_epoch = started.get("epochMs")
        if not isinstance(started_epoch, (int, float)):
            started_epoch = shot.get("startedEpochMs")
        ended_epoch = ended.get("epochMs")
        if not isinstance(ended_epoch, (int, float)):
            ended_epoch = shot.get("endedEpochMs")
        nearest_snapshot = None
        if isinstance(started_epoch, (int, float)) and snapshots:
            candidate = min(
                (item for item in snapshots if isinstance(item.get("epochMs"), (int, float))),
                key=lambda item: abs(float(item["epochMs"]) - float(started_epoch)),
                default=None,
            )
            if candidate is not None:
                scroll_reading = candidate.get("scroll") if isinstance(candidate.get("scroll"), dict) else {}
                nearest_snapshot = {
                    "t": candidate.get("t"),
                    "epochDeltaMs": round(float(candidate["epochMs"]) - float(started_epoch), 3),
                    "bodyChars": candidate.get("bodyChars"),
                    "mathCount": len(candidate.get("math") or []),
                    "scrollTop": scroll_reading.get("scrollTop"),
                    "distanceFromBottom": scroll_reading.get("distanceFromBottom"),
                    "runState": candidate.get("runState"),
                }
        near_formula = 0
        near_scroll_jumps = 0
        if isinstance(started_epoch, (int, float)):
            for event in formula_events:
                event_epoch = event.get("epochMs")
                if isinstance(event_epoch, (int, float)) and abs(float(event_epoch) - float(started_epoch)) <= SCREENSHOT_WINDOW_MS:
                    near_formula += 1
            for event in jump_events:
                if not isinstance(event, dict):
                    continue
                event_epoch = event.get("epochMs")
                if isinstance(event_epoch, (int, float)) and abs(float(event_epoch) - float(started_epoch)) <= SCREENSHOT_WINDOW_MS:
                    near_scroll_jumps += 1
        mapped.append(
            {
                "kind": shot.get("kind"),
                "index": shot.get("index"),
                "path": shot.get("path"),
                "startedEpochMs": started_epoch,
                "endedEpochMs": ended_epoch,
                "sinceSendWallClockMs": bench.wall_clock_interval_ms(
                    send.get("epochMs") if isinstance(send, dict) else None, started_epoch
                ),
                "sinceFirstBodyWallClockMs": bench.wall_clock_interval_ms(
                    first.get("epochMs") if isinstance(first, dict) else None, started_epoch
                ),
                "nearFormulaEventCount": near_formula,
                "nearScrollJumpCount": near_scroll_jumps,
                "atOrAfterTerminal": bool(
                    terminal_epoch is not None
                    and isinstance(started_epoch, (int, float))
                    and float(started_epoch) >= float(terminal_epoch)
                ),
                "nearestSnapshot": nearest_snapshot,
            }
        )
    return mapped


def analyze_joint_run(
    *,
    group: str,
    pair_index: int,
    run_index: int,
    trace: dict[str, Any],
    joint_trace: dict[str, Any],
    proxy_rows: list[dict[str, Any]],
    replay_rows: list[dict[str, Any]],
    window_start_epoch_ms: float,
    window_end_epoch_ms: float,
    sample: str,
    spec: dict[str, object],
    prompt_sha256: str,
    request_id: str,
    screenshots: list[dict[str, Any]] | None,
    diagnostics: dict[str, object],
) -> dict[str, Any]:
    base = bench.analyze_run(
        group=group,
        pair_index=pair_index,
        run_index=run_index,
        trace=trace,
        proxy_rows=proxy_rows,
        window_start_epoch_ms=window_start_epoch_ms,
        window_end_epoch_ms=window_end_epoch_ms,
        sample=sample,
        diagnostics=diagnostics,
    )
    result: dict[str, Any] = dict(base)
    failures = list(result.get("failures") or [])
    base_proxy = result.get("proxy") if isinstance(result.get("proxy"), dict) else {}
    request = analyze_request_alignment(
        trace=trace,
        joint_trace=joint_trace,
        proxy_rows=proxy_rows,
        replay_rows=replay_rows,
        base_proxy=base_proxy,
        window_start_epoch_ms=window_start_epoch_ms,
        window_end_epoch_ms=window_end_epoch_ms,
        prompt_sha256=prompt_sha256,
        request_id=request_id,
        spec=spec,
    )
    if joint_trace.get("droppedSnapshots"):
        failures.append(
            f"joint trace dropped {joint_trace.get('droppedSnapshots')} snapshots"
        )
    if joint_trace.get("droppedScrollEvents"):
        failures.append(
            f"joint trace dropped {joint_trace.get('droppedScrollEvents')} scroll events"
        )
    if joint_trace.get("formulaEventsDropped"):
        failures.append(
            f"joint trace dropped {joint_trace.get('formulaEventsDropped')} formula events"
        )
    polling = analyze_polling(proxy_rows, request.get("runId"))
    if polling["eventPollCount"] == 0:
        failures.append("joint polling: no event poll calls for aligned runId")
    if polling["missingClockRows"]:
        failures.append("joint polling: proxy rows missing monotonic clock")
    scroll = analyze_scroll(joint_trace.get("snapshots"), joint_trace.get("scrollEvents"))
    if not scroll.get("available"):
        failures.append("joint scroll: no scroll container readings in snapshots")
    terminal = trace.get("terminal") if isinstance(trace.get("terminal"), dict) else None
    terminal_t = terminal.get("t") if isinstance(terminal, dict) else None
    formula = analyze_formula(
        joint_trace.get("formulaEvents"),
        joint_trace.get("snapshots"),
        terminal_t if isinstance(terminal_t, (int, float)) else None,
    )
    if not formula.get("available"):
        failures.append("joint formula: no math formula observations in mixed sample")
    elif int(formula.get("addedCount", 0)) == 0:
        failures.append("joint formula: mixed sample rendered no math nodes")
    paint = analyze_paint(
        joint_trace.get("snapshots"),
        trace.get("send") if isinstance(trace.get("send"), dict) else None,
        trace.get("first") if isinstance(trace.get("first"), dict) else None,
        terminal,
    )
    if not paint.get("available"):
        failures.append("joint paint: no animation-frame snapshots")
    formula_event_times = [
        float(event["t"])
        for event in (joint_trace.get("formulaEvents") or [])
        if isinstance(event, dict) and isinstance(event.get("t"), (int, float))
    ]
    during_stream_formula_times = [
        value
        for value in formula_event_times
        if not (isinstance(terminal_t, (int, float)) and value >= float(terminal_t))
    ]
    terminal_formula_times = [
        value
        for value in formula_event_times
        if isinstance(terminal_t, (int, float)) and value >= float(terminal_t)
    ]
    if scroll.get("available"):
        near_formula_jumps = 0
        near_stream_formula_jumps = 0
        near_terminal_formula_jumps = 0
        near_terminal_jumps = 0
        for jump in scroll.get("scrollJumpEvents") or []:
            if not isinstance(jump, dict):
                continue
            jump_t = jump.get("t")
            if isinstance(jump_t, (int, float)):
                if any(abs(float(jump_t) - value) <= FORMULA_EVENT_WINDOW_MS for value in formula_event_times):
                    near_formula_jumps += 1
                if any(abs(float(jump_t) - value) <= FORMULA_EVENT_WINDOW_MS for value in during_stream_formula_times):
                    near_stream_formula_jumps += 1
                if any(abs(float(jump_t) - value) <= FORMULA_EVENT_WINDOW_MS for value in terminal_formula_times):
                    near_terminal_formula_jumps += 1
                if isinstance(terminal_t, (int, float)) and abs(float(jump_t) - float(terminal_t)) <= FORMULA_EVENT_WINDOW_MS:
                    near_terminal_jumps += 1
        scroll["scrollJumpsNearFormulaEvents"] = near_formula_jumps
        scroll["scrollJumpsNearDuringStreamFormulaEvents"] = near_stream_formula_jumps
        scroll["scrollJumpsNearTerminalFormulaEvents"] = near_terminal_formula_jumps
        scroll["scrollJumpsNearTerminal"] = near_terminal_jumps
    failures.extend(request.get("failures") or [])
    result["request"] = request
    result["polling"] = polling
    result["scroll"] = scroll
    result["formula"] = formula
    result["paint"] = paint
    result["pollCallDurationMedianMs"] = median_or_none(
        [float(value) for value in polling.get("pollCallDurationsMs") or []]
    )
    result["pollWaitIntervalMedianMs"] = median_or_none(
        [float(value) for value in polling.get("pollWaitIntervalsMs") or []]
    )
    result["eventPollIntervalMedianMs"] = median_or_none(
        [float(value) for value in polling.get("eventPollIntervalsMs") or []]
    )
    result["scrollNetDisplacementPx"] = scroll.get("netDisplacementPx")
    result["scrollTotalVariationPx"] = scroll.get("totalVariationPx")
    result["scrollMaxJumpPx"] = scroll.get("maxJumpPx")
    result["scrollJumpCount"] = scroll.get("jumpCount")
    result["scrollEventMaxJumpPx"] = scroll.get("scrollEventMaxJumpPx")
    result["formulaAddedCount"] = formula.get("addedCount")
    result["formulaRetypesetCount"] = formula.get("retypesetCount")
    result["formulaRetypesetDuringStreamCount"] = formula.get("retypesetDuringStreamCount")
    result["formulaRetypesetAtOrAfterTerminalCount"] = formula.get(
        "retypesetAtOrAfterTerminalCount"
    )
    result["formulaFlickerCount"] = formula.get("flickerCount")
    result["formulaHeightChangeCount"] = formula.get("heightChangeCount")
    result["incrementalPaintChangeCount"] = paint.get("incrementalPaintChangeCount")
    result["maxFrameGapMs"] = paint.get("maxFrameGapMs")
    stages = request.get("stagesWallClockMs") if isinstance(request.get("stagesWallClockMs"), dict) else {}
    stage_names = {
        "pageSendToProxyCreateCallMs": "stagePageSendToProxyCreateCallMs",
        "proxyCreateCallToResultMs": "stageProxyCreateCallToResultMs",
        "proxyCreateResultToReplayPromptMs": "stageProxyCreateResultToReplayPromptMs",
        "replayPromptToFirstBodyChunkMs": "stageReplayPromptToFirstBodyChunkMs",
        "replayFirstBodyChunkToBackendEventMs": "stageReplayFirstBodyChunkToBackendEventMs",
        "backendEventToProxyDeliveryMs": "stageBackendEventToProxyDeliveryMs",
        "proxyDeliveryToPageDomMs": "stageProxyDeliveryToPageDomMs",
        "pageDomToFrameTwoMs": "stagePageDomToFrameTwoMs",
    }
    for source_name, target_name in stage_names.items():
        result[target_name] = stages.get(source_name)
    result["screenshots"] = map_screenshots(
        screenshots,
        trace,
        joint_trace,
        scroll,
        formula,
        terminal,
    )
    result["failures"] = failures
    result["pass"] = not failures
    return result


def summarize_runs(runs: list[dict[str, Any]]) -> dict[str, object]:
    metrics = [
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
        "pollCallDurationMedianMs",
        "pollWaitIntervalMedianMs",
        "eventPollIntervalMedianMs",
        "scrollNetDisplacementPx",
        "scrollTotalVariationPx",
        "scrollMaxJumpPx",
        "scrollJumpCount",
        "scrollEventMaxJumpPx",
        "formulaAddedCount",
        "formulaRetypesetCount",
        "formulaRetypesetDuringStreamCount",
        "formulaRetypesetAtOrAfterTerminalCount",
        "formulaFlickerCount",
        "formulaHeightChangeCount",
        "incrementalPaintChangeCount",
        "maxFrameGapMs",
        "stagePageSendToProxyCreateCallMs",
        "stageProxyCreateCallToResultMs",
        "stageProxyCreateResultToReplayPromptMs",
        "stageReplayPromptToFirstBodyChunkMs",
        "stageReplayFirstBodyChunkToBackendEventMs",
        "stageBackendEventToProxyDeliveryMs",
        "stageProxyDeliveryToPageDomMs",
        "stagePageDomToFrameTwoMs",
    ]
    summary: dict[str, object] = {}
    groups = []
    for group in ("cold", "warm", "evidence"):
        if any(run.get("group") == group for run in runs):
            groups.append(group)
    for group in groups:
        group_runs = [run for run in runs if run.get("group") == group]
        values: dict[str, object] = {}
        for metric in metrics:
            samples = [
                float(run[metric])
                for run in group_runs
                if isinstance(run.get(metric), (int, float))
            ]
            values[metric] = summarize_numbers(samples)
        poll_intervals: list[float] = []
        poll_durations: list[float] = []
        poll_waits: list[float] = []
        scroll_jump_deltas: list[float] = []
        for run in group_runs:
            polling = run.get("polling") if isinstance(run.get("polling"), dict) else {}
            scroll = run.get("scroll") if isinstance(run.get("scroll"), dict) else {}
            for value in polling.get("eventPollIntervalsMs") or []:
                if isinstance(value, (int, float)):
                    poll_intervals.append(float(value))
            for value in polling.get("pollCallDurationsMs") or []:
                if isinstance(value, (int, float)):
                    poll_durations.append(float(value))
            for value in polling.get("pollWaitIntervalsMs") or []:
                if isinstance(value, (int, float)):
                    poll_waits.append(float(value))
            for item in scroll.get("scrollJumpEvents") or []:
                if isinstance(item, dict) and isinstance(item.get("delta"), (int, float)):
                    scroll_jump_deltas.append(float(item["delta"]))
        values["pollIntervalsMs"] = summarize_numbers(poll_intervals)
        values["pollCallDurationsMs"] = summarize_numbers(poll_durations)
        values["pollWaitIntervalsMs"] = summarize_numbers(poll_waits)
        values["scrollJumpDeltasPx"] = summarize_numbers(scroll_jump_deltas)
        summary[group] = {
            "runs": len(group_runs),
            "passing": sum(1 for run in group_runs if run.get("pass") is True),
            "metrics": values,
        }
    return summary


def write_distributions(path: Path, runs: list[dict[str, Any]]) -> None:
    lines = ["group\tpair\trun_group\tmetric\tvalue"]
    scalar_metrics = (
        "sendToDomMs",
        "sendToFrameTwoMs",
        "eventToFrameTwoWallClockMs",
        "pollCallDurationMedianMs",
        "pollWaitIntervalMedianMs",
        "eventPollIntervalMedianMs",
        "scrollNetDisplacementPx",
        "scrollTotalVariationPx",
        "scrollMaxJumpPx",
        "scrollEventMaxJumpPx",
        "formulaRetypesetCount",
        "formulaFlickerCount",
        "formulaHeightChangeCount",
    )
    for run in runs:
        group = str(run.get("group"))
        pair = str(run.get("pair"))
        for metric in scalar_metrics:
            value = run.get(metric)
            if isinstance(value, (int, float)):
                lines.append(f"{group}\tpair-{pair}\t{group}\t{metric}\t{round(float(value), 3)}")
        polling = run.get("polling") if isinstance(run.get("polling"), dict) else {}
        for field in ("eventPollIntervalsMs", "pollCallDurationsMs", "pollWaitIntervalsMs"):
            for value in polling.get(field) or []:
                if isinstance(value, (int, float)):
                    lines.append(
                        f"{group}\tpair-{pair}\t{group}\t{field}\t{round(float(value), 3)}"
                    )
        scroll = run.get("scroll") if isinstance(run.get("scroll"), dict) else {}
        for item in scroll.get("scrollJumpEvents") or []:
            if isinstance(item, dict) and isinstance(item.get("delta"), (int, float)):
                lines.append(
                    f"{group}\tpair-{pair}\t{group}\tscrollJumpDeltaPx\t{round(float(item['delta']), 3)}"
                )
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def render_summary(result: dict[str, object]) -> str:
    env = result["environment"]
    sample = result["sample"]
    lines = [
        f"head={env['headSha']} tree={env['headTree']} dirty={env['dirty']}",
        f"platform={env['platform']} session={env['sessionType']} gtk4={env['gtk4']} webkitgtk6={env['webkitgtk6']}",
        f"sample joint sha256={sample['sha256']} chars={sample['chars']} renderedFirstChar={sample['renderedFirstChar']} base827={sample['components']['baseSampleSha256']} math834={sample['components']['mathMixedSha256']}",
        f"runs={len(result['runs'])}",
    ]
    for group, group_summary in result["summary"].items():
        lines.append(f"[{group}] runs={group_summary['runs']} passing={group_summary['passing']}")
        for metric in (
            "sendToDomMs",
            "sendToFrameTwoMs",
            "eventToFrameTwoWallClockMs",
            "eventToProxyResponseWallClockMs",
            "proxyResponseToPageDomWallClockMs",
            "pollCallDurationMedianMs",
            "pollWaitIntervalMedianMs",
            "eventPollIntervalMedianMs",
            "stagePageSendToProxyCreateCallMs",
            "stageProxyCreateCallToResultMs",
            "stageReplayPromptToFirstBodyChunkMs",
            "stageReplayFirstBodyChunkToBackendEventMs",
            "stageBackendEventToProxyDeliveryMs",
            "stageProxyDeliveryToPageDomMs",
            "stagePageDomToFrameTwoMs",
            "scrollTotalVariationPx",
            "scrollMaxJumpPx",
            "scrollJumpCount",
            "scrollEventMaxJumpPx",
            "formulaAddedCount",
            "formulaRetypesetCount",
            "formulaRetypesetDuringStreamCount",
            "formulaRetypesetAtOrAfterTerminalCount",
            "formulaFlickerCount",
            "formulaHeightChangeCount",
            "incrementalPaintChangeCount",
        ):
            item = group_summary["metrics"].get(metric, {})
            lines.append(
                f"  {metric}: count={item.get('count')} min={item.get('min')} median={item.get('median')} max={item.get('max')} values={item.get('values')}"
            )
    for run in result["runs"]:
        status = "PASS" if run.get("pass") else "FAIL"
        lines.append(
            f"run pair={run['pair']} group={run['group']} {status} sendToDomMs={run.get('sendToDomMs')} "
            f"sendToFrameTwoMs={run.get('sendToFrameTwoMs')} pollCallMedian={run.get('pollCallDurationMedianMs')} "
            f"pollWaitMedian={run.get('pollWaitIntervalMedianMs')} scrollMaxJump={run.get('scrollMaxJumpPx')} "
            f"formulaRetypeset={run.get('formulaRetypesetCount')} formulaFlicker={run.get('formulaFlickerCount')} "
            f"screenshots={len(run.get('screenshots') or [])} failures={run.get('failures')}"
        )
    return "\n".join(lines) + "\n"


def fingerprint_dir(root: Path) -> dict[str, object]:
    if not root.exists():
        return {"exists": False, "files": []}
    files: list[dict[str, object]] = []
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        files.append(
            {
                "path": str(path.relative_to(root)),
                "size": path.stat().st_size,
                "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            }
        )
    return {"exists": True, "files": files}


def port_in_use(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.settimeout(0.2)
        return probe.connect_ex(("127.0.0.1", port)) == 0


def collect_stage_screenshot(client: Any, target: Path, kind: str, index: int | None) -> dict[str, object]:
    started, ended = client.screenshot(target)
    return {
        "kind": kind,
        "index": index,
        "path": str(target),
        "started": started,
        "ended": ended,
    }


def run_stage(
    *,
    pair_index: int,
    output: Path,
    host_binary: Path,
    spec: dict[str, object],
    sample: str,
    prompt: str,
    prompt_sha256: str,
    port: int,
    timeout_seconds: float,
    actions: Any,
) -> tuple[list[dict[str, Any]], dict[str, object]]:
    stage = output / "stages" / f"pair-{pair_index}"
    if stage.exists():
        raise RuntimeError(f"stage already exists: {stage}")
    shim, proxy_log = bench.write_stage_files(stage, spec, port)
    replay_log = stage / "logs" / "replay-dsh.jsonl"
    session = f"joint-{output.name}-p{pair_index}-{os.getpid()}"
    socket_path = stage / "app.sock"
    stage_marker = f"joint:{output.resolve()}:pair-{pair_index}"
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
        "ZHIFAN_DESKTOP_DIST": str(bench.FRONTEND_DIST),
        "ZHIFAN_BACKEND_DIR": str(BACKEND_DIR),
        "ZHIFAN_PYTHON": str(bench.WORKER_PROXY_PATH),
        "ZHIFAN_REAL_PYTHON": str(BACKEND_DIR / ".venv" / "bin" / "python"),
        "ZHIFAN_IPC_DATA_DIR": str(stage / "data"),
        "ZHIFAN_DSH_BIN": str(shim),
        "ZHIFAN_OBSERVATION_LOG": str(proxy_log),
        "ZHIFAN_OBSERVATION_BODY_TEXT": "1",
        bench.STAGE_MARKER_ENV: stage_marker,
    }
    stdout_log = stage / "logs" / "host.out"
    stderr_log = stage / "logs" / "host.err"
    go_cache = bench.command_output(["go", "env", "GOCACHE"]) or os.environ.get("GOCACHE", "")
    go_module_cache = bench.command_output(["go", "env", "GOMODCACHE"]) or os.environ.get("GOMODCACHE", "")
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
    client = bench.AutomationClient(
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
        observer_source = bench.OBSERVER_PATH.read_text(encoding="utf-8")
        joint_observer_source = JOINT_OBSERVER_PATH.read_text(encoding="utf-8")
        install_script = (
            "window.__zhifanFirstBodyAutoInstall = true;\n"
            + observer_source
            + "\n;\n"
            + "window.__zhifanJointAutoInstall = true;\n"
            + joint_observer_source
            + "\nreturn JSON.stringify({ready: !!(window.__zhifanFirstBody && window.__zhifanFirstBody.installed && window.__zhifanJoint && window.__zhifanJoint.installed)});\n"
        )
        installed = client.eval(install_script)
        if not isinstance(installed, dict) or not installed.get("ready"):
            raise RuntimeError(f"observer injection failed: {installed}")
        focus_script = (
            "try { await window.mygo.window.focus(); } catch (error) {}\n"
            "return JSON.stringify({ready: !!(window.__zhifanFirstBody && window.__zhifanFirstBody.installed && window.__zhifanJoint && window.__zhifanJoint.installed)});\n"
        )
        client.eval(focus_script)
        windows_result = client.run(["windows", "--json"], timeout=15)
        stage_info["windows"] = windows_result.stdout.strip()
        stage_info["windowsExit"] = windows_result.returncode
        proxy_cursor = 0
        replay_cursor = 0
        for run_index, group in enumerate(("cold", "warm", "evidence")):
            request_id = f"joint-p{pair_index}-{group}"
            marker = now_stamps()
            prompt_json = json.dumps(prompt, ensure_ascii=False)
            request_json = json.dumps(request_id, ensure_ascii=False)
            prompt_sha_json = json.dumps(prompt_sha256, ensure_ascii=False)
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
                f"const requestId = {request_json};\n"
                f"const promptSha256 = {prompt_sha_json};\n"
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
                "    window.__zhifanJoint.arm({requestId, promptSha256, prompt});\n"
                "    button.click();\n"
                "    return JSON.stringify({ready:true});\n"
                "  }\n"
                "}\n"
                "const form = ta.closest('form');\n"
                "const button = form ? form.querySelector('button[type=submit]') : null;\n"
                "return JSON.stringify({ready:false, hasButton: !!button, disabled: button ? button.disabled : null, dock: document.querySelector('#agent-dock')?.innerText?.replace(/\\s+/g, ' ').slice(0, 300)});\n"
            )
            sent_outer = now_stamps()
            sent = client.eval(send_script, timeout=20)
            sent_after = now_stamps()
            if not isinstance(sent, dict) or not sent.get("ready"):
                raise RuntimeError(f"send failed: {sent}")
            actions.append(
                "run_sent",
                {
                    "pair": pair_index,
                    "group": group,
                    "requestId": request_id,
                    "marker": marker,
                    "sentOuter": sent_outer,
                    "sentAfterOuter": sent_after,
                    "sent": sent,
                },
            )
            shot_records: list[dict[str, object]] = []
            first_body: dict[str, Any] | None = None
            terminal: dict[str, Any] | None = None
            first_body_wait_record: dict[str, object] | None = None
            if group in {"cold", "warm"}:
                first_body_started = now_stamps()
                first_body = client.eval(
                    f"const result = await window.__zhifanFirstBody.waitForFirstBody({int(timeout_seconds * 1000)});\n"
                    "return JSON.stringify(result);\n",
                    timeout=timeout_seconds + 5,
                )
                first_body_ended = now_stamps()
                first_body_wait_record = {
                    "started": first_body_started,
                    "ended": first_body_ended,
                    "timedOut": first_body.get("timedOut") if isinstance(first_body, dict) else None,
                }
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
                if isinstance(first_body, dict) and not first_body.get("timedOut"):
                    shot_path = stage / "screenshots" / f"{pair_index}-{group}-after-frame-two.png"
                    shot = collect_stage_screenshot(client, shot_path, "after-frame-two", None)
                    frame_two = first_body.get("frameTwo")
                    shot["afterFirstBodyWallClockMs"] = bench.wall_clock_interval_ms(
                        first_body.get("epochMs"), shot["started"]["epochMs"]
                    )
                    shot["afterFrameTwoWallClockMs"] = bench.wall_clock_interval_ms(
                        frame_two.get("epochMs") if isinstance(frame_two, dict) else None,
                        shot["started"]["epochMs"],
                    )
                    shot_records.append(shot)
                    actions.append(
                        "screenshot_timing",
                        {"pair": pair_index, "group": group, "screenshot": shot},
                    )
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
                actions.append(
                    "terminal",
                    {"pair": pair_index, "group": group, "result": terminal},
                )
                final_path = stage / "screenshots" / f"{pair_index}-{group}-final.png"
                shot_records.append(collect_stage_screenshot(client, final_path, "final", None))
            else:
                burst_deadline = time.monotonic() + timeout_seconds
                shot_index = 0
                terminal_seen = False
                while time.monotonic() < burst_deadline:
                    shot_path = stage / "screenshots" / f"{pair_index}-evidence-{shot_index:02d}.png"
                    shot = collect_stage_screenshot(client, shot_path, "burst", shot_index)
                    shot_records.append(shot)
                    shot_index += 1
                    probe = client.eval(
                        "const t = window.__zhifanFirstBody.exportTrace();\n"
                        "return JSON.stringify({terminal: t.terminal, first: !!t.first});\n",
                        timeout=10,
                    )
                    if isinstance(probe, dict) and probe.get("terminal"):
                        terminal_seen = True
                        break
                    remaining = 0.16 - (time.time() * 1000.0 - float(shot["started"]["epochMs"])) / 1000.0
                    if remaining > 0:
                        time.sleep(remaining)
                time.sleep(0.25)
                final_path = stage / "screenshots" / f"{pair_index}-evidence-final.png"
                shot_records.append(collect_stage_screenshot(client, final_path, "final", None))
                first_body = client.eval(
                    f"const result = await window.__zhifanFirstBody.waitForFirstBody({int(timeout_seconds * 1000)});\n"
                    "return JSON.stringify(result);\n",
                    timeout=timeout_seconds + 5,
                )
                terminal = client.eval(
                    f"const result = await window.__zhifanFirstBody.waitForTerminal({int(timeout_seconds * 1000)});\n"
                    "return JSON.stringify(result);\n",
                    timeout=timeout_seconds + 5,
                )
                first_body_wait_record = {
                    "started": sent_outer,
                    "ended": sent_after,
                    "mode": "evidence-burst-loop",
                    "timedOut": first_body.get("timedOut") if isinstance(first_body, dict) else None,
                }
                actions.append(
                    "evidence_burst",
                    {
                        "pair": pair_index,
                        "group": group,
                        "shotCount": len(shot_records),
                        "terminalSeen": terminal_seen,
                    },
                )
            settle = client.eval(
                "await new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve)));\n"
                "return JSON.stringify({ready: true});\n",
                timeout=10,
            )
            trace_raw = client.eval("return JSON.stringify(window.__zhifanFirstBody.exportTrace());", timeout=20)
            trace = trace_raw if isinstance(trace_raw, dict) else json.loads(str(trace_raw))
            joint_raw = client.eval(
                "return JSON.stringify(window.__zhifanJoint.exportJointTrace());", timeout=20
            )
            joint_trace = joint_raw if isinstance(joint_raw, dict) else json.loads(str(joint_raw))
            ended = now_stamps()
            trace_path = stage / "traces" / f"{group}.json"
            joint_trace_path = stage / "traces" / f"{group}-joint.json"
            write_json(trace_path, trace)
            write_json(joint_trace_path, joint_trace)
            final_text = client.eval(
                "const reply = document.querySelector('[data-testid=agent-reply]') || document.querySelector('[data-testid=agent-message-assistant]');\n"
                "return JSON.stringify({reply: reply ? (reply.innerText || reply.textContent || '').slice(0, 400) : null});\n"
            )
            write_json(stage / "traces" / f"{group}-final-text.json", final_text)
            proxy_stage_rows = read_jsonl(proxy_log)
            proxy_rows = proxy_stage_rows[proxy_cursor:]
            proxy_cursor = len(proxy_stage_rows)
            replay_stage_rows = read_jsonl(replay_log)
            replay_rows = replay_stage_rows[replay_cursor:]
            replay_cursor = len(replay_stage_rows)
            diagnostics = bench.parse_diagnostics(diagnostics_path)
            run_result = analyze_joint_run(
                group=group,
                pair_index=pair_index,
                run_index=run_index,
                trace=trace,
                joint_trace=joint_trace,
                proxy_rows=proxy_rows,
                replay_rows=replay_rows,
                window_start_epoch_ms=float(marker["epochMs"]),
                window_end_epoch_ms=float(ended["epochMs"]),
                sample=sample,
                spec=spec,
                prompt_sha256=prompt_sha256,
                request_id=request_id,
                screenshots=shot_records,
                diagnostics=diagnostics,
            )
            run_result["requestId"] = request_id
            run_result["markerEpochMs"] = marker["epochMs"]
            run_result["endedEpochMs"] = ended["epochMs"]
            run_result["tracePath"] = str(trace_path)
            run_result["jointTracePath"] = str(joint_trace_path)
            run_result["proxyLogPath"] = str(proxy_log)
            run_result["replayLogPath"] = str(replay_log)
            run_result["firstBodyWait"] = first_body_wait_record
            run_result["evidenceScreenshots"] = shot_records
            if group == "evidence" and len(shot_records) < 2:
                run_result["failures"] = list(run_result.get("failures") or []) + [
                    "joint evidence: screenshot burst captured fewer than 2 frames"
                ]
                run_result["pass"] = False
            if not trace.get("first") or not trace.get("terminal"):
                run_result["failures"] = list(run_result.get("failures") or []) + [
                    "joint observer: first body or terminal missing from base trace"
                ]
                run_result["pass"] = False
            runs.append(run_result)
            actions.append(
                "run_complete",
                {
                    "pair": pair_index,
                    "group": group,
                    "pass": run_result.get("pass"),
                    "failures": run_result.get("failures"),
                    "settle": settle,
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
        cleanup = bench.terminate_stage_processes(stage, stage_marker)
        diagnostics_after_close = bench.parse_diagnostics(diagnostics_path)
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
        actions.append(
            "host_exit",
            {"pair": pair_index, "exitCode": process.returncode, "ended": stage_info["ended"]},
        )
        actions.append("process_cleanup", {"pair": pair_index, "cleanup": cleanup})
        if cleanup["remainingPids"]:
            raise RuntimeError(
                f"stage pair-{pair_index} left marked processes after close: {cleanup['remainingPids']}"
            )
    return runs, stage_info


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, default=None)
    parser.add_argument("--pairs", type=int, default=3)
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--timeout-seconds", type=float, default=20.0)
    parser.add_argument("--skip-build", action="store_true")
    parser.add_argument("--allow-dirty", action="store_true")
    args = parser.parse_args(argv)
    if port_in_use(args.port):
        raise RuntimeError(f"reserved port {args.port} is already in use; refusing to share it")
    timestamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
    output = (
        args.output
        or REPO_ROOT / ".logs" / "perf" / "desktop-joint" / f"{timestamp}-{os.getpid()}"
    ).resolve()
    output.mkdir(parents=True, exist_ok=True)
    actions = bench.ActionLog(output / "actions.jsonl")
    sample_bundle = load_joint_sample()
    sample = str(sample_bundle["text"])
    prompt = bench.SESSION_PROMPT
    prompt_sha256 = sha256_text(prompt)
    environment = bench.environment_facts(args.port)
    if environment["dirty"] and not args.allow_dirty:
        raise RuntimeError("tracked worktree is dirty; commit before measuring or pass --allow-dirty")
    actions.append(
        "start",
        {
            "output": str(output),
            "pairs": args.pairs,
            "port": args.port,
            "promptSha256": prompt_sha256,
            "sampleSha256": sample_bundle["sha256"],
        },
    )
    repo_data_root = REPO_ROOT / "data"
    repo_data_before = fingerprint_dir(repo_data_root)
    host_binary = bench.build_artifacts(output, actions, args.skip_build)
    spec = bench.build_replay_spec(sample)
    endpoint = bench.ReplayEndpointServer(args.port)
    endpoint.start()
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
                prompt=prompt,
                prompt_sha256=prompt_sha256,
                port=args.port,
                timeout_seconds=args.timeout_seconds,
                actions=actions,
            )
            runs.extend(pair_runs)
            stages.append(stage_info)
    finally:
        endpoint.stop()
    time.sleep(0.2)
    port_after_cleanup = port_in_use(args.port)
    repo_data_after = fingerprint_dir(repo_data_root)
    result = {
        "environment": environment,
        "sample": {
            "path": str(SAMPLE_PATH.resolve()),
            "mathSamplesPath": str(MATH_SAMPLES_PATH.resolve()),
            "mathSample": "MATH_MIXED_SAMPLE",
            "sha256": sample_bundle["sha256"],
            "chars": len(sample),
            "firstChar": bench.first_sample_character(sample),
            "renderedFirstChar": bench.rendered_first_character(sample),
            "preamble": bench.PREAMBLE,
            "components": {
                "baseSample": str(SAMPLE_PATH.resolve()),
                "baseSampleSha256": sample_bundle["baseSampleSha256"],
                "mathMixedSha256": sample_bundle["mathMixedSha256"],
            },
            "chunks": spec["chunks"],
        },
        "isolation": {
            "repoDataBefore": repo_data_before,
            "repoDataAfter": repo_data_after,
            "repoDataUntouched": repo_data_before == repo_data_after,
            "portAfterCleanupInUse": port_after_cleanup,
        },
        "measurementBoundaries": {
            "frameTwo": bench.FRAME_TWO_KIND,
            "osCompositorPresent": "NOT_MEASURED",
            "crossProcessIntervals": "same-host wall-clock bounds; not monotonic; include process scheduling",
            "dshHandshake": "NOT_MEASURED (no independent run_events boundary; replay scripted delay is fixed input)",
            "screenshotBurst": "evidence-run external screenshots sampled beside streaming; not a continuous recording and not OS compositor present",
            "scrollScope": "scroll readings are absolute movement of the shared agent-messages transcript; cold starts empty while warm/evidence include earlier run messages",
            "formulaRetypeset": "DOM math node add/remove/height events observed by MutationObserver/rAF; same-frame remount has 0 ms DOM gap and is not proof of a human-visible flicker",
            "pollWait": "500 ms is the default post-response timer; reported values are observed intervals, not substituted",
            "windowsDesktop": "NOT RUN (Linux MyGo visible release-built window only)",
        },
        "stages": stages,
        "runs": runs,
        "summary": summarize_runs(runs),
    }
    result["allPassed"] = (
        all(run.get("pass") is True for run in runs)
        and len(runs) == args.pairs * 3
        and result["isolation"]["repoDataUntouched"]
        and not port_after_cleanup
    )
    write_json(output / "result.json", result)
    write_distributions(output / "distributions.tsv", runs)
    summary_text = render_summary(result)
    (output / "summary.txt").write_text(summary_text, encoding="utf-8")
    print(summary_text, end="")
    print(f"evidence={output}")
    return 0 if result["allPassed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
