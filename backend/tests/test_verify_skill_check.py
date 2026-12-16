"""Behavior tests for scripts/check_verify_skill.py.

The verification map is an index of paths and drivers. These tests prove the
checker fails when a map cites a file that is gone, when a driver nothing
launches sits in the skill, or when the desktop map uses a status word outside
the fixed list, and stays quiet for the evidence artifacts and routes the map
legitimately names. Both skill roots are exercised: the browser map and the
desktop map.
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
CHECKER = REPO_ROOT / "scripts" / "check_verify_skill.py"

# The Pi/Agent-Skills discovery pointer defers to the authoritative document.
POINTER_DOC = ".agents/skills/verify/SKILL.md"
POINTER_TEXT = "正文只有一个来源：`.claude/skills/verify/SKILL.md`。\n"
FEATURE_TICK = chr(96)
BROWSER_ENTRY_SCRIPT = "scripts/verify-backend-flow.sh"
BROWSER_JOURNEY_DRIVER = ".claude/skills/verify/scripts/lib/journey.mjs"
FEATURE_MAP_FIELDS = "\n".join(
    (
        f"- {FEATURE_TICK}entry_linux{FEATURE_TICK}: {FEATURE_TICK}VERIFY_BROWSER=1 bash scripts/verify-backend-flow.sh{FEATURE_TICK}",
        f"- {FEATURE_TICK}verify_case{FEATURE_TICK}: {FEATURE_TICK}.claude/skills/verify/scripts/lib/journey.mjs#driver{FEATURE_TICK}",
    )
) + "\n"

# The desktop map is a second skill root with its own document, drivers,
# pointer and status vocabulary.
DESKTOP_DIR = ".claude/skills/verify-zhifan-desktop"
DESKTOP_POINTER_DOC = ".agents/skills/verify-zhifan-desktop/SKILL.md"
DESKTOP_POINTER_TEXT = f"正文只有一个来源：`{DESKTOP_DIR}/SKILL.md`。\n"
DESKTOP_SKILL_MD = f"驱动见 `{DESKTOP_DIR}/scripts/harness.mjs`。\n"


def _write(root: Path, rel: str, text: str) -> Path:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _desktop_root(
    root: Path,
    *,
    skill_md: str = DESKTOP_SKILL_MD,
    feature_md: str = "状态：`NOT RUN`。\n",
    driver_name: str = "harness.mjs",
    pointer_md: str | None = DESKTOP_POINTER_TEXT,
) -> Path:
    _write(root, f"{DESKTOP_DIR}/SKILL.md", skill_md)
    _write(root, f"{DESKTOP_DIR}/features/README.md", feature_md)
    if driver_name:
        _write(root, f"{DESKTOP_DIR}/scripts/{driver_name}", "// driver\n")
    if pointer_md is not None:
        _write(root, DESKTOP_POINTER_DOC, pointer_md)
    return root


def _skill_root(
    tmp_path: Path,
    *,
    skill_md: str,
    feature_md: str = "本地工作台 `IMPLEMENTED`。\n",
    feature_fields: str = FEATURE_MAP_FIELDS,
    driver_name: str = "drive-browser.mjs",
    pointer_md: str | None = POINTER_TEXT,
    desktop: bool = True,
) -> Path:
    root = tmp_path / "repo"
    _write(root, ".claude/skills/verify/SKILL.md", skill_md)
    _write(root, ".claude/skills/verify/features/coach-workbench.md", feature_md + "\n" + feature_fields)
    _write(root, ".claude/skills/verify/scripts/drive-browser.mjs", "// driver\n")
    _write(root, BROWSER_ENTRY_SCRIPT, "#!/usr/bin/env bash\n")
    _write(root, BROWSER_JOURNEY_DRIVER, "// driver\n")
    if driver_name and driver_name != "drive-browser.mjs":
        _write(root, f".claude/skills/verify/scripts/{driver_name}", "// driver\n")
    if pointer_md is not None:
        _write(root, POINTER_DOC, pointer_md)
    if desktop:
        _desktop_root(root)
    return root


def _run(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(CHECKER), "--repo-root", str(root), *args],
        capture_output=True,
        text=True,
    )


def test_missing_cited_path_is_named(tmp_path: Path) -> None:
    root = _skill_root(
        tmp_path,
        skill_md="驱动见 `.claude/skills/verify/scripts/drive-browser.mjs`。\n",
        feature_md="入口在 `scripts/verify-gone.sh`。\n",
    )

    result = _run(root)

    assert result.returncode == 1, result.stdout
    assert (
        ".claude/skills/verify/features/coach-workbench.md:1: "
        "cited path missing -> scripts/verify-gone.sh"
    ) in result.stdout


def test_existing_skill_relative_path_passes(tmp_path: Path) -> None:
    root = _skill_root(
        tmp_path,
        skill_md="驱动见 `.claude/skills/verify/scripts/drive-browser.mjs`。\n",
        feature_md="功能索引见 `features/README.md`。\n",
    )
    _write(root, ".claude/skills/verify/features/README.md", "索引\n")

    result = _run(root)

    assert result.returncode == 0, result.stdout
    assert "PASS" in result.stdout


def test_unreferenced_driver_fails(tmp_path: Path) -> None:
    root = _skill_root(
        tmp_path,
        skill_md="本 Skill 只跑手工步骤。\n",
        driver_name="orphan-driver.mjs",
    )

    result = _run(root)

    assert result.returncode == 1, result.stdout
    assert (
        ".claude/skills/verify/scripts/orphan-driver.mjs is not referenced by the skill"
    ) in result.stdout


def test_evidence_artifacts_and_routes_are_not_paths(tmp_path: Path) -> None:
    root = _skill_root(
        tmp_path,
        skill_md=(
            "驱动见 `.claude/skills/verify/scripts/drive-browser.mjs`。\n"
            "证据：`counts.json`、`01-upload-empty.png`、`repo/data/index/zhifan.sqlite3`。\n"
            "目录：`.logs/verify-backend-flow/<run-id>/`、`data/`、`features/`。\n"
            "路由：`/upload`、`/threads/:threadId`、`GET /api/study-threads/:id`。\n"
            "命令：`VERIFY_BROWSER=1 bash scripts/verify-backend-flow.sh`。\n"
        ),
    )

    result = _run(root)

    assert result.returncode == 0, result.stdout
    assert "cited repo paths ........ 0 problem(s)" in result.stdout


# --- Agent-Skills pointers ------------------------------------------------


def test_pointer_must_exist(tmp_path: Path) -> None:
    """Pi discovers the verification skill through the pointer, not the map."""
    root = _skill_root(
        tmp_path,
        skill_md="驱动见 `.claude/skills/verify/scripts/drive-browser.mjs`。\n",
        pointer_md=None,
    )

    result = _run(root)

    assert result.returncode == 1, result.stdout
    assert (
        f"{POINTER_DOC}: agent-skills pointer is missing -> "
        ".claude/skills/verify/SKILL.md"
    ) in result.stdout


def test_pointer_to_missing_claude_document_is_named(tmp_path: Path) -> None:
    """A pointer whose target moved must fail instead of silently keeping the path."""
    root = tmp_path / "repo"
    _write(root, POINTER_DOC, POINTER_TEXT)
    _write(root, ".claude/skills/verify/features/coach-workbench.md", "`IMPLEMENTED`。\n")

    result = _run(root)

    assert result.returncode == 1, result.stdout
    assert (
        f"{POINTER_DOC}: points at .claude/skills/verify/SKILL.md, which does not exist"
    ) in result.stdout


def test_pointer_must_name_the_authoritative_document(tmp_path: Path) -> None:
    root = _skill_root(
        tmp_path,
        skill_md="驱动见 `.claude/skills/verify/scripts/drive-browser.mjs`。\n",
        pointer_md="本 Skill 自带全部规则。\n",
    )

    result = _run(root)

    assert result.returncode == 1, result.stdout
    assert (
        f"{POINTER_DOC}: does not name .claude/skills/verify/SKILL.md"
    ) in result.stdout


def test_cited_paths_inside_the_pointer_are_checked(tmp_path: Path) -> None:
    root = _skill_root(
        tmp_path,
        skill_md="驱动见 `.claude/skills/verify/scripts/drive-browser.mjs`。\n",
        pointer_md=(
            "正文在 `.claude/skills/verify/SKILL.md`，"
            "入口在 `scripts/verify-gone.sh`。\n"
        ),
    )

    result = _run(root)

    assert result.returncode == 1, result.stdout
    assert f"{POINTER_DOC}:1: cited path missing -> scripts/verify-gone.sh" in result.stdout


# --- The desktop skill is a second root ------------------------------------


def test_desktop_cited_path_is_named(tmp_path: Path) -> None:
    """The desktop map cites repository paths too, and a stale one must be named."""
    root = _skill_root(tmp_path, skill_md="驱动见 `.claude/skills/verify/scripts/drive-browser.mjs`。\n")
    _desktop_root(
        root,
        skill_md=DESKTOP_SKILL_MD + "探索入口在 `scripts/explore-gone.mjs`。\n",
    )

    result = _run(root)

    assert result.returncode == 1, result.stdout
    assert (
        f"{DESKTOP_DIR}/SKILL.md:2: cited path missing -> scripts/explore-gone.mjs"
    ) in result.stdout


def test_desktop_unreferenced_driver_fails(tmp_path: Path) -> None:
    """A scenario driver under scripts/drive/ counts as a driver."""
    root = _skill_root(tmp_path, skill_md="驱动见 `.claude/skills/verify/scripts/drive-browser.mjs`。\n")
    _write(root, f"{DESKTOP_DIR}/scripts/drive/orphan-journey.mjs", "// driver\n")

    result = _run(root)

    assert result.returncode == 1, result.stdout
    assert (
        f"{DESKTOP_DIR}/SKILL.md: driver "
        f"{DESKTOP_DIR}/scripts/drive/orphan-journey.mjs is not referenced by the skill"
    ) in result.stdout


def test_desktop_status_word_outside_the_vocabulary_is_named(tmp_path: Path) -> None:
    """A self-made status makes the map unreadable for whoever keys on it."""
    root = _skill_root(tmp_path, skill_md="驱动见 `.claude/skills/verify/scripts/drive-browser.mjs`。\n")
    _desktop_root(
        root,
        feature_md="`IMPLEMENTED`。状态：`DONE`（本轮只登记入口）。\n",
    )

    result = _run(root)

    assert result.returncode == 1, result.stdout
    assert (
        f"{DESKTOP_DIR}/features/README.md:1: status word 'DONE' is not one of"
    ) in result.stdout


def test_desktop_vocabulary_status_words_pass(tmp_path: Path) -> None:
    root = _skill_root(tmp_path, skill_md="驱动见 `.claude/skills/verify/scripts/drive-browser.mjs`。\n")
    _desktop_root(
        root,
        feature_md=(
            "| 状态 | 判定 |\n"
            "| `IMPLEMENTED` | 源码有路径 |\n"
            "| `PARTIAL` | 部分接通 |\n"
            "| `VERIFIED` | 有运行证据 |\n"
            "| `NOT RUN` | 本轮没跑 |\n"
            "| `BLOCKED` | 环境不具备条件 |\n"
            "环境变量 `ZHIFAN_PYTHON_PATH` 与 `$DISPLAY` 不是状态词。\n"
        ),
    )

    result = _run(root)

    assert result.returncode == 0, result.stdout
    assert "status words ............ 0 problem(s)" in result.stdout


def test_missing_desktop_skill_root_is_named(tmp_path: Path) -> None:
    """Deleting the desktop map must fail instead of silently checking one root."""
    root = _skill_root(
        tmp_path,
        skill_md="驱动见 `.claude/skills/verify/scripts/drive-browser.mjs`。\n",
        desktop=False,
    )

    result = _run(root)

    assert result.returncode == 1, result.stdout
    assert f"{DESKTOP_DIR}: verification skill root is missing" in result.stdout


def test_root_flag_checks_one_map(tmp_path: Path) -> None:
    """--root narrows the run to one map, which is what makes a failure debuggable."""
    root = _skill_root(tmp_path, skill_md="驱动见 `.claude/skills/verify/scripts/drive-browser.mjs`。\n")
    _desktop_root(root, feature_md="状态：`DONE`。\n")

    both = _run(root)
    browser_only = _run(root, "--root", "verify")

    assert both.returncode == 1, both.stdout
    assert browser_only.returncode == 0, browser_only.stdout
    assert DESKTOP_DIR not in browser_only.stdout


def _fields(entry_linux: str, *extra: tuple[str, str]) -> str:
    lines = [f"- {FEATURE_TICK}entry_linux{FEATURE_TICK}: {FEATURE_TICK}{entry_linux}{FEATURE_TICK}"]
    lines.extend(
        f"- {FEATURE_TICK}{key}{FEATURE_TICK}: {FEATURE_TICK}{value}{FEATURE_TICK}"
        for key, value in extra
    )
    return "\n".join(lines) + "\n"


def test_wrapper_entry_resolves_frontend_driver_and_anchor(tmp_path: Path) -> None:
    """frontend-node changes cwd, so its script and anchor resolve under frontend/."""
    root = _skill_root(
        tmp_path,
        skill_md="驱动见 `.claude/skills/verify/scripts/drive-browser.mjs`。\n",
        feature_fields=_fields(
            "bash scripts/frontend-node.sh node scripts/sweep-controls.mjs",
            ("verify_case", "frontend/scripts/sweep-controls.mjs#ROUTE_MANIFEST"),
        ),
    )
    _write(root, "scripts/frontend-node.sh", "#!/usr/bin/env bash\n")
    _write(root, "frontend/scripts/sweep-controls.mjs", "const ROUTE_MANIFEST = []\n")

    result = _run(root)

    assert result.returncode == 0, result.stdout
    assert "feature entries ......... 0 problem(s)" in result.stdout


def test_runnable_entry_linux_rejects_a_desktop_script(tmp_path: Path) -> None:
    root = _skill_root(
        tmp_path,
        skill_md="驱动见 `.claude/skills/verify/scripts/drive-browser.mjs`。\n",
        feature_fields=_fields(
            "pwsh -File desktop/scripts/verify-windows.ps1",
            ("verify_case", "desktop/scripts/verify-windows.ps1#import-markdown"),
        ),
    )
    _write(root, "desktop/scripts/verify-windows.ps1", "# import-markdown\n")

    result = _run(root)

    assert result.returncode == 1, result.stdout
    assert (
        "entry_linux must run on Linux; desktop script belongs to verify-zhifan-desktop -> "
        "desktop/scripts/verify-windows.ps1"
    ) in result.stdout


def test_verify_case_must_match_the_linux_entry_driver(tmp_path: Path) -> None:
    root = _skill_root(
        tmp_path,
        skill_md="驱动见 `.claude/skills/verify/scripts/drive-browser.mjs`。\n",
        feature_fields=_fields(
            "node frontend/scripts/check-free-journey-browser.mjs",
            ("verify_case", "frontend/scripts/other.mjs#no_executable_instrument"),
        ),
    )
    _write(root, "frontend/scripts/check-free-journey-browser.mjs", "// no_executable_instrument\n")
    _write(root, "frontend/scripts/other.mjs", "// no_executable_instrument\n")

    result = _run(root)

    assert result.returncode == 1, result.stdout
    assert (
        "verify_case source frontend/scripts/other.mjs does not match entry_linux driver "
        "(frontend/scripts/check-free-journey-browser.mjs)"
    ) in result.stdout


def test_entry_linux_none_requires_a_reason(tmp_path: Path) -> None:
    root = _skill_root(
        tmp_path,
        skill_md="驱动见 `.claude/skills/verify/scripts/drive-browser.mjs`。\n",
        feature_fields=_fields("none"),
    )

    result = _run(root)

    assert result.returncode == 1, result.stdout
    assert "entry_linux is none but entry_linux_reason is missing" in result.stdout


def test_entry_linux_none_with_reason_and_no_desktop_entry_passes(tmp_path: Path) -> None:
    root = _skill_root(
        tmp_path,
        skill_md="驱动见 `.claude/skills/verify/scripts/drive-browser.mjs`。\n",
        feature_fields=_fields("none", ("entry_linux_reason", "尚无已提交的 Linux 驱动")),
    )

    result = _run(root)

    assert result.returncode == 0, result.stdout


def test_desktop_only_feature_keeps_the_pair_and_desktop_anchor(tmp_path: Path) -> None:
    root = _skill_root(
        tmp_path,
        skill_md="驱动见 `.claude/skills/verify/scripts/drive-browser.mjs`。\n",
        feature_fields=_fields(
            "none",
            ("entry_linux_reason", "需要 Windows 桌面与 Provider"),
            ("entry_wsl", "bash desktop/scripts/verify-windows.sh business"),
            ("entry_windows", "pwsh -NoProfile -File desktop/scripts/verify-windows.ps1 -Journey business"),
            ("verify_case", "desktop/scripts/verify-windows.ps1#import-markdown-through-shell"),
        ),
    )
    _write(root, "desktop/scripts/verify-windows.sh", "#!/usr/bin/env bash\n")
    _write(root, "desktop/scripts/verify-windows.ps1", "# import-markdown-through-shell\n")

    result = _run(root)

    assert result.returncode == 0, result.stdout
    assert "feature entries ......... 0 problem(s)" in result.stdout


def test_runnable_linux_entry_rejects_a_duplicate_desktop_pair(tmp_path: Path) -> None:
    root = _skill_root(
        tmp_path,
        skill_md="驱动见 `.claude/skills/verify/scripts/drive-browser.mjs`。\n",
        feature_fields=_fields(
            "VERIFY_BROWSER=1 bash scripts/verify-backend-flow.sh",
            ("verify_case", ".claude/skills/verify/scripts/lib/journey.mjs#driver"),
            ("entry_wsl", "bash desktop/scripts/verify-windows.sh business"),
            ("entry_windows", "pwsh -NoProfile -File desktop/scripts/verify-windows.ps1 -Journey business"),
        ),
    )
    _write(root, "desktop/scripts/verify-windows.sh", "#!/usr/bin/env bash\n")
    _write(root, "desktop/scripts/verify-windows.ps1", "# import-markdown-through-shell\n")

    result = _run(root)

    assert result.returncode == 1, result.stdout
    assert (
        "entry_linux is runnable, so entry_wsl/entry_windows must not duplicate a desktop entry"
    ) in result.stdout

def test_browser_verify_case_must_name_a_journey_driver(tmp_path: Path) -> None:
    root = _skill_root(
        tmp_path,
        skill_md="驱动见 `.claude/skills/verify/scripts/drive-browser.mjs`。\n",
        feature_fields=_fields(
            "VERIFY_BROWSER=1 bash scripts/verify-backend-flow.sh",
            ("verify_case", ".claude/skills/verify/scripts/lib/other.mjs#driver"),
        ),
    )
    _write(root, ".claude/skills/verify/scripts/lib/other.mjs", "// driver\n")

    result = _run(root)

    assert result.returncode == 1, result.stdout
    assert (
        "verify_case source .claude/skills/verify/scripts/lib/other.mjs is not a browser journey driver"
    ) in result.stdout
