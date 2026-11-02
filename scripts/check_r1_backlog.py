"""Structural lint for docs/architecture/R1_BACKLOG.yaml.

The backlog is prose YAML maintained by hand, so this check is a line scan over
the exact shape the file uses rather than a general YAML parser: a task block
starts with `  - id:` and its keys sit at four spaces. It verifies the fields the
charter relies on — unique ids, resolvable dependencies, a legal status, and the
evidence a DONE task must carry.

Run: python scripts/check_r1_backlog.py [path]
Exit code 1 means the queue is not usable as a state source.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

DEFAULT = Path("docs/architecture/R1_BACKLOG.yaml")
STATUSES = {"BLOCKED", "READY", "IN_PROGRESS", "DONE"}
ID_PATTERN = re.compile(r"^R1-\d{3}$")
COMMIT_PATTERN = re.compile(r"^[0-9a-f]{7,40}$")
KEY_PATTERN = re.compile(r"^    ([a-z_]+):(?:\s+(.*))?$")
ID_LINE = re.compile(r"^  - id:\s+(\S+)\s*$")


def parse(text: str) -> list[dict[str, str]]:
    tasks: list[dict[str, str]] = []
    current: dict[str, str] | None = None
    for raw in text.splitlines():
        match = ID_LINE.match(raw)
        if match:
            current = {"id": match.group(1)}
            tasks.append(current)
            continue
        if current is None:
            continue
        key_match = KEY_PATTERN.match(raw)
        if key_match:
            value = (key_match.group(2) or "").strip()
            current[key_match.group(1)] = value
    return tasks


def _has_block(task: dict[str, str], key: str) -> bool:
    """A key counts as present when it carries a value or an indented block."""
    if key not in task:
        return False
    value = task[key]
    if value == "":
        return True  # no inline value: the block below it is the evidence
    return value != "null"


def check(tasks: list[dict[str, str]]) -> list[str]:
    errors: list[str] = []
    by_id: dict[str, dict[str, str]] = {}

    for task in tasks:
        task_id = task["id"]
        if not ID_PATTERN.match(task_id):
            errors.append(f"{task_id}: id must look like R1-001")
        if task_id in by_id:
            errors.append(f"{task_id}: duplicate id")
        by_id[task_id] = task

    for task_id, task in by_id.items():
        status = task.get("status", "")
        if status not in STATUSES:
            errors.append(f"{task_id}: unknown status {status!r}")
        if status == "DONE":
            commit = task.get("commit", "").strip("\"'")
            if not COMMIT_PATTERN.match(commit):
                errors.append(f"{task_id}: DONE needs a commit SHA, got {commit!r}")
            if not _has_block(task, "tests"):
                errors.append(f"{task_id}: DONE needs test evidence")
            if not _has_block(task, "audit"):
                errors.append(f"{task_id}: DONE needs an audit result")
        if status == "BLOCKED" and not _has_block(task, "blocked_reason"):
            errors.append(f"{task_id}: BLOCKED needs blocked_reason")

        deps = task.get("depends_on", "[]").strip()
        if not (deps.startswith("[") and deps.endswith("]")):
            errors.append(f"{task_id}: depends_on must be an inline list")
            continue
        names = [name.strip().strip('"\'') for name in deps[1:-1].split(",")]
        for name in filter(None, names):
            if name == task_id:
                errors.append(f"{task_id}: depends on itself")
            elif name not in by_id:
                errors.append(f"{task_id}: depends on unknown task {name}")

    return errors + _cycles(by_id)


def _cycles(by_id: dict[str, dict[str, str]]) -> list[str]:
    graph: dict[str, list[str]] = {}
    for task_id, task in by_id.items():
        deps = task.get("depends_on", "[]").strip()
        names = deps[1:-1].split(",") if deps.startswith("[") else []
        graph[task_id] = [
            name.strip().strip('"\'') for name in names if name.strip().strip('"\'') in by_id
        ]

    errors: list[str] = []
    visiting: set[str] = set()
    done: set[str] = set()

    def walk(node: str, path: list[str]) -> None:
        if node in done:
            return
        if node in visiting:
            errors.append("dependency cycle: " + " -> ".join(path + [node]))
            return
        visiting.add(node)
        for dep in graph[node]:
            walk(dep, path + [node])
        visiting.discard(node)
        done.add(node)

    for node in graph:
        walk(node, [])
    return errors


def main(argv: list[str]) -> int:
    path = Path(argv[1]) if len(argv) > 1 else DEFAULT
    tasks = parse(path.read_text(encoding="utf-8"))
    if not tasks:
        print(f"{path}: no tasks found")
        return 1
    errors = check(tasks)
    if errors:
        for error in errors:
            print(f"FAIL {error}")
        return 1
    print(f"OK {len(tasks)} tasks")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
