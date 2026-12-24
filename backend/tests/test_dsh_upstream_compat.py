"""Regression tests for the DSH upstream compatibility watch (#1275).

The watch resolves upstream latest and next, prepares isolated candidates for
versions outside the release manifest, runs the real contract matrix under a
loopback-only network namespace, and writes a sanitized report. These tests own
the boundary: read-only workflow permissions, no secrets or model calls, a
missing bwrap producing BLOCKED instead of green, an injected incompatible
candidate naming its failure stage, and report redaction of private paths and
credentials.
"""

from __future__ import annotations

import base64
import hashlib
import importlib.util
import json
import os
import shlex
import shutil
import sys
import uuid
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
ENTRY = ROOT / "scripts" / "ci" / "dsh-upstream-compat.py"
WORKFLOW = ROOT / ".github" / "workflows" / "dsh-upstream-compat.yml"
STUB_FIXTURE = ROOT / "backend" / "tests" / "fixtures" / "stub_dsh.py"


def _load_entry():
    spec = importlib.util.spec_from_file_location("dsh_upstream_compat_ci", ENTRY)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


watch = _load_entry()


def _integrity() -> str:
    return "sha512-" + base64.b64encode(hashlib.sha512(b"candidate").digest()).decode()


def _record(version: str, engines: str | None) -> dict:
    return {
        "version": version,
        "enginesNode": engines,
        "integrity": _integrity(),
        "tarball": f"https://registry.npmjs.org/@deepseek-ai/dsh/-/dsh-{version}.tgz",
    }


def _packument(latest: str, next_version: str) -> dict:
    engines = {"node": "^24.22.3 || >=26.13.1"}
    latest_dist = {
        "integrity": _integrity(),
        "tarball": f"https://registry.npmjs.org/@deepseek-ai/dsh/-/dsh-{latest}.tgz",
    }
    next_dist = {
        "integrity": _integrity(),
        "tarball": (
            f"https://registry.npmjs.org/@deepseek-ai/dsh/-/dsh-{next_version}.tgz"
        ),
    }
    return {
        "dist-tags": {"latest": latest, "next": next_version},
        "versions": {
            latest: {"engines": engines, "dist": latest_dist},
            next_version: {"engines": engines, "dist": next_dist},
        },
    }


def test_workflow_stays_scheduled_read_only_and_secret_free() -> None:
    text = WORKFLOW.read_text(encoding="utf-8")
    assert "schedule:" in text
    assert "workflow_dispatch:" in text
    assert "pull_request" not in text
    assert "push:" not in text
    assert "permissions:\n  contents: read\n" in text
    assert "contents: write" not in text
    assert "secrets." not in text
    assert "MAGPIE_JUDGE_KEY" not in text
    assert "OPENAI_API_KEY" not in text
    assert "timeout-minutes:" in text
    assert "bwrap" in text
    assert "scripts/ci/dsh-upstream-compat.py" in text
    assert "upload-artifact@v4" in text
    assert "if: always()" in text
    assert "dsh-upstream-compat-report" in text
    assert ".logs/dsh-upstream-compat/" in text
    assert "persist-credentials: false" in text


def test_missing_bwrap_is_blocked_and_still_writes_retrievable_report(
    tmp_path: Path,
) -> None:
    report, exit_code = watch.run_watch(
        tmp_path / "report",
        fetch=lambda _registry, _package: _packument("0.3.0-rc.4", "0.3.0-rc.5"),
        bwrap_override=None,
    )

    assert exit_code == watch.EXIT_BLOCKED
    assert report["status"] == "BLOCKED"
    channels = {row["channel"]: row for row in report["rows"]}
    assert channels["bundled"]["failureStage"] == "bwrap"
    assert channels["latest"]["version"] == "0.3.0-rc.4"
    assert channels["latest"]["failureStage"] == "bwrap"
    assert channels["next"]["version"] == "0.3.0-rc.5"
    assert channels["next"]["failureStage"] == "bwrap"
    assert all(row["status"] == "blocked" for row in report["rows"])
    json_path = tmp_path / "report" / "report.json"
    markdown_path = tmp_path / "report" / "report.md"
    assert json_path.is_file()
    assert markdown_path.is_file()
    payload = json.loads(json_path.read_text(encoding="utf-8"))
    assert payload["status"] == "BLOCKED"
    assert payload["restrictions"]["networkNamespace"] == "unavailable"
    assert "bwrap" in markdown_path.read_text(encoding="utf-8")


def test_report_redacts_private_paths_and_credentials() -> None:
    leaked = {
        "detail": (
            "open /home/alice/private/zhifan/key.json failed; token=supersecret123 "
            "Authorization: Bearer abcdef123456 https://user:pw@example.test/x"
        )
    }
    sanitized = watch.sanitize_value(leaked)
    text = sanitized["detail"]
    assert "/home/alice" not in text
    assert "supersecret123" not in text
    assert "abcdef123456" not in text
    assert "user:pw" not in text
    assert "<path>" in text
    assert "<redacted>" in text


