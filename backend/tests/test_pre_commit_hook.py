"""The pre-commit hook's import-order ratchet and its failure diagnostics.

The hook shipped with only its comment-policy half covered, so the I001 ratchet
had no test: breaking it failed nothing. These tests commit in a throwaway
repository with the real hook and the real ruff, and require the hook to block,
pass, keep existing debt, and tell a check that could not run apart from a new
violation.
"""
from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
HOOK = REPO_ROOT / ".githooks" / "pre-commit"
POLICY = REPO_ROOT / "scripts" / "check_new_python_comments.py"
PYPROJECT = REPO_ROOT / "backend" / "pyproject.toml"
RUFF_BIN = REPO_ROOT / "backend" / ".venv" / "bin"


def _git(root: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(root), *args], capture_output=True, text=True, check=False
    )
    assert result.returncode == 0, result.stderr
    return result.stdout.strip()


def _hook_repository(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    (root / "scripts").mkdir(parents=True)
    (root / ".githooks").mkdir()
    (root / "backend" / "app").mkdir(parents=True)
    shutil.copy(POLICY, root / "scripts" / POLICY.name)
    shutil.copy(HOOK, root / ".githooks" / "pre-commit")
    (root / ".githooks" / "pre-commit").chmod(0o755)
    shutil.copy(PYPROJECT, root / "backend" / "pyproject.toml")
    _git(root, "init", "-q")
    _git(root, "config", "user.email", "hook@example.invalid")
    _git(root, "config", "user.name", "hook")
    _git(root, "config", "core.hooksPath", ".githooks")
    (root / "backend" / "app" / "sample.py").write_text("value = 1\n", encoding="utf-8")
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "base")
    return root


def _commit(root: Path, message: str, *, skip_lint: bool = False) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(root), "commit", "-qm", message],
        capture_output=True,
        text=True,
        check=False,
        env={
            **os.environ,
            "PATH": f"{RUFF_BIN}:{os.environ['PATH']}",
            "SKIP_LINT": "1" if skip_lint else "0",
        },
    )


def test_the_hook_blocks_new_import_order_violations(tmp_path: Path) -> None:
    root = _hook_repository(tmp_path)
    (root / "backend" / "app" / "sample.py").write_text(
        "import sys\nimport os\n\nvalue = 1\n", encoding="utf-8"
    )
    _git(root, "add", "-A")

    result = _commit(root, "unsorted imports")

    assert result.returncode != 0
    assert "I001" in result.stdout + result.stderr
    assert _git(root, "log", "-1", "--pretty=%s") == "base"


def test_the_hook_allows_a_commit_whose_imports_are_ordered(tmp_path: Path) -> None:
    root = _hook_repository(tmp_path)
    (root / "backend" / "app" / "sample.py").write_text(
        "import os\nimport sys\n\nvalue = os.sep + sys.version\n", encoding="utf-8"
    )
    _git(root, "add", "-A")

    result = _commit(root, "ordered imports")

    assert result.returncode == 0, result.stdout + result.stderr
    assert _git(root, "log", "-1", "--pretty=%s") == "ordered imports"


def test_the_hook_lets_a_file_keep_its_existing_debt(tmp_path: Path) -> None:
    root = _hook_repository(tmp_path)
    (root / "backend" / "app" / "sample.py").write_text(
        "import sys\nimport os\n\nvalue = 1\n", encoding="utf-8"
    )
    _git(root, "add", "-A")
    seeded = _commit(root, "seed debt", skip_lint=True)
    assert seeded.returncode == 0, seeded.stdout + seeded.stderr

    (root / "backend" / "app" / "sample.py").write_text(
        "import sys\nimport os\n\nvalue = 1\nother = 2\n", encoding="utf-8"
    )
    _git(root, "add", "-A")
    result = _commit(root, "add a line")

    assert result.returncode == 0, result.stdout + result.stderr
    assert _git(root, "log", "-1", "--pretty=%s") == "add a line"


def test_the_hook_reports_a_broken_check_instead_of_a_new_comment(tmp_path: Path) -> None:
    root = _hook_repository(tmp_path)
    (root / "backend" / "app" / "sample.py").write_bytes(b"value = 1\n# caf\xe9\n")
    _git(root, "add", "-A")

    result = _commit(root, "undecodable file")

    assert result.returncode != 0
    output = result.stdout + result.stderr
    assert "无法运行" in output
    assert "新增了注释" not in output
