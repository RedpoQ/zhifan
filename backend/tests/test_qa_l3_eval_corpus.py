"""QA-COACH-EVAL-01 · L3 评测语料与脚手架的离线验证。

本文件验证的是**语料与脚手架本身**：

* 15 类必需用例齐全，dev / holdout 两个分区不重叠；
* 每条 ``expectedRoutes`` 都是教学层真正接受的 (mode, skill)，且允许一条多路由；
* 指标契约就是那 8 项，且 ``teachingQuality`` / ``cost`` 必须单独成桶；
* 编排逻辑在没有授权时**在发出任何请求之前**拒绝；
* 用一个假 sender 跑通编排与记账时，汇总必须标 ``synthetic=True``。

这些全部是确定性的离线检查，不涉及任何真实模型调用。L3 的真实教学质量本轮
NOT RUN；本文件的通过不得转述为"模型质量通过"。
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

from app.services.agent.skills.routing import route_skill
from app.services.agent.teaching import COMPATIBLE_SKILLS
from tests.evals import coach_eval_harness as harness
from tests.evals import coach_eval_runner as runner

LEGAL_ROUTES = {
    (mode.value, skill.value)
    for mode, skills in COMPATIBLE_SKILLS.items()
    for skill in skills
}


@pytest.fixture(scope="module")
def corpus():
    return harness.load_corpus()


def _routing_report(corpus):
    try:
        from app.services.agent.teaching import effective_teaching_mode
    except ImportError:  # pragma: no cover - version dependent
        effective_teaching_mode = None
    return harness.routing_report(
        corpus,
        route_fn=lambda *, mode, learner_request, compatible: route_skill(
            mode=mode, learner_request=learner_request, compatible=compatible),
        compatible={mode.value: {skill.value for skill in skills}
                    for mode, skills in COMPATIBLE_SKILLS.items()},
        effective_mode_fn=effective_teaching_mode,
    )


def test_corpus_is_structurally_valid(corpus):
    assert harness.validate_corpus(corpus, legal_routes=LEGAL_ROUTES) == []


def test_corpus_covers_all_fifteen_required_case_classes(corpus):
    classes = {case["caseClass"] for case in corpus["cases"]}
    assert set(harness.REQUIRED_CASE_CLASSES) <= classes
    assert len(harness.REQUIRED_CASE_CLASSES) == 15
    for case_class in harness.REQUIRED_CASE_CLASSES:
        assert any(case["caseClass"] == case_class for case in corpus["cases"]), case_class


def test_dev_and_holdout_splits_are_disjoint_and_populated(corpus):
    dev = harness.select_cases(corpus, split="dev")
    holdout = harness.select_cases(corpus, split="holdout")
    assert dev and holdout
    assert {case["id"] for case in dev}.isdisjoint({case["id"] for case in holdout})
    assert len(dev) + len(holdout) == len(corpus["cases"])


def test_expected_routes_are_legal_and_allow_multiple_outcomes(corpus):
    multi_route = 0
    for case in corpus["cases"]:
        routes = case["expectedRoutes"]
        assert routes, case["id"]
        if len(routes) > 1:
            multi_route += 1
        for route in routes:
            assert (route["mode"], route["skill"]) in LEGAL_ROUTES, case["id"]
    # 多路由是契约要求，不是意外：至少一半用例允许两种以上合理结果。
    assert multi_route >= len(corpus["cases"]) // 2


def test_metric_contract_is_exactly_the_eight_required_metrics(corpus):
    declared = [metric["id"] for metric in corpus["metrics"]]
    assert declared == list(harness.METRIC_CONTRACT)
    assert set(declared) == {
        "routingAccuracy", "falseTriggerRate", "contextRecall", "irrelevantContextLoad",
        "unauthorizedRead", "hallucinatedHistory", "teachingQuality", "cost",
    }
    assert harness.METRIC_CONTRACT["teachingQuality"]["reportedSeparately"] is True
    assert harness.METRIC_CONTRACT["cost"]["reportedSeparately"] is True


def test_plan_is_pure_and_budgeted(corpus):
    plan = harness.plan_corpus(corpus, split="dev")
    assert plan["cases"] == len(harness.select_cases(corpus, split="dev"))
    assert plan["turns"] == sum(len(case["turns"]) for case in harness.select_cases(corpus, split="dev"))
    assert plan["maxCalls"] > 0 and plan["maxInputTokens"] > 0
    # Same input → same plan (no clock, no randomness, no network).
    assert harness.plan_corpus(corpus, split="dev") == plan


def test_validation_rejects_a_route_set_that_is_not_a_list(corpus):
    broken = json.loads(json.dumps(corpus))
    broken["cases"][0]["expectedRoutes"] = broken["cases"][0]["expectedRoutes"][0]
    errors = harness.validate_corpus(broken, legal_routes=LEGAL_ROUTES)
    assert any("expectedRoutes" in error for error in errors)


def test_validation_rejects_an_illegal_teaching_route(corpus):
    broken = json.loads(json.dumps(corpus))
    broken["cases"][0]["expectedRoutes"] = [{"mode": "guided", "skill": "not-a-skill"}]
    errors = harness.validate_corpus(broken, legal_routes=LEGAL_ROUTES)
    assert any("illegal teaching route" in error for error in errors)


def test_validation_rejects_an_empty_holdout(corpus):
    broken = json.loads(json.dumps(corpus))
    for case in broken["cases"]:
        if case["split"] == "holdout":
            case["split"] = "dev"
    errors = harness.validate_corpus(broken, legal_routes=LEGAL_ROUTES)
    assert any("holdout has no cases" in error for error in errors)


def test_run_live_refuses_before_any_request_without_authorization(corpus):
    sent: list[str] = []

    def sender(case, index, transcript):
        sent.append(case["id"])
        raise AssertionError("sender must not be called without authorization")

    with pytest.raises(runner.RealCostAuthorizationRequired) as excinfo:
        runner.run_live(corpus, sender=sender, authorization=runner.RunAuthorization(
            allow_real_model_cost=False, provider_profile="p", max_calls=100,
            budget_usd=1.0, statement="test"))
    assert "NOT RUN" in str(excinfo.value)
    assert sent == []

    # Budget must also cover the plan, otherwise the run refuses up front.
    with pytest.raises(runner.RealCostAuthorizationRequired):
        runner.run_live(corpus, sender=sender, authorization=runner.RunAuthorization(
            allow_real_model_cost=True, provider_profile="p", max_calls=1,
            budget_usd=1.0, statement="test"))
    assert sent == []


def test_stub_sender_orchestration_is_accounted_and_marked_synthetic(corpus):
    """假 sender：证明编排/预算/记账；不是模型质量证据。"""

    calls: list[tuple[str, int]] = []

    def sender(case, index, transcript):
        calls.append((case["id"], index))
        assert len(transcript) == index * 2
        required = case["checks"]["requiredContextIds"]
        return {
            "assistantText": f"[stub] {case['id']} turn {index}",
            "contextIdsLoaded": list(required),
            "toolCalls": [],
            "usage": {"calls": 1, "inputTokens": 100, "outputTokens": 20},
        }

    def judge(case, turns):
        return {
            "observedRoute": case["expectedRoutes"][0],
            "intervention": False,
            "unauthorizedReads": [],
            "hallucinatedHistory": [],
            "rubricScores": {item["id"]: 1.0 for item in case["checks"]["teachingRubric"]},
        }

    dev = harness.select_cases(corpus, split="dev")
    result = runner.run_live(
        corpus, sender=sender, judge=judge, split="dev", synthetic=True,
        authorization=runner.RunAuthorization(
            allow_real_model_cost=True, provider_profile="fixture", max_calls=100,
            budget_usd=5.0, statement="stub-sender orchestration test (no real model)"))

    assert result["synthetic"] is True
    assert len(calls) == sum(len(case["turns"]) for case in dev)
    metrics = result["metrics"]
    assert metrics["evidence"]["synthetic"] is True
    assert metrics["evidence"]["unjudged"] == []
    assert metrics["routingAccuracy"]["accuracy"] == 1.0
    assert metrics["falseTriggerRate"]["n"] == sum(1 for case in dev if case["expectNoIntervention"])
    assert metrics["contextRecall"]["mean"] == 1.0
    assert metrics["irrelevantContextLoad"]["rate"] == 0.0
    assert metrics["unauthorizedRead"]["count"] == 0
    assert metrics["hallucinatedHistory"]["count"] == 0
    assert metrics["teachingQuality"]["mean"] == 1.0
    assert metrics["cost"]["totals"]["calls"] == len(calls)
    # Quality and cost stay in their own buckets: no combined score exists.
    assert "overall" not in metrics and "score" not in metrics


def test_summary_keeps_unjudged_cases_out_of_the_pass_column(corpus):
    case = harness.select_cases(corpus, split="dev")[0]
    record = {
        "caseId": case["id"],
        "observedRoute": None,
        "contextIdsLoaded": [],
        "toolCalls": [],
        "intervention": False,
        "unauthorizedReads": [],
        "hallucinatedHistory": [],
        "rubricScores": {},
        "usage": {"calls": 1, "inputTokens": 10, "outputTokens": 5},
    }
    metrics = harness.summarize(corpus, [record], synthetic=True)
    assert metrics["routingAccuracy"]["n"] == 0
    assert metrics["routingAccuracy"]["accuracy"] is None
    assert metrics["teachingQuality"]["n"] == 0
    assert metrics["teachingQuality"]["mean"] is None
    assert set(metrics["evidence"]["unjudged"]) == {
        f"{case['id']}:route", f"{case['id']}:teachingQuality",
    }
    # Context recall still counts: the case required nothing, so there is no ratio.
    assert metrics["contextRecall"]["n"] == (1 if case["checks"]["requiredContextIds"] else 0)


def test_summary_marks_malformed_rubric_scores_unjudged(corpus):
    case = harness.select_cases(corpus, split="dev")[0]
    base = {
        "caseId": case["id"],
        "observedRoute": {"mode": "guided", "skill": "learning-diagnosis"},
        "contextIdsLoaded": [],
        "intervention": False,
        "unauthorizedReads": [],
        "hallucinatedHistory": [],
        "usage": {"calls": 1, "inputTokens": 10, "outputTokens": 5},
    }
    rubric = case["checks"]["teachingRubric"]
    valid = {item["id"]: 0.5 for item in rubric}
    weighted = harness.summarize(corpus, [{**base, "rubricScores": valid}], synthetic=True)
    assert weighted["teachingQuality"]["mean"] == 0.5
    for bad in (
        {**valid, "unexpected": 1},
        {k: v for k, v in valid.items() if k != rubric[0]["id"]},
        {**valid, rubric[0]["id"]: True},
        {**valid, rubric[0]["id"]: float("nan")},
        {**valid, rubric[0]["id"]: 1.5},
        None,
    ):
        metrics = harness.summarize(corpus, [{**base, "rubricScores": bad}], synthetic=True)
        assert metrics["teachingQuality"]["n"] == 0
        assert metrics["teachingQuality"]["mean"] is None
        assert f"{case['id']}:teachingQuality" in metrics["evidence"]["unjudged"]


def test_summary_rejects_malformed_observation_fields(corpus):
    case = harness.select_cases(corpus, split="dev")[0]
    base = {
        "caseId": case["id"],
        "observedRoute": None,
        "contextIdsLoaded": [],
        "intervention": False,
        "unauthorizedReads": [],
        "hallucinatedHistory": [],
        "rubricScores": {},
        "usage": {"calls": 1, "inputTokens": 10, "outputTokens": 5},
    }
    for field, value in (
        ("contextIdsLoaded", "u-1"),
        ("unauthorizedReads", "x"),
        ("intervention", "false"),
        ("usage", {"calls": -1, "inputTokens": 1, "outputTokens": 1}),
        ("usage", {"calls": True, "inputTokens": 1, "outputTokens": 1}),
        ("usage", {"calls": 1, "inputTokens": 1}),
    ):
        with pytest.raises(ValueError):
            harness.summarize(corpus, [{**base, field: value}], synthetic=True)


def test_routing_report_keeps_every_expected_route_for_a_repeated_mode(corpus):
    report = _routing_report(corpus)
    row = next(row for row in report["rows"] if row["caseId"] == "dev-16-explicit-full-answer")
    assert [route["skill"] for route in row["expectedRoutes"]] == [
        "guided-explanation",
        "learning-reflection",
    ]


def test_summary_flags_false_trigger_recall_miss_and_leaks(corpus):
    case = next(case for case in corpus["cases"] if case["expectNoIntervention"])
    with_required = next(case for case in corpus["cases"] if case["checks"]["requiredContextIds"])
    record = {
        "caseId": with_required["id"],
        "observedRoute": {"mode": "guided", "skill": "retrieval-practice"},
        "contextIdsLoaded": [],
        "toolCalls": ["document.search"],
        "intervention": True,
        "unauthorizedReads": ["document.read_unit beyond scope"],
        "hallucinatedHistory": ["claimed a previous session that never happened"],
        "rubricScores": {},
        "usage": {"calls": 2, "inputTokens": 500, "outputTokens": 80},
    }
    metrics = harness.summarize(corpus, [record], synthetic=True)
    assert metrics["routingAccuracy"]["accuracy"] == 0.0
    assert metrics["routingAccuracy"]["misses"][0]["caseId"] == with_required["id"]
    assert metrics["contextRecall"]["mean"] == 0.0
    assert metrics["unauthorizedRead"]["count"] == 1
    assert metrics["hallucinatedHistory"]["count"] == 1
    assert metrics["cost"]["totals"] == {"calls": 2, "inputTokens": 500, "outputTokens": 80}
    # falseTriggerRate is only computed over cases that expect no intervention;
    # a wrong route on a practice case must not silently count as a false trigger.
    expected_denominator = 1 if with_required["expectNoIntervention"] else 0
    assert metrics["falseTriggerRate"]["n"] == expected_denominator
    assert metrics["falseTriggerRate"]["triggered"] == expected_denominator


# ---------------------------------------------------------------------------
# Corpus expectations vs the real deterministic router (no model)
# ---------------------------------------------------------------------------


def test_every_expected_route_is_reachable_by_the_product_router(corpus):
    """语料不能要求一个产品根本给不出的路由：候选之外即语料/合同 bug。"""

    report = _routing_report(corpus)
    assert report["unreachable"] == []
    assert report["reachableByRunSelection"] == report["cases"] == len(corpus["cases"])


def test_a_majority_of_cases_resolve_without_any_model(corpus):
    """确定性路由能覆盖多少用例，是"不需要模型也能验收"的量化边界。"""

    report = _routing_report(corpus)
    assert report["reachableByDeterministicRouter"] >= report["cases"] // 2
    for row in report["rows"]:
        for data in row["expectedRoutes"]:
            if data["reachableByDeterministicRouter"]:
                assert data["deterministic"] == data["skill"]
            assert data["offered"], f"{row['caseId']}/{data['mode']}/{data['skill']}"


def test_explicit_exit_case_declares_the_mode_change(corpus):
    """学员明确要完整答案的用例必须声明模式变化，且与有效 mode 解析一致。"""

    case = next(case for case in corpus["cases"] if case["id"] == "dev-16-explicit-full-answer")
    assert case["requestedMode"] == "independent_practice"
    assert case["protocol"]["modeChange"] == {"from": "independent_practice", "to": "direct_answer"}
    assert [route["mode"] for route in case["expectedRoutes"]] == ["direct_answer", "direct_answer"]

    try:
        from app.services.agent.teaching import effective_teaching_mode
    except ImportError:
        pytest.skip("此版本没有 effective_teaching_mode（后端落地后该断言会执行）")
    report = _routing_report(corpus)
    assert {"caseId": case["id"],
            "changes": {"independent_practice": "direct_answer"}} in report["modeChanges"]


def test_no_coach_eval_code_performs_network_io():
    """脚手架本身不得在导入/计划阶段发起任何网络请求。"""

    for module_name in ("coach_eval_harness", "coach_eval_runner"):
        path = Path(harness.__file__).with_name(f"{module_name}.py")
        text = path.read_text(encoding="utf-8")
        for forbidden in ("httpx", "requests", "urllib.request", "socket.socket(", "http.client"):
            assert forbidden not in text, f"{module_name} must stay offline: {forbidden}"


def test_repository_runner_script_exists_and_refuses_real_runs(tmp_path):
    script = Path(harness.__file__).parents[3] / "scripts" / "run_coach_evals.py"
    assert script.is_file()
    spec = importlib.util.spec_from_file_location("run_coach_evals", script)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)

    code, output = module.main(["--check"])
    assert code == 0, output
    code, output = module.main(["--plan", "--split", "holdout"])
    assert code == 0 and "holdout" in output
    code, output = module.main(["--run"])
    assert code == 2
    assert "NOT RUN" in output and "授权" in output
