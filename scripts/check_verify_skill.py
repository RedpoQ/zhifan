#!/usr/bin/env python3
"""Integrity check for the verification maps under ``.claude/skills/``.

Two maps exist and both are checked: the browser map (``verify``) and the
desktop map (``verify-zhifan-desktop``). Each is one *skill root* with its own
document, feature files, drivers and Agent-Skills pointer. Three shared static
checks run per root; the desktop map adds the status vocabulary, and the
browser map adds its Feature Map entry contract. No app imports, no network, no
writes:

1. **Cited repository paths.** A backticked token in ``SKILL.md`` or
   ``features/*.md`` that names a file in this repository must exist. The token
   is resolved against the repository root, then the skill directory, then the
   citing file's directory, because a map writes ``features/README.md`` relative
   to the skill from every document it holds. A path in the map that no longer
   exists turns a verification step into an instruction that cannot be followed.

2. **Driver coverage.** Every driver in the root's driver globs must be named by
   that root's ``SKILL.md``. A driver that no step launches cannot prove
   anything, and the reverse (a named driver that is gone) is caught by check 1.

3. **Agent-Skills pointers.** ``.agents/skills/<name>/SKILL.md`` is what Pi and
   other Agent-Skills hosts discover. It carries no rules of its own: it must
   exist, name the authoritative ``.claude`` document, and that document must
   exist. A pointer to a moved or renamed file sends an agent to instructions
   that are not there, which is silent because nothing else reads it.

4. **Status vocabulary** (desktop map only). Every backticked status word in
   ``features/*.md`` must come from :data:`DESKTOP_STATUS_WORDS`. A self-made
   status (``DONE``, ``OK``, ``PASS``) makes the map unreadable for anything that
   keys on it, and the nightly batch reads those statuses to decide what is
   already covered.

5. **Browser Map entries** (``verify`` map only). Every feature declares
   ``entry_linux``: either a repository command that runs on pure Linux, or
   ``none`` with ``entry_linux_reason``. A runnable Linux entry must not point
   at a desktop script, and its ``verify_case`` anchor must live in the driver
   that entry launches (the shared browser journey suite or the named driver).
   A feature with no Linux entry may keep the paired desktop ``entry_wsl`` /
   ``entry_windows`` plus a ``desktop/`` anchor; it cannot mix the two.

Evidence artifacts, routes, UI labels and shell commands are not repository
paths; see :func:`_is_candidate`, which requires a path separator plus a known
source extension so ``counts.json``, ``01-upload-empty.png``, ``/upload``,
``repo/data/...`` and ``.logs/...`` are skipped on purpose.

Every problem names the citing file, the line and the offending path or word.

Usage:
    python3 scripts/check_verify_skill.py [--repo-root PATH] [--root NAME] [-v]

``--root`` accepts a skill name (``verify``) or a skill directory
(``.claude/skills/verify``) and may be repeated; the default checks every root.

Exit codes: 0 = clean, 1 = problems found, 2 = usage/environment error.
"""

from __future__ import annotations

import argparse
import re
import shlex
import sys
from dataclasses import dataclass
from pathlib import Path

FEATURE_GLOB = "features/*.md"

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

# A status word is upper case, single spaced: ``IMPLEMENTED``, ``NOT RUN``.
# Environment variables (``ZHIFAN_PYTHON_PATH``, ``$DISPLAY``) and shell
# fragments carry an underscore or a ``$`` and therefore never match.
STATUS_WORD = re.compile(r"[A-Z][A-Z ]*")

# The desktop map's statuses are read by the nightly batch and by reviewers, so
# they come from one list. Adding a status means adding it here and to
# ``features/README.md``'s status table, which is the only place it is defined.
DESKTOP_STATUS_WORDS = frozenset(
    {"IMPLEMENTED", "VERIFIED", "PARTIAL", "NOT RUN", "BLOCKED"}
)


