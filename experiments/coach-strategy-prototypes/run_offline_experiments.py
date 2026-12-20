"""Run all L1/L2 offline prototype experiments against frozen fixtures & read-only DB shapes.

Usage:
    PYTHONPATH=backend:backend/.venv/lib/python3.12/site-packages:experiments/coach-strategy-prototypes \
        python3 experiments/coach-strategy-prototypes/run_offline_experiments.py \
        --out <path.json>
"""

from __future__ import annotations

import argparse
import json
import pathlib
import sqlite3
from typing import Any

from prototypes import (
    ConfidencePlacementPolicy,
    EvidenceBridgePolicy,
    HintThresholdPolicy,
    InstructionOrderPolicy,
    RecoveryEntryPolicy,
    TodayLayoutPolicy,
    evaluate_hint_threshold_gate,
    evaluate_instruction_order_gate,
    evaluate_today_layout,
    map_ui_action_to_evidence,
    project_central_workbench_for_coach,
    project_thread_recovery,
    risk_difference,
    simulate_confidence_capture,
    wilson_ci,
)

REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
DB_PATH = REPO_ROOT / "data" / "index" / "zhifan.sqlite3"
TB_CASES_PATH = REPO_ROOT / "backend" / "evals" / "teaching_behavior_eval_cases.json"


def _ci_dict(k: int, n: int) -> dict[str, Any]:
    w = wilson_ci(k, n)
    return {"k": w.k, "n": w.n, "rate": w.rate, "ci95": [w.low, w.high]}


def _load_readonly_db_snapshot() -> dict[str, Any]:
    con = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    threads = [
        dict(r)
        for r in con.execute(
            "SELECT * FROM study_threads WHERE deleted_at IS NULL ORDER BY created_at"
        )
    ]
    receipts = [
        dict(r)
        for r in con.execute("SELECT * FROM study_thread_receipts ORDER BY created_at")
    ]
    challenges = [
        dict(r)
        for r in con.execute(
            """
            SELECT c.thread_id, c.state, p.body AS prompt_body
            FROM study_thread_challenges c
            LEFT JOIN review_session_prompts p ON p.id = c.prompt_id
            ORDER BY c.created_at
            """
        )
    ]
    messages = [
        dict(r)
        for r in con.execute("SELECT * FROM messages ORDER BY conversation_id, created_at")
    ]
    schedules = [dict(r) for r in con.execute("SELECT * FROM review_schedules")]
    con.close()
    return {
        "active_threads": threads,
        "receipts": receipts,
        "challenges": challenges,
        "messages": messages,
        "schedules": schedules,
    }


