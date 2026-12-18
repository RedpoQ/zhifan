"""Behavioral guards for the Omarchy Windows VM verification entry.

The repository now verifies Windows in a real VM through a constrained request
to a fixed launcher, so the orchestrator's safety rules are pinned here: a
doctor/dry-run never mutates state, a result only counts when runId/SHA/journey/
nonce all match the request, a held lock blocks a second heavy run, the VM is
stopped again only when this run started it, and shared-folder cleanup removes
only this run's files. Journey names stay identical across the Linux entry, the
PowerShell whitelist and the fixed journey driver.
"""
from __future__ import annotations

import importlib.util
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from types import ModuleType

import pytest

ROOT = Path(__file__).resolve().parents[2]
ENTRY = ROOT / "scripts" / "windows_vm_verify.py"
JOURNEY_PS1 = ROOT / "desktop" / "scripts" / "verify-windows-vm-journey.ps1"
LAUNCHER_PS1 = ROOT / "desktop" / "scripts" / "windows-vm" / "launcher.ps1"
BOOTSTRAP_PS1 = ROOT / "desktop" / "scripts" / "windows-vm" / "bootstrap.ps1"
SHA = "0123456789abcdef0123456789abcdef01234567"


def load_entry() -> ModuleType:
    spec = importlib.util.spec_from_file_location("windows_vm_verify_under_test", ENTRY)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def valid_request(module: ModuleType, **overrides):
    request = module.request_shape(
        "run-1",
        SHA,
        "smoke",
        "0123456789abcdef0123456789abcdef",
        "a" * 64,
        60,
    )
    request.update(overrides)
    return request


def valid_result(module: ModuleType, **overrides):
    result = {
        "runId": "run-1",
        "sha": SHA,
        "journey": "smoke",
        "nonce": "0123456789abcdef0123456789abcdef",
        "status": "PASS",
        "startedAt": "2026-12-18T08:00:00",
        "finishedAt": "2026-12-18T08:00:10",
        "checks": [{"name": "release-starts", "status": "PASS", "detail": "ok"}],
    }
    result.update(overrides)
    return result


def test_doctor_is_read_only_and_reports_missing_launcher(tmp_path, monkeypatch):
    module = load_entry()
    home = tmp_path / "home"
    share = home / "Windows"
    share.mkdir(parents=True)
    (home / ".windows").mkdir()
    sparse = home / ".windows" / "data.img"
    with sparse.open("wb") as stream:
        stream.truncate(1 << 30)
    creds = home / ".config" / "windows"
    creds.mkdir(parents=True)
    (creds / "credentials").write_text("USERNAME=u\nPASSWORD=p\n", encoding="utf-8")
    helper = tmp_path / "omarchy-windows-vm"
    helper.write_text("#!/bin/sh\n", encoding="utf-8")
    before = sorted(str(path.relative_to(tmp_path)) for path in tmp_path.rglob("*"))
    monkeypatch.setattr(module, "HELPER", helper)
    monkeypatch.setattr(module, "kvm_exists", lambda: True)
    monkeypatch.setattr(module, "docker_state", lambda container=None: "exited")
    monkeypatch.setattr(
        module,
        "anchor_state",
        lambda: {"storage": {"path": "s", "mounted": True, "exists": True}, "shared": {"path": "x", "mounted": True, "exists": True}},
    )
    env = {"HOME": str(home), "XDG_STATE_HOME": str(home / "state")}
    checks = module.doctor_checks(env=env, share=share)
    by_name = {item["name"]: item for item in checks}
    assert by_name["windows-launcher"]["status"] == "BLOCKED"
    assert by_name["share-dir"]["status"] == "PASS"
    assert by_name["credentials-file"]["status"] == "PASS"
    after = sorted(str(path.relative_to(tmp_path)) for path in tmp_path.rglob("*"))
    assert before == after
    assert not (home / "state").exists()
    assert module.summarize(checks) == "BLOCKED"


