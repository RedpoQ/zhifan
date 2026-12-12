"""The new-comment policy has to reject a comment, not merely run.

`verify.sh` gates on `scripts/check_new_python_comments.py`, but the orchestration
test in `test_verify_script.py` replaces it with a fixture that prints PASS. So
nothing proved the policy rejects anything: replacing the whole body of `main` with
`return 0` left all 19 tests green (measured 2026-12-13). That is a gate nobody can
trust.

These tests copy the real script into a throwaway repository and require it to
fail on an added comment and pass when the added lines carry no comment.
"""
from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "check_new_python_comments.py"


def _git(root: Path, *arguments: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(root), *arguments], capture_output=True, text=True, check=False
    )
    assert result.returncode == 0, result.stderr
    return result.stdout


def _repository(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    (root / "scripts").mkdir(parents=True)
    shutil.copy(SCRIPT, root / "scripts" / SCRIPT.name)
    _git(root, "init", "-q")
    _git(root, "config", "user.email", "policy@example.com")
    _git(root, "config", "user.name", "policy")
    (root / "app.py").write_text("value = 1\n", encoding="utf-8")
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "base")
    return root


def _policy(root: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(root / "scripts" / SCRIPT.name), "--base", "HEAD"],
        capture_output=True,
        text=True,
        check=False,
    )


def test_an_added_comment_fails_the_policy(tmp_path: Path) -> None:
    root = _repository(tmp_path)
    (root / "app.py").write_text("value = 1\n# 这是新注释\n", encoding="utf-8")

    result = _policy(root)

    assert result.returncode == 1
    assert "app.py:2" in result.stdout


def test_a_docstring_is_not_a_comment(tmp_path: Path) -> None:
    root = _repository(tmp_path)
    (root / "app.py").write_text('"""说明。"""\nvalue = 1\n', encoding="utf-8")

    result = _policy(root)

    assert result.returncode == 0, result.stdout + result.stderr


def test_an_untracked_file_with_a_comment_fails(tmp_path: Path) -> None:
    root = _repository(tmp_path)
    (root / "extra.py").write_text("# 新文件的注释\nvalue = 2\n", encoding="utf-8")

    result = _policy(root)

    assert result.returncode == 1
    assert "extra.py:1" in result.stdout


def test_shebang_and_licence_headers_are_allowed(tmp_path: Path) -> None:
    root = _repository(tmp_path)
    (root / "app.py").write_text(
        "#!/usr/bin/env python3\n# SPDX-License-Identifier: MIT\nvalue = 1\n",
        encoding="utf-8",
    )

    result = _policy(root)

    assert result.returncode == 0, result.stdout + result.stderr
