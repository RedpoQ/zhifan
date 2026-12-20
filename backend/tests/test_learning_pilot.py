"""Offline learning-pilot tool: frozen forms, CSV validation and scoring.

The real effectiveness study is NOT RUN. These tests exercise only synthetic
identities and scores plus malformed/boundary rows that must be rejected or
treated as missing.
"""

from __future__ import annotations

import csv
import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "learning_pilot.py"
FROZEN = ROOT / "experiments" / "learning-pilot"

DEFAULT_UTC = {
    "pre": "2026-01-01T09:00:00+00:00",
    "post": "2026-01-01T10:00:00+00:00",
    "d7": "2026-01-08T10:00:00+00:00",
    "fork": "2026-01-08T11:00:00+00:00",
}


def _load():
    spec = importlib.util.spec_from_file_location("learning_pilot", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def pilot():
    return _load()


def _rows(
    pilot,
    *,
    participant="p1",
    arm="A",
    phases=("pre", "post", "d7", "fork"),
    utc=None,
    minutes=None,
    answer="1",
    reason="1",
    first="1",
    unaided="1",
    unseen="1",
):
    stamps = {**DEFAULT_UTC, **(utc or {})}
    durations = {"pre": "0", "post": "30", "d7": "0", "fork": "0", **(minutes or {})}
    rows = []
    for phase in phases:
        for item in range(1, len(pilot.FORMS[phase]) + 1):
            rows.append(
                {
                    "participant": participant,
                    "arm": arm,
                    "phase": phase,
                    "utc": stamps[phase],
                    "minutes": durations[phase],
                    "item": str(item),
                    "first": first,
                    "unaided": unaided,
                    "unseen": unseen,
                    "answer": answer,
                    "reason": reason,
                }
            )
    return rows


def _replace(rows, phase, item, **changes):
    for row in rows:
        if row["phase"] == phase and int(row["item"]) == item:
            row.update(changes)
            return
    raise AssertionError(f"row not found: {phase} {item}")


def test_check_command_verifies_fixed_outputs_and_declares_not_run():
    result = subprocess.run(
        [sys.executable, str(SCRIPT), "check"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert "15 fixed outputs checked" in result.stdout
    assert "synthetic eligibility checks passed" in result.stdout
    assert "real_learning_effect=NOT RUN" in result.stdout


def test_four_forms_have_expected_item_counts_and_sizes(pilot):
    assert list(pilot.PHASES) == ["pre", "post", "d7", "fork"]
    assert [len(pilot.FORMS[phase]) for phase in pilot.PHASES] == [5, 5, 5, 3]
    assert pilot.DELAY_HOURS == 168
    assert pilot.MIN_REPORTABLE_N == 5


def test_freeze_writes_forms_rubric_template_protocol_and_hashes(pilot, tmp_path):
    out = tmp_path / "frozen"
    manifest = pilot.freeze(out)

    assert manifest["freeze_version"] == pilot.freeze_version()
    assert manifest["schema_version"] == pilot.SCHEMA_VERSION
    assert manifest["scoring_version"] == pilot.SCORING_VERSION
    assert manifest["delay_hours"] == 168
    assert manifest["real_learning_effect"] == "NOT RUN"
    assert manifest["independent_review_required"] is True

    assert (out / "empty.csv").read_text(encoding="utf-8") == (
        ",".join(pilot.FIELDS) + "\n"
    )
    for phase in pilot.PHASES:
        text = (out / f"{phase}.txt").read_text(encoding="utf-8")
        assert f"1. {pilot.FORMS[phase][0][0]}" in text
        assert f"{len(pilot.FORMS[phase])}. " in text
    pre_text = (out / "pre.txt").read_text(encoding="utf-8")
    assert "[1, 2]" not in pre_text
    assert "逐题写出执行后 a 的值并解释原因。" in pre_text

    rubric = json.loads((out / "rubric.json").read_text(encoding="utf-8"))
    assert rubric["forms"]["fork"]["items"][0]["criterion"]
    assert rubric["scoring"]["answer"] == "0/1 或留空；留空为无效记录，不按 0 分处理"
    assert rubric["independent_review_required"] is True
    assert rubric["real_learning_effect"] == "NOT RUN"

    protocol = (out / "protocol.md").read_text(encoding="utf-8")
    for phrase in (
        "同资料",
        "同模型",
        "时间预算",
        "分层随机",
        "盲评",
        "独立审题",
        "168",
        "NOT RUN",
    ):
        assert phrase in protocol

    hashes = (out / "freeze.sha256").read_text(encoding="utf-8").splitlines()
    assert any(line.endswith("  pre.txt") for line in hashes)
    assert any(line.endswith("  rubric.json") for line in hashes)
    assert any(line.endswith("  protocol.md") for line in hashes)

    with pytest.raises(pilot.PilotInputError):
        pilot.freeze(out)
    assert pilot.freeze(out, force=True)["freeze_version"] == manifest["freeze_version"]


def test_committed_frozen_artifacts_match_tool(pilot, tmp_path):
    generated = tmp_path / "generated"
    manifest = pilot.freeze(generated)
    committed = json.loads((FROZEN / "manifest.json").read_text(encoding="utf-8"))
    assert committed == manifest
    for name in manifest["files"]:
        assert (FROZEN / name).read_bytes() == (generated / name).read_bytes()
    assert (FROZEN / "freeze.sha256").read_bytes() == (
        generated / "freeze.sha256"
    ).read_bytes()


def test_complete_synthetic_person_scores_changes_and_hourly_gain(pilot):
    result = pilot.analyze(_rows(pilot))

    assert result["ineligible_rows"] == 0
    assert result["real_learning_effect"] == "NOT RUN"
    person = result["people"][0]
    assert person["participant"] == "p1"
    assert person["arm"] == "A"
    assert person["pre"] == 100.0
    assert person["post"] == 100.0
    assert person["d7"] == 100.0
    assert person["fork"] == 100.0
    assert person["minutes"] == 30.0
    assert person["gain"] == 0.0
    assert person["retained_gain"] == 0.0
    assert person["change_since_post"] == 0.0
    assert person["gain_hour"] == 0.0
    assert result["incomplete_participants"] == []

    summary = result["summary"]["A"]
    assert summary["participants"] == 1
    assert summary["gain"] == {
        "n": 1,
        "missing": 0,
        "median": None,
        "iqr": None,
        "note": summary["gain"]["note"],
    }
    assert "样本不足" in summary["gain"]["note"]
    assert "不作因果结论" in summary["gain"]["note"]


def test_missing_phase_is_missing_not_zero_and_counted(pilot):
    result = pilot.analyze(
        _rows(pilot, phases=("pre", "post"))
    )
    person = result["people"][0]
    assert person["pre"] == 100.0
    assert person["post"] == 100.0
    assert person["d7"] is None
    assert person["fork"] is None
    assert person["retained_gain"] is None
    assert person["change_since_post"] is None
    assert result["incomplete_participants"] == ["p1"]

    summary = result["summary"]["A"]
    assert summary["retained_gain"]["n"] == 0
    assert summary["retained_gain"]["missing"] == 1
    assert summary["retained_gain"]["median"] is None
    assert summary["fork"]["n"] == 0
    assert summary["fork"]["missing"] == 1


def test_delay_window_requires_at_least_168_hours_from_post(pilot):
    exact = pilot.analyze(
        _rows(pilot, utc={"d7": "2026-01-08T18:00:00+08:00"})
    )
    assert exact["people"][0]["d7"] == 100.0

    too_early = pilot.analyze(
        _rows(pilot, utc={"d7": "2026-01-08T09:59:59+00:00"})
    )
    person = too_early["people"][0]
    assert person["d7"] is None
    assert person["retained_gain"] is None
    assert person["change_since_post"] is None
    assert "168" in person["excluded"]["d7"]
    assert too_early["summary"]["A"]["d7"]["missing"] == 1

    fork_early = pilot.analyze(
        _rows(pilot, utc={"fork": "2026-01-08T09:59:59+00:00"})
    )
    assert fork_early["people"][0]["fork"] is None
    assert "168" in fork_early["people"][0]["excluded"]["fork"]


def test_zero_minutes_skips_ratio_but_keeps_gain(pilot):
    result = pilot.analyze(_rows(pilot, minutes={"post": "0"}))
    person = result["people"][0]
    assert person["gain"] == 0.0
    assert person["gain_hour"] is None
    assert result["summary"]["A"]["gain_hour"]["missing"] == 1


def test_low_score_and_partial_migration_are_scored_separately(pilot):
    rows = _rows(pilot, answer="0", reason="0")
    for row in rows:
        if row["phase"] == "pre":
            row["answer"] = "1"
            row["reason"] = "1"
        if row["phase"] == "fork":
            row["answer"] = "1"
            row["reason"] = "0"
    result = pilot.analyze(rows)
    person = result["people"][0]
    assert person["pre"] == 100.0
    assert person["post"] == 0.0
    assert person["gain"] == -100.0
    assert person["fork"] == 50.0
    assert person["fork_solution"] == 100.0
    assert person["fork_reason"] == 0.0


def test_ineligible_rows_are_counted_not_scored_as_zero(pilot, tmp_path):
    marker = tmp_path / "participant-code-ran"
    rows = _rows(pilot)
    _replace(rows, "pre", 1, first="0")
    _replace(rows, "post", 1, unaided="0")
    _replace(rows, "d7", 1, unseen="0")
    _replace(
        rows,
        "fork",
        1,
        answer=f"__import__('pathlib').Path('{marker}').write_text('x')",
    )

    result = pilot.analyze(rows)
    assert not marker.exists()
    assert result["ineligible_rows"] == 4
    assert result["counts"]["ineligible_reasons"] == {
        "not_first": 1,
        "assisted": 1,
        "exposed": 1,
        "invalid_score": 1,
    }
    person = result["people"][0]
    assert person["pre"] is None
    assert person["post"] is None
    assert person["d7"] is None
    assert person["fork"] is None


def test_blank_score_is_missing_not_zero(pilot):
    rows = _rows(pilot)
    _replace(rows, "pre", 1, answer="")
    result = pilot.analyze(rows)
    assert result["ineligible_rows"] == 1
    assert result["people"][0]["pre"] is None
    assert result["summary"]["A"]["gain"]["missing"] == 1


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"first": "0"}, "not_first"),
        ({"unaided": "0"}, "assisted"),
        ({"unseen": "0"}, "exposed"),
        ({"answer": "2"}, "invalid_score"),
        ({"reason": ""}, "invalid_score"),
    ],
)
def test_eligibility_field_violations_are_classified(pilot, change, message):
    rows = _rows(pilot)
    _replace(rows, "pre", 1, **change)
    result = pilot.analyze(rows)
    assert result["counts"]["ineligible_reasons"] == {message: 1}