def test_dry_run_prints_plan_without_side_effects(tmp_path, capsys, monkeypatch):
    module = load_entry()
    share = tmp_path / "Windows"
    share.mkdir()
    sentinel = share / "keep.txt"
    sentinel.write_text("keep", encoding="utf-8")
    monkeypatch.setattr(module, "doctor_checks", lambda env=None, share=None: [{"name": "platform", "status": "PASS", "detail": "ok"}])
    monkeypatch.setattr(module, "git_identity", lambda root=None: (SHA, [" M file"]))
    result = module.main(["--dry-run", "--journey", "business", "--share", str(share)])
    assert result == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["journey"] == "business"
    assert payload["candidateSha"] == SHA
    assert payload["dirty"] is True
    assert payload["steps"]
    assert sorted(path.name for path in share.iterdir()) == ["keep.txt"]
    assert sentinel.read_text(encoding="utf-8") == "keep"


def test_validate_request_rejects_unlisted_or_escaping_values():
    module = load_entry()
    assert module.validate_request(valid_request(module)) == ""
    assert "journey" in module.validate_request(valid_request(module, journey="arbitrary"))
    assert "payload" in module.validate_request(valid_request(module, payload="stages/../evil.zip"))
    assert "payload" in module.validate_request(valid_request(module, payload="stages/other.zip"))
    assert "nonce" in module.validate_request(valid_request(module, nonce="short"))
    assert "version" in module.validate_request(valid_request(module, version=2))
    assert "runId" in module.validate_request(valid_request(module, runId="run/../x"))
    assert "sha" in module.validate_request(valid_request(module, sha="ABC"))
    assert "timeoutSeconds" in module.validate_request(valid_request(module, timeoutSeconds=-1))
    assert "timeoutSeconds" in module.validate_request(valid_request(module, timeoutSeconds=9999))
    with pytest.raises(SystemExit) as session_error:
        module.parse_args(["--journey", "smoke", "--session", "../../victim"])
    assert session_error.value.code == 2
    with pytest.raises(SystemExit) as timeout_error:
        module.parse_args(["--journey", "smoke", "--timeout", "0"])
    assert timeout_error.value.code == 2


def test_validate_result_rejects_stale_and_inconsistent_results():
    module = load_entry()
    nonce = "0123456789abcdef0123456789abcdef"
    assert module.validate_result(valid_result(module), "run-1", SHA, "smoke", nonce) == ""
    assert "stale" in module.validate_result(valid_result(module, nonce="f" * 32), "run-1", SHA, "smoke", nonce)
    assert "sha" in module.validate_result(valid_result(module, sha="f" * 40), "run-1", SHA, "smoke", nonce)
    assert "journey" in module.validate_result(valid_result(module, journey="business"), "run-1", SHA, "smoke", nonce)
    assert "runId" in module.validate_result(valid_result(module, runId="run-2"), "run-1", SHA, "smoke", nonce)
    assert "no checks" in module.validate_result(valid_result(module, checks=[]), "run-1", SHA, "smoke", nonce)
    assert "invalid check entry" in module.validate_result(valid_result(module, checks=["x"]), "run-1", SHA, "smoke", nonce)
    bad_pass = valid_result(module, checks=[{"name": "x", "status": "FAIL", "detail": ""}])
    assert "non-passing" in module.validate_result(bad_pass, "run-1", SHA, "smoke", nonce)
    bad_fail = valid_result(module, status="FAIL")
    assert "without a failing check" in module.validate_result(bad_fail, "run-1", SHA, "smoke", nonce)
    backwards = valid_result(module, startedAt="2026-12-18T08:00:10", finishedAt="2026-12-18T08:00:00")
    assert "finishedAt" in module.validate_result(backwards, "run-1", SHA, "smoke", nonce)


def test_lock_blocks_a_second_heavy_run(tmp_path, monkeypatch):
    module = load_entry()
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    handle = module.with_lock(os.environ)
    try:
        with pytest.raises(module.Blocked):
            module.with_lock(os.environ)
    finally:
        handle.close()
    second = module.with_lock(os.environ)
    second.close()


