"""Read-only progress projection and weekly budget conflicts for goals (W5-07).

The projection exists to prevent a specific lie: collapsing "did some activities",
"finished some tasks", "told me a number" and "bounded evidence conclusion" into a
single "progress %". Those are four different kinds of statement about four
different things, so they are returned as four independent sections and the
response says ``combinedPercentage: None``.

Consequences that are enforced, not just documented:

* a self report is echoed with ``sourceType: user_report`` and
  ``verification: not_verified``; "两套听力约 65%" never becomes a mastery rate;
* a finished task contributes to ``taskCompletion`` only — it cannot move the
  goal's lifecycle or create an evidence conclusion;
* evidence conclusions come from the strict model's bounded claim profiles, per
  ObjectiveVersion, with their own limitations; when no sealed version exists the
  status is ``not_established`` instead of a fabricated number;
* budget conflicts are reported with concrete numbers and suggestions. Nothing is
  written, no deadline is moved, and a recommendation is a suggestion, not an
  applied change.

Reads only: every function uses ``get_readonly_connection`` and never writes,
migrates or repairs the database.
"""
from __future__ import annotations

import json
import sqlite3
from collections import Counter
from contextlib import closing
from pathlib import Path
from typing import Any

from app.services.evidence_aggregation_service import claim_profile_in_connection
from app.services.goal_intent_service import GoalError
from app.storage.database import get_readonly_connection
from app.storage.goal_intent_repository import (
    count_plan_tasks_by_status,
    current_intent_version,
    current_plan_revision,
    get_goal as _get_goal_row,
    latest_lifecycle_event,
    list_capabilities,
    list_goal_rows,
    list_phases,
    list_plan_tasks,
)
from app.storage.goal_objective_repository import get_goal_bindings, list_goal_versions
from app.storage.goal_progress_repository import (
    count_external_records,
    count_observations_for_goal,
    list_goal_activities,
    list_goal_external_records,
)

PROJECTION_VERSION = "zhifan_goal_progress_projection_v1"

#: The four components. Kept as a tuple so the response can state the contract.
PROGRESS_COMPONENTS = (
    "activity_completion",
    "task_completion",
    "self_report",
    "evidence_conclusion",
)

_BASE_LIMITATIONS = (
    "components_are_not_additive",
    "activity_completion_is_not_mastery",
    "task_completion_is_not_goal_completion",
    "self_report_is_not_verification",
)

_ACTIVITY_STATUSES = ("planned", "active", "completed", "abandoned")


def _require_goal(conn: sqlite3.Connection, goal_id: str) -> sqlite3.Row:
    row = _get_goal_row(conn, goal_id)
    if row is None:
        raise GoalError("RESOURCE_NOT_FOUND", "目标不存在。", 404)
    return row


def _lifecycle_status(conn: sqlite3.Connection, goal_id: str) -> str:
    event = latest_lifecycle_event(conn, goal_id)
    return "unspecified" if event is None else str(event["to_status"])


def _intent_projection(conn: sqlite3.Connection, goal_id: str) -> dict[str, Any]:
    intent = current_intent_version(conn, goal_id)
    if intent is None:
        return {
            "intentStatus": "missing",
            "intentVersionNo": None,
            "name": None,
            "shortName": None,
            "goalKind": None,
            "deadline": None,
            "weeklyBudgetMinutes": None,
        }
    return {
        "intentStatus": "current",
        "intentVersionNo": intent["version_no"],
        "name": intent["name"],
        "shortName": intent["short_name"],
        "goalKind": intent["goal_kind"],
        "deadline": intent["deadline"],
        "weeklyBudgetMinutes": intent["weekly_budget_minutes"],
    }


# ---------------------------------------------------------------------------
# Component 1: activity completion
# ---------------------------------------------------------------------------


def _activity_projection(conn: sqlite3.Connection, goal_id: str) -> dict[str, Any]:
    rows = list_goal_activities(conn, goal_id)
    by_status = Counter(str(row["status"]) for row in rows)
    by_kind = Counter(str(row["activity_kind"]) for row in rows)
    durations = [int(row["duration_seconds"]) for row in rows if row["duration_seconds"] is not None]
    return {
        "kind": "activity_completion",
        "activities": len(rows),
        "byStatus": {status: by_status.get(status, 0) for status in _ACTIVITY_STATUSES},
        "byKind": dict(sorted(by_kind.items())),
        "activitiesWithDuration": len(durations),
        "recordedMinutes": sum(durations) // 60 if durations else None,
        "observations": count_observations_for_goal(conn, goal_id),
        "note": "活动与观察只说明发生过什么，不说明掌握。",
        "combinedWithOthers": False,
    }


