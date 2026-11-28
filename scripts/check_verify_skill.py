#!/usr/bin/env python3
"""Integrity check for the verification map in ``.claude/skills/verify/``.

Three static checks. No app imports, no network, no writes:

1. **Cited repository paths.** A backticked token in ``SKILL.md`` or
   ``features/*.md`` that names a file in this repository must exist. The token
   is resolved against the repository root, then the skill directory, then the
   citing file's directory, because the map writes ``features/README.md``
   relative to the skill from every document it holds. A path in the map that no
   longer exists turns a verification step into an instruction that cannot be
   followed.

2. **Driver coverage.** Every ``.claude/skills/verify/scripts/*.mjs`` driver must
   be named by ``SKILL.md``. A driver that no step launches cannot prove anything,
   and the reverse (a named driver that is gone) is caught by check 1.

3. **Agent-Skills pointers.** ``.agents/skills/verify/SKILL.md`` is what Pi and
   other Agent-Skills hosts discover. It carries no rules of its own: it must
   exist, name the authoritative ``.claude`` document, and that document must
   exist. A pointer to a moved or renamed file sends an agent to instructions
   that are not there, which is silent because nothing else reads it.

Evidence artifacts, routes, UI labels and shell commands are not repository
paths; see :func:`_is_candidate`, which requires a path separator plus a known
source extension so ``counts.json``, ``01-upload-empty.png``, ``/upload``,
``repo/data/...`` and ``.logs/...`` are skipped on purpose.

Every problem names the citing file, the line and the offending path.

Usage:
    python3 scripts/check_verify_skill.py [--repo-root PATH] [-v]

Exit codes: 0 = clean, 1 = problems found, 2 = usage/environment error.
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

SKILL_DIR = ".claude/skills/verify"
SKILL_DOC = f"{SKILL_DIR}/SKILL.md"
FEATURE_GLOB = "features/*.md"
DRIVER_GLOB = "scripts/*.mjs"

# Agent-Skills discovery pointers: (pointer document, authoritative document).
# Pi and other Agent-Skills hosts read the pointer, so it must exist and must
# defer to the ``.claude`` document that owns the rules.
POINTERS = (
    (".agents/skills/verify/SKILL.md", SKILL_DOC),
)

# Source extensions that make a backticked token a repository path. Evidence
# artifacts (.png, .txt, .log, bare .json names without a directory) are not.
SOURCE_EXTENSIONS = frozenset(
    {
        ".css",
        ".db",
        ".html",
        ".js",
        ".json",
        ".lock",
        ".md",
        ".mjs",
        ".ps1",
        ".py",
        ".rs",
        ".sh",
        ".sql",
        ".sqlite3",
        ".toml",
        ".ts",
        ".tsx",
        ".yaml",
        ".yml",
    }
)

# Run evidence is relative to a run directory, not to the repository.
SKIP_PREFIXES = (".logs/", "repo/", "~")

# Characters that mean "this token is a command, a label, a route or a glob".
NON_PATH_CHARS = frozenset(" \t*<>$=\"'`,:;()[]{}|\\")

BACKTICK_TOKEN = re.compile(r"`([^`\n]+)`")
LINE_SUFFIX = re.compile(r":\d[\d,\-]*$")


def _is_candidate(token: str) -> bool:
    """True when a backticked token claims to be a repository path."""
    if "/" not in token:
        return False
    if token.startswith("/") or token.startswith(SKIP_PREFIXES):
        return False
    if token.endswith("/"):
        return False
    if any(character in NON_PATH_CHARS for character in token):
        return False
    return Path(token).suffix in SOURCE_EXTENSIONS


def _resolve(root: Path, source: Path, token: str) -> Path | None:
    """Resolve a cited path from the repo root, the skill dir, or the citing file."""
    for base in (root, root / SKILL_DIR, source.parent):
        candidate = (base / token)
        try:
            resolved = candidate.resolve()
        except OSError:  # pragma: no cover - pathological path
            continue
        if not resolved.is_relative_to(root):
            continue
        if resolved.exists():
            return resolved
    return None


def check_cited_paths(root: Path, docs: list[Path], verbose: bool) -> tuple[list[str], int]:
    problems: list[str] = []
    checked = 0
    for path in docs:
        rel = path.relative_to(root).as_posix()
        for lineno, line in enumerate(
            path.read_text(encoding="utf-8", errors="replace").splitlines(), start=1
        ):
            for match in BACKTICK_TOKEN.finditer(line):
                token = LINE_SUFFIX.sub("", match.group(1).strip())
                if not _is_candidate(token):
                    continue
                checked += 1
                if _resolve(root, path, token) is not None:
                    continue
                problems.append(f"{rel}:{lineno}: cited path missing -> {token}")
                if verbose:
                    print(f"  ! {rel}:{lineno} -> {token}")
    return problems, checked


def check_driver_coverage(root: Path, verbose: bool) -> tuple[list[str], int]:
    """Every verify driver must be named by the skill that launches it."""
    problems: list[str] = []
    skill_doc = root / SKILL_DOC
    if not skill_doc.exists():
        return [f"{SKILL_DOC}: verification skill is missing"], 0
    skill_text = skill_doc.read_text(encoding="utf-8", errors="replace")
    drivers = sorted((root / SKILL_DIR).glob(DRIVER_GLOB))
    for driver in drivers:
        repo_rel = driver.relative_to(root).as_posix()
        skill_rel = f"scripts/{driver.name}"
        if repo_rel in skill_text or skill_rel in skill_text:
            continue
        problems.append(
            f"{SKILL_DOC}: driver {repo_rel} is not referenced by the skill "
            f"(no verification step launches it)"
        )
        if verbose:
            print(f"  ! {SKILL_DOC} does not mention {repo_rel}")
    return problems, len(drivers)


def check_pointers(root: Path, verbose: bool) -> tuple[list[str], int]:
    """Every Agent-Skills pointer must exist and defer to a document that exists."""
    problems: list[str] = []
    for pointer_rel, target_rel in POINTERS:
        pointer = root / pointer_rel
        if not pointer.is_file():
            problems.append(
                f"{pointer_rel}: agent-skills pointer is missing -> {target_rel}"
            )
            if verbose:
                print(f"  ! {pointer_rel} does not exist")
            continue
        if not (root / target_rel).is_file():
            problems.append(
                f"{pointer_rel}: points at {target_rel}, which does not exist"
            )
            if verbose:
                print(f"  ! {pointer_rel} -> {target_rel} (missing)")
            continue
        text = pointer.read_text(encoding="utf-8", errors="replace")
        if target_rel not in text:
            problems.append(
                f"{pointer_rel}: does not name {target_rel}"
            )
            if verbose:
                print(f"  ! {pointer_rel} never names {target_rel}")
    return problems, len(POINTERS)


def verification_docs(root: Path) -> list[Path]:
    """``SKILL.md``, every feature file, and every pointer, in a stable order."""
    docs: list[Path] = []
    skill_doc = root / SKILL_DOC
    if skill_doc.exists():
        docs.append(skill_doc)
    docs.extend(sorted((root / SKILL_DIR).glob(FEATURE_GLOB)))
    docs.extend(
        pointer
        for pointer in (root / pointer_rel for pointer_rel, _ in POINTERS)
        if pointer.is_file()
    )
    return docs


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--repo-root", default=".", help="repository root (default: cwd)")
    parser.add_argument("-v", "--verbose", action="store_true")
    args = parser.parse_args()

    root = Path(args.repo_root).resolve()
    skill_root = root / SKILL_DIR
    if not skill_root.is_dir():
        print(f"error: {skill_root} is not a directory", file=sys.stderr)
        return 2

    docs = verification_docs(root)
    path_problems, tokens = check_cited_paths(root, docs, args.verbose)
    driver_problems, drivers = check_driver_coverage(root, args.verbose)
    pointer_problems, pointers = check_pointers(root, args.verbose)

    print(f"checked {len(docs)} verification-map document(s) in {root}")
    print(f"  cited repo paths ........ {len(path_problems)} problem(s) ({tokens} path(s))")
    print(f"  driver coverage ......... {len(driver_problems)} problem(s) ({drivers} driver(s))")
    print(f"  agent-skills pointers ... {len(pointer_problems)} problem(s) ({pointers} pointer(s))")

    problems = path_problems + driver_problems + pointer_problems
    for problem in problems:
        print(f"- {problem}")

    if problems:
        print(
            "\nFAIL: the verification map cites a path or driver that does not "
            "exist, or an agent-skills pointer does not defer to it; fix the map "
            "or the moved file."
        )
        return 1
    print("\nPASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