@dataclass(frozen=True)
class SkillRoot:
    """One verification map: its directory, drivers, pointers and status words."""

    directory: str
    #: ``(pointer document, authoritative document)`` pairs.
    pointers: tuple[tuple[str, str], ...]
    #: Globs, relative to the skill directory, that name a launchable driver.
    #: Helper modules under ``scripts/lib/`` are not drivers.
    driver_globs: tuple[str, ...]
    #: Fixed status words for ``features/*.md``, or ``None`` to skip the check.
    status_vocabulary: frozenset[str] | None = None

    @property
    def name(self) -> str:
        return Path(self.directory).name

    @property
    def document(self) -> str:
        return f"{self.directory}/SKILL.md"


SKILL_ROOTS = (
    SkillRoot(
        directory=".claude/skills/verify",
        pointers=((".agents/skills/verify/SKILL.md", ".claude/skills/verify/SKILL.md"),),
        driver_globs=("scripts/*.mjs",),
    ),
    SkillRoot(
        directory=".claude/skills/verify-zhifan-desktop",
        pointers=(
            (
                ".agents/skills/verify-zhifan-desktop/SKILL.md",
                ".claude/skills/verify-zhifan-desktop/SKILL.md",
            ),
        ),
        driver_globs=("scripts/*.mjs", "scripts/drive/*.mjs"),
        status_vocabulary=DESKTOP_STATUS_WORDS,
    ),
)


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


def _resolve(root: Path, skill: SkillRoot, source: Path, token: str) -> Path | None:
    """Resolve a cited path from the repo root, the skill dir, or the citing file."""
    for base in (root, root / skill.directory, source.parent):
        candidate = base / token
        try:
            resolved = candidate.resolve()
        except OSError:  # pragma: no cover - pathological path
            continue
        if not resolved.is_relative_to(root):
            continue
        if resolved.exists():
            return resolved
    return None


def verification_docs(root: Path, skill: SkillRoot) -> list[Path]:
    """``SKILL.md``, every feature file, and every pointer, in a stable order."""
    docs: list[Path] = []
    skill_doc = root / skill.document
    if skill_doc.exists():
        docs.append(skill_doc)
    docs.extend(sorted((root / skill.directory).glob(FEATURE_GLOB)))
    docs.extend(
        pointer
        for pointer in (root / pointer_rel for pointer_rel, _ in skill.pointers)
        if pointer.is_file()
    )
    return docs


def check_cited_paths(
    root: Path, skill: SkillRoot, verbose: bool
) -> tuple[list[str], int]:
    problems: list[str] = []
    checked = 0
    for path in verification_docs(root, skill):
        rel = path.relative_to(root).as_posix()
        for lineno, line in enumerate(
            path.read_text(encoding="utf-8", errors="replace").splitlines(), start=1
        ):
            for match in BACKTICK_TOKEN.finditer(line):
                token = LINE_SUFFIX.sub("", match.group(1).strip())
                if not _is_candidate(token):
                    continue
                checked += 1
                if _resolve(root, skill, path, token) is not None:
                    continue
                problems.append(f"{rel}:{lineno}: cited path missing -> {token}")
                if verbose:
                    print(f"  ! {rel}:{lineno} -> {token}")
    return problems, checked


def check_driver_coverage(
    root: Path, skill: SkillRoot, verbose: bool
) -> tuple[list[str], int]:
    """Every driver in the root's globs must be named by its ``SKILL.md``."""
    problems: list[str] = []
    skill_doc = root / skill.document
    if not skill_doc.exists():
        return [f"{skill.document}: verification skill is missing"], 0
    skill_text = skill_doc.read_text(encoding="utf-8", errors="replace")
    drivers: list[Path] = []
    for driver_glob in skill.driver_globs:
        drivers.extend((root / skill.directory).glob(driver_glob))
    drivers = sorted(set(drivers))
    for driver in drivers:
        repo_rel = driver.relative_to(root).as_posix()
        skill_rel = driver.relative_to(root / skill.directory).as_posix()
        if repo_rel in skill_text or skill_rel in skill_text:
            continue
        problems.append(
            f"{skill.document}: driver {repo_rel} is not referenced by the skill "
            f"(no verification step launches it)"
        )
        if verbose:
            print(f"  ! {skill.document} does not mention {repo_rel}")
    return problems, len(drivers)


