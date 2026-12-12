from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
FEATURES = ROOT / ".claude" / "skills" / "verify" / "features"
EVIDENCE = ROOT / ".logs" / "verify-desktop"
TICK = chr(96)
FEATURE_METADATA = re.compile(
    r"^\s*-\s*" + re.escape(TICK) + r"(entry_wsl|entry_windows|verify_case)"
    + re.escape(TICK) + r":\s*" + re.escape(TICK) + r"([^\x60]+)"
    + re.escape(TICK) + r"\s*$"
)


def load_features() -> list[dict[str, Any]]:
    records = []
    for path in sorted(FEATURES.glob("*.md")):
        if path.name == "README.md":
            continue
        text = path.read_text(encoding="utf-8")
        fields = {}
        for line in text.splitlines():
            match = FEATURE_METADATA.match(line)
            if match:
                fields[match.group(1)] = match.group(2)
        missing = [key for key in ("entry_wsl", "entry_windows", "verify_case") if not fields.get(key)]
        if missing:
            raise ValueError(f"{path.name}: missing Feature Map fields: {', '.join(missing)}")
        entries = {
            key: [os.path.expandvars(part) for part in shlex.split(fields[key])]
            for key in ("entry_wsl", "entry_windows")
        }
        for key, command in entries.items():
            scripts = [part for part in command if Path(part).suffix in {".sh", ".ps1", ".mjs"}]
            if not scripts or any(not (ROOT / script).is_file() for script in scripts):
                raise ValueError(f"{path.name}: {key} must name an existing launch script")
        case = fields["verify_case"]
        if "#" not in case:
            raise ValueError(f"{path.name}: verify_case must be path#case-name")
        case_path, marker = case.split("#", 1)
        source = ROOT / case_path
        if not source.is_file() or marker not in source.read_text(encoding="utf-8", errors="replace"):
            raise ValueError(f"{path.name}: verify_case source or marker is missing: {case}")
        title = next((line[2:].strip() for line in text.splitlines() if line.startswith("# ")), path.stem)
        records.append({"name": path.stem, "title": title, **entries, "verify_case": case})
    names = [record["name"] for record in records]
    if not records:
        raise ValueError(f"no feature maps found under {FEATURES}")
    if len(names) != len(set(names)):
        raise ValueError("Feature Map names must be unique")
    return records


def emit(value: Any, as_json: bool) -> None:
    if as_json or not isinstance(value, list):
        print(json.dumps(value, ensure_ascii=False, indent=2))
        return
    for item in value:
        print(f"{item['name']}: {item['title']}\n  verify_case: {item['verify_case']}")


def is_wsl() -> bool:
    return os.name != "nt" and ("WSL_DISTRO_NAME" in os.environ or "WSL_INTEROP" in os.environ)


def windows_path(path: Path) -> str:
    if os.name == "nt":
        return str(path.resolve())
    result = subprocess.run(["wslpath", "-w", str(path.resolve())], capture_output=True, text=True, check=False)
    if result.returncode:
        raise ValueError(f"cannot translate path for Windows: {path}")
    return result.stdout.strip()


def latest_evidence(run_id: str | None) -> Path:
    if not EVIDENCE.is_dir():
        raise ValueError(f"no desktop evidence under {EVIDENCE}; run drive launch FEATURE first")
    candidates = sorted((path for path in EVIDENCE.iterdir() if path.is_dir()), key=lambda path: path.name)
    if run_id:
        target = EVIDENCE / run_id / "evidence"
        if not target.is_dir():
            raise ValueError(f"no evidence for run {run_id}; inspect {EVIDENCE}")
        return target
    candidates = [path for path in candidates if (path / "evidence").is_dir()]
    if not candidates:
        raise ValueError(f"no completed desktop evidence under {EVIDENCE}; run drive launch FEATURE first")
    return candidates[-1] / "evidence"


