"""Learning UI L3 real-model evaluation plan, four arms and denominator rules (#1178)."""

from __future__ import annotations

import json
import socket
from pathlib import Path
from typing import Any

import pytest

from evals import learning_ui_l3_eval as l3


def _valid_reply(
    sample: dict[str, Any],
    *,
    cost_status: str = "missing",
    model: str | None = None,
) -> dict[str, Any]:
    expected = l3.expected_selection(sample)
    capability = expected["capabilityId"]
    renderer_kind = l3.renderer.renderer_for_capability(capability)
    concepts = "、".join(sample["requiredConcepts"])
    text = f"{sample['title']}：覆盖{concepts}。"
    reply = {
        "intent": sample["intent"],
        "capabilityId": capability,
        "renderer": renderer_kind,
        "summaryMarkdown": text,
        "steps": [{"label": "要点", "text": concepts}],
        "textAlternative": text,
        "visualization": {
            "needed": False,
            "type": "text",
            "medium": "text",
            "genre": "说明",
            "rationale": "文字已足够。",
            "learningIntent": "理解概念。",
        },
        "selectionReason": "按学习意图选择已登记能力。",
    }
    result: dict[str, Any] = {
        "reply": json.dumps(reply, ensure_ascii=False),
        "responseModel": model or f"fake-{sample['id']}-v1",
        "usage": {"calls": 1, "inputTokens": 100, "outputTokens": 50},
        "latencyMs": 1.5,
    }
    if cost_status == "known":
        result["costUsd"] = 0.001
    return result


def _sender_for(samples: list[dict[str, Any]], *, cost_status: str = "missing"):
    by_id = {sample["id"]: sample for sample in samples}
    calls: list[dict[str, Any]] = []

    def sender(request: dict[str, Any]) -> dict[str, Any]:
        calls.append(request)
        return _valid_reply(by_id[request["sampleId"]], cost_status=cost_status)

    return sender, calls


def test_plan_splits_four_arms_across_samples_and_call_ceiling() -> None:
    plan = l3.build_plan()
    assert plan["status"] == "NOT RUN"
    assert plan["sampleSet"]["sampleCount"] == 8
    assert len(plan["arms"]) == 4
    assert plan["plannedCalls"] == 32
    assert plan["maxCalls"] == 39
    assert plan["retryReserve"] == {"ratio": 0.2, "calls": 7}
    arms = {(arm["promptVariant"], arm["skillMounted"]): arm for arm in plan["arms"]}
    assert set(arms) == {
        ("current_contract", False),
        ("current_contract", True),
        ("explicit_capability_list", False),
        ("explicit_capability_list", True),
    }
    assert all(arm["samples"] == 8 for arm in plan["arms"])
    assert plan["budget"]["budgetUsd"] is None
    assert plan["provider"]["providerCostStatus"] == "UNKNOWN"
    assert plan["evidenceLevels"]["L4"]["inL3Denominator"] is False
    assert plan["evidenceLevels"]["L4"]["denominator"] == 0
    assert plan["evidenceLevels"]["L3"]["plannedCases"] == 32
    assert plan["evidenceLevels"]["L3"]["denominator"] == 0


def test_prompts_separate_contract_capability_list_and_selection_skill() -> None:
    sample = l3.load_frozen_samples()[0][0]
    arms = {arm["id"]: arm for arm in l3.ARM_SPECS}
    contract = l3._prompt_for(sample, arms["contract_no_skill"])
    listed = l3._prompt_for(sample, arms["capability_list_no_skill"])
    skilled = l3._prompt_for(sample, arms["contract_with_skill"])
    assert l3.explainer_visualization_plan.VISUALIZATION_PROMPT in contract["systemPrompt"]
    assert "explainer.param_quadratic" not in contract["systemPrompt"]
    assert "显式能力清单" in listed["systemPrompt"]
    assert "explainer.param_quadratic" in listed["systemPrompt"]
    assert l3.selection_skill.render_learning_ui_selection_guidance() in skilled["systemPrompt"]
    assert l3.selection_skill.render_learning_ui_selection_guidance() not in contract["systemPrompt"]
    assert sample["title"] in contract["userPrompt"]
    assert "、".join(sample["requiredConcepts"]) in contract["userPrompt"]


