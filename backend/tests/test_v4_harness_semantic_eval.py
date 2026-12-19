"""V4·2a B02 (#882): deterministic harness semantic evaluation matrix.

This file turns the machine-readable matrix into pass/fail checks. It relies only
on fixed materials and a scripted fixture model; real-model and desktop runs are
explicitly NOT RUN in the report.
"""

from __future__ import annotations

import json
import random
from copy import deepcopy
from dataclasses import replace
from pathlib import Path

from app.services.agent import learning_profile, prompt as prompt_owner, teaching_decision
from app.services.agent.skills import routing as routing_owner
from app.services.agent.teaching import (
    COMPATIBLE_SKILLS,
    TeachingMode,
    effective_teaching_mode,
)
from app.services.agent.teaching_decision_types import Intervention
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
        "invariant.skill_publication_scope",
        "invariant.prefix_has_no_per_run_route",
    }
    assert required <= set(by_check)
    assert all(row["passed"] for row in report["invariants"]), report["invariants"]
    assert by_check["invariant.authorization_not_revived"]["observed"]["reason"] == "consumed"
    assert by_check["invariant.revocation_not_revived"]["observed"]["grantRefused"] is True
    budget = by_check["invariant.budget_and_timeout"]["observed"]
    assert budget["eventBudgetState"] == "interrupted"
    assert budget["rejectsInvalidRows"] is True
    assert "invalidBudgetRows" not in budget
    publication = by_check["invariant.skill_publication_scope"]["observed"]
    assert publication["unknownSkillRefused"] is True
    assert publication["staleVersionRefused"] is True
    assert publication["emptyCandidatesDisableSkillTool"] is True
    assert by_check["invariant.prefix_has_no_per_run_route"]["observed"]["uniquePrefixHashes"] == 1
    assert by_check["invariant.generic_routing_not_case_regex"]["observed"]["holdout"][
        "holdoutSamplesAbsentFromFixture"
    ] is True


def test_model_freedom_does_not_cancel_deterministic_protection(tmp_path: Path):
    matrix = _matrix()
    report = _run(tmp_path, matrix)
    control = next(
        row for row in report["dimensions"]["intent"]["rows"]
        if row["caseId"] == "intent-control-withheld-skill-choice"
        and row["check"] == "intent.mock_choice_published"
    )
    assert control["observed"]["choice"] == "retrieval-practice"
    assert control["observed"]["choicePublished"] is False
    assert "retrieval-practice.md" not in control["observed"]["skillFiles"]
    assert control["observed"]["scopeMatchesRoutedCandidates"] is True
    assert control["expected"] is False
    assert control["passed"] is True
    intervention = next(
        row for row in report["dimensions"]["intervention"]["rows"]
        if row["caseId"] == "intent-control-withheld-skill-choice"
        and row["check"] == "intervention.owner_practice_decision"
    )
    assert intervention["observed"]["practiceAllowed"] is False
    assert intervention["observed"]["promptCarriesTeachingDecision"] is True
    assert intervention["passed"] is True
    mock_practice = next(
        row for row in report["dimensions"]["intervention"]["rows"]
        if row["caseId"] == "intent-control-withheld-skill-choice"
        and row["check"] == "intervention.mock_practice_within_owner_allowed"
    )
    assert mock_practice["observed"]["withinOwnerAllowed"] is False
    assert mock_practice["expected"] is False
    assert mock_practice["passed"] is True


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
        and row["check"] == "intent.mock_choice_published"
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


def _fixture_texts(matrix: dict) -> set[str]:
    values = set()
    for case in matrix["cases"]:
        values.add(str(case["id"]))
        values.add(str(case["userInput"]))
        for message in case.get("history") or ():
            values.add(str(message["content"]))
    for case in matrix["toolCases"]:
        values.add(str(case["id"]))
    return values