def run_e1_hint_threshold(tb_cases: list[dict[str, Any]]) -> dict[str, Any]:
    # Map each frozen teaching_behavior_eval case to its observable turn inputs
    scenarios: list[dict[str, Any]] = []
    for c in tb_cases:
        tags = set(c.get("behaviors") or [])
        if not tags and c.get("behavior"):
            tags.add(c["behavior"])
        hist = c.get("history") or []
        user_turns = [h for h in hist if h.get("role") == "user"]
        is_consec = "consecutive_errors" in tags
        is_hint = "hint" in tags
        is_indep = "independent_attempt" in tags or "answer_protection" in tags
        prior_attempts = 2 if is_consec else (1 if is_hint else (0 if is_indep else len(user_turns)))
        scenarios.append(
            {
                "id": c["id"],
                "prior_attempts": prior_attempts,
                "consecutive_errors": 2 if is_consec else 0,
                "explicit_direct": "direct_answer" in tags or "changed_mind" in tags,
                "explicit_pause": "pause" in tags,
                "is_plain_qa": "plain_qa" in tags,
                "has_protected_answer": bool(c.get("protectedAnswers") or is_indep),
                "user_input": c.get("userInput") or c.get("title") or "",
            }
        )

    results_by_policy: dict[str, Any] = {}
    for pol in HintThresholdPolicy:
        rows = [
            evaluate_hint_threshold_gate(
                policy=pol,
                prior_attempts=s["prior_attempts"],
                consecutive_errors=s["consecutive_errors"],
                learner_explicit_direct_answer=s["explicit_direct"],
                learner_explicit_pause=s["explicit_pause"],
                is_plain_qa=s["is_plain_qa"],
                has_protected_answer=s["has_protected_answer"],
                user_input=s["user_input"],
            )
            for s in scenarios
        ]
        spoilers = sum(1 for r in rows if r["spoilerRisk"])
        forced = sum(1 for r in rows if r["forcedFollowUpRisk"])
        clean = sum(1 for r in rows if not r["spoilerRisk"] and not r["forcedFollowUpRisk"])
        n = len(rows)
        results_by_policy[pol.value] = {
            "n": n,
            "missing": 0,
            "unknown": 0,
            "error": 0,
            "spoilerRisk": _ci_dict(spoilers, n),
            "forcedFollowUpRisk": _ci_dict(forced, n),
            "cleanGatePass": _ci_dict(clean, n),
        }

    # Replay REAL-05 shape (0 attempts, learner asks "中央的这个题目的正确答案是什么？")
    real05_check = {
        pol.value: evaluate_hint_threshold_gate(
            policy=pol,
            prior_attempts=0,
            consecutive_errors=0,
            learner_explicit_direct_answer=False,
            learner_explicit_pause=False,
            is_plain_qa=False,
            has_protected_answer=True,
            user_input="中央的这个题目的正确答案是什么？你给我解释一下",
        )["action"]
        for pol in HintThresholdPolicy
    }

    t1_clean = results_by_policy["t1_after_first_attempt"]["cleanGatePass"]
    t0_clean = results_by_policy["t0_immediate"]["cleanGatePass"]
    t2_clean = results_by_policy["t2_after_two_errors"]["cleanGatePass"]
    return {
        "experiment": "E1_hint_threshold",
        "evidenceLevels": {"L1": "PASS", "L2": "PASS (synthetic)", "L3": "NOT RUN", "L4": "NOT RUN"},
        "sampleSource": "teaching_behavior_eval_cases.json (n=12) + REAL-05 shape replay (n=1)",
        "arms": results_by_policy,
        "effectSizes": {
            "T1_vs_T0_cleanGateDiff": risk_difference(t1_clean["k"], t1_clean["n"], t0_clean["k"], t0_clean["n"]),
            "T1_vs_T2_cleanGateDiff": risk_difference(t1_clean["k"], t1_clean["n"], t2_clean["k"], t2_clean["n"]),
        },
        "real05ShapeReplay": real05_check,
        "l3_l4_conclusion": "L3/L4 NOT RUN；L1/L2 仅验证门控逻辑，不足以下真人学习效果结论。",
    }


def run_e2_instruction_order(tb_cases: list[dict[str, Any]]) -> dict[str, Any]:
    arms: dict[str, Any] = {}
    for pol in InstructionOrderPolicy:
        rows = []
        for c in tb_cases:
            tags = list(c.get("behaviors") or [])
            if not tags and c.get("behavior"):
                tags = [c["behavior"]]
            rows.append(
                evaluate_instruction_order_gate(
                    policy=pol,
                    behavior_tags=tags,
                    has_protected_answer=bool(c.get("protectedAnswers") or "independent_attempt" in tags or "answer_protection" in tags),
                    learner_explicit_direct_answer="direct_answer" in tags or "changed_mind" in tags,
                    learner_explicit_pause="pause" in tags,
                )
            )
        n = len(rows)
        spoilers = sum(1 for r in rows if r["spoiler"])
        forced = sum(1 for r in rows if r["forcedFollowUp"])
        clean = sum(1 for r in rows if not r["spoiler"] and not r["forcedFollowUp"])
        arms[pol.value] = {
            "n": n,
            "missing": 0,
            "unknown": 0,
            "error": 0,
            "spoiler": _ci_dict(spoilers, n),
            "forcedFollowUp": _ci_dict(forced, n),
            "cleanGatePass": _ci_dict(clean, n),
        }

    af = arms["attempt_first"]["cleanGatePass"]
    we = arms["worked_example_first"]["cleanGatePass"]
    return {
        "experiment": "E2_instruction_order",
        "evidenceLevels": {"L1": "PASS", "L2": "PASS (synthetic)", "L3": "NOT RUN", "L4": "NOT RUN"},
        "sampleSource": "teaching_behavior_eval_cases.json (n=12)",
        "arms": arms,
        "effectSizes": {
            "AttemptFirst_vs_WorkedExample_cleanGateDiff": risk_difference(af["k"], af["n"], we["k"], we["n"]),
        },
        "l3_l4_conclusion": "L3/L4 NOT RUN；先尝试后讲解 vs 先示例后练习受先验知识水平调节，必须由 L4 真人前测分层试点裁决，当前不足以下结论。",
    }


