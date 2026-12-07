"""Shared contract for the Architecture Gate (v1).

The gate is static: it parses Python sources with the standard library
``ast`` and never imports, executes, or connects to the application.

Every detector follows the same shape so a new rule does not invent a new
protocol:

* ``detect_<rule>(root: Path) -> list[Violation]`` is pure. ``root`` is the
  directory that contains the ``app`` package (``backend/`` here).
* A rule ships with a negative test that points the same function at a
  synthetic tree under ``tmp_path`` and proves it fails on an injected
  violation. A rule without that test is not a gate.
* ``Violation.key`` is the stable identity compared against the baseline;
  ``path:line`` is for humans and may move. Keys must survive unrelated edits.
* ``assert_no_unexpected`` fails on a violation missing from the baseline and
  on a baseline entry that is no longer detected, so the allowlist can only
  shrink.

Static limits, which the gate must not be described as covering: SQL assembled
at runtime, imports produced through ``importlib``/``__import__``/``exec``,
code generated before commit, and behavior selected by configuration.
"""

from __future__ import annotations

import ast
import json
import re
from dataclasses import dataclass
from pathlib import Path


BASELINE_PATH = Path(__file__).with_name("architecture_baseline.json")


@dataclass(frozen=True)
class Violation:
    """One rule failure. ``key`` is stable; ``path`` and ``line`` are for humans."""

    rule: str
    key: str
    path: str
    line: int
    detail: str

    def render(self) -> str:
        return f"{self.path}:{self.line} {self.detail}"


def backend_root() -> Path:
    """The directory that contains the ``app`` package."""
    return Path(__file__).resolve().parents[1]


def iter_modules(root: Path, package: str = "app") -> list[tuple[str, Path]]:
    """Return ``(dotted module, path)`` for every Python file in ``package``."""
    base = root / package
    return [
        (".".join(path.relative_to(root).with_suffix("").parts), path)
        for path in sorted(base.rglob("*.py"))
    ]


def parse(path: Path) -> ast.Module:
    return ast.parse(path.read_text(encoding="utf-8"), filename=str(path))


def string_constants(tree: ast.AST) -> list[tuple[str, int]]:
    """Every string literal outside a docstring, with its source line.

    F-strings are folded to their literal segments: a literal table name next
    to an interpolated value stays visible, a fully interpolated one does not.
    The segments are not reported a second time on their own.
    """
    docstrings: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            body = getattr(node, "body", [])
            if body:
                first = body[0]
                if (
                    isinstance(first, ast.Expr)
                    and isinstance(first.value, ast.Constant)
                    and isinstance(first.value.value, str)
                ):
                    docstrings.add(id(first.value))
    joined_parts: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.JoinedStr):
            joined_parts.update(id(part) for part in node.values)
    constants: list[tuple[str, int]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            if id(node) not in docstrings and id(node) not in joined_parts:
                constants.append((node.value, node.lineno))
        elif isinstance(node, ast.JoinedStr):
            literal = "".join(
                part.value
                for part in node.values
                if isinstance(part, ast.Constant) and isinstance(part.value, str)
            )
            constants.append((literal, node.lineno))
    return constants


# SQLite accepts comments in place of whitespace and a conflict clause after
# INSERT/UPDATE. A quoted identifier may close directly against the next token.
_SQL_RUN = r"(?:\s|/\*(?:[^*]|\*(?!/))*\*/|--[^\n]*(?:\n|$))+"
_QUOTED_NAME = (
    r'"(?:[^"]|"")*"'
    r"|'(?:[^']|'')*'"
    r"|`(?:[^`]|``)*`"
    r"|\[[^\]]*\]"
)
_SCHEMA = (
    rf"(?:[A-Za-z_][A-Za-z0-9_]*|{_QUOTED_NAME})"
    rf"(?:{_SQL_RUN})?\.(?:{_SQL_RUN})?"
)


def sql_write_pattern(table: str) -> re.Pattern[str]:
    """Match literal SQLite DML against one named table."""
    table = re.escape(table)
    bare = rf"{table}(?![A-Za-z0-9_])"
    quoted = rf'''(?:"{table}"(?!")|'{table}'(?!')|`{table}`(?!`)|\[{table}\](?!\]))'''
    target = rf"(?:{_SQL_RUN}(?:{_SCHEMA})?{bare}|(?:{_SQL_RUN})?(?:{_SCHEMA})?{quoted})"
    return re.compile(
        rf"\b(?:"
        rf"(?P<insert>INSERT){_SQL_RUN}(?:OR{_SQL_RUN}[A-Za-z]+{_SQL_RUN})?INTO"
        rf"|(?P<replace>REPLACE){_SQL_RUN}INTO"
        rf"|(?P<update>UPDATE)(?:{_SQL_RUN}OR{_SQL_RUN}[A-Za-z]+)?"
        rf"|(?P<delete>DELETE){_SQL_RUN}FROM"
        rf"){target}",
        re.IGNORECASE | re.DOTALL,
    )


def load_baseline(path: Path = BASELINE_PATH) -> dict[str, dict[str, str]]:
    return json.loads(path.read_text(encoding="utf-8"))


def assert_no_unexpected(
    rule: str,
    violations: list[Violation],
    baseline: dict[str, dict[str, str]],
) -> None:
    """Fail on a new violation, or on a baseline entry that is now stale."""
    allowed = baseline.get(rule, {})
    found = {violation.key: violation for violation in violations}
    new = [violation for key, violation in found.items() if key not in allowed]
    stale = [key for key in allowed if key not in found]
    problems: list[str] = []
    if new:
        problems.append(
            "new violations (fix the code, or justify the entry in architecture_baseline.json):"
        )
        problems.extend(
            f"  {violation.render()}"
            for violation in sorted(new, key=lambda item: (item.path, item.line))
        )
    if stale:
        problems.append("baseline entries that are no longer detected (remove them):")
        problems.extend(f"  {key}" for key in sorted(stale))
    if problems:
        raise AssertionError(f"{rule} failed:\n" + "\n".join(problems))
