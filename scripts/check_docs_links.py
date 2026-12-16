#!/usr/bin/env python3
"""Read-only documentation check: links, cited repo paths, section refs.

Four checks, all purely static (no imports of app code, no network, no writes):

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

3. **Bare ``§N`` self-references** — in :data:`SELF_SECTION_DOCS` (the document
   map), ``§N`` without a file name means "a section of this file". A
   renumbering that misses one of those references produces a citation to a
   section that does not exist, which no link check can see.

4. **``<file>.md §N`` cross-document section references** — in
   :data:`PATH_CHECKED_DOCS` plus the skill/agent instructions under
   ``.claude/skills/**/*.md`` and ``.claude/agents/*.md``, a citation that names
   a Markdown file and a section number must point at a file that exists and at
   one of *its* numbered headings. The whole number is compared, so ``§4.6.999``
   is still wrong when ``§4`` exists. Fenced code blocks are content and are
   skipped; inline code spans are checked, because a backticked citation is
   exactly how these files cite sections. Both plain ``<file>.md §N`` and
   ``[<file>.md](path) §N`` forms are read; a bare ``§N`` without a file name is
   left to check 3 so this check never guesses an owner.

5. **Citations to paths Git does not track** — a relative link, or a backticked
   evidence path under :data:`LOCAL_EVIDENCE_PREFIXES`, that resolves only
   because this checkout has it on disk passes locally and breaks in a clean
   checkout or on CI. The file may exist and still be the wrong citation, so
   this check asks Git, not the filesystem. Directory-only mentions (``.logs/``)
   are the documented convention for where runs live and are not citations; a
   token naming a specific file is.

6. **Pinned dependency versions quoted in prose** — the ``github.com/egoist/mygo``
   version in :data:`DEPENDENCY_PINS` is the only source of truth. A Markdown
   file that writes that version out must write the pinned one; a stale literal
   is invisible to every other check and drifts on each upgrade. A line that
   records a historical version on purpose ends with ``allow-mygo-version``.

7. **Retired host terms in current-state docs** — the Tauri/Rust shell retired
   at #653. Current-state documents must not describe it as the active host;
   lines inside a historical section or carrying a historical qualifier stay
   allowed, while a stale claim such as ``Tauri invoke`` or ``lib.rs`` fails.

This is the documentation gate in ``docs/TEST_GATE.md``. ``scripts/verify.sh docs``
runs it locally, and the CI `plan` job runs the same verifier mode.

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

RETIRED_HOST_DOCS = PATH_CHECKED_DOCS + ("docs/UI_DESIGN_SPEC.md",)
RETIRED_HOST_PATTERN = re.compile(r"\bTauri\b|\blib\.rs\b|src-tauri|\bRust\b")
HISTORICAL_MARKER = re.compile(
    r"历史|归档|退役|迁移|时期|时代|当时|原先|前身|旧|不再|换成|取代|退场|曾|"
    r"[Hh]istorical|retired|SUPERSEDED|ARCHIVED|[Ll]egacy"
)
HISTORICAL_HEADING = re.compile(
    r"^#{1,6}\s+.*(?:历史|归档|退役|迁移前|[Hh]istorical|SUPERSEDED|ARCHIVED)"
)
MARKDOWN_HEADING = re.compile(r"^(#{1,6})\s+")

# The map refers to its own sections as bare "§N"; a renumber that misses one of
# those references is invisible to the link check. Only check files whose bare
# ``§N`` always means itself.
SELF_SECTION_DOCS = ("docs/README.md",)

# Skill/agent instructions quote normative sections by file name. They are
# checked in addition to PATH_CHECKED_DOCS, because a stale section number there
# silently points a reviewer at a rule that no longer exists.
FILE_SECTION_GLOBS = (".claude/skills/**/*.md", ".claude/agents/*.md")

SECTION_HEADING = re.compile(r"^##\s+(\d+)\.")
ANY_HEADING_NUMBER = re.compile(r"^#{1,6}\s+(\d+(?:\.\d+)*)(?:\.|\s|$)")
LINK_SECTION_REF = re.compile(
    r"!?\[[^\]]*\]\((?P<target>[^)\s]+?\.md)(?:#[^)\s]*)?(?:\s+\"[^\"]*\")?\)"
    r"\s*§(?P<sec>\d+(?:\.\d+)*)"
)
PLAIN_SECTION_REF = re.compile(
    r"(?P<file>[\w./-]+\.md)(?P<closers>[`)\]]*)(?P<gap>[ \t]*)§(?P<sec>\d+(?:\.\d+)*)"
)
URL_PREFIXES = ("#", "http://", "https://", "mailto:", "file:")
BARE_SECTION_REF = re.compile(r"§(\d+(?:\.\d+)*)")
QUALIFIED_BY_FILE = re.compile(r"\.md[`)\]]*\s*$")
FENCE = re.compile(r"^\s*(```|~~~)")
FENCE_OPEN = re.compile(r"^\s*(?P<marker>`{3,}|~{3,}).*$")
LINK = re.compile(r"!?\[[^\]]*\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)")
INLINE_CODE = re.compile(r"`[^`\n]+`")
BACKTICK_TOKEN = re.compile(r"`([^`\n]+)`")
CODE_PATH = re.compile(r"^[\w./-]+\.(py|ts|tsx|rs|json|sh|toml|sql|md|ps1|css|html)$")
LINE_SUFFIX = re.compile(r":\d[\d,\-]*$")

LOCAL_EVIDENCE_PREFIXES = (".alma/", ".logs/")
DEPENDENCY_PINS = (("mygo", "desktop/go.mod", re.compile(r"github\.com/egoist/mygo\s+(v[^\s#]+)")),)
MYGO_QUOTE = re.compile(r"mygo\s*@?\s*(v\d+\.\d+\.\d+(?:-[0-9A-Za-z.\-]+)?)")
MYGO_ESCAPE = "allow-mygo-version"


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


def tracked_paths(root: Path) -> frozenset[str]:
    """Repository-relative paths Git tracks, as posix strings."""
    try:
        out = subprocess.run(
            ["git", "ls-files", "-z"],
            cwd=root,
            capture_output=True,
            text=True,
            check=True,
        ).stdout
    except (OSError, subprocess.CalledProcessError) as exc:
        raise SystemExit(f"error: cannot list tracked paths via git: {exc}")
    return frozenset(entry for entry in out.split("\0") if entry)


def _is_tracked(tracked: frozenset[str], rel: str, is_dir: bool) -> bool:
    if is_dir:
        prefix = rel.rstrip("/") + "/"
        return any(path.startswith(prefix) for path in tracked)
    return rel in tracked


def _resolve_inside(root: Path, source: Path, target: str) -> tuple[str, bool] | None:
    """Repo-relative posix path and directory flag, or None when outside the repo."""
    candidate = (source.parent / target).resolve()
    try:
        rel = candidate.relative_to(root)
    except ValueError:
        return None
    return rel.as_posix(), candidate.is_dir()


def evidence_citation(token: str) -> str | None:
    """The evidence file a backticked token names, or ``None``.

    A trailing slash names the directory the convention documents, and a
    ``<run-id>``-style marker is a template rather than a citation. Neither is a
    path a reader could open, so neither is reported.
    """
    cleaned = token
    while cleaned.startswith("./"):
        cleaned = cleaned[2:]
    if not cleaned.startswith(LOCAL_EVIDENCE_PREFIXES):
        return None
    if cleaned.endswith("/"):
        return None
    if any(marker in cleaned for marker in ("<", ">", "*")):
        return None
    return LINE_SUFFIX.sub("", cleaned)


def check_untracked_citations(
    root: Path, files: list[Path], tracked: frozenset[str], verbose: bool
) -> list[str]:
    """Citations that resolve only because this checkout has the file on disk."""
    problems: list[str] = []
    for path in files:
        rel = path.relative_to(root)
        text = path.read_text(encoding="utf-8", errors="replace")
        visible = strip_code(text).splitlines()
        for lineno, line in enumerate(visible, start=1):
            for match in LINK.finditer(line):
                target = match.group(1).strip()
                if not target or target.startswith(URL_PREFIXES):
                    continue
                cleaned = target.split("#", 1)[0].split("?", 1)[0]
                if not cleaned:
                    continue
                resolved = _resolve_inside(root, path, cleaned)
                if resolved is None:
                    continue
                target_rel, is_dir = resolved
                if not (root / target_rel).exists():
                    continue
                if _is_tracked(tracked, target_rel, is_dir):
                    continue
                problems.append(
                    f"{rel}:{lineno}: link to untracked path -> {target} "
                    f"(exists here, breaks in a clean checkout)"
                )
                if verbose:
                    print(f"  ! {rel}:{lineno} -> {target} (untracked)")

    for rel in evidence_checked_docs(root):
        path = root / rel
        text = path.read_text(encoding="utf-8", errors="replace")
        for lineno, line in enumerate(text.splitlines(), start=1):
            for match in BACKTICK_TOKEN.finditer(line):
                token = match.group(1).strip()
                cited = evidence_citation(token)
                if cited is None or _is_tracked(tracked, cited, False):
                    continue
                problems.append(
                    f"{rel}:{lineno}: cites untracked evidence -> {token} "
                    f"(no reader in a clean checkout can follow it)"
                )
                if verbose:
                    print(f"  ! {rel}:{lineno} -> {token} (untracked evidence)")
    return problems


def evidence_checked_docs(root: Path) -> list[str]:
    """Current-state docs plus the skill instructions that cite evidence."""
    docs = [rel for rel in PATH_CHECKED_DOCS if (root / rel).exists()]
    for prefix in (".claude/skills", ".claude/agents", ".agents/skills"):
        base = root / prefix
        if not base.is_dir():
            continue
        docs.extend(sorted(path.relative_to(root).as_posix() for path in base.glob("**/*.md")))
    seen: list[str] = []
    for rel in docs:
        if rel not in seen:
            seen.append(rel)
    return seen


def check_dependency_pins(root: Path, files: list[Path], verbose: bool) -> list[str]:
    """Versions quoted in prose must equal the pin its manifest declares."""
    pins: list[tuple[str, str]] = []
    for _name, manifest, declaration in DEPENDENCY_PINS:
        path = root / manifest
        if not path.exists():
            continue
        found = declaration.search(path.read_text(encoding="utf-8", errors="replace"))
        if found is None:
            continue
        pins.append((found.group(1), manifest))

    problems: list[str] = []
    for path in files:
        rel = path.relative_to(root)
        text = path.read_text(encoding="utf-8", errors="replace")
        for lineno, line in enumerate(text.splitlines(), start=1):
            if MYGO_ESCAPE in line:
                continue
            for pinned, manifest in pins:
                for match in MYGO_QUOTE.finditer(line):
                    if match.group(1) == pinned:
                        continue
                    problems.append(
                        f"{rel}:{lineno}: mygo {match.group(1)} != {pinned} ({manifest}); "
                        f"add {MYGO_ESCAPE} when the old version is history"
                    )
                    if verbose:
                        print(f"  ! {rel}:{lineno} -> {match.group(1)} != {pinned}")
    return problems


def strip_fences(text: str) -> list[str]:
    """Drop fenced code blocks, keeping line numbers and inline code.

    A closing fence must reuse the opening marker character and be at least as
    long as it, so a ```` block that contains ``` lines is not cut short.
    """
    kept: list[str] = []
    open_marker = ""
    for line in text.splitlines():
        stripped = line.strip()
        if open_marker:
            if (
                len(stripped) >= len(open_marker)
                and set(stripped) == {open_marker[0]}
            ):
                open_marker = ""
            kept.append("")
            continue
        match = FENCE_OPEN.match(line)
        if match:
            open_marker = match.group("marker")
            kept.append("")
            continue
        kept.append(line)
    return kept


def resolve_section_target(
    source: Path, root: Path, target: str, *, from_link: bool
) -> Path | None:
    """Resolve a cited ``<file>.md`` to an existing file inside the repo.

    Markdown link targets are relative to the linking file only; plain-text
    citations may also be written repo-relative. Anything resolving outside the
    repository is treated as missing so a citation cannot escape the checkout.
    """
    cleaned = target.split("#", 1)[0].split("?", 1)[0].strip()
    if not cleaned or cleaned.startswith(URL_PREFIXES):
        return None
    name = Path(cleaned)
    candidates: list[Path] = []
    if name.is_absolute():
        candidates.append(name)
    elif from_link or "/" not in cleaned:
        candidates.append(source.parent / cleaned)
        if not from_link:
            candidates.append(root / cleaned)
    else:
        candidates.extend((root / cleaned, source.parent / cleaned))
    for candidate in candidates:
        if candidate.is_file() and candidate.resolve().is_relative_to(root):
            return candidate.resolve()
    return None


def file_section_docs(root: Path) -> list[str]:
    """Documents whose ``<file>.md §N`` citations are validated."""
    docs = list(PATH_CHECKED_DOCS)
    for pattern in FILE_SECTION_GLOBS:
        for path in sorted(root.glob(pattern)):
            rel = path.relative_to(root).as_posix()
            if rel not in docs:
                docs.append(rel)
    return docs


def section_numbers(path: Path) -> set[str]:
    """Fully qualified section numbers of a Markdown file (``4.6.1`` style)."""
    numbers: set[str] = set()
    for line in strip_fences(path.read_text(encoding="utf-8", errors="replace")):
        match = ANY_HEADING_NUMBER.match(line)
        if match:
            numbers.add(match.group(1))
    return numbers


def check_file_section_refs(root: Path, verbose: bool) -> list[str]:
    """``<file>.md §N`` citations must name a real file and a real section."""
    problems: list[str] = []
    cache: dict[Path, set[str]] = {}
    docs = file_section_docs(root)
    for rel in docs:
        path = root / rel
        if not path.exists():
            problems.append(f"{rel}: document listed for section checking does not exist")
            continue
        for lineno, line in enumerate(
            strip_fences(path.read_text(encoding="utf-8", errors="replace")), start=1
        ):
            refs: list[tuple[str, str, bool]] = []
            remainder = line
            for match in LINK_SECTION_REF.finditer(line):
                refs.append((match.group("target"), match.group("sec"), True))
                start, end = match.span()
                remainder = remainder[:start] + " " * (end - start) + remainder[end:]
            for match in PLAIN_SECTION_REF.finditer(remainder):
                refs.append((match.group("file"), match.group("sec"), False))
            for target, sec, from_link in refs:
                resolved = resolve_section_target(path, root, target, from_link=from_link)
                if resolved is None:
                    problems.append(
                        f"{rel}:{lineno}: section ref target missing -> {target} §{sec}"
                    )
                    if verbose:
                        print(f"  ! {rel}:{lineno} -> {target} §{sec} (missing file)")
                    continue
                if resolved not in cache:
                    cache[resolved] = section_numbers(resolved)
                own = cache[resolved]
                if sec in own:
                    continue
                shown = resolved.relative_to(root).as_posix()
                problems.append(
                    f"{rel}:{lineno}: §{sec} is not a section of {shown} "
                    f"(has {', '.join('§' + s for s in sorted(own))})"
                )
                if verbose:
                    print(f"  ! {rel}:{lineno} -> {shown} §{sec}")
    return problems


def check_self_section_refs(root: Path, verbose: bool) -> list[str]:
    """Bare ``§N`` in a self-referencing document must name one of its sections."""
    problems: list[str] = []
    for rel in SELF_SECTION_DOCS:
        path = root / rel
        if not path.exists():
            continue
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        own = {m.group(1) for line in lines if (m := SECTION_HEADING.match(line))}
        for lineno, line in enumerate(lines, start=1):
            for match in BARE_SECTION_REF.finditer(line):
                prefix = line[: match.start()]
                if QUALIFIED_BY_FILE.search(prefix):
                    continue  # "<file>.md §N" names another document's section
                ref = match.group(1)
                if ref.split(".", 1)[0] in own:
                    continue
                problems.append(
                    f"{rel}:{lineno}: §{ref} is not a section of this file "
                    f"(has {', '.join('§' + s for s in sorted(own, key=int))})"
                )
                if verbose:
                    print(f"  ! {rel}:{lineno} -> §{ref}")
    return problems


def check_retired_host_terms(root: Path, verbose: bool) -> list[str]:
    """Current-state docs must not describe the retired Tauri/Rust host."""
    problems: list[str] = []
    for relative in RETIRED_HOST_DOCS:
        path = root / relative
        if not path.is_file():
            continue
        skip_level: int | None = None
        in_fence = False
        for lineno, line in enumerate(
            path.read_text(encoding="utf-8", errors="replace").splitlines(), start=1
        ):
            if FENCE.match(line):
                in_fence = not in_fence
                continue
            if in_fence:
                continue
            heading = MARKDOWN_HEADING.match(line)
            if heading:
                level = len(heading.group(1))
                if skip_level is not None and level <= skip_level:
                    skip_level = None
                if skip_level is None and HISTORICAL_HEADING.match(line):
                    skip_level = level
                    continue
            if skip_level is not None:
                continue
            match = RETIRED_HOST_PATTERN.search(line)
            if match and not HISTORICAL_MARKER.search(line):
                problems.append(
                    f"{relative}:{lineno}: retired host term '{match.group(0)}' "
                    "in a current-state document; update the claim or move it under "
                    "a historical section"
                )
                if verbose:
                    print(f"  ! {relative}:{lineno} -> {match.group(0)}")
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
    tracked = tracked_paths(root)
    link_problems = check_links(root, files, args.verbose)
    path_problems = check_cited_paths(root, args.verbose)
    untracked_problems = check_untracked_citations(root, files, tracked, args.verbose)
    pin_problems = check_dependency_pins(root, files, args.verbose)
    section_problems = check_self_section_refs(root, args.verbose)
    file_section_problems = check_file_section_refs(root, args.verbose)
    retired_problems = check_retired_host_terms(root, args.verbose)
    section_docs = file_section_docs(root)

    print(f"checked {len(files)} tracked Markdown files in {root}")
    print(f"  relative links .......... {len(link_problems)} problem(s)")
    print(f"  cited repo paths ........ {len(path_problems)} problem(s) "
          f"({len(PATH_CHECKED_DOCS)} documents)")
    print(f"  untracked citations ..... {len(untracked_problems)} problem(s)")
    print(f"  dependency pins ......... {len(pin_problems)} problem(s)")
    print(f"  self section refs ....... {len(section_problems)} problem(s) "
          f"({len(SELF_SECTION_DOCS)} document(s))")
    print(f"  file section refs ....... {len(file_section_problems)} problem(s) "
          f"({len(section_docs)} documents)")
    print(f"  retired host terms ...... {len(retired_problems)} problem(s) "
          f"({len(RETIRED_HOST_DOCS)} documents)")

    all_problems = (
        link_problems
        + path_problems
        + untracked_problems
        + pin_problems
        + section_problems
        + file_section_problems
        + retired_problems
    )
    for problem in all_problems:
        print(f"- {problem}")

    if all_problems:
        print("\nFAIL: fix the items above, or document why the citation is historical.")
        return 1
    print("\nPASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