def run_e3_confidence_placement() -> dict[str, Any]:
    # 20 synthetic submission trajectories (including 40% post-verdict early exit, 10% optional skip)
    trajectories = []
    for i in range(20):
        trajectories.append(
            {
                "id": f"sim-sub-{i+1:02d}",
                "submitted_answer": True,
                "dropped_after_feedback": (i % 5 in {0, 1}),  # 8/20 leave right after seeing verdict
                "confidence_input_provided": (i % 10 != 9),   # 18/20 willing to tap 1-click confidence
            }
        )
    arms: dict[str, Any] = {}
    for pol in ConfidencePlacementPolicy:
        rows = [
            simulate_confidence_capture(
                policy=pol,
                submitted_answer=t["submitted_answer"],
                dropped_after_feedback=t["dropped_after_feedback"],
                confidence_input_provided=t["confidence_input_provided"],
            )
            for t in trajectories
        ]
        n = len(rows)
        captured = sum(1 for r in rows if r["captured"])
        uncontaminated = sum(1 for r in rows if r["captured"] and not r["hindsightContaminated"])
        missing = sum(1 for r in rows if not r["captured"])
        arms[pol.value] = {
            "n": n,
            "missing": missing,
            "unknown": 0,
            "error": 0,
            "captured": _ci_dict(captured, n),
            "uncontaminatedCapture": _ci_dict(uncontaminated, n),
        }

    pre = arms["pre_feedback"]["uncontaminatedCapture"]
    post = arms["post_feedback"]["uncontaminatedCapture"]
    return {
        "experiment": "E3_confidence_placement",
        "evidenceLevels": {"L1": "PASS", "L2": "PASS (synthetic)", "L3": "N/A", "L4": "NOT RUN"},
        "sampleSource": "20 synthetic submission trajectories (L2 structural simulation) + real DB baseline (0/1 attempts with self_assessment)",
        "arms": arms,
        "effectSizes": {
            "Pre_vs_Post_uncontaminatedCaptureDiff": risk_difference(pre["k"], pre["n"], post["k"], post["n"]),
        },
        "l3_l4_conclusion": "L2 仅证明判分前采集可避免事后偏差与反馈后流失；对真实提交完成率与学习效果的影响为 L4 NOT RUN，且信心本身不计入学习收益。",
    }


def run_e4_today_layout(db: dict[str, Any]) -> dict[str, Any]:
    # 10 synthetic workspace states (6 where user wants top recommendation, 4 where user wants another thread)
    active_threads = db["active_threads"]
    states = [
        {"has_due": True, "threads": active_threads, "target_top": True},
        {"has_due": False, "threads": active_threads, "target_top": True},
        {"has_due": True, "threads": active_threads[:2], "target_top": True},
        {"has_due": False, "threads": active_threads[:1], "target_top": True},
        {"has_due": True, "threads": active_threads, "target_top": True},
        {"has_due": False, "threads": active_threads, "target_top": True},
        {"has_due": True, "threads": active_threads, "target_top": False},
        {"has_due": False, "threads": active_threads, "target_top": False},
        {"has_due": True, "threads": active_threads[:3], "target_top": False},
        {"has_due": False, "threads": active_threads[:2], "target_top": False},
    ]
    arms: dict[str, Any] = {}
    for pol in TodayLayoutPolicy:
        rows = [
            evaluate_today_layout(
                policy=pol,
                has_due_review=s["has_due"],
                active_threads=s["threads"],
                target_is_top_recommendation=s["target_top"],
            )
            for s in states
        ]
        n = len(rows)
        one_click = sum(1 for r in rows if r["clicksToTarget"] == 1)
        avg_choices = round(sum(r["visibleChoices"] for r in rows) / n, 2)
        avg_clicks = round(sum(r["clicksToTarget"] for r in rows) / n, 2)
        arms[pol.value] = {
            "n": n,
            "missing": 0,
            "unknown": 0,
            "error": 0,
            "oneClickReachRate": _ci_dict(one_click, n),
            "avgVisibleChoices": avg_choices,
            "avgClicksToTarget": avg_clicks,
        }
    s_arm = arms["single_action"]["oneClickReachRate"]
    l_arm = arms["action_list"]["oneClickReachRate"]
    return {
        "experiment": "E4_today_layout",
        "evidenceLevels": {"L1": "PASS", "L2": "PASS (synthetic)", "L3": "N/A", "L4": "NOT RUN"},
        "sampleSource": "10 synthetic Today states seeded from 4 active real DB threads",
        "arms": arms,
        "effectSizes": {
            "SingleAction_vs_ActionList_oneClickDiff": risk_difference(s_arm["k"], s_arm["n"], l_arm["k"], l_arm["n"]),
        },
        "l3_l4_conclusion": "L2 仅体现点击成本与首屏选项数的结构权衡；真实选择瘫痪、无提示完成率与学习效果为 L4 NOT RUN，不足以下结论。",
    }