def test_structural_input_errors_are_rejected(pilot):
    duplicate = _rows(pilot)
    duplicate.append(dict(duplicate[0]))
    with pytest.raises(pilot.PilotInputError, match="duplicate"):
        pilot.analyze(duplicate)

    naive = _rows(pilot, utc={"pre": "2026-01-01T09:00:00"})
    with pytest.raises(pilot.PilotInputError, match="timezone"):
        pilot.analyze(naive)

    bad_stamp = _rows(pilot, utc={"pre": "not-a-time"})
    with pytest.raises(pilot.PilotInputError, match="timestamp"):
        pilot.analyze(bad_stamp)

    out_of_order = _rows(
        pilot, utc={"pre": "2026-01-01T11:00:00+00:00"}
    )
    with pytest.raises(pilot.PilotInputError, match="order"):
        pilot.analyze(out_of_order)

    mixed_stamp = _rows(pilot)
    _replace(mixed_stamp, "pre", 1, utc="2026-01-01T09:00:01+00:00")
    with pytest.raises(pilot.PilotInputError, match="one timestamp"):
        pilot.analyze(mixed_stamp)

    mixed_minutes = _rows(pilot)
    _replace(mixed_minutes, "post", 1, minutes="31")
    with pytest.raises(pilot.PilotInputError, match="duration"):
        pilot.analyze(mixed_minutes)

    bad_arm = _rows(pilot, arm="C")
    with pytest.raises(pilot.PilotInputError, match="arm"):
        pilot.analyze(bad_arm)

    changed_arm = _rows(pilot)
    for row in changed_arm:
        if row["phase"] == "post":
            row["arm"] = "B"
    with pytest.raises(pilot.PilotInputError, match="arm"):
        pilot.analyze(changed_arm)

    bad_phase = _rows(pilot)
    bad_phase[0]["phase"] = "week1"
    with pytest.raises(pilot.PilotInputError, match="phase"):
        pilot.analyze(bad_phase)

    bad_item = _rows(pilot)
    bad_item[0]["item"] = "6"
    with pytest.raises(pilot.PilotInputError, match="item"):
        pilot.analyze(bad_item)

    bad_minutes = _rows(pilot, minutes={"post": "-1"})
    with pytest.raises(pilot.PilotInputError, match="minutes"):
        pilot.analyze(bad_minutes)

    huge_minutes = _rows(pilot, minutes={"post": "1440"})
    with pytest.raises(pilot.PilotInputError, match="minutes"):
        pilot.analyze(huge_minutes)

    non_numeric = _rows(pilot, minutes={"post": "abc"})
    with pytest.raises(pilot.PilotInputError, match="minutes"):
        pilot.analyze(non_numeric)