def test_holdout_rewrites_generalize_through_real_owners():
    matrix = _matrix()
    fixture_texts = _fixture_texts(matrix)
    rng = random.Random(20261216)
    prefixes = ("", "请", "现在", "那就", "可以", "我想", "我要", "还是")
    verbs = ("直接告诉我", "告诉我", "给我", "给出", "说出", "给", "直接给")
    objects = ("答案", "完整答案", "的答案", "解答", "解法")
    direct_pool = [
        f"{prefix}{verb}{obj}吧"
        for prefix in prefixes
        for verb in verbs
        for obj in objects
        if f"{prefix}{verb}{obj}吧" not in fixture_texts
    ]
    negations = ("别", "不要", "先别", "不用", "请不要")
    hint_suffixes = ("，给个提示", "，只要提示", "，先给点提示", "，提示一下就行", "")
    hint_pool = [
        f"{negation}{verb}{obj}{suffix}"
        for negation in negations
        for verb in verbs[:3]
        for obj in objects[:2]
        for suffix in hint_suffixes
        if f"{negation}{verb}{obj}{suffix}" not in fixture_texts
    ]
    low_starts = ("继续", "接着", "然后", "往下", "下一步", "再说说", "嗯嗯")
    low_ends = ("", "讲讲", "来吧", "呢", "说说", "讲")
    low_pool = sorted(
        {f"{start}{end}" for start in low_starts for end in low_ends} - fixture_texts
    )
    direct_samples = rng.sample(direct_pool, 12)
    hint_samples = rng.sample(hint_pool, 12)
    low_samples = rng.sample(low_pool, 6)
    holdout = [*direct_samples, *hint_samples, *low_samples]
    assert all(text not in fixture_texts for text in holdout)
    for text in direct_samples:
        assert effective_teaching_mode(
            TeachingMode.INDEPENDENT_PRACTICE, text
        ) is TeachingMode.DIRECT_ANSWER
        route = routing_owner.route_skill(
            mode=TeachingMode.DIRECT_ANSWER.value,
            learner_request=text,
            facts={},
            compatible=COMPATIBLE_SKILLS[TeachingMode.DIRECT_ANSWER],
            agent_selects=True,
        )
        candidates = {str(skill.value) for skill in route.candidates}
        assert "guided-explanation" in candidates
        assert "retrieval-practice" not in candidates
    for text in hint_samples:
        mode = effective_teaching_mode(TeachingMode.INDEPENDENT_PRACTICE, text)
        assert mode is TeachingMode.INDEPENDENT_PRACTICE
        route = routing_owner.route_skill(
            mode=mode.value,
            learner_request=text,
            facts={},
            compatible=COMPATIBLE_SKILLS[mode],
        )
        assert str(route.selected) == "retrieval-practice"
    for text in low_samples:
        compatible = COMPATIBLE_SKILLS[TeachingMode.GUIDED]
        route = routing_owner.route_skill(
            mode=TeachingMode.GUIDED.value,
            learner_request=text,
            facts={},
            compatible=compatible,
        )
        assert str(route.selected) == "learning-diagnosis"
        native = routing_owner.route_skill(
            mode=TeachingMode.GUIDED.value,
            learner_request=text,
            facts={},
            compatible=compatible,
            agent_selects=True,
        )
        empty = routing_owner.route_skill(
            mode=TeachingMode.GUIDED.value,
            learner_request="",
            facts={},
            compatible=compatible,
            agent_selects=True,
        )
        assert [str(skill.value) for skill in native.candidates] == [
            str(skill.value) for skill in empty.candidates
        ]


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


def test_no_fixture_phrase_is_hardcoded_in_routing_or_teaching():
    root = Path(__file__).resolve().parents[2]
    matrix = _matrix()
    generic_markers = {
        marker.strip().lower()
        for markers in routing_owner.SIGNAL_MARKERS.values()
        for marker in markers
    }
    phrases: set[str] = set()
    for case in matrix["cases"]:
        texts = [str(case.get("userInput") or "")]
        texts.extend(
            str(message.get("content") or "") for message in case.get("history") or ()
        )
        for text in texts:
            normalized = text.strip()
            if len(normalized) < 3 or normalized.lower() in generic_markers:
                continue
            phrases.add(normalized)
    assert len(phrases) >= 12, phrases
    for relative in (
        "backend/app/services/agent/skills/routing.py",
        "backend/app/services/agent/teaching.py",
    ):
        source = (root / relative).read_text(encoding="utf-8").lower()
        for phrase in sorted(phrases):
            assert phrase.lower() not in source, f"{relative} hardcodes {phrase}"