def test_plan_cli_is_pure_local_and_prints_four_arms_budget_and_calls(
    tmp_path: Path, capsys, monkeypatch: pytest.MonkeyPatch
) -> None:
    def no_socket(*args: object, **kwargs: object) -> None:
        raise AssertionError("--plan must not create a network socket")

    monkeypatch.setattr(socket, "socket", no_socket)
    assert l3.main(["--plan", "--out-dir", str(tmp_path)]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["plannedCalls"] == 32
    assert payload["maxCalls"] == 39
    assert len(payload["arms"]) == 4
    assert all(arm["samples"] == 8 for arm in payload["arms"])
    assert payload["budget"]["budgetUsd"] is None
    assert "requires explicit user authorization" in payload["budget"]["budgetStatus"]
    assert json.loads((tmp_path / "plan.json").read_text(encoding="utf-8")) == payload


def test_default_invocation_is_plan_without_network(
    tmp_path: Path, capsys, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        socket, "socket", lambda *a, **k: (_ for _ in ()).throw(AssertionError("network"))
    )
    assert l3.main(["--out-dir", str(tmp_path)]) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "NOT RUN"


def test_missing_authorization_exits_not_run_before_sender_and_excludes_denominator(
    tmp_path: Path, capsys, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[dict[str, Any]] = []

    def sender(request: dict[str, Any]) -> dict[str, Any]:
        calls.append(request)
        raise AssertionError("sender must not be called without authorization")

    monkeypatch.setattr(
        socket, "socket", lambda *a, **k: (_ for _ in ()).throw(AssertionError("network"))
    )
    report = l3.run_evaluation(sender=sender)
    assert report["status"] == "NOT RUN"
    assert report["failClosed"] is True
    assert report["modelInvocation"]["callsMade"] == 0
    assert report["denominators"]["formalDenominator"] == 0
    assert report["denominators"]["notRun"] == 32
    assert report["denominators"]["excludedFromDenominator"] == 32
    assert report["excludedFromDenominator"]
    assert report["excludedFromDenominator"][0]["scope"] == "preflight"
    assert report["preflightFailures"]
    assert report["cases"] == []
    assert calls == []

    assert l3.main(["--run", "--out-dir", str(tmp_path)]) == 2
    captured = capsys.readouterr().out
    assert "NOT RUN" in captured
    saved = json.loads((tmp_path / "report.json").read_text(encoding="utf-8"))
    assert saved["status"] == "NOT RUN"
    assert saved["denominators"]["formalDenominator"] == 0
    assert (tmp_path / "report.md").is_file()


def test_magpie_sender_without_key_fails_not_run_without_network(
    tmp_path: Path, capsys, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(l3.MAGPIE_KEY_ENV, raising=False)
    monkeypatch.setattr(
        socket, "socket", lambda *a, **k: (_ for _ in ()).throw(AssertionError("network"))
    )
    code = l3.main(
        [
            "--run",
            "--enable-real-model",
            "--allow-real-model-cost",
            "--provider-profile",
            "magpie",
            "--model",
            "some-model",
            "--max-calls",
            "32",
            "--budget-usd",
            "1",
            "--statement",
            "not authorized",
            "--sender",
            "magpie",
            "--out-dir",
            str(tmp_path),
        ]
    )
    assert code == 2
    out = capsys.readouterr().out
    assert "NOT RUN" in out
    assert l3.MAGPIE_KEY_ENV in out


def test_authorization_validation_covers_budget_cap_model_statement_sender() -> None:
    valid = {
        "enable_real_model": True,
        "allow_real_model_cost": True,
        "provider_profile": "profile",
        "model": "model",
        "max_calls": 32,
        "budget_usd": 1.0,
        "statement": "user approved",
        "sender": lambda request: {},
    }
    assert l3.authorization_problems(**valid) == []
    assert l3.authorization_problems(**{**valid, "max_calls": 39}) == []
    assert "planned calls 32 exceed max_calls=31" in l3.authorization_problems(
        **{**valid, "max_calls": 31}
    )
    assert "exceeds retry ceiling 39" in " ".join(
        l3.authorization_problems(**{**valid, "max_calls": 40})
    )
    assert l3.authorization_problems(**{**valid, "budget_usd": 0})
    assert l3.authorization_problems(**{**valid, "provider_profile": ""})
    assert l3.authorization_problems(**{**valid, "model": ""})
    assert l3.authorization_problems(**{**valid, "statement": " "})
    assert l3.authorization_problems(**{**valid, "enable_real_model": False})
    assert l3.authorization_problems(**{**valid, "allow_real_model_cost": False})
    assert l3.authorization_problems(**{**valid, "sender": None})


def test_malformed_harness_sample_is_excluded_and_never_enters_formal_denominator() -> None:
    samples = l3.load_frozen_samples()[0]
    good = dict(samples[0])
    bad = dict(samples[1])
    bad["requiredConcepts"] = []
    sender, calls = _sender_for([good])
    report = l3.run_evaluation(
        enable_real_model=True,
        allow_real_model_cost=True,
        provider_profile="fake-profile",
        model="fake-model",
        max_calls=10,
        budget_usd=1.0,
        statement="authorized test spend",
        sender=sender,
        samples=[good, bad],
    )
    assert report["status"] == "COMPLETED"
    assert report["harnessFailures"]
    assert report["harnessFailures"][0]["sampleId"] == bad["id"]
    assert report["denominators"]["plannedCases"] == 8
    assert report["denominators"]["eligibleCases"] == 4
    assert report["denominators"]["formalDenominator"] == 4
    assert report["denominators"]["excludedFromDenominator"] == 4
    assert [record["sampleId"] for record in report["excludedFromDenominator"]] == [bad["id"]]
    assert all(case["sampleId"] == good["id"] for case in report["cases"])
    assert len(calls) == 4
    assert report["evidenceLevels"]["L3"]["denominator"] == 4
    assert report["evidenceLevels"]["L4"]["denominator"] == 0


def test_authorized_run_records_per_arm_scores_and_missing_cost_is_unknown(
    tmp_path: Path,
) -> None:
    samples = l3.load_frozen_samples()[0]
    sender, calls = _sender_for(samples, cost_status="missing")
    report = l3.run_evaluation(
        enable_real_model=True,
        allow_real_model_cost=True,
        provider_profile="fake-profile",
        model="fake-model",
        max_calls=39,
        budget_usd=1.0,
        statement="authorized test spend",
        sender=sender,
    )
    assert report["status"] == "COMPLETED"
    assert report["authorization"]["authorized"] is True
    assert len(calls) == 32
    assert report["denominators"]["formalDenominator"] == 32
    assert report["denominators"]["completedCases"] == 32
    assert report["denominators"]["failedCases"] == 0
    assert report["denominators"]["excludedFromDenominator"] == 0
    expected_models = {f"fake-{sample['id']}-v1" for sample in samples}
    assert set(report["byArm"]) == set(l3.ARM_IDS)
    for arm_id, models in report["byArm"].items():
        assert set(models) == expected_models
        for model_id, arm in models.items():
            assert arm["arm"] == arm_id
            assert arm["model"] == model_id
            assert arm["formalCases"] == 1
            assert arm["completed"] == 1
            for criterion in l3.CRITERIA:
                assert arm["criteria"][criterion] == {"PASS": 1, "FAIL": 0}
            assert arm["providerCostStatus"] == "UNKNOWN"
            key = f"{arm_id}|{model_id}"
            assert report["criteria"][key]["arm"] == arm_id
            assert report["criteria"][key]["model"] == model_id
            assert report["criteria"][key]["criteria"]["capabilitySelection"] == {
                "PASS": 1,
                "FAIL": 0,
                "NOT RUN": 0,
            }
    assert report["provider"]["providerCostStatus"] == "UNKNOWN"
    assert report["budget"]["costStatus"] == "UNKNOWN"
    assert report["budget"]["costSpentUsd"] is None
    assert report["budget"]["withinBudget"] is None
    assert report["denominators"]["unknown"] == 32
    assert report["evidenceLevels"]["L3"]["denominator"] == 32
    assert report["evidenceLevels"]["L4"]["denominator"] == 0
    assert report["evidenceLevels"]["L4"]["inL3Denominator"] is False
    assert report["evidenceLevels"]["L4"]["status"] == "NOT RUN"
    assert report["failureCounts"] == {}
    markdown = l3.render_markdown(report)
    assert "L4" in markdown and "不等于 L4 学习收益" in markdown
    output = tmp_path / "report.json"
    output.write_text(json.dumps(report, ensure_ascii=False), encoding="utf-8")
    assert json.loads(output.read_text(encoding="utf-8"))["status"] == "COMPLETED"


def test_known_provider_cost_is_reported_known_and_mixed_model_is_recorded() -> None:
    samples = l3.load_frozen_samples()[0]
    sender, calls = _sender_for(samples, cost_status="known")
    report = l3.run_evaluation(
        enable_real_model=True,
        allow_real_model_cost=True,
        provider_profile="fake-profile",
        model="fake-model",
        max_calls=39,
        budget_usd=1.0,
        statement="authorized test spend",
        sender=sender,
    )
    assert report["status"] == "COMPLETED"
    assert len(calls) == 32
    assert report["provider"]["providerCostStatus"] == "KNOWN"
    assert report["provider"]["modelConsistent"] is False
    assert report["budget"]["costStatus"] == "KNOWN"
    assert report["budget"]["costSpentUsd"] == pytest.approx(0.032)
    assert report["budget"]["withinBudget"] is True
    assert report["denominators"]["unknown"] == 0


def test_model_failures_are_categorized_by_reason_not_hidden_in_success_rate() -> None:
    samples = l3.load_frozen_samples()[0]
    by_id = {sample["id"]: sample for sample in samples}

    def sender(request: dict[str, Any]) -> dict[str, Any]:
        sample = by_id[request["sampleId"]]
        reply = json.loads(_valid_reply(sample)["reply"])
        reply["capabilityId"] = "made.up.capability"
        reply["steps"] = []
        return {
            "reply": json.dumps(reply, ensure_ascii=False),
            "responseModel": "fake-v1",
            "usage": {"calls": 1, "inputTokens": 10, "outputTokens": 5},
            "latencyMs": 1.0,
        }

    report = l3.run_evaluation(
        enable_real_model=True,
        allow_real_model_cost=True,
        provider_profile="fake-profile",
        model="fake-model",
        max_calls=39,
        budget_usd=1.0,
        statement="authorized test spend",
        sender=sender,
    )
    assert report["status"] == "PARTIAL"
    assert report["denominators"]["failedCases"] == 32
    assert report["failureCounts"]["unregistered_capability"] == 32
    assert report["failureCounts"]["contract_invalid"] == 32
    assert report["failureCounts"]["fallback_incomplete"] == 32
    assert report["failureCounts"]["renderer_failed"] == 32
    assert report["failureCounts"]["trace_incomplete"] == 32
    for case in report["cases"]:
        assert case["status"] == "failed"
        assert "unregistered_capability" in case["failureTypes"]
        assert case["scores"]["capabilitySelection"]["registered"] is False


def test_invalid_json_reply_fails_case_and_keeps_cost_unknown() -> None:
    samples = l3.load_frozen_samples()[0]

    def sender(request: dict[str, Any]) -> dict[str, Any]:
        return {
            "reply": "```json\n{}\n```",
            "responseModel": "fake-v1",
            "usage": {"calls": 1, "inputTokens": 10, "outputTokens": 5},
            "latencyMs": 1.0,
        }

    report = l3.run_evaluation(
        enable_real_model=True,
        allow_real_model_cost=True,
        provider_profile="fake-profile",
        model="fake-model",
        max_calls=39,
        budget_usd=1.0,
        statement="authorized test spend",
        sender=sender,
    )
    assert report["status"] == "PARTIAL"
    assert report["provider"]["providerCostStatus"] == "UNKNOWN"
    assert report["failureCounts"].get("invalid_reply_json", 0) >= 32
    assert set(report["failureCounts"]).issubset(l3.FAILURE_CATEGORIES)
    assert report["denominators"]["formalDenominator"] == 32


def test_nonfinite_or_nonpositive_budget_is_rejected_before_sender() -> None:
    samples = l3.load_frozen_samples()[0]
    valid = {
        "enable_real_model": True,
        "allow_real_model_cost": True,
        "provider_profile": "profile",
        "model": "model",
        "max_calls": 39,
        "budget_usd": 1.0,
        "statement": "user approved",
        "sender": lambda request: {},
    }
    for bad_budget in (float("nan"), float("inf"), float("-inf"), 0, -1.0):
        problems = l3.authorization_problems(**{**valid, "budget_usd": bad_budget})
        assert any("budget_usd" in problem for problem in problems)
        sender, calls = _sender_for(samples)
        report = l3.run_evaluation(
            enable_real_model=True,
            allow_real_model_cost=True,
            provider_profile="fake-profile",
            model="fake-model",
            max_calls=39,
            budget_usd=bad_budget,
            statement="authorized test spend",
            sender=sender,
        )
        assert report["status"] == "NOT RUN"
        assert calls == []
        assert report["budget"]["budgetUsd"] is None
        assert report["denominators"]["formalDenominator"] == 0
        json.dumps(report, allow_nan=False)


def test_all_sender_errors_keep_provider_cost_unknown_not_success() -> None:
    samples = l3.load_frozen_samples()[0]
    calls: list[dict[str, Any]] = []

    def sender(request: dict[str, Any]) -> dict[str, Any]:
        calls.append(request)
        raise RuntimeError("provider unavailable")

    report = l3.run_evaluation(
        enable_real_model=True,
        allow_real_model_cost=True,
        provider_profile="fake-profile",
        model="fake-model",
        max_calls=39,
        budget_usd=1.0,
        statement="authorized test spend",
        sender=sender,
    )
    assert calls
    assert report["status"] != "COMPLETED"
    assert report["provider"]["providerCostStatus"] == "UNKNOWN"
    assert report["budget"]["costStatus"] == "UNKNOWN"
    assert report["budget"]["costSpentUsd"] is None
    assert report["budget"]["withinBudget"] is None
    assert report["budget"]["unaccountedCalls"] == len(calls)
    assert report["denominators"]["unknown"] == 32
    assert report["failureCounts"] == {"sender_error": 32}
    assert set(report["failureCounts"]).issubset(l3.FAILURE_CATEGORIES)
    assert all("RuntimeError" in case["failureDetail"] for case in report["cases"])
    json.dumps(report, allow_nan=False)


def test_all_invalid_sender_results_keep_provider_cost_unknown() -> None:
    calls: list[dict[str, Any]] = []

    def sender(request: dict[str, Any]) -> dict[str, Any]:
        calls.append(request)
        return {"reply": "{}", "responseModel": "fake-v1"}

    report = l3.run_evaluation(
        enable_real_model=True,
        allow_real_model_cost=True,
        provider_profile="fake-profile",
        model="fake-model",
        max_calls=39,
        budget_usd=1.0,
        statement="authorized test spend",
        sender=sender,
    )
    assert calls
    assert report["status"] != "COMPLETED"
    assert report["provider"]["providerCostStatus"] == "UNKNOWN"
    assert report["budget"]["costStatus"] == "UNKNOWN"
    assert report["budget"]["costSpentUsd"] is None
    assert report["failureCounts"] == {"invalid_sender_result": 32}
    assert set(report["failureCounts"]).issubset(l3.FAILURE_CATEGORIES)
    json.dumps(report, allow_nan=False)


def test_mixed_response_models_are_not_merged_in_arm_or_criteria_aggregation() -> None:
    samples = l3.load_frozen_samples()[0]
    by_id = {sample["id"]: sample for sample in samples}
    half = len(samples) // 2
    model_a_ids = {sample["id"] for sample in samples[:half]}

    def sender(request: dict[str, Any]) -> dict[str, Any]:
        sample = by_id[request["sampleId"]]
        model_name = "model-a" if sample["id"] in model_a_ids else "model-b"
        result = _valid_reply(sample, model=model_name)
        if model_name == "model-b":
            reply = json.loads(result["reply"])
            reply["capabilityId"] = "made.up.capability"
            result["reply"] = json.dumps(reply, ensure_ascii=False)
        return result

    report = l3.run_evaluation(
        enable_real_model=True,
        allow_real_model_cost=True,
        provider_profile="fake-profile",
        model="fake-model",
        max_calls=39,
        budget_usd=1.0,
        statement="authorized test spend",
        sender=sender,
    )
    assert report["status"] == "PARTIAL"
    assert report["provider"]["modelConsistent"] is False
    for arm_id, models in report["byArm"].items():
        assert set(models) == {"model-a", "model-b"}
        assert models["model-a"]["formalCases"] == 4
        assert models["model-a"]["completed"] == 4
        assert models["model-a"]["failed"] == 0
        assert models["model-b"]["formalCases"] == 4
        assert models["model-b"]["completed"] == 0
        assert models["model-b"]["failed"] == 4
        assert report["criteria"][f"{arm_id}|model-a"]["criteria"]["capabilitySelection"] == {
            "PASS": 4,
            "FAIL": 0,
            "NOT RUN": 0,
        }
        assert report["criteria"][f"{arm_id}|model-b"]["criteria"]["capabilitySelection"] == {
            "PASS": 0,
            "FAIL": 4,
            "NOT RUN": 0,
        }


def test_malformed_harness_flag_is_recorded_and_excluded_from_denominator() -> None:
    samples = l3.load_frozen_samples()[0]
    sender, calls = _sender_for(samples)
    report = l3.run_evaluation(
        enable_real_model=True,
        allow_real_model_cost=True,
        provider_profile="fake-profile",
        model="fake-model",
        max_calls=39,
        budget_usd=1.0,
        statement="authorized test spend",
        sender=sender,
        harness_problems=["malformed harness fixture"],
    )
    assert report["status"] == "NOT RUN"
    assert calls == []
    assert any(
        failure["kind"] == "malformed_harness"
        for failure in report["harnessFailures"]
    )
    harness_records = [
        record
        for record in report["excludedFromDenominator"]
        if record["scope"] == "harness"
    ]
    assert len(harness_records) == 1
    assert "malformed harness fixture" in harness_records[0]["detail"]
    assert len(harness_records[0]["caseIds"]) == 32
    assert report["denominators"]["formalDenominator"] == 0
    assert report["denominators"]["notRun"] == 32
    assert report["denominators"]["excludedFromDenominator"] == 32


def test_failure_categories_are_closed_and_keep_original_exception_detail() -> None:
    samples = l3.load_frozen_samples()[0]
    calls: list[dict[str, Any]] = []

    def sender(request: dict[str, Any]) -> dict[str, Any]:
        calls.append(request)
        raise KeyError("provider unavailable")

    report = l3.run_evaluation(
        enable_real_model=True,
        allow_real_model_cost=True,
        provider_profile="fake-profile",
        model="fake-model",
        max_calls=39,
        budget_usd=1.0,
        statement="authorized test spend",
        sender=sender,
    )
    assert calls
    assert report["failureCounts"] == {"sender_error": 32}
    assert set(report["failureCounts"]).issubset(l3.FAILURE_CATEGORIES)
    assert all(case["failureType"] == "sender_error" for case in report["cases"])
    assert all("KeyError" in case["failureDetail"] for case in report["cases"])
    assert all(
        failure["failureType"] == "sender_error"
        and "KeyError" in failure["failureDetail"]
        for failure in report["failures"]
    )


def test_invalid_json_exception_name_is_detail_not_failure_category() -> None:
    samples = l3.load_frozen_samples()[0]
    by_id = {sample["id"]: sample for sample in samples}

    def sender(request: dict[str, Any]) -> dict[str, Any]:
        sample = by_id[request["sampleId"]]
        result = _valid_reply(sample)
        result["reply"] = "not-json"
        return result

    report = l3.run_evaluation(
        enable_real_model=True,
        allow_real_model_cost=True,
        provider_profile="fake-profile",
        model="fake-model",
        max_calls=39,
        budget_usd=1.0,
        statement="authorized test spend",
        sender=sender,
    )
    assert report["status"] == "PARTIAL"
    assert report["failureCounts"].get("invalid_reply_json", 0) >= 32
    assert set(report["failureCounts"]).issubset(l3.FAILURE_CATEGORIES)
    assert all(case["failureType"] == "invalid_reply_json" for case in report["cases"])
    assert all("JSONDecodeError" in case["failureDetail"] for case in report["cases"])
