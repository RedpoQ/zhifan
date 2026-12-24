#!/usr/bin/env python3
"""Watch upstream ``@deepseek-ai/dsh`` latest and next against the contract matrix (#1275).

Reads the release manifest and the npm registry, prepares isolated candidates in a
temporary root for any version the manifest does not ship, runs the real contract
matrix under a loopback-only network namespace, and writes a sanitized JSON and
Markdown report. It never edits ``runtime/dsh/manifest.json``, never activates or
switches a runtime, never publishes, and never calls a model.
"""

from __future__ import annotations

import argparse
import copy
import datetime as datetime_module
import hashlib
import importlib.util
import json
import os
import platform as platform_module
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
MANIFEST_PATH = ROOT / "runtime" / "dsh" / "manifest.json"
RUNTIME_SCRIPT = ROOT / "scripts" / "dsh-runtime.py"
MATRIX_TEST = "tests/test_dsh_contract_matrix.py"
SCHEMA = "dsh-upstream-compat/v1"
TAGS = ("latest", "next")
EXIT_OK = 0
EXIT_FAIL = 1
EXIT_BLOCKED = 3
ABSOLUTE_PATH = re.compile(
    r"(?<![\w:/])(?:/(?:home|tmp|Users|root|workspace|runner|opt|var|etc)/[^\s\"'`),;]+|"
    r"[A-Za-z]:\\[^\s\"'`),;]+)"
)
BEARER = re.compile(r"(?i)\bBearer\s+\S+")
TOKEN_VALUE = re.compile(r"\b(npm_[A-Za-z0-9]{8,}|gh[pousr]_[A-Za-z0-9]{8,}|sk-[A-Za-z0-9]{8,})\b")
CREDENTIAL_FIELD = re.compile(
    r"(?i)([A-Za-z0-9_.-]*(?:password|passwd|token|secret|api[_-]?key|authorization)[A-Za-z0-9_.-]*)"
    r"(\s*[=:]\s*)\S+"
)
URL_CREDENTIAL = re.compile(r"(?i)(https?://)[^/\s:@]+:[^/\s@]+@")


def _load_dsh_runtime():
    spec = importlib.util.spec_from_file_location("zhifan_dsh_runtime_watch", RUNTIME_SCRIPT)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load {RUNTIME_SCRIPT}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


dsh_runtime = _load_dsh_runtime()


class RowFailure(Exception):
    def __init__(self, stage: str, reason: str, status: str = "failed") -> None:
        super().__init__(reason)
        self.stage = stage
        self.reason = reason
        self.status = status


def _tail(text: str, limit: int = 400) -> str:
    flat = " ".join((text or "").split())
    return flat if len(flat) <= limit else f"...{flat[-limit:]}"


def sanitize_text(value: Any, replacements: tuple[tuple[str, str], ...] = ()) -> str:
    text = str(value)
    for raw, token in replacements:
        if raw:
            text = text.replace(str(raw), token)
    text = ABSOLUTE_PATH.sub("<path>", text)
    text = URL_CREDENTIAL.sub(r"\1<redacted>@", text)
    text = BEARER.sub("Bearer <redacted>", text)
    text = TOKEN_VALUE.sub("<redacted>", text)
    text = CREDENTIAL_FIELD.sub(r"\1\2<redacted>", text)
    return text if len(text) <= 800 else f"{text[:797]}..."


def sanitize_value(value: Any, replacements: tuple[tuple[str, str], ...] = ()) -> Any:
    if isinstance(value, str):
        return sanitize_text(value, replacements)
    if isinstance(value, dict):
        return {key: sanitize_value(item, replacements) for key, item in value.items()}
    if isinstance(value, list):
        return [sanitize_value(item, replacements) for item in value]
    return value