def test_launcher_live_probe_requires_a_changed_heartbeat(tmp_path):
    module = load_entry()
    marker = tmp_path / "zhifan-verify" / "launcher.ready"
    marker.parent.mkdir(parents=True)
    payload = json.dumps({"pid": 7, "heartbeatAt": "1999-01-01T00:00:00", "python": "py", "webview2": "1"})
    marker.write_text(payload, encoding="utf-8")
    stale = module.launcher_status(tmp_path, live=True, observe=0.4)
    assert stale["_fresh"] is False
    assert stale["_live"] is False

    def writer():
        import time as _time
        _time.sleep(0.2)
        marker.write_text(payload.replace("1999", "2000"), encoding="utf-8")

    import threading
    thread = threading.Thread(target=writer)
    thread.start()
    live = module.launcher_status(tmp_path, live=True, observe=1.5)
    thread.join()
    assert live["_fresh"] is True
    assert live["_live"] is True


def test_launcher_status_uses_linux_file_age_not_windows_clock(tmp_path):
    module = load_entry()
    share = tmp_path
    marker = share / "zhifan-verify" / "launcher.ready"
    marker.parent.mkdir(parents=True)
    marker.write_text(json.dumps({"pid": 7, "heartbeatAt": "1999-01-01T00:00:00", "python": "py", "webview2": "1"}), encoding="utf-8")
    fresh = module.launcher_status(share)
    assert fresh["_fresh"] is True
    assert fresh["_ageSeconds"] < 30
    old = 1000000
    os.utime(marker, (old, old))
    stale = module.launcher_status(share)
    assert stale["_fresh"] is False
    assert module.launcher_status(tmp_path / "missing") is None


def test_cleanup_removes_only_this_run_files(tmp_path):
    module = load_entry()
    share = tmp_path
    meta = share / "zhifan-verify"
    for run_id in ("run-a", "run-b"):
        (meta / "requests").mkdir(parents=True, exist_ok=True)
        (meta / "stages").mkdir(parents=True, exist_ok=True)
        (meta / "results" / run_id).mkdir(parents=True, exist_ok=True)
        (meta / "requests" / f"{run_id}.json").write_text("{}", encoding="utf-8")
        (meta / "stages" / f"{run_id}.zip").write_bytes(b"zip")
        (meta / "results" / run_id / "result.json").write_text("{}", encoding="utf-8")
    victim = tmp_path / "victim"
    victim.mkdir()
    (victim / "keep.txt").write_text("keep", encoding="utf-8")
    with pytest.raises(module.Blocked):
        module.cleanup_share(share, "../../../victim")
    assert (victim / "keep.txt").read_text(encoding="utf-8") == "keep"
    module.cleanup_share(share, "run-a")
    assert not (meta / "requests" / "run-a.json").exists()
    assert not (meta / "stages" / "run-a.zip").exists()
    assert not (meta / "results" / "run-a").exists()
    assert (meta / "requests" / "run-b.json").is_file()
    assert (meta / "stages" / "run-b.zip").is_file()
    assert (meta / "results" / "run-b" / "result.json").is_file()