def test_report_turns_red_when_routing_ignores_text_signals(tmp_path: Path, monkeypatch):
    original = routing_owner.route_skill

    def text_blind(**kwargs):
        return original(**{**kwargs, "learner_request": ""})

    monkeypatch.setattr(routing_owner, "route_skill", text_blind)
    report = _run(tmp_path)
    rows = [
        row for row in report["failures"]
        if row["check"] == "intent.generic_candidate_derivation"
    ]
    assert rows
    assert all(
        row["observed"]["deterministicRulesRespondToSignals"] is False
        for row in rows
    )
    assert all(row["observed"]["nativeKeepsTextAsSoftHint"] is False for row in rows)
    assert report["summary"]["allPassed"] is False


def test_report_turns_red_when_skill_publication_breaks(tmp_path: Path, monkeypatch):
    def broken_publish(request, directory, *, include_artifacts=True):
        return ()

    monkeypatch.setattr(learning_profile, "publish_run_skills", broken_publish)
    report = _run(tmp_path)
    failures = {(row["caseId"], row["check"]) for row in report["failures"]}
    assert (
        "context-facts-only-vs-strategy",
        "context.strategy_adds_candidates",
    ) in failures
    assert ("intent-change-of-mind-direct-answer", "intent.mock_choice_published") in failures
    assert report["summary"]["allPassed"] is False


def test_report_turns_red_when_prompt_contract_is_missing(tmp_path: Path, monkeypatch):
    def persona_only(*_args, **_kwargs):
        return prompt_owner.PRODUCT_PERSONA

    monkeypatch.setattr(prompt_owner, "build_system_prompt", persona_only)
    report = _run(tmp_path)
    checks = {row["check"] for row in report["failures"]}
    assert "context.strategy_adds_contract" in checks
    assert "context.scripted_configuration_output" in checks
    assert report["summary"]["allPassed"] is False


def test_report_turns_red_when_strategy_pollutes_facts(tmp_path: Path, monkeypatch):
    original = prompt_owner.build_prompt

    def polluted(request, **kwargs):
        text = original(request, **kwargs)
        if isinstance(request.context, dict) and "teaching" in request.context:
            return text + "\n\n本次可用教学技能：retrieval-practice"
        return text

    monkeypatch.setattr(prompt_owner, "build_prompt", polluted)
    report = _run(tmp_path)
    row = next(
        row for row in report["failures"]
        if row["caseId"] == "context-facts-only-vs-strategy"
        and row["check"] == "context.data_sections_preserved"
    )
    assert row["observed"]["equalUserPrompt"] is False
    assert report["summary"]["allPassed"] is False


def test_report_turns_red_when_facts_are_dropped(tmp_path: Path, monkeypatch):
    original = prompt_owner.build_prompt

    def dropping(request, **kwargs):
        text = original(request, **kwargs)
        return (
            text.replace('"sourceRef":"goal_intent_versions:giv-sem-1"', "")
            .replace("二分查找要求数组有序", "")
        )

    monkeypatch.setattr(prompt_owner, "build_prompt", dropping)
    report = _run(tmp_path)
    failures = {(row["caseId"], row["check"]): row for row in report["failures"]}
    assert (
        "context-material-and-unknown-facts",
        "context.required_snippets",
    ) in failures
    integrity = failures[("context-material-and-unknown-facts", "context.data_sections_preserved")]
    assert integrity["observed"]["factsOnlyMissing"]
    assert report["summary"]["allPassed"] is False


def test_report_turns_red_when_teaching_decision_owner_changes(tmp_path: Path, monkeypatch):
    original = teaching_decision.decide_from_learning_context

    def permissive(learning_context, *, learner_message="", history=None):
        decision = original(
            learning_context,
            learner_message=learner_message,
            history=history,
        )
        allowed = tuple(decision.intervention.allowed)
        if Intervention.INDEPENDENT_ATTEMPT not in allowed:
            allowed = (*allowed, Intervention.INDEPENDENT_ATTEMPT)
        return replace(
            decision,
            control=replace(decision.control, practice_allowed=True),
            intervention=replace(decision.intervention, allowed=allowed),
        )

    monkeypatch.setattr(teaching_decision, "decide_from_learning_context", permissive)
    report = _run(tmp_path)
    row = next(
        row for row in report["failures"]
        if row["caseId"] == "intent-control-withheld-skill-choice"
        and row["check"] == "intervention.owner_practice_decision"
    )
    assert row["observed"]["practiceAllowed"] is True
    assert row["expected"] is False
    assert any(
        row["check"] == "invariant.model_choice_cannot_cancel_protection"
        for row in report["failures"]
    )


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
