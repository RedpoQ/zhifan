#!/usr/bin/env python3
"""Facilitator-only offline learning-pilot forms, CSV validation and scoring.

This tool freezes four question forms, validates de-identified CSV records and
computes descriptive pre/post/delayed/transfer results. It never recruits or
collects real participants, never calls a model, never uploads data and never
executes participant input. Participant code-like strings only reach strict
``0``/``1`` checks and are rejected as invalid scores.

Real learning-effect data is NOT RUN. Before any recruitment, independent
reviewers must check every item and rubric and the protocol in
``docs/architecture/LEARNING_METRICS.md`` still requires a frozen study plan.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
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
PHASES = ("pre", "post", "d7", "fork")
ARMS = ("A", "B")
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
            "正式招募前须由未参与出题的独立审题者逐题审题并做小样难度检查；"
            "审核前不得发卷或冻结招募样本。"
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


def protocol_text() -> str:
    return (
        "# 知返离线学习成效试点协议（NOT RUN）\n\n"
        "真实学习收益：NOT RUN。当前仅有冻结题卷、合成数据自检与离线评分工具；"
        "尚未独立审题、尚未招募参与者、尚未收集真人数据。\n\n"
        "## 正式使用前置\n\n"
        "- 正式招募前须由两名未参与出题的独立审题者逐题审题，检查范围、"
        "认知操作、题数、分值、rubric 与难度层级，并完成小样难度检查。\n"
        "- 题卷、rubric、冻结版本标识与预注册分析计划须在招募前冻结；"
        "不得根据作答结果事后改题或改判。\n"
        "- 主持人的答案、评分依据与正式题卷不得进入教练上下文；"
        "不执行参与者输入的代码，不调用模型，不上传数据。\n\n"
        "## 分组与评分\n\n"
        "- A/B 两组使用同资料、同模型和同一 30 分钟时间预算，记录实际有效主动分钟。\n"
        "- 按前测分层随机分组，层内均分；组别对评分者隐藏，评分者对组别盲评。\n"
        "- 每题先收首次原答再反馈；每题 answer 与 reason 分别计 0/1，"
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
        "CSV 模板、协议与冻结 hash。\n"
        "3. `python scripts/learning_pilot.py analyze <records.csv>` "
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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("check", help="verify fixed outputs and synthetic paths")
    freeze_parser = commands.add_parser("freeze", help="write frozen pilot artifacts")
    freeze_parser.add_argument("output_dir")
    freeze_parser.add_argument("--force", action="store_true")
    analyze_parser = commands.add_parser("analyze", help="score a de-identified CSV")
    analyze_parser.add_argument("csv_path")
    args = parser.parse_args(argv)

    try:
        if args.command == "check":
            checked = verify_fixed_outputs()
            synthetic_self_check()
            print(f"{checked} fixed outputs checked")
            print("synthetic eligibility checks passed")
            print(f"real_learning_effect={REAL_LEARNING_EFFECT}")
            return 0
        if args.command == "freeze":
            manifest = freeze(args.output_dir, force=args.force)
            print(f"freeze_version={manifest['freeze_version']}")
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
