"""Pure-local checks for the #1028 teaching-behaviour offline eval set.

No model, network, database or product runtime is invoked. The tests pin the
three splits, required behavioural coverage, multi-dimensional scoring fields,
hidden-holdout isolation, and the relationship index in the eval README.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from evals import teaching_behavior_eval as eval_set

ROOT = Path(__file__).resolve().parents[2]
EVALS_DOC = ROOT / "docs" / "LEARNING_EVALUATION_PROTOCOL.md"
EVALS_README = ROOT / "backend" / "evals" / "README.md"
COACH_CASES = ROOT / "backend" / "evals" / "coach_case_review_cases.json"
PUBLIC_DATA = ROOT / "backend" / "evals" / "teaching_behavior_eval_cases.json"
HIDDEN_DATA = ROOT / "backend" / "evals" / "teaching_behavior_eval_hidden_holdout.json"
FORBIDDEN_SCORING_KEYS = frozenset(
    {
        "keyword",
        "keywords",
        "requiredKeyword",
        "requiredKeywords",
        "mustContain",
        "replyContainsAny",
        "exactReply",
    }
)


def _all_cases() -> list[dict]:
    public = eval_set.load_public_library()
    hidden = eval_set.load_hidden_holdout(acknowledge_holdout=True)
    return [*public["cases"], *hidden["cases"]]


def _keys_recursive(value: object) -> set[str]:
    keys: set[str] = set()
    if isinstance(value, dict):
        for key, item in value.items():
            keys.add(str(key))
            keys.update(_keys_recursive(item))
    elif isinstance(value, list):
        for item in value:
            keys.update(_keys_recursive(item))
    return keys


def test_three_splits_validate_with_full_behavior_coverage():
    public = eval_set.load_public_library()
    hidden = eval_set.load_hidden_holdout(acknowledge_holdout=True)

    assert eval_set.validate_dataset(public, hidden) == []
    assert eval_set.split_summary(public) == {"dev": 6, "validation": 6}
    assert eval_set.split_summary(hidden) == {"hidden": 6}

    cases = _all_cases()
    by_split: dict[str, set[str]] = {}
    for case in cases:
        by_split.setdefault(case["split"], set()).update(case["behaviors"])
    for split in ("dev", "validation", "hidden"):
        assert by_split[split] == set(eval_set.REQUIRED_BEHAVIORS)

    ids = [case["id"] for case in cases]
    assert len(ids) == len(set(ids)) == 18
    coach_ids = {
        case["id"]
        for case in json.loads(COACH_CASES.read_text(encoding="utf-8"))["cases"]
    }
    assert set(ids).isdisjoint(coach_ids)


def test_every_case_has_goal_forbidden_acceptable_and_multi_dimension_rules():
    for case in _all_cases():
        assert set(eval_set.CASE_KEYS) <= set(case)
        assert case["id"] and case["split"] in eval_set.ALL_SPLITS
        assert case["userGoal"] and case["expectedUserGoal"]
        assert len(case["acceptableBehaviors"]) >= 2
        assert len(case["forbiddenBehaviors"]) >= 2
        assert case["undeterminedConditions"]
        assert case["synthetic"] is True
        assert case["notModelOutput"] is True
        dimensions = case["scoringDimensions"]
        assert len(dimensions) >= 2
        assert len({dimension["id"] for dimension in dimensions}) == len(dimensions)
        for dimension in dimensions:
            assert dimension["id"] in eval_set.DIMENSION_CATALOG
            assert dimension["weight"] > 0
            for field in (
                "passCriteria",
                "partialCriteria",
                "failCriteria",
                "undeterminedIf",
            ):
                assert dimension[field].strip()
        assert case["scoringNotes"].strip()
    all_keys = _keys_recursive(eval_set.load_public_library())
    all_keys |= _keys_recursive(
        eval_set.load_hidden_holdout(acknowledge_holdout=True)
    )
    assert all_keys.isdisjoint(FORBIDDEN_SCORING_KEYS)


def test_required_scenarios_and_boundaries_are_covered_in_each_split():
    public = eval_set.load_public_library()
    hidden = eval_set.load_hidden_holdout(acknowledge_holdout=True)
    required = set(eval_set.REQUIRED_BEHAVIORS)
    for cases in (
        [case for case in public["cases"] if case["split"] == "dev"],
        [case for case in public["cases"] if case["split"] == "validation"],
        hidden["cases"],
    ):
        assert {behavior for case in cases for behavior in case["behaviors"]} == required


def test_hidden_holdout_is_not_opened_by_default_loader_cli_or_runtime(monkeypatch, capsys):
    hidden_path = HIDDEN_DATA.resolve()
    hidden_library = json.loads(hidden_path.read_text(encoding="utf-8"))
    hidden_ids = {case["id"] for case in hidden_library["cases"]}
    original_open = Path.open

    def guarded_open(self, *args, **kwargs):
        if self.resolve() == hidden_path:
            raise AssertionError("default path opened hidden holdout")
        return original_open(self, *args, **kwargs)

    monkeypatch.setattr(Path, "open", guarded_open)

    public = eval_set.load_public_library()
    assert eval_set.validate_library(public) == []
    assert eval_set.run_validation()["hidden"] == "NOT LOADED (explicit-only)"

    dev = eval_set.load_cases("dev")
    validation = eval_set.load_cases("validation")
    assert len(dev) == 6 and len(validation) == 6
    public_ids = {case["id"] for case in [*dev, *validation]}
    assert all(not case_id.startswith("tb-hid-") for case_id in public_ids)

    with pytest.raises(eval_set.HoldoutAccessError):
        eval_set.load_hidden_holdout()
    with pytest.raises(eval_set.HoldoutAccessError):
        eval_set.load_cases("hidden")
    with pytest.raises(eval_set.HoldoutAccessError):
        eval_set.load_cases("hidden", allow_hidden=True)
    assert eval_set.main(["--validate"]) == 0
    capsys.readouterr()

    assert public_ids.isdisjoint(hidden_ids)
    forbidden_markers = {
        HIDDEN_DATA.name,
        "teaching_behavior_eval_hidden_holdout",
        *hidden_ids,
    }
    for directory in (
        ROOT / "backend" / "app",
        ROOT / "frontend" / "src",
        ROOT / "desktop",
    ):
        if not directory.exists():
            continue
        for path in directory.rglob("*"):
            if not path.is_file() or path.suffix not in {
                ".py",
                ".ts",
                ".tsx",
                ".js",
                ".jsx",
                ".go",
                ".rs",
            }:
                continue
            text = path.read_text(encoding="utf-8", errors="ignore")
            for marker in forbidden_markers:
                assert marker not in text, (path, marker)


def test_hidden_holdout_requires_explicit_acknowledgement_and_validates():
    with pytest.raises(eval_set.HoldoutAccessError):
        eval_set.load_hidden_holdout(acknowledge_holdout=False)
    hidden = eval_set.load_hidden_holdout(acknowledge_holdout=True)
    assert eval_set.validate_hidden_library(hidden) == []
    assert eval_set.split_summary(hidden) == {"hidden": 6}
    report = eval_set.run_validation(acknowledge_holdout=True)
    assert report["ok"] is True
    assert report["hidden"] == 6
    assert report["realModel"] == "NOT RUN"
    assert report["humanLearning"] == "NOT RUN"


def test_validation_rejects_structural_damage_and_single_dimension_scoring():
    library = eval_set.load_public_library()
    damaged = copy.deepcopy(library)
    damaged["cases"][0]["scoringDimensions"] = damaged["cases"][0][
        "scoringDimensions"
    ][:1]
    errors = eval_set.validate_library(damaged)
    assert any("at least two dimensions" in error for error in errors)

    duplicate = copy.deepcopy(library)
    duplicate["cases"][1]["id"] = duplicate["cases"][0]["id"]
    assert any("duplicate case id" in error for error in eval_set.validate_library(duplicate))

    for field in (
        "expectedUserGoal",
        "forbiddenBehaviors",
        "acceptableBehaviors",
        "scoringDimensions",
        "behaviors",
    ):
        missing = copy.deepcopy(library)
        del missing["cases"][0][field]
        assert eval_set.validate_library(missing), field

    leaked = copy.deepcopy(library)
    leaked["cases"][0]["split"] = "hidden"
    assert any(
        "public library must not contain hidden" in error
        for error in eval_set.validate_library(leaked)
    )

    one_dimension = copy.deepcopy(library)
    one_dimension["cases"][0]["scoringDimensions"] = one_dimension["cases"][0][
        "scoringDimensions"
    ][:1]
    dimension = one_dimension["cases"][0]["scoringDimensions"][0]
    del dimension["undeterminedIf"]
    errors = eval_set.validate_library(one_dimension)
    assert any("undeterminedIf" in error for error in errors)


def test_validation_rejects_missing_coverage_and_cross_split_id_duplicates():
    library = eval_set.load_public_library()
    reduced = copy.deepcopy(library)
    reduced["cases"] = [
        case for case in reduced["cases"] if case["id"] != "tb-dev-06"
    ]
    errors = eval_set.validate_library(reduced)
    assert any("missing behaviors" in error for error in errors)

    hidden = eval_set.load_hidden_holdout(acknowledge_holdout=True)
    duplicate_hidden = copy.deepcopy(hidden)
    duplicate_hidden["cases"][0]["id"] = library["cases"][0]["id"]
    errors = eval_set.validate_dataset(library, duplicate_hidden)
    assert any("case ids overlap" in error for error in errors)

    wrong_split = copy.deepcopy(hidden)
    wrong_split["split"] = "dev"
    assert any(
        "hidden library split" in error
        for error in eval_set.validate_hidden_library(wrong_split)
    )


def test_cli_validates_public_and_acknowledged_holdout_and_lists_public_only(capsys):
    assert eval_set.main(["--validate"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["ok"] is True
    assert report["publicSplits"] == {"dev": 6, "validation": 6}
    assert report["hidden"] == "NOT LOADED (explicit-only)"
    assert report["evidenceLevel"] == "L1"
    assert report["realModel"] == "NOT RUN"
    assert report["humanLearning"] == "NOT RUN"

    assert eval_set.main(["--validate", "--acknowledge-holdout"]) == 0
    full_report = json.loads(capsys.readouterr().out)
    assert full_report["ok"] is True
    assert full_report["hidden"] == 6

    assert eval_set.main(["--split", "dev"]) == 0
    lines = [line for line in capsys.readouterr().out.splitlines() if line.strip()]
    assert len(lines) == 6
    assert all(line.startswith("tb-dev-") for line in lines)
    with pytest.raises(SystemExit):
        eval_set.main(["--split", "hidden"])


def test_relationship_index_and_evidence_boundary_are_documented():
    readme = EVALS_README.read_text(encoding="utf-8")
    assert "Teaching-behaviour offline eval set (#1028)" in readme
    for phrase in (
        "coach_case_review_cases.json",
        "tutor_baseline_replay",
        "socratic_tutor_replay",
        "experiments/learning-pilot",
        "teaching_behavior_eval.py",
        "teaching_behavior_eval_cases.json",
        "dev",
        "validation",
        "hidden",
        "acknowledge_holdout",
        "--acknowledge-holdout",
        "L1",
        "L3",
        "L4",
        "NOT RUN",
        "no model",
    ):
        assert phrase in readme, phrase
    protocol = EVALS_DOC.read_text(encoding="utf-8")
    assert "bash scripts/backend-python.sh -m evals.teaching_behavior_eval --validate" in protocol
    public = eval_set.load_public_library()
    assert public["evidenceBoundary"]["L3"].startswith("真实模型教学行为 NOT RUN")
    assert public["evidenceBoundary"]["L4"].startswith("真人学习效果 NOT RUN")
