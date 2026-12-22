#!/usr/bin/env python3
"""Choose deterministic validation from a Git change surface.

This module only plans. It never starts tests, installs dependencies, or writes
repository files. ``scripts/verify.sh`` executes the returned plan, and CI calls
the same script so local and remote selection cannot drift.

Policy lives in ``docs/TEST_GATE.md``. When a path is unknown, a shared boundary
changes, or Git cannot establish a trustworthy base, the planner chooses the
full Tier 2 plan rather than guessing.
"""
from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from fnmatch import fnmatchcase
from pathlib import Path


@dataclass(frozen=True)
class ValidationTool:
    """A path pattern whose only job is to select, run, or check validation.

    ``pattern`` is an ``fnmatch`` glob matched against the repository-relative
    path, where ``*`` also spans ``/``. ``tests`` are backend-relative regression
    tests that must run with the tool.
    """

    pattern: str
    tests: tuple[str, ...]


# Regression tests a validation-tooling change runs unless its table row narrows
# them: the planner's own harness decides whether any of the rest is honest.
BASELINE_VALIDATION_TESTS = (
    "tests/test_verification_plan.py",
    "tests/test_verify_script.py",
)

# Validation tools use their own regression tests. Every pattern uses fnmatchcase.
# Build and runtime scripts use the full or desktop gate.
VALIDATION_TOOLS = (
    ValidationTool("scripts/verify*.sh", BASELINE_VALIDATION_TESTS),
    ValidationTool(
        "scripts/verify-real-flow.py",
        (*BASELINE_VALIDATION_TESTS, "tests/test_verify_real_flow_script.py"),
    ),
    ValidationTool(
        "scripts/verify-folder-import.py",
        (*BASELINE_VALIDATION_TESTS, "tests/test_verify_folder_import_script.py"),
    ),
    ValidationTool(
        "scripts/soak-real-flow.py",
        (*BASELINE_VALIDATION_TESTS, "tests/test_soak_real_flow_script.py"),
    ),
    # The six-scenario harness benchmark needs a live gateway and a real runtime,
    # so this lane checks the arithmetic it does over recorded rows instead. The
    # run itself stays a manual measurement, described in the report it feeds.
    ValidationTool(
        "scripts/harness-benchmark.py",
        (*BASELINE_VALIDATION_TESTS, "tests/test_harness_benchmark_script.py"),
    ),
    # The desktop journey driver runs on Windows against the portable package, so
    # this lane cannot execute it. Its card-identity and today-queue verdicts are
    # pure and carry their own regression tests (#597); the ten-step journey
    # itself stays a Windows acceptance run in `docs/DESKTOP_VERIFICATION.md`.
    ValidationTool(
        "scripts/verify-desktop-cua.py",
        (*BASELINE_VALIDATION_TESTS, "tests/test_verify_desktop_cua_script.py"),
    ),
    ValidationTool("scripts/dev-backend.sh", ("tests/test_dev_loop_entrypoints.py",)),
    ValidationTool("scripts/agent-handoff.sh", ("tests/test_dev_loop_scripts.py",)),
    ValidationTool("scripts/pr-body.sh", ("tests/test_dev_loop_scripts.py",)),
    ValidationTool("scripts/task-brief.sh", ("tests/test_dev_loop_scripts.py",)),
    ValidationTool("scripts/verification-evidence.py", BASELINE_VALIDATION_TESTS),
    ValidationTool("scripts/plan-verification.py", BASELINE_VALIDATION_TESTS),
    ValidationTool("scripts/backend-python.sh", BASELINE_VALIDATION_TESTS),
    ValidationTool("scripts/frontend-node.sh", BASELINE_VALIDATION_TESTS),
    ValidationTool("scripts/worktree-*.sh", (*BASELINE_VALIDATION_TESTS, "tests/test_worktree_audit.py")),
    ValidationTool(
        "scripts/with-accept-port.sh",
        (*BASELINE_VALIDATION_TESTS, "tests/test_with_accept_port.py"),
    ),
    ValidationTool("scripts/pr-health.sh", ("tests/test_pr_health.py",)),
    ValidationTool("scripts/pr-merge-gate.sh", ("tests/test_pr_merge_gate.py",)),
    ValidationTool("scripts/pr-preflight.sh", ("tests/test_pr_preflight.py",)),
    ValidationTool("scripts/integrate-batch.sh", (*BASELINE_VALIDATION_TESTS, "tests/test_integrate_batch.py")),
    ValidationTool("scripts/agent-resume.py", ("tests/test_agent_resume.py",)),
    ValidationTool("scripts/check_migration_numbers.py", ("tests/test_migration_number_check.py",)),
    ValidationTool(
        "scripts/ci/coach/*",
        (*BASELINE_VALIDATION_TESTS, "tests/test_coach_judge.py"),
    ),
    ValidationTool(
        "scripts/ci/offline-teaching-eval.py",
        (*BASELINE_VALIDATION_TESTS, "tests/test_offline_teaching_eval_ci.py"),
    ),
    ValidationTool(
        "scripts/ci/live-model-teaching-eval.py",
        (*BASELINE_VALIDATION_TESTS, "tests/test_live_model_teaching_eval.py"),
    ),
    ValidationTool(
        "scripts/ci/visualization-l3-eval.py",
        (*BASELINE_VALIDATION_TESTS, "tests/test_visualization_l3_eval.py"),
    ),
    ValidationTool(
        "scripts/ci/learning-ui-l3-eval.py",
        (*BASELINE_VALIDATION_TESTS, "tests/test_learning_ui_l3_eval.py"),
    ),
    ValidationTool("scripts/ci/*", (*BASELINE_VALIDATION_TESTS, "tests/test_ci_cleanup_workspaces.py")),
    ValidationTool("scripts/perf/*", BASELINE_VALIDATION_TESTS),
    ValidationTool(
        "scripts/check_verify_skill.py",
        ("tests/test_verify_skill_check.py",),
    ),
    ValidationTool(
        "scripts/drive",
        ("tests/test_drive_feature_entries.py", "tests/test_drive_preview_and_errors.py"),
    ),
    ValidationTool(
        "scripts/drive.py",
        ("tests/test_drive_feature_entries.py", "tests/test_drive_preview_and_errors.py"),
    ),
    ValidationTool(
        "scripts/check_browse.py",
        ("tests/test_check_browse.py",),
    ),
    ValidationTool(
        "scripts/check_docs_links.py",
        ("tests/test_docs_links_check.py",),
    ),
    ValidationTool(
        "scripts/check_doc_drift.py",
        ("tests/test_doc_drift_check.py",),
    ),
    ValidationTool(
        "scripts/doc_drift_baseline.json",
        ("tests/test_doc_drift_check.py",),
    ),
    ValidationTool(
        "scripts/check_new_python_comments.py",
        ("tests/test_new_python_comments_check.py",),
    ),
    ValidationTool(
        "scripts/tighten_g11_baseline.py",
        ("tests/test_architecture_gate_file_size.py",),
    ),
    ValidationTool(
        ".githooks/*",
        ("tests/test_new_python_comments_check.py", "tests/test_pre_commit_hook.py"),
    ),
)
# Changes to CI execution require a full run of the gate they affect.
CI_GATE_FILES = {
    ".github/actions/setup-backend-runtime/action.yml",
    "docs/TEST_GATE.md",
    "scripts/backend-python.sh",
    "scripts/check_verify_skill.py",
    "scripts/frontend-node.sh",
    "scripts/plan-verification.py",
    "scripts/verify.sh",
}
CI_GATE_PREFIXES = (".github/workflows/", "scripts/ci/")

