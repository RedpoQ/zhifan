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

import os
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
    (root / "backend" / "app").mkdir(parents=True)
    (root / "backend" / "app" / "sample.py").write_text("value = 1\n", encoding="utf-8")
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "base")
    return root


def _policy(
    root: Path, *, extra_env: dict[str, str] | None = None
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(root / "scripts" / SCRIPT.name), "--base", "HEAD"],
        capture_output=True,
        text=True,
        check=False,
        env={**os.environ, **(extra_env or {})},
    )


def test_an_added_comment_fails_the_policy(tmp_path: Path) -> None:
    root = _repository(tmp_path)
    (root / "backend" / "app" / "sample.py").write_text(
        "value = 1\n# 这是新注释\n", encoding="utf-8"
    )

    result = _policy(root)

    assert result.returncode == 1
    assert "backend/app/sample.py:2" in result.stdout


def test_a_docstring_is_not_a_comment(tmp_path: Path) -> None:
    root = _repository(tmp_path)
    (root / "backend" / "app" / "sample.py").write_text(
        '"""说明。"""\nvalue = 1\n', encoding="utf-8"
    )

    result = _policy(root)

    assert result.returncode == 0, result.stdout + result.stderr


def test_the_policy_does_not_depend_on_the_developers_git_diff_prefix(tmp_path: Path) -> None:
    """A global ``diff.mnemonicprefix`` must not turn the gate into a no-op.

    With that setting git prints ``+++ w/app.py`` instead of ``+++ b/app.py``, so
    a parser that only knows ``b/`` finds no changed file, prints "0 changed
    Python files" and passes every added comment. The override arrives through
    the environment, so this fails until the script pins the prefix it parses
    instead of inheriting whatever the machine's config produces.
    """
    root = _repository(tmp_path)
    (root / "backend" / "app" / "sample.py").write_text(
        "value = 1\n# 这是新注释\n", encoding="utf-8"
    )

    result = _policy(
        root,
        extra_env={
            "GIT_CONFIG_COUNT": "1",
            "GIT_CONFIG_KEY_0": "diff.mnemonicprefix",
            "GIT_CONFIG_VALUE_0": "true",
        },
    )

    assert result.returncode == 1
    assert "backend/app/sample.py:2" in result.stdout


def test_an_external_diff_program_cannot_replace_the_gate(tmp_path: Path) -> None:
    """A diff driver replaces the whole patch, so the policy must refuse to use one.

    With ``GIT_EXTERNAL_DIFF`` set, git runs that program instead of producing a
    unified diff, so the parser sees no ``+++ b/`` header and passes a file that
    does have a new comment. That is the same silent pass as the prefix setting,
    reached another way.
    """
    root = _repository(tmp_path)
    (root / "backend" / "app" / "sample.py").write_text(
        "value = 1\n# 这是新注释\n", encoding="utf-8"
    )

    result = _policy(root, extra_env={"GIT_EXTERNAL_DIFF": "/bin/true"})

    assert result.returncode == 1
    assert "backend/app/sample.py:2" in result.stdout


def test_an_untracked_file_with_a_comment_fails(tmp_path: Path) -> None:
    root = _repository(tmp_path)
    (root / "backend" / "app" / "extra.py").write_text(
        "# 新文件的注释\nvalue = 2\n", encoding="utf-8"
    )

    result = _policy(root)

    assert result.returncode == 1
    assert "backend/app/extra.py:1" in result.stdout


def test_shebang_and_licence_headers_are_allowed(tmp_path: Path) -> None:
    root = _repository(tmp_path)
    (root / "backend" / "app" / "sample.py").write_text(
        "#!/usr/bin/env python3\n# SPDX-License-Identifier: MIT\nvalue = 1\n",
        encoding="utf-8",
    )

    result = _policy(root)

    assert result.returncode == 0, result.stdout + result.stderr


def test_comments_outside_backend_app_are_allowed(tmp_path: Path) -> None:
    root = _repository(tmp_path)
    (root / "backend" / "tests").mkdir(parents=True)
    (root / "backend" / "tests" / "test_fixture.py").write_text(
        "# test comment is allowed\nvalue = 1\n", encoding="utf-8"
    )
    (root / "scripts").mkdir(exist_ok=True)
    (root / "scripts" / "helper.py").write_text(
        "# script comment is allowed\nvalue = 1\n", encoding="utf-8"
    )

    result = _policy(root)

    assert result.returncode == 0, result.stdout + result.stderr
    assert "Python comment policy: PASS" in result.stdout
