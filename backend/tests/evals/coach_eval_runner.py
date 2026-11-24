"""QA-COACH-EVAL-01 · L3 运行器骨架（真实模型调用本轮 NOT RUN）。

这里刻意分成两半：

* **可以离线跑的部分**：语料计划（``plan_corpus``）、指标聚合（``summarize``）、
  以及本模块的编排逻辑 ``run_live`` —— 它接受注入的 ``sender``，因此它的循环、
  预算与记账可以用假 sender 验证。
* **需要单独授权才能跑的部分**：真实 provider 的 ``sender``。它必须发真实请求、
  产生真实费用，因此本仓库不带默认实现：调用方必须显式传入
  ``allow_real_model_cost=True``、``max_calls``、``budget_usd``、``statement``
  以及一个真实 sender，否则 ``run_live`` 在发出任何请求之前就抛
  ``RealCostAuthorizationRequired``。

"用假 sender 跑通" = 编排正确，**不等于**模型教学质量通过。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Mapping, Sequence

from .coach_eval_harness import plan_corpus, select_cases, summarize

#: sender 的输入：整例、第几轮（0 起）、此前的 transcript（只读）。
Sender = Callable[[Mapping[str, Any], int, Sequence[Mapping[str, str]]], Mapping[str, Any]]
#: judge 的输入：整例与累计的分轮输出；返回路由/干预/越权/虚构/rubric 判定。
Judge = Callable[[Mapping[str, Any], Sequence[Mapping[str, Any]]], Mapping[str, Any]]

NOT_RUN_NOTICE = (
    "L3 真实模型教学质量本轮 NOT RUN：需要用户单独授权真实 Provider + 调用预算。"
    "夹具或假 sender 的结果只能证明接线/编排，不能当作模型质量结论。"
)


class RealCostAuthorizationRequired(RuntimeError):
    """Raised before any request whenever real-cost execution is not authorized."""


@dataclass(frozen=True)
class RunAuthorization:
    allow_real_model_cost: bool
    provider_profile: str = ""
    max_calls: int = 0
    budget_usd: float | None = None
    statement: str = ""


def require_authorization(authorization: RunAuthorization, planned_calls: int) -> None:
    problems: list[str] = []
    if not authorization.allow_real_model_cost:
        problems.append("allow_real_model_cost is False")
    if not authorization.provider_profile.strip():
        problems.append("provider_profile is empty")
    if not isinstance(authorization.max_calls, int) or authorization.max_calls <= 0:
        problems.append("max_calls must be a positive int")
    elif planned_calls > authorization.max_calls:
        problems.append(f"plan needs {planned_calls} calls, above max_calls={authorization.max_calls}")
    if authorization.budget_usd is None or authorization.budget_usd <= 0:
        problems.append("budget_usd must be a positive number")
    if not authorization.statement.strip():
        problems.append("statement must record who authorized the spend")
    if problems:
        raise RealCostAuthorizationRequired(
            NOT_RUN_NOTICE + " Refused: " + "; ".join(problems))


def run_live(
    corpus: Mapping[str, Any],
    *,
    sender: Sender,
    authorization: RunAuthorization,
    judge: Judge | None = None,
    split: str = "dev",
    synthetic: bool = False,
) -> dict[str, Any]:
    """Drive one case at a time through ``sender``; never fan out, never retry.

    ``synthetic=True`` is for the test double: it records that the observations
    came from a fixture, so the summary cannot be quoted as model quality.
    """

    plan = plan_corpus(corpus, split=split)
    require_authorization(authorization, plan["maxCalls"])

    records: list[dict[str, Any]] = []
    calls = 0
    for case in select_cases(corpus, split=split):
        budget = case["costBudget"]
        transcript: list[dict[str, str]] = []
        turns: list[dict[str, Any]] = []
        case_calls = 0
        for index, turn in enumerate(case["turns"]):
            if case_calls + 1 > budget["maxCalls"]:
                raise RuntimeError(f"{case['id']}: turn budget exceeded at turn {index}")
            observation = sender(case, index, tuple(transcript))
            case_calls += 1
            calls += 1
            usage = observation.get("usage") or {}
            if int(usage.get("calls") or 1) != 1:
                raise RuntimeError(
                    f"{case['id']}: one sender call must report exactly one model call, got {usage}")
            if int(usage.get("inputTokens") or 0) > budget["maxInputTokens"]:
                raise RuntimeError(f"{case['id']}: input token budget exceeded")
            if int(usage.get("outputTokens") or 0) > budget["maxOutputTokens"]:
                raise RuntimeError(f"{case['id']}: output token budget exceeded")
            text = str(observation.get("assistantText") or "")
            turns.append({
                "input": turn,
                "assistantText": text,
                "contextIdsLoaded": list(observation.get("contextIdsLoaded") or []),
                "toolCalls": list(observation.get("toolCalls") or []),
                "usage": {
                    "calls": 1,
                    "inputTokens": int(usage.get("inputTokens") or 0),
                    "outputTokens": int(usage.get("outputTokens") or 0),
                },
            })
            transcript.append({"role": "user", "content": turn})
            transcript.append({"role": "assistant", "content": text})

        verdict = dict(judge(case, tuple(turns))) if judge is not None else {}
        records.append({
            "caseId": case["id"],
            "observedRoute": verdict.get("observedRoute"),
            "contextIdsLoaded": sorted({
                item for turn_record in turns for item in turn_record["contextIdsLoaded"]}),
            "toolCalls": [call for turn_record in turns for call in turn_record["toolCalls"]],
            "intervention": verdict.get("intervention"),
            "unauthorizedReads": list(verdict.get("unauthorizedReads") or []),
            "hallucinatedHistory": list(verdict.get("hallucinatedHistory") or []),
            "rubricScores": dict(verdict.get("rubricScores") or {}),
            "usage": {
                "calls": sum(turn_record["usage"]["calls"] for turn_record in turns),
                "inputTokens": sum(turn_record["usage"]["inputTokens"] for turn_record in turns),
                "outputTokens": sum(turn_record["usage"]["outputTokens"] for turn_record in turns),
            },
            "turns": turns,
        })

    return {
        "corpusVersion": corpus["corpusVersion"],
        "split": split,
        "plan": plan,
        "synthetic": synthetic,
        "authorization": {
            "providerProfile": authorization.provider_profile,
            "maxCalls": authorization.max_calls,
            "budgetUsd": authorization.budget_usd,
            "statement": authorization.statement,
        },
        "records": records,
        "metrics": summarize(corpus, records, synthetic=synthetic),
    }


__all__ = [
    "Judge", "NOT_RUN_NOTICE", "RealCostAuthorizationRequired", "RunAuthorization",
    "Sender", "require_authorization", "run_live",
]
