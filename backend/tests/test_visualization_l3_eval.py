"""L3 real-model visualization evaluation plan and authorization gates (#1068)."""
from __future__ import annotations

import json
from pathlib import Path

from evals import visualization_l3_eval as viz_eval

VALID_REPLY = json.dumps(
    {
        "title": "测试讲解",
        "summaryMarkdown": "## 测试\n\n文字讲解。",
        "textAlternative": "关键概念说明。",
        "complexity": "static_card",
        "steps": [{"label": "要点", "text": "关键概念说明。", "page": None}],
        "visualization": {
            "needed": False,
            "type": "none",
            "medium": "none",
            "genre": "纯定义",
            "rationale": "纯文字足够。",
            "learningIntent": "理解概念。",
        },
    },
    ensure_ascii=False,
)


def test_plan_has_40_calls_with_48_ceiling_and_budget_placeholder() -> None:
    plan = viz_eval.build_plan()
    assert plan["status"] == "NOT RUN"
    assert plan["sampleSet"]["sampleCount"] == 20
    assert len(plan["arms"]) == 2
    assert [arm["id"] for arm in plan["arms"]] == [
        "free_inline_svg",
        "constrained_template",
    ]
    assert plan["plannedCalls"] == 40
    assert plan["maxCalls"] == 48
    assert plan["retryReserve"] == {"ratio": 0.2, "calls": 8}
    assert plan["fullPlan"]["plannedCalls"] == 60
    assert plan["fullPlan"]["maxCalls"] == 72
    assert plan["budget"]["budgetUsd"] is None
    assert plan["budget"]["estimatedInputTokens"] == 72000
    assert plan["budget"]["estimatedOutputTokens"] == 12000
    levels = plan["evidenceLevels"]
    assert levels["L3"]["denominator"] == 40
    assert levels["L3"]["status"] == "NOT RUN"
    assert levels["L4"]["status"] == "NOT RUN"
    assert "L4" in plan["boundary"]


def test_missing_authorization_exits_before_sender_and_prints_not_run(
    tmp_path: Path, capsys
) -> None:
    calls: list[dict] = []

    def sender(request: dict) -> dict:
        calls.append(request)
        raise AssertionError("sender must not be called without authorization")

    report = viz_eval.run_evaluation(sender=sender)
    assert report["status"] == "NOT RUN"
    assert report["failClosed"] is True
    assert report["modelInvocation"]["callsMade"] == 0
    assert report["denominators"]["notRun"] == 40
    assert report["denominators"]["error"] == 0
    assert report["evidenceLevels"]["L3"]["status"] == "NOT RUN"
    assert report["evidenceLevels"]["L4"]["status"] == "NOT RUN"
    assert calls == []

    exit_code = viz_eval.main(["--run", "--out-dir", str(tmp_path)])
    assert exit_code == 2
    captured = capsys.readouterr()
    assert "NOT RUN" in captured.out
    assert (tmp_path / "report.json").is_file()
    assert (tmp_path / "report.md").is_file()