# ---------------------------------------------------------------------------
# Component 2: task completion (current accepted plan only)
# ---------------------------------------------------------------------------


def _task_projection(conn: sqlite3.Connection, goal_id: str) -> dict[str, Any]:
    plan = current_plan_revision(conn, goal_id)
    if plan is None:
        return {
            "kind": "task_completion",
            "planRevisionNo": None,
            "tasks": 0,
            "byStatus": {},
            "tasksWithEstimate": 0,
            "note": "尚无已采纳计划；计划建议不算任务进度。",
            "combinedWithOthers": False,
        }
    counts = count_plan_tasks_by_status(conn, plan["id"])
    tasks = list_plan_tasks(conn, plan["id"])
    return {
        "kind": "task_completion",
        "planRevisionNo": plan["revision_no"],
        "planRevisionId": plan["id"],
        "tasks": len(tasks),
        "byStatus": dict(sorted(counts.items())),
        "tasksWithEstimate": sum(1 for task in tasks if task["estimated_minutes"] is not None),
        "note": "任务完成只表示任务做完；不改目标状态，也不构成能力结论。",
        "combinedWithOthers": False,
    }


# ---------------------------------------------------------------------------
# Component 3: self report (the learner's own words, not a measurement)
# ---------------------------------------------------------------------------


def _self_report_projection(conn: sqlite3.Connection, goal_id: str) -> dict[str, Any]:
    rows = list_goal_external_records(conn, goal_id)
    claims: list[dict[str, Any]] = []
    percentages: set[float] = set()
    for row in rows[:10]:
        try:
            parsed = json.loads(row["parsed_json"] or "{}")
        except ValueError:
            parsed = {}
        if not isinstance(parsed, dict):
            parsed = {}
        reported = parsed.get("reportedPercentages")
        reported_values = reported if isinstance(reported, list) else []
        for value in reported_values:
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                percentages.add(float(value))
        accuracy = parsed.get("accuracyPercent")
        if isinstance(accuracy, (int, float)) and not isinstance(accuracy, bool):
            percentages.add(float(accuracy))
        claims.append(
            {
                "recordId": row["id"],
                "reportedAt": row["reported_at"],
                "occurredOn": row["occurred_on"],
                "sourceType": "user_report",
                "verification": "not_verified",
                "accuracyPercent": accuracy,
                "reportedPercentages": reported_values,
                "durationMinutes": parsed.get("durationMinutes"),
                "topics": parsed.get("topics") if isinstance(parsed.get("topics"), list) else [],
                "parserVersion": parsed.get("parserVersion"),
                "masteryPercent": None,
            }
        )
    return {
        "kind": "self_report",
        "records": len(rows),
        "recentClaims": claims,
        "reportedPercentages": sorted(percentages),
        "sourceType": "user_report",
        "verification": "not_verified",
        "note": "自报保留原话与自报属性；不计算掌握率，也不升级为验证结论。",
        "combinedWithOthers": False,
    }


# ---------------------------------------------------------------------------
# Component 4: bounded evidence conclusions (strict model, per ObjectiveVersion)
# ---------------------------------------------------------------------------


def _evidence_projection(conn: sqlite3.Connection, goal_id: str) -> dict[str, Any]:
    versions = list_goal_versions(conn, goal_id)
    sealed = [row for row in versions if row["sealed_at"]]
    if not sealed:
        return {
            "kind": "evidence_conclusion",
            "status": "not_established",
            "goalVersionCount": len(versions),
            "objectiveProfiles": [],
            "combinedPercentage": None,
            "limitations": ["no_sealed_goal_version"],
            "note": "尚无密封版本，证据不足；这不等于学习者能力为零。",
            "combinedWithOthers": False,
        }
    latest = max(sealed, key=lambda row: int(row["version_no"]))
    profiles: list[dict[str, Any]] = []
    for binding in get_goal_bindings(conn, latest["id"]):
        objective_version_id = str(binding["objective_version_id"])
        try:
            profile = claim_profile_in_connection(conn, objective_version_id=objective_version_id)
        except ValueError:
            profiles.append(
                {
                    "objectiveId": binding["objective_id"],
                    "objectiveVersionId": objective_version_id,
                    "status": "unavailable",
                }
            )
            continue
        profiles.append(
            {
                "objectiveId": binding["objective_id"],
                "objectiveVersionId": objective_version_id,
                "status": "bounded_profile",
                "supported": bool(profile["supported"]),
                "contested": bool(profile["contested"]),
                "coverageStatus": profile["coverageStatus"],
                "supportingCount": len(profile["supportingAttemptIds"]),
                "counterCount": len(profile["counterAttemptIds"]),
                # The exact Attempts behind the counts, so the goal column reads the
                # same evidence the version's own claim profile does — not a total
                # that could belong to anything.
                "supportingAttemptIds": list(profile["supportingAttemptIds"]),
                "counterAttemptIds": list(profile["counterAttemptIds"]),
                "limitations": profile["limitations"],
                "masteryPercent": None,
            }
        )
    return {
        "kind": "evidence_conclusion",
        "status": "sealed_model_present",
        "goalVersionId": latest["id"],
        "goalVersionNo": latest["version_no"],
        "objectiveProfiles": profiles,
        "combinedPercentage": None,
        "limitations": ["bounded_per_objective_version", "not_a_global_mastery_rate"],
        "note": "逐 ObjectiveVersion 的有界结论；不合并为全局掌握率。",
        "combinedWithOthers": False,
    }


