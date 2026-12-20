"""Local checks for the frozen L1-L4 learning evaluation protocol (#1023).

Pure static and pure local: no model call, no network, no product backend
imports. The tests pin the protocol document to the frozen pilot tool constants
and to the eval module evidence-level declarations, and pin the index pointers
that keep this protocol single-authored.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
DOC = ROOT / "docs" / "LEARNING_EVALUATION_PROTOCOL.md"
DOCS_INDEX = ROOT / "docs" / "README.md"
EVALS_README = ROOT / "backend" / "evals" / "README.md"
PILOT_SCRIPT = ROOT / "scripts" / "learning_pilot.py"
PILOT_PROTOCOL = ROOT / "experiments" / "learning-pilot" / "protocol.md"
EVIDENCE_MODULES = (
    ROOT / "backend" / "evals" / "tutor_baseline_replay.py",
    ROOT / "backend" / "evals" / "socratic_tutor_replay.py",
    ROOT / "backend" / "evals" / "same_thread_resume_replay.py",
    ROOT / "backend" / "evals" / "four_group_comparison.py",
)


@pytest.fixture(scope="module")
def pilot():
    spec = importlib.util.spec_from_file_location("learning_pilot", PILOT_SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_protocol_document_exists_and_is_active_not_run():
    assert DOC.is_file()
    assert PILOT_PROTOCOL.is_file()
    text = DOC.read_text(encoding="utf-8")
    for phrase in ("`ACTIVE`", "NOT RUN", "L1", "L2", "L3", "L4"):
        assert phrase in text, phrase
    for forbidden in ("已招募真人", "合成回放即为学习收益"):
        assert forbidden not in text


def test_protocol_defines_four_layers_endpoints_denominators_and_absence():
    text = DOC.read_text(encoding="utf-8")
    for phrase in (
        "程序确定性",
        "受控运行时/回放",
        "真实模型教学行为",
        "真人学习效果",
        "主要终点",
        "次要终点",
        "分母",
        "缺失 missing",
        "未知 unknown",
        "错误 error",
        "未运行 NOT RUN",
        "不插补",
        "不得报告",
    ):
        assert phrase in text, phrase


def test_protocol_forbids_reporting_model_scores_or_tests_as_learning_gain():
    text = DOC.read_text(encoding="utf-8")
    claim_section = text.split("## 5.", 1)[1].split("## 6.", 1)[0]
    for phrase in (
        "模型教学分数",
        "合成回放",
        "代码测试通过",
        "过程指标",
        "学习收益",
    ):
        assert phrase in claim_section, phrase


def test_protocol_numbers_match_frozen_pilot_tool(pilot):
    text = DOC.read_text(encoding="utf-8")
    assert pilot.DELAY_HOURS == 168
    assert "168" in text
    assert pilot.MIN_REPORTABLE_N == 5
    assert "少于 5 名" in text
    counts = [len(pilot.FORMS[phase]) for phase in pilot.PHASES]
    assert counts == [5, 5, 5, 3]
    for phase, count in zip(pilot.PHASES, counts):
        assert f"`{phase}` {count}" in text

    gate = pilot.preflight()
    assert gate["real_learning_effect"] == "NOT RUN"
    assert gate["same_conditions"]["time_budget_minutes"] == 30
    assert "30 分钟" in text
    assert "real_learning_effect=NOT RUN" in text


def test_protocol_lists_only_local_commands_and_existing_paths():
    text = DOC.read_text(encoding="utf-8")
    for command in (
        "python scripts/learning_pilot.py check",
        "bash scripts/backend-python.sh -m evals.tutor_baseline_replay",
        "bash scripts/backend-python.sh -m evals.socratic_tutor_replay",
        "bash scripts/backend-python.sh -m evals.same_thread_resume_replay",
        "bash scripts/backend-python.sh -m evals.four_group_comparison",
        "bash scripts/verify.sh backend --test tests/test_learning_evaluation_protocol.py",
    ):
        assert command in text, command
    assert "python -m evals.runner --arm offline --dataset grading" in text


def test_eval_replays_keep_l3_and_l4_not_run():
    for module in EVIDENCE_MODULES:
        text = module.read_text(encoding="utf-8")
        for level in ('"L1"', '"L2"', '"L3"'):
            assert level in text, (module.name, level)
        assert any(
            marker in text
            for marker in ('"L4"', "humanLearningOutcomeEval", "人类学习")
        ), module.name
        assert "NOT RUN" in text, module.name


def test_single_authority_is_linked_from_both_indexes():
    docs_index = DOCS_INDEX.read_text(encoding="utf-8")
    assert "(LEARNING_EVALUATION_PROTOCOL.md)" in docs_index
    assert "| ACTIVE |" in next(
        line
        for line in docs_index.splitlines()
        if "LEARNING_EVALUATION_PROTOCOL.md" in line
    )

    evals_readme = EVALS_README.read_text(encoding="utf-8")
    assert "../../docs/LEARNING_EVALUATION_PROTOCOL.md" in evals_readme
    assert "../../experiments/learning-pilot/protocol.md" in evals_readme