def prepare_execute(module: ModuleType, tmp_path: Path, monkeypatch, state: str, anchor_mounted: bool, result_status: str = "PASS"):
    repo = tmp_path / "repo"
    (repo / ".logs").mkdir(parents=True)
    share = tmp_path / "share"
    (share / "zhifan-verify").mkdir(parents=True)
    monkeypatch.setattr(module, "ROOT", repo)
    monkeypatch.setattr(module, "git_identity", lambda root=None: (SHA, []))
    monkeypatch.setattr(
        module,
        "doctor_checks",
        lambda env=None, share=None: [
            {"name": name, "status": "PASS", "detail": ""}
            for name in ("platform", "kvm", "omarchy-vm-helper", "vm-container", "vm-disk", "share-dir", "credentials-file")
        ],
    )
    container_state = {"value": state}
    calls = {"start": 0, "stop": 0, "login": 0}
    anchors = {
        "storage": {"path": "s", "mounted": anchor_mounted, "exists": True},
        "shared": {"path": "x", "mounted": anchor_mounted, "exists": True},
    }
    monkeypatch.setattr(module, "docker_state", lambda container=None: container_state["value"])
    monkeypatch.setattr(module, "anchor_state", lambda: anchors)

    def start_vm(env):
        calls["start"] += 1
        container_state["value"] = "running"
        anchors["storage"]["mounted"] = True
        anchors["shared"]["mounted"] = True
        return True

    def stop_vm():
        calls["stop"] += 1
        container_state["value"] = "exited"
        return True, ""

    monkeypatch.setattr(module, "start_vm", start_vm)
    monkeypatch.setattr(module, "stop_vm", stop_vm)
    monkeypatch.setattr(module, "console_login", lambda share: (calls.__setitem__("login", calls["login"] + 1) or True, ""))
    monkeypatch.setattr(module, "wait_for_launcher", lambda share, timeout=0: {"_fresh": True, "python": "py", "webview2": "1"})
    monkeypatch.setattr(module, "launcher_status", lambda share: {"_fresh": False, "python": "py", "webview2": "1"})
    monkeypatch.setattr(module, "cleanup_share", lambda share, run_id: None)

    def stage_candidate(root, share_arg, run_id, sha, dirty, journey, nonce, timeout, reuse_build):
        request = module.request_shape(run_id, sha, journey, nonce, "b" * 64, timeout)
        results = Path(share_arg) / "zhifan-verify" / "results" / run_id
        results.mkdir(parents=True, exist_ok=True)
        result = valid_result(module, runId=run_id, sha=sha, journey=journey, nonce=nonce, status=result_status)
        if result_status == "FAIL":
            result["checks"] = [{"name": "x", "status": "FAIL", "detail": "bad"}]
        (results / "result.json").write_text(json.dumps(result), encoding="utf-8")
        return Path("/tmp/fake.zip"), "b" * 64, request

    monkeypatch.setattr(module, "stage_candidate", stage_candidate)
    monkeypatch.setattr(module, "atomic_write_text", lambda path, text: Path(path).parent.mkdir(parents=True, exist_ok=True) or Path(path).write_text(text, encoding="utf-8"))
    return share, calls, repo


def test_journey_starts_stopped_vm_and_restores_stopped_state(tmp_path, monkeypatch):
    module = load_entry()
    share, calls, repo = prepare_execute(module, tmp_path, monkeypatch, "exited", anchor_mounted=False)
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    args = module.parse_args(["--journey", "smoke", "--share", str(share), "--session", "run-1"])
    code = module.execute_journey(args)
    assert code == 0
    assert calls["start"] == 1
    assert calls["login"] == 1
    assert calls["stop"] == 1
    meta = json.loads((repo / ".logs" / "verify-windows-vm" / "run-1" / "run-meta.json").read_text(encoding="utf-8"))
    assert meta["candidateSha"] == SHA
    assert meta["status"] == "PASS"
    assert meta["originalVmState"] == "exited"
    assert meta["startedByThisRun"] is True


def test_journey_leaves_running_vm_and_reports_fail(tmp_path, monkeypatch):
    module = load_entry()
    share, calls, repo = prepare_execute(module, tmp_path, monkeypatch, "running", anchor_mounted=True, result_status="FAIL")
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    args = module.parse_args(["--journey", "business", "--share", str(share), "--session", "run-1"])
    code = module.execute_journey(args)
    assert code == 1
    assert calls["start"] == 0
    assert calls["stop"] == 0
    meta = json.loads((repo / ".logs" / "verify-windows-vm" / "run-1" / "run-meta.json").read_text(encoding="utf-8"))
    assert meta["status"] == "FAIL"
    assert meta["startedByThisRun"] is False


