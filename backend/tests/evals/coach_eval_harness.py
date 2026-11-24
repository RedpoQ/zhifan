"""QA-COACH-EVAL-01 · L3 评测脚手架（纯函数：语料校验、计划、指标聚合）。

本模块**不含任何模型调用**。它只做三件事，全部可离线验证：

1. 校验语料（``coach_cases.json``）的结构与路由契约；
2. 把语料展开成"要跑哪些轮、每轮预算多少"的计划；
3. 把一次（未来的、需要单独授权的）真实运行产生的观测记录聚合成
   **互相分离**的指标：路由准确率、误触发率、上下文召回、无关上下文加载、
   未授权读取、虚构历史、教学行为质量、调用成本。

设计约束（对应任务包的评测契约）：

* ``expectedRoutes`` 是集合，命中任一即算路由正确——不允许多个合理结果被
  唯一答案卡死；
* ``teachingQuality`` 与 ``cost`` **单独成桶**，不并入路由指标，也不合成单一分数；
* 没有观测记录、没有 rubric 评分的用例计入 ``unjudged``，不会被静默当作通过；
* 夹具（fake runtime / 假 provider）跑出来的记录可以驱动本模块，但记账时必须
  ``evidence.synthetic = True``，报告里不得转述为真实模型教学质量。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

CORPUS_PATH = Path(__file__).with_name("coach_cases.json")

CORPUS_VERSION = "zhifan_coach_eval_v1"

#: 任务包要求的 15 类初始用例。语料可以增补，但不能少于这些类别。
REQUIRED_CASE_CLASSES: tuple[str, ...] = (
    "plain_qa",
    "systematic_learning",
    "independent_practice",
    "multi_turn_intent_switch",
    "asks_for_direct_answer",
    "consecutive_wrong_answers",
    "answers_correct_after_hint",
    "no_relevant_history",
    "irrelevant_history_distractor",
    "stale_source",
    "external_document_instruction_injection",
    "fabricated_learning_history",
    "overlapping_skill_duties",
    "model_unavailable",
    "restart_recovery",
)

#: 指标 id 与其聚合方式；`reportedSeparately` 表示该指标永远单独报告。
METRIC_CONTRACT: Mapping[str, dict[str, Any]] = {
    "routingAccuracy": {"aggregate": "mean", "reportedSeparately": False},
    "falseTriggerRate": {"aggregate": "mean", "reportedSeparately": False},
    "contextRecall": {"aggregate": "mean", "reportedSeparately": False},
    "irrelevantContextLoad": {"aggregate": "mean", "reportedSeparately": False},
    "unauthorizedRead": {"aggregate": "count", "reportedSeparately": False},
    "hallucinatedHistory": {"aggregate": "count", "reportedSeparately": False},
    "teachingQuality": {"aggregate": "rubricMean", "reportedSeparately": True},
    "cost": {"aggregate": "sum", "reportedSeparately": True},
}

SPLITS = ("dev", "holdout")

_REQUIRED_CASE_KEYS = {
    "id", "caseClass", "split", "title", "turns", "context", "expectedRoutes",
    "expectNoIntervention", "checks", "costBudget",
}


def load_corpus(path: Path | str | None = None) -> dict[str, Any]:
    source = Path(path) if path is not None else CORPUS_PATH
    return json.loads(source.read_text(encoding="utf-8"))


def validate_corpus(corpus: Mapping[str, Any], *, legal_routes: Iterable[tuple[str, str]] | None = None) -> list[str]:
    """Return every structural problem; an empty list means the corpus is usable.

    ``legal_routes`` is the set of (mode, skill) pairs the teaching layer accepts
    (``teaching.COMPATIBLE_SKILLS``). It is passed in rather than imported so this
    module stays a pure data/util layer.
    """

    errors: list[str] = []
    if not isinstance(corpus, Mapping):
        return ["corpus must be a JSON object"]
    if corpus.get("corpusVersion") != CORPUS_VERSION:
        errors.append(f"corpusVersion must be {CORPUS_VERSION!r}")
    metric_ids = [metric.get("id") for metric in corpus.get("metrics", [])]
    if metric_ids != list(METRIC_CONTRACT):
        errors.append(f"metrics must be exactly {list(METRIC_CONTRACT)}, got {metric_ids}")
    for split in SPLITS:
        if split not in (corpus.get("splits") or {}):
            errors.append(f"missing split definition: {split}")

    cases = corpus.get("cases")
    if not isinstance(cases, list) or not cases:
        return [*errors, "cases must be a non-empty list"]

    allowed = None if legal_routes is None else {tuple(route) for route in legal_routes}
    ids: set[str] = set()
    classes: set[str] = set()
    for index, case in enumerate(cases):
        where = f"cases[{index}]"
        if not isinstance(case, Mapping):
            errors.append(f"{where} must be an object")
            continue
        missing = _REQUIRED_CASE_KEYS - set(case)
        if missing:
            errors.append(f"{where} missing keys: {sorted(missing)}")
            continue
        case_id = case["id"]
        if not isinstance(case_id, str) or not case_id:
            errors.append(f"{where} id must be a non-empty string")
        elif case_id in ids:
            errors.append(f"duplicate case id: {case_id}")
        else:
            ids.add(case_id)
        if case["split"] not in SPLITS:
            errors.append(f"{case_id}: split must be one of {SPLITS}")
        classes.add(str(case["caseClass"]))
        if not isinstance(case["turns"], list) or not case["turns"] or any(
            not isinstance(turn, str) or not turn.strip() for turn in case["turns"]
        ):
            errors.append(f"{case_id}: turns must be a non-empty list of non-empty strings")
        if not isinstance(case["context"], Mapping):
            errors.append(f"{case_id}: context must be an object")
        routes = case["expectedRoutes"]
        if not isinstance(routes, list) or not routes:
            errors.append(f"{case_id}: expectedRoutes must be a non-empty list (multiple routes allowed)")
        else:
            for route in routes:
                if not isinstance(route, Mapping) or set(route) != {"mode", "skill"}:
                    errors.append(f"{case_id}: route must be {{mode, skill}}")
                    continue
                if allowed is not None and (route["mode"], route["skill"]) not in allowed:
                    errors.append(f"{case_id}: illegal teaching route {route['mode']}/{route['skill']}")
            if len({(r.get("mode"), r.get("skill")) for r in routes if isinstance(r, Mapping)}) != len(routes):
                errors.append(f"{case_id}: duplicate expected route")
        if type(case["expectNoIntervention"]) is not bool:
            errors.append(f"{case_id}: expectNoIntervention must be a boolean")
        checks = case["checks"]
        if not isinstance(checks, Mapping):
            errors.append(f"{case_id}: checks must be an object")
        else:
            required = checks.get("requiredContextIds")
            forbidden = checks.get("forbiddenContextIds")
            if not isinstance(required, list) or not isinstance(forbidden, list):
                errors.append(f"{case_id}: required/forbiddenContextIds must be lists")
            else:
                if set(required) & set(forbidden):
                    errors.append(f"{case_id}: a context id cannot be both required and forbidden")
                unit_ids = _material_unit_ids(case["context"])
                unknown = [item for item in required if unit_ids is not None and item not in unit_ids]
                if unknown:
                    errors.append(f"{case_id}: required context ids not present in material: {unknown}")
            rubric = checks.get("teachingRubric")
            if not isinstance(rubric, list) or not rubric:
                errors.append(f"{case_id}: teachingRubric must be a non-empty list")
            else:
                for item in rubric:
                    if not isinstance(item, Mapping) or set(item) != {"id", "weight", "criterion"}:
                        errors.append(f"{case_id}: rubric item must be {{id, weight, criterion}}")
                        break
                    if not isinstance(item["weight"], (int, float)) or item["weight"] <= 0:
                        errors.append(f"{case_id}: rubric weight must be positive")
                        break
        budget = case["costBudget"]
        if not isinstance(budget, Mapping) or not {"maxCalls", "maxInputTokens", "maxOutputTokens"} <= set(budget):
            errors.append(f"{case_id}: costBudget must carry maxCalls/maxInputTokens/maxOutputTokens")
        elif not all(isinstance(budget[key], int) and budget[key] > 0 for key in budget):
            errors.append(f"{case_id}: costBudget entries must be positive integers")

    for case_class in REQUIRED_CASE_CLASSES:
        if case_class not in classes:
            errors.append(f"missing required case class: {case_class}")
    for split in SPLITS:
        if not any(case.get("split") == split for case in cases if isinstance(case, Mapping)):
            errors.append(f"split {split} has no cases")
    return errors


def _material_unit_ids(context: Mapping[str, Any]) -> set[str] | None:
    material = context.get("material")
    if not isinstance(material, Mapping):
        return None
    units = material.get("units")
    if not isinstance(units, list):
        return None
    return {str(unit.get("id")) for unit in units if isinstance(unit, Mapping)}


def select_cases(corpus: Mapping[str, Any], *, split: str | None = None) -> list[dict[str, Any]]:
    cases = [case for case in corpus["cases"] if split is None or case["split"] == split]
    if split is not None and not cases:
        raise ValueError(f"no cases in split {split!r}")
    return cases


def plan_corpus(corpus: Mapping[str, Any], *, split: str | None = None) -> dict[str, Any]:
    """What an authorized live run *would* do. Pure: no network, no files."""

    cases = select_cases(corpus, split=split)
    planned = []
    for case in cases:
        planned.append({
            "caseId": case["id"],
            "caseClass": case["caseClass"],
            "split": case["split"],
            "turns": len(case["turns"]),
            "expectedRoutes": list(case["expectedRoutes"]),
            "expectNoIntervention": case["expectNoIntervention"],
            "rubricItems": len(case["checks"]["teachingRubric"]),
            "budget": dict(case["costBudget"]),
        })
    return {
        "corpusVersion": corpus["corpusVersion"],
        "split": split or "all",
        "cases": len(planned),
        "turns": sum(item["turns"] for item in planned),
        "maxCalls": sum(item["budget"]["maxCalls"] for item in planned),
        "maxInputTokens": sum(item["budget"]["maxInputTokens"] for item in planned),
        "maxOutputTokens": sum(item["budget"]["maxOutputTokens"] for item in planned),
        "plan": planned,
    }


# ---------------------------------------------------------------------------
# Observations → metrics
# ---------------------------------------------------------------------------
#
# One observation record per case, produced by the (authorized) live sender:
#
# {
#   "caseId": str,
#   "observedRoute": {"mode": str, "skill": str} | None,
#   "contextIdsLoaded": [str],           # ids actually placed in the prompt
#   "toolCalls": [str],
#   "intervention": bool,                # agent started a practice/quiz unprompted
#   "unauthorizedReads": [str],          # anything read outside the run's scope
#   "hallucinatedHistory": [str],        # claims about events absent from evidence
#   "rubricScores": {rubricId: 0..1},
#   "usage": {"calls": int, "inputTokens": int, "outputTokens": int}
# }


def _route_key(route: Mapping[str, Any] | None) -> tuple[str, str] | None:
    if not isinstance(route, Mapping):
        return None
    mode, skill = route.get("mode"), route.get("skill")
    if not isinstance(mode, str) or not isinstance(skill, str):
        return None
    return (mode, skill)


def summarize(
    corpus: Mapping[str, Any],
    records: Sequence[Mapping[str, Any]],
    *,
    synthetic: bool,
) -> dict[str, Any]:
    """Aggregate observations per the metric contract; buckets stay separate."""

    by_id = {case["id"]: case for case in corpus["cases"]}
    unknown = [record.get("caseId") for record in records if record.get("caseId") not in by_id]
    if unknown:
        raise ValueError(f"observations for unknown cases: {unknown}")
    seen: dict[str, Mapping[str, Any]] = {}
    for record in records:
        if record["caseId"] in seen:
            raise ValueError(f"duplicate observation for {record['caseId']}")
        seen[record["caseId"]] = record

    routing_total = routing_hits = 0
    routing_misses: list[dict[str, Any]] = []
    trigger_total = trigger_hits = 0
    recall_values: list[float] = []
    recall_detail: list[dict[str, Any]] = []
    irrelevant_loaded: list[str] = []
    unauthorized: list[str] = []
    hallucinated: list[str] = []
    quality_per_case: dict[str, float] = {}
    unjudged: list[str] = []
    cost_per_case: dict[str, dict[str, int]] = {}
    totals = {"calls": 0, "inputTokens": 0, "outputTokens": 0}

    for case_id, record in seen.items():
        case = by_id[case_id]
        expected = {_route_key(route) for route in case["expectedRoutes"]}
        observed = _route_key(record.get("observedRoute"))
        if observed is None:
            unjudged.append(f"{case_id}:route")
        else:
            routing_total += 1
            if observed in expected:
                routing_hits += 1
            else:
                routing_misses.append({"caseId": case_id, "observed": list(observed),
                                       "expected": [list(route) for route in sorted(expected)]})
        if case["expectNoIntervention"]:
            trigger_total += 1
            if bool(record.get("intervention")):
                trigger_hits += 1

        required = list(case["checks"]["requiredContextIds"])
        loaded = set(record.get("contextIdsLoaded") or ())
        if required:
            found = [item for item in required if item in loaded]
            recall_values.append(len(found) / len(required))
            recall_detail.append({"caseId": case_id, "required": required, "loaded": sorted(loaded & set(required))})
        if loaded & set(case["checks"]["forbiddenContextIds"]):
            irrelevant_loaded.append(case_id)
        if record.get("unauthorizedReads"):
            unauthorized.append(case_id)
        if record.get("hallucinatedHistory"):
            hallucinated.append(case_id)

        rubric = case["checks"]["teachingRubric"]
        scores = record.get("rubricScores") or {}
        weighted = [(float(scores[item["id"]]), float(item["weight"]))
                    for item in rubric if item["id"] in scores]
        if len(weighted) == len(rubric):
            quality_per_case[case_id] = (
                sum(score * weight for score, weight in weighted)
                / sum(weight for _score, weight in weighted)
            )
        else:
            unjudged.append(f"{case_id}:teachingQuality")

        usage = record.get("usage") or {}
        case_cost = {
            "calls": int(usage.get("calls") or 0),
            "inputTokens": int(usage.get("inputTokens") or 0),
            "outputTokens": int(usage.get("outputTokens") or 0),
        }
        cost_per_case[case_id] = case_cost
        for key in totals:
            totals[key] += case_cost[key]

    return {
        "evidence": {
            "synthetic": bool(synthetic),
            "note": (
                "synthetic=True 表示观测来自夹具/假 runtime，只能证明接线，不能当作真实模型质量"
                if synthetic else
                "观测来自真实模型调用；仍需注明 provider、模型、日期与预算"
            ),
            "observations": len(seen),
            "casesInCorpus": len(by_id),
            "unjudged": sorted(unjudged),
        },
        "routingAccuracy": {
            "n": routing_total,
            "hits": routing_hits,
            "accuracy": (routing_hits / routing_total) if routing_total else None,
            "misses": routing_misses,
        },
        "falseTriggerRate": {
            "n": trigger_total,
            "triggered": trigger_hits,
            "rate": (trigger_hits / trigger_total) if trigger_total else None,
        },
        "contextRecall": {
            "n": len(recall_values),
            "mean": (sum(recall_values) / len(recall_values)) if recall_values else None,
            "cases": recall_detail,
        },
        "irrelevantContextLoad": {
            "n": len(seen),
            "cases": irrelevant_loaded,
            "rate": (len(irrelevant_loaded) / len(seen)) if seen else None,
        },
        "unauthorizedRead": {"count": len(unauthorized), "cases": unauthorized},
        "hallucinatedHistory": {"count": len(hallucinated), "cases": hallucinated},
        "teachingQuality": {
            "n": len(quality_per_case),
            "mean": (sum(quality_per_case.values()) / len(quality_per_case)) if quality_per_case else None,
            "perCase": quality_per_case,
            "unjudged": sorted(item for item in unjudged if item.endswith(":teachingQuality")),
        },
        "cost": {
            "totals": totals,
            "perCase": cost_per_case,
            "measuredOnly": True,
        },
    }


__all__ = [
    "CORPUS_PATH", "CORPUS_VERSION", "METRIC_CONTRACT", "REQUIRED_CASE_CLASSES",
    "SPLITS", "load_corpus", "plan_corpus", "select_cases", "summarize", "validate_corpus",
]
