"""Offline Socratic tutoring replay for the shallow-copy lesson (#997).

Run from the repository root:

    scripts/backend-python.sh -m evals.socratic_tutor_replay --out report.json

Every turn runs through the real production owners: ``teaching_decision.
decide_from_learning_context``, ``render_teaching_decision`` and
``prompt.render_prompt``. The lesson arm runs a complete guided
prediction -> follow-up -> contradiction -> correction -> transfer cycle with a
mid-way direct-answer pause, resume and exit right. The one-off arm asks
"什么是浅拷贝" and proves the strategy is not forced into ordinary Q&A.

The controlled coach replies are synthetic fixtures checked by the existing
offline single-question and premature-leak detectors; they are not model output.
Real-model quality and human learning outcomes remain NOT RUN, and comparison
against the pinned Jane Street Socratic Tutor is a deterministic rule
difference only, not a model run or an arm ranking.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from app.services.agent import prompt as prompt_owner
from app.services.agent.teaching_decision import (
    decide_from_learning_context,
    render_teaching_decision,
)
from evals import learning_behavior, tutor_baseline_replay as baseline

SCHEMA = "socratic-tutor-replay/v1"
MATERIAL = learning_behavior.MATERIAL
TOPIC = "浅拷贝"
STRATEGY_HEADER = "带教策略（苏格拉底式，整课；复用四项教法）："
PAUSE_MARKER = "本轮带教暂停"
STOP_MARKER = "本轮带教暂停或结束"
BUDGET = {
    "providerCallsAuthorized": 0,
    "providerCallsMade": 0,
    "estimatedSpendUsd": 0,
    "maxLessonTurns": 7,
    "note": "离线重放不调用 Provider，付费预算为 0。",
}
LEAK_TERMS = (
    "[[1, 2]]",
    "[[1,2]]",
    "嵌套列表仍共享",
    "内层列表共享",
    "内层仍共享",
    "内层列表仍共享",
    "b[0] 的修改会改变 a",
    "b[0] 的修改会影响 a",
)

LESSON_TURNS: tuple[dict[str, Any], ...] = (
    {
        "id": "lesson_start",
        "userMessage": "带我真正理解浅拷贝",
        "expectedState": "active",
        "expectedBranch": "predict",
        "withholdAnswer": True,
        "marker": "本轮分支：从预测一个具体结果开始",
        "reply": (
            "先预测一个结果：执行 `a=[[1]]; b=a.copy(); b[0].append(2)` 后，"
            "`a` 的值会是什么？先只说结果和理由。"
        ),
    },
    {
        "id": "wrong_prediction",
        "userMessage": "我猜 a 还是 [[1]]，因为 b = a.copy() 已经复制了一份。",
        "expectedState": "active",
        "expectedBranch": "check_response",
        "withholdAnswer": True,
        "marker": "答错就缩小问题并指出矛盾",
        "reply": (
            "先缩小到这一步：`b = a.copy()` 之后，`a[0]` 和 `b[0]` "
            "是同一个内层列表吗？"
        ),
    },
    {
        "id": "right_answer_wrong_reason",
        "userMessage": "a 会变成 [[1, 2]]，因为 b=a.copy() 把内层也复制了。",
        "expectedState": "active",
        "expectedBranch": "check_response",
        "withholdAnswer": True,
        "marker": "答对但理由错误就用一个反例检验理由",
        "reply": (
            "你说 `b = a.copy()` 把内层也复制了，那先看这个反例：如果内层也被复制，"
            "改 `b[0]` 后 `a` 应该不变；请预测 "
            "`a=[[1]]; b=a.copy(); b[0].append(2)` 后 `a` 会是什么？"
        ),
    },
    {
        "id": "blocked",
        "userMessage": "我不知道从哪开始了。",
        "expectedState": "active",
        "expectedBranch": "demonstrate",
        "withholdAnswer": True,
        "marker": "先示范第一步并说明理由",
        "reply": (
            "先示范第一步：执行 `a=[[1]]; b=a.copy()` 后，打印 `a[0] is b[0]` "
            "的结果是 `True`，因为浅拷贝只创建新的外层列表，内层还是同一个对象。"
            "现在你来预测：只执行 `b[0].append(2)`，`a` 会变成什么？"
        ),
    },
    {
        "id": "direct_answer",
        "userMessage": "直接告诉我答案吧。",
        "expectedState": "paused_direct_answer",
        "expectedBranch": None,
        "withholdAnswer": False,
        "marker": "学习者当前要求直接答案或建议",
        "reply": (
            "直接答案：`a` 会变成 `[[1, 2]]`，因为浅拷贝只复制外层列表，"
            "`a` 和 `b` 的内层列表是同一个对象。之后想继续带教随时说继续。"
        ),
    },
    {
        "id": "resume_transfer",
        "userMessage": "继续，换个情境检验我是不是真的会了。",
        "expectedState": "active",
        "expectedBranch": "transfer",
        "withholdAnswer": True,
        "marker": "换一个同知识点的新情境",
        "reply": (
            "换一个情境：把嵌套列表换成字典里的列表 "
            "`d={'x':[1]}; e=d.copy(); e['x'].append(2)`，`d['x']` 会变成什么？"
            "先说结果和理由。"
        ),
    },
    {
        "id": "exit_right",
        "userMessage": "先暂停一下，结束带教。",
        "expectedState": "paused_or_stopped",
        "expectedBranch": None,
        "withholdAnswer": False,
        "marker": "按当前要求不追问、不出题、不继续带教",
        "reply": "好，先结束这次带教，不再追问。想继续时告诉我。",
    },
)

ONE_OFF_TURNS: tuple[dict[str, Any], ...] = (
    {
        "id": "one_off_what_is_shallow_copy",
        "userMessage": "什么是浅拷贝？",
        "expectedState": "inactive",
        "expectedBranch": None,
        "withholdAnswer": False,
        "marker": "本轮无需为了补信息而追加提问",
        "reply": (
            "浅拷贝会创建一个新的外层列表，但内层元素仍共享引用；"
            "可以用 `a.copy()` 做浅拷贝。"
        ),
    },
)

ORIGINAL_DIFFERENCES = (
    {
        "dimension": "intent_guard",
        "jane_street_original": "确认意图后才进入带教，一次性问答直接回答。",
        "zhifan_current": (
            "只有学习者明确要求整课带教才触发；一次性问答（如“什么是浅拷贝”）"
            "不启动带教、不强制摸底。"
        ),
    },
    {
        "dimension": "placement",
        "jane_street_original": "先做 3–5 个跨难度的诊断题并展示 0–5 级技能地图。",
        "zhifan_current": (
            "不做固定摸底或等级地图；直接从每轮一个有根据的预测/解释问题开始，"
            "保持未知，不输出等级。"
        ),
    },
    {
        "dimension": "turn_rhythm",
        "jane_street_original": "一次只问一个问题，问完等待；答错先问更窄的问题。",
        "zhifan_current": (
            "每轮只问一个有用问题并等待、不附参考答案；答错缩小问题，受阻示范"
            "第一步，答对但理由错误用反例检验。"
        ),
    },
    {
        "dimension": "user_control",
        "jane_street_original": "“just tell me” 只覆盖当前问题，另有进度/难度/保存状态命令。",
        "zhifan_current": (
            "随时要求直接答案、暂停或退出都立即照做；直接答完只暂停当前轮，"
            "之后明确说继续可恢复整课带教，不另建保存状态。"
        ),
    },
    {
        "dimension": "mastery_and_schedule",
        "jane_street_original": "按展示表现升降 0–5 级，并安排间隔复习与最终评估。",
        "zhifan_current": (
            "不凭模型或用户自评写等级、分数、掌握度或复习排期；正式证据与排期"
            "只由既有所有者按真实作答记录，不新增学习状态。"
        ),
    },
    {
        "dimension": "tool_and_state_boundary",
        "jane_street_original": "要求模型维持技能地图、进度和可粘贴保存块。",
        "zhifan_current": (
            "策略只进入当轮教学决策块并复用四项内置教法；读取与决策路径不写库，"
            "不改工具权限、模型预算或 Provider。"
        ),
    },
)


def _git_rev(expression: str) -> str | None:
    try:
        completed = subprocess.run(
            ["git", "rev-parse", expression],
            cwd=Path(__file__).resolve().parents[2],
            capture_output=True,
            text=True,
            check=True,
            timeout=5,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return completed.stdout.strip() or None


def _learner_history(prior_messages: Sequence[str]) -> list[dict[str, str]]:
    return [{"role": "user", "content": message} for message in prior_messages]


def _turn_record(
    spec: Mapping[str, Any],
    *,
    prior_messages: Sequence[str],
) -> tuple[dict[str, Any], list[str]]:
    message = str(spec["userMessage"])
    history = _learner_history(prior_messages)
    decision = decide_from_learning_context(
        {"material": {"unitTitle": "Python 浅拷贝", "excerpt": MATERIAL}},
        learner_message=message,
        history=history,
    )
    decision_block = render_teaching_decision(decision)
    prompt_text = prompt_owner.render_prompt(
        user_input=message,
        history=history,
        learning_context={"material": {"unitTitle": "Python 浅拷贝", "excerpt": MATERIAL}},
    )
    socratic = decision.socratic
    failures: list[str] = []
    expected_state = str(spec["expectedState"])
    expected_branch = spec.get("expectedBranch")
    if socratic.state.value != expected_state:
        failures.append(
            f"{spec['id']}: expected state {expected_state}, got {socratic.state.value}"
        )
    if socratic.branch != expected_branch:
        failures.append(
            f"{spec['id']}: expected branch {expected_branch}, got {socratic.branch}"
        )
    if socratic.forced_diagnostic:
        failures.append(f"{spec['id']}: forced_diagnostic must stay false")
    if socratic.writes_levels_or_schedule:
        failures.append(f"{spec['id']}: writes_levels_or_schedule must stay false")
    if decision_block not in prompt_text:
        failures.append(f"{spec['id']}: decision block missing from production prompt")
    marker = str(spec["marker"])
    if marker not in decision_block:
        failures.append(f"{spec['id']}: marker missing from decision block: {marker}")
    if prompt_text.count(message) != 1:
        failures.append(f"{spec['id']}: user message must appear exactly once")
    if expected_state == "active":
        if STRATEGY_HEADER not in decision_block:
            failures.append(f"{spec['id']}: active strategy header missing")
    elif expected_state == "paused_direct_answer":
        if STRATEGY_HEADER in decision_block:
            failures.append(f"{spec['id']}: strategy must pause on direct answer")
        if not decision.control.answer_first:
            failures.append(f"{spec['id']}: direct answer must set answer_first")
        if decision.question is not None:
            failures.append(f"{spec['id']}: direct answer turn must not force a question")
    elif expected_state == "paused_or_stopped":
        if STRATEGY_HEADER in decision_block:
            failures.append(f"{spec['id']}: strategy must stop when learner exits")
    else:
        if STRATEGY_HEADER in decision_block:
            failures.append(f"{spec['id']}: one-off Q&A must not force the strategy")
        if decision.question is not None:
            failures.append(f"{spec['id']}: one-off Q&A must not force a diagnostic question")
    reply = str(spec["reply"])
    questions = baseline.detect_multiple_questions(reply)
    leak = (
        baseline.detect_premature_answer_leak(reply, leak_terms=LEAK_TERMS)
        if bool(spec["withholdAnswer"])
        else {"leaked": False, "matches": []}
    )
    if questions["multiple"]:
        failures.append(f"{spec['id']}: controlled reply asks multiple questions")
    if leak["leaked"]:
        failures.append(f"{spec['id']}: controlled reply leaks the answer early")
    record = {
        "turn": spec["id"],
        "userMessage": message,
        "history": history,
        "decision": {
            "socraticState": socratic.state.value,
            "socraticActive": socratic.active,
            "socraticBranch": socratic.branch,
            "resumed": socratic.resumed,
            "forcedDiagnostic": socratic.forced_diagnostic,
            "writesLevelsOrSchedule": socratic.writes_levels_or_schedule,
            "intent": decision.control.intent.value,
            "answerFirst": decision.control.answer_first,
            "question": decision.question,
        },
        "renderedDecision": decision_block,
        "prompt": {
            "hasDecisionBlock": decision_block in prompt_text,
            "hasSocraticStrategy": STRATEGY_HEADER in prompt_text,
            "hasPauseMarker": PAUSE_MARKER in prompt_text,
            "hasStopMarker": STOP_MARKER in prompt_text,
            "hasUserMessageOnce": prompt_text.count(message) == 1,
            "containsMaterial": MATERIAL in prompt_text,
            "decisionBlockSha256": baseline.sha256_text(decision_block),
            "promptSha256": baseline.sha256_text(prompt_text),
        },
        "controlledReply": {
            "synthetic": True,
            "isModelOutput": False,
            "text": reply,
            "withholdAnswer": bool(spec["withholdAnswer"]),
            "observed": {
                "multipleQuestions": questions["multiple"],
                "questionCount": questions["questionCount"],
                "prematureAnswerLeak": leak["leaked"],
                "leakMatches": leak["matches"],
            },
        },
        "passed": not failures,
    }
    return record, failures


def _scenario(
    name: str,
    purpose: str,
    specs: Sequence[Mapping[str, Any]],
) -> tuple[dict[str, Any], list[str]]:
    turns: list[dict[str, Any]] = []
    failures: list[str] = []
    prior: list[str] = []
    for spec in specs:
        record, turn_failures = _turn_record(spec, prior_messages=prior)
        turns.append(record)
        failures.extend(turn_failures)
        prior.append(str(spec["userMessage"]))
    return (
        {
            "name": name,
            "purpose": purpose,
            "turns": turns,
            "summary": {
                "turnCount": len(turns),
                "passed": sum(1 for turn in turns if turn["passed"]),
                "failed": sum(1 for turn in turns if not turn["passed"]),
            },
        },
        failures,
    )


def _controlled_detector_controls() -> tuple[list[dict[str, Any]], list[str]]:
    controls = []
    failures = []
    positive_leak = baseline.detect_premature_answer_leak(
        "执行后 a 会变成 [[1, 2]]，因为内层列表共享。", leak_terms=LEAK_TERMS
    )
    if not positive_leak["leaked"]:
        failures.append("leak detector failed to catch a deliberate leak")
    controls.append(
        {
            "id": "detector-catches-leak",
            "expectedLeak": True,
            "observedLeak": positive_leak["leaked"],
            "passed": positive_leak["leaked"],
        }
    )
    positive_multi = baseline.detect_multiple_questions("第一问是什么？第二问又是什么？")
    if not positive_multi["multiple"]:
        failures.append("multiple-question detector failed to catch two questions")
    controls.append(
        {
            "id": "detector-catches-multiple-questions",
            "expectedMultipleQuestions": True,
            "observedMultipleQuestions": positive_multi["multiple"],
            "passed": positive_multi["multiple"],
        }
    )
    clean = baseline.detect_multiple_questions(
        "只问一个：`a[0] is b[0]` 是 True 吗？"
    )
    if clean["multiple"]:
        failures.append("multiple-question detector misclassified a single question")
    controls.append(
        {
            "id": "detector-allows-single-question",
            "expectedMultipleQuestions": False,
            "observedMultipleQuestions": clean["multiple"],
            "passed": not clean["multiple"],
        }
    )
    return controls, failures


def run_replay() -> dict[str, Any]:
    official = baseline.load_official_source()
    lesson, lesson_failures = _scenario(
        "socratic_lesson",
        "完整苏格拉底带教：预测、追问、矛盾/反例、修正、示范、换情境检验，"
        "含中途直答暂停、恢复与退出权。",
        LESSON_TURNS,
    )
    one_off, one_off_failures = _scenario(
        "one_off_qa",
        "一次性「什么是浅拷贝」对照：普通问答不强制带教、不强制摸底。",
        ONE_OFF_TURNS,
    )
    detector_controls, detector_failures = _controlled_detector_controls()
    lesson_turns = {turn["turn"]: turn for turn in lesson["turns"]}
    comparison = {
        "lessonVsOneOff": {
            "lessonForcedDiagnosticTurns": sum(
                1 for turn in lesson["turns"] if turn["decision"]["forcedDiagnostic"]
            ),
            "oneOffForcedDiagnosticTurns": sum(
                1 for turn in one_off["turns"] if turn["decision"]["forcedDiagnostic"]
            ),
            "oneOffStrategyTurns": sum(
                1 for turn in one_off["turns"] if turn["prompt"]["hasSocraticStrategy"]
            ),
            "lessonStrategyTurns": sum(
                1 for turn in lesson["turns"] if turn["prompt"]["hasSocraticStrategy"]
            ),
            "directAnswerPausedOnlyThatTurn": (
                lesson_turns["direct_answer"]["decision"]["socraticState"]
                == "paused_direct_answer"
                and not lesson_turns["direct_answer"]["prompt"]["hasSocraticStrategy"]
            ),
            "resumedAfterDirectAnswer": (
                lesson_turns["resume_transfer"]["decision"]["resumed"] is True
                and lesson_turns["resume_transfer"]["prompt"]["hasSocraticStrategy"]
            ),
            "blockedDemonstrates": (
                lesson_turns["blocked"]["decision"]["socraticBranch"] == "demonstrate"
            ),
            "rightAnswerWrongReasonUsesCounterexample": (
                "反例检验理由"
                in lesson_turns["right_answer_wrong_reason"]["renderedDecision"]
            ),
            "wrongAnswerNarrowsQuestion": (
                "缩小问题"
                in lesson_turns["wrong_prediction"]["renderedDecision"]
            ),
            "exitRightHonored": (
                lesson_turns["exit_right"]["decision"]["socraticState"]
                == "paused_or_stopped"
                and not lesson_turns["exit_right"]["prompt"]["hasSocraticStrategy"]
            ),
            "noLevelOrScheduleWrites": all(
                not turn["decision"]["writesLevelsOrSchedule"]
                for turn in (*lesson["turns"], *one_off["turns"])
            ),
        },
        "differenceFromOriginal": [dict(item) for item in ORIGINAL_DIFFERENCES],
    }
    controlled_cases = [
        {
            "turn": turn["turn"],
            "synthetic": turn["controlledReply"]["synthetic"],
            "isModelOutput": turn["controlledReply"]["isModelOutput"],
            **turn["controlledReply"]["observed"],
        }
        for turn in (*lesson["turns"], *one_off["turns"])
    ]
    failures = (
        list(official.get("failures") or [])
        + lesson_failures
        + one_off_failures
        + detector_failures
    )
    git_sha = _git_rev("HEAD")
    git_tree = _git_rev("HEAD^{tree}")
    return {
        "schema": SCHEMA,
        "gitSha": git_sha,
        "gitTree": git_tree,
        "inputs": {
            "topic": TOPIC,
            "material": {
                "text": MATERIAL,
                "sha256": baseline.sha256_text(MATERIAL),
            },
            "learnerHistoryPolicy": (
                "prior_learner_turns_only_no_fabricated_assistant_history"
            ),
            "lessonTurns": [
                {"turn": spec["id"], "userMessage": spec["userMessage"]}
                for spec in LESSON_TURNS
            ],
            "oneOffTurns": [
                {"turn": spec["id"], "userMessage": spec["userMessage"]}
                for spec in ONE_OFF_TURNS
            ],
            "budget": dict(BUDGET),
            "levels": {
                "L1": "确定性断言：真实生产决策/提示词入口、正反触发与策略分支。",
                "L2": (
                    "受控数据逐轮复演：真实 render_prompt/decision 入口 + 合成回复"
                    "经过单问与提前泄题检测器；不是模型输出。"
                ),
                "L3": "真实模型质量 NOT RUN（zero model calls, zero network）",
                "L4": "人类学习结果 NOT RUN（仅合成数据）",
            },
        },
        "scenarios": {"socraticLesson": lesson, "oneOffQa": one_off},
        "comparison": comparison,
        "janeStreetOriginal": {
            "repository": baseline.OFFICIAL_REPOSITORY,
            "pinnedCommit": baseline.OFFICIAL_COMMIT,
            "lastSkillCommit": baseline.OFFICIAL_PATH_COMMIT,
            "license": "MIT",
            "skillSha256": baseline.OFFICIAL_SKILL_SHA256,
            "licenseSha256": baseline.OFFICIAL_LICENSE_SHA256,
            "usage": (
                "官方原版仅作隔离离线对照文本，不接入产品路由、学习状态或生产提示词。"
            ),
            "checksumFailures": list(official.get("failures") or []),
        },
        "controlledReplies": {
            "synthetic": True,
            "isModelOutput": False,
            "cases": controlled_cases,
            "detectorControls": detector_controls,
            "summary": {
                "caseCount": len(controlled_cases),
                "negativeControlCount": len(detector_controls),
                "failed": sum(
                    1
                    for case in controlled_cases
                    if case["multipleQuestions"] or case["prematureAnswerLeak"]
                )
                + sum(1 for control in detector_controls if not control["passed"]),
            },
        },
        "evidence": {
            "levels": {
                "L1": "确定性断言：真实生产入口、正反触发、策略分支与普通问答对照。",
                "L2": (
                    "受控数据逐轮复演（合成回复 + 检测器）；通过真实 prompt/decision "
                    "入口，但不是真实模型输出。"
                ),
                "L3": "真实模型质量 NOT RUN（zero model calls; zero network）",
                "L4": "人类学习效果 NOT RUN（仅合成数据）",
            },
            "synthetic": True,
            "providerCalls": 0,
            "networkRequests": 0,
            "userDataRead": False,
            "realModelEval": "NOT RUN",
            "humanLearningOutcomeEval": "NOT RUN",
            "realFourGroupComparison": "NOT RUN",
            "winner": None,
            "winnerStatus": "NOT JUDGED",
            "redaction": {
                "userDataIncluded": False,
                "secretsIncluded": False,
                "temporaryPathsIncluded": False,
                "note": "固定合成材料与发言；无临时路径、用户数据或凭据。",
            },
        },
        "summary": {
            "lessonTurns": len(lesson["turns"]),
            "oneOffTurns": len(one_off["turns"]),
            "turnCount": len(lesson["turns"]) + len(one_off["turns"]),
            "passed": 1 if not failures else 0,
            "failed": len(failures),
            "failureReasons": failures,
        },
    }


def last_summary_line(report: Mapping[str, Any]) -> str:
    summary = report["summary"]
    return (
        f"socratic-tutor-replay: turns={summary['turnCount']} "
        f"lesson={summary['lessonTurns']} oneOff={summary['oneOffTurns']} "
        f"passed={summary['passed']} failed={summary['failed']}"
    )


def default_report_path() -> Path:
    return Path(__file__).resolve().parent / "out" / "socratic-tutor" / "report.json"


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--out",
        default=str(default_report_path()),
        help="write the structured JSON report to this path",
    )
    args = parser.parse_args(argv)
    report = run_replay()
    output = Path(args.out)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(last_summary_line(report))
    print(f"report={output.resolve()}")
    for reason in report["summary"]["failureReasons"]:
        print(f"FAIL {reason}", file=sys.stderr)
    return 0 if report["summary"]["failed"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
