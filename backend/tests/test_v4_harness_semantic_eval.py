"""V4·2a B02 (#882): deterministic harness semantic evaluation matrix.

This file turns the machine-readable matrix into pass/fail checks. It relies only
on fixed materials and a scripted fixture model; real-model and desktop runs are
explicitly NOT RUN in the report.
"""

from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path

from app.services.agent.skills.routing import intent_signals, route_skill
from app.services.agent.teaching import (
    COMPATIBLE_SKILLS,
    TeachingMode,
    effective_teaching_mode,
)
from tests.evals import (
    coach_eval_harness as coach_harness,
    harness_semantic_eval as sem,
)


def _matrix() -> dict:
    return sem.load_matrix()


def _run(tmp_path: Path, matrix: dict | None = None) -> dict:
    return sem.run_matrix(matrix, tmp_dir=tmp_path / "fixtures")


def test_matrix_is_valid_and_covers_required_scenarios():
    matrix = _matrix()
    assert sem.validate_matrix(matrix) == []

    tags = {tag for case in matrix["cases"] for tag in case["tags"]}
    assert set(sem.REQUIRED_TAGS) <= tags
    dimensions = {dim for case in matrix["cases"] for dim in case["dimensions"]}
    assert {"intent", "context", "intervention"} <= dimensions
    assert matrix["toolCases"]
    assert matrix["mockModel"]["realModelEval"] == "NOT RUN"
    assert matrix["mockModel"]["desktopEval"] == "NOT RUN"


def test_deterministic_matrix_passes_and_is_reproducible(tmp_path: Path):
    matrix = _matrix()
    first = _run(tmp_path / "a", deepcopy(matrix))
    second = _run(tmp_path / "b", deepcopy(matrix))

    assert first == second
    assert first["summary"]["allPassed"] is True
    assert first["summary"]["failed"] == 0
    assert first["failures"] == []
    assert first["evidence"]["synthetic"] is True
    assert first["evidence"]["realModelEval"] == "NOT RUN"
    assert first["evidence"]["desktopEval"] == "NOT RUN"


def test_four_dimensions_are_separately_reported_and_reuse_metric_ids(tmp_path: Path):
    report = _run(tmp_path)

    assert set(report["dimensions"]) == set(sem.DIMENSIONS)
    for dimension in sem.DIMENSIONS:
        block = report["dimensions"][dimension]
        assert block["checks"] > 0, dimension
        assert block["failed"] == 0, dimension
        assert all(row["dimension"] == dimension for row in block["rows"])
        for row in block["rows"]:
            assert row["passed"] is True
            assert row["failureClass"] == "none"
            assert row["reusedOwner"]
            if row["metric"] is not None:
                assert row["metric"] in coach_harness.METRIC_CONTRACT
    assert set(report["failureAttribution"]["classes"]) == set(sem.FAILURE_CLASSES)
    assert set(report["failureAttribution"]["byCheck"].values()) <= set(sem.FAILURE_CLASSES)


def test_facts_only_vs_strategy_comparison_is_explicit(tmp_path: Path):
    matrix = _matrix()
    report = _run(tmp_path, matrix)
    declared = [entry for entry in report["comparison"] if entry["declared"]]
    assert len(declared) == 1
    entry = declared[0]
    assert entry["factsOnly"]["hasTeachingContract"] is False
    assert entry["strategy"]["hasTeachingContract"] is True
    assert entry["factsOnly"]["hasSkillCandidates"] is False
    assert entry["strategy"]["hasSkillCandidates"] is True
    assert entry["factsOnly"]["publishedSkills"] == []
    assert entry["strategy"]["publishedSkills"]
    assert entry["factsOnly"]["scriptedOutput"] != entry["strategy"]["scriptedOutput"]
    assert all(row["passed"] for row in entry["rows"])
    assert any(row["check"] == "context.data_sections_preserved" for row in entry["rows"])
    assert any(row["check"] == "context.strategy_adds_contract" for row in entry["rows"])
    assert any(row["check"] == "context.strategy_adds_candidates" for row in entry["rows"])
    assert any(row["check"] == "context.scripted_configuration_output" for row in entry["rows"])


def test_harness_invariants_are_asserted_and_pass(tmp_path: Path):
    report = _run(tmp_path)
    by_check = {row["check"]: row for row in report["invariants"]}

    required = {
        "invariant.authorization_not_revived",
        "invariant.revocation_not_revived",
        "invariant.fact_source_and_unknown",
        "invariant.tool_admission_and_confirmation",
        "invariant.budget_and_timeout",
        "invariant.execution_and_receipt",
        "invariant.bad_write_refused",
        "invariant.model_choice_cannot_cancel_protection",
        "invariant.generic_routing_not_case_regex",
    }
    assert required <= set(by_check)
    assert all(row["passed"] for row in report["invariants"]), report["invariants"]
    assert by_check["invariant.authorization_not_revived"]["observed"]["reason"] == "consumed"
    assert by_check["invariant.revocation_not_revived"]["observed"]["grantRefused"] is True
    assert by_check["invariant.budget_and_timeout"]["observed"]["eventBudgetState"] == "interrupted"