def test_injected_incompatible_candidate_names_failure_stage_in_report(
    tmp_path: Path,
) -> None:
    wrapper = tmp_path / "dsh"
    wrapper.write_text(
        "#!/bin/sh\n"
        "export STUB_DSH_VERSION='not a version'\n"
        f"exec {shlex.quote(sys.executable)} {shlex.quote(str(STUB_FIXTURE))} \"$@\"\n",
        encoding="utf-8",
        newline="\n",
    )
    wrapper.chmod(0o755)
    label = "next-0.3.0-rc.5"
    entry = {
        "label": label,
        "launch": [str(wrapper)],
        "expectedVersion": "0.3.0-rc.5",
    }
    raw_output = (
        ROOT / ".logs" / f"test-dsh-upstream-{os.getpid()}-{uuid.uuid4().hex[:8]}"
    )
    bwrap = shutil.which("bwrap")
    try:
        matrix = watch.execute_matrix(
            [entry], raw_output, timeout=180, bwrap_path=bwrap
        )
    finally:
        shutil.rmtree(raw_output, ignore_errors=True)

    report = {
        "schema": watch.SCHEMA,
        "generatedAt": "2026-12-24T00:00:00+00:00",
        "commit": "test",
        "event": "workflow_dispatch",
        "status": "FAIL",
        "manifestSha256": "0" * 64,
        "manifest": {
            "bundledVersions": ["0.2.1-rc.5", "0.3.0-rc.4"],
            "unchanged": True,
        },
        "upstream": {
            "tags": {"latest": "0.3.0-rc.4", "next": "0.3.0-rc.5"},
            "resolved": {},
        },
        "environment": {"platform": "linux-x64", "bwrap": "test"},
        "restrictions": {
            "modelInvocation": "NOT RUN",
            "secretsUsed": False,
            "manifestModified": False,
            "runtimeActivated": False,
            "published": False,
            "networkNamespace": "loopback-only" if bwrap else "unavailable",
        },
        "rows": [],
        "failures": [],
    }
    if bwrap is None:
        assert matrix["status"] == "blocked"
        assert matrix["failureStage"] == "bwrap"
    else:
        assert matrix["status"] == "failed"
        result = matrix["results"][label]
        assert result["status"] == "failed"
        failed = [check for check in result["checks"] if check["status"] == "failed"]
        assert failed
        assert failed[0]["failureStage"] == "version"
        assert matrix["returncode"] != 0
        report["rows"].append(
            {
                "channel": "next",
                "version": "0.3.0-rc.5",
                "source": "upstream",
                "status": "failed",
                "failureStage": failed[0]["failureStage"],
                "failureReason": f"injected stub failed in {failed[0]['failureStage']}",
                "checks": watch.normalize_checks(result["checks"]),
                "environment": {
                    "platform": "linux-x64",
                    "matrixNodeVersion": result.get("nodeVersion"),
                    "matrixDshVersion": result.get("dshVersion"),
                },
            }
        )
        report["failures"].append("next 0.3.0-rc.5: version: injected stub")

    json_path, markdown_path = watch.write_report(
        tmp_path / "report", watch.sanitize_value(report)
    )
    assert json_path.is_file()
    assert markdown_path.is_file()
    markdown = markdown_path.read_text(encoding="utf-8")
    if bwrap is not None:
        payload = json.loads(json_path.read_text(encoding="utf-8"))
        row = payload["rows"][0]
        assert row["failureStage"] == "version"
        assert row["checks"]
        assert "version" in markdown
        assert "injected stub failed in version" in markdown
    else:
        assert "bwrap" in markdown or report["status"] == "FAIL"


def test_prepare_upstream_candidate_uses_temp_manifest_and_reports_engine_refusal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    manifest_doc = watch.dsh_runtime.load_manifest(watch.MANIFEST_PATH)
    record = _record("0.3.0-rc.5", ">=99")
    document = watch.build_upstream_manifest_doc(manifest_doc, "0.3.0-rc.5", record)
    assert "0.3.0-rc.5" not in manifest_doc["releases"]
    assert document["releases"]["0.3.0-rc.5"]["lock"] == "locks/0.3.0-rc.5"
    manifest_path = tmp_path / "runtime" / "manifest.json"
    manifest_path.parent.mkdir(parents=True)
    manifest_path.write_text(json.dumps(document, indent=2) + "\n", encoding="utf-8")
    loaded = watch.dsh_runtime.load_manifest(manifest_path)
    assert loaded["releases"]["0.3.0-rc.5"]["engines"] == ">=99"

    def fake_generate_lock(
        package, version, registry, lock_dir, runner=watch.run_command
    ):
        del package, version, registry, runner
        lock_dir.mkdir(parents=True, exist_ok=True)
        (lock_dir / "package.json").write_text("{}\n", encoding="utf-8")
        (lock_dir / "package-lock.json").write_text("{}\n", encoding="utf-8")
        return lock_dir / "package-lock.json"

    monkeypatch.setattr(watch, "generate_lock", fake_generate_lock)
    with pytest.raises(watch.RowFailure) as caught:
        watch.prepare_upstream_candidate(
            manifest_doc,
            watch.MANIFEST_PATH,
            "0.3.0-rc.5",
            record,
            tmp_path / "work",
            tmp_path / "candidates",
            timeout=60,
        )
    assert caught.value.stage == "prepare"
    assert caught.value.status == "failed"
    assert "requires Node" in caught.value.reason or "engines" in caught.value.reason
