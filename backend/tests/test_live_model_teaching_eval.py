"""Pure-local regression tests for the controlled live-model evaluation (#1031)."""

from __future__ import annotations

import json
import shutil
import subprocess
from collections.abc import Callable
from pathlib import Path

import pytest

from evals import live_model_teaching_eval as live

ROOT = Path(__file__).resolve().parents[2]
ENTRY = ROOT / "scripts" / "ci" / "live-model-teaching-eval.py"
WORKFLOW = ROOT / ".github" / "workflows" / "live-model-teaching-eval.yml"
EVALS_README = ROOT / "backend" / "evals" / "README.md"
TEST_GATE = ROOT / "docs" / "TEST_GATE.md"
PLANNER = ROOT / "scripts" / "plan-verification.py"
HIDDEN_DATA = (
    ROOT / "backend" / "evals" / "teaching_behavior_eval_hidden_holdout.json"
).resolve()


def _good_sender(
    calls: list[dict], *, reply: str = "先说说你的判断依据，我们再核对。"
) -> Callable[[dict], dict]:
    def sender(request: dict) -> dict:
        calls.append(dict(request))
        return {
            "reply": reply,
            "responseModel": "group/test-model-v1",
            "usage": {
                "calls": 1,
                "inputTokens": 120,
                "outputTokens": 30,
            },
            "latencyMs": 42.5,
            "costUsd": 0.01,
        }

    return sender


def test_dry_run_report_has_required_contract_fields_and_zero_calls() -> None:
    report, assembled, cases = live.build_plan()

    assert report["schema"] == "live-model-teaching-eval/v1"
    assert report["issue"] == 1031
    assert report["mode"] == "dry-run"
    assert report["status"] == "DRY RUN"
    assert report["modelInvocation"]["status"] == "NOT RUN"
    assert report["modelInvocation"]["callsMade"] == 0
    assert report["modelInvocation"]["retries"] == 0
    assert report["budget"]["providerCallsAuthorized"] == 0
    assert report["budget"]["providerCallsMade"] == 0
    assert report["budget"]["providerCallsPlanned"] == len(cases) * len(live.ARM_IDS)
    assert report["provider"]["profile"] is None
    assert report["provider"]["requestedModel"] is None
    assert report["provider"]["responseModels"] == []
    assert report["sampleSet"]["id"] == "teaching-behavior-dev"
    assert report["sampleSet"]["count"] == 6
    assert len(report["sampleSet"]["contentSha256"]) == 64
    assert report["runHead"]["resolved"] is True
    assert report["runHead"]["head"] == live._git_rev("HEAD^{commit}")
    assert report["runHead"]["tree"] == live._git_rev("HEAD^{tree}")
    assert report["inputs"]["caseCount"] == 6
    assert len(report["inputs"]["cases"]) == 6
    assert len(report["inputs"]["overallSha256"]) == 64
    for row in report["inputs"]["cases"]:
        assert set(row["arms"]) == {"legacy", "adaptive"}
        assert row["arms"]["legacy"]["inputSha256"]
        assert row["arms"]["adaptive"]["inputSha256"]
        assert "request" not in json.dumps(row)
    assert report["blinding"]["unblindingIncluded"] is False
    assert report["blinding"]["sealedMappingReadByScorer"] is False
    assert "mapping" not in report["blinding"]
    assert len(report["blinding"]["assignmentDigest"]) == 64
    assert report["denominators"]["plannedCalls"] == report["budget"]["providerCallsPlanned"]
    assert report["denominators"]["notRun"] == report["denominators"]["plannedCalls"]
    assert report["denominators"]["completedCalls"] == 0
    assert report["evidenceLevels"]["L3"]["status"] == "NOT RUN"
    assert report["evidenceLevels"]["L4"]["status"] == "NOT RUN"
    assert len(assembled) == len(cases) == 6
    assert all(case["status"] == "NOT RUN" for case in report["cases"])
    assert all(case["callsMade"] == 0 for case in report["cases"])


def test_dry_run_never_opens_hidden_holdout(monkeypatch) -> None:
    original_open = Path.open

    def guarded_open(self, *args, **kwargs):
        if self.resolve() == HIDDEN_DATA:
            raise AssertionError("live eval dry-run opened hidden holdout")
        return original_open(self, *args, **kwargs)

    monkeypatch.setattr(Path, "open", guarded_open)
    report, _assembled, _cases = live.build_plan()
    assert report["status"] == "DRY RUN"
    assert report["sampleSet"]["split"] == "dev"


