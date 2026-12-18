#!/usr/bin/env python3
"""Unified Windows VM verification entry (doctor / dry-run / journey)."""
from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONTAINER = "omarchy-windows"
HELPER = Path("/usr/bin/omarchy-windows-vm")
JOURNEYS = ("smoke", "business", "acceptance")
RUN_ID_RE = r"[A-Za-z0-9_-]{1,64}"
TIMEOUT_MIN = 30
TIMEOUT_MAX = 3600
STATUS_PASS = "PASS"
STATUS_FAIL = "FAIL"
STATUS_BLOCKED = "BLOCKED"
STATUS_NOT_RUN = "NOT RUN"
EXIT = {"PASS": 0, "FAIL": 1, "USAGE": 2, "BLOCKED": 3}


class Blocked(RuntimeError):
    pass


def run(args, *, timeout=30, check=False, env=None, cwd=None):
    try:
        proc = subprocess.run(
            args,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
            env=env,
            cwd=cwd,
        )
    except FileNotFoundError:
        return subprocess.CompletedProcess(args, 127, "", f"not found: {args[0]}")
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(args, 124, "", f"timeout after {timeout}s")
    if check and proc.returncode != 0:
        raise RuntimeError(f"command failed ({proc.returncode}): {args}: {proc.stderr.strip()}")
    return proc


def now():
    return time.strftime("%Y-%m-%dT%H:%M:%S%z")


def share_dir(env=None):
    env = os.environ if env is None else env
    override = env.get("ZHIFAN_WINDOWS_VM_SHARE")
    return Path(override) if override else Path.home() / "Windows"


def state_dir(env=None):
    env = os.environ if env is None else env
    base = env.get("XDG_STATE_HOME") or str(Path.home() / ".local" / "state")
    return Path(base) / "zhifan-verify"


def credentials_path(env=None):
    env = os.environ if env is None else env
    home = Path(env["HOME"]) if env.get("HOME") else Path.home()
    return home / ".config" / "windows" / "credentials"


def git_identity(root=ROOT):
    sha = run(["git", "rev-parse", "HEAD"], cwd=root).stdout.strip()
    status = run(["git", "status", "--porcelain"], cwd=root).stdout.splitlines()
    return sha, [line for line in status if line.strip()]


def docker_state(container=CONTAINER):
    proc = run(["docker", "inspect", "--format", "{{.State.Status}}", container], timeout=15)
    if proc.returncode == 127:
        return "docker-missing"
    if proc.returncode != 0:
        return "missing"
    value = proc.stdout.strip()
    return value or "unknown"


def kvm_exists() -> bool:
    return Path("/dev/kvm").exists()