# ---------------------------------------------------------------------------
# Public reads
# ---------------------------------------------------------------------------


def read_goal_progress(goal_id: str, *, db_path: Path | str) -> dict[str, Any]:
    """One goal's four independent progress components. Never writes."""
    with closing(get_readonly_connection(db_path)) as conn:
        conn.execute("BEGIN")
        _require_goal(conn, goal_id)
        intent = _intent_projection(conn, goal_id)
        capabilities = [row["name"] for row in list_capabilities(conn, goal_id)]
        phases = [row["name"] for row in list_phases(conn, goal_id)]
        evidence = _evidence_projection(conn, goal_id)
        return {
            "projectionVersion": PROJECTION_VERSION,
            "readOnly": True,
            "goal": {
                "id": goal_id,
                **intent,
                "lifecycleStatus": _lifecycle_status(conn, goal_id),
                "capabilityNames": capabilities,
                "phaseNames": phases,
            },
            "progress": {
                "activityCompletion": _activity_projection(conn, goal_id),
                "taskCompletion": _task_projection(conn, goal_id),
                "selfReport": _self_report_projection(conn, goal_id),
                "evidenceConclusion": evidence,
            },
            "components": list(PROGRESS_COMPONENTS),
            # The contract, stated in the payload: there is no single number.
            "combinedPercentage": None,
            "limitations": list(_BASE_LIMITATIONS),
        }


def read_goal_progress_overview(*, db_path: Path | str) -> dict[str, Any]:
    """Every goal keeps the same four columns; nothing is ranked or summed."""
    with closing(get_readonly_connection(db_path)) as conn:
        conn.execute("BEGIN")
        entries = []
        for row in list_goal_rows(conn):
            goal_id = str(row["id"])
            intent = _intent_projection(conn, goal_id)
            plan = current_plan_revision(conn, goal_id)
            counts = count_plan_tasks_by_status(conn, plan["id"]) if plan is not None else {}
            sealed = [version for version in list_goal_versions(conn, goal_id) if version["sealed_at"]]
            entries.append(
                {
                    "goalId": goal_id,
                    "intentStatus": intent["intentStatus"],
                    "name": intent["name"],
                    "shortName": intent["shortName"],
                    "goalKind": intent["goalKind"],
                    "deadline": intent["deadline"],
                    "weeklyBudgetMinutes": intent["weeklyBudgetMinutes"],
                    "lifecycleStatus": _lifecycle_status(conn, goal_id),
                    "activityCompletion": {
                        "kind": "activity_completion",
                        "activities": len(list_goal_activities(conn, goal_id)),
                    },
                    "taskCompletion": {
                        "kind": "task_completion",
                        "planRevisionNo": None if plan is None else plan["revision_no"],
                        "tasks": sum(counts.values()),
                        "done": counts.get("done", 0),
                    },
                    "selfReport": {
                        "kind": "self_report",
                        "records": len(list_goal_external_records(conn, goal_id)),
                        "verification": "not_verified",
                    },
                    "evidenceConclusion": {
                        "kind": "evidence_conclusion",
                        "status": "not_established" if not sealed else "sealed_model_present",
                        "sealedGoalVersionCount": len(sealed),
                        "combinedPercentage": None,
                    },
                }
            )
        return {
            "projectionVersion": PROJECTION_VERSION,
            "readOnly": True,
            "goals": entries,
            "total": len(entries),
            "components": list(PROGRESS_COMPONENTS),
            "combinedPercentage": None,
            "externalRecords": count_external_records(conn),
            "limitations": list(_BASE_LIMITATIONS),
        }


