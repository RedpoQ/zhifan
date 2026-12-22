"""Shared source-scanning helpers for the Learning UI architecture gates.

These helpers are static: they read text and never import, execute or build the
frontend. Comments are blanked while preserving line numbers so a comment that
explains a rule neither satisfies nor fails it.
"""

from __future__ import annotations

from pathlib import Path

FRONTEND_SUFFIXES = frozenset({".ts", ".tsx"})


def strip_frontend_comments(text: str) -> str:
    """Blank ``//`` and ``/* ... */`` comments while keeping string literals."""
    kept: list[str] = []
    index = 0
    length = len(text)
    while index < length:
        char = text[index]
        following = text[index + 1] if index + 1 < length else ""
        if char in "'\"`":
            quote = char
            kept.append(char)
            index += 1
            while index < length:
                current = text[index]
                kept.append(current)
                if current == "\\" and index + 1 < length:
                    kept.append(text[index + 1])
                    index += 2
                    continue
                index += 1
                if current == quote:
                    break
            continue
        if char == "/" and following == "/":
            while index < length and text[index] != "\n":
                kept.append(" ")
                index += 1
            continue
        if char == "/" and following == "*":
            kept.append("  ")
            index += 2
            while index < length and not (
                text[index] == "*" and index + 1 < length and text[index + 1] == "/"
            ):
                kept.append("\n" if text[index] == "\n" else " ")
                index += 1
            kept.append("  ")
            index += 2
            continue
        kept.append(char)
        index += 1
    return "".join(kept)


def is_test_path(path: Path) -> bool:
    return ".test." in path.name or ".spec." in path.name


def frontend_files(
    repository_root: Path, prefixes: tuple[str, ...]
) -> list[tuple[str, Path]]:
    """Non-test frontend source files under the given repository prefixes."""
    found: list[tuple[str, Path]] = []
    for prefix in prefixes:
        base = repository_root / prefix
        if not base.is_dir():
            continue
        candidates = [base] if base.is_file() else sorted(base.rglob("*"))
        for path in candidates:
            if not path.is_file() or path.suffix not in FRONTEND_SUFFIXES:
                continue
            if is_test_path(path):
                continue
            found.append((path.relative_to(repository_root).as_posix(), path))
    return sorted(found)


def line_for_offset(text: str, offset: int) -> int:
    return text.count("\n", 0, offset) + 1