def test_journey_rejects_a_stale_result_from_another_nonce(tmp_path, monkeypatch):
    module = load_entry()
    share, calls, repo = prepare_execute(module, tmp_path, monkeypatch, "running", anchor_mounted=True)
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))

    def tampered_stage(root, share_arg, run_id, sha, dirty, journey, nonce, timeout, reuse_build):
        request = module.request_shape(run_id, sha, journey, nonce, "b" * 64, timeout)
        results = Path(share_arg) / "zhifan-verify" / "results" / run_id
        results.mkdir(parents=True, exist_ok=True)
        stale = valid_result(module, runId=run_id, sha=sha, journey=journey, nonce="f" * 32)
        (results / "result.json").write_text(json.dumps(stale), encoding="utf-8")
        return Path("/tmp/fake.zip"), "b" * 64, request

    monkeypatch.setattr(module, "stage_candidate", tampered_stage)
    args = module.parse_args(["--journey", "smoke", "--share", str(share), "--session", "run-1"])
    code = module.execute_journey(args)
    assert code == 1
    meta = json.loads((repo / ".logs" / "verify-windows-vm" / "run-1" / "run-meta.json").read_text(encoding="utf-8"))
    assert meta["status"] == "FAIL"
    assert "nonce" in meta["error"]


def test_journey_rejects_reusing_a_session_id(tmp_path, monkeypatch, capsys):
    module = load_entry()
    share, calls, repo = prepare_execute(module, tmp_path, monkeypatch, "running", anchor_mounted=True)
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    args = module.parse_args(["--journey", "smoke", "--share", str(share), "--session", "run-1"])
    assert module.execute_journey(args) == 0
    capsys.readouterr()
    assert module.execute_journey(args) == 3
    assert "already used" in capsys.readouterr().out
    assert calls["start"] == 0 and calls["stop"] == 0


def write_share_sentinels(share: Path, run_id: str) -> list[Path]:
    meta = share / "zhifan-verify"
    paths = [
        meta / "requests" / f"{run_id}.json",
        meta / "stages" / f"{run_id}.zip",
        meta / "results" / run_id / "result.json",
    ]
    for path in paths:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("sentinel", encoding="utf-8")
    return paths


def test_journey_lock_conflict_returns_blocked_exit_code_without_cleanup(tmp_path, monkeypatch, capsys):
    module = load_entry()
    original_cleanup = module.cleanup_share
    share, calls, repo = prepare_execute(module, tmp_path, monkeypatch, "running", anchor_mounted=True)
    monkeypatch.setattr(module, "cleanup_share", original_cleanup)
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    sentinels = write_share_sentinels(share, "run-1")
    holder = module.with_lock(os.environ)
    try:
        args = module.parse_args(["--journey", "smoke", "--share", str(share), "--session", "run-1"])
        code = module.execute_journey(args)
    finally:
        holder.close()
    assert code == 3
    assert "BLOCKED" in capsys.readouterr().out
    assert calls["start"] == 0 and calls["stop"] == 0
    assert all(path.is_file() for path in sentinels)


def test_journey_reused_session_conflict_does_not_clean_active_run_files(tmp_path, monkeypatch, capsys):
    module = load_entry()
    original_cleanup = module.cleanup_share
    share, calls, repo = prepare_execute(module, tmp_path, monkeypatch, "running", anchor_mounted=True)
    monkeypatch.setattr(module, "cleanup_share", original_cleanup)
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    module.claim_run_id(os.environ, "run-1")
    sentinels = write_share_sentinels(share, "run-1")
    args = module.parse_args(["--journey", "smoke", "--share", str(share), "--session", "run-1"])
    code = module.execute_journey(args)
    assert code == 3
    assert "already used" in capsys.readouterr().out
    assert calls["start"] == 0 and calls["stop"] == 0
    assert all(path.is_file() for path in sentinels)