VALIDATION_EXACT = {
    ".gitignore",
    ".github/actions/setup-backend-runtime/action.yml",
    "backend/tests/test_verification_plan.py",
    "backend/tests/test_verify_script.py",
    "backend/tests/test_verify_skill_check.py",
    "docs/TEST_GATE.md",
}
VALIDATION_PREFIXES = (
    ".github/workflows/",
    # Skills that state or drive how a change is verified are validation tooling
    # even though they live under a docs prefix: `zhifan-change-verification` and
    # the two verification maps (browser and desktop), plus their Agent-Skills
    # pointers (#227, #374). Every other skill carries instructions only.
    ".claude/skills/zhifan-change-verification/",
    ".agents/skills/zhifan-change-verification/",
    ".claude/skills/verify/",
    ".claude/skills/verify-zhifan-desktop/",
    ".agents/skills/verify/",
    ".agents/skills/verify-zhifan-desktop/",
)
DOCS_PREFIXES = (
    "docs/",
    ".claude/skills/",
    ".claude/agents/",
    ".agents/skills/",
)
BACKEND_FULL_PREFIXES = (
    "backend/app/core/",
    "backend/app/services/agent/",
    "backend/app/storage/",
    "backend/tests/fixtures/",
    "backend/tests/support/",
)
BACKEND_FULL_EXACT = {
    "backend/.python-version",
    "backend/app/api/router.py",
    "backend/app/ipc_worker.py",
    "backend/app/main.py",
    "backend/app/models/schemas.py",
    "backend/app/services/__init__.py",
    "backend/pyproject.toml",
    "backend/tests/architecture_baseline.json",
    "backend/tests/architecture_gate_support.py",
    "backend/tests/conftest.py",
    "backend/tests/env_isolation.py",
    "backend/tests/historical_performance.py",
    "backend/tests/legacy_review_fixtures.py",
    "backend/tests/model_support.py",
}
BACKEND_FULL_SERVICES = {
    "action_session_service.py",
    "answer_service.py",
    "artifact_service.py",
    "backup_service.py",
    "learning_unit_service.py",
    "question_service.py",
    "review_task_service.py",
    "study_thread_coaching.py",
    "study_thread_service.py",
}
BACKEND_INTEGRATION_PREFIXES = (
    "backend/app/api/documents.py",
    "backend/app/api/learning_units.py",
    "backend/app/services/document_",
    "backend/app/services/learning_unit_",
)
BACKEND_INTEGRATION_EXACT = {
    "backend/tests/ai_learning_server.py",
    "backend/tests/reading_server.py",
}
FRONTEND_FULL_PREFIXES = (
    "frontend/src/components/ui/",
    "frontend/src/lib/clients/",
    "frontend/src/routes/",
    "frontend/src/styles/",
    "frontend/src/test/",
)
FRONTEND_FULL_EXACT = {
    ".node-version",
    "frontend/package.json",
    "frontend/package-lock.json",
    "frontend/tsconfig.json",
    "frontend/tsconfig.app.json",
    "frontend/tsconfig.node.json",
    "frontend/vite.config.ts",
    "frontend/vitest.config.ts",
    "frontend/src/lib/api.ts",
    "frontend/src/lib/desktop-api.ts",
    "frontend/src/lib/transport.ts",
    "frontend/src/test/setup.ts",
}
# Backend tests that read a frontend file as *text* pin a cross-boundary contract
# the import graph cannot see (#227). Editing the frontend side must run them:
# otherwise a frontend-only PR skips the backend job, stays green, and only the
# post-merge main run finds the mismatch. PR #308 deleted
# ``OPENUI_COMPONENT_NAMES`` and exactly this happened.
BACKEND_TESTS_PINNED_TO_FRONTEND = {
    "frontend/src/lib/workspace/openui/catalog.ts": (
        "tests/test_openui_catalog_consistency.py",
    ),
}
BACKEND_TESTS_PINNED_TO_DOCS = {
    "docs/architecture/AGENT_RUN_LIFECYCLE.md": (
        "tests/test_agent_run_lifecycle_properties.py",
    ),
}
BACKEND_TESTS_PINNED_TO_DESKTOP_SCRIPTS = (
    ("desktop/scripts/*.ps1", ("tests/test_verify_windows_page_probe.py",)),
    ("desktop/scripts/verify-windows-vm-journey.ps1", ("tests/test_verify_windows_vm.py",)),
    ("desktop/scripts/windows-vm/*.ps1", ("tests/test_verify_windows_vm.py",)),
    ("desktop/scripts/page-probe-criteria.js", ("tests/test_verify_windows_page_probe.py",)),
    ("desktop/scripts/verify-windows.sh", ("tests/test_verify_windows_journey_args.py",)),
)
# Markdown the application ships or a test freezes belongs to the backend surface,
# not to documentation. A README describes its directory, so it stays
# documentation wherever it sits.
BACKEND_ASSET_PREFIXES = (
    "backend/app/",
    "backend/tests/fixtures/",
)
GENERIC_STEMS = {
    "__init__",
    "api",
    "constants",
    "database",
    "helpers",
    "index",
    "main",
    "models",
    "repositories",
    "repository",
    "route",
    "routes",
    "schema",
    "schemas",
    "service",
    "setup",
    "store",
    "types",
    "utils",
    "wiring",
}