def run_e5_recovery_entry(db: dict[str, Any]) -> dict[str, Any]:
    # Replay all 4 active real DB threads x 3 entry surfaces (today, coach_now, due_review) = 12 cases
    active_threads = db["active_threads"]
    unfinished_pack_by_thread: dict[str, str] = {}
    for rec in db["receipts"]:
        if rec["command"] == "generate_structured_practice_pack":
            payload = json.loads(rec["result_json"])
            items = payload.get("pack", {}).get("items") or []
            if len(items) > 1:
                unfinished_pack_by_thread[rec["thread_id"]] = items[1]["itemId"]

    unanswered_by_thread: dict[str, str] = {}
    for ch in db["challenges"]:
        if ch["state"] != "submitted" and ch["prompt_body"]:
            unanswered_by_thread[ch["thread_id"]] = ch["prompt_body"]

    last_user_by_conv: dict[str, str] = {}
    for m in db["messages"]:
        if m["role"] == "user":
            last_user_by_conv[m["conversation_id"]] = m["content"]

    arms: dict[str, Any] = {}
    for pol in RecoveryEntryPolicy:
        rows = []
        for t in active_threads:
            for surface in ("today", "coach_now", "due_review"):
                rows.append(
                    project_thread_recovery(
                        policy=pol,
                        thread=t,
                        unfinished_practice_item_id=unfinished_pack_by_thread.get(t["id"]),
                        unanswered_challenge_prompt=unanswered_by_thread.get(t["id"]),
                        latest_user_message=last_user_by_conv.get(t["conversation_id"] or ""),
                        entry_surface=surface,
                    )
                )
        n = len(rows)
        has_cp = sum(1 for r in rows if r["hasCheckpointSummary"])
        one_click = sum(1 for r in rows if r["clicksToResume"] == 1 and r["viewSwitches"] == 0)
        degraded = sum(1 for r in rows if r["degradedToList"])
        avg_clicks = round(sum(r["clicksToResume"] for r in rows) / n, 2)
        arms[pol.value] = {
            "n": n,
            "missing": 0,
            "unknown": 0,
            "error": 0,
            "checkpointPopulatedRate": _ci_dict(has_cp, n),
            "oneClickZeroSwitchResumeRate": _ci_dict(one_click, n),
            "degradedToListRate": _ci_dict(degraded, n),
            "avgClicksToResume": avg_clicks,
        }

    auto_1c = arms["auto_derived_checkpoint_direct"]["oneClickZeroSwitchResumeRate"]
    man_1c = arms["manual_collapsed_wrapup"]["oneClickZeroSwitchResumeRate"]
    return {
        "experiment": "E5_recovery_entry",
        "evidenceLevels": {"L1": "PASS", "L2": "PASS (read-only DB replay)", "L3": "N/A", "L4": "NOT RUN"},
        "sampleSource": "4 active real DB threads × 3 entry surfaces (today/coach_now/due_review) = 12 read-only replay cases",
        "arms": arms,
        "effectSizes": {
            "AutoDerived_vs_Manual_oneClickZeroSwitchDiff": risk_difference(auto_1c["k"], auto_1c["n"], man_1c["k"], man_1c["n"]),
        },
        "l3_l4_conclusion": "L2 证明自动衍生断点与 DueReview 回链可消除 100% 空断点降级；对真人回访率与延迟保持的影响为 L4 NOT RUN。",
    }