def test_journey_blocks_running_vm_with_inactive_bind_mounts(tmp_path, monkeypatch, capsys):
    module = load_entry()
    share, calls, repo = prepare_execute(module, tmp_path, monkeypatch, "running", anchor_mounted=False)
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    args = module.parse_args(["--journey", "smoke", "--share", str(share), "--session", "run-1"])
    code = module.execute_journey(args)
    assert code == 3
    assert "BLOCKED" in capsys.readouterr().out
    assert calls["start"] == 0 and calls["stop"] == 0


def test_journey_blocks_unsupported_vm_state(tmp_path, monkeypatch):
    module = load_entry()
    share, calls, repo = prepare_execute(module, tmp_path, monkeypatch, "paused", anchor_mounted=True)
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    args = module.parse_args(["--journey", "smoke", "--share", str(share), "--session", "run-1"])
    assert module.execute_journey(args) == 3
    assert calls["start"] == 0 and calls["stop"] == 0


def test_journey_stops_vm_if_start_fails_after_launch(tmp_path, monkeypatch):
    module = load_entry()
    share, calls, repo = prepare_execute(module, tmp_path, monkeypatch, "exited", anchor_mounted=False)

    def failing_start(env):
        calls["start"] += 1
        # The helper may have launched the container before its wait times out.
        container_state = "running"
        module.docker_state = lambda container=None: container_state
        raise module.Blocked("start timeout")

    monkeypatch.setattr(module, "start_vm", failing_start)
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    args = module.parse_args(["--journey", "smoke", "--share", str(share), "--session", "run-1"])
    assert module.execute_journey(args) == 3
    assert calls["stop"] == 1


def test_prepare_bootstrap_script_copies_fixed_files(tmp_path):
    share = tmp_path / "Windows"
    result = subprocess.run(
        ["bash", str(ROOT / "scripts" / "prepare-windows-vm-bootstrap.sh")],
        capture_output=True,
        text=True,
        check=False,
        env={**os.environ, "ZHIFAN_WINDOWS_VM_SHARE": str(share)},
    )
    assert result.returncode == 0, result.stderr
    bootstrap = share / "zhifan-verify" / "bootstrap"
    assert sorted(path.name for path in bootstrap.iterdir()) == [
        "bootstrap.ps1",
        "launcher.ps1",
        "verify-windows-vm-journey.ps1",
    ]
    for name in ("requests", "results", "stages"):
        assert (share / "zhifan-verify" / name).is_dir()


def test_launcher_bootstrap_and_journey_security_bounds_are_locked():
    launcher = LAUNCHER_PS1.read_text(encoding="utf-8")
    bootstrap = BOOTSTRAP_PS1.read_text(encoding="utf-8")
    journey = JOURNEY_PS1.read_text(encoding="utf-8")
    assert "[string]$manifest.nonce -ne [string]$Request.nonce" in launcher
    assert "Join-Path $InstallRoot 'verify-windows-vm-journey.ps1'" in launcher
    assert r"desktop\scripts\verify-windows-vm-journey.ps1" not in launcher
    assert "$Request.timeoutSeconds" in launcher
    assert "WaitForExit($timeoutSeconds * 1000)" in launcher
    assert "$result.nonce -ne [string]$Request.nonce" in launcher
    assert "$signature = [string]$request.nonce" in launcher
    assert "Copy-Item -Path (Join-Path $SourceDir 'verify-windows-vm-journey.ps1')" in bootstrap
    assert "[string]$Nonce = ''" in journey
    assert "Clear-SensitiveEnv" in journey
    assert r"frontend\.settled\s+ok=true" in journey
    assert "windowCount = @($parsedWindows.windows).Count" in journey
    assert "app934" not in launcher and "app934" not in journey