@dataclass(frozen=True)
class VerificationPlan:
    changed_paths: tuple[str, ...]
    run_docs: bool = True
    run_backend: bool = False
    backend_scope: str = "none"
    backend_tests: tuple[str, ...] = ()
    run_frontend: bool = False
    frontend_scope: str = "none"
    frontend_tests: tuple[str, ...] = ()
    run_desktop: bool = False
    fallback: bool = False
    reason: str = ""

    def render(self) -> str:
        backend_gates = "once" if self.run_backend else "none"
        lines = [
            f"changed_count={len(self.changed_paths)}",
            f"changed_paths={','.join(self.changed_paths)}",
            "run_docs=true" if self.run_docs else "run_docs=false",
            "run_backend=true" if self.run_backend else "run_backend=false",
            f"backend_scope={self.backend_scope}",
            f"backend_tests={','.join(self.backend_tests)}",
            f"backend_architecture_gates={backend_gates}",
            "run_frontend=true" if self.run_frontend else "run_frontend=false",
            f"frontend_scope={self.frontend_scope}",
            f"frontend_tests={','.join(self.frontend_tests)}",
            "run_desktop=true" if self.run_desktop else "run_desktop=false",
            "fallback=true" if self.fallback else "fallback=false",
            f"reason={self.reason}",
        ]
        return "\n".join(lines)