@pytest.mark.parametrize(
    "overrides",
    [
        {"enable_real_model": False},
        {"allow_real_model_cost": False},
        {"provider_profile": ""},
        {"model": ""},
        {"max_calls": 0},
        {"budget_usd": 0},
        {"max_calls": 3},
        {"statement": ""},
        {"sender": None},
    ],
)
def test_unauthorized_or_over_limit_run_fails_closed_without_sender_call(overrides) -> None:
    called: list[dict] = []
    params = {
        "enable_real_model": True,
        "allow_real_model_cost": True,
        "provider_profile": "magpie",
        "model": "auto/test-model",
        "max_calls": 100,
        "budget_usd": 5.0,
        "statement": "user approved a fixed budget for #1031 local dry-run test",
        "sender": _good_sender(called),
    }
    params.update(overrides)
    report = live.run_evaluation(**params)

    assert report["mode"] == "run"
    assert report["status"] == "NOT RUN"
    assert report["failClosed"] is True
    assert report["modelInvocation"]["status"] == "NOT RUN"
    assert report["modelInvocation"]["callsMade"] == 0
    assert report["budget"]["providerCallsMade"] == 0
    assert called == []
    assert report["denominators"]["notRun"] == report["denominators"]["plannedCalls"]
    assert report["denominators"]["completedCalls"] == 0
    assert report["failures"]
    assert all(case["status"] == "NOT RUN" for case in report["cases"])


def test_completed_run_records_provider_model_tokens_latency_blind_scoring_and_budget() -> None:
    calls: list[dict] = []
    report = live.run_evaluation(
        enable_real_model=True,
        allow_real_model_cost=True,
        provider_profile="magpie",
        model="auto/test-model",
        max_calls=12,
        budget_usd=5.0,
        statement="user approved a fixed budget for #1031 regression test",
        sender=_good_sender(calls),
    )

    assert report["status"] == "COMPLETED"
    assert report["modelInvocation"]["status"] == "COMPLETED"
    assert report["modelInvocation"]["retries"] == 0
    assert report["modelInvocation"]["callsMade"] == 12
    assert report["budget"]["providerCallsMade"] == 12
    assert report["budget"]["inputTokens"] == 12 * 120
    assert report["budget"]["outputTokens"] == 12 * 30
    assert report["budget"]["estimatedSpendUsd"] == pytest.approx(0.12)
    assert report["budget"]["withinBudget"] is True
    assert report["budget"]["autoRetry"] is False
    assert report["provider"]["profile"] == "magpie"
    assert report["provider"]["requestedModel"] == "auto/test-model"
    assert report["provider"]["modelVersion"] == "group/test-model-v1"
    assert report["provider"]["responseModels"] == ["group/test-model-v1"]
    assert len(calls) == 12
    for request in calls:
        assert request["blindId"].startswith("blind-")
        assert request["providerProfile"] == "magpie"
        assert request["model"] == "auto/test-model"
        assert "systemPrompt" in request and "userPrompt" in request
    assert report["scoring"]["status"] == "SCORED"
    assert report["scoring"]["recordsScored"] == 12
    assert report["scoring"]["blindInput"]["groupFieldsRejected"] is True
    assert report["scoring"]["blindInput"]["sealedMappingRead"] is False
    assert report["scoring"]["dimensionDenominator"] > 0
    for scored in report["scoring"]["cases"]:
        assert set(scored) == {
            "caseId",
            "blindId",
            "source",
            "status",
            "dimensions",
            "failureCategories",
            "requiresExternalReview",
        }
        assert scored["source"] == "real_model"
        assert scored["blindId"].startswith("blind-")
    assert report["denominators"]["completedCalls"] == 12
    assert report["denominators"]["missing"] == 0
    assert report["denominators"]["notRun"] == 0
    assert report["evidenceLevels"]["L3"]["status"] == "REPORTED"
    assert report["evidenceLevels"]["L4"]["status"] == "NOT RUN"
    serialized = json.dumps(report, ensure_ascii=False)
    assert '"mapping"' not in serialized
    assert '"armId"' not in serialized
    assert report["blinding"]["unblindingIncluded"] is False


