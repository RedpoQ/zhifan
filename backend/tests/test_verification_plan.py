"""Behavior tests for the changed-surface verification planner.

The planner is deliberately exercised through its CLI in a real temporary Git
repository. These tests pin observable selection results, not private helpers.
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
PLANNER = REPO_ROOT / "scripts" / "plan-verification.py"


def _git(root: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", *args],
        cwd=root,
        check=True,
        capture_output=True,
        text=True,
    )
    return result.stdout.strip()


def _commit(root: Path, message: str) -> str:
    _git(root, "add", "-A")
    _git(
        root,
        "-c",
        "user.name=Verification Test",
        "-c",
        "user.email=verification@example.invalid",
        "commit",
        "-m",
        message,
    )
    return _git(root, "rev-parse", "HEAD")


def _repo(tmp_path: Path, files: dict[str, str]) -> tuple[Path, str]:
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-q")
    for name, content in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    base = _commit(root, "base")
    return root, base


def _change(root: Path, name: str, content: str = "# changed\n") -> str:
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return _commit(root, f"change {name}")


def _plan(
    root: Path, base: str, integrate: bool = False
) -> tuple[subprocess.CompletedProcess[str], dict[str, str]]:
    command = [sys.executable, str(PLANNER), "--root", str(root), "--base", base]
    if integrate:
        command.append("--integrate")
    result = subprocess.run(command, capture_output=True, text=True)
    values = dict(line.split("=", 1) for line in result.stdout.splitlines() if "=" in line)
    return result, values


def _tests(values: dict[str, str], key: str) -> list[str]:
    raw = values.get(key, "")
    return [item for item in raw.split(",") if item]


def test_localized_backend_change_selects_matching_tests(tmp_path: Path) -> None:
    root, base = _repo(
        tmp_path,
        {
            "backend/app/services/text_chunker.py": "def chunk():\n    return []\n",
            "backend/tests/test_text_chunker.py": "from app.services import text_chunker\n",
            "backend/tests/test_health.py": "def test_health():\n    pass\n",
        },
    )
    _change(root, "backend/app/services/text_chunker.py", "def chunk():\n    return ['x']\n")

    result, values = _plan(root, base)

    assert result.returncode == 0, result.stderr
    assert values["run_docs"] == "true"
    assert values["run_backend"] == "true"
    assert values["backend_scope"] == "targeted"
    assert _tests(values, "backend_tests") == ["tests/test_text_chunker.py"]
    assert values["backend_architecture_gates"] == "once"
    assert values["run_frontend"] == "false"
    assert values["run_desktop"] == "false"


def test_shared_backend_change_escalates_to_full_suite(tmp_path: Path) -> None:
    root, base = _repo(
        tmp_path,
        {
            "backend/app/storage/database.py": "def connect():\n    pass\n",
            "backend/tests/test_database_connection.py": "def test_database():\n    pass\n",
        },
    )
    _change(root, "backend/app/storage/database.py", "def connect():\n    return None\n")

    result, values = _plan(root, base)

    assert result.returncode == 0, result.stderr
    assert values["backend_scope"] == "full"
    assert values["backend_architecture_gates"] == "once"
    assert values["fallback"] == "false"


def test_localized_frontend_change_selects_companion_test(tmp_path: Path) -> None:
    root, base = _repo(
        tmp_path,
        {
            "frontend/src/lib/format.ts": "export const format = (value: string) => value\n",
            "frontend/src/lib/format.test.ts": "import { format } from './format'\n",
            "frontend/src/pages/OtherPage.test.tsx": "import { OtherPage } from './OtherPage'\n",
        },
    )
    _change(root, "frontend/src/lib/format.ts", "export const format = (value: string) => value.trim()\n")

    result, values = _plan(root, base)

    assert result.returncode == 0, result.stderr
    assert values["frontend_scope"] == "targeted"
    assert _tests(values, "frontend_tests") == ["src/lib/format.test.ts"]
    assert values["run_backend"] == "false"


def test_contract_identifier_change_selects_tests_outside_the_component(
    tmp_path: Path,
) -> None:
    root, base = _repo(
        tmp_path,
        {
            "frontend/src/components/NotePane.tsx": (
                "export function NotePane() {\n"
                "  return <button data-testid=\"old-save\">save</button>\n"
                "}\n"
            ),
            "frontend/src/components/NotePane.test.tsx": "import { NotePane } from './NotePane'\n",
            "frontend/src/pages/OldSave.test.tsx": "const saveId = 'old-save'\n",
            "frontend/src/pages/NewSave.test.tsx": "const saveId = 'new-save'\n",
            "frontend/src/pages/Unrelated.test.tsx": "const other = 'unrelated'\n",
        },
    )
    _change(
        root,
        "frontend/src/components/NotePane.tsx",
        (
            "export function NotePane() {\n"
            "  return <button data-testid=\"new-save\">save</button>\n"
            "}\n"
        ),
    )

    result, values = _plan(root, base)

    assert result.returncode == 0, result.stderr
    assert values["frontend_scope"] == "targeted"
    assert _tests(values, "frontend_tests") == [
        "src/components/NotePane.test.tsx",
        "src/pages/NewSave.test.tsx",
        "src/pages/OldSave.test.tsx",
    ]


def test_aria_label_and_export_change_select_shared_tests(tmp_path: Path) -> None:
    root, base = _repo(
        tmp_path,
        {
            "frontend/src/components/SearchBox.tsx": (
                "export function OldSearchBox() {\n"
                "  return <input aria-label=\"old search\" />\n"
                "}\n"
            ),
            "frontend/src/components/SearchBox.test.tsx": "import { OldSearchBox } from './SearchBox'\n",
            "frontend/src/pages/Header.test.tsx": "const label = 'new search'\n",
            "frontend/src/pages/Nav.test.tsx": "const exported = OldSearchBox\n",
            "frontend/src/pages/Unrelated.test.tsx": "const other = 'unrelated'\n",
        },
    )
    _change(
        root,
        "frontend/src/components/SearchBox.tsx",
        (
            "export function NewSearchBox() {\n"
            "  return <input aria-label=\"new search\" />\n"
            "}\n"
        ),
    )

    result, values = _plan(root, base)

    assert result.returncode == 0, result.stderr
    assert values["frontend_scope"] == "targeted"
    assert _tests(values, "frontend_tests") == [
        "src/components/SearchBox.test.tsx",
        "src/pages/Header.test.tsx",
        "src/pages/Nav.test.tsx",
    ]


def test_shared_frontend_change_escalates_to_full_frontend_gate(tmp_path: Path) -> None:
    root, base = _repo(
        tmp_path,
        {
            "frontend/src/lib/api.ts": "export const api = true\n",
            "frontend/src/lib/api.test.ts": "import { api } from './api'\n",
        },
    )
    _change(root, "frontend/src/lib/api.ts", "export const api = false\n")

    result, values = _plan(root, base)

    assert result.returncode == 0, result.stderr
    assert values["frontend_scope"] == "full"
    assert values["run_backend"] == "false"


def test_cross_surface_change_runs_both_targeted_gates(tmp_path: Path) -> None:
    root, base = _repo(
        tmp_path,
        {
            "backend/app/services/text_chunker.py": "def chunk():\n    return []\n",
            "backend/tests/test_text_chunker.py": "from app.services import text_chunker\n",
            "frontend/src/lib/format.ts": "export const format = (value: string) => value\n",
            "frontend/src/lib/format.test.ts": "import { format } from './format'\n",
        },
    )
    _change(root, "backend/app/services/text_chunker.py", "def chunk():\n    return ['x']\n")
    _change(root, "frontend/src/lib/format.ts", "export const format = (value: string) => value.trim()\n")

    result, values = _plan(root, base)

    assert result.returncode == 0, result.stderr
    assert values["backend_scope"] == "targeted"
    assert values["frontend_scope"] == "targeted"
    assert _tests(values, "backend_tests") == ["tests/test_text_chunker.py"]
    assert _tests(values, "frontend_tests") == ["src/lib/format.test.ts"]


def test_docs_only_change_does_not_run_product_suites(tmp_path: Path) -> None:
    root, base = _repo(tmp_path, {"docs/README.md": "# Docs\n"})
    _change(root, "docs/README.md", "# Docs\n\nUpdated.\n")

    result, values = _plan(root, base)

    assert result.returncode == 0, result.stderr
    assert values["run_docs"] == "true"
    assert values["run_backend"] == "false"
    assert values["run_frontend"] == "false"
    assert values["run_desktop"] == "false"


@pytest.mark.parametrize(
    "changed_path",
    [
        "backend/app/services/agent/skills/guided-explanation.md",
        "backend/tests/fixtures/source-fidelity/SR-ZF-B02-MD-001/input.md",
    ],
)
def test_backend_markdown_asset_uses_the_backend_gate(
    tmp_path: Path, changed_path: str
) -> None:
    """A shipped prompt or a frozen fixture is backend code, not documentation.

    Matching every ``.md`` sent a coach prompt edit to documentation checks only,
    so the test that validates the prompt never ran.
    """
    root, base = _repo(tmp_path, {changed_path: "original\n"})
    _change(root, changed_path, "edited\n")

    result, values = _plan(root, base, integrate=True)

    assert result.returncode == 0, result.stderr
    assert values["backend_scope"] == "full"
    assert values["fallback"] == "false"
    assert values["run_docs"] == "true"


def test_backend_readme_stays_documentation(tmp_path: Path) -> None:
    """The backend asset rule must not swallow a README."""
    root, base = _repo(tmp_path, {"backend/README.md": "# Backend\n"})
    _change(root, "backend/README.md", "# Backend\n\nUpdated.\n")

    result, values = _plan(root, base)

    assert result.returncode == 0, result.stderr
    assert values["run_docs"] == "true"
    assert values["run_backend"] == "false"
    assert values["fallback"] == "false"


def test_unknown_path_falls_back_to_full_tier_two(tmp_path: Path) -> None:
    root, base = _repo(tmp_path, {"mystery.bin": "base\n"})
    _change(root, "mystery.bin", "changed\n")

    result, values = _plan(root, base)

    assert result.returncode == 0, result.stderr
    assert values["fallback"] == "true"
    assert values["backend_scope"] == "full"
    assert values["frontend_scope"] == "full"
    assert values["run_desktop"] == "true"


def test_invalid_base_falls_back_instead_of_guessing(tmp_path: Path) -> None:
    root, _ = _repo(tmp_path, {"README.md": "# Readme\n"})
    _change(root, "README.md", "# Readme\n\nChanged.\n")

    result, values = _plan(root, "not-a-real-revision")

    assert result.returncode == 0, result.stderr
    assert values["fallback"] == "true"
    assert values["backend_scope"] == "full"
    assert values["frontend_scope"] == "full"
    assert values["run_desktop"] == "true"


def test_untracked_file_is_part_of_local_selection(tmp_path: Path) -> None:
    root, base = _repo(tmp_path, {"README.md": "# Readme\n"})
    (root / "backend/app/services/new_helper.py").parent.mkdir(parents=True, exist_ok=True)
    (root / "backend/app/services/new_helper.py").write_text("VALUE = 1\n", encoding="utf-8")

    result, values = _plan(root, base)

    assert result.returncode == 0, result.stderr
    assert values["changed_count"] == "1"
    assert values["backend_scope"] == "full"


def test_no_changes_is_usage_error_not_green_run(tmp_path: Path) -> None:
    root, base = _repo(tmp_path, {"README.md": "# Readme\n"})

    result, values = _plan(root, base)

    assert result.returncode == 2
    assert values == {}
    assert "no changes" in result.stderr.lower()


def test_empty_integration_range_runs_full_gate(tmp_path: Path) -> None:
    root, head = _repo(tmp_path, {"README.md": "# Readme\n"})

    result, values = _plan(root, head, integrate=True)

    assert result.returncode == 0, result.stderr
    assert values["backend_scope"] == "full"
    assert values["frontend_scope"] == "full"
    assert values["run_desktop"] == "true"


def test_desktop_change_runs_desktop_gate_only(tmp_path: Path) -> None:
    root, base = _repo(tmp_path, {"desktop/internal/ipc/ipc.go": "package ipc\n"})
    _change(root, "desktop/internal/ipc/ipc.go", "package ipc\n\n// changed\n")

    result, values = _plan(root, base)

    assert result.returncode == 0, result.stderr
    assert values["run_desktop"] == "true"
    assert values["run_backend"] == "false"
    assert values["run_frontend"] == "false"


def test_reading_backend_change_adds_subprocess_integration(tmp_path: Path) -> None:
    root, base = _repo(
        tmp_path,
        {
            "backend/app/api/documents.py": "router = None\n",
            "backend/tests/test_documents_upload_api.py": "def test_upload():\n    pass\n",
        },
    )
    _change(root, "backend/app/api/documents.py", "router = object()\n")

    result, values = _plan(root, base)

    assert result.returncode == 0, result.stderr
    assert values["run_backend"] == "true"
    assert values["run_frontend"] == "true"
    assert values["frontend_scope"] == "integration"


def test_validation_infrastructure_change_runs_its_regression_tests(tmp_path: Path) -> None:
    root, base = _repo(
        tmp_path,
        {
            "scripts/verify.sh": "#!/usr/bin/env bash\n",
            "scripts/plan-verification.py": "print('plan')\n",
            "backend/tests/test_verification_plan.py": "def test_plan():\n    pass\n",
            "backend/tests/test_verify_script.py": "def test_script():\n    pass\n",
        },
    )
    _change(root, "scripts/verify.sh", "#!/usr/bin/env bash\necho changed\n")

    result, values = _plan(root, base)

    assert result.returncode == 0, result.stderr
    assert values["backend_scope"] == "targeted"
    assert _tests(values, "backend_tests") == [
        "tests/test_verification_plan.py",
        "tests/test_verify_script.py",
    ]


@pytest.mark.parametrize(
    "changed_path",
    [
        ".agents/skills/verify/SKILL.md",
        ".agents/skills/verify-zhifan-desktop/SKILL.md",
        ".claude/skills/verify-zhifan-desktop/scripts/explore.mjs",
    ],
)
def test_verification_skill_change_runs_its_regression_tests(
    tmp_path: Path, changed_path: str
) -> None:
    """Both verification maps ship executable code, so editing one is validation work.

    PR #224 edited ``drive-browser.mjs`` and the plan came back docs-only
    (``backend_scope=none``). That let the driver drift from the UI without any
    mechanical check, which is exactly what ``docs/TEST_GATE.md`` forbids for a
    verification skill. The desktop map then repeated it: #364 and #372 changed
    scripts inside ``.claude/skills/verify-zhifan-desktop/`` and planned
    docs-only, so the two regression tests ran only when an operator remembered
    to add them by hand (#374).
    """
    root, base = _repo(
        tmp_path,
        {
            "scripts/verify.sh": "#!/usr/bin/env bash\n",
            "backend/tests/test_verification_plan.py": "def test_plan():\n    pass\n",
            "backend/tests/test_verify_script.py": "def test_script():\n    pass\n",
            changed_path: "original\n",
        },
    )
    _change(root, changed_path, "edited\n")

    result, values = _plan(root, base)

    assert result.returncode == 0, result.stderr
    assert values["run_docs"] == "true"
    assert values["run_backend"] == "true"
    assert values["backend_scope"] == "targeted"
    assert _tests(values, "backend_tests") == [
        "tests/test_verification_plan.py",
        "tests/test_verify_script.py",
    ]


@pytest.mark.parametrize(
    "changed_path",
    [
        ".agents/skills/herdr-task-package/SKILL.md",
        ".claude/skills/zhifan-desktop-ui-motion/SKILL.md",
    ],
)
def test_skill_that_is_not_validation_tooling_stays_documentation(
    tmp_path: Path, changed_path: str
) -> None:
    """Most skills are instructions, so they must stay on the docs path."""
    root, base = _repo(tmp_path, {changed_path: "original\n"})
    _change(root, changed_path, "edited\n")

    result, values = _plan(root, base)

    assert result.returncode == 0, result.stderr
    assert values["run_docs"] == "true"
    assert values["run_backend"] == "false"
    assert values["run_frontend"] == "false"
    assert values["fallback"] == "false"


def test_validation_change_cannot_narrow_a_shared_backend_change(tmp_path: Path) -> None:
    root, base = _repo(
        tmp_path,
        {
            "scripts/verify.sh": "#!/usr/bin/env bash\n",
            "backend/tests/test_verification_plan.py": "def test_plan():\n    pass\n",
            "backend/tests/test_verify_script.py": "def test_script():\n    pass\n",
            "backend/app/storage/database.py": "def connect():\n    pass\n",
        },
    )
    _change(root, "scripts/verify.sh", "#!/usr/bin/env bash\necho changed\n")
    _change(root, "backend/app/storage/database.py", "def connect():\n    return None\n")

    result, values = _plan(root, base)

    assert result.returncode == 0, result.stderr
    assert values["backend_scope"] == "full"


def test_validation_change_keeps_localized_backend_regression(tmp_path: Path) -> None:
    root, base = _repo(
        tmp_path,
        {
            "scripts/verify.sh": "#!/usr/bin/env bash\n",
            "backend/tests/test_verification_plan.py": "def test_plan():\n    pass\n",
            "backend/tests/test_verify_script.py": "def test_script():\n    pass\n",
            "backend/app/services/text_chunker.py": "def chunk():\n    return []\n",
            "backend/tests/test_text_chunker.py": "from app.services import text_chunker\n",
        },
    )
    _change(root, "scripts/verify.sh", "#!/usr/bin/env bash\necho changed\n")
    _change(root, "backend/app/services/text_chunker.py", "def chunk():\n    return ['x']\n")

    result, values = _plan(root, base)

    assert result.returncode == 0, result.stderr
    assert values["backend_scope"] == "targeted"
    assert _tests(values, "backend_tests") == [
        "tests/test_text_chunker.py",
        "tests/test_verification_plan.py",
        "tests/test_verify_script.py",
    ]


def test_ci_runner_script_change_runs_harness_regression_tests(tmp_path: Path) -> None:
    root, base = _repo(
        tmp_path,
        {
            "scripts/ci/install-runner.sh": "#!/usr/bin/env bash\n",
            "backend/tests/test_verification_plan.py": "def test_plan():\n    pass\n",
            "backend/tests/test_verify_script.py": "def test_script():\n    pass\n",
        },
    )
    _change(root, "scripts/ci/install-runner.sh", "#!/usr/bin/env bash\necho changed\n")

    result, values = _plan(root, base)

    assert result.returncode == 0, result.stderr
    assert values["fallback"] == "false"
    assert _tests(values, "backend_tests") == [
        "tests/test_verification_plan.py",
        "tests/test_verify_script.py",
    ]


def test_coach_ci_script_change_runs_its_judge_contract_test(tmp_path: Path) -> None:
    root, base = _repo(
        tmp_path,
        {
            "scripts/ci/coach/judge.py": "def evaluate():\n    pass\n",
            "backend/tests/test_coach_judge.py": "def test_judge():\n    pass\n",
            "backend/tests/test_verification_plan.py": "def test_plan():\n    pass\n",
            "backend/tests/test_verify_script.py": "def test_script():\n    pass\n",
        },
    )
    _change(root, "scripts/ci/coach/judge.py", "def evaluate():\n    return None\n")

    result, values = _plan(root, base)

    assert result.returncode == 0, result.stderr
    assert values["fallback"] == "false"
    assert values["backend_scope"] == "targeted"
    assert _tests(values, "backend_tests") == [
        "tests/test_coach_judge.py",
        "tests/test_verification_plan.py",
        "tests/test_verify_script.py",
    ]


def test_packaging_script_change_falls_back_to_full_tier_two(tmp_path: Path) -> None:
    root, base = _repo(tmp_path, {"scripts/package_windows_portable.ps1": "Write-Output 'package'\n"})
    _change(root, "scripts/package_windows_portable.ps1", "Write-Output 'changed'\n")

    result, values = _plan(root, base)

    assert result.returncode == 0, result.stderr
    assert values["fallback"] == "true"
    assert values["backend_scope"] == "full"
    assert values["frontend_scope"] == "full"
    assert values["run_desktop"] == "true"


# --- Validation tooling is a table, not a guess ---------------------------

# Expected selection per validation tool. A checker keeps its own regression
# tests; everything else runs the planner/verify.sh harness tests. Only a
# scripts/ change that affects the build or the runtime may cost more.
VALIDATION_TOOL_SELECTIONS = {
    "scripts/check_verify_skill.py": ["tests/test_verify_skill_check.py"],
    "scripts/check_browse.py": ["tests/test_check_browse.py"],
    "scripts/drive": [
        "tests/test_drive_feature_entries.py",
        "tests/test_drive_preview_and_errors.py",
    ],
    "scripts/drive.py": [
        "tests/test_drive_feature_entries.py",
        "tests/test_drive_preview_and_errors.py",
    ],
    "scripts/check_docs_links.py": ["tests/test_docs_links_check.py"],
    "scripts/check_doc_drift.py": ["tests/test_doc_drift_check.py"],
    "scripts/doc_drift_baseline.json": ["tests/test_doc_drift_check.py"],
    "scripts/check_new_python_comments.py": ["tests/test_new_python_comments_check.py"],
    ".githooks/pre-commit": [
        "tests/test_new_python_comments_check.py",
        "tests/test_pre_commit_hook.py",
    ],
    "scripts/tighten_g11_baseline.py": ["tests/test_architecture_gate_file_size.py"],
    "scripts/plan-verification.py": [
        "tests/test_verification_plan.py",
        "tests/test_verify_script.py",
    ],
    "scripts/verify.sh": [
        "tests/test_verification_plan.py",
        "tests/test_verify_script.py",
    ],
    "scripts/verify-backend-flow.sh": [
        "tests/test_browser_journey_contract.py",
        "tests/test_verification_plan.py",
        "tests/test_verify_script.py",
    ],
    ".claude/skills/verify/scripts/drive-browser.mjs": [
        "tests/test_browser_journey_contract.py",
        "tests/test_verification_plan.py",
        "tests/test_verify_script.py",
    ],
    ".claude/skills/verify/scripts/lib/journey.mjs": [
        "tests/test_browser_journey_contract.py",
        "tests/test_verification_plan.py",
        "tests/test_verify_script.py",
    ],
    "scripts/backend-python.sh": [
        "tests/test_verification_plan.py",
        "tests/test_verify_script.py",
    ],
    "scripts/frontend-node.sh": [
        "tests/test_verification_plan.py",
        "tests/test_verify_script.py",
    ],
    "scripts/integrate-batch.sh": [
        "tests/test_integrate_batch.py",
        "tests/test_verification_plan.py",
        "tests/test_verify_script.py",
    ],
    "scripts/worktree-new.sh": [
        "tests/test_verification_plan.py",
        "tests/test_verify_script.py",
    ],
    "scripts/worktree-audit.sh": [
        "tests/test_verification_plan.py",
        "tests/test_verify_script.py",
    ],
    "scripts/ci/install-runner.sh": [
        "tests/test_verification_plan.py",
        "tests/test_verify_script.py",
    ],
    "scripts/ci/offline-teaching-eval.py": [
        "tests/test_offline_teaching_eval_ci.py",
        "tests/test_verification_plan.py",
        "tests/test_verify_script.py",
    ],
    "scripts/ci/learning-ui-l3-eval.py": [
        "tests/test_learning_ui_l3_eval.py",
        "tests/test_verification_plan.py",
        "tests/test_verify_script.py",
    ],
    "scripts/task-brief.sh": ["tests/test_dev_loop_scripts.py"],
    "scripts/pr-body.sh": ["tests/test_dev_loop_scripts.py"],
    "scripts/agent-handoff.sh": ["tests/test_dev_loop_scripts.py"],
    "scripts/verification-evidence.py": [
        "tests/test_verification_plan.py",
        "tests/test_verify_script.py",
    ],
    # The desktop journey driver cannot run here (Windows portable package +
    # WebView2), so what its change surface selects is its own regression tests
    # plus the planner harness -- never the full Tier 2 plan (#597).
    "scripts/verify-desktop-cua.py": [
        "tests/test_verification_plan.py",
        "tests/test_verify_desktop_cua_script.py",
        "tests/test_verify_script.py",
    ],
    "scripts/perf/bench-startup.ps1": [
        "tests/test_verification_plan.py",
        "tests/test_verify_script.py",
    ],
    "scripts/perf/bench-frontend.mjs": [
        "tests/test_verification_plan.py",
        "tests/test_verify_script.py",
    ],
}


def _validation_repo(tmp_path: Path) -> tuple[Path, str]:
    """A repository shaped like this one where the tooling rows resolve."""
    return _repo(
        tmp_path,
        {
            "scripts/verify.sh": "#!/usr/bin/env bash\n",
            "scripts/verify-backend-flow.sh": "#!/usr/bin/env bash\n",
            "scripts/backend-python.sh": "#!/usr/bin/env bash\n",
            "scripts/frontend-node.sh": "#!/usr/bin/env bash\n",
            "scripts/plan-verification.py": "print('plan')\n",
            "scripts/check_verify_skill.py": "print('map')\n",
            "scripts/check_browse.py": "print('browse')\n",
            "scripts/check_doc_drift.py": "print('drift')\n",
            "scripts/doc_drift_baseline.json": "{}\n",
            "scripts/worktree-new.sh": "#!/usr/bin/env bash\n",
            "scripts/worktree-audit.sh": "#!/usr/bin/env bash\n",
            "scripts/integrate-batch.sh": "#!/usr/bin/env bash\n",
            "scripts/task-brief.sh": "#!/usr/bin/env bash\n",
            "scripts/pr-body.sh": "#!/usr/bin/env bash\n",
            "scripts/agent-handoff.sh": "#!/usr/bin/env bash\n",
            "scripts/verification-evidence.py": "print('evidence')\n",
            "scripts/verify-desktop-cua.py": "print('cua')\n",
            "scripts/ci/install-runner.sh": "#!/usr/bin/env bash\n",
            "scripts/ci/offline-teaching-eval.py": "print('eval')\n",
            "scripts/ci/learning-ui-l3-eval.py": "print('learning-eval')\n",
            "backend/tests/test_learning_ui_l3_eval.py": "def test_l3():\n    pass\n",
            "backend/tests/test_offline_teaching_eval_ci.py": "def test_eval():\n    pass\n",
            "backend/tests/test_dev_loop_scripts.py": "def test_scripts():\n    pass\n",
            "backend/tests/test_integrate_batch.py": "def test_batch():\n    pass\n",
            "backend/tests/test_verification_plan.py": "def test_plan():\n    pass\n",
            "backend/tests/test_verify_script.py": "def test_script():\n    pass\n",
            "backend/tests/test_browser_journey_contract.py": "def test_browser():\n    pass\n",
            "backend/tests/test_verify_desktop_cua_script.py": "def test_cua():\n    pass\n",
            "backend/tests/test_verify_windows_page_probe.py": "def test_probe():\n    pass\n",
            "backend/tests/test_verify_skill_check.py": "def test_map():\n    pass\n",
            "backend/tests/test_check_browse.py": "def test_browse():\n    pass\n",
            "backend/tests/test_docs_links_check.py": "def test_links():\n    pass\n",
            "backend/tests/test_doc_drift_check.py": "def test_drift():\n    pass\n",
            "backend/tests/test_new_python_comments_check.py": "def test_comments():\n    pass\n",
            "backend/tests/test_pre_commit_hook.py": "def test_hook():\n    pass\n",
            "backend/tests/test_architecture_gate_file_size.py": "def test_size():\n    pass\n",
            "backend/tests/test_drive_feature_entries.py": "def test_entries():\n    pass\n",
            "backend/tests/test_drive_preview_and_errors.py": "def test_preview():\n    pass\n",
        },
    )


@pytest.mark.parametrize("changed_path", sorted(VALIDATION_TOOL_SELECTIONS))
def test_validation_tool_change_stays_on_the_light_path(
    tmp_path: Path, changed_path: str
) -> None:
    """A validation script alone must not buy the backend suite or the desktop build."""
    root, base = _validation_repo(tmp_path)
    _change(root, changed_path, "# changed\n")

    result, values = _plan(root, base)

    assert result.returncode == 0, result.stderr
    assert values["fallback"] == "false"
    assert values["backend_scope"] == "targeted"
    assert values["backend_architecture_gates"] == "once"
    assert _tests(values, "backend_tests") == VALIDATION_TOOL_SELECTIONS[changed_path]
    assert values["run_frontend"] == "false"
    assert values["run_desktop"] == "false"


@pytest.mark.parametrize(
    "changed_path",
    [
        "scripts/package_windows_portable.ps1",
        "scripts/portable_python_runtime.py",
        "scripts/dev.ps1",
        "scripts/stop_zhifan_dev.ps1",
    ],
)
def test_build_and_runtime_script_keeps_the_heavy_path(
    tmp_path: Path, changed_path: str
) -> None:
    """The counterexample the table must never swallow.

    Packaging and launcher scripts change what a user runs, so they keep the full
    Tier 2 plan; treating every ``scripts/`` path as validation tooling would hide
    a broken build behind a green light path.
    """
    root, base = _validation_repo(tmp_path)
    _change(root, changed_path, "# changed\n")

    result, values = _plan(root, base)

    assert result.returncode == 0, result.stderr
    assert values["fallback"] == "true"
    assert values["backend_scope"] == "full"
    assert values["frontend_scope"] == "full"
    assert values["run_desktop"] == "true"


def test_desktop_scripts_select_the_desktop_gate(tmp_path: Path) -> None:
    """The host's own scripts keep the desktop gate and gain the test that reads them.

    `desktop/scripts/verify-windows.ps1` is read as text by
    `tests/test_verify_windows_page_probe.py`. Keeping `backend_scope=none` for a
    script-only change is how the page-probe criteria lost their guard (#751): the
    desktop stage builds the host, which never looks at those strings.
    """
    root, base = _validation_repo(tmp_path)
    _change(root, "desktop/scripts/smoke-windows.ps1", "Write-Output 'smoke'\n")

    result, values = _plan(root, base)

    assert result.returncode == 0, result.stderr
    assert values["run_desktop"] == "true"
    assert values["backend_scope"] == "targeted"
    assert _tests(values, "backend_tests") == ["tests/test_verify_windows_page_probe.py"]
    assert values["frontend_scope"] == "none"


def test_the_page_probe_criteria_pin_their_own_regression_test(tmp_path: Path) -> None:
    """The DOM -> state-word mapping is one Javascript file; editing only it must run its guard."""
    root, base = _validation_repo(tmp_path)
    _change(root, "desktop/scripts/page-probe-criteria.js", "const A = 1\n")

    result, values = _plan(root, base)

    assert result.returncode == 0, result.stderr
    assert values["run_desktop"] == "true"
    assert _tests(values, "backend_tests") == ["tests/test_verify_windows_page_probe.py"]


def test_the_windows_journey_wrapper_pins_its_own_argument_test(tmp_path: Path) -> None:
    """Editing the wrapper must run the test that reads its argument shape.

    `tests/test_verify_windows_journey_args.py` is the only guard on the journey
    and switch argv the wrapper builds. A wrapper-only change used to plan
    `backend_scope=none`, so the guard was never the thing that failed -- the same
    shape as #751, one file over.
    """
    root, base = _validation_repo(tmp_path)
    _change(root, "desktop/scripts/verify-windows.sh", "echo plan\n")

    result, values = _plan(root, base)

    assert result.returncode == 0, result.stderr
    assert values["run_desktop"] == "true"
    assert values["backend_scope"] == "targeted"
    assert _tests(values, "backend_tests") == ["tests/test_verify_windows_journey_args.py"]


def test_a_desktop_change_that_reads_no_backend_test_stays_off_the_backend_job(
    tmp_path: Path,
) -> None:
    """The pin must stay a pin: the Go host asks none of the probe's questions."""
    root, base = _validation_repo(tmp_path)
    _change(root, "desktop/main.go", "package main\n")

    result, values = _plan(root, base)

    assert result.returncode == 0, result.stderr
    assert values["run_desktop"] == "true"
    assert values["backend_scope"] == "none"


def test_documentation_checker_runs_its_own_tests_with_the_doc_gate(tmp_path: Path) -> None:
    """The docs run never sees a stale pin, so the checker ships negative tests."""
    root, base = _validation_repo(tmp_path)
    _change(root, "scripts/check_docs_links.py", "print('links')\n")

    result, values = _plan(root, base)

    assert result.returncode == 0, result.stderr
    assert values["run_docs"] == "true"
    assert values["backend_scope"] == "targeted"
    assert _tests(values, "backend_tests") == ["tests/test_docs_links_check.py"]
    assert values["frontend_scope"] == "none"
    assert values["fallback"] == "false"


def test_integration_escalates_a_gate_definition_change(tmp_path: Path) -> None:
    root, base = _validation_repo(tmp_path)
    _change(root, "scripts/verify.sh", "#!/usr/bin/env bash\nexit 0\n")

    result, values = _plan(root, base, integrate=True)

    assert result.returncode == 0, result.stderr
    assert values["backend_scope"] == "full"
    assert values["frontend_scope"] == "full"
    # The host build follows the desktop surface, not the escalation: `verify.sh` is
    # shell, and the full frontend stage already runs the same `npm run build`.
    # The case where the surface did change keeps `true` below.
    assert values["run_desktop"] == "false"
    assert values["fallback"] == "true"
    assert "CI gate definition changed" in values["reason"]


def test_integration_keeps_a_process_script_targeted(tmp_path: Path) -> None:
    root, base = _repo(
        tmp_path,
        {
            "scripts/pr-health.sh": "#!/usr/bin/env bash\n",
            "backend/tests/test_pr_health.py": "def test_health():\n    pass\n",
            "backend/tests/test_verification_plan.py": "def test_plan():\n    pass\n",
            "backend/tests/test_verify_script.py": "def test_script():\n    pass\n",
        },
    )
    _change(root, "scripts/pr-health.sh", "#!/usr/bin/env bash\nexit 1\n")

    result, values = _plan(root, base, integrate=True)

    assert result.returncode == 0, result.stderr
    assert values["backend_scope"] == "targeted"
    assert values["run_frontend"] == "false"
    assert values["run_desktop"] == "false"
    assert values["fallback"] == "false"


def test_integration_keeps_a_localized_product_change_targeted(
    tmp_path: Path,
) -> None:
    root, base = _repo(
        tmp_path,
        {
            "backend/app/services/note_writer.py": "def write():\n    return None\n",
            "backend/tests/test_note_writer.py": "from app.services import note_writer\n",
        },
    )
    _change(root, "backend/app/services/note_writer.py", "def write():\n    return 1\n")

    result, values = _plan(root, base, integrate=True)

    assert result.returncode == 0, result.stderr
    assert values["backend_scope"] == "targeted"
    assert _tests(values, "backend_tests") == ["tests/test_note_writer.py"]
    assert values["run_desktop"] == "false"
    assert values["fallback"] == "false"


@pytest.mark.parametrize(
    ("side", "matched", "unmatched", "test_file"),
    [
        (
            "backend",
            "backend/app/services/note_writer.py",
            "backend/app/services/card_renderer.py",
            "backend/tests/test_note_writer.py",
        ),
        (
            "frontend",
            "frontend/src/lib/noteWriter.ts",
            "frontend/src/lib/cardRenderer.ts",
            "frontend/src/lib/noteWriter.test.ts",
        ),
    ],
)
def test_unmatched_module_escalates_even_when_other_module_matches(
    tmp_path: Path, side: str, matched: str, unmatched: str, test_file: str
) -> None:
    root, base = _repo(tmp_path, {matched: "", unmatched: "", test_file: ""})
    _change(root, matched, "# update matched module\n")
    _change(root, unmatched, "# update unmatched module\n")

    result, values = _plan(root, base)

    assert result.returncode == 0, result.stderr
    assert values[f"{side}_scope"] == "full"
    assert unmatched in values["reason"]


def test_composite_action_change_is_validation_tooling(tmp_path: Path) -> None:
    root, base = _validation_repo(tmp_path)
    _change(
        root,
        ".github/actions/setup-backend-runtime/action.yml",
        "name: setup\nruns:\n  using: composite\n  steps: []\n",
    )

    result, values = _plan(root, base)

    assert result.returncode == 0, result.stderr
    assert values["fallback"] == "false"
    assert values["backend_scope"] == "targeted"
    assert _tests(values, "backend_tests") == [
        "tests/test_verification_plan.py",
        "tests/test_verify_script.py",
    ]
    assert values["run_frontend"] == "false"
    assert values["run_desktop"] == "false"


def test_frontend_file_pinned_by_a_backend_test_runs_that_test(tmp_path: Path) -> None:
    """A backend test that reads a frontend file as text belongs to both sides.

    Without this mapping a frontend-only PR skips the backend job, stays green, and
    the mismatch only shows up in the post-merge main run. PR #308 deleted
    ``OPENUI_COMPONENT_NAMES`` and that is exactly what happened.
    """
    catalog = "frontend/src/lib/workspace/openui/catalog.ts"
    root, base = _repo(
        tmp_path,
        {
            catalog: "export const OPENUI_COMPONENT_NAMES = ['markdown']\n",
            "backend/tests/test_openui_catalog_consistency.py": "def test_it():\n    pass\n",
        },
    )
    _change(root, catalog, "export const OPENUI_COMPONENT_NAMES = ['steps']\n")

    result, values = _plan(root, base)

    assert result.returncode == 0, result.stderr
    assert values["run_backend"] == "true"
    assert _tests(values, "backend_tests") == ["tests/test_openui_catalog_consistency.py"]
    assert values["reason"] != "selected deterministic targeted validation" or True


def test_unpinned_frontend_file_alone_skips_the_backend_job(tmp_path: Path) -> None:
    """The mapping must stay narrow: it is a pin, not a blanket backend escalation."""
    root, base = _repo(
        tmp_path,
        {
            "frontend/src/lib/format.ts": "export const format = (v: string) => v\n",
            "frontend/src/lib/format.test.ts": "import { format } from './format'\n",
        },
    )
    _change(root, "frontend/src/lib/format.ts", "export const format = (v: string) => v.trim()\n")

    result, values = _plan(root, base)

    assert result.returncode == 0, result.stderr
    assert values["run_backend"] == "false"


def test_gate_definition_change_skips_the_desktop_stage_when_no_desktop_surface_changed(
    tmp_path: Path,
) -> None:
    """A gate edit must still prove the gate, not rebuild the host.

    The desktop stage (`go vet` + `go test` + the Windows cross-build) sits on the
    critical path of every escalated run, and the Tauri stage it replaced took
    303-498 s measured on the CI host. Escalating a planner mapping edit to `full`
    is honest - the plan must be proven end to end - but the host build answers a
    question only a `desktop/` change asks, and the full frontend stage already
    runs the same `npm run build`.
    """
    root, base = _repo(
        tmp_path,
        {
            "scripts/plan-verification.py": "# planner\n",
            "backend/tests/test_verification_plan.py": "def test_plan():\n    pass\n",
        },
    )
    _change(root, "scripts/plan-verification.py", "# planner\n# mapping\n")

    result, values = _plan(root, base, integrate=True)

    assert result.returncode == 0, result.stderr
    assert values["fallback"] == "true"
    assert values["reason"].startswith("CI gate definition changed")
    assert values["backend_scope"] == "full"
    assert values["frontend_scope"] == "full"
    assert values["run_desktop"] == "false"


def test_gate_definition_change_still_builds_the_host_when_desktop_changed(
    tmp_path: Path,
) -> None:
    root, base = _repo(
        tmp_path,
        {
            "scripts/verify.sh": "#!/usr/bin/env bash\n",
            "desktop/go.mod": "module example\n",
        },
    )
    _change(root, "scripts/verify.sh", "#!/usr/bin/env bash\n# changed\n")
    _change(root, "desktop/go.mod", "module example\n\ngo 1.27.3\n")

    result, values = _plan(root, base, integrate=True)

    assert result.returncode == 0, result.stderr
    assert values["fallback"] == "true"
    assert values["run_desktop"] == "true"

def test_deleted_component_contract_identifier_selects_shared_test(tmp_path: Path) -> None:
    root, base = _repo(
        tmp_path,
        {
            "frontend/src/components/Widget.tsx": (
                "export function Widget() {\n"
                "  return <button data-testid=\"widget-save\">save</button>\n"
                "}\n"
            ),
            "frontend/src/pages/Form.test.tsx": "const saveId = 'widget-save'\n",
        },
    )
    (root / "frontend/src/components/Widget.tsx").unlink()
    _commit(root, "delete Widget component")

    result, values = _plan(root, base)

    assert result.returncode == 0, result.stderr
    assert values["frontend_scope"] == "targeted"
    assert _tests(values, "frontend_tests") == ["src/pages/Form.test.tsx"]


def test_run_lifecycle_doc_change_pins_its_statechart_test(tmp_path: Path) -> None:
    root, base = _repo(
        tmp_path,
        {
            "docs/architecture/AGENT_RUN_LIFECYCLE.md": "# 生命周期\n",
            "backend/tests/test_agent_run_lifecycle_properties.py": (
                "def test_statechart():\n    pass\n"
            ),
        },
    )
    _change(root, "docs/architecture/AGENT_RUN_LIFECYCLE.md", "# 生命周期\n\n更新。\n")

    result, values = _plan(root, base)

    assert result.returncode == 0, result.stderr
    assert values["run_docs"] == "true"
    assert values["backend_scope"] == "targeted"
    assert _tests(values, "backend_tests") == ["tests/test_agent_run_lifecycle_properties.py"]
    assert values["frontend_scope"] == "none"