#: Paths whose change can break the Go host. A gate-definition change escalates
#: everything else to full, but the host build only answers a question that a
#: host-surface change can ask. `verify.sh desktop` runs `go vet ./...`,
#: `go test ./...` and the Windows cross-build, and a frontend break is already
#: caught by the full frontend stage, which runs the same `npm run build`.
#: Nightly and tag runs still set the flag themselves.
DESKTOP_SURFACE_PREFIXES = ("desktop/",)
DESKTOP_SURFACE_FILES = frozenset(
    {
        "frontend/package.json",
        "frontend/package-lock.json",
        "frontend/vite.config.ts",
        "frontend/vitest.config.ts",
    }
)


def _touches_desktop_surface(changed: tuple[str, ...]) -> bool:
    for path in changed:
        if path in DESKTOP_SURFACE_FILES:
            return True
        if path.startswith(DESKTOP_SURFACE_PREFIXES):
            return True
        if path.startswith("frontend/tsconfig") or path.startswith("frontend/index.html"):
            return True
    return False


def _full_plan(
    changed_paths: tuple[str, ...], reason: str, *, run_desktop: bool = True
) -> VerificationPlan:
    return VerificationPlan(
        changed_paths=changed_paths,
        run_backend=True,
        backend_scope="full",
        run_frontend=True,
        frontend_scope="full",
        run_desktop=run_desktop,
        fallback=True,
        reason=reason,
    )


def _git(root: Path, *args: str) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(
        ["git", *args],
        cwd=root,
        capture_output=True,
        check=False,
    )


def _changed_paths(root: Path, base: str) -> tuple[tuple[str, ...], str | None]:
    verified = _git(root, "rev-parse", "--verify", f"{base}^{{commit}}")
    if verified.returncode != 0:
        return (), f"invalid base revision: {base}"
    ancestor = _git(root, "merge-base", "--is-ancestor", base, "HEAD")
    if ancestor.returncode != 0:
        return (), f"base is not an ancestor of HEAD: {base}"

    diff = _git(root, "diff", "--name-only", "-z", "--no-renames", base, "--")
    if diff.returncode != 0:
        return (), "git diff could not establish the change surface"
    untracked = _git(root, "ls-files", "--others", "--exclude-standard", "-z")
    if untracked.returncode != 0:
        return (), "git could not list untracked files"

    paths = {
        os.fsdecode(item)
        for item in (diff.stdout + untracked.stdout).split(b"\0")
        if item
    }
    ordered = tuple(sorted(paths))
    if not ordered:
        return (), "no changes to validate against the requested base"
    if any("\n" in path or "\r" in path or "," in path for path in ordered):
        return ordered, "changed path cannot be represented safely in the plan"
    if len(ordered) > 80:
        return ordered, "change surface exceeds the safe targeted-selection limit"
    return ordered, None