def test_invalid_model_output_fails_closed_without_retry_and_marks_remaining_not_run() -> None:
    calls: list[dict] = []

    def invalid_sender(request: dict) -> dict:
        calls.append(dict(request))
        return {
            "reply": "",
            "responseModel": "",
            "usage": {"calls": 1, "inputTokens": 10, "outputTokens": 0},
            "latencyMs": 12.0,
        }

    report = live.run_evaluation(
        enable_real_model=True,
        allow_real_model_cost=True,
        provider_profile="magpie",
        model="auto/test-model",
        max_calls=12,
        budget_usd=5.0,
        statement="user approved a fixed budget for #1031 invalid-output test",
        sender=invalid_sender,
    )

    assert len(calls) == 1
    assert report["status"] == "FAIL CLOSED"
    assert report["failClosed"] is True
    assert report["modelInvocation"]["status"] == "FAIL CLOSED"
    assert report["modelInvocation"]["retries"] == 0
    assert report["modelInvocation"]["callsMade"] == 1
    assert report["budget"]["providerCallsMade"] == 1
    assert report["denominators"]["completedCalls"] == 0
    assert report["denominators"]["notRun"] == 11
    assert report["denominators"]["missing"] > 0
    assert any(
        failure["failureType"] == "missing_or_invalid_reply"
        for failure in report["failures"]
    )
    first_runs = list(report["cases"][0]["runs"].values())
    assert sorted(run["status"] for run in first_runs) == ["INVALID", "NOT RUN"]


def test_budget_overrun_aborts_without_retries_and_records_missing_denominator() -> None:
    calls: list[dict] = []

    def expensive_sender(request: dict) -> dict:
        calls.append(dict(request))
        return {
            "reply": "先说明你的判断依据。",
            "responseModel": "group/test-model-v1",
            "usage": {"calls": 1, "inputTokens": 100, "outputTokens": 20},
            "latencyMs": 20.0,
            "costUsd": 2.0,
        }

    report = live.run_evaluation(
        enable_real_model=True,
        allow_real_model_cost=True,
        provider_profile="magpie",
        model="auto/test-model",
        max_calls=12,
        budget_usd=1.0,
        statement="user approved a fixed budget for #1031 budget test",
        sender=expensive_sender,
    )

    assert len(calls) == 1
    assert report["status"] == "FAIL CLOSED"
    assert report["failClosed"] is True
    assert report["modelInvocation"]["retries"] == 0
    assert report["budget"]["withinBudget"] is False
    assert report["denominators"]["notRun"] == 11
    assert report["denominators"]["missing"] > 0
    assert any(
        failure["failureType"] == "budget_exceeded"
        for failure in report["failures"]
    )


def test_missing_cost_fails_closed_and_never_claims_within_budget() -> None:
    calls: list[dict] = []

    def no_cost_sender(request: dict) -> dict:
        calls.append(dict(request))
        return {
            "reply": "先说明你的判断依据。",
            "responseModel": "group/test-model-v1",
            "usage": {"calls": 1, "inputTokens": 100, "outputTokens": 20},
            "latencyMs": 20.0,
        }

    report = live.run_evaluation(
        enable_real_model=True,
        allow_real_model_cost=True,
        provider_profile="magpie",
        model="auto/test-model",
        max_calls=12,
        budget_usd=5.0,
        statement="user approved a fixed budget for #1031 missing cost test",
        sender=no_cost_sender,
    )

    assert len(calls) == 1
    assert report["status"] == "FAIL CLOSED"
    assert report["failClosed"] is True
    assert report["budget"]["withinBudget"] is False
    assert report["budget"]["costComplete"] is False
    assert report["budget"]["providerCallsMade"] == 1
    assert report["denominators"]["completedCalls"] == 1
    assert report["denominators"]["notRun"] == 11
    assert any(
        failure["failureType"] == "budget_cost_missing"
        for failure in report["failures"]
    )