def test_plan_cli_emits_machine_readable_json(tmp_path: Path, capsys) -> None:
    assert viz_eval.main(["--plan", "--out-dir", str(tmp_path)]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["plannedCalls"] == 40
    assert payload["maxCalls"] == 48
    assert json.loads((tmp_path / "plan.json").read_text(encoding="utf-8")) == payload


def test_authorization_validation_covers_budget_cap_model_sender() -> None:
    valid = {
        "enable_real_model": True,
        "allow_real_model_cost": True,
        "provider_profile": "profile",
        "model": "model",
        "max_calls": 40,
        "budget_usd": 1.0,
        "statement": "user approved",
        "sender": lambda request: {},
    }
    assert viz_eval.authorization_problems(**valid) == []
    assert viz_eval.authorization_problems(**{**valid, "max_calls": 48}) == []
    assert "planned calls 40 exceed max_calls=39" in viz_eval.authorization_problems(
        **{**valid, "max_calls": 39}
    )
    assert "exceeds retry ceiling 48" in " ".join(
        viz_eval.authorization_problems(**{**valid, "max_calls": 49})
    )
    assert viz_eval.authorization_problems(**{**valid, "budget_usd": 0})
    assert viz_eval.authorization_problems(**{**valid, "provider_profile": ""})
    assert viz_eval.authorization_problems(**{**valid, "model": ""})
    assert viz_eval.authorization_problems(**{**valid, "statement": " "})
    assert viz_eval.authorization_problems(**{**valid, "enable_real_model": False})
    assert viz_eval.authorization_problems(**{**valid, "allow_real_model_cost": False})
    assert viz_eval.authorization_problems(**{**valid, "sender": None})


def test_authorized_run_uses_only_sender_and_reports_budget_and_layers(
    tmp_path: Path,
) -> None:
    calls: list[dict] = []

    def sender(request: dict) -> dict:
        calls.append(request)
        return {
            "reply": VALID_REPLY,
            "responseModel": "fake-model-v1",
            "usage": {"calls": 1, "inputTokens": 100, "outputTokens": 50},
            "latencyMs": 2.5,
            "costUsd": 0.001,
        }

    report = viz_eval.run_evaluation(
        enable_real_model=True,
        allow_real_model_cost=True,
        provider_profile="fake-profile",
        model="fake-model",
        max_calls=48,
        budget_usd=1.0,
        statement="user approved this spend",
        sender=sender,
    )
    assert report["status"] == "COMPLETED"
    assert report["authorization"]["authorized"] is True
    assert report["budget"]["budgetStatus"] == "AUTHORIZED"
    assert len(calls) == 40
    assert report["modelInvocation"]["callsMade"] == 40
    assert report["modelInvocation"]["retries"] == 0
    assert report["budget"]["costSpentUsd"] == 0.04
    assert report["budget"]["withinBudget"] is True
    assert report["provider"]["requestedModel"] == "fake-model"
    assert report["provider"]["responseModels"] == ["fake-model-v1"]
    assert report["denominators"]["completedCalls"] == 40
    assert report["denominators"]["error"] == 0
    assert report["denominators"]["notRun"] == 0
    assert report["evidenceLevels"]["L1"]["status"] == "PASS"
    assert report["evidenceLevels"]["L2"]["status"] == "PASS"
    assert report["evidenceLevels"]["L3"]["status"] == "COMPLETED"
    assert report["evidenceLevels"]["L3"]["denominator"] == 40
    assert report["evidenceLevels"]["L4"]["status"] == "NOT RUN"
    markdown = viz_eval.render_markdown(report)
    assert "L4" in markdown
    assert "不等于 L4 学习收益" in markdown
    output = tmp_path / "report.json"
    output.write_text(json.dumps(report, ensure_ascii=False), encoding="utf-8")
    assert json.loads(output.read_text(encoding="utf-8"))["status"] == "COMPLETED"


def test_budget_exceeded_fails_closed_without_retry_or_extra_calls() -> None:
    calls: list[dict] = []

    def sender(request: dict) -> dict:
        calls.append(request)
        return {
            "reply": VALID_REPLY,
            "responseModel": "fake-model-v1",
            "usage": {"calls": 1, "inputTokens": 100, "outputTokens": 50},
            "latencyMs": 2.5,
            "costUsd": 2.0,
        }

    report = viz_eval.run_evaluation(
        enable_real_model=True,
        allow_real_model_cost=True,
        provider_profile="fake-profile",
        model="fake-model",
        max_calls=48,
        budget_usd=1.0,
        statement="user approved this spend",
        sender=sender,
    )
    assert report["status"] == "PARTIAL"
    assert report["failClosed"] is True
    assert "budget_usd=1.0 exceeded" in " ".join(report["failClosedReasons"])
    assert len(calls) == 1
    assert report["modelInvocation"]["callsMade"] == 1
    assert report["modelInvocation"]["retries"] == 0
    assert report["denominators"]["notRun"] == 39
    assert report["denominators"]["error"] == 1
    assert report["budget"]["withinBudget"] is False


def test_retry_reserve_is_capped_by_max_calls() -> None:
    calls: list[dict] = []

    def sender(request: dict) -> dict:
        calls.append(request)
        return {
            "reply": "not json",
            "responseModel": "fake-model-v1",
            "usage": {"calls": 1, "inputTokens": 100, "outputTokens": 50},
            "latencyMs": 2.5,
            "costUsd": 0.001,
        }

    report = viz_eval.run_evaluation(
        enable_real_model=True,
        allow_real_model_cost=True,
        provider_profile="fake-profile",
        model="fake-model",
        max_calls=42,
        budget_usd=1.0,
        statement="user approved this spend",
        sender=sender,
    )
    assert len(calls) == 42
    assert report["modelInvocation"]["callsMade"] == 42
    assert report["modelInvocation"]["retries"] == 2
    assert report["denominators"]["error"] == 40
    assert report["denominators"]["completedCalls"] == 0
    assert report["status"] == "PARTIAL"


def test_missing_cost_from_sender_fails_closed() -> None:
    def sender(request: dict) -> dict:
        return {
            "reply": VALID_REPLY,
            "responseModel": "fake-model-v1",
            "usage": {"calls": 1, "inputTokens": 100, "outputTokens": 50},
            "latencyMs": 2.5,
        }

    report = viz_eval.run_evaluation(
        enable_real_model=True,
        allow_real_model_cost=True,
        provider_profile="fake-profile",
        model="fake-model",
        max_calls=40,
        budget_usd=1.0,
        statement="user approved this spend",
        sender=sender,
    )
    assert report["status"] == "PARTIAL"
    assert report["denominators"]["error"] == 40
    assert {failure["failureType"] for failure in report["failures"]} == {
        "missing_or_invalid_costUsd"
    }


def test_sender_loader_fails_closed_without_credentials(monkeypatch) -> None:
    monkeypatch.delenv(viz_eval.MAGPIE_KEY_ENV, raising=False)
    sender, error = viz_eval.load_sender("magpie")
    assert sender is None
    assert "missing credential env" in str(error)
    sender, error = viz_eval.load_sender("bad-spec")
    assert sender is None
    assert "unsupported" in str(error)
    sender, error = viz_eval.load_sender("")
    assert sender is None
    assert error

def test_budget_is_checked_before_parse_failure_returns() -> None:
    calls: list[dict] = []

    def sender(request: dict) -> dict:
        calls.append(request)
        return {
            "reply": "not json",
            "responseModel": "fake-model-v1",
            "usage": {"calls": 1, "inputTokens": 100, "outputTokens": 50},
            "latencyMs": 2.5,
            "costUsd": 2.0,
        }

    report = viz_eval.run_evaluation(
        enable_real_model=True,
        allow_real_model_cost=True,
        provider_profile="fake-profile",
        model="fake-model",
        max_calls=48,
        budget_usd=1.0,
        statement="user approved this spend",
        sender=sender,
    )
    assert len(calls) == 1
    assert report["modelInvocation"]["callsMade"] == 1
    assert report["modelInvocation"]["retries"] == 0
    assert report["status"] == "PARTIAL"
    assert report["failClosed"] is True
    assert any("budget_usd=1.0 exceeded" in reason for reason in report["failClosedReasons"])
    assert report["denominators"]["error"] == 1
    assert report["denominators"]["notRun"] == 39

