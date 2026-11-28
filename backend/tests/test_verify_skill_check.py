"""Behavior tests for scripts/check_verify_skill.py.

The verification map is an index of paths and drivers. These tests prove the
checker fails when the map cites a file that is gone or when a driver nothing
launches sits in the skill, and stays quiet for the evidence artifacts and routes
the map legitimately names.
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
CHECKER = REPO_ROOT / "scripts" / "check_verify_skill.py"


def _write(root: Path, rel: str, text: str) -> Path:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _skill_root(
    tmp_path: Path,
    *,
    skill_md: str,
    feature_md: str = "本地工作台 `IMPLEMENTED`。\n",
    driver_name: str = "drive-browser.mjs",
) -> Path:
    root = tmp_path / "repo"
    _write(root, ".claude/skills/verify/SKILL.md", skill_md)
    _write(root, ".claude/skills/verify/features/coach-workbench.md", feature_md)
    if driver_name:
        _write(root, f".claude/skills/verify/scripts/{driver_name}", "// driver\n")
    return root


def _run(root: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(CHECKER), "--repo-root", str(root)],
        capture_output=True,
        text=True,
    )


def test_missing_cited_path_is_named(tmp_path: Path) -> None:
    root = _skill_root(
        tmp_path,
        skill_md="驱动见 `.claude/skills/verify/scripts/drive-browser.mjs`。\n",
        feature_md="入口在 `scripts/verify-backend-flow.sh`。\n",
    )

    result = _run(root)

    assert result.returncode == 1, result.stdout
    assert (
        ".claude/skills/verify/features/coach-workbench.md:1: "
        "cited path missing -> scripts/verify-backend-flow.sh"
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