def launcher_status(share, *, live=False, observe=3.0):
    marker = Path(share) / "zhifan-verify" / "launcher.ready"
    if not marker.is_file():
        return None
    try:
        data = json.loads(marker.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    try:
        age = time.time() - marker.stat().st_mtime
    except OSError:
        age = None
    data["_ageSeconds"] = age
    data["_fresh"] = age is not None and -120 <= age <= 30
    data["_live"] = False
    if live:
        # VM wall-clock timezone can differ from the host, so a live launcher
        # is proven by observing its heartbeat file change, not by clock skew.
        data["_fresh"] = False
        try:
            first = (marker.stat().st_mtime_ns, marker.read_bytes())
        except OSError:
            return None
        deadline = time.monotonic() + observe
        second = first
        while time.monotonic() < deadline:
            time.sleep(0.25)
            try:
                second = (marker.stat().st_mtime_ns, marker.read_bytes())
            except OSError:
                return None
            if second != first:
                break
        if second == first:
            return data
        try:
            fresh = json.loads(second[1].decode("utf-8"))
        except (OSError, ValueError):
            return None
        try:
            fresh["_ageSeconds"] = time.time() - marker.stat().st_mtime
        except OSError:
            fresh["_ageSeconds"] = None
        fresh["_fresh"] = True
        fresh["_live"] = True
        return fresh
    return data


def anchor_state():
    anchors = {
        "storage": Path("/var/lib/omarchy/windows/mounts/users/1000/storage"),
        "shared": Path("/var/lib/omarchy/windows/mounts/users/1000/shared"),
    }
    info = {}
    mounts = Path("/proc/self/mountinfo").read_text(encoding="utf-8", errors="replace")
    for name, path in anchors.items():
        info[name] = {
            "path": str(path),
            "mounted": f" {path} " in mounts,
            "exists": path.exists(),
        }
    return info


def doctor_checks(env=None, share=None):
    env = os.environ if env is None else env
    share = share or share_dir(env)
    checks = []

    def add(name, status, detail):
        checks.append({"name": name, "status": status, "detail": detail})

    platform_name = run(["uname", "-s"]).stdout.strip()
    machine = run(["uname", "-m"]).stdout.strip()
    if platform_name == "Linux" and not env.get("WSL_INTEROP"):
        add("platform", STATUS_PASS, f"native Linux {machine}")
    else:
        add("platform", STATUS_BLOCKED, f"native Linux required (found {platform_name}, WSL={bool(env.get('WSL_INTEROP'))})")

    if kvm_exists():
        add("kvm", STATUS_PASS, "/dev/kvm available")
    else:
        add("kvm", STATUS_BLOCKED, "/dev/kvm missing")

    if HELPER.is_file():
        add("omarchy-vm-helper", STATUS_PASS, str(HELPER))
    else:
        add("omarchy-vm-helper", STATUS_BLOCKED, f"missing {HELPER}")

    state = docker_state()
    if state in ("running", "exited", "created", "paused"):
        add("vm-container", STATUS_PASS, f"{CONTAINER}: {state}")
    else:
        add("vm-container", STATUS_BLOCKED, f"{CONTAINER}: {state}")

    home = Path(env["HOME"]) if env.get("HOME") else Path.home()
    image = home / ".windows" / "data.img"
    if image.is_file() and image.stat().st_size >= 1 << 30:
        add("vm-disk", STATUS_PASS, f"{image} ({image.stat().st_size} bytes)")
    else:
        add("vm-disk", STATUS_BLOCKED, f"Windows disk image missing or too small: {image}")

    anchors = anchor_state()
    mounted = all(item["mounted"] for item in anchors.values())
    add("vm-mounts", STATUS_PASS if mounted else STATUS_BLOCKED,
        "bind mounts active" if mounted else "bind mounts inactive; start through omarchy-windows-vm so anchors stay bound")

    if share.is_dir() and os.access(share, os.W_OK):
        add("share-dir", STATUS_PASS, str(share))
    else:
        add("share-dir", STATUS_BLOCKED, f"missing or not writable: {share}")

    creds = credentials_path(env)
    if creds.is_file():
        add("credentials-file", STATUS_PASS, f"{creds} (not printed)")
    else:
        add("credentials-file", STATUS_BLOCKED, f"missing {creds}")

    launcher = launcher_status(share, live=True)
    if launcher is None:
        add("windows-launcher", STATUS_BLOCKED, "no launcher heartbeat; run the one-time bootstrap in Windows")
    elif not launcher.get("_fresh"):
        add("windows-launcher", STATUS_BLOCKED,
            f"heartbeat stale (age={launcher.get('_ageSeconds')}s); Windows session logged in?")
    else:
        detail = f"pid={launcher.get('pid')} live={launcher.get('_live')} age={launcher.get('_ageSeconds'):.0f}s"
        if not launcher.get("python"):
            add("windows-launcher", STATUS_BLOCKED, detail + " but python runtime not found on Windows")
        elif not launcher.get("webview2"):
            add("windows-launcher", STATUS_BLOCKED, detail + " but WebView2 runtime not found on Windows")
        else:
            add("windows-launcher", STATUS_PASS, detail)

    if state == "running":
        add("vm-state", STATUS_PASS, "VM already running; a run will not stop or take over the session")
    else:
        add("vm-state", STATUS_PASS, f"VM {state}; a run will start it and restore stopped state afterwards")
    return checks


def summarize(checks):
    if any(c["status"] == STATUS_BLOCKED for c in checks):
        return STATUS_BLOCKED
    if any(c["status"] == STATUS_FAIL for c in checks):
        return STATUS_FAIL
    return STATUS_PASS


def print_checks(checks):
    for check in checks:
        print(f"{check['status']:8} {check['name']}: {check['detail']}")


def parse_timeout(value):
    try:
        seconds = int(value)
    except ValueError as error:
        raise argparse.ArgumentTypeError("timeout must be an integer number of seconds") from error
    if not TIMEOUT_MIN <= seconds <= TIMEOUT_MAX:
        raise argparse.ArgumentTypeError(f"timeout must be between {TIMEOUT_MIN} and {TIMEOUT_MAX} seconds")
    return seconds


def parse_session(value):
    if not re.fullmatch(RUN_ID_RE, value):
        raise argparse.ArgumentTypeError("session must match [A-Za-z0-9_-]{1,64}")
    return value


def parse_args(argv):
    parser = argparse.ArgumentParser(prog="verify-windows-vm.sh", description="Windows VM acceptance entry")
    parser.add_argument("--doctor", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--journey", choices=JOURNEYS)
    parser.add_argument("--reuse-build", action="store_true")
    parser.add_argument("--timeout", type=parse_timeout, default=420)
    parser.add_argument("--share", default=None)
    parser.add_argument("--session", type=parse_session, default=None)
    args = parser.parse_args(argv)
    if args.doctor and (args.dry_run or args.journey or args.reuse_build or args.session):
        parser.error("--doctor only inspects the environment")
    if not args.doctor and not args.dry_run and args.journey is None:
        parser.error("--journey is required unless --doctor or --dry-run is given")
    return args


def build_plan(journey, share, timeout, root=ROOT, env=None, checks=None):
    sha, dirty = git_identity(root)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    run_id = f"{stamp}-{os.getpid()}"
    return {
        "candidateSha": sha,
        "dirty": bool(dirty),
        "runId": run_id,
        "journey": journey,
        "share": str(share),
        "evidence": str(Path(root) / ".logs" / "verify-windows-vm" / run_id),
        "timeoutSeconds": timeout,
        "steps": [
            "acquire local VM verification lock",
            "record original VM state and start it through omarchy-windows-vm when stopped",
            "stage candidate artifacts into the shared folder with SHA and nonce manifest",
            "submit one whitelisted journey request to the fixed Windows launcher",
            "validate result runs the same runId, SHA, journey and nonce",
            "copy evidence into the repository and restore the original VM state",
        ],
        "doctor": checks if checks is not None else doctor_checks(env, share),
    }


def request_shape(run_id, sha, journey, nonce, payload_sha, timeout):
    return {
        "version": 1,
        "runId": run_id,
        "sha": sha,
        "journey": journey,
        "nonce": nonce,
        "payload": f"stages/{run_id}.zip",
        "payloadSha256": payload_sha,
        "timeoutSeconds": timeout,
        "createdAt": now(),
    }


def validate_request(req):
    if not isinstance(req, dict):
        return "request is not an object"
    if req.get("version") != 1:
        return "unsupported request version"
    if not re.fullmatch(RUN_ID_RE, str(req.get("runId", ""))):
        return "invalid runId"
    if not re.fullmatch(r"[0-9a-f]{40}", str(req.get("sha", ""))):
        return "invalid sha"
    if req.get("journey") not in JOURNEYS:
        return "journey not whitelisted"
    if not re.fullmatch(r"[0-9a-f]{16,64}", str(req.get("nonce", ""))):
        return "invalid nonce"
    if req.get("payload") != f"stages/{req.get('runId')}.zip":
        return "payload path must equal stages/<runId>.zip"
    if not re.fullmatch(r"[0-9a-f]{64}", str(req.get("payloadSha256", ""))):
        return "invalid payload hash"
    timeout = req.get("timeoutSeconds")
    if type(timeout) is not int or not TIMEOUT_MIN <= timeout <= TIMEOUT_MAX:
        return f"timeoutSeconds must be an integer between {TIMEOUT_MIN} and {TIMEOUT_MAX}"
    return ""


def validate_result(result, run_id, sha, journey, nonce):
    if not isinstance(result, dict):
        return "result is not an object"
    if result.get("runId") != run_id:
        return "runId mismatch"
    if result.get("sha") != sha:
        return "sha mismatch"
    if result.get("journey") != journey:
        return "journey mismatch"
    if result.get("nonce") != nonce:
        return "nonce mismatch (stale result)"
    if result.get("status") not in (STATUS_PASS, STATUS_FAIL, STATUS_BLOCKED):
        return "invalid status"
    checks = result.get("checks")
    if not isinstance(checks, list) or not checks:
        return "no checks recorded"
    if any(not isinstance(c, dict) for c in checks):
        return "invalid check entry"
    if any(c.get("status") not in (STATUS_PASS, STATUS_FAIL, STATUS_BLOCKED) for c in checks):
        return "invalid check status"
    if result["status"] == STATUS_PASS and any(c["status"] != STATUS_PASS for c in checks):
        return "PASS with non-passing checks"
    if result["status"] == STATUS_FAIL and not any(c["status"] == STATUS_FAIL for c in checks):
        return "FAIL without a failing check"
    if result.get("startedAt") and req_time_after(result.get("finishedAt"), result.get("startedAt")) is False:
        return "finishedAt before startedAt"
    return ""


def req_time_after(finished, started):
    if not isinstance(finished, str) or not isinstance(started, str):
        return True
    return finished >= started


def sha256_file(path):
    digest = hashlib.sha256()
    with open(path, "rb") as stream:
        for chunk in iter(lambda: stream.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def atomic_write_text(path, text):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + f".tmp-{os.getpid()}")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def stage_candidate(root, share, run_id, sha, dirty, journey, nonce, timeout, reuse_build):
    work = Path(tempfile.mkdtemp(prefix="zf-winvm-", dir="/tmp"))
    try:
        build_cmd = [sys.executable, str(Path(root) / "desktop" / "scripts" / "verification_build.py"), str(work)]
        if reuse_build:
            build_cmd.append("--reuse")
        proc = run(build_cmd, timeout=900, cwd=root)
        if proc.returncode != 0:
            raise Blocked(f"artifact build failed: {(proc.stderr or proc.stdout)[-800:]}")
        for source, target in (
            (Path(root) / "VERSION.json", work / "repo" / "VERSION.json"),
            (Path(root) / "backend" / "pyproject.toml", work / "repo" / "backend" / "pyproject.toml"),
        ):
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)
        shutil.copytree(Path(root) / "backend" / "app", work / "repo" / "backend" / "app", dirs_exist_ok=True)
        manifest = {
            "version": 1,
            "runId": run_id,
            "sha": sha,
            "dirty": bool(dirty),
            "journey": journey,
            "nonce": nonce,
            "createdAt": now(),
        }
        (work / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        if not re.fullmatch(RUN_ID_RE, str(run_id)):
            raise Blocked("invalid runId")
        stages = Path(share) / "zhifan-verify" / "stages"
        stages.mkdir(parents=True, exist_ok=True)
        zip_path = stages / f"{run_id}.zip"
        tmp_zip = zip_path.with_name(zip_path.name + ".tmp")
        with zipfile.ZipFile(tmp_zip, "w", compression=zipfile.ZIP_STORED) as archive:
            for path in sorted(work.rglob("*")):
                if path.is_file():
                    archive.write(path, path.relative_to(work).as_posix())
        os.replace(tmp_zip, zip_path)
        payload_sha = sha256_file(zip_path)
        request = request_shape(run_id, sha, journey, nonce, payload_sha, timeout)
        reason = validate_request(request)
        if reason:
            raise Blocked(f"invalid request: {reason}")
        return zip_path, payload_sha, request
    finally:
        shutil.rmtree(work, ignore_errors=True)


def wait_for_launcher(share, timeout=120):
    marker = Path(share) / "zhifan-verify" / "launcher.ready"
    deadline = time.monotonic() + timeout
    previous = None
    while time.monotonic() < deadline:
        try:
            signature = (marker.stat().st_mtime_ns, marker.read_bytes())
        except OSError:
            signature = None
        if signature is not None and previous is not None and signature != previous:
            status = launcher_status(share)
            if status is not None:
                status["_fresh"] = True
                status["_live"] = True
                return status
        if signature is not None:
            previous = signature
        status = launcher_status(share)
        if status and status.get("_fresh"):
            return status
        time.sleep(2)
    return None


def console_login(share):
    script = ROOT / "scripts" / "windows_vm_console_login.mjs"
    frontend_modules = ROOT / "frontend" / "node_modules"
    env = dict(os.environ, NODE_PATH=str(frontend_modules))
    proc = run(["node", str(script)], timeout=90, env=env)
    return proc.returncode == 0, (proc.stderr or proc.stdout).strip()


def start_vm(env):
    proc = run(["pkexec", str(HELPER), "__priv", "up_wait"], timeout=240, env=env)
    if proc.returncode != 0:
        raise Blocked(f"cannot start Windows VM: {(proc.stderr or proc.stdout).strip() or 'pkexec failed'}")
    return True


def stop_vm():
    # Keep the existing exited container (and its bind-mount data); compose down
    # would remove it, which is not the stopped state this run observed.
    proc = run(["docker", "stop", CONTAINER], timeout=160)
    if proc.returncode != 0:
        return False, (proc.stderr or proc.stdout).strip()
    state = docker_state()
    if state != "exited":
        return False, f"container state after stop is {state}"
    return True, ""


def claim_run_id(env, run_id):
    directory = state_dir(env) / "run-ids"
    directory.mkdir(parents=True, exist_ok=True)
    marker = directory / run_id
    try:
        descriptor = os.open(marker, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError as error:
        raise Blocked(f"session {run_id} was already used; choose a new --session or let the default generate one") from error
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        handle.write(now() + "\n")


def with_lock(env):
    directory = state_dir(env)
    directory.mkdir(parents=True, exist_ok=True)
    handle = open(directory / "windows-vm.lock", "w")
    try:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError as error:
        handle.close()
        raise Blocked("another Windows VM verification run holds the lock") from error
    return handle


def collect_evidence(share, run_id, destination):
    destination = Path(destination)
    destination.mkdir(parents=True, exist_ok=True)
    share_meta = Path(share) / "zhifan-verify"
    for name, target in (
        (share_meta / "results" / run_id, destination / "windows"),
        (share_meta / "requests" / f"{run_id}.json", destination / "request.json"),
    ):
        if not name.exists():
            continue
        if name.is_dir():
            shutil.copytree(name, target, dirs_exist_ok=True)
        else:
            shutil.copyfile(name, target)
    result_path = destination / "windows" / "result.json"
    if result_path.is_file():
        try:
            result = json.loads(result_path.read_text(encoding="utf-8"))
            (destination / "result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        except ValueError:
            pass


def cleanup_share(share, run_id):
    if not re.fullmatch(RUN_ID_RE, str(run_id)):
        raise Blocked("refusing cleanup for invalid runId")
    share_meta = Path(share) / "zhifan-verify"
    targets = [
        share_meta / "requests" / f"{run_id}.json",
        share_meta / "stages" / f"{run_id}.zip",
        share_meta / "results" / run_id,
    ]
    for target in targets:
        try:
            if target.is_dir():
                shutil.rmtree(target)
            elif target.exists():
                target.unlink()
        except OSError:
            pass


def execute_journey(args):
    env = os.environ
    share = Path(args.share) if args.share else share_dir(env)
    run_id = args.session or f"{time.strftime('%Y%m%d-%H%M%S')}-{os.getpid()}"
    if not re.fullmatch(RUN_ID_RE, run_id):
        print("BLOCKED: session must match [A-Za-z0-9_-]{1,64}")
        return EXIT["BLOCKED"]
    checks = doctor_checks(env, share)
    preflight = [c for c in checks if c["name"] in {"platform", "kvm", "omarchy-vm-helper", "vm-container", "vm-disk", "share-dir", "credentials-file"}]
    blocked = [c for c in preflight if c["status"] == STATUS_BLOCKED]
    if blocked:
        print_checks(blocked)
        return EXIT["BLOCKED"]
    handle = None
    owns_run = False
    original_state = None
    started_by_us = False
    exit_code = EXIT["FAIL"]
    try:
        handle = with_lock(env)
        claim_run_id(env, run_id)
        owns_run = True
        original_state = docker_state()
        if original_state not in ("running", "exited"):
            raise Blocked(f"unsupported VM state {original_state}; stop/start through omarchy-windows-vm before verification")
        anchors = anchor_state()
        mounts_ok = all(item["mounted"] for item in anchors.values())
        if original_state == "running":
            if not mounts_ok:
                raise Blocked("VM container is running but bind mounts are inactive; stop it and start through omarchy-windows-vm")
        else:
            print("starting Windows VM through omarchy-windows-vm ...")
            started_by_us = True
            start_vm(env)
            if not all(item["mounted"] for item in anchor_state().values()):
                raise Blocked("bind mounts are still inactive after starting the Windows VM")
        sha, dirty = git_identity()
        nonce = hashlib.sha256(f"{run_id}:{sha}:{time.time_ns()}".encode()).hexdigest()[:32]
        launcher = launcher_status(share)
        if started_by_us and (launcher is None or not launcher.get("_fresh")):
            ok, detail = console_login(share)
            if not ok:
                print(f"console login attempt failed: {detail}")
        launcher = wait_for_launcher(share, timeout=90 if started_by_us else 15)
        if launcher is None or not launcher.get("_fresh"):
            raise Blocked("Windows launcher heartbeat is not fresh; log into the VM and start C:\\zf\\verify\\launcher.ps1")
        if not launcher.get("python"):
            raise Blocked("Python runtime not found on Windows; set ZHIFAN_WIN_PYTHON or provision C:\\zf\\app\\python")
        if not launcher.get("webview2"):
            raise Blocked("WebView2 runtime not found on Windows")
        print(f"staging candidate {sha[:12]} run={run_id} journey={args.journey} ...")
        zip_path, payload_sha, request = stage_candidate(ROOT, share, run_id, sha, dirty, args.journey, nonce, args.timeout, args.reuse_build)
        atomic_write_text(Path(share) / "zhifan-verify" / "requests" / f"{run_id}.json", json.dumps(request, ensure_ascii=False, indent=2))
        result_path = Path(share) / "zhifan-verify" / "results" / run_id / "result.json"
        deadline = time.monotonic() + args.timeout + 120
        result = None
        error = ""
        while time.monotonic() < deadline:
            if result_path.is_file():
                try:
                    candidate = json.loads(result_path.read_text(encoding="utf-8"))
                except ValueError:
                    time.sleep(1)
                    continue
                error = validate_result(candidate, run_id, sha, args.journey, nonce)
                if error:
                    break
                result = candidate
                break
            time.sleep(2)
        evidence = Path(ROOT) / ".logs" / "verify-windows-vm" / run_id
        collect_evidence(share, run_id, evidence)
        meta = {
            "runId": run_id,
            "journey": args.journey,
            "candidateSha": sha,
            "dirty": bool(dirty),
            "originalVmState": original_state,
            "startedByThisRun": started_by_us,
            "launcher": {k: v for k, v in (launcher or {}).items() if k != "_fresh"},
            "payloadSha256": payload_sha,
            "startedAt": now(),
            "evidence": str(evidence),
        }
        if result is None:
            meta["status"] = STATUS_FAIL
            meta["error"] = error or "timeout waiting for Windows result"
            atomic_write_text(evidence / "run-meta.json", json.dumps(meta, ensure_ascii=False, indent=2))
            print(f"FAIL: {meta['error']} (evidence: {evidence})")
            exit_code = EXIT["FAIL"]
        else:
            meta["status"] = result["status"]
            meta["result"] = result
            atomic_write_text(evidence / "run-meta.json", json.dumps(meta, ensure_ascii=False, indent=2))
            print(f"{result['status']}: journey={args.journey} run={run_id} candidate={sha[:12]}")
            for check in result.get("checks", []):
                print(f"  {check['status']:7} {check['name']}: {check.get('detail', '')}")
            print(f"evidence: {evidence}")
            exit_code = EXIT["PASS"] if result["status"] == STATUS_PASS else (EXIT["BLOCKED"] if result["status"] == STATUS_BLOCKED else EXIT["FAIL"])
    except Blocked as error:
        print(f"BLOCKED: {error}")
        exit_code = EXIT["BLOCKED"]
    finally:
        if owns_run:
            try:
                cleanup_share(share, run_id)
            except Blocked as error:
                print(f"BLOCKED: {error}")
                if exit_code == EXIT["PASS"]:
                    exit_code = EXIT["BLOCKED"]
        if started_by_us and original_state not in ("running", None):
            stopped, detail = stop_vm()
            if not stopped:
                print(f"WARN: could not restore VM stopped state: {detail}")
        if handle is not None:
            handle.close()
    return exit_code

def main(argv=None):
    args = parse_args(sys.argv[1:] if argv is None else argv)
    share = Path(args.share) if args.share else share_dir()
    if args.doctor:
        checks = doctor_checks(os.environ, share)
        print_checks(checks)
        return EXIT[summarize(checks)]
    if args.dry_run:
        checks = doctor_checks(os.environ, share)
        plan = build_plan(args.journey or "smoke", share, args.timeout, env=os.environ, checks=checks)
        print(json.dumps(plan, ensure_ascii=False, indent=2))
        return 0
    return execute_journey(args)


if __name__ == "__main__":
    sys.exit(main())
