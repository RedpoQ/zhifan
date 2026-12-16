"""Behavior tests for the two citation checks in scripts/check_docs_links.py.

Both fall into the same trap: a citation is valid on the machine that produced
the evidence and dead everywhere else.

* An untracked path (``.alma/``, ``.logs/``) exists on disk, so the filesystem
  link check passes and CI fails on a clean checkout.
* A quoted dependency version exists in prose, so nothing checks it against the
  manifest, and it drifts on the next upgrade.

These tests prove the checker names both, and stays quiet for the things that
are not citations: the documented evidence directory itself, a ``<run-id>``
path template, a tracked link target, and a historical version marked with
``allow-mygo-version``.
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
CHECKER = REPO_ROOT / "scripts" / "check_docs_links.py"

MYGO_PIN = "v1.0.0-beta.11"
GO_MOD = (
    "module zhifan/desktop\n"
    "\n"
    "require (\n"
    f"\tgithub.com/egoist/mygo {MYGO_PIN}\n"
    ")\n"
)


def _git(root: Path, *args: str) -> None:
    subprocess.run(
        ["git", *args],
        cwd=root,
        check=True,
        capture_output=True,
        text=True,
    )


def _repo(tmp_path: Path) -> Path:
    """A fixture repository that ignores the evidence trees, like the real one.

    Without those ignores the fixture would commit the very file it means to
    leave untracked, and every citation test would pass for the wrong reason.
    """
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-q")
    _git(root, "config", "user.email", "check@example.com")
    _git(root, "config", "user.name", "check")
    _write(root, ".gitignore", ".alma/\n.logs/\n")
    _git(root, "add", ".gitignore")
    _git(root, "commit", "-qm", "ignore evidence trees")
    return root


def _write(root: Path, rel: str, text: str) -> Path:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path

def _commit_all(root: Path) -> None:
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "fixture")


def _run(root: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(CHECKER), "--repo-root", str(root)],
        cwd=root,
        capture_output=True,
        text=True,
    )



def test_link_to_untracked_evidence_file_is_named(tmp_path: Path) -> None:
    root = _repo(tmp_path)
    _write(root, "README.md", "see [the run](.alma/evidence/2026-12-11-run.md)\n")
    _write(root, ".alma/evidence/2026-12-11-run.md", "evidence\n")
    _commit_all(root)

    result = _run(root)

    assert result.returncode == 1
    assert "link to untracked path" in result.stdout
    assert ".alma/evidence/2026-12-11-run.md" in result.stdout


def test_link_to_tracked_file_passes(tmp_path: Path) -> None:
    root = _repo(tmp_path)
    _write(root, "README.md", "see [the run](evidence/run.md)\n")
    _write(root, "evidence/run.md", "evidence\n")
    _commit_all(root)

    assert "link to untracked path" not in _run(root).stdout


def test_untracked_link_outside_the_repo_is_not_ours(tmp_path: Path) -> None:
    root = _repo(tmp_path)
    _write(root, "README.md", "see [notes](../outside/notes.md)\n")
    _commit_all(root)

    assert "link to untracked path" not in _run(root).stdout


def test_backticked_untracked_evidence_file_is_named(tmp_path: Path) -> None:
    root = _repo(tmp_path)
    _write(
        root,
        "docs/TEST_GATE.md",
        "# Gate\n\nThe run is `./.alma/evidence/2026-12-11-run.md`.\n",
    )
    _commit_all(root)

    result = _run(root)

    assert result.returncode == 1
    assert "cites untracked evidence" in result.stdout


def test_evidence_directory_and_run_id_template_are_not_citations(
    tmp_path: Path,
) -> None:
    root = _repo(tmp_path)
    _write(
        root,
        "docs/TEST_GATE.md",
        "# Gate\n\n"
        "Runs land in `.logs/`; a backend run writes `.logs/verify-backend-flow/<run-id>/repo/data`.\n",
    )
    _commit_all(root)

    assert "cites untracked evidence" not in _run(root).stdout



def test_stale_mygo_version_is_named(tmp_path: Path) -> None:
    root = _repo(tmp_path)
    _write(root, "desktop/go.mod", GO_MOD)
    _write(root, "desktop/README.md", "# Desktop\n\nDependency: `github.com/egoist/mygo v1.0.0-beta.6`.\n")
    _commit_all(root)

    result = _run(root)

    assert result.returncode == 1
    assert "mygo v1.0.0-beta.6 !=" in result.stdout
    assert MYGO_PIN in result.stdout


def test_current_mygo_version_passes(tmp_path: Path) -> None:
    root = _repo(tmp_path)
    _write(root, "desktop/go.mod", GO_MOD)
    _write(root, "desktop/README.md", f"# Desktop\n\nDependency: `github.com/egoist/mygo {MYGO_PIN}`.\n")
    _commit_all(root)

    assert "mygo v" not in _run(root).stdout


def test_historical_version_needs_the_escape_marker(tmp_path: Path) -> None:
    root = _repo(tmp_path)
    _write(root, "desktop/go.mod", GO_MOD)
    line = "the plan targeted `github.com/egoist/mygo v1.0.0-beta.6` allow-mygo-version\n"
    _write(root, "docs/MYGO_MIGRATION_PLAN.md", f"# Plan\n\n{line}")
    _commit_all(root)

    assert "mygo v1.0.0-beta.6 !=" not in _run(root).stdout


def test_missing_manifest_does_not_fail_the_check(tmp_path: Path) -> None:
    root = _repo(tmp_path)
    _write(root, "README.md", "# Repo\n\nNo desktop module here: `github.com/egoist/mygo v1.0.0-beta.6`?\n")
    _commit_all(root)

    assert "mygo v1.0.0-beta.6 !=" not in _run(root).stdout


def test_retired_host_term_in_current_doc_is_named(tmp_path: Path) -> None:
    root = _repo(tmp_path)
    _write(
        root,
        "docs/CURRENT_PRODUCT_SCOPE.md",
        "# 当前实现\n\n- 桌面壳由 Rust 负责进程。\n",
    )
    _commit_all(root)

    result = _run(root)

    assert result.returncode == 1, result.stdout
    assert (
        "docs/CURRENT_PRODUCT_SCOPE.md:3: retired host term 'Rust' in a current-state document"
    ) in result.stdout


def test_historical_section_and_qualifier_keep_retired_host_terms(tmp_path: Path) -> None:
    root = _repo(tmp_path)
    _write(
        root,
        "docs/CURRENT_PRODUCT_SCOPE.md",
        (
            "# 当前实现\n\n"
            "## 9. 历史候选\n\n"
            "Tauri 时期的方案保留为历史记录。\n\n"
            "## 2. 当前架构\n\n"
            "Tauri 退役后由 Go/MyGo 宿主接管。\n"
        ),
    )
    _commit_all(root)

    result = _run(root)

    assert "retired host terms ...... 0 problem(s)" in result.stdout
    assert "retired host term '" not in result.stdout

def test_retired_host_term_in_a_current_doc_code_fence_is_named(tmp_path: Path) -> None:
    root = _repo(tmp_path)
    _write(
        root,
        "docs/CURRENT_PRODUCT_SCOPE.md",
        "# 当前实现\n\n```bash\ncd frontend/src-tauri && cargo test\n```\n",
    )
    _commit_all(root)

    result = _run(root)

    assert result.returncode == 1, result.stdout
    assert "retired host term 'src-tauri'" in result.stdout


def test_single_old_character_does_not_excuse_a_current_host_claim(tmp_path: Path) -> None:
    root = _repo(tmp_path)
    _write(
        root,
        "docs/CURRENT_PRODUCT_SCOPE.md",
        "# 当前实现\n\n桌面壳仍由 Rust 实现，旧接口不变。\n",
    )
    _commit_all(root)

    result = _run(root)

    assert result.returncode == 1, result.stdout
    assert "retired host term 'Rust'" in result.stdout
