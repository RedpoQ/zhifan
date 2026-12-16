"""Isolation tests for the offline restore drill and its temporary-root guard."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from scripts import offline_restore_drill as drill

pytestmark = pytest.mark.real_migrations


def test_offline_restore_drill_passes_all_l1_and_l2_checks(tmp_path: Path) -> None:
    evidence_root = tmp_path / "evidence"
    report = drill.run_drill(evidence_root=evidence_root)

    assert report["status"] == "PASS", report["failedScenarios"]
    assert report["failedScenarios"] == []
    scenario_ids = [scenario["id"] for scenario in report["scenarios"]]
    assert scenario_ids == [
        "l1_lock_conflict",
        "l1_corrupt_input",
        "l1_cross_root_paths",
        "l1_upgrade_failure",
        "l1_interruption_recovery",
        "l2_cli_cross_root_restore",
    ]
    for scenario in report["scenarios"]:
        assert scenario["checks"], scenario["id"]
        assert all(check["status"] == "PASS" for check in scenario["checks"]), scenario["id"]
    boundaries = {boundary["id"]: boundary for boundary in report["boundaries"]}
    assert set(boundaries) >= {
        "foreign_document_path_not_refused",
        "excluded_categories_not_recoverable",
        "snapshot_ledger_row_not_inside_own_artifact",
        "document_file_path_not_rewritten_across_roots",
    }
    cross_root = boundaries["document_file_path_not_rewritten_across_roots"]
    assert cross_root["observed"] is True
    assert cross_root["readStatusWithSourcePresent"] == "RESOLVED"
    assert cross_root["readStatusWithSourceRootIsolated"] == "UNLOCATABLE"
    l2 = report["scenarios"][-1]
    evidence = l2["evidence"]
    assert evidence["manifestFiles"]
    assert evidence["reopened"]["fsrsReviews"][0]["rating"] == 3
    assert evidence["fileIntegrity"]["manifestFilesMatched"] is True
    assert evidence["fileIntegrity"]["targetAttachmentMatchesSourceAndManifest"] is True
    assert evidence["sourceAvailability"]["readStatusWithSourcePresent"] == "RESOLVED"
    assert evidence["sourceAvailability"]["resolvedPathInsideSourceRoot"] is True
    assert evidence["independentRead"]["sourceRootPresentDuringRead"] is False
    assert evidence["independentRead"]["readStatusWithSourceRootIsolated"] == "UNLOCATABLE"
    assert evidence["independentRead"]["blocksWithSourceRootIsolated"] == 0
    assert evidence["independentRead"]["readableFromTargetRoot"] is False
    check_names = [check["name"] for check in l2["checks"]]
    assert any(
        "isolated reports UNLOCATABLE, not readable" in name for name in check_names
    )
    assert "reopened destination reads the same learning unit body" not in check_names
    assert report["elapsedSeconds"] >= 0
    assert report["notRun"]
    assert not any(evidence_root.iterdir()), "temporary drill workdirs must be removed"


def test_drill_cli_writes_report_and_returns_zero(tmp_path: Path) -> None:
    evidence_root = tmp_path / "evidence"
    report_path = tmp_path / "report.json"
    completed = subprocess.run(
        [
            sys.executable,
            str(Path(drill.__file__)),
            "--evidence-root",
            str(evidence_root),
            "--report",
            str(report_path),
        ],
        capture_output=True,
        text=True,
        timeout=240,
        check=False,
    )

    assert completed.returncode == 0, completed.stderr
    report = json.loads(report_path.read_text(encoding="utf-8"))
    printed = json.loads(completed.stdout)
    assert report["status"] == "PASS"
    assert printed["status"] == "PASS"
    assert [scenario["id"] for scenario in report["scenarios"]] == [
        scenario["id"] for scenario in printed["scenarios"]
    ]
    assert not any(evidence_root.iterdir())


def test_drill_refuses_a_data_named_evidence_root(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="disposable log directory"):
        drill.run_drill(evidence_root=tmp_path / "data")


def test_drill_report_keeps_cross_root_limitation_out_of_readable_pass(
    tmp_path: Path,
) -> None:
    report = drill.run_drill(evidence_root=tmp_path / "evidence")
    l2 = report["scenarios"][-1]
    independent = l2["evidence"]["independentRead"]

    assert independent["readStatusWithSourceRootIsolated"] == "UNLOCATABLE"
    assert independent["readableFromTargetRoot"] is False
    assert independent["sourceRootPresentDuringRead"] is False
    assert "not counted as readable PASS" in independent["note"]
    isolated_check = next(
        check
        for check in l2["checks"]
        if "isolated reports UNLOCATABLE, not readable" in check["name"]
    )
    assert isolated_check["status"] == "PASS"
    assert "status=UNLOCATABLE" in isolated_check["detail"]


def test_snapshot_ignores_lock_file_and_sees_restore_residue(tmp_path: Path) -> None:
    root = tmp_path / "snapshot-root"
    root.mkdir()
    (root / ".zhifan-backup.lock").write_text("lock", encoding="utf-8")
    assert drill._snapshot(root)["tree"] == []
    residue = root / ".restore-previous-backup_20261201T000000_deadbeef_12345678"
    residue.mkdir()
    (residue / "ROLLBACK.json").write_text("{}", encoding="utf-8")
    snapshot = drill._snapshot(root)
    assert f"{residue.name}/" in snapshot["tree"]
    assert f"{residue.name}/ROLLBACK.json" in snapshot["tree"]
    assert snapshot["database"] is None