def read_budget_conflicts(
    *, db_path: Path | str, available_weekly_minutes: int | None = None
) -> dict[str, Any]:
    """Compare declared weekly budgets with available time; suggest, never apply.

    Deadlines are reported but never changed: a time shortage is a planning
    conflict, not permission to shorten a goal or move its date.
    """
    if available_weekly_minutes is not None:
        if (
            isinstance(available_weekly_minutes, bool)
            or not isinstance(available_weekly_minutes, int)
            or available_weekly_minutes <= 0
        ):
            raise GoalError("INVALID_BUDGET_INPUT", "每周可用时间必须是正整数分钟。")

    with closing(get_readonly_connection(db_path)) as conn:
        conn.execute("BEGIN")
        goals: list[dict[str, Any]] = []
        for row in list_goal_rows(conn):
            goal_id = str(row["id"])
            status = _lifecycle_status(conn, goal_id)
            if status == "archived":
                continue
            intent = _intent_projection(conn, goal_id)
            goals.append(
                {
                    "goalId": goal_id,
                    "name": intent["name"],
                    "lifecycleStatus": status,
                    "deadline": intent["deadline"],
                    "weeklyBudgetMinutes": intent["weeklyBudgetMinutes"],
                    "intentVersionNo": intent["intentVersionNo"],
                }
            )

    budgeted = [goal for goal in goals if goal["weeklyBudgetMinutes"] is not None]
    unbudgeted = [goal for goal in goals if goal["weeklyBudgetMinutes"] is None]
    committed = sum(int(goal["weeklyBudgetMinutes"]) for goal in budgeted)
    base = {
        "projectionVersion": PROJECTION_VERSION,
        "readOnly": True,
        "goals": goals,
        "budgetedGoals": budgeted,
        "unbudgetedGoals": unbudgeted,
        "committedWeeklyMinutes": committed,
        "availableWeeklyMinutes": available_weekly_minutes,
        "deadlinesUnchanged": True,
        "note": "只给出冲突与建议，不修改任何预算或截止日期。",
    }

    if not budgeted:
        return {
            **base,
            "status": "no_budgeted_goals",
            "conflicts": [],
            "suggestions": ["还没有设置周预算的目标；可先为在推进的目标设一个周预算。"],
        }
    if available_weekly_minutes is None:
        return {
            **base,
            "status": "unknown_available_time",
            "conflicts": [],
            "suggestions": [
                f"当前已承诺每周 {committed} 分钟；补充每周可用时间后才能判断是否冲突。",
            ],
        }
    if committed <= available_weekly_minutes:
        return {
            **base,
            "status": "no_conflict",
            "headroomMinutes": available_weekly_minutes - committed,
            "conflicts": [],
            "suggestions": [],
        }

    overage = committed - available_weekly_minutes
    conflicts = [
        {
            "code": "weekly_budget_exceeds_available_time",
            "committedMinutes": committed,
            "availableMinutes": available_weekly_minutes,
            "overageMinutes": overage,
            "detail": (
                f"{len(budgeted)} 个目标的周预算合计 {committed} 分钟，"
                f"超出每周可用 {available_weekly_minutes} 分钟，多出 {overage} 分钟。"
            ),
            "goalIds": [goal["goalId"] for goal in budgeted],
        }
    ]
    suggestions: list[dict[str, Any]] = []
    for goal in budgeted:
        budget = int(goal["weeklyBudgetMinutes"])
        recommended = int(available_weekly_minutes * budget / committed) if committed else 0
        reduction = budget - recommended
        if reduction <= 0:
            continue
        suggestions.append(
            {
                "code": "reduce_weekly_budget",
                "goalId": goal["goalId"],
                "message": f"把「{goal['name'] or goal['goalId']}」的周预算从 {budget} 分钟减到 {recommended} 分钟（减少 {reduction} 分钟）。",
                "fromMinutes": budget,
                "toMinutes": recommended,
                "reductionMinutes": reduction,
                "deadlineUnchanged": goal["deadline"],
            }
        )
    if budgeted:
        smallest = min(budgeted, key=lambda goal: int(goal["weeklyBudgetMinutes"]))
        suggestions.append(
            {
                "code": "suspend_or_archive",
                "goalId": smallest["goalId"],
                "message": (
                    f"或暂停／归档周预算最小的「{smallest['name'] or smallest['goalId']}」"
                    f"（每周 {smallest['weeklyBudgetMinutes']} 分钟），释放同样时间。"
                ),
                "deadlineUnchanged": smallest["deadline"],
            }
        )
    suggestions.append(
        {
            "code": "raise_available_time",
            "message": (
                f"或把每周可用时间提高到至少 {committed} 分钟；不调整任何目标期限。"
            ),
        }
    )
    return {
        **base,
        "status": "conflict",
        "headroomMinutes": -overage,
        "conflicts": conflicts,
        "suggestions": suggestions,
    }
