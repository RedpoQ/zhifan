#!/usr/bin/env python3
"""Read-only documentation check: relative links and cited repo paths.

Two checks, both purely static (no imports of app code, no network, no writes):

1. **Relative Markdown links** — every ``[text](target)`` / ``![alt](target)``
   that points inside the repository must resolve to an existing path.
   Absolute URLs, ``mailto:`` and pure ``#anchor`` targets are skipped.
   Fenced code blocks and inline code spans are skipped, because sample
   Markdown there is content, not a link.

2. **Cited repository paths in ACTIVE docs** — a backticked token such as
   ``backend/app/services/model_access.py`` must exist on disk. Only the
   documents that claim to describe the current state are checked
   (:data:`PATH_CHECKED_DOCS`); historical reports, UX snapshots, archived
   product drafts and the append-only decision log are expected to cite paths
   that no longer exist, and must not be "fixed" to silence this check.

This is a maintenance aid, not a gate. It is not wired into CI and adds no
pass/fail power to docs/TEST_GATE.md.

Usage:
    python3 scripts/check_docs_links.py [--repo-root PATH] [-v]

Exit codes: 0 = clean, 1 = problems found, 2 = usage/environment error.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path

# Documents that claim to describe the current state. Cited repo paths in these
# must exist; everything else may cite historical paths on purpose.
PATH_CHECKED_DOCS = (
    "README.md",
    "AGENTS.md",
    "CLAUDE.md",
    "docs/README.md",
    "docs/HANDOFF.md",
    "docs/PRODUCT_CHARTER.md",
    "docs/PRD.md",
    "docs/CURRENT_PRODUCT_SCOPE.md",
    "docs/ARCHITECTURE_CONTRACT.md",
    "docs/ARCHITECTURE_GATE.md",
    "docs/TEST_GATE.md",
    "docs/REVIEW_POLICY.md",
    "docs/GIT_WORKFLOW.md",
    "docs/ACTIVE_DEVELOPMENT_ROADMAP.md",
    "docs/UX_BASELINE.md",
    "docs/LEARNING_MODEL_V1.md",
    "docs/DESKTOP_IPC_PROTOCOL.md",
    "docs/EXPLAINER_HTML_EXPORT.md",
    "docs/DIAGNOSTIC_LOGS.md",
    "docs/DEVELOPMENT_ENVIRONMENT.md",
)

REPO_PREFIXES = ("backend/", "frontend/", "docs/", "scripts/", "design/", "data/")
FENCE = re.compile(r"^\s*(```|~~~)")
LINK = re.compile(r"!?\[[^\]]*\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)")
INLINE_CODE = re.compile(r"`[^`\n]+`")
BACKTICK_TOKEN = re.compile(r"`([^`\n]+)`")
CODE_PATH = re.compile(r"^[\w./-]+\.(py|ts|tsx|rs|json|sh|toml|sql|md|ps1|css|html)$")
LINE_SUFFIX = re.compile(r":\d[\d,\-]*$")


def tracked_markdown(root: Path) -> list[Path]:
    """Markdown files Git knows about, plus untracked-but-not-ignored ones.

    ``--others --exclude-standard`` keeps work-in-progress docs in scope while
    still skipping ignored trees (``node_modules``, ``.logs``, build output).
    """
    try:
        out = subprocess.run(
            ["git", "ls-files", "--cached", "--others", "--exclude-standard", "*.md"],
            cwd=root,
            capture_output=True,
            text=True,
            check=True,
        ).stdout
    except (OSError, subprocess.CalledProcessError) as exc:  # pragma: no cover
        raise SystemExit(f"error: cannot list tracked Markdown via git: {exc}")
    return [root / line for line in out.splitlines() if line]


def strip_code(text: str) -> str:
    """Drop fenced blocks and inline code spans, preserving line count."""
    kept: list[str] = []
    in_fence = False
    for line in text.splitlines():
        if FENCE.match(line):
            in_fence = not in_fence
            kept.append("")
            continue
        kept.append("" if in_fence else INLINE_CODE.sub("", line))
    return "\n".join(kept)


def check_links(root: Path, files: list[Path], verbose: bool) -> list[str]:
    problems: list[str] = []
    for path in files:
        text = path.read_text(encoding="utf-8", errors="replace")
        raw_lines = text.splitlines()
        visible = strip_code(text).splitlines()
        for lineno, line in enumerate(visible, start=1):
            for match in LINK.finditer(line):
                target = match.group(1).strip()
                if not target or target.startswith(("#", "http://", "https://", "mailto:", "file:")):
                    continue
                cleaned = target.split("#", 1)[0].split("?", 1)[0]
                if not cleaned:
                    continue
                if not (path.parent / cleaned).exists():
                    rel = path.relative_to(root)
                    source = raw_lines[lineno - 1] if lineno <= len(raw_lines) else ""
                    problems.append(f"{rel}:{lineno}: broken link -> {target}  | {source.strip()[:90]}")
                    if verbose:
                        print(f"  ! {rel}:{lineno} -> {target}")
    return problems


def check_cited_paths(root: Path, verbose: bool) -> list[str]:
    problems: list[str] = []
    for rel in PATH_CHECKED_DOCS:
        path = root / rel
        if not path.exists():
            problems.append(f"{rel}: document listed for path checking does not exist")
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        for lineno, line in enumerate(text.splitlines(), start=1):
            for match in BACKTICK_TOKEN.finditer(line):
                token = match.group(1).strip()
                if not token.startswith(REPO_PREFIXES):
                    continue
                if "*" in token or "<" in token or token.endswith("/"):
                    continue
                if not CODE_PATH.match(LINE_SUFFIX.sub("", token)):
                    continue
                candidate = LINE_SUFFIX.sub("", token)
                if not (root / candidate).exists():
                    problems.append(f"{rel}:{lineno}: cited path missing -> {token}")
                    if verbose:
                        print(f"  ! {rel}:{lineno} -> {token}")
    return problems


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--repo-root", default=".", help="repository root (default: cwd)")
    parser.add_argument("-v", "--verbose", action="store_true")
    args = parser.parse_args()

    root = Path(args.repo_root).resolve()
    if not (root / ".git").exists():
        print(f"error: {root} is not a Git repository", file=sys.stderr)
        return 2

    files = tracked_markdown(root)
    link_problems = check_links(root, files, args.verbose)
    path_problems = check_cited_paths(root, args.verbose)

    print(f"checked {len(files)} tracked Markdown files in {root}")
    print(f"  relative links .......... {len(link_problems)} problem(s)")
    print(f"  cited repo paths ........ {len(path_problems)} problem(s) "
          f"({len(PATH_CHECKED_DOCS)} documents)")

    for problem in link_problems + path_problems:
        print(f"- {problem}")

    if link_problems or path_problems:
        print("\nFAIL: fix the items above, or document why the citation is historical.")
        return 1
    print("\nPASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