def _is_docs(path: str) -> bool:
    if path.startswith(DOCS_PREFIXES):
        return True
    if not path.endswith(".md"):
        return False
    if Path(path).name == "README.md":
        return True
    return not path.startswith(BACKEND_ASSET_PREFIXES)


def _validation_tests(path: str) -> tuple[str, ...] | None:
    """Regression tests this validation-tooling path requires, or ``None``.

    ``None`` means the path is not validation tooling and is classified by the
    rest of the planner. This is the only place the validation table is consulted.
    """
    if path == "scripts/verify-backend-flow.sh" or path.startswith(".claude/skills/verify/scripts/"):
        return (*BASELINE_VALIDATION_TESTS, "tests/test_browser_journey_contract.py")
    if path in VALIDATION_EXACT or path.startswith(VALIDATION_PREFIXES):
        return BASELINE_VALIDATION_TESTS
    for tool in VALIDATION_TOOLS:
        if fnmatchcase(path, tool.pattern):
            return tool.tests
    return None


def _desktop_script_pins(path: str) -> tuple[str, ...]:
    """Backend tests a desktop path owes because one of them reads it as text.

    The same cross-boundary contract as ``BACKEND_TESTS_PINNED_TO_FRONTEND``
    (#751): without this pin a ``desktop/scripts/*.ps1``-only change plans
    ``run_desktop=true`` with ``backend_scope=none``, so the test that guards the
    page-probe criteria never runs -- the same shape as #540's G11/G13 collection
    gap. The desktop stage builds the host, which never reads those strings. The
    pattern covers every script in that directory because the pin is one cheap
    test and a probe that moves to a sibling script must not take its guard away;
    a script reached by an exact name is pinned by that name.
    """
    if not path.startswith("desktop/"):
        return ()
    pinned: list[str] = []
    for pattern, tests in BACKEND_TESTS_PINNED_TO_DESKTOP_SCRIPTS:
        if fnmatchcase(path, pattern):
            pinned.extend(tests)
    return tuple(pinned)


def _backend_full(path: str) -> bool:
    if path in BACKEND_FULL_EXACT or path.startswith(BACKEND_FULL_PREFIXES):
        return True
    if path.startswith("backend/tests/test_architecture_gate_") and path.endswith(".py"):
        return True
    return path.startswith("backend/app/services/") and Path(path).name in BACKEND_FULL_SERVICES


def _backend_integration(path: str) -> bool:
    return path in BACKEND_INTEGRATION_EXACT or path.startswith(BACKEND_INTEGRATION_PREFIXES)


def _frontend_full(path: str) -> bool:
    return path in FRONTEND_FULL_EXACT or path.startswith(FRONTEND_FULL_PREFIXES)


def _test_files(root: Path, prefix: str) -> tuple[Path, ...]:
    base = root / prefix
    if not base.exists():
        return ()
    return tuple(
        sorted(
            path
            for path in base.rglob("*")
            if path.is_file()
            and (path.name.endswith(".test.ts") or path.name.endswith(".test.tsx"))
        )
    )


def _backend_tests(root: Path) -> tuple[Path, ...]:
    base = root / "backend" / "tests"
    if not base.exists():
        return ()
    return tuple(sorted(path for path in base.rglob("test_*.py") if path.is_file()))


def _relative(path: Path, root: Path, prefix: str) -> str:
    return path.relative_to(root / prefix).as_posix()


def _domain(stem: str) -> str:
    return re.sub(
        r"_(?:api|client|processor|repository|service|store|schema)s?$",
        "",
        stem,
    )


