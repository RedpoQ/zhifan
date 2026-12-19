#!/usr/bin/env python3
"""Facilitator-only offline learning-pilot forms, CSV validation and scoring.

This tool freezes four question forms, validates de-identified CSV records,
computes descriptive pre/post/delayed/transfer results and rehearses grouping,
form issuing, blind scoring, absence handling and recomputation with synthetic
records only. It never recruits or collects real participants, never calls a
model, never uploads data and never executes participant input. Participant
code-like strings only reach strict ``0``/``1`` checks and are rejected as
invalid scores.

Real learning-effect data is NOT RUN. Before any recruitment, two independent
reviewers must check every item and rubric, complete the small-sample
difficulty check and freeze the study plan in
``docs/architecture/LEARNING_METRICS.md``.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import math
import statistics
import sys
from collections import defaultdict
from collections.abc import Iterable, Mapping
from datetime import datetime
from pathlib import Path

SCHEMA_VERSION = "learning-pilot-1"
SCORING_VERSION = "pilot-rubric-1"
REHEARSAL_SCHEMA = "learning-pilot-rehearsal-1"
PREFLIGHT_SCHEMA = "learning-pilot-preflight-1"
PHASES = ("pre", "post", "d7", "fork")
ARMS = ("A", "B")
GROUPING_SEED = "learning-pilot-1011-v1"
REQUIRED_REVIEWERS = 2
TIME_BUDGET_MINUTES = 30
FIELDS = (
    "participant",
    "arm",
    "phase",
    "utc",
    "minutes",
    "item",
    "first",
    "unaided",
    "unseen",
    "answer",
    "reason",
)
BLIND_FIELDS = tuple(field for field in FIELDS if field != "arm")
ELIGIBILITY_FIELDS = ("first", "unaided", "unseen")
SCORE_FIELDS = ("answer", "reason")
DELAY_HOURS = 168
MIN_REPORTABLE_N = 5
REAL_LEARNING_EFFECT = "NOT RUN"
SUMMARY_METRICS = (
    "pre",
    "post",
    "d7",
    "fork",
    "fork_solution",
    "fork_reason",
    "gain",
    "retained_gain",
    "change_since_post",
    "gain_hour",
)

FORMS: dict[str, tuple[tuple[str, str], ...]] = {
    "pre": (
        ("a=[1]; b=a; b.append(2)", "[1, 2]"),
        ("a=[1]; b=a.copy(); b.append(2)", "[1]"),
        ("a=[[1]]; b=a.copy(); b[0].append(2)", "[[1, 2]]"),
        ("a=[[1]]; b=a.copy(); b[0]=[2]", "[[1]]"),
        ("a=[[1]]; b=a; b=[[2]]", "[[1]]"),
    ),
    "post": (
        ("a=[[3]]; b=list(a); b[0]+=[4]", "[[3, 4]]"),
        ("a=[3]; b=a; b[0]=4", "[4]"),
        ("a=[[3]]; b=list(a); b.clear()", "[[3]]"),
        ("a=[[3]]; b=a; b=[]", "[[3]]"),
        ("a=[[3]]; b=list(a); b[0]=[]", "[[3]]"),
    ),
    "d7": (
        ("a=[[8]]; b=a[:]; b[0]=[9]", "[[8]]"),
        ("a=[8]; b=a; b.clear()", "[]"),
        ("a=[[8]]; b=a[:]; b[0].clear()", "[[]]"),
        ("a=[8]; b=a[:]; b[0]=9", "[8]"),
        ("a=[8]; b=a; b=[9]", "[8]"),
    ),
    "fork": (
        (
            "编辑器保留旧项目，编辑副本时给内部标签列表加标签，旧项目也变了。解释并修复。",
            "共享可变子对象；独立复制标签",
        ),
        (
            "购物车快照只需支持向外层增加商品，已有商品不可变。怎样防止快照跟着变化，为什么？",
            "复制外层即可；新增只修改外层",
        ),
        (
            "表格由 [[0]*3]*2 建立，修改一格后两行都变化。怎样修复并解释？",
            "同一行被重复引用；每行分别构造",
        ),
    ),
}


class PilotInputError(ValueError):
    """A CSV or analysis input violates the frozen pilot contract."""


def _canonical_json(payload: object) -> str:
    return json.dumps(
        payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )


def freeze_version() -> str:
    payload = {
        "schema_version": SCHEMA_VERSION,
        "scoring_version": SCORING_VERSION,
        "delay_hours": DELAY_HOURS,
        "min_reportable_n": MIN_REPORTABLE_N,
        "rubric": _rubric_body(),
        "protocol": protocol_text(),
    }
    return hashlib.sha256(_canonical_json(payload).encode("utf-8")).hexdigest()


def render_form(phase: str) -> str:
    header = "" if phase == "fork" else "逐题写出执行后 a 的值并解释原因。\n"
    lines = [f"{index}. {prompt}" for index, (prompt, _) in enumerate(FORMS[phase], 1)]
    return header + "\n".join(lines) + "\n"


def _rubric_body() -> dict[str, object]:
    return {
        "schema_version": SCHEMA_VERSION,
        "scoring_version": SCORING_VERSION,
        "real_learning_effect": REAL_LEARNING_EFFECT,
        "independent_review_required": True,
        "independent_review_note": (
            "正式招募前须由两名未参与出题的独立审题者逐题审题并做小样难度检查；"
            "审核前不得发卷或冻结招募样本。"
        ),
        "review_gate": {
            "required_independent_reviewers": REQUIRED_REVIEWERS,
            "reviewers_must_be_independent_of_item_authors": True,
            "required_item_checks": [
                "范围",
                "认知操作",
                "题数",
                "分值",
                "rubric",
                "难度层级",
            ],
            "requires_unanimous_agreement": True,
            "requires_small_sample_difficulty_check": True,
            "status": "NOT RUN",
        },
        "conditions": {
            "same_material": True,
            "same_model_and_version": True,
            "time_budget_minutes": TIME_BUDGET_MINUTES,
            "provider_calls_authorized": 0,
            "provider_calls_made": 0,
        },
        "consent_and_withdrawal": (
            "采集前取得知情同意；可随时无惩罚退出，停止采集并按选择删除或导出后删除；"
            "缺失不追问、不回填、不填零。"
        ),
        "anonymity": (
            "记录只用化名或匿名编号；真实身份/联系方式单独保管，不进入产品库或 CSV。"
        ),
        "blind_scoring": (
            "评分者看不到组别；评分冻结后才可解除盲法；分歧复核，无法判定留空。"
        ),
        "answer_context_isolation": (
            "主持人答案、rubric 与正式题卷不得进入教练上下文或产品数据。"
        ),
        "delay_window_hours": DELAY_HOURS,
        "min_reportable_n": MIN_REPORTABLE_N,
        "scoring": {
            "answer": "0/1 或留空；留空为无效记录，不按 0 分处理",
            "reason": "0/1 或留空；留空为无效记录，不按 0 分处理",
            "phase_score": "sum(answer + reason) / (2 * item_count) * 100",
            "fork_note": "迁移题 answer 评价解决方案，reason 评价机制理由，分别计 0/1",
        },
        "eligibility": {
            "first": "首次作答必须为 1",
            "unaided": "无辅助独立作答必须为 1",
            "unseen": "题目未在训练中曝光必须为 1",
            "missing": "缺失不填零；阶段题项不完整时该阶段分数为空",
            "zero_minutes": "有效学习分钟为 0 时不计算每有效小时收益",
            "delay": "d7 与 fork 距 post 至少 168 小时才计入",
        },
        "forms": {
            phase: {
                "item_count": len(items),
                "max_score": 100,
                "items": [
                    {
                        "item": index,
                        "prompt": prompt,
                        "expected": expected,
                        "criterion": (
                            f"答案/解决方案参考：{expected}；"
                            "answer 与 reason 各 0/1，理由须说明外层重绑定、"
                            "共享内层或原地修改等机制"
                        ),
                    }
                    for index, (prompt, expected) in enumerate(items, 1)
                ],
            }
            for phase, items in FORMS.items()
        },
    }


def rubric() -> dict[str, object]:
    return {**_rubric_body(), "freeze_version": freeze_version()}


def _incomplete_prerequisites() -> list[dict[str, object]]:
    return [
        {
            "id": "independent_item_review",
            "requirement": (
                "两名未参与出题的独立审题者逐题审查范围、认知操作、题数、分值、"
                "rubric 与难度层级，全部一致通过"
            ),
            "status": "NOT RUN",
            "blocking": True,
        },
        {
            "id": "small_sample_difficulty_check",
            "requirement": "招募前完成并记录小样难度检查；未完成或未通过不得发卷",
            "status": "NOT RUN",
            "blocking": True,
        },
        {
            "id": "preregistered_freeze_signoff",
            "requirement": (
                "题卷、rubric、freeze_version、协议与预注册分析计划在招募前由"
                "协调者与产品负责人确认并冻结"
            ),
            "status": "NOT RUN",
            "blocking": True,
        },
        {
            "id": "consent_and_withdrawal",
            "requirement": (
                "知情同意与无惩罚退出/删除流程获批并对参与者执行；退出后停止采集、"
                "不影响已同意的匿名汇总，且不回填缺失"
            ),
            "status": "NOT RUN",
            "blocking": True,
        },
        {
            "id": "anonymous_record_lifecycle",
            "requirement": (
                "匿名记录与身份映射分离；本机研究数据目录、导出与删除演练获批，"
                "不复用正式学习库"
            ),
            "status": "NOT RUN",
            "blocking": True,
        },
        {
            "id": "blind_scoring_operations",
            "requirement": (
                "确定盲评评分者、分歧复核者与评分冻结后解盲流程；"
                "评分前组别对评分者隐藏"
            ),
            "status": "NOT RUN",
            "blocking": True,
        },
        {
            "id": "same_conditions_model_authorization",
            "requirement": (
                "A/B 同资料、同模型与版本、同一 30 分钟时间预算；"
                "真实 Provider 若使用须另行授权账户、数据与上限"
            ),
            "status": "NOT RUN",
            "blocking": True,
        },
        {
            "id": "real_delay_retention_window",
            "requirement": (
                "真实延迟保持须实际经过至少 168 小时；模拟时间戳不计入真实保持"
            ),
            "status": "NOT RUN",
            "blocking": True,
        },
        {
            "id": "human_learning_effect",
            "requirement": "真人学习效果须真实招募、采集与独立审阅；本轮为 NOT RUN",
            "status": "NOT RUN",
            "blocking": True,
        },
    ]


def _json_text(payload: object) -> str:
    return json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def _forms_exclude_answers() -> bool:
    for phase in PHASES:
        text = render_form(phase)
        item_lines = [line for line in text.splitlines() if line[:1].isdigit()]
        if len(item_lines) != len(FORMS[phase]):
            return False
        for index, (prompt, _expected) in enumerate(FORMS[phase], 1):
            if f"{index}. {prompt}" not in item_lines:
                return False
        for forbidden in ("答案/解决方案参考", "rubric", "expected"):
            if forbidden in text:
                return False
    return True


def preflight() -> dict[str, object]:
    incomplete = _incomplete_prerequisites()
    forms_excluded = _forms_exclude_answers()
    return {
        "schema": PREFLIGHT_SCHEMA,
        "real_learning_effect": REAL_LEARNING_EFFECT,
        "ready_for_recruitment": False,
        "same_conditions": {
            "material": "A/B 使用同一资料与同一冻结题卷",
            "model": (
                "A/B 使用同一模型与版本；准备与演练不选择也不调用 Provider"
            ),
            "time_budget_minutes": TIME_BUDGET_MINUTES,
            "active_minutes_source": "仅 post 阶段记录实际有效主动学习分钟",
            "provider_calls_authorized": 0,
            "provider_calls_made": 0,
        },
        "review_gate": {
            "required_independent_reviewers": REQUIRED_REVIEWERS,
            "reviewers_must_be_independent_of_item_authors": True,
            "required_item_checks": [
                "范围",
                "认知操作",
                "题数",
                "分值",
                "rubric",
                "难度层级",
            ],
            "requires_unanimous_agreement": True,
            "requires_small_sample_difficulty_check": True,
            "status": "NOT RUN",
        },
        "consent_and_withdrawal": {
            "informed_consent_required_before_collection": True,
            "withdrawal_anytime_without_penalty": True,
            "on_exit": (
                "立即停止采集；按参与者选择导出后删除或直接删除；"
                "不追问原因细节、不回填缺失"
            ),
            "status": "NOT RUN",
        },
        "anonymous_records": {
            "participant_id": (
                "化名或匿名编号，不含真实姓名、联系方式、学校、雇主或精确地址"
            ),
            "separate_identity_mapping": (
                "如需联系信息，单独保存在协调者位置，不进入产品数据库或 CSV"
            ),
            "csv_fields": list(FIELDS),
            "status": "NOT RUN",
        },
        "blind_scoring": {
            "scorer_sees_arm": False,
            "reveal_after_scoring_frozen": True,
            "disagreement_review": "分歧复核；无法判定留空，不填零",
            "seed": GROUPING_SEED,
            "status": "NOT RUN",
        },
        "answer_context_isolation": {
            "answers_rubric_and_forms_excluded_from_coach_context": True,
            "forms_exclude_expected_answers": forms_excluded,
            "tool_reads_product_data": False,
            "tool_imports_agent_or_prompt": False,
            "executes_participant_input": False,
            "status": "PASS" if forms_excluded else "FAIL",
        },
        "tool_checks": {
            "frozen_forms_and_rubric_available": True,
            "anonymous_csv_template_available": True,
            "blind_scoring_sheet_rehearsed": True,
            "synthetic_rehearsal_available": True,
            "recruitment_performed": False,
            "real_user_data_read": False,
        },
        "incomplete_prerequisites": incomplete,
        "launch_blockers": [str(item["id"]) for item in incomplete],
    }


def assign_arms(
    pre_scores: Mapping[str, float], *, seed: str = GROUPING_SEED
) -> dict[str, object]:
    if not pre_scores:
        raise PilotInputError("grouping requires at least one participant")
    strata: dict[float, list[str]] = defaultdict(list)
    seen_participants: set[str] = set()
    for raw_participant, raw_score in pre_scores.items():
        participant = str(raw_participant).strip()
        if not participant:
            raise PilotInputError("grouping participant is empty")
        if participant in seen_participants:
            raise PilotInputError("grouping participant is duplicated")
        seen_participants.add(participant)
        if isinstance(raw_score, bool) or not isinstance(raw_score, (int, float)):
            raise PilotInputError(f"pre score for {participant} is not numeric")
        score = float(raw_score)
        if not math.isfinite(score) or score < 0 or score > 100:
            raise PilotInputError(
                f"pre score for {participant} must satisfy 0 <= score <= 100"
            )
        strata[score].append(participant)
    assignments: dict[str, str] = {}
    strata_report: dict[str, dict[str, object]] = {}
    for score in sorted(strata):
        members = sorted(
            strata[score],
            key=lambda name: hashlib.sha256(
                f"{seed}:{score:g}:{name}".encode()
            ).hexdigest(),
        )
        offset = int(
            hashlib.sha256(f"{seed}:offset:{score:g}".encode()).hexdigest()[:2],
            16,
        ) % 2
        for index, member in enumerate(members):
            assignments[member] = ARMS[(index + offset) % 2]
        counts = {
            arm: [assignments[name] for name in members].count(arm)
            for arm in ARMS
        }
        strata_report[f"{score:g}"] = {
            "participants": members,
            "armCounts": counts,
        }
    return {
        "seed": seed,
        "assignments": dict(sorted(assignments.items())),
        "strata": strata_report,
    }


def build_blind_sheet(
    rows: Iterable[Mapping[str, str]], *, seed: str = GROUPING_SEED
) -> tuple[list[dict[str, str]], dict[str, dict[str, str]]]:
    materialized = [dict(row) for row in rows]
    mapping: dict[str, dict[str, str]] = {}
    participant_to_blind: dict[str, str] = {}
    for row in materialized:
        participant = row["participant"]
        arm = row.get("arm")
        if arm not in ARMS:
            raise PilotInputError(f"blind sheet arm must be A or B: {participant}")
        if participant not in participant_to_blind:
            blind_id = "blind-" + hashlib.sha256(
                f"{seed}:blind:{participant}".encode()
            ).hexdigest()[:12]
            participant_to_blind[participant] = blind_id
            mapping[blind_id] = {"participant": participant, "arm": arm}
        elif mapping[participant_to_blind[participant]]["arm"] != arm:
            raise PilotInputError(f"participant {participant} has inconsistent arm")
    blind_rows: list[dict[str, str]] = []
    for row in materialized:
        blind_row = {
            field: participant_to_blind[row["participant"]]
            if field == "participant"
            else row[field]
            for field in BLIND_FIELDS
        }
        blind_rows.append(blind_row)
    return blind_rows, dict(sorted(mapping.items()))


def blind_mapping_digest(mapping: Mapping[str, Mapping[str, str]]) -> str:
    return hashlib.sha256(_canonical_json(mapping).encode("utf-8")).hexdigest()


def unblind_rows(
    blind_rows: Iterable[Mapping[str, str]], mapping: Mapping[str, Mapping[str, str]]
) -> list[dict[str, str]]:
    restored: list[dict[str, str]] = []
    for row in blind_rows:
        if set(row) != set(BLIND_FIELDS):
            raise PilotInputError("blind row fields do not match blind template")
        info = mapping.get(row["participant"])
        if info is None:
            raise PilotInputError(
                f"blind participant {row['participant']} is missing from mapping"
            )
        arm = info.get("arm")
        participant = info.get("participant")
        if arm not in ARMS or not participant:
            raise PilotInputError("blind mapping entry is invalid")
        restored.append(
            {
                "participant": participant,
                "arm": arm,
                "phase": row["phase"],
                "utc": row["utc"],
                "minutes": row["minutes"],
                "item": row["item"],
                "first": row["first"],
                "unaided": row["unaided"],
                "unseen": row["unseen"],
                "answer": row["answer"],
                "reason": row["reason"],
            }
        )
    return restored


def protocol_text() -> str:
    blockers = "\n".join(
        f"- [ ] {item['id']}：{item['requirement']}（{item['status']}）"
        for item in _incomplete_prerequisites()
    )
    return (
        "# 知返离线学习成效试点协议（NOT RUN）\n\n"
        "真实学习收益：NOT RUN。当前仅有冻结题卷、合成数据自检、离线评分工具与"
        "合成演练；尚未独立审题、尚未招募参与者、尚未收集真人数据。\n\n"
        "## 正式使用前置（启动前清单，全部完成后才可招募）\n\n"
        "- 正式招募前须由两名未参与出题的独立审题者逐题审题，检查范围、"
        "认知操作、题数、分值、rubric 与难度层级，并完成小样难度检查；"
        "两人对全部题目与难度层级判断一致才通过，任一项未完成或分歧即阻断发卷。\n"
        "- 题卷、rubric、冻结版本标识与预注册分析计划须在招募前冻结；"
        "不得根据作答结果事后改题或改判。\n"
        "- 采集前取得知情同意；参与者可随时无惩罚退出，停止采集并按选择删除或"
        "导出后删除，不追问原因、不回填、不把缺失填零。\n"
        "- 记录只用化名或匿名编号；真实身份与联系方式单独保管，不进入产品库、"
        "CSV 或报告；仅保留匿名汇总时须在同意说明中预先说明。\n"
        "- 评分者对组别盲评，评分冻结后才解除盲法；分歧复核，无法判定留空而不填零。\n"
        "- 主持人的答案、评分依据与正式题卷不得进入教练上下文；"
        "不执行参与者输入的代码，不调用模型，不上传数据。\n"
        "- 模拟时间戳只验证记录校验，不得当作真实保持；真实延迟保持须实际经过"
        "至少 168 小时并单独测量。\n\n"
        "未完成正式前置：\n\n"
        f"{blockers}\n\n"
        "## 分组与评分\n\n"
        "- A/B 两组使用同资料、同模型与版本和同一 30 分钟时间预算，"
        "记录实际有效主动分钟；真实 Provider 若使用须另行授权。\n"
        "- 按前测分层随机分组，层内均分；组别对评分者隐藏，评分者对组别盲评。\n"
        "- 每题先收首次原答再反馈；提示、参考或协助后作答的题目 unaided 记 0，"
        "按 assisted 排除，不计入独立后测；每题 answer 与 reason 分别计 0/1，"
        "迁移题分别评价解决方案和理由；分歧复核，无法判定留空而不填零。\n"
        "- 去标识 CSV 每人每题一行：participant 用化名，arm 为 A/B，"
        "phase 为 pre/post/d7/fork，utc 为带时区时间，minutes 仅 post 填有效学习分钟，"
        "其他阶段填 0；first、unaided、unseen 仅在确认时填 1；"
        "answer、reason 填 0/1 或留空。\n"
        "- 距后测至少 168 小时的延迟窗口才计入 d7/fork；缺失不填零，"
        "零有效分钟不计算每有效小时收益，少于 5 人不汇总中位数、不作因果结论。\n\n"
        "## 运行\n\n"
        "1. `python scripts/learning_pilot.py check` 验证 15 道固定代码题输出、"
        "延迟边界与合成拒绝路径。\n"
        "2. `python scripts/learning_pilot.py freeze <dir>` 生成四套题、rubric、"
        "CSV 模板、协议、启动前清单与冻结 hash。\n"
        "3. `python scripts/learning_pilot.py rehearse <dir>` 用合成记录演练分组、"
        "发卷、盲评、提示/退出/缺失处理与结果复算，写出报告和清单。\n"
        "4. `python scripts/learning_pilot.py analyze <records.csv>` "
        "输出逐人与分组统计 JSON。\n"
    )


def freeze(output_dir: str | Path, *, force: bool = False) -> dict[str, object]:
    directory = Path(output_dir)
    if directory.exists() and any(directory.iterdir()) and not force:
        raise PilotInputError(
            f"refusing to overwrite frozen artifacts in {directory}; "
            "pass --force only before recruitment"
        )
    directory.mkdir(parents=True, exist_ok=True)
    rehearsal_rows, rehearsal_report = _build_rehearsal()
    artifacts = {
        "pre.txt": render_form("pre"),
        "post.txt": render_form("post"),
        "d7.txt": render_form("d7"),
        "fork.txt": render_form("fork"),
        "empty.csv": ",".join(FIELDS) + "\n",
        "rubric.json": (
            json.dumps(rubric(), ensure_ascii=False, indent=2, sort_keys=True) + "\n"
        ),
        "protocol.md": protocol_text(),
        "preflight.json": _json_text(preflight()),
        "rehearsal-records.csv": _records_csv_text(rehearsal_rows),
        "rehearsal-report.json": _json_text(rehearsal_report),
    }
    hashes: dict[str, str] = {}
    for name, text in artifacts.items():
        (directory / name).write_text(text, encoding="utf-8")
        hashes[name] = hashlib.sha256(text.encode("utf-8")).hexdigest()
    (directory / "freeze.sha256").write_text(
        "".join(f"{hashes[name]}  {name}\n" for name in sorted(hashes)),
        encoding="utf-8",
    )
    manifest: dict[str, object] = {
        "schema_version": SCHEMA_VERSION,
        "scoring_version": SCORING_VERSION,
        "freeze_version": freeze_version(),
        "delay_hours": DELAY_HOURS,
        "min_reportable_n": MIN_REPORTABLE_N,
        "real_learning_effect": REAL_LEARNING_EFFECT,
        "independent_review_required": True,
        "files": hashes,
    }
    (directory / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return manifest


def _parse_utc(raw: str, row_number: int) -> datetime:
    try:
        parsed = datetime.fromisoformat(raw)
    except ValueError as exc:
        raise PilotInputError(
            f"row {row_number} timestamp is not valid ISO-8601"
        ) from exc
    if parsed.utcoffset() is None:
        raise PilotInputError(
            f"row {row_number} timestamp must include a timezone offset"
        )
    return parsed


def _parse_minutes(raw: str, row_number: int) -> float:
    try:
        minutes = float(raw)
    except (TypeError, ValueError) as exc:
        raise PilotInputError(f"row {row_number} minutes is not numeric") from exc
    if not math.isfinite(minutes) or minutes < 0 or minutes >= 1440:
        raise PilotInputError(
            f"row {row_number} minutes must satisfy 0 <= minutes < 1440"
        )
    return minutes


def _ineligibility_reason(row: Mapping[str, str]) -> str | None:
    if row["first"] != "1":
        return "not_first"
    if row["unaided"] != "1":
        return "assisted"
    if row["unseen"] != "1":
        return "exposed"
    if any(row[field] not in ("0", "1") for field in SCORE_FIELDS):
        return "invalid_score"
    return None


def analyze(rows: Iterable[Mapping[str, str]]) -> dict[str, object]:
    groups: dict[tuple[str, str], dict[int, tuple[int, int]]] = defaultdict(dict)
    phase_meta: dict[tuple[str, str], tuple[datetime, float]] = {}
    participant_arm: dict[str, str] = {}
    seen: set[tuple[str, str, int]] = set()
    ineligible_reasons: dict[str, int] = defaultdict(int)
    total_rows = 0
    ineligible_rows = 0

    for row_number, row in enumerate(rows, 1):
        if set(row) != set(FIELDS):
            raise PilotInputError(
                f"row {row_number} fields do not match the CSV template"
            )
        total_rows += 1
        participant = (row["participant"] or "").strip()
        if not participant:
            raise PilotInputError(f"row {row_number} participant is empty")
        arm = row["arm"]
        if arm not in ARMS:
            raise PilotInputError(f"row {row_number} arm must be A or B")
        if participant_arm.setdefault(participant, arm) != arm:
            raise PilotInputError(f"participant {participant} has inconsistent arm")
        phase = row["phase"]
        if phase not in FORMS:
            raise PilotInputError(f"row {row_number} phase is invalid")
        stamp = _parse_utc(row["utc"], row_number)
        minutes = _parse_minutes(row["minutes"], row_number)
        try:
            item = int(row["item"])
        except (TypeError, ValueError) as exc:
            raise PilotInputError(f"row {row_number} item is not an integer") from exc
        if not 1 <= item <= len(FORMS[phase]):
            raise PilotInputError(f"row {row_number} item is out of range for {phase}")
        key = (participant, phase, item)
        if key in seen:
            raise PilotInputError(f"duplicate record for {participant}/{phase}/{item}")
        seen.add(key)

        meta_key = (participant, phase)
        if meta_key not in phase_meta:
            phase_meta[meta_key] = (stamp, minutes)
        else:
            prior_stamp, prior_minutes = phase_meta[meta_key]
            if prior_stamp != stamp:
                raise PilotInputError(
                    f"one timestamp per participant phase required: "
                    f"{participant}/{phase}"
                )
            if prior_minutes != minutes:
                raise PilotInputError(
                    f"one duration per participant phase required: "
                    f"{participant}/{phase}"
                )

        reason = _ineligibility_reason(row)
        if reason is not None:
            ineligible_rows += 1
            ineligible_reasons[reason] += 1
            continue
        groups[(participant, phase)][item] = (int(row["answer"]), int(row["reason"]))

    for participant in participant_arm:
        pre = phase_meta.get((participant, "pre"))
        post = phase_meta.get((participant, "post"))
        if pre is not None and post is not None and post[0] <= pre[0]:
            raise PilotInputError(
                f"phase order invalid for {participant}: post must be after pre"
            )

    people: list[dict[str, object]] = []
    for participant, arm in participant_arm.items():
        person: dict[str, object] = {
            "participant": participant,
            "arm": arm,
            "minutes": None,
            "excluded": {},
        }
        times: dict[str, datetime] = {}
        for phase in PHASES:
            scores = groups.get((participant, phase), {})
            person[phase] = None
            if phase == "fork":
                person["fork_solution"] = None
                person["fork_reason"] = None
            if len(scores) != len(FORMS[phase]):
                person["excluded"][phase] = "missing or ineligible records"
                continue
            stamp, phase_minutes = phase_meta[(participant, phase)]
            times[phase] = stamp
            item_count = len(FORMS[phase])
            total_points = sum(answer + reason for answer, reason in scores.values())
            person[phase] = total_points * 100.0 / (2 * item_count)
            if phase == "post":
                person["minutes"] = phase_minutes
            if phase == "fork":
                person["fork_solution"] = (
                    sum(answer for answer, _ in scores.values()) * 100.0 / item_count
                )
                person["fork_reason"] = (
                    sum(reason for _, reason in scores.values()) * 100.0 / item_count
                )

        for phase in ("d7", "fork"):
            if person[phase] is None:
                continue
            post_stamp = times.get("post")
            if post_stamp is None:
                person[phase] = None
                if phase == "fork":
                    person["fork_solution"] = None
                    person["fork_reason"] = None
                person["excluded"][phase] = "post missing, delay window unavailable"
                continue
            elapsed_seconds = (times[phase] - post_stamp).total_seconds()
            if elapsed_seconds < DELAY_HOURS * 3600:
                person[phase] = None
                if phase == "fork":
                    person["fork_solution"] = None
                    person["fork_reason"] = None
                person["excluded"][phase] = (
                    f"delay window from post is shorter than {DELAY_HOURS} hours"
                )
            else:
                person["excluded"].pop(phase, None)

        pre_score = person["pre"]
        post_score = person["post"]
        d7_score = person["d7"]
        minutes_value = person["minutes"]
        person["gain"] = (
            post_score - pre_score
            if post_score is not None and pre_score is not None
            else None
        )
        person["retained_gain"] = (
            d7_score - pre_score
            if d7_score is not None and pre_score is not None
            else None
        )
        person["change_since_post"] = (
            d7_score - post_score
            if d7_score is not None and post_score is not None
            else None
        )
        if (
            person["gain"] is not None
            and minutes_value is not None
            and minutes_value > 0
        ):
            person["gain_hour"] = person["gain"] * 60.0 / minutes_value
        else:
            person["gain_hour"] = None
        people.append(person)

    incomplete = [
        str(person["participant"])
        for person in people
        if any(person[phase] is None for phase in PHASES)
    ]

    summary: dict[str, object] = {}
    for arm in ARMS:
        members = [person for person in people if person["arm"] == arm]
        arm_summary: dict[str, object] = {
            "participants": len(members),
        }
        for metric in SUMMARY_METRICS:
            values = [
                person[metric]
                for person in members
                if person[metric] is not None
            ]
            n = len(values)
            if n >= MIN_REPORTABLE_N:
                median: float | None = statistics.median(values)
                q1, _, q3 = statistics.quantiles(values, n=4, method="inclusive")
                iqr: float | None = q3 - q1
                note = "仅描述性汇总，不作因果结论"
            else:
                median = None
                iqr = None
                note = (
                    f"样本不足（n<{MIN_REPORTABLE_N}），不报告汇总中位数或 IQR，"
                    "不作因果结论"
                )
            arm_summary[metric] = {
                "n": n,
                "missing": len(members) - n,
                "median": median,
                "iqr": iqr,
                "note": note,
            }
        summary[arm] = arm_summary

    reasons_report = {
        key: ineligible_reasons[key]
        for key in ("not_first", "assisted", "exposed", "invalid_score")
        if ineligible_reasons[key]
    }
    return {
        "schema_version": SCHEMA_VERSION,
        "scoring_version": SCORING_VERSION,
        "freeze_version": freeze_version(),
        "real_learning_effect": REAL_LEARNING_EFFECT,
        "delay_hours": DELAY_HOURS,
        "min_reportable_n": MIN_REPORTABLE_N,
        "ineligible_rows": ineligible_rows,
        "counts": {
            "rows_total": total_rows,
            "eligible_rows": total_rows - ineligible_rows,
            "ineligible_rows": ineligible_rows,
            "ineligible_reasons": reasons_report,
        },
        "people": people,
        "incomplete_participants": incomplete,
        "summary": summary,
        "limitations": [
            f"少于 {MIN_REPORTABLE_N} 人不报告汇总中位数或 IQR，小样本不作因果结论",
            "缺失不填零；有效学习分钟为 0 时不计算每有效小时收益",
            f"d7 与 fork 距 post 不足 {DELAY_HOURS} 小时不计入延迟/迁移成绩",
            f"真实学习收益 {REAL_LEARNING_EFFECT}：未独立审题、未招募、未收集真人数据",
        ],
    }


def analyze_csv(path: str | Path) -> dict[str, object]:
    with Path(path).open(newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames != list(FIELDS):
            raise PilotInputError(
                "CSV header must match template exactly: " + ",".join(FIELDS)
            )
        rows: list[dict[str, str]] = []
        for row in reader:
            if None in row or any(value is None for value in row.values()):
                raise PilotInputError("CSV row does not match the header column count")
            rows.append({key: row[key] for key in FIELDS})
    return analyze(rows)


def verify_fixed_outputs() -> int:
    checked = 0
    for phase in ("pre", "post", "d7"):
        for prompt, expected in FORMS[phase]:
            # Only frozen FORMS constants run here; CSV values never reach exec.
            env: dict[str, object] = {"__builtins__": {"list": list}}
            exec(compile(prompt, f"<fixed-{phase}>", "exec"), env)
            actual = str(env["a"])
            if actual != expected:
                raise AssertionError(
                    f"{phase} item mismatch: expected {expected}, got {actual}"
                )
            checked += 1
    return checked


def _synthetic_rows() -> list[dict[str, str]]:
    stamps = {
        "pre": "2026-01-01T09:00:00+00:00",
        "post": "2026-01-01T10:00:00+00:00",
        "d7": "2026-01-08T10:00:00+00:00",
        "fork": "2026-01-08T11:00:00+00:00",
    }
    rows: list[dict[str, str]] = []
    for phase in PHASES:
        for item in range(1, len(FORMS[phase]) + 1):
            rows.append(
                {
                    "participant": "synthetic-1",
                    "arm": "A",
                    "phase": phase,
                    "utc": stamps[phase],
                    "minutes": "30" if phase == "post" else "0",
                    "item": str(item),
                    "first": "1",
                    "unaided": "1",
                    "unseen": "1",
                    "answer": "1",
                    "reason": "1",
                }
            )
    return rows


def synthetic_self_check() -> None:
    rows = _synthetic_rows()
    full = analyze(rows)
    person = full["people"][0]
    assert person["retained_gain"] == 0
    assert person["fork"] == 100.0

    exposed = [dict(row) for row in rows]
    exposed[-1]["unseen"] = "0"
    assert analyze(exposed)["people"][0]["fork"] is None

    blank = [dict(row) for row in rows]
    blank[-4]["reason"] = ""
    assert analyze(blank)["people"][0]["d7"] is None

    boundary = [dict(row) for row in rows]
    for row in boundary:
        if row["phase"] == "d7":
            row["utc"] = "2026-01-08T10:00:00+00:00"
    assert analyze(boundary)["people"][0]["d7"] == 100.0

    too_early = [dict(row) for row in rows]
    for row in too_early:
        if row["phase"] == "d7":
            row["utc"] = "2026-01-08T09:59:59+00:00"
    assert analyze(too_early)["people"][0]["d7"] is None

    duplicate = [*rows, dict(rows[0])]
    try:
        analyze(duplicate)
    except PilotInputError:
        pass
    else:
        raise AssertionError("duplicate record was accepted")


def _records_csv_text(rows: Iterable[Mapping[str, str]]) -> str:
    buffer = io.StringIO()
    writer = csv.DictWriter(
        buffer, fieldnames=list(FIELDS), lineterminator="\n"
    )
    writer.writeheader()
    for row in rows:
        if set(row) != set(FIELDS):
            raise PilotInputError("rehearsal row fields do not match template")
        writer.writerow({field: row[field] for field in FIELDS})
    return buffer.getvalue()


def _rows_from_csv_text(text: str) -> list[dict[str, str]]:
    reader = csv.DictReader(io.StringIO(text))
    if reader.fieldnames != list(FIELDS):
        raise PilotInputError(
            "CSV header must match template exactly: " + ",".join(FIELDS)
        )
    rows: list[dict[str, str]] = []
    for row in reader:
        if None in row or any(value is None for value in row.values()):
            raise PilotInputError("CSV row does not match the header column count")
        rows.append({key: row[key] for key in FIELDS})
    return rows


def _phase_score(pattern: list[tuple[int, int]]) -> float:
    return sum(answer + reason for answer, reason in pattern) * 100.0 / (
        2 * len(pattern)
    )


def _append_rows(
    rows: list[dict[str, str]],
    *,
    participant: str,
    arm: str,
    phase: str,
    utc: str,
    minutes: str,
    scores: list[tuple[int, int]],
    overrides: Mapping[int, Mapping[str, str]] | None = None,
) -> None:
    if len(scores) != len(FORMS[phase]):
        raise PilotInputError(f"rehearsal scores do not match {phase} item count")
    for item, (answer, reason) in enumerate(scores, 1):
        row = {
            "participant": participant,
            "arm": arm,
            "phase": phase,
            "utc": utc,
            "minutes": minutes,
            "item": str(item),
            "first": "1",
            "unaided": "1",
            "unseen": "1",
            "answer": str(answer),
            "reason": str(reason),
        }
        if overrides and item in overrides:
            row.update(overrides[item])
        rows.append(row)


def _rehearsal_rows_and_grouping() -> tuple[list[dict[str, str]], dict[str, object]]:
    full5 = [(1, 1)] * 5
    full3 = [(1, 1)] * 3
    low5 = [(1, 0)] * 5
    low3 = [(1, 0)] * 3
    pre_patterns = {
        100: [(1, 1)] * 5,
        60: [(1, 1), (1, 1), (1, 0), (1, 0), (0, 0)],
        20: [(1, 1), (0, 0), (0, 0), (0, 0), (0, 0)],
    }
    specs = (
        ("syn-complete", 100),
        ("syn-hint", 100),
        ("syn-withdraw", 60),
        ("syn-early", 60),
        ("syn-missing", 20),
        ("syn-low", 20),
    )
    pre_scores = {name: _phase_score(pre_patterns[score]) for name, score in specs}
    plan: dict[str, object] = assign_arms(pre_scores)
    assignments = plan["assignments"]
    assert isinstance(assignments, dict)
    base_stamps = {
        "pre": "2026-01-01T09:00:00+00:00",
        "post": "2026-01-01T10:00:00+00:00",
        "d7": "2026-01-08T10:00:00+00:00",
        "fork": "2026-01-08T11:00:00+00:00",
    }
    rows: list[dict[str, str]] = []
    for participant, pre_score in specs:
        arm = str(assignments[participant])
        _append_rows(
            rows,
            participant=participant,
            arm=arm,
            phase="pre",
            utc=base_stamps["pre"],
            minutes="0",
            scores=pre_patterns[pre_score],
        )
        if participant == "syn-complete":
            _append_rows(rows, participant=participant, arm=arm, phase="post", utc=base_stamps["post"], minutes="30", scores=full5)
            _append_rows(rows, participant=participant, arm=arm, phase="d7", utc=base_stamps["d7"], minutes="0", scores=full5)
            _append_rows(rows, participant=participant, arm=arm, phase="fork", utc=base_stamps["fork"], minutes="0", scores=[(1, 0), (1, 1), (1, 1)])
        elif participant == "syn-hint":
            _append_rows(rows, participant=participant, arm=arm, phase="post", utc=base_stamps["post"], minutes="30", scores=full5, overrides={1: {"unaided": "0"}})
            _append_rows(rows, participant=participant, arm=arm, phase="d7", utc=base_stamps["d7"], minutes="0", scores=full5)
            _append_rows(rows, participant=participant, arm=arm, phase="fork", utc=base_stamps["fork"], minutes="0", scores=full3)
        elif participant == "syn-withdraw":
            _append_rows(rows, participant=participant, arm=arm, phase="post", utc=base_stamps["post"], minutes="30", scores=[(1, 0), (1, 1), (0, 0), (0, 0), (0, 0)])
        elif participant == "syn-early":
            _append_rows(rows, participant=participant, arm=arm, phase="post", utc=base_stamps["post"], minutes="30", scores=full5)
            _append_rows(rows, participant=participant, arm=arm, phase="d7", utc="2026-01-08T09:59:59+00:00", minutes="0", scores=full5)
            _append_rows(rows, participant=participant, arm=arm, phase="fork", utc="2026-01-08T09:30:00+00:00", minutes="0", scores=full3)
        elif participant == "syn-missing":
            _append_rows(rows, participant=participant, arm=arm, phase="post", utc=base_stamps["post"], minutes="30", scores=full5)
            _append_rows(rows, participant=participant, arm=arm, phase="d7", utc=base_stamps["d7"], minutes="0", scores=full5, overrides={1: {"reason": ""}})
            _append_rows(rows, participant=participant, arm=arm, phase="fork", utc=base_stamps["fork"], minutes="0", scores=full3)
        elif participant == "syn-low":
            _append_rows(rows, participant=participant, arm=arm, phase="post", utc=base_stamps["post"], minutes="30", scores=low5)
            _append_rows(rows, participant=participant, arm=arm, phase="d7", utc=base_stamps["d7"], minutes="0", scores=low5)
            _append_rows(rows, participant=participant, arm=arm, phase="fork", utc=base_stamps["fork"], minutes="0", scores=low3)
    strata = plan.get("strata")
    balanced = isinstance(strata, dict) and all(
        entry["armCounts"]["A"] == entry["armCounts"]["B"]
        for entry in strata.values()
    )
    grouping: dict[str, object] = {
        **plan,
        "preScores": pre_scores,
        "balancedWithinEvenStrata": balanced,
    }
    return rows, grouping


def _build_rehearsal() -> tuple[list[dict[str, str]], dict[str, object]]:
    rows, grouping = _rehearsal_rows_and_grouping()
    csv_text = _records_csv_text(rows)
    analysis = analyze(rows)
    reloaded = analyze(_rows_from_csv_text(csv_text))
    recomputed_matches = _canonical_json(analysis) == _canonical_json(reloaded)
    if not recomputed_matches:
        raise PilotInputError("rehearsal analysis did not recompute identically")
    blind_rows, mapping = build_blind_sheet(rows)
    unblind_matches = unblind_rows(blind_rows, mapping) == rows
    if not unblind_matches:
        raise PilotInputError("blind scoring rehearsal did not unblind identically")
    if any("arm" in row for row in blind_rows):
        raise PilotInputError("blind scoring sheet leaked arm")
    forms = {}
    forms_isolated = _forms_exclude_answers()
    for phase in PHASES:
        text = render_form(phase)
        forms[phase] = {
            "itemCount": len(FORMS[phase]),
            "sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
            "expectedAnswersIncluded": not forms_isolated,
        }
    people = {str(person["participant"]): person for person in analysis["people"]}
    excluded = {
        participant: dict(person["excluded"])
        for participant, person in people.items()
        if person["excluded"]
    }
    withdrawals = [
        {
            "participant": "syn-withdraw",
            "afterPhase": "post",
            "consentWithdrawn": True,
            "recordsAfterWithdrawal": sum(
                1
                for row in rows
                if row["participant"] == "syn-withdraw"
                and row["phase"] in ("d7", "fork")
            ),
            "missingPhasesNotZero": (
                people["syn-withdraw"]["d7"] is None
                and people["syn-withdraw"]["fork"] is None
            ),
            "handling": "停止采集；不追问、不回填；缺失阶段不计 0",
        }
    ]
    hints = [
        {
            "participant": "syn-hint",
            "phase": "post",
            "item": 1,
            "recordedField": "unaided",
            "recordedValue": "0",
            "effect": "辅助作答按 assisted 排除，不计入独立后测",
        }
    ]
    preflight_payload = preflight()
    report: dict[str, object] = {
        "schema": REHEARSAL_SCHEMA,
        "synthetic": True,
        "humanData": False,
        "recruited": 0,
        "providerCalls": 0,
        "networkRequests": 0,
        "realLearningEffect": REAL_LEARNING_EFFECT,
        "simulatedTimeCountsAsRetention": False,
        "evidenceLevels": {
            "L1": "PASS",
            "L2": "PASS synthetic rehearsal",
            "L3": "NOT RUN",
            "L4": "NOT RUN",
        },
        "freezeVersion": freeze_version(),
        "conditions": preflight_payload["same_conditions"],
        "grouping": grouping,
        "forms": forms,
        "scoring": {
            "blind": True,
            "blindFields": list(BLIND_FIELDS),
            "blindSheetContainsArm": False,
            "mappingDigest": blind_mapping_digest(mapping),
            "unblindMatchesRows": unblind_matches,
            "analysis": analysis,
        },
        "absenceHandling": {
            "hints": hints,
            "withdrawals": withdrawals,
            "missingAndExcluded": excluded,
            "incompleteParticipants": analysis["incomplete_participants"],
            "ineligibleReasons": analysis["counts"]["ineligible_reasons"],
            "noImputation": True,
        },
        "recomputation": {
            "recordsSha256": hashlib.sha256(csv_text.encode("utf-8")).hexdigest(),
            "analysisSha256": hashlib.sha256(
                _canonical_json(analysis).encode("utf-8")
            ).hexdigest(),
            "recomputedMatches": recomputed_matches,
            "recordsFieldOrder": list(FIELDS),
            "command": (
                "python scripts/learning_pilot.py analyze rehearsal-records.csv"
            ),
        },
        "preflight": preflight_payload,
        "limitations": [
            "合成演练只验证分组、发卷、盲评、缺席处理与复算流程，不构成真实学习收益。",
            "模拟时间戳只验证延迟记录校验，不算真实保持；真实延迟须实际经过至少 168 小时。",
            "未独立审题、未招募、未收集真人数据；真人学习效果 NOT RUN。",
        ],
    }
    return rows, report


def rehearse() -> dict[str, object]:
    return _build_rehearsal()[1]


def write_rehearsal(
    output_dir: str | Path, *, force: bool = False
) -> dict[str, object]:
    directory = Path(output_dir)
    targets = (
        "rehearsal-records.csv",
        "rehearsal-report.json",
        "preflight.json",
    )
    if not force and any((directory / name).exists() for name in targets):
        raise PilotInputError(
            f"refusing to overwrite rehearsal artifacts in {directory}; "
            "pass --force to regenerate synthetic rehearsal output"
        )
    rows, report = _build_rehearsal()
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "rehearsal-records.csv").write_text(
        _records_csv_text(rows), encoding="utf-8"
    )
    (directory / "rehearsal-report.json").write_text(
        _json_text(report), encoding="utf-8"
    )
    (directory / "preflight.json").write_text(
        _json_text(preflight()), encoding="utf-8"
    )
    return report


def rehearsal_self_check() -> None:
    report = rehearse()
    assert report["synthetic"] is True
    assert report["realLearningEffect"] == REAL_LEARNING_EFFECT
    assert report["simulatedTimeCountsAsRetention"] is False
    assert report["providerCalls"] == 0
    assert report["preflight"]["ready_for_recruitment"] is False
    analysis = report["scoring"]["analysis"]
    people = {person["participant"]: person for person in analysis["people"]}
    assert people["syn-withdraw"]["d7"] is None
    assert people["syn-early"]["d7"] is None
    assert people["syn-missing"]["d7"] is None
    assert people["syn-complete"]["d7"] == 100.0
    assert analysis["counts"]["ineligible_reasons"]["assisted"] == 1
    assert report["recomputation"]["recomputedMatches"] is True


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("check", help="verify fixed outputs and synthetic paths")
    freeze_parser = commands.add_parser("freeze", help="write frozen pilot artifacts")
    freeze_parser.add_argument("output_dir")
    freeze_parser.add_argument("--force", action="store_true")
    rehearse_parser = commands.add_parser(
        "rehearse", help="write synthetic rehearsal report and preflight checklist"
    )
    rehearse_parser.add_argument("output_dir")
    rehearse_parser.add_argument("--force", action="store_true")
    analyze_parser = commands.add_parser("analyze", help="score a de-identified CSV")
    analyze_parser.add_argument("csv_path")
    args = parser.parse_args(argv)

    try:
        if args.command == "check":
            checked = verify_fixed_outputs()
            synthetic_self_check()
            rehearsal_self_check()
            print(f"{checked} fixed outputs checked")
            print("synthetic eligibility checks passed")
            print("synthetic rehearsal checks passed")
            print("ready_for_recruitment=false")
            print(f"real_learning_effect={REAL_LEARNING_EFFECT}")
            return 0
        if args.command == "freeze":
            manifest = freeze(args.output_dir, force=args.force)
            print(f"freeze_version={manifest['freeze_version']}")
            print(f"output_dir={args.output_dir}")
            return 0
        if args.command == "rehearse":
            report = write_rehearsal(args.output_dir, force=args.force)
            print("rehearsal_synthetic=true")
            print(
                "participants="
                + str(len(report["scoring"]["analysis"]["people"]))
            )
            print("ready_for_recruitment=false")
            print(f"real_learning_effect={REAL_LEARNING_EFFECT}")
            print(f"output_dir={args.output_dir}")
            return 0
        result = analyze_csv(args.csv_path)
        print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
        return 0
    except PilotInputError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
