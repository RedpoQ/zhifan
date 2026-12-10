#!/usr/bin/env python3
"""Compare Ruff per-file rule counts with a shrink-only baseline."""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tomllib
from collections import defaultdict
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
BASELINE_PATH = BACKEND / "ruff_baseline.json"
SCHEMA_VERSION = 1


def lint_settings() -> tuple[list[str], list[str]]:
    with (BACKEND / "pyproject.toml").open("rb") as stream:
        project = tomllib.load(stream)
    lint = project["tool"]["ruff"]["lint"]
    return list(lint["select"]), list(lint.get("ignore", []))


def read_baseline(path: Path = BASELINE_PATH) -> dict[str, Any]:
    try:
        baseline = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"Cannot read Ruff baseline {path}: {exc}") from exc
    if baseline.get("schema_version") != SCHEMA_VERSION:
        raise RuntimeError(f"Unsupported Ruff baseline schema in {path}")
    select, ignore = lint_settings()
    if baseline.get("select") != select or baseline.get("ignore") != ignore:
        raise RuntimeError(
            "Ruff baseline rules do not match backend/pyproject.toml; "
            "review the rule change and regenerate the baseline explicitly"
        )
    return baseline


def current_counts() -> dict[str, dict[str, int]]:
    process = subprocess.run(
        [sys.executable, "-m", "ruff", "check", "app", "--output-format", "json", "--exit-zero"],
        cwd=BACKEND,
        capture_output=True,
        text=True,
        check=False,
    )
    if process.returncode != 0:
        raise RuntimeError(
            "Ruff could not complete; this is a tool/configuration error, not lint debt.\n"
            + process.stderr
        )
    try:
        diagnostics = json.loads(process.stdout)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"Ruff returned invalid JSON: {exc}") from exc

    counts: dict[str, dict[str, int]] = defaultdict(dict)
    for diagnostic in diagnostics:
        path = Path(diagnostic["filename"]).resolve().relative_to(BACKEND.resolve()).as_posix()
        rule = diagnostic["code"]
        counts[path][rule] = counts[path].get(rule, 0) + 1
    return {path: dict(sorted(rules.items())) for path, rules in sorted(counts.items())}


def increases(
    current: dict[str, dict[str, int]], baseline: dict[str, dict[str, int]]
) -> list[tuple[str, str, int, int]]:
    result = []
    for path in sorted(set(current) | set(baseline)):
        now_rules = current.get(path, {})
        old_rules = baseline.get(path, {})
        for rule in sorted(set(now_rules) | set(old_rules)):
            now = now_rules.get(rule, 0)
            old = old_rules.get(rule, 0)
            if now > old:
                result.append((path, rule, now, old))
    return result


def shrink_count(
    current: dict[str, dict[str, int]], baseline: dict[str, dict[str, int]]
) -> int:
    return sum(
        baseline.get(path, {}).get(rule, 0) > current.get(path, {}).get(rule, 0)
        for path in set(current) | set(baseline)
        for rule in set(current.get(path, {})) | set(baseline.get(path, {}))
    )


def write_baseline(current: dict[str, dict[str, int]]) -> None:
    select, ignore = lint_settings()
    value = {
        "schema_version": SCHEMA_VERSION,
        "select": select,
        "ignore": ignore,
        "files": current,
    }
    BASELINE_PATH.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--refresh-baseline",
        action="store_true",
        help="record lower counts; refuse any increase over the committed baseline",
    )
    args = parser.parse_args()

    try:
        baseline = read_baseline()
        current = current_counts()
    except RuntimeError as exc:
        print(f"RUFF BASELINE: FAIL\n{exc}", file=sys.stderr)
        return 2

    old_counts = baseline["files"]
    growth = increases(current, old_counts)
    if growth:
        print("RUFF BASELINE: FAIL — per-file violations increased", file=sys.stderr)
        for path, rule, now, old in growth:
            print(f"  {path}: {rule} {old} → {now}", file=sys.stderr)
        print("Fix the violations; --refresh-baseline never accepts increases.", file=sys.stderr)
        return 1

    if args.refresh_baseline:
        write_baseline(current)
        print(f"RUFF BASELINE: refreshed; recorded {sum(map(len, current.values()))} remaining diagnostics")
        return 0

    shrunk = shrink_count(current, old_counts)
    suffix = f"; {shrunk} file/rule counts can be recorded lower with --refresh-baseline" if shrunk else ""
    print(f"RUFF BASELINE: PASS — {sum(sum(rules.values()) for rules in current.values())} diagnostics; no per-file rule count increased{suffix}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