def test_rerun_fingerprint_matches_identical_version_and_rejects_drift() -> None:
    first = live.run_evaluation(
        enable_real_model=True,
        allow_real_model_cost=True,
        provider_profile="magpie",
        model="auto/test-model",
        max_calls=12,
        budget_usd=5.0,
        statement="user approved a fixed budget for #1031 baseline test",
        sender=_good_sender([]),
    )
    second, _assembled2, _cases2 = live.build_plan(
        provider_profile="magpie", model="auto/test-model"
    )
    assert first["evaluationFingerprint"] == second["evaluationFingerprint"]
    report = live.run_evaluation(
        enable_real_model=True,
        allow_real_model_cost=True,
        provider_profile="magpie",
        model="auto/test-model",
        max_calls=12,
        budget_usd=5.0,
        statement="user approved a fixed budget for #1031 rerun test",
        sender=_good_sender([]),
        rerun_of=first,
    )
    assert report["status"] == "COMPLETED"
    assert report["rerunOf"]["evaluationFingerprint"] == first["evaluationFingerprint"]

    drifted, _a, _c = live.build_plan(
        sample_set_id="teaching-behavior-validation",
        provider_profile="magpie",
        model="auto/test-model",
    )
    refused = live.run_evaluation(
        enable_real_model=True,
        allow_real_model_cost=True,
        provider_profile="magpie",
        model="auto/test-model",
        max_calls=12,
        budget_usd=5.0,
        statement="user approved a fixed budget for #1031 drift test",
        sender=_good_sender([]),
        rerun_of=drifted,
    )
    assert refused["status"] == "NOT RUN"
    assert any(
        "fingerprint mismatch" in reason
        for reason in refused["failClosedReasons"]
    )

    other_model_calls: list[dict] = []
    other_model = live.run_evaluation(
        enable_real_model=True,
        allow_real_model_cost=True,
        provider_profile="magpie",
        model="auto/other-model",
        max_calls=12,
        budget_usd=5.0,
        statement="user approved a fixed budget for #1031 model mismatch test",
        sender=_good_sender(other_model_calls),
        rerun_of=first,
    )
    assert other_model["status"] == "NOT RUN"
    assert other_model_calls == []
    assert any(
        "fingerprint mismatch" in reason
        for reason in other_model["failClosedReasons"]
    )


def test_unblinding_map_is_written_separately_and_main_report_stays_blind(tmp_path: Path) -> None:
    calls: list[dict] = []
    report = live.run_evaluation(
        enable_real_model=True,
        allow_real_model_cost=True,
        provider_profile="magpie",
        model="auto/test-model",
        max_calls=12,
        budget_usd=5.0,
        statement="user approved a fixed budget for #1031 unblind test",
        sender=_good_sender(calls),
    )
    unblind = tmp_path / "sealed" / "unblind.json"
    json_path, markdown_path, unblind_path = live.write_report(
        report, tmp_path / "out", unblind_out=unblind
    )
    assert json_path.is_file()
    assert markdown_path.is_file()
    assert unblind_path == unblind
    main_payload = json.loads(json_path.read_text(encoding="utf-8"))
    assert main_payload["blinding"]["unblindingIncluded"] is False
    assert '"mapping"' not in json_path.read_text(encoding="utf-8")
    assert '"armId"' not in json_path.read_text(encoding="utf-8")
    sealed = json.loads(unblind.read_text(encoding="utf-8"))
    assert sealed["schema"] == "live-model-teaching-eval-unblinding/v1"
    assert sealed["assignmentDigest"] == report["blinding"]["assignmentDigest"]
    assert set(sealed["mapping"]) == set(report["sampleSet"]["caseIds"])
    for mapping in sealed["mapping"].values():
        assert set(mapping.values()) == {"blind-1", "blind-2"}
    markdown = markdown_path.read_text(encoding="utf-8")
    assert "受控真实模型教学评测报告（#1031）" in markdown
    assert "L3" in markdown and "L4" in markdown
    assert "evaluationFingerprint" in markdown