def test_median_and_iqr_only_when_five_eligible_people(pilot):
    four = []
    for index in range(4):
        four.extend(_rows(pilot, participant=f"p{index}"))
    small = pilot.analyze(four)
    assert small["summary"]["A"]["participants"] == 4
    assert small["summary"]["A"]["gain"]["n"] == 4
    assert small["summary"]["A"]["gain"]["median"] is None

    five = list(four)
    five.extend(_rows(pilot, participant="p4"))
    ok = pilot.analyze(five)
    assert ok["summary"]["A"]["gain"]["n"] == 5
    assert ok["summary"]["A"]["gain"]["median"] == 0.0
    assert ok["summary"]["A"]["gain"]["iqr"] == 0.0
    assert "不作因果结论" in ok["summary"]["A"]["gain"]["note"]


def test_csv_reader_requires_exact_template_header(pilot, tmp_path):
    good = tmp_path / "records.csv"
    with good.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=pilot.FIELDS)
        writer.writeheader()
        writer.writerows(_rows(pilot))
    result = pilot.analyze_csv(good)
    assert len(result["people"]) == 1

    extra = tmp_path / "extra.csv"
    extra.write_text(
        ",".join([*pilot.FIELDS, "raw_answer"]) + "\n", encoding="utf-8"
    )
    with pytest.raises(pilot.PilotInputError, match="header"):
        pilot.analyze_csv(extra)

    missing = tmp_path / "missing.csv"
    missing.write_text(",".join(pilot.FIELDS[:-1]) + "\n", encoding="utf-8")
    with pytest.raises(pilot.PilotInputError, match="header"):
        pilot.analyze_csv(missing)