def test_journey_names_are_identical_across_entry_whitelist_and_driver():
    module = load_entry()
    expected = {"smoke", "business", "acceptance"}
    assert set(module.JOURNEYS) == expected
    journey_text = JOURNEY_PS1.read_text(encoding="utf-8")
    validate = re.search(r"ValidateSet\(([^)]*)\)", journey_text)
    assert validate is not None
    assert set(re.findall(r"'([a-z]+)'", validate.group(1))) == expected
    launcher_text = LAUNCHER_PS1.read_text(encoding="utf-8")
    listed = re.search(r"@\('smoke', 'business', 'acceptance'\)", launcher_text)
    assert listed is not None
    assert "Invoke-Expression" not in launcher_text
    assert " -Command" not in launcher_text
    assert "verify-windows-vm-journey.ps1" in launcher_text
    bootstrap_text = BOOTSTRAP_PS1.read_text(encoding="utf-8")
    assert "Startup" in bootstrap_text
    assert "Register-ScheduledTask" not in bootstrap_text


def test_vm_acceptance_journey_covers_deterministic_paths():
    journey = JOURNEY_PS1.read_text(encoding="utf-8")
    assert journey.isascii()
    assert "function Invoke-Acceptance {" in journey
    assert "'acceptance' { Invoke-Acceptance }" in journey
    assert "acceptance-journey" not in journey
    expected = {
        "acceptance-nomodel-reading-available",
        "acceptance-note-create-edit-readback",
        "acceptance-review-clock-proxy-scheduled",
        "acceptance-review-due-after-restart",
        "acceptance-coach-two-turn-context",
        "acceptance-practice-manual-verdict",
        "acceptance-preview-artifact",
        "acceptance-preview-untrusted",
        "acceptance-preview-bounds",
        "acceptance-cancel-inflight-code",
        "acceptance-cancel-no-residue",
        "acceptance-backend-exit-observed",
        "acceptance-backend-start-after-exit",
        "acceptance-backend-restart-healthy",
        "acceptance-nomodel-model-gate",
        "acceptance-provider-calls-zero",
        "acceptance-data-root-isolated",
        "acceptance-no-residual-worker",
    }
    for name in expected:
        assert f"'{name}'" in journey
    assert "'MODEL_NOT_CONFIGURED'" in journey
    assert "Clear-SensitiveEnv" in journey


def test_no_machine_specific_windows_python_paths_remain():
    forbidden = re.compile(r"C:\\Users\\[A-Za-z0-9_]+\\zhifan-win-venv|C:\\Users\\20634")
    targets = [
        ROOT / "desktop" / "scripts" / "verify-windows.ps1",
        ROOT / "desktop" / "scripts" / "verify-windows.sh",
        ROOT / "desktop" / "scripts" / "smoke-windows.ps1",
        ROOT / "desktop" / "scripts" / "verify-windows-vm-journey.ps1",
        ROOT / "desktop" / "scripts" / "windows-vm" / "launcher.ps1",
        ROOT / "desktop" / "scripts" / "windows-vm" / "bootstrap.ps1",
        ROOT / "scripts" / "drive.py",
        ROOT / "docs" / "DESKTOP_VERIFICATION.md",
        *sorted((ROOT / ".claude" / "skills").rglob("*.md")),
    ]
    offenders = []
    for path in targets:
        if not path.is_file():
            continue
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if forbidden.search(line):
                offenders.append(f"{path.relative_to(ROOT)}:{number}")
    assert offenders == []


def test_wsl_wrapper_reports_blocked_on_a_native_linux_host(tmp_path):
    environment = {key: value for key, value in os.environ.items() if key != "VERIFY_WINDOWS_DRYRUN"}
    environment["HOME"] = str(tmp_path)
    result = subprocess.run(
        ["bash", str(ROOT / "desktop" / "scripts" / "verify-windows.sh"), "shell"],
        capture_output=True,
        text=True,
        check=False,
        env=environment,
    )
    if result.returncode == 0:
        pytest.skip("this host has wslpath; native Linux guard does not apply")
    assert result.returncode == 3
    assert "BLOCKED" in result.stderr
    assert "verify-windows-vm.sh" in result.stderr