def _select_backend(
    root: Path,
    production: tuple[str, ...],
    explicit_tests: set[str],
    validation_tests: frozenset[str],
) -> tuple[str, tuple[str, ...], str | None]:
    if any(_backend_full(path) for path in production):
        return "full", (), "shared backend boundary changed"
    if len(production) > 8:
        return "full", (), "too many backend modules changed for safe targeting"

    candidates = set(explicit_tests)
    candidates.update(
        test for test in validation_tests if (root / "backend" / test).is_file()
    )
    if production:
        test_files = _backend_tests(root)
        contents = {
            path: path.read_text(encoding="utf-8", errors="ignore")
            for path in test_files
        }
        for changed in production:
            stem = Path(changed).stem
            domain = _domain(stem)
            if stem in GENERIC_STEMS or domain in GENERIC_STEMS:
                return "full", (), f"generic backend module changed: {changed}"
            mention = re.compile(rf"(?<![A-Za-z0-9_]){re.escape(stem)}(?![A-Za-z0-9_])")
            matches = {
                _relative(test_path, root, "backend")
                for test_path in test_files
                if (domain and domain in test_path.stem) or mention.search(contents[test_path])
            }
            if not matches:
                return "full", (), f"no backend regression test matched: {changed}"
            candidates.update(matches)
        if len(candidates) > 40:
            return "full", (), "backend impact is too broad for targeted validation"
    elif validation_tests and not candidates:
        return "full", (), "validation regression tests are missing"
    return "targeted", tuple(sorted(candidates)), None


CONTRACT_ATTRIBUTE = re.compile(
    r"\b(data-testid|aria-label|role)\b\s*(?:=|:)\s*"
    r"(?:\"([^\"\n]+)\"|'([^'\n]+)'|`([^`\n]+)`|\{\s*(?:\"([^\"\n]+)\"|'([^'\n]+)'|`([^`\n]+)`)\s*\})"
)
EXPORT_DECLARATION = re.compile(
    r"\bexport\s+(?:default\s+)?(?:async\s+)?"
    r"(?:function|const|let|var|class|interface|type)\s+([A-Za-z_$][0-9A-Za-z_$]*)"
)
STANDARD_ROLES = frozenset(
    {
        "alert", "alertdialog", "application", "article", "banner", "blockquote",
        "button", "cell", "checkbox", "code", "columnheader", "combobox",
        "complementary", "contentinfo", "definition", "dialog", "directory",
        "document", "feed", "figure", "form", "grid", "gridcell", "group",
        "heading", "img", "link", "list", "listbox", "listitem", "log", "main",
        "marquee", "math", "menu", "menubar", "menuitem", "menuitemcheckbox",
        "menuitemradio", "navigation", "none", "note", "option", "paragraph",
        "presentation", "progressbar", "radio", "radiogroup", "region", "row",
        "rowgroup", "rowheader", "scrollbar", "search", "searchbox", "separator",
        "slider", "spinbutton", "status", "switch", "tab", "table", "tablist",
        "tabpanel", "term", "textbox", "timer", "toolbar", "tooltip", "tree",
        "treegrid", "treeitem",
    }
)