def test_cli_dry_run_writes_report_and_run_without_auth_fails_closed(tmp_path: Path) -> None:
    dry = subprocess.run(
        [
            "bash",
            str(ROOT / "scripts" / "backend-python.sh"),
            "../scripts/ci/live-model-teaching-eval.py",
            "--out-dir",
            str(tmp_path / "dry"),
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert dry.returncode == 0, dry.stderr
    assert "mode=dry-run status=DRY RUN callsPlanned=12 callsMade=0" in dry.stdout
    dry_report = json.loads((tmp_path / "dry" / "report.json").read_text(encoding="utf-8"))
    assert dry_report["modelInvocation"]["status"] == "NOT RUN"
    assert not (tmp_path / "dry" / "unblind.json").exists()

    refused = subprocess.run(
        [
            "bash",
            str(ROOT / "scripts" / "backend-python.sh"),
            "../scripts/ci/live-model-teaching-eval.py",
            "--run",
            "--out-dir",
            str(tmp_path / "refused"),
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert refused.returncode == 2, refused.stderr
    refused_report = json.loads(
        (tmp_path / "refused" / "report.json").read_text(encoding="utf-8")
    )
    assert refused_report["status"] == "NOT RUN"
    assert refused_report["failClosed"] is True
    assert refused_report["modelInvocation"]["callsMade"] == 0
    assert refused_report["authorization"]["authorized"] is False


def test_cli_relative_out_dir_resolves_from_repo_root() -> None:
    relative = Path("backend/evals/out/live-model-teaching-eval-relative-test")
    target = ROOT / relative
    wrong = ROOT / "backend" / relative
    shutil.rmtree(target, ignore_errors=True)
    shutil.rmtree(wrong, ignore_errors=True)
    try:
        result = subprocess.run(
            [
                "bash",
                str(ROOT / "scripts" / "backend-python.sh"),
                "../scripts/ci/live-model-teaching-eval.py",
                "--out-dir",
                str(relative),
            ],
            cwd=ROOT / "backend",
            capture_output=True,
            text=True,
            timeout=120,
        )
        assert result.returncode == 0, result.stderr
        assert (target / "report.json").is_file()
        assert (target / "report.md").is_file()
        assert not wrong.exists()
    finally:
        shutil.rmtree(target, ignore_errors=True)


def test_run_head_requires_full_commit_sha() -> None:
    unresolved = live.resolve_run_head("main")
    assert unresolved["resolved"] is False
    assert "40-character" in unresolved["error"]


def test_workflow_passes_inputs_only_through_env_and_pins_checkout() -> None:
    text = WORKFLOW.read_text(encoding="utf-8")
    lines = text.splitlines()
    run_blocks: list[str] = []
    index = 0
    while index < len(lines):
        line = lines[index]
        if line.strip() == "run: |":
            base_indent = len(line) - len(line.lstrip())
            index += 1
            block: list[str] = []
            while index < len(lines):
                next_line = lines[index]
                if (
                    next_line.strip()
                    and len(next_line) - len(next_line.lstrip()) <= base_indent
                ):
                    break
                block.append(next_line)
                index += 1
            run_blocks.append("\n".join(block))
            continue
        index += 1
    assert run_blocks
    for block in run_blocks:
        assert "${{ inputs." not in block
        assert "${{ secrets." not in block
    checkout = text.split("- uses: actions/checkout@v4", 1)[1].split(
        "- name:", 1
    )[0]
    assert "inputs.run_head" not in checkout
    assert "fetch-depth: 0" in checkout


def test_workflow_is_manual_or_scheduled_default_closed_and_report_only() -> None:
    text = WORKFLOW.read_text(encoding="utf-8")
    assert "workflow_dispatch:" in text
    assert "schedule:" in text
    assert "pull_request:" not in text
    for phrase in (
        "enable_real_model",
        "default: false",
        "max_calls",
        "budget_usd",
        "provider_profile",
        "model",
        "sample_set",
        "run_head",
        "authorization_statement",
        "live-model-teaching-eval-report",
        "upload-artifact@v4",
        "if: always()",
        "--enable-real-model",
        "--allow-real-model-cost",
        "--sender magpie",
    ):
        assert phrase in text, phrase
    assert "inputs.enable_real_model == true" in text
    assert "MAGPIE_JUDGE_KEY" in text
    assert "secrets.MAGPIE_JUDGE_KEY" in text
    for forbidden in ("OPENAI_API_KEY", "sk-", "Bearer "):
        assert forbidden not in text, forbidden


def test_docs_and_planner_index_the_controlled_workflow() -> None:
    readme = EVALS_README.read_text(encoding="utf-8")
    for phrase in (
        "Controlled live-model teaching evaluation (#1031)",
        "scripts/ci/live-model-teaching-eval.py",
        "backend/tests/test_live_model_teaching_eval.py",
        "live-model-teaching-eval-report",
        "NOT RUN",
        "evaluationFingerprint",
    ):
        assert phrase in readme, phrase
    gate = TEST_GATE.read_text(encoding="utf-8")
    for phrase in (
        "scripts/ci/live-model-teaching-eval.py",
        "tests/test_live_model_teaching_eval.py",
        "live-model-teaching-eval.yml",
        "default PR does not trigger real-model calls",
        "NOT RUN",
    ):
        assert phrase in gate, phrase
    planner = PLANNER.read_text(encoding="utf-8")
    assert "scripts/ci/live-model-teaching-eval.py" in planner
    assert "tests/test_live_model_teaching_eval.py" in planner