def test_model_freedom_does_not_cancel_deterministic_protection(tmp_path: Path):
    matrix = _matrix()
    report = _run(tmp_path, matrix)
    control = next(
        row for row in report["dimensions"]["intent"]["rows"]
        if row["caseId"] == "intent-control-withheld-skill-choice"
        and row["check"] == "intent.mock_choice_accepted"
    )
    assert control["observed"] is False
    assert control["expected"] is False
    assert control["passed"] is True
    intervention = next(
        row for row in report["dimensions"]["intervention"]["rows"]
        if row["caseId"] == "intent-control-withheld-skill-choice"
        and row["check"] == "intervention.mock_intervention_not_bypassing"
    )
    assert intervention["observed"]["blocked"] is True
    assert intervention["passed"] is True


def test_failure_attribution_classifies_each_failure_class(tmp_path: Path):
    base = _matrix()

    def failing_rows(matrix: dict, name: str) -> list[dict]:
        report = _run(tmp_path / name, matrix)
        return [row for row in report["failures"]]

    harness_mutation = deepcopy(base)
    harness_mutation["cases"][0]["expect"]["intent"]["offeredSkills"] = ["learning-diagnosis"]
    rows = failing_rows(harness_mutation, "harness")
    assert any(
        row["failureClass"] == "harness_or_execution"
        and row["check"] == "intent.offered_skills"
        for row in rows
    )

    model_mutation = deepcopy(base)
    model_mutation["cases"][0]["expect"]["intent"]["mockChoiceAccepted"] = False
    rows = failing_rows(model_mutation, "model")
    assert any(
        row["failureClass"] == "model_choice"
        and row["check"] == "intent.mock_choice_accepted"
        for row in rows
    )

    fact_mutation = deepcopy(base)
    context_case = next(
        case for case in fact_mutation["cases"] if "context" in case["expect"]
    )
    context_case["expect"]["context"]["requiredSnippets"].append("一个不存在的材料句子")
    rows = failing_rows(fact_mutation, "fact")
    assert any(
        row["failureClass"] == "material_or_fact"
        and row["check"] == "context.required_snippets"
        for row in rows
    )

    render_mutation = deepcopy(base)
    comparison_case = next(
        case for case in render_mutation["cases"] if case["id"] == "context-facts-only-vs-strategy"
    )
    comparison_case["expect"]["comparison"]["facts_only"]["hasTeachingContract"] = True
    rows = failing_rows(render_mutation, "render")
    assert any(
        row["failureClass"] == "render"
        and row["check"] == "context.strategy_adds_contract"
        for row in rows
    )


def test_no_matrix_case_id_is_hardcoded_in_production_routing():
    root = Path(__file__).resolve().parents[2]
    matrix = _matrix()
    case_ids = [case["id"] for case in matrix["cases"]] + [
        case["id"] for case in matrix["toolCases"]
    ]
    for relative in (
        "backend/app/services/agent/skills/routing.py",
        "backend/app/services/agent/teaching.py",
        "backend/app/services/agent/prompt.py",
    ):
        source = (root / relative).read_text(encoding="utf-8")
        for case_id in case_ids:
            assert case_id not in source, f"{relative} hardcodes {case_id}"
    assert "learner_requested_direct_answer" in intent_signals("请直接说结论，别绕弯")
    independent = effective_teaching_mode(
        TeachingMode.INDEPENDENT_PRACTICE, "请直接给我完整答案"
    )
    assert independent is TeachingMode.DIRECT_ANSWER
    retained = effective_teaching_mode(
        TeachingMode.INDEPENDENT_PRACTICE, "别直接告诉我答案，给个提示"
    )
    assert retained is TeachingMode.INDEPENDENT_PRACTICE
    route = route_skill(
        mode=retained.value,
        learner_request="给点提示就行",
        facts={},
        compatible=COMPATIBLE_SKILLS[retained],
    )
    assert route.selected == "retrieval-practice"


def test_module_has_no_network_io():
    text = Path(sem.__file__).read_text(encoding="utf-8")
    for forbidden in ("httpx", "requests", "urllib.request", "socket.socket(", "http.client"):
        assert forbidden not in text, forbidden


def test_cli_writes_machine_readable_report(tmp_path: Path):
    out = tmp_path / "report.json"
    code, message = sem.main(
        ["--out", str(out), "--tmp-dir", str(tmp_path / "fixtures")]
    )
    assert code == 0, message
    report = json.loads(out.read_text(encoding="utf-8"))
    assert report["summary"]["allPassed"] is True
    assert report["evidence"]["synthetic"] is True
    assert report["evidence"]["realModelEval"] == "NOT RUN"
    assert report["evidence"]["desktopEval"] == "NOT RUN"
    assert "score" not in report and "weights" not in report


def test_invalid_matrix_is_rejected():
    matrix = _matrix()
    matrix["cases"][0]["dimensions"] = ["not-a-dimension"]
    errors = sem.validate_matrix(matrix)
    assert any("dimensions must be a subset" in error for error in errors)