def check_pointers(
    root: Path, skill: SkillRoot, verbose: bool
) -> tuple[list[str], int]:
    """Every Agent-Skills pointer must exist and defer to a document that exists."""
    problems: list[str] = []
    for pointer_rel, target_rel in skill.pointers:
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
            problems.append(f"{pointer_rel}: does not name {target_rel}")
            if verbose:
                print(f"  ! {pointer_rel} never names {target_rel}")
    return problems, len(skill.pointers)


def check_status_words(
    root: Path, skill: SkillRoot, verbose: bool
) -> tuple[list[str], int]:
    """Every status word in ``features/*.md`` must come from the fixed list."""
    vocabulary = skill.status_vocabulary
    if not vocabulary:
        return [], 0
    problems: list[str] = []
    checked = 0
    for path in sorted((root / skill.directory).glob(FEATURE_GLOB)):
        rel = path.relative_to(root).as_posix()
        for lineno, line in enumerate(
            path.read_text(encoding="utf-8", errors="replace").splitlines(), start=1
        ):
            for match in BACKTICK_TOKEN.finditer(line):
                token = match.group(1).strip()
                if not STATUS_WORD.fullmatch(token):
                    continue
                checked += 1
                if token in vocabulary:
                    continue
                problems.append(
                    f"{rel}:{lineno}: status word '{token}' is not one of "
                    f"{', '.join(sorted(vocabulary))}"
                )
                if verbose:
                    print(f"  ! {rel}:{lineno} -> {token}")
    return problems, checked


TICK = chr(96)
FEATURE_METADATA = re.compile(
    r"^\s*-\s*" + re.escape(TICK) + r"(entry_linux|entry_linux_reason|entry_wsl|entry_windows|verify_case|desktop_case)"
    + re.escape(TICK) + r":\s*" + re.escape(TICK) + r"([^\x60]+)"
    + re.escape(TICK) + r"\s*$"
)

SCRIPT_SUFFIXES = frozenset({".mjs", ".py", ".sh", ".ps1"})
COMMAND_WRAPPERS = {
    "scripts/backend-python.sh": "backend",
    "scripts/frontend-node.sh": "frontend",
}
BROWSER_JOURNEY_SCRIPT = "scripts/verify-backend-flow.sh"
BROWSER_JOURNEY_DRIVERS = frozenset(
    {
        ".claude/skills/verify/scripts/drive-browser.mjs",
        ".claude/skills/verify/scripts/lib/journey.mjs",
    }
)


def _entry_scripts(root: Path, tokens: list[str]) -> tuple[list[str], list[str]]:
    """Resolve the scripts a Feature Map entry command launches.

    Wrapper scripts (``scripts/frontend-node.sh`` and ``scripts/backend-python.sh``)
    change cwd before exec, so a script argument after them resolves under the
    frontend/backend directory instead of the repository root. Unknown script-like
    tokens are returned as missing so a renamed entry script cannot hide behind
    an existing wrapper.
    """
    cwd = Path(".")
    resolved: list[str] = []
    missing: list[str] = []
    for token in tokens:
        if token in {"bash", "sh", "node", "pwsh", "pwsh.exe", "python", "python3"}:
            continue
        if token.startswith("-"):
            continue
        if "=" in token and "/" not in token.split("=", 1)[0] and Path(token).suffix not in SCRIPT_SUFFIXES:
            continue
        normalized = token.replace("\\", "/")
        found: str | None = None
        bases = (cwd, Path(".")) if cwd != Path(".") else (Path("."),)
        for base in bases:
            candidate = (base / normalized) if base != Path(".") else Path(normalized)
            if (root / candidate).is_file():
                found = candidate.as_posix()
                break
        if found is None:
            if "/" in normalized or Path(normalized).suffix in SCRIPT_SUFFIXES:
                missing.append(token)
            continue
        resolved.append(found)
        cwd = Path(COMMAND_WRAPPERS.get(found, "."))
    return resolved, missing