def run_command(
    args: list[Any],
    *,
    cwd: Path | None = None,
    timeout: float = 180,
    env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    command = [str(item) for item in args]
    try:
        return subprocess.run(
            command,
            cwd=str(cwd) if cwd else None,
            capture_output=True,
            text=True,
            timeout=timeout,
            env=env,
            check=False,
        )
    except subprocess.TimeoutExpired as error:
        stdout = error.stdout if isinstance(error.stdout, str) else ""
        stderr = error.stderr if isinstance(error.stderr, str) else ""
        return subprocess.CompletedProcess(command, 124, stdout, f"timeout after {timeout}s: {stderr}")
    except OSError as error:
        return subprocess.CompletedProcess(command, 127, "", str(error))


def _git_head() -> str:
    result = run_command(["git", "-C", ROOT, "rev-parse", "HEAD"], cwd=ROOT, timeout=15)
    return result.stdout.strip() if result.returncode == 0 else "unknown"


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def _bwrap_version(bwrap_path: str | None) -> str:
    if not bwrap_path:
        return "missing"
    result = run_command([bwrap_path, "--version"], timeout=10)
    text = (result.stdout or result.stderr or "").strip()
    return text.splitlines()[0] if text else "unknown"


def describe_environment(platform_key: str, manifest: dict[str, Any], bwrap_path: str | None) -> dict[str, Any]:
    node = (manifest.get("node") or {}).get(platform_key) or {}
    return {
        "platform": platform_key,
        "os": platform_module.system(),
        "machine": platform_module.machine(),
        "runnerOs": os.environ.get("RUNNER_OS") or platform_module.system(),
        "runnerArch": os.environ.get("RUNNER_ARCH") or platform_module.machine(),
        "python": platform_module.python_version(),
        "manifestNode": f"{node.get('package')}@{node.get('version')}" if node else None,
        "bwrap": _bwrap_version(bwrap_path),
    }


def fetch_upstream(manifest: dict[str, Any], fetch: Callable[[str, str], dict] | None = None) -> dict[str, Any]:
    loader = fetch or dsh_runtime.fetch_packument
    try:
        document = loader(manifest["registry"], manifest["package"])
    except (OSError, ValueError) as error:
        raise RowFailure(
            "resolve-upstream",
            f"cannot read registry metadata for {manifest['package']}: {type(error).__name__}: {error}",
            "blocked",
        ) from error
    if not isinstance(document, dict):
        raise RowFailure("resolve-upstream", "the registry metadata is not an object", "blocked")
    tags = document.get("dist-tags") or {}
    versions = document.get("versions") or {}
    resolved: dict[str, dict[str, Any]] = {}
    for tag in TAGS:
        version = tags.get(tag)
        if not isinstance(version, str) or not version.strip():
            raise RowFailure("resolve-upstream", f"dist-tag {tag} is missing", "failed")
        record = versions.get(version)
        if not isinstance(record, dict):
            raise RowFailure(
                "resolve-upstream", f"dist-tag {tag} points at {version}, absent from versions", "failed"
            )
        engines = (record.get("engines") or {}).get("node")
        dist = record.get("dist") or {}
        integrity = dist.get("integrity")
        tarball = dist.get("tarball")
        if not isinstance(integrity, str) or not isinstance(tarball, str):
            raise RowFailure(
                "resolve-upstream", f"{version} lacks dist.integrity or dist.tarball", "failed"
            )
        resolved[tag] = {
            "version": version,
            "enginesNode": engines,
            "integrity": integrity,
            "tarball": tarball,
        }
    return {"tags": {str(key): str(value) for key, value in tags.items()}, "resolved": resolved}


def generate_lock(
    package: str,
    version: str,
    registry: str,
    lock_dir: Path,
    runner: Callable[..., subprocess.CompletedProcess[str]] = run_command,
) -> Path:
    npm = shutil.which("npm")
    if npm is None:
        raise RowFailure("prepare-lock", "npm is not on PATH; a candidate lock needs npm", "blocked")
    lock_dir.mkdir(parents=True, exist_ok=True)
    (lock_dir / "package.json").write_text(
        json.dumps(
            {
                "name": "zhifan-dsh-upstream-candidate",
                "version": version,
                "private": True,
                "dependencies": {package: version},
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    result = runner(
        [
            npm,
            "install",
            "--package-lock-only",
            "--ignore-scripts",
            "--no-audit",
            "--no-fund",
            "--registry",
            registry,
        ],
        cwd=lock_dir,
        timeout=240,
    )
    lock_path = lock_dir / "package-lock.json"
    if result.returncode != 0:
        raise RowFailure(
            "prepare-lock",
            f"npm install --package-lock-only exited {result.returncode}: "
            f"{_tail(result.stderr or result.stdout)}",
            "failed",
        )
    if not lock_path.is_file():
        raise RowFailure("prepare-lock", "npm produced no package-lock.json", "failed")
    return lock_path


def build_upstream_manifest_doc(
    base_manifest: dict[str, Any], version: str, record: dict[str, Any]
) -> dict[str, Any]:
    document = copy.deepcopy(base_manifest)
    document["releases"][version] = {
        "engines": record.get("enginesNode") or None,
        "tarball": record["tarball"],
        "integrity": record["integrity"],
        "lock": f"locks/{version}",
    }
    return document


def prepare_candidate_cli(
    manifest_path: Path,
    version: str,
    candidate_root: Path,
    *,
    timeout: float = 600,
    runner: Callable[..., subprocess.CompletedProcess[str]] = run_command,
) -> Path:
    result = runner(
        [
            sys.executable,
            RUNTIME_SCRIPT,
            "--manifest",
            manifest_path,
            "prepare",
            "--version",
            version,
            "--root",
            candidate_root,
        ],
        cwd=ROOT,
        timeout=timeout,
    )
    combined = "\n".join(part for part in (result.stdout, result.stderr) if part)
    if result.returncode == 0:
        lines = [line.strip() for line in result.stdout.splitlines() if line.strip()]
        if lines and lines[-1].startswith(("prepared ", "reused ")):
            candidate = Path(lines[-1].split(" ", 1)[1].strip())
            if candidate.is_dir():
                return candidate
        raise RowFailure("prepare", f"prepare reported success without a candidate directory: {_tail(combined)}")
    status = "blocked" if result.returncode == 3 else "failed"
    raise RowFailure("prepare", f"dsh-runtime prepare exited {result.returncode}: {_tail(combined)}", status)


def prepare_upstream_candidate(
    manifest_doc: dict[str, Any],
    manifest_path: Path,
    version: str,
    record: dict[str, Any],
    work_root: Path,
    candidate_root: Path,
    *,
    timeout: float = 600,
    runner: Callable[..., subprocess.CompletedProcess[str]] = run_command,
) -> Path:
    staging = work_root / "upstream" / version / "runtime"
    staging.mkdir(parents=True, exist_ok=True)
    temp_manifest_path = staging / "manifest.json"
    document = build_upstream_manifest_doc(manifest_doc, version, record)
    temp_manifest_path.write_text(json.dumps(document, indent=2) + "\n", encoding="utf-8")
    try:
        dsh_runtime.load_manifest(temp_manifest_path)
    except (OSError, ValueError, KeyError) as error:
        raise RowFailure("prepare", f"upstream candidate manifest is invalid: {error}") from error
    generate_lock(manifest_doc["package"], version, manifest_doc["registry"], staging / "locks" / version, runner=runner)
    return prepare_candidate_cli(
        temp_manifest_path, version, candidate_root, timeout=timeout, runner=runner
    )


def prepare_bundled_candidate(
    version: str,
    candidate_root: Path,
    *,
    manifest_path: Path = MANIFEST_PATH,
    timeout: float = 600,
    runner: Callable[..., subprocess.CompletedProcess[str]] = run_command,
) -> Path:
    return prepare_candidate_cli(
        manifest_path, version, candidate_root, timeout=timeout, runner=runner
    )


def matrix_entry(
    label: str,
    candidate: Path,
    version: str,
    manifest_doc: dict[str, Any],
    platform_key: str,
) -> dict[str, Any]:
    node = dsh_runtime.node_for(manifest_doc, platform_key)
    node_binary = candidate / "node" / node["binary"]
    launcher = candidate / dsh_runtime.launcher_name(platform_key)
    return {
        "label": label,
        "launch": [str(launcher)],
        "node": str(node_binary),
        "expectedVersion": version,
    }


def _matrix_environment(entries: list[dict[str, Any]], raw_output: Path) -> dict[str, str]:
    tmp_dir = raw_output / "tmp"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    return {
        "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
        "HOME": str(raw_output),
        "TMPDIR": str(tmp_dir),
        "LANG": os.environ.get("LANG", "C.UTF-8"),
        "LC_ALL": "C.UTF-8",
        "PYTHONDONTWRITEBYTECODE": "1",
        "ZHIFAN_CONTRACT_RUNTIMES": json.dumps(entries),
        "ZHIFAN_CONTRACT_OUTPUT": str(raw_output),
    }


def execute_matrix(
    entries: list[dict[str, Any]],
    raw_output: Path,
    *,
    timeout: float,
    bwrap_path: str | None,
) -> dict[str, Any]:
    if bwrap_path is None:
        return {
            "status": "blocked",
            "failureStage": "bwrap",
            "failureReason": (
                "bwrap is not on PATH; the contract matrix requires a loopback-only "
                "network namespace and will not run outside one"
            ),
            "returncode": None,
            "results": {},
            "outputTail": "",
        }
    raw_output = Path(raw_output)
    raw_output.mkdir(parents=True, exist_ok=True)
    env = _matrix_environment(entries, raw_output)
    command = [
        bwrap_path,
        "--unshare-net",
        "--ro-bind",
        "/",
        "/",
        "--bind",
        str(ROOT / ".logs"),
        str(ROOT / ".logs"),
        "--dev",
        "/dev",
        "--proc",
        "/proc",
        "--chdir",
        str(ROOT),
        "bash",
        "scripts/backend-python.sh",
        "-m",
        "pytest",
        "-q",
        "-p",
        "no:cacheprovider",
        MATRIX_TEST,
    ]
    process = subprocess.Popen(
        command,
        cwd=str(ROOT),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        start_new_session=True,
    )
    timed_out = False
    try:
        stdout, stderr = process.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        timed_out = True
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        stdout, stderr = process.communicate()
    returncode = 124 if timed_out else process.returncode
    combined = "\n".join(part for part in (stdout, stderr) if part)
    results_path = raw_output / "results.json"
    results: dict[str, Any] = {}
    payload_error = None
    if results_path.is_file():
        try:
            payload = json.loads(results_path.read_text(encoding="utf-8"))
            for item in payload.get("runtimes") or []:
                if isinstance(item, dict) and isinstance(item.get("label"), str):
                    results[item["label"]] = item
        except (OSError, json.JSONDecodeError) as error:
            payload_error = f"{type(error).__name__}: {error}"
    if timed_out:
        failure_stage, failure_reason = "matrix-timeout", f"matrix timed out after {timeout}s"
        status = "failed"
    elif not results_path.is_file():
        failure_stage = "matrix"
        failure_reason = (
            f"pytest exited {returncode} without results.json"
            + (f" ({payload_error})" if payload_error else "")
            + f": {_tail(combined)}"
        )
        status = "failed"
    elif returncode != 0:
        failure_stage = "matrix"
        failure_reason = f"pytest exited {returncode}: {_tail(combined)}"
        status = "failed"
    else:
        failure_stage, failure_reason, status = None, None, "passed"
    return {
        "status": status,
        "failureStage": failure_stage,
        "failureReason": failure_reason,
        "returncode": returncode,
        "results": results,
        "outputTail": _tail(combined, 800),
    }


def _check_summary(reason: str | None, checks: list[dict[str, Any]]) -> str | None:
    if reason:
        return reason
    failed = [
        f"{check.get('name')}@{check.get('failureStage') or check.get('stage')}: {check.get('detail')}"
        for check in checks
        if check.get("status") == "failed"
    ]
    return "; ".join(failed) if failed else None


def normalize_checks(checks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    allowed = (
        "name",
        "status",
        "stage",
        "failureStage",
        "detail",
        "durationSeconds",
        "nodeVersion",
        "dshVersion",
    )
    return [{key: check.get(key) for key in allowed} for check in checks]


def render_markdown(report: dict[str, Any]) -> str:
    lines = [
        "# DSH upstream compatibility watch (#1275)",
        "",
        f"- status: `{report['status']}`",
        f"- schema: `{report['schema']}`",
        f"- generatedAt: `{report['generatedAt']}`",
        f"- commit: `{report.get('commit')}`",
        f"- event: `{report.get('event')}`",
        f"- environment: {json.dumps(report['environment'], ensure_ascii=False, sort_keys=True)}",
        f"- manifest sha256: `{report.get('manifestSha256')}`",
        f"- bundled releases: {', '.join(report.get('manifest', {}).get('bundledVersions') or []) or 'none'}",
        f"- upstream dist-tags: {json.dumps(report.get('upstream', {}).get('tags') or {}, ensure_ascii=False, sort_keys=True)}",
        f"- restrictions: {json.dumps(report['restrictions'], ensure_ascii=False, sort_keys=True)}",
        "",
        "## Rows",
        "",
        "| channel | version | source | status | failure stage | failure reason | checks |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for row in report["rows"]:
        counts = {"passed": 0, "failed": 0, "skipped": 0}
        for check in row.get("checks") or []:
            status = check.get("status")
            if status in counts:
                counts[status] += 1
        check_cell = (
            f"pass={counts['passed']} fail={counts['failed']} skip={counts['skipped']}"
            if row.get("checks")
            else "not executed"
        )
        version = row.get("version") or "unknown"
        reason = (row.get("failureReason") or "").replace("|", "\\|").replace("\n", " ")
        lines.append(
            f"| {row['channel']} | {version} | {row.get('source') or 'unknown'} | {row['status']} | "
            f"{row.get('failureStage') or '-'} | {reason or '-'} | {check_cell} |"
        )
    lines.append("")
    for row in report["rows"]:
        if not row.get("checks"):
            continue
        lines.extend(
            [
                f"## {row['channel']} {row.get('version') or 'unknown'} ({row['status']})",
                "",
                f"- environment: {json.dumps(row.get('environment') or {}, ensure_ascii=False, sort_keys=True)}",
                "",
                "| check | status | stage | failure stage | node | dsh | duration | detail |",
                "| --- | --- | --- | --- | --- | --- | --- | --- |",
            ]
        )
        for check in row["checks"]:
            detail = (check.get("detail") or "").replace("|", "\\|").replace("\n", " ")
            lines.append(
                f"| {check.get('name')} | {check.get('status')} | {check.get('stage')} | "
                f"{check.get('failureStage') or '-'} | {check.get('nodeVersion')} | "
                f"{check.get('dshVersion')} | {check.get('durationSeconds')}s | {detail or '-'} |"
            )
        lines.append("")
    if report.get("failures"):
        lines.extend(["## Failures", ""])
        lines.extend(f"- {failure}" for failure in report["failures"])
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def write_report(out_dir: Path, report: dict[str, Any]) -> tuple[Path, Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    json_path = out_dir / "report.json"
    markdown_path = out_dir / "report.md"
    json_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    markdown_path.write_text(render_markdown(report), encoding="utf-8")
    return json_path, markdown_path


def _row_base(
    channel: str,
    version: str | None,
    source: str,
    engines: Any,
    environment: dict[str, Any],
) -> dict[str, Any]:
    row_environment = dict(environment)
    if engines is not None:
        row_environment["enginesNode"] = engines
    return {
        "channel": channel,
        "version": version,
        "source": source,
        "status": "pending",
        "failureStage": None,
        "failureReason": None,
        "checks": [],
        "environment": row_environment,
    }


def _fail_row(row: dict[str, Any], stage: str, reason: str, status: str) -> None:
    row["status"] = status
    row["failureStage"] = stage
    row["failureReason"] = reason


def run_watch(
    out_dir: Path,
    *,
    matrix_timeout: float = 1800,
    prepare_timeout: float = 600,
    fetch: Callable[[str, str], dict] | None = None,
    bwrap_override: str | None | object = ...,
) -> tuple[dict[str, Any], int]:
    out_dir = Path(out_dir).resolve()
    manifest_doc = dsh_runtime.load_manifest(MANIFEST_PATH)
    platform_key = dsh_runtime.host_platform()
    bwrap_path = shutil.which("bwrap") if bwrap_override is ... else bwrap_override
    manifest_hash_before = _sha256(MANIFEST_PATH)
    environment = describe_environment(platform_key, manifest_doc, bwrap_path if isinstance(bwrap_path, str) else None)
    failures: list[str] = []
    rows: list[dict[str, Any]] = []
    upstream_info: dict[str, Any] = {"tags": {}, "resolved": {}}
    upstream_error: RowFailure | None = None
    try:
        upstream_info = fetch_upstream(manifest_doc, fetch=fetch)
    except RowFailure as error:
        upstream_error = error
        failures.append(f"resolve-upstream: {error.reason}")
    for version in sorted(manifest_doc["releases"]):
        release = manifest_doc["releases"][version]
        rows.append(
            _row_base("bundled", version, "manifest", release.get("engines"), environment)
        )
    for tag in TAGS:
        resolved = (upstream_info.get("resolved") or {}).get(tag)
        if resolved is None:
            row = _row_base(tag, None, "unresolved", None, environment)
            if upstream_error is not None:
                _fail_row(row, upstream_error.stage, upstream_error.reason, upstream_error.status)
            rows.append(row)
            continue
        version = resolved["version"]
        source = "manifest" if version in manifest_doc["releases"] else "upstream"
        row = _row_base(tag, version, source, resolved.get("enginesNode"), environment)
        rows.append(row)
        if upstream_error is not None:
            _fail_row(row, upstream_error.stage, upstream_error.reason, upstream_error.status)

    if bwrap_path is None:
        bwrap_reason = (
            "bwrap is not on PATH; the contract matrix requires a loopback-only "
            "network namespace and will not run outside one"
        )
        for row in rows:
            if row["status"] == "pending":
                _fail_row(row, "bwrap", bwrap_reason, "blocked")
        failures.append(f"bwrap: {bwrap_reason}")
    else:
        work_root = Path(tempfile.mkdtemp(prefix="zhifan-dsh-upstream-"))
        candidate_root = work_root / "candidates"
        prepared: dict[tuple[str, str], Path] = {}
        try:
            for row in rows:
                if row["status"] != "pending":
                    continue
                version = row["version"]
                source = row["source"]
                key = (source, version)
                try:
                    if key in prepared:
                        candidate = prepared[key]
                    elif source == "manifest":
                        candidate = prepare_bundled_candidate(
                            version, candidate_root, timeout=prepare_timeout
                        )
                        prepared[key] = candidate
                    else:
                        record = None
                        for tag in TAGS:
                            resolved = (upstream_info.get("resolved") or {}).get(tag)
                            if resolved and resolved["version"] == version:
                                record = resolved
                                break
                        if record is None:
                            raise RowFailure("prepare", f"no upstream record for {version}")
                        candidate = prepare_upstream_candidate(
                            manifest_doc,
                            MANIFEST_PATH,
                            version,
                            record,
                            work_root,
                            candidate_root,
                            timeout=prepare_timeout,
                        )
                        prepared[key] = candidate
                    node = dsh_runtime.node_for(manifest_doc, platform_key)
                    row["environment"]["candidateNode"] = f"{node['package']}@{node['version']}"
                except RowFailure as error:
                    _fail_row(row, error.stage, error.reason, error.status)
                    failures.append(f"{row['channel']} {row['version']}: {error.stage}: {error.reason}")
                    continue
                except (OSError, ValueError) as error:
                    reason = f"{type(error).__name__}: {error}"
                    _fail_row(row, "prepare", reason, "failed")
                    failures.append(f"{row['channel']} {row['version']}: prepare: {reason}")
                    continue
            entries: list[dict[str, Any]] = []
            entry_rows: dict[str, dict[str, Any]] = {}
            for row in rows:
                if row["status"] != "pending":
                    continue
                key = (row["source"], row["version"])
                candidate = prepared.get(key)
                if candidate is None:
                    _fail_row(row, "prepare", "candidate was not prepared", "failed")
                    continue
                label = f"{row['channel']}-{row['version']}"
                entries.append(matrix_entry(label, candidate, row["version"], manifest_doc, platform_key))
                entry_rows[label] = row
            if entries:
                raw_output = ROOT / ".logs" / f"dsh-upstream-compat-matrix-{os.getpid()}-{int(time.time())}"
                try:
                    matrix = execute_matrix(
                        entries,
                        raw_output,
                        timeout=matrix_timeout,
                        bwrap_path=bwrap_path,
                    )
                finally:
                    shutil.rmtree(raw_output, ignore_errors=True)
                if matrix["status"] != "passed" and matrix.get("failureReason"):
                    failures.append(f"{matrix.get('failureStage')}: {matrix['failureReason']}")
                for label, row in entry_rows.items():
                    result = (matrix.get("results") or {}).get(label)
                    if result is None:
                        _fail_row(
                            row,
                            matrix.get("failureStage") or "matrix",
                            matrix.get("failureReason") or "matrix produced no result for this runtime",
                            matrix["status"] if matrix["status"] == "blocked" else "failed",
                        )
                        continue
                    checks = normalize_checks(result.get("checks") or [])
                    row["checks"] = checks
                    row["environment"]["matrixNodeVersion"] = result.get("nodeVersion")
                    row["environment"]["matrixDshVersion"] = result.get("dshVersion")
                    failed_checks = [check for check in checks if check.get("status") == "failed"]
                    if result.get("status") == "passed" and not failed_checks and matrix["returncode"] == 0:
                        row["status"] = "passed"
                    else:
                        stage = (
                            failed_checks[0].get("failureStage") or failed_checks[0].get("stage")
                            if failed_checks
                            else matrix.get("failureStage") or "matrix"
                        )
                        reason = _check_summary(matrix.get("failureReason"), checks) or "matrix check failed"
                        _fail_row(row, stage, reason, "failed")
                        failures.append(f"{row['channel']} {row['version']}: {stage}: {reason}")
            for row in rows:
                if row["status"] == "pending":
                    _fail_row(row, "matrix", "row was not executed", "failed")
        finally:
            shutil.rmtree(work_root, ignore_errors=True)
    manifest_hash_after = _sha256(MANIFEST_PATH)
    manifest_unchanged = manifest_hash_before == manifest_hash_after
    if not manifest_unchanged:
        failures.append("manifest: runtime/dsh/manifest.json changed during the watch")
    row_statuses = [row["status"] for row in rows]
    if not manifest_unchanged or "failed" in row_statuses:
        status = "FAIL"
        exit_code = EXIT_FAIL
    elif "blocked" in row_statuses or upstream_error is not None:
        status = "BLOCKED"
        exit_code = EXIT_BLOCKED
    else:
        status = "PASS"
        exit_code = EXIT_OK
    report = {
        "schema": SCHEMA,
        "generatedAt": datetime_module.datetime.now(datetime_module.UTC).isoformat(),
        "commit": os.environ.get("GITHUB_SHA") or _git_head(),
        "event": os.environ.get("GITHUB_EVENT_NAME") or "local",
        "status": status,
        "manifestSha256": manifest_hash_before,
        "manifest": {
            "package": manifest_doc["package"],
            "profile": manifest_doc["profile"],
            "registry": manifest_doc["registry"],
            "bundledVersions": sorted(manifest_doc["releases"]),
            "unchanged": manifest_unchanged,
        },
        "upstream": {
            "tags": upstream_info.get("tags") or {},
            "resolved": {
                tag: {
                    "version": item["version"],
                    "enginesNode": item.get("enginesNode"),
                }
                for tag, item in sorted((upstream_info.get("resolved") or {}).items())
            },
        },
        "environment": environment,
        "restrictions": {
            "modelInvocation": "NOT RUN",
            "secretsUsed": False,
            "manifestModified": not manifest_unchanged,
            "runtimeActivated": False,
            "published": False,
            "networkNamespace": "loopback-only" if bwrap_path else "unavailable",
        },
        "rows": rows,
        "failures": failures,
    }
    sanitized = sanitize_value(report)
    write_report(out_dir, sanitized)
    return sanitized, exit_code


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--out-dir",
        default=str(ROOT / ".logs" / "dsh-upstream-compat"),
        help="directory for the sanitized report.json and report.md",
    )
    parser.add_argument("--matrix-timeout", type=float, default=1800.0)
    parser.add_argument("--prepare-timeout", type=float, default=600.0)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        report, exit_code = run_watch(
            Path(args.out_dir),
            matrix_timeout=args.matrix_timeout,
            prepare_timeout=args.prepare_timeout,
        )
    except Exception as error:  # noqa: BLE001
        out_dir = Path(args.out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        report = {
            "schema": SCHEMA,
            "generatedAt": datetime_module.datetime.now(datetime_module.UTC).isoformat(),
            "status": "BLOCKED",
            "rows": [],
            "failures": [sanitize_text(f"{type(error).__name__}: {error}")],
            "restrictions": {
                "modelInvocation": "NOT RUN",
                "secretsUsed": False,
                "manifestModified": False,
                "runtimeActivated": False,
                "published": False,
            },
        }
        write_report(out_dir, report)
        print(f"BLOCKED: {type(error).__name__}: {error}", file=sys.stderr)
        return EXIT_BLOCKED
    for row in report["rows"]:
        print(
            f"dsh-upstream-compat channel={row['channel']} version={row.get('version')} "
            f"status={row['status']} failureStage={row.get('failureStage')}"
        )
    print(f"dsh-upstream-compat status={report['status']} rows={len(report['rows'])}")
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