def _changed_contract_identifiers(
    root: Path, base: str, production: tuple[str, ...]
) -> dict[str, set[str]]:
    """Contract identifiers changed in frontend production files.

    Reads added and removed lines of the diff against ``base`` so both the old
    and new identifier values are available to find companion tests. Exported
    declaration names on changed lines are included as well. New untracked
    files contribute all their lines because ``git diff`` does not print them.
    """
    paths = tuple(
        path
        for path in production
        if path.startswith("frontend/src/")
        and path.endswith((".ts", ".tsx"))
        and not path.endswith((".test.ts", ".test.tsx"))
    )
    if not paths:
        return {}
    changed: dict[str, list[str]] = {path: [] for path in paths}
    result = subprocess.run(
        [
            "git",
            "diff",
            "--unified=0",
            "--no-color",
            "--no-ext-diff",
            "--no-textconv",
            "--src-prefix=a/",
            "--dst-prefix=b/",
            base,
            "--",
            *paths,
        ],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode == 0:
        current: str | None = None
        old_path: str | None = None
        in_hunk = False
        for line in result.stdout.splitlines():
            if line.startswith("diff --git "):
                in_hunk = False
                current = None
                old_path = None
                continue
            if line.startswith("--- a/"):
                old_path = line[6:]
                continue
            if line.startswith("--- /dev/null"):
                old_path = None
                continue
            if line.startswith("+++ b/"):
                current = line[6:]
                continue
            if line.startswith("+++ /dev/null"):
                current = old_path if old_path in changed else None
                continue
            if line.startswith("@@"):
                in_hunk = True
                continue
            if not in_hunk or current is None or current not in changed:
                continue
            if line.startswith("\\ No newline"):
                continue
            if line.startswith(("diff --git", "index ", "new file mode", "deleted file mode", "similarity index", "rename from", "rename to")):
                continue
            if line.startswith(("+", "-")):
                changed[current].append(line[1:])
    untracked = subprocess.run(
        ["git", "ls-files", "--others", "--exclude-standard", "-z", "--", *paths],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
    )
    if untracked.returncode == 0:
        for relative in untracked.stdout.split("\0"):
            if relative in changed:
                file_path = root / relative
                if file_path.is_file():
                    changed[relative] = file_path.read_text(
                        encoding="utf-8", errors="ignore"
                    ).splitlines()
    identifiers: dict[str, set[str]] = {}
    for path, lines in changed.items():
        found: set[str] = set()
        for line in lines:
            for match in CONTRACT_ATTRIBUTE.finditer(line):
                attribute = match.group(1)
                value = next(
                    (group for group in match.groups()[1:] if group is not None),
                    None,
                )
                if not value:
                    continue
                if attribute == "role" and value in STANDARD_ROLES:
                    continue
                found.add(value)
            for match in EXPORT_DECLARATION.finditer(line):
                name = match.group(1)
                if len(name) >= 3:
                    found.add(name)
        if found:
            identifiers[path] = found
    return identifiers


def _select_frontend(
    root: Path,
    base: str,
    production: tuple[str, ...],
    explicit_tests: set[str],
    integration_only: bool,
) -> tuple[str, tuple[str, ...], str | None]:
    if any(_frontend_full(path) for path in production):
        return "full", (), "shared frontend boundary changed"
    if integration_only and (production or len(explicit_tests) > 1):
        return "full", (), "integration change overlaps other frontend behavior"
    if integration_only:
        return "integration", tuple(sorted(explicit_tests)), None
    if len(production) > 8:
        return "full", (), "too many frontend modules changed for safe targeting"

    candidates = set(explicit_tests)
    if production:
        test_files = _test_files(root, "frontend/src")
        contents = {
            path: path.read_text(encoding="utf-8", errors="ignore")
            for path in test_files
        }
        contract_ids = _changed_contract_identifiers(root, base, production)
        for changed in production:
            stem = Path(changed).stem
            if stem in GENERIC_STEMS:
                return "full", (), f"generic frontend module changed: {changed}"
            mention = re.compile(rf"(?<![A-Za-z0-9_]){re.escape(stem)}(?![A-Za-z0-9_])")
            matches = {
                _relative(test_path, root, "frontend")
                for test_path in test_files
                if stem in test_path.stem or mention.search(contents[test_path])
            }
            for identifier in contract_ids.get(changed, set()):
                matches.update(
                    _relative(test_path, root, "frontend")
                    for test_path in test_files
                    if identifier in contents[test_path]
                )
            if not matches:
                return "full", (), f"no frontend regression test matched: {changed}"
            candidates.update(matches)
        if len(candidates) > 30:
            return "full", (), "frontend impact is too broad for targeted validation"
    return "targeted", tuple(sorted(candidates)), None


def plan(root: Path, base: str, integrate: bool = False) -> VerificationPlan:
    changed, error = _changed_paths(root, base)
    if error == "no changes to validate against the requested base" and not integrate:
        raise ValueError(error)
    if error:
        return _full_plan(changed, error)
    if integrate:
        for path in changed:
            if path in CI_GATE_FILES or path.startswith(CI_GATE_PREFIXES):
                return _full_plan(
                    changed,
                    f"CI gate definition changed: {path}",
                    run_desktop=_touches_desktop_surface(changed),
                )

    backend_production: list[str] = []
    backend_explicit: set[str] = set()
    frontend_production: list[str] = []
    frontend_explicit: set[str] = set()
    validation_tests: set[str] = set()
    integration = False
    desktop = False
    fallback_reason: str | None = None

    for path in changed:
        required = _validation_tests(path)
        if required is not None:
            validation_tests.update(required)
            continue
        if _is_docs(path):
            continue
        # The Go host is its own module and its own gate: a change anywhere in
        # `desktop/` asks the vet/test/cross-build stage a question no other
        # stage can answer.
        if path.startswith("desktop/"):
            desktop = True
            continue
        if path.startswith("backend/tests/test_") and path.endswith(".py"):
            if _backend_full(path):
                backend_production.append(path)
            else:
                backend_explicit.add(path.removeprefix("backend/"))
            if _backend_integration(path):
                integration = True
            continue
        if path.startswith("backend/tests/"):
            backend_production.append(path)
            if _backend_integration(path):
                integration = True
            continue
        if path.startswith("backend/app/"):
            backend_production.append(path)
            if _backend_integration(path):
                integration = True
            continue
        if path.startswith("backend/"):
            backend_production.append(path)
            continue
        if path.startswith("frontend/src/") and (
            path.endswith(".integration.test.tsx") or path.endswith(".integration.test.ts")
        ):
            frontend_explicit.add(path.removeprefix("frontend/"))
            integration = True
            continue
        if path.startswith("frontend/src/") and (
            path.endswith(".test.ts") or path.endswith(".test.tsx")
        ):
            frontend_explicit.add(path.removeprefix("frontend/"))
            continue
        if path.startswith("frontend/src/"):
            frontend_production.append(path)
            if path.startswith("frontend/src/components/reading/") or path in {
                "frontend/src/pages/ReadingPage.tsx",
            }:
                integration = True
            continue
        if path == ".node-version":
            frontend_production.append(path)
            continue
        if path.startswith("frontend/"):
            frontend_production.append(path)
            continue
        fallback_reason = fallback_reason or f"unknown change path: {path}"

    if fallback_reason:
        return _full_plan(changed, fallback_reason)

    # A pinned backend test belongs to the backend surface even when only the
    # frontend file it reads changed.
    for path in changed:
        backend_explicit.update(BACKEND_TESTS_PINNED_TO_FRONTEND.get(path, ()))
        backend_explicit.update(BACKEND_TESTS_PINNED_TO_DOCS.get(path, ()))
        backend_explicit.update(_desktop_script_pins(path))

    backend_scope = "none"
    selected_backend: tuple[str, ...] = ()
    escalation_reason: str | None = None
    if validation_tests or backend_production or backend_explicit:
        backend_scope, selected_backend, reason = _select_backend(
            root,
            tuple(backend_production),
            backend_explicit,
            frozenset(validation_tests),
        )
        if backend_scope == "full":
            escalation_reason = reason

    frontend_scope = "none"
    selected_frontend: tuple[str, ...] = ()
    if frontend_production or frontend_explicit:
        frontend_scope, selected_frontend, reason = _select_frontend(
            root,
            base,
            tuple(frontend_production),
            frontend_explicit,
            integration and not frontend_production and len(frontend_explicit) == 1,
        )
        if frontend_scope == "full":
            escalation_reason = escalation_reason or reason
    elif integration:
        frontend_scope = "integration"
        selected_frontend = ("src/pages/ReadingPage.integration.test.tsx",)

    if frontend_scope == "targeted" and integration:
        frontend_scope = "full"
        selected_frontend = ()
        escalation_reason = escalation_reason or "targeted frontend change also affects subprocess integration"

    reason = fallback_reason or escalation_reason or "selected deterministic targeted validation"
    return VerificationPlan(
        changed_paths=changed,
        run_backend=backend_scope != "none",
        backend_scope=backend_scope,
        backend_tests=selected_backend,
        run_frontend=frontend_scope != "none",
        frontend_scope=frontend_scope,
        frontend_tests=selected_frontend,
        run_desktop=desktop,
        fallback=fallback_reason is not None,
        reason=reason,
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--base", required=True, help="Git revision to compare with the working tree")
    parser.add_argument(
        "--integrate",
        action="store_true",
        help=(
            "integration plan: full backend and frontend for a CI gate change; "
            "the Go host only when the change touches the desktop module"
        ),
    )
    args = parser.parse_args()

    root = args.root.resolve()
    try:
        selected = plan(root, args.base, integrate=args.integrate)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    print(selected.render())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