def _check_case(root: Path, case: str, rel: str, problems: list[str]) -> str | None:
    if "#" not in case:
        problems.append(f"{rel}: verify_case must be path#case-name")
        return None
    case_path, marker = case.split("#", 1)
    source = root / case_path
    if not source.is_file():
        problems.append(f"{rel}: verify_case source missing -> {case_path}")
        return None
    if not marker:
        problems.append(f"{rel}: verify_case marker is empty")
        return None
    if marker not in source.read_text(encoding="utf-8", errors="replace"):
        problems.append(f"{rel}: verify_case marker missing -> {marker}")
        return None
    return case_path


def _validate_entry_command(
    root: Path, rel: str, field: str, command: str, problems: list[str]
) -> list[str]:
    try:
        tokens = shlex.split(command)
    except ValueError as exc:
        problems.append(f"{rel}: invalid {field} command: {exc}")
        return []
    scripts, missing = _entry_scripts(root, tokens)
    for token in missing:
        problems.append(f"{rel}: {field} script missing -> {token}")
    if not scripts:
        problems.append(f"{rel}: {field} names no repository script")
    return scripts


def check_feature_entries(root: Path, skill: SkillRoot, verbose: bool) -> tuple[list[str], int]:
    if skill.name != "verify":
        return [], 0
    problems: list[str] = []
    paths = sorted(path for path in (root / skill.directory).glob(FEATURE_GLOB) if path.name != "README.md")
    for path in paths:
        rel = path.relative_to(root).as_posix()
        text = path.read_text(encoding="utf-8", errors="replace")
        fields: dict[str, str] = {}
        for lineno, line in enumerate(text.splitlines(), start=1):
            match = FEATURE_METADATA.match(line)
            if not match:
                continue
            key, value = match.groups()
            if key in fields:
                problems.append(f"{rel}:{lineno}: duplicate {key} entry")
            fields[key] = value
        if "entry_linux" not in fields:
            problems.append(f"{rel}: missing required Feature Map field entry_linux")
            continue
        entry_linux = fields["entry_linux"]
        desktop_fields = [key for key in ("entry_wsl", "entry_windows") if key in fields]
        if entry_linux != "none":
            if desktop_fields and not fields.get("desktop_case"):
                problems.append(
                    f"{rel}: entry_linux is runnable, so entry_wsl/entry_windows must not duplicate a desktop entry"
                )
            scripts = _validate_entry_command(root, rel, "entry_linux", entry_linux, problems)
            for script in scripts:
                if script.startswith("desktop/") or script.endswith(".ps1"):
                    problems.append(
                        f"{rel}: entry_linux must run on Linux; desktop script belongs to verify-zhifan-desktop -> {script}"
                    )
            case = fields.get("verify_case")
            if not case:
                problems.append(f"{rel}: missing required Feature Map field verify_case")
            else:
                source = _check_case(root, case, rel, problems)
                if source and scripts:
                    if BROWSER_JOURNEY_SCRIPT in scripts:
                        if source not in BROWSER_JOURNEY_DRIVERS:
                            problems.append(
                                f"{rel}: verify_case source {source} is not a browser journey driver ({', '.join(sorted(BROWSER_JOURNEY_DRIVERS))})"
                            )
                    else:
                        drivers = [s for s in scripts if s not in COMMAND_WRAPPERS]
                        if not drivers or source not in drivers:
                            problems.append(
                                f"{rel}: verify_case source {source} does not match entry_linux driver ({', '.join(drivers) or 'none'})"
                            )
        elif not fields.get("entry_linux_reason"):
            problems.append(f"{rel}: entry_linux is none but entry_linux_reason is missing")
        if "desktop_case" in fields and (not desktop_fields or entry_linux == "none"):
            problems.append(f"{rel}: desktop_case requires both Linux and desktop entries")
        if desktop_fields:
            for key in ("entry_wsl", "entry_windows"):
                if key not in fields:
                    problems.append(f"{rel}: missing required Feature Map field {key}")
                else:
                    _validate_entry_command(root, rel, key, fields[key], problems)
            field = "verify_case" if entry_linux == "none" else "desktop_case"
            if not fields.get(field):
                problems.append(f"{rel}: missing required Feature Map field {field}")
            else:
                source = _check_case(root, fields[field], rel, problems)
                if source and not source.startswith("desktop/"):
                    problems.append(f"{rel}: desktop verify_case source must be under desktop/ -> {source}")
        elif entry_linux == "none" and "verify_case" in fields:
            _check_case(root, fields["verify_case"], rel, problems)
        if verbose:
            print(f"  {'✓' if not any(rel in problem for problem in problems) else '!'} {rel}")
    return problems, len(paths)


