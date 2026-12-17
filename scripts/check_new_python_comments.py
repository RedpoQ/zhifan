"""Reject new comments in production Python code under ``backend/app/``.

Tests and scripts may use comments; production modules must express
constraints in names, types, tests, or docstrings (2026-12-16 ablation).
"""

from __future__ import annotations

import argparse
import io
import re
import subprocess
import sys
import tokenize
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
POLICY_PREFIX = "backend/app/"
HUNK_START = re.compile(r"^@@ .*?\+(\d+)(?:,(\d+))? @@")
QUOTE_PATH_OFF = ("-c", "core.quotePath=false")
DIFF_SHAPE = (
    "--unified=0",
    "--no-color",
    "--no-ext-diff",
    "--no-textconv",
    "--src-prefix=a/",
    "--dst-prefix=b/",
)


def git(*args: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(ROOT), *args], capture_output=True, text=True, check=False
    )
    if result.returncode:
        raise RuntimeError(result.stderr.strip() or "git command failed")
    return result.stdout


def changed_python_lines(base: str) -> dict[str, set[int]]:
    """Added lines per changed Python file, read from a diff with fixed prefixes.

    The prefixes are pinned here instead of inherited: ``diff.mnemonicprefix``
    (set in a developer's global config) prints ``+++ w/`` and ``diff.noprefix``
    prints ``+++ path``, and a parser that only knows ``+++ b/`` then finds no
    changed file at all and reports a clean tree. An external diff driver
    replaces the whole patch with its own program's output, which is the same
    silent pass by another route, so ``--no-ext-diff`` and ``--no-textconv``
    pin that too. A gate that depends on the reviewer's git configuration is not
    a gate, so the caller fixes the shape it parses rather than accepting every
    shape it might be handed.
    """

    changed = parse_added_lines(git(*QUOTE_PATH_OFF, "diff", *DIFF_SHAPE, base, "--"))
    untracked = git(
        "ls-files", "--others", "--exclude-standard", "-z", "--", "*.py"
    )
    for path in untracked.split("\0"):
        if path.endswith(".py"):
            source = ROOT / path
            if source.is_file():
                changed[path] = set(range(1, len(source.read_text(encoding="utf-8").splitlines()) + 1))
    return _policy_lines(changed)


def parse_added_lines(diff: str) -> dict[str, set[int]]:
    changed: dict[str, set[int]] = {}
    current: str | None = None
    line_numbers: set[int] = set()
    for line in diff.splitlines():
        if line.startswith("+++ b/"):
            current = line[6:]
            line_numbers = changed.setdefault(current, set())
        elif line.startswith("@@") and current is not None:
            match = HUNK_START.match(line)
            if match:
                start = int(match.group(1))
                count = int(match.group(2) or "1")
                line_numbers.update(range(start, start + count))
    return changed


def _policy_lines(changed: dict[str, set[int]]) -> dict[str, set[int]]:
    return {
        path: lines
        for path, lines in changed.items()
        if path.endswith(".py") and path.startswith(POLICY_PREFIX) and lines
    }


def staged_python_lines() -> dict[str, set[int]]:
    """Added lines in the index, which is the content the next commit stores."""
    return _policy_lines(
        parse_added_lines(git(*QUOTE_PATH_OFF, "diff", "--cached", *DIFF_SHAPE, "--"))
    )


def staged_source(path: str) -> str:
    return git("show", f":{path}")


def added_comments(
    path: str, changed_lines: set[int], source: str | None = None
) -> list[tuple[int, str]]:
    if source is None:
        with tokenize.open(ROOT / path) as handle:
            source = handle.read()
    comments: list[tuple[int, str]] = []
    for token in tokenize.tokenize(io.BytesIO(source.encode("utf-8")).readline):
        if token.type != tokenize.COMMENT or token.start[0] not in changed_lines:
            continue
        text = token.string.strip()
        normalized = text[1:].strip().lower()
        if text.startswith("#!") or normalized.startswith(
            ("copyright", "spdx-license-identifier")
        ):
            continue
        comments.append((token.start[0], text))
    return comments


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="origin/main")
    parser.add_argument(
        "--staged",
        action="store_true",
        help="judge the staged index against HEAD instead of a base revision",
    )
    parser.add_argument("--quiet", action="store_true", help="print nothing when passing")
    args = parser.parse_args()
    try:
        if args.staged:
            changed = staged_python_lines()
            staged = {path: staged_source(path) for path in changed}
        else:
            git("rev-parse", "--verify", args.base)
            changed = changed_python_lines(args.base)
            staged = {}
        violations = [
            (path, line, text)
            for path, lines in changed.items()
            for line, text in added_comments(path, lines, staged.get(path))
        ]
    except (
        RuntimeError,
        OSError,
        UnicodeDecodeError,
        tokenize.TokenError,
        IndentationError,
    ) as exc:
        print(f"Python comment policy: ERROR — the check could not run: {exc}", file=sys.stderr)
        return 2
    if violations:
        print("Python comment policy: FAIL — new comments are not allowed in backend/app Python code")
        for path, line, _text in sorted(violations):
            print(
                f"  {path}:{line}: remove the comment; express the invariant in a name, type, or test. "
                "Use a docstring for public API documentation."
            )
        return 1
    if not args.quiet:
        print(f"Python comment policy: PASS — {len(changed)} changed Python files; no new comments")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
