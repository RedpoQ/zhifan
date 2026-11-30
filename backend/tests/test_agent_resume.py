"""Check recovery output and delivery at the Herdr CLI boundary."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

TOOL = Path(__file__).resolve().parents[2] / "scripts" / "agent-resume.py"
QUOTA = 'magpie API error (429): {"limit_window_minutes":300,"message":"Codex: The usage limit has been reached"}'


@pytest.fixture
def herdr(tmp_path: Path) -> Path:
    fake = tmp_path / "hc"
    fake.write_text(
        f"#!{sys.executable}\n"
        """import json, os, sys
from pathlib import Path

command, *args = sys.argv[1:]
assert args.pop() == '--json'
state = Path(os.environ['FAKE_HERDR'])
input = json.loads(state.read_text())
with state.with_suffix('.calls').open('a') as log:
    log.write(json.dumps([command, *args]) + '\\n')
if command == 'ls':
    result = {'terminals': [{'address': 'wsl/t7', 'status': 'error'}, {'address': 't8', 'status': 'done'}]}
elif command == 'get':
    changed = input['race'] and len(state.with_suffix('.calls').read_text().splitlines()) >= 4
    result = {
        'address': args[0], 'state': 'live', 'turn': 3,
        'status': {'state': 'working' if changed else 'error', 'msg': 'Task title from Pi'},
        'title': 'Task title from terminal',
        'labels': {'resume.task': 'Verify the CLI', 'resume.done': 'G12 passed', 'resume.todo': 'finish CI replay',
                   'resume.model': 'magpie/auto/deepseek-v4.1-flash-free'},
    }
elif command == 'read':
    assert args == ['wsl/t7', '--lines', '0']
    result = {'text': input['screen']}
elif command == 'send':
    assert args[0] == 'wsl/t7'
    result = {'started': input['started']}
else:
    raise AssertionError(command)
print(json.dumps(result))
""",
        encoding="utf-8",
    )
    fake.chmod(0o755)
    return fake


def _run(herdr: Path, screen: str, *args: str, race: bool = False, started: bool = True):
    state = herdr.parent / "state.json"
    state.write_text(json.dumps({"screen": screen, "race": race, "started": started}), encoding="utf-8")
    result = subprocess.run(
        [sys.executable, str(TOOL), "--hc", str(herdr), *args],
        env={**os.environ, "FAKE_HERDR": str(state)},
        capture_output=True,
        text=True,
    )
    calls = [json.loads(line) for line in state.with_suffix(".calls").read_text().splitlines()]
    return result, calls


def test_quota_error_prints_checkpoint_without_sending(herdr: Path) -> None:
    result, calls = _run(herdr, QUOTA)
    assert result.returncode == 0
    assert "wsl/t7 额度 429（可恢复）" in result.stdout
    assert "Verify the CLI" in result.stdout
    assert "G12 passed" in result.stdout
    assert "finish CI replay" in result.stdout
    assert "magpie/auto/deepseek-v4.1-flash-free" in result.stdout
    assert "eligible_promo" not in result.stdout
    assert [call[0] for call in calls] == ["ls", "get", "read"]


def test_latest_non_quota_error_blocks_delivery(herdr: Path) -> None:
    result, calls = _run(herdr, f"{QUOTA}\nHTTP 403 forbidden", "--send", "wsl/t7")
    assert result.returncode == 1
    assert "hc read wsl/t7" in result.stdout
    assert not any(call[0] == "send" for call in calls)


def test_status_change_blocks_delivery(herdr: Path) -> None:
    result, calls = _run(herdr, QUOTA, "--send", "wsl/t7", race=True)
    assert result.returncode == 1
    assert "终端状态已变化" in result.stderr
    assert not any(call[0] == "send" for call in calls)


@pytest.mark.parametrize("started", [True, False])
def test_explicit_send_delivers_one_resume_message(herdr: Path, started: bool) -> None:
    result, calls = _run(herdr, QUOTA, "--send", "wsl/t7", started=started)
    assert result.returncode == (0 if started else 1)
    sends = [call for call in calls if call[0] == "send"]
    assert len(sends) == 1
    assert sends[0][1] == "wsl/t7"
    assert "G12 passed" in sends[0][2] and "finish CI replay" in sends[0][2]
    output = result.stdout if started else result.stderr
    assert ("已开始续跑" if started else "先运行 hc read wsl/t7 核对") in output