class UnknownRoot(ValueError):
    """``--root`` named a skill root this checker does not know."""


def select_roots(selected: list[str]) -> list[SkillRoot]:
    """The requested skill roots, or every root when nothing was requested."""
    if not selected:
        return list(SKILL_ROOTS)
    known = {root.name: root for root in SKILL_ROOTS}
    known.update({root.directory: root for root in SKILL_ROOTS})
    roots: list[SkillRoot] = []
    for name in selected:
        skill = known.get(name.rstrip("/"))
        if skill is None:
            choices = ", ".join(root.name for root in SKILL_ROOTS)
            raise UnknownRoot(f"unknown skill root {name!r} (known: {choices})")
        if skill not in roots:
            roots.append(skill)
    return roots


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--repo-root", default=".", help="repository root (default: cwd)")
    parser.add_argument(
        "--root",
        action="append",
        default=[],
        metavar="NAME",
        help=(
            "check one skill root by name or directory (repeatable; "
            f"default: {', '.join(root.name for root in SKILL_ROOTS)})"
        ),
    )
    parser.add_argument("-v", "--verbose", action="store_true")
    args = parser.parse_args()

    root = Path(args.repo_root).resolve()
    if not root.is_dir():
        print(f"error: {root} is not a directory", file=sys.stderr)
        return 2

    try:
        selected = select_roots(args.root)
    except UnknownRoot as error:
        print(f"error: {error}", file=sys.stderr)
        return 2

    problems: list[str] = []
    for skill in selected:
        skill_root = root / skill.directory
        if not skill_root.is_dir():
            problems.append(f"{skill.directory}: verification skill root is missing")
            print(f"== {skill.directory}\n  (missing)")
            continue

        docs = verification_docs(root, skill)
        path_problems, tokens = check_cited_paths(root, skill, args.verbose)
        driver_problems, drivers = check_driver_coverage(root, skill, args.verbose)
        pointer_problems, pointers = check_pointers(root, skill, args.verbose)
        status_problems, status_words = check_status_words(root, skill, args.verbose)
        feature_problems, feature_maps = check_feature_entries(root, skill, args.verbose)

        print(f"== {skill.directory}")
        print(f"checked {len(docs)} verification-map document(s) in {root}")
        print(f"  cited repo paths ........ {len(path_problems)} problem(s) ({tokens} path(s))")
        print(f"  driver coverage ......... {len(driver_problems)} problem(s) ({drivers} driver(s))")
        print(f"  agent-skills pointers ... {len(pointer_problems)} problem(s) ({pointers} pointer(s))")
        if skill.status_vocabulary:
            print(
                f"  status words ............ {len(status_problems)} problem(s) "
                f"({status_words} status word(s))"
            )
        if skill.name == "verify":
            print(f"  feature entries ......... {len(feature_problems)} problem(s) ({feature_maps} map(s))")
        problems.extend(path_problems)
        problems.extend(driver_problems)
        problems.extend(pointer_problems)
        problems.extend(status_problems)
        problems.extend(feature_problems)

    for problem in problems:
        print(f"- {problem}")

    if problems:
        print(
            "\nFAIL: a verification map cites a path or driver that does not "
            "exist, an agent-skills pointer does not defer to it, or a status word "
            "is outside the fixed list; fix the map or the moved file."
        )
        return 1
    print("\nPASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