def state_snapshot(run_id: str | None) -> dict[str, Any]:
    evidence = latest_evidence(run_id)
    checks = json.loads((evidence / "checks.json").read_text(encoding="utf-8"))
    facts_path = evidence / "facts.json"
    counts_path = evidence / "db-counts.json"
    actions_path = evidence / "actions.jsonl"
    facts = json.loads(facts_path.read_text(encoding="utf-8")) if facts_path.exists() else {}
    db_counts = json.loads(counts_path.read_text(encoding="utf-8")) if counts_path.exists() else {}
    actions = []
    if actions_path.exists():
        for line in actions_path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                actions.append(json.loads(line))
    rows = checks if isinstance(checks, list) else checks.get("checks", [])
    failed = [item for item in rows if str(item.get("status", item.get("result", ""))).upper() != "PASS"]
    data_files = evidence / "data-files.txt"

    def read_evidence_json(name: str) -> dict[str, Any]:
        path = evidence / name
        if not path.is_file():
            return {}
        value = json.loads(path.read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else {}

    docs_before = read_evidence_json("api-documents-before.json")
    docs_after = read_evidence_json("api-documents-after.json")
    thread_created = read_evidence_json("api-thread-created.json")
    thread_after = read_evidence_json("api-thread-after-restart.json").get("thread", {})
    created_bundle = thread_created.get("bundle", {})
    created_thread = created_bundle.get("thread", {}) if isinstance(created_bundle, dict) else {}
    before_total = docs_before.get("total")
    after_total = docs_after.get("total")
    document_delta = after_total - before_total if isinstance(before_total, int) and isinstance(after_total, int) else None
    slim_actions = [
        {"at": item.get("at"), "action": item.get("action"), "detail": str(item.get("detail", ""))[:180]}
        for item in actions[-10:]
    ]
    fact_keys = ("runId", "candidateSha", "candidateDirty", "journeys", "build", "buildAndStageMs", "exeBytes", "releaseExeBytes", "goVet", "checks")
    return {
        "run_id": evidence.parent.name,
        "evidence": str(evidence),
        "checks": {"total": len(rows), "passed": len(rows) - len(failed), "failed": failed},
        "database_increment_from_empty_stage": db_counts,
        "api_increment": {"documents_added": document_delta, "study_thread_created": bool(created_thread)},
        "key_state": {
            "study_thread_id": thread_after.get("id"),
            "study_thread_revision": thread_after.get("revision"),
            "source_state": thread_after.get("sourceState"),
            "due_review_count": thread_after.get("dueReviewCount"),
        },
        "data_files": data_files.read_text(encoding="utf-8").splitlines() if data_files.exists() else [],
        "action_count": len(actions),
        "recent_actions": slim_actions,
        "facts": {key: facts[key] for key in fact_keys if key in facts},
    }


def automation_binary(directory: Path) -> Path:
    if os.name == "nt":
        installed = shutil.which("mygo-automation.exe") or shutil.which("mygo-automation")
        if installed:
            return Path(installed)
    elif not is_wsl():
        installed = shutil.which("mygo-automation")
        if installed:
            return Path(installed)
        raise ValueError("mygo-automation is unavailable; install its CLI for this platform")
    target = directory / "mygo-automation.exe"
    go = shutil.which("go")
    if not go:
        raise ValueError("Go is unavailable; install the version declared in desktop/go.mod")
    env = {**os.environ, "GOOS": "windows", "GOARCH": "amd64"}
    result = subprocess.run([go, "build", "-o", str(target), "github.com/egoist/mygo/plugins/automation/cmd/mygo-automation"], cwd=ROOT / "desktop", env=env, check=False)
    if result.returncode:
        raise ValueError("could not build MyGo automation CLI from desktop/go.mod")
    return target


def ffmpeg_command() -> list[str]:
    if os.name == "nt":
        executable = shutil.which("ffmpeg.exe") or shutil.which("ffmpeg")
        if executable:
            return [executable]
        raise ValueError("FFmpeg is unavailable; install a Windows build with gdigrab")
    if is_wsl():
        where = shutil.which("where.exe")
        if where:
            result = subprocess.run([where, "ffmpeg"], capture_output=True, text=True, check=False)
            candidate = next((line.strip() for line in result.stdout.splitlines() if line.lower().endswith("ffmpeg.exe")), None)
            if candidate:
                translated = subprocess.run(["wslpath", "-u", candidate], capture_output=True, text=True, check=False)
                if translated.returncode == 0:
                    return [translated.stdout.strip()]
                raise ValueError("cannot translate the Windows FFmpeg path into WSL")
        raise ValueError("Windows FFmpeg with gdigrab is unavailable; install it and add ffmpeg.exe to Windows PATH")
    raise ValueError("desktop recording is supported on Windows through FFmpeg gdigrab")


def add_json_flag(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--json", action="store_true", help="print machine-readable JSON")


def main() -> int:
    parser = argparse.ArgumentParser(prog="drive", description="Drive and inspect MyGo journeys from the verification Feature Map.")
    commands = parser.add_subparsers(dest="command", required=True)

    features = commands.add_parser("features", help="list journeys and validate Feature Map coverage")
    features.add_argument("--check", action="store_true", help="validate all mapped entry points and verification cases")
    add_json_flag(features)

    launch = commands.add_parser("launch", help="run the mapped entry point for one feature")
    launch.add_argument("feature")
    launch.add_argument("--dry-run", action="store_true", help="show the command without launching the app")
    add_json_flag(launch)

    shot = commands.add_parser("shot", help="capture the connected MyGo window as PNG")
    shot.add_argument("name")
    shot.add_argument("--socket", help="MYGO_AUTOMATION socket path from the active run facts")
    shot.add_argument("--window")
    shot.add_argument("--output", type=Path)
    shot.add_argument("--dry-run", action="store_true", help="show commands without writing a file")
    add_json_flag(shot)

    record = commands.add_parser("record", help="record the Windows desktop with FFmpeg gdigrab")
    record.add_argument("name")
    record.add_argument("--duration", type=int, default=30, help="recording length in seconds (1–300, default 30)")
    record.add_argument("--output", type=Path)
    record.add_argument("--dry-run", action="store_true", help="show the command without writing a file")
    add_json_flag(record)

    state = commands.add_parser("state", help="summarize checks, database counts, files and actions from evidence")
    state.add_argument("run_id", nargs="?")
    add_json_flag(state)

    args = parser.parse_args()
    try:
        records = load_features()
        if args.command == "features":
            if args.check:
                emit({"ok": True, "features": len(records), "fields": ["entry_wsl", "entry_windows", "verify_case"]}, args.json)
            else:
                emit(records, args.json)
            return 0

        if args.command == "launch":
            match = next((item for item in records if item["name"] == args.feature), None)
            if match is None:
                raise ValueError(f"unknown feature {args.feature!r}; run drive features to list journeys")
            command = match["entry_windows"] if os.name == "nt" else match["entry_wsl"]
            unset = [part for part in command if "$" in part]
            if unset:
                raise ValueError(
                    f"{args.feature} needs an environment variable that is not set: "
                    + ", ".join(unset)
                )
            if args.dry_run:
                emit({"feature": args.feature, "verify_case": match["verify_case"], "command": command}, args.json)
                return 0
            if not args.json:
                return subprocess.run(command, cwd=ROOT, check=False).returncode
            result = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, check=False)
            emit({"feature": args.feature, "verify_case": match["verify_case"], "exit_code": result.returncode, "stdout_tail": result.stdout[-4000:], "stderr_tail": result.stderr[-2000:]}, True)
            return result.returncode

        if args.command == "shot":
            destination = args.output or (EVIDENCE / "manual" / f"{args.name}.png")
            session = "drive-" + re.sub(r"[^A-Za-z0-9._-]", "-", args.name)[:48]
            with tempfile.TemporaryDirectory(prefix="drive-", dir=EVIDENCE if EVIDENCE.exists() else ROOT) as temporary:
                binary = automation_binary(Path(temporary))
                if os.name == "nt" or is_wsl():
                    socket = args.socket or os.environ.get("MYGO_AUTOMATION")
                    if not socket:
                        raise ValueError("socket is required; read facts.json from the active run and pass --socket")
                    destination_arg = windows_path(destination)
                    open_command = [str(binary), "open", "--socket", socket, "--session", session]
                    capture_command = [str(binary), "screenshot", destination_arg, *( ["--window", args.window] if args.window else [] ), "--session", session]
                    close_command = [str(binary), "close", "--session", session]
                else:
                    open_command = [str(binary), "open", *( ["--socket", args.socket] if args.socket else [] ), "--session", session]
                    capture_command = [str(binary), "screenshot", str(destination), *( ["--window", args.window] if args.window else [] ), "--session", session]
                    close_command = [str(binary), "close", "--session", session]
                if args.dry_run:
                    emit({"open": open_command, "capture": capture_command, "close": close_command, "output": str(destination)}, args.json)
                    return 0
                destination.parent.mkdir(parents=True, exist_ok=True)
                opened = subprocess.run(open_command, cwd=ROOT / "desktop", capture_output=True, text=True, check=False)
                if opened.returncode:
                    if opened.stderr:
                        print(opened.stderr, file=sys.stderr)
                    return opened.returncode
                try:
                    result = subprocess.run(capture_command, cwd=ROOT / "desktop", capture_output=True, text=True, check=False)
                    if args.json:
                        emit({"output": str(destination), "capture": result.stdout.strip(), "exit_code": result.returncode}, True)
                    elif result.stdout:
                        print(result.stdout, end="")
                    if result.stderr:
                        print(result.stderr, file=sys.stderr, end="")
                    return result.returncode
                finally:
                    subprocess.run(close_command, cwd=ROOT / "desktop", check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

        if args.command == "record":
            if not 1 <= args.duration <= 300:
                raise ValueError("duration must be between 1 and 300 seconds")
            executable = ffmpeg_command()
            destination = args.output or (EVIDENCE / "manual" / f"{args.name}.mp4")
            output = windows_path(destination) if os.name == "nt" or is_wsl() else str(destination)
            command = [*executable, "-hide_banner", "-loglevel", "error", "-y", "-f", "gdigrab", "-framerate", "30", "-i", "desktop", "-t", str(args.duration), "-c:v", "libx264", "-pix_fmt", "yuv420p", output]
            if args.dry_run:
                emit({"command": command, "output": str(destination), "duration_seconds": args.duration}, args.json)
                return 0
            destination.parent.mkdir(parents=True, exist_ok=True)
            result = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, check=False)
            if result.returncode:
                print(result.stderr, file=sys.stderr, end="")
                return result.returncode
            receipt = {"output": str(destination), "duration_seconds": args.duration, "bytes": destination.stat().st_size}
            emit(receipt, args.json)
            return 0

        if args.command == "state":
            emit(state_snapshot(args.run_id), args.json)
            return 0
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"drive {args.command}: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
