"""Exercise the migration number gate against divergent Git histories."""

import subprocess
import sys
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[2] / "scripts/check_migration_numbers.py"
MIGRATIONS = Path("backend/app/storage/migrations")


def test_detects_remote_collision_in_worktree_and_committed_head(tmp_path):
    def git(*args):
        return subprocess.check_output(["git", *args], cwd=tmp_path, text=True).strip()

    def check(*args):
        return subprocess.run(
            [sys.executable, str(SCRIPT), *args], cwd=tmp_path,
            capture_output=True, text=True, check=False,
        )

    git("init", "-q", "-b", "main")
    git("config", "user.name", "Migration Gate Test")
    git("config", "user.email", "migration@example.invalid")
    git("commit", "--allow-empty", "-qm", "branch point")
    git("branch", "task")
    migrations = tmp_path / MIGRATIONS
    migrations.mkdir(parents=True)
    (migrations / "m0024_main.py").touch()
    git("add", ".")
    git("commit", "-qm", "main migration")
    git("update-ref", "refs/remotes/origin/main", "HEAD")
    assert check("--head", "HEAD").returncode == 0

    git("switch", "-q", "task")
    collision = migrations / "m0024_task.py"
    collision.parent.mkdir(parents=True, exist_ok=True)
    collision.touch()
    local = check()
    assert local.returncode == 1
    assert "m0024_task.py conflicts with origin/main:" in local.stdout
    assert "m0024_main.py" in local.stdout
    git("add", ".")
    git("commit", "-qm", "colliding migration")
    assert check("--head", "HEAD").returncode == 1

    collision.rename(migrations / "m0258_task.py")
    assert check().returncode == 0
    (migrations / "m0258_other.py").touch()
    assert check().returncode == 1