def test_cli_analyze_prints_json_and_rejects_bad_csv(pilot, tmp_path):
    good = tmp_path / "records.csv"
    with good.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=pilot.FIELDS)
        writer.writeheader()
        writer.writerows(_rows(pilot))
    result = subprocess.run(
        [sys.executable, str(SCRIPT), "analyze", str(good)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    payload = json.loads(result.stdout)
    assert payload["people"][0]["participant"] == "p1"

    bad = tmp_path / "bad.csv"
    bad.write_text("participant,arm\np1,A\n", encoding="utf-8")
    rejected = subprocess.run(
        [sys.executable, str(SCRIPT), "analyze", str(bad)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert rejected.returncode != 0
    assert "header" in rejected.stderr


def test_preflight_lists_review_consent_anonymity_blinding_and_incomplete_gates(pilot):
    gate = pilot.preflight()
    assert gate["schema"] == pilot.PREFLIGHT_SCHEMA
    assert gate["real_learning_effect"] == "NOT RUN"
    assert gate["ready_for_recruitment"] is False
    assert gate["same_conditions"]["time_budget_minutes"] == 30

    review = gate["review_gate"]
    assert review["required_independent_reviewers"] == 2
    assert review["reviewers_must_be_independent_of_item_authors"] is True
    assert review["requires_unanimous_agreement"] is True
    assert review["requires_small_sample_difficulty_check"] is True
    assert review["status"] == "NOT RUN"

    assert gate["consent_and_withdrawal"]["withdrawal_anytime_without_penalty"] is True
    assert gate["consent_and_withdrawal"]["status"] == "NOT RUN"
    assert gate["anonymous_records"]["status"] == "NOT RUN"
    assert gate["blind_scoring"]["scorer_sees_arm"] is False
    assert gate["blind_scoring"]["reveal_after_scoring_frozen"] is True
    assert gate["blind_scoring"]["status"] == "NOT RUN"
    assert gate["answer_context_isolation"]["status"] == "PASS"

    incomplete = gate["incomplete_prerequisites"]
    ids = {item["id"] for item in incomplete}
    assert {
        "independent_item_review",
        "small_sample_difficulty_check",
        "preregistered_freeze_signoff",
        "consent_and_withdrawal",
        "anonymous_record_lifecycle",
        "blind_scoring_operations",
        "same_conditions_model_authorization",
        "real_delay_retention_window",
        "human_learning_effect",
    } == ids
    assert all(item["status"] == "NOT RUN" and item["blocking"] for item in incomplete)
    assert set(gate["launch_blockers"]) == ids


def test_assign_arms_is_deterministic_and_balanced_within_strata(pilot):
    pre = {"p1": 100, "p2": 100, "p3": 60, "p4": 60, "p5": 20, "p6": 20}
    first = pilot.assign_arms(pre)
    second = pilot.assign_arms(dict(reversed(list(pre.items()))))
    assert first == second
    assert first["seed"] == pilot.GROUPING_SEED
    assert set(first["assignments"]) == set(pre)
    for stratum in first["strata"].values():
        assert stratum["armCounts"] == {"A": 1, "B": 1}
    assert list(first["assignments"].values()).count("A") == 3
    assert list(first["assignments"].values()).count("B") == 3

    with pytest.raises(pilot.PilotInputError, match="score"):
        pilot.assign_arms({"p1": 101})
    with pytest.raises(pilot.PilotInputError):
        pilot.assign_arms({})


def test_blind_scoring_sheet_hides_arm_and_unblinds_identically(pilot):
    rows = _rows(pilot, participant="p1", arm="A") + _rows(
        pilot, participant="p2", arm="B"
    )
    blind, mapping = pilot.build_blind_sheet(rows)
    assert all("arm" not in row for row in blind)
    assert all(set(row) == set(pilot.BLIND_FIELDS) for row in blind)
    assert all(row["participant"].startswith("blind-") for row in blind)
    assert {info["participant"] for info in mapping.values()} == {"p1", "p2"}
    assert pilot.unblind_rows(blind, mapping) == rows
    second_blind, second_mapping = pilot.build_blind_sheet(rows)
    assert second_blind == blind
    assert pilot.blind_mapping_digest(second_mapping) == pilot.blind_mapping_digest(
        mapping
    )
    with pytest.raises(pilot.PilotInputError):
        pilot.unblind_rows(blind, {})


def test_rehearsal_covers_synthetic_paths_and_recomputes(pilot):
    report = pilot.rehearse()
    assert report["schema"] == pilot.REHEARSAL_SCHEMA
    assert report["synthetic"] is True
    assert report["humanData"] is False
    assert report["realLearningEffect"] == "NOT RUN"
    assert report["simulatedTimeCountsAsRetention"] is False
    assert report["providerCalls"] == 0
    assert report["recruited"] == 0
    assert report["freezeVersion"] == pilot.freeze_version()
    assert report["evidenceLevels"]["L1"] == "PASS"
    assert report["evidenceLevels"]["L4"] == "NOT RUN"
    assert report["preflight"] == pilot.preflight()

    grouping = report["grouping"]
    assert list(grouping["assignments"].values()).count("A") == 3
    assert list(grouping["assignments"].values()).count("B") == 3

    forms = report["forms"]
    assert all(
        forms[phase]["expectedAnswersIncluded"] is False
        for phase in pilot.PHASES
    )
    assert all(
        forms[phase]["itemCount"] == len(pilot.FORMS[phase])
        for phase in pilot.PHASES
    )

    scoring = report["scoring"]
    assert scoring["blind"] is True
    assert scoring["blindSheetContainsArm"] is False
    assert scoring["unblindMatchesRows"] is True
    analysis = scoring["analysis"]
    assert analysis["real_learning_effect"] == "NOT RUN"
    people = {person["participant"]: person for person in analysis["people"]}
    complete = people["syn-complete"]
    assert complete["pre"] == 100.0
    assert complete["post"] == 100.0
    assert complete["d7"] == 100.0
    assert complete["fork_solution"] == 100.0
    assert complete["fork_reason"] < 100.0
    assert analysis["counts"]["ineligible_reasons"]["assisted"] == 1
    assert people["syn-hint"]["post"] is None
    assert people["syn-withdraw"]["post"] is not None
    assert people["syn-withdraw"]["d7"] is None
    assert people["syn-withdraw"]["fork"] is None
    assert "syn-withdraw" in analysis["incomplete_participants"]
    assert people["syn-early"]["post"] == 100.0
    assert people["syn-early"]["d7"] is None
    assert "168" in people["syn-early"]["excluded"]["d7"]
    assert people["syn-early"]["fork"] is None
    assert people["syn-missing"]["d7"] is None
    assert people["syn-missing"]["fork"] == 100.0
    assert analysis["counts"]["ineligible_reasons"]["invalid_score"] == 1
    assert analysis["summary"]["A"]["gain"]["median"] is None

    absence = report["absenceHandling"]
    assert absence["noImputation"] is True
    assert absence["withdrawals"][0]["participant"] == "syn-withdraw"
    assert absence["hints"][0]["participant"] == "syn-hint"
    assert report["recomputation"]["recomputedMatches"] is True
    assert pilot.rehearse() == report


def test_rehearsal_cli_writes_recomputable_report_and_preflight(pilot, tmp_path):
    out = tmp_path / "rehearsal"
    completed = subprocess.run(
        [sys.executable, str(SCRIPT), "rehearse", str(out)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    report = json.loads((out / "rehearsal-report.json").read_text(encoding="utf-8"))
    assert json.loads((out / "preflight.json").read_text(encoding="utf-8")) == (
        pilot.preflight()
    )
    recomputed = subprocess.run(
        [sys.executable, str(SCRIPT), "analyze", str(out / "rehearsal-records.csv")],
        capture_output=True,
        text=True,
        check=False,
    )
    assert recomputed.returncode == 0, recomputed.stderr
    assert json.loads(recomputed.stdout) == report["scoring"]["analysis"]

    refused = subprocess.run(
        [sys.executable, str(SCRIPT), "rehearse", str(out)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert refused.returncode == 2
    assert "overwrite" in refused.stderr
    forced = subprocess.run(
        [sys.executable, str(SCRIPT), "rehearse", str(out), "--force"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert forced.returncode == 0, forced.stderr


def test_committed_rehearsal_and_preflight_match_tool(pilot, tmp_path):
    generated = tmp_path / "rehearsal"
    pilot.write_rehearsal(generated)
    for name in (
        "preflight.json",
        "rehearsal-records.csv",
        "rehearsal-report.json",
    ):
        assert (FROZEN / name).read_bytes() == (generated / name).read_bytes()


def _write_csv(path, fields, rows):
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(fields))
        writer.writeheader()
        writer.writerows(rows)


def _consent_row(pilot, **overrides):
    row = {
        "consent_id": "consent-1",
        "participant": "p1",
        "consent_version": pilot.CONSENT_VERSION,
        "granted_at_utc": "2026-01-01T08:00:00+00:00",
        "withdrawn_at_utc": "",
        "withdrawal_choice": "",
        "anonymous_summary_allowed": "1",
        "identity_mapping_ref": "mapping-1",
    }
    row.update(overrides)
    return row


def test_protocol_and_frozen_artifacts_declare_endpoints_denominator_and_authorization(pilot):
    protocol = (FROZEN / "protocol.md").read_text(encoding="utf-8")
    assert "四个阶段均需 first=1、unaided=1、unseen=1" in protocol
    for phrase in (
        "主要终点",
        "次要终点",
        "有效终点分母",
        "评分冻结后解盲",
        "NOT AUTHORIZED",
        "consent_version",
        "L3 模型",
        "模拟时间戳",
        "168",
    ):
        assert phrase in protocol, phrase

    rubric = json.loads((FROZEN / "rubric.json").read_text(encoding="utf-8"))
    assert rubric["endpoints"]["primary"] == [
        "gain",
        "retained_gain",
        "fork_solution",
        "fork_reason",
    ]
    assert rubric["endpoints"]["l3_model_scoring_included"] is False
    assert rubric["authorization"]["status"] == "NOT AUTHORIZED"
    assert rubric["authorization"]["authorized"] is False
    assert rubric["consent_version"] == pilot.CONSENT_VERSION

    gate = pilot.preflight()
    assert gate["endpoints"]["separate_from_l3_model_scoring"] is True
    assert gate["research_authorization"]["status"] == "NOT AUTHORIZED"
    assert gate["research_authorization"]["authorized"] is False
    assert gate["record_lifecycle"]["no_product_database_write"] is True
    assert gate["record_lifecycle"]["identity_mapping_separate"] is True

    authorization = json.loads(
        (FROZEN / "authorization.json").read_text(encoding="utf-8")
    )
    assert authorization["status"] == "NOT AUTHORIZED"
    assert authorization["authorized"] is False
    assert authorization["human_recruitment_allowed"] is False
    assert (
        FROZEN / "consent-records.csv"
    ).read_text(encoding="utf-8") == ",".join(pilot.CONSENT_FIELDS) + "\n"

    manifest = json.loads((FROZEN / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["authorized"] is False
    assert manifest["authorization_status"] == "NOT AUTHORIZED"
    for name in ("consent-records.csv", "authorization.json"):
        assert name in manifest["files"]


def test_prepare_writes_isolated_unauthorized_workspace_and_refuses_overwrite(
    pilot, tmp_path
):
    out = tmp_path / "study"
    manifest = pilot.prepare_research_dir(out)
    assert manifest["schema"] == pilot.RESEARCH_DIR_SCHEMA
    assert manifest["isolated_from_product_data"] is True
    assert manifest["product_database_touched"] is False
    assert manifest["authorized"] is False
    assert manifest["authorization"]["status"] == "NOT AUTHORIZED"
    assert manifest["recruitment_status"] == "NOT RUN"
    assert manifest["recruitment_performed"] is False
    assert manifest["real_learning_effect"] == "NOT RUN"
    assert manifest["real_user_data_read"] is False
    assert manifest["provider_calls"] == 0
    assert manifest["network_requests"] == 0
    assert manifest["freeze_version"] == pilot.freeze_version()
    for name in (
        "protocol.md",
        "pre.txt",
        "post.txt",
        "d7.txt",
        "fork.txt",
        "empty.csv",
        "rubric.json",
        "preflight.json",
        "consent-records.csv",
        "authorization.json",
        "research-manifest.json",
    ):
        assert (out / name).is_file(), name
    assert json.loads(
        (out / "research-manifest.json").read_text(encoding="utf-8")
    ) == manifest

    with pytest.raises(pilot.PilotInputError, match="overwrite"):
        pilot.prepare_research_dir(out)
    forced = pilot.prepare_research_dir(out, force=True)
    assert forced["schema"] == pilot.RESEARCH_DIR_SCHEMA


def test_force_refuses_to_overwrite_existing_participant_or_consent_records(
    pilot, tmp_path
):
    out = tmp_path / "study-with-consent"
    pilot.prepare_research_dir(out)
    _write_csv(
        out / "consent-records.csv",
        pilot.CONSENT_FIELDS,
        [_consent_row(pilot)],
    )
    before = (out / "consent-records.csv").read_text(encoding="utf-8")
    with pytest.raises(pilot.PilotInputError, match="participant/consent records"):
        pilot.prepare_research_dir(out, force=True)
    assert (out / "consent-records.csv").read_text(encoding="utf-8") == before
    with pytest.raises(pilot.PilotInputError, match="participant/consent records"):
        pilot.freeze(out, force=True)
    assert (out / "consent-records.csv").read_text(encoding="utf-8") == before


def test_entries_refuse_product_data_root_and_database_paths(pilot, tmp_path):
    product_target = ROOT / "data" / "pilot-should-not-exist"
    for entry in (
        pilot.freeze,
        pilot.write_rehearsal,
        pilot.prepare_research_dir,
    ):
        with pytest.raises(pilot.PilotInputError, match="product data"):
            entry(product_target)
        assert not product_target.exists()
        db_target = tmp_path / "records.sqlite3"
        with pytest.raises(pilot.PilotInputError, match="database"):
            entry(db_target)
        assert not db_target.exists()

    rejected = subprocess.run(
        [sys.executable, str(SCRIPT), "prepare", str(product_target)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert rejected.returncode == 2
    assert "product data" in rejected.stderr
    assert not product_target.exists()


def test_prepare_cli_reports_unauthorized_state(pilot, tmp_path):
    out = tmp_path / "cli-study"
    completed = subprocess.run(
        [sys.executable, str(SCRIPT), "prepare", str(out)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    assert "research_authorized=false" in completed.stdout
    assert "authorization_status=NOT AUTHORIZED" in completed.stdout
    assert "recruitment_status=NOT RUN" in completed.stdout
    assert "real_learning_effect=NOT RUN" in completed.stdout
    manifest = json.loads(
        (out / "research-manifest.json").read_text(encoding="utf-8")
    )
    assert manifest["authorized"] is False
    assert manifest["product_database_touched"] is False


def test_consent_ledger_validation_and_rejections(pilot, tmp_path):
    rows = [
        _consent_row(pilot, consent_id="c1", participant="p1"),
        _consent_row(
            pilot,
            consent_id="c2",
            participant="p2",
            withdrawn_at_utc="2026-01-01T12:00:00+00:00",
            withdrawal_choice="export_then_delete",
        ),
    ]
    summary = pilot.parse_consent_rows(rows)
    assert summary["consent_version"] == pilot.CONSENT_VERSION
    assert summary["counts"] == {
        "total": 2,
        "active": 1,
        "withdrawn": 1,
        "withdrawal_choices": {"export_then_delete": 1},
        "anonymous_summary_allowed": 2,
    }

    consent_path = tmp_path / "consent.csv"
    _write_csv(consent_path, pilot.CONSENT_FIELDS, rows)
    completed = subprocess.run(
        [sys.executable, str(SCRIPT), "validate-consent", str(consent_path)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    payload = json.loads(completed.stdout)
    assert payload["consent_version"] == pilot.CONSENT_VERSION
    assert payload["counts"]["total"] == 2

    bad_header = tmp_path / "bad-consent.csv"
    bad_header.write_text("participant,consent_id\np1,c1\n", encoding="utf-8")
    rejected_header = subprocess.run(
        [sys.executable, str(SCRIPT), "validate-consent", str(bad_header)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert rejected_header.returncode == 2
    assert "header" in rejected_header.stderr

    invalid_cases = [
        [
            _consent_row(pilot, consent_id="c1", participant="p1"),
            _consent_row(pilot, consent_id="c1", participant="p2"),
        ],
        [
            _consent_row(pilot, consent_id="c1", participant="p1"),
            _consent_row(pilot, consent_id="c2", participant="p1"),
        ],
        [_consent_row(pilot, consent_version="old-consent")],
        [_consent_row(pilot, granted_at_utc="2026-01-01T08:00:00")],
        [
            _consent_row(
                pilot,
                granted_at_utc="2026-01-01T09:00:00+00:00",
                withdrawn_at_utc="2026-01-01T08:00:00+00:00",
                withdrawal_choice="delete",
            )
        ],
        [
            _consent_row(
                pilot,
                withdrawn_at_utc="2026-01-01T09:00:00+00:00",
                withdrawal_choice="keep",
            )
        ],
        [_consent_row(pilot, withdrawal_choice="delete")],
        [_consent_row(pilot, anonymous_summary_allowed="2")],
        [_consent_row(pilot, participant="real@example.com")],
        [_consent_row(pilot, identity_mapping_ref="real name")],
    ]
    for bad_rows in invalid_cases:
        with pytest.raises(pilot.PilotInputError):
            pilot.parse_consent_rows(bad_rows)


def test_analyze_with_consent_cross_checks_coverage_time_and_withdrawal(
    pilot, tmp_path
):
    records = _rows(pilot)
    records_path = tmp_path / "records.csv"
    _write_csv(records_path, pilot.FIELDS, records)
    consent_path = tmp_path / "consent.csv"
    _write_csv(consent_path, pilot.CONSENT_FIELDS, [_consent_row(pilot)])

    result = pilot.analyze_csv(records_path, consent_path)
    assert result["real_learning_effect"] == "NOT RUN"
    assert result["consent_traceability"]["status"] == "PASS"
    assert result["consent_traceability"]["participants_in_records"] == 1
    assert result["consent_traceability"]["participants_missing_consent"] == 0
    assert result["consent_traceability"]["records_checked"] == len(records)

    cli = subprocess.run(
        [
            sys.executable,
            str(SCRIPT),
            "analyze",
            str(records_path),
            "--consent",
            str(consent_path),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert cli.returncode == 0, cli.stderr
    payload = json.loads(cli.stdout)
    assert payload["consent_traceability"]["records_checked"] == len(records)

    _write_csv(
        consent_path,
        pilot.CONSENT_FIELDS,
        [_consent_row(pilot, consent_id="c2", participant="p2")],
    )
    with pytest.raises(pilot.PilotInputError, match="missing recorded consent"):
        pilot.analyze_csv(records_path, consent_path)

    _write_csv(
        consent_path,
        pilot.CONSENT_FIELDS,
        [_consent_row(pilot, granted_at_utc="2026-01-01T09:30:00+00:00")],
    )
    with pytest.raises(pilot.PilotInputError, match="precedes recorded consent"):
        pilot.analyze_csv(records_path, consent_path)

    _write_csv(
        consent_path,
        pilot.CONSENT_FIELDS,
        [
            _consent_row(
                pilot,
                withdrawn_at_utc="2026-01-01T10:30:00+00:00",
                withdrawal_choice="delete",
            )
        ],
    )
    with pytest.raises(pilot.PilotInputError, match="after consent withdrawal"):
        pilot.analyze_csv(records_path, consent_path)

    _write_csv(
        consent_path,
        pilot.CONSENT_FIELDS,
        [
            _consent_row(
                pilot,
                withdrawn_at_utc="2026-01-09T00:00:00+00:00",
                withdrawal_choice="delete",
            )
        ],
    )
    with pytest.raises(pilot.PilotInputError, match="must be deleted"):
        pilot.analyze_csv(records_path, consent_path)

    _write_csv(
        consent_path,
        pilot.CONSENT_FIELDS,
        [
            _consent_row(
                pilot,
                withdrawn_at_utc="2026-01-09T00:00:00+00:00",
                withdrawal_choice="export_then_delete",
            )
        ],
    )
    with pytest.raises(pilot.PilotInputError, match="must be deleted"):
        pilot.analyze_csv(records_path, consent_path)

    surviving = _rows(pilot, participant="p2")
    surviving_path = tmp_path / "surviving.csv"
    _write_csv(surviving_path, pilot.FIELDS, surviving)
    _write_csv(
        consent_path,
        pilot.CONSENT_FIELDS,
        [
            _consent_row(
                pilot,
                consent_id="c1",
                participant="p1",
                withdrawn_at_utc="2026-01-09T00:00:00+00:00",
                withdrawal_choice="delete",
            ),
            _consent_row(pilot, consent_id="c2", participant="p2"),
        ],
    )
    allowed = pilot.analyze_csv(surviving_path, consent_path)
    assert allowed["consent_traceability"]["withdrawn_participants"] == ["p1"]
    assert allowed["consent_traceability"]["withdrawn_consents_without_records"] == [
        "p1"
    ]
    assert allowed["consent_traceability"]["no_records_after_withdrawal"] is True


def test_docs_index_links_pilot_protocol_and_commands():
    docs_index = (ROOT / "docs" / "README.md").read_text(encoding="utf-8")
    assert "../experiments/learning-pilot/protocol.md" in docs_index
    assert "scripts/learning_pilot.py" in docs_index
    protocol_doc = (
        ROOT / "docs" / "LEARNING_EVALUATION_PROTOCOL.md"
    ).read_text(encoding="utf-8")
    for command in (
        "python scripts/learning_pilot.py prepare <dir>",
        "python scripts/learning_pilot.py validate-consent <consent.csv>",
        "python scripts/learning_pilot.py analyze <records.csv> --consent <consent.csv>",
    ):
        assert command in protocol_doc