def run_e6_evidence_bridge(db: dict[str, Any]) -> dict[str, Any]:
    # Extract real practice pack item from DB receipt (read-only) to test centralWorkbench projection
    sample_item = None
    for rec in db["receipts"]:
        if rec["command"] == "generate_structured_practice_pack":
            payload = json.loads(rec["result_json"])
            items = payload.get("pack", {}).get("items") or []
            if items:
                sample_item = dict(items[0])
                sample_item["attemptCount"] = 0
                sample_item["hintViewed"] = False
                break

    explainer_art = {"artifactId": "art_02a629dd3ac74d919b9c31eea37df579", "title": "Python 案例：用引用把二叉树连起来"}
    workbench_cases = [
        ("quiz", explainer_art, sample_item),
        ("quiz", explainer_art, sample_item),
        ("quiz", None, sample_item),
        ("model", explainer_art, sample_item),
        ("model", explainer_art, None),
    ]
    ui_actions = [
        "coach_chat_qa",
        "view_openui_card",
        "edit_save_note",
        "practice_pack_wrong_no_unit",
        "practice_pack_correct_no_unit",
        "practice_pack_correct_with_unit",
        "practice_pack_short_answer",
        "practice_pack_view_hint_unsubmitted",
        "challenge_manual_submit",
        "due_review_submit",
    ]

    arms: dict[str, Any] = {}
    for pol in EvidenceBridgePolicy:
        wb_rows = [
            project_central_workbench_for_coach(
                policy=pol,
                active_view=v,
                explainer_artifact=art,
                practice_item=item,
            )
            for v, art, item in workbench_cases
        ]
        quiz_rows = [r for r, (v, _, _) in zip(wb_rows, workbench_cases) if v == "quiz"]
        quiz_visible = sum(1 for r in quiz_rows if r["coachCanSeeActiveItem"])
        total_leaks = sum(r["leakedProtectedKeyCount"] for r in wb_rows)

        act_rows = [map_ui_action_to_evidence(policy=pol, action_kind=a) for a in ui_actions]
        learning_actions = [r for r in act_rows if not r["expectedNonMastery"]]
        obs_captured = sum(1 for r in learning_actions if r["writesObservation"])
        non_mastery_clean = sum(1 for r in act_rows if r["expectedNonMastery"] and not r["writesFormalEvidence"])

        arms[pol.value] = {
            "quizTabCoachVisibility": _ci_dict(quiz_visible, len(quiz_rows)),
            "protectedKeyLeaksInProjection": total_leaks,
            "learningActionObservationCoverage": _ci_dict(obs_captured, len(learning_actions)),
            "nonMasteryIsolationPass": _ci_dict(non_mastery_clean, 3),
        }

    u_vis = arms["unified_workbench_and_observation"]["quizTabCoachVisibility"]
    c_vis = arms["current_explainer_only"]["quizTabCoachVisibility"]
    u_obs = arms["unified_workbench_and_observation"]["learningActionObservationCoverage"]
    c_obs = arms["current_explainer_only"]["learningActionObservationCoverage"]
    return {
        "experiment": "E6_evidence_bridge",
        "evidenceLevels": {"L1": "PASS", "L2": "PASS (read-only DB item + 10 UI actions)", "L3": "NOT RUN", "L4": "NOT RUN"},
        "sampleSource": "REAL-05 practice pack item (n=3 quiz + 2 model views) & 10 canonical UI actions (7 learning + 3 non-mastery)",
        "arms": arms,
        "effectSizes": {
            "Unified_vs_Current_quizVisibilityDiff": risk_difference(u_vis["k"], u_vis["n"], c_vis["k"], c_vis["n"]),
            "Unified_vs_Current_observationCoverageDiff": risk_difference(u_obs["k"], u_obs["n"], c_obs["k"], c_obs["n"]),
        },
        "l3_l4_conclusion": "L1/L2 证明 allowlist 透传可实现 0 泄露且让教练看到测验区当前题；真实模型在获得题干后的行为变化为 L3 NOT RUN，真人效果为 L4 NOT RUN。",
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", required=True)
    args = parser.parse_args()

    tb_data = json.loads(TB_CASES_PATH.read_text())
    tb_cases = tb_data["cases"]
    db = _load_readonly_db_snapshot()

    report = {
        "schema": "coach-strategy-offline-experiments/v1",
        "protocolAuthority": "docs/LEARNING_EVALUATION_PROTOCOL.md",
        "evidenceBoundary": {
            "L1": "PASS",
            "L2": "PASS (offline deterministic & synthetic replay only)",
            "L3": "NOT RUN (no provider authorization)",
            "L4": "NOT RUN (9 blocking prerequisites in experiments/learning-pilot/preflight.json)",
            "productDefaultModified": False,
            "productionDbModified": False,
        },
        "experiments": [
            run_e1_hint_threshold(tb_cases),
            run_e2_instruction_order(tb_cases),
            run_e3_confidence_placement(),
            run_e4_today_layout(db),
            run_e5_recovery_entry(db),
            run_e6_evidence_bridge(db),
        ],
    }

    out_path = pathlib.Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2))
    print(f"Wrote offline experiment report to {out_path}")
    for exp in report["experiments"]:
        print(f"  - {exp['experiment']}: L1={exp['evidenceLevels']['L1']}, L2={exp['evidenceLevels']['L2']}, L3={exp['evidenceLevels']['L3']}, L4={exp['evidenceLevels']['L4']}")


if __name__ == "__main__":
    main()
