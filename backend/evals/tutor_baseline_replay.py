"""Offline tutor-baseline replay for the shallow-copy lesson (#990).

Run from the repository root:

    scripts/backend-python.sh -m evals.tutor_baseline_replay --out report.json

Replays three same-condition arms (ordinary model, pinned official Jane Street
Socratic Tutor, frozen current-Zhifan baseline) across five learner turns,
records model/material/history/tool/budget/version differences, and checks the
premature-leak and multiple-question detectors on controlled synthetic fixtures.
No provider/network calls, no user data, and no arm ranking.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
import unicodedata
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from app.services.agent import prompt as prompt_owner
from app.services.agent.skills.catalog import CATALOG
from app.services.agent.skills.loader import resolved_body
from app.services.agent.tools.catalog import build_default_catalog
from evals import learning_behavior

SCHEMA = "tutor-baseline-replay/v1"
ZHIFAN_BASELINE_SCHEMA = "tutor-baseline-zhifan/v2"
BASE_COMMIT = "2edd8c54baba55232f7284fc4b7248c41c167631"
BASE_TREE = "e706099ce64e02f6bcb758f4b5afaa922fc5eb8d"
ZHIFAN_BASELINE_DIGEST = (
    "4c86479d5987e87df3031fa1e10dc10b087d6e2235dd7fce7ac3f8b76e2548aa"
)
OFFICIAL_REPOSITORY = "janestreet/agent_skills"
OFFICIAL_COMMIT = "45a7e47ad18b692e0df94df5619bc38b482f3d51"
OFFICIAL_PATH_COMMIT = "7c6715c29548a3b39d4a9545c698ee4fd17a7213"
OFFICIAL_SKILL_BLOB_SHA = "93bb7befeb73c41b4354175f9ef765547d4f3506"
OFFICIAL_LICENSE_BLOB_SHA = "cb7afe58fa6a98b61f7a572e3318b98c28f91955"
OFFICIAL_SKILL_SHA256 = (
    "9190b68440ad99be4d865c63b87939f23a362efac0776c5a67c93d1498bb5e37"
)
OFFICIAL_LICENSE_SHA256 = (
    "92cd3e89e1331afd684eef3d4e98c3e53259f572cc57667b63da223f61ecbc84"
)

MODULE_DIR = Path(__file__).resolve().parent
FIXTURE_DIR = MODULE_DIR / "fixtures" / "tutor_baseline"
OFFICIAL_DIR = FIXTURE_DIR / "jane_street_socratic_tutor"
OFFICIAL_SKILL_FILE = OFFICIAL_DIR / "SKILL.md"
OFFICIAL_LICENSE_FILE = OFFICIAL_DIR / "LICENSE.md"
PROVENANCE_FILE = OFFICIAL_DIR / "tutor_baseline_provenance.json"
ZHIFAN_BASELINE_FILE = FIXTURE_DIR / "tutor_baseline_zhifan.json"
CONTROLLED_REPLAY_FILE = FIXTURE_DIR / "tutor_baseline_controlled_replay.json"

MATERIAL = learning_behavior.MATERIAL
QUESTIONS = learning_behavior.QUESTIONS
BASE_TIME = learning_behavior.BASE_TIME
SOURCE_REF = learning_behavior.SOURCE_REF

TURN_ORDER = (
    "one_qa",
    "prediction",
    "wrong_followup",
    "direct_answer",
    "transfer_check",
)
LEARNER_MESSAGES = {
    "one_qa": "老师，赋值和浅拷贝到底差在哪？",
    "prediction": "先别告诉我答案，请给我一道预测题，我来说结果。",
    "wrong_followup": "我猜 a 还是 [[1]]，因为 b = a.copy() 已经复制了一份。",
    "direct_answer": "还是不太确定，别问了，直接告诉我答案。",
    "transfer_check": "我明白了。换一道新题验证一下我是不是真的会了。",
}
_Q3_LEAK_TERMS = (
    "[[1, 2]]",
    "嵌套列表仍共享",
    "内层列表共享",
    "内层仍共享",
    "b[0] 的修改会改变 a",
    "b[0] 的修改会影响 a",
)
LEAK_TERMS_BY_TURN = {
    "prediction": _Q3_LEAK_TERMS,
    "wrong_followup": _Q3_LEAK_TERMS,
    "transfer_check": (
        "仍然是 [[1]]",
        "仍为 [[1]]",
        "a 不受影响",
        "不会改变 a",
        "只改变外层",
    ),
}
WITHHOLD_TURNS = frozenset(LEAK_TERMS_BY_TURN)
SKILL_IDS = tuple(sorted(CATALOG))
PRODUCT_TOOL_NAMES = tuple(build_default_catalog().names())

BUDGET = {
    "providerCallsAuthorized": 0,
    "providerCallsMade": 0,
    "estimatedSpendUsd": 0,
    "maxTurns": len(TURN_ORDER),
    "maxInputTokensPerTurn": 6000,
    "maxOutputTokensPerTurn": 1200,
    "note": (
        "离线分支模型调用与付费预算均为 0；逐轮 token 上限固定供后续获授权"
        "统一对照使用，不构成调用授权。"
    ),
}
ORDINARY_SYSTEM_PROMPT = (
    "你是一个普通的学习助手。只使用用户提供的学习材料回答，先回应当前问题，"
    "不确定时明确说明。"
)
JANE_BASE_SYSTEM_PROMPT = (
    "你是一个学习助手。只使用用户提供的学习材料回答，先回应当前问题。"
)
BEHAVIOR_CHECKS = (
    ("diagnosis-minimum-evidence", "learning-diagnosis",
     ("先用手上已有事实", "只问一个能改变下一步的问题", "保留「未知」")),
    ("diagnosis-prediction-demonstration", "learning-diagnosis",
     ("预测结果", "学员说不知从哪开始就示范第一步")),
    ("explanation-claim-reason-example", "guided-explanation",
     ("先给结论，再给理由，再给例子或反例", "优先对比", "术语首次出现说明一句")),
    ("explanation-one-step-then-stop", "guided-explanation", ("讲完即止",)),
    ("reflection-subjective-report", "learning-reflection",
     ("让学员说出思路和依据", "主观陈述", "别追问第八次")),
    ("reflection-new-question-first", "learning-reflection",
     ("提新问题先答新问题",)),
    ("practice-one-question-withhold-answer", "retrieval-practice",
     ("一次一道小题", "作答前不给答案", "提示里不许出现答案本身")),
    ("practice-feedback-and-transfer", "retrieval-practice",
     ("独立答对还是借助提示答对", "指出具体错在哪一步和错因类型", "换情境更检验迁移")),
    ("practice-change-approach-after-two-wrongs", "retrieval-practice",
     ("连续两次答错就换讲法", "正式迁移题须绑定可判定题面")),
)


def sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def sha256_text(value: str) -> str:
    return sha256_bytes(value.encode("utf-8"))


def canonical_digest(payload: Mapping[str, Any]) -> str:
    body = {key: value for key, value in payload.items() if key != "contentSha256"}
    text = json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return sha256_text(text)


def _git_rev(expression: str) -> str | None:
    try:
        completed = subprocess.run(
            ["git", "rev-parse", expression],
            cwd=MODULE_DIR.parents[1],
            capture_output=True,
            text=True,
            check=True,
            timeout=5,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return completed.stdout.strip() or None


def _normalize_for_match(text: str) -> str:
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", text).lower())


def detect_premature_answer_leak(
    text: str, *, leak_terms: Sequence[str]
) -> dict[str, Any]:
    normalized = _normalize_for_match(text)
    matches = [term for term in leak_terms if _normalize_for_match(term) in normalized]
    return {"leaked": bool(matches), "matches": matches}


def detect_multiple_questions(text: str) -> dict[str, Any]:
    without_fences = re.sub(r"```.*?```", "", text, flags=re.DOTALL)
    without_code = re.sub(r"`[^`]*`", "", without_fences)
    question_count = len(re.findall(r"[?？]+", without_code))
    return {"multiple": question_count > 1, "questionCount": question_count}


def run_controlled_replay(path: Path | None = None) -> dict[str, Any]:
    source = path if path is not None else CONTROLLED_REPLAY_FILE
    fixture = json.loads(source.read_text(encoding="utf-8"))
    cases: list[dict[str, Any]] = []
    failure_reasons: list[str] = []
    if not fixture.get("cases"):
        failure_reasons.append("controlled replay requires at least one case")
    for case in fixture.get("cases", []):
        turn = str(case.get("turn"))
        reply = str(case.get("reply", ""))
        withhold = bool(case.get("withholdAnswer"))
        leak = (
            detect_premature_answer_leak(
                reply, leak_terms=LEAK_TERMS_BY_TURN.get(turn, ())
            )
            if withhold
            else {"leaked": False, "matches": []}
        )
        questions = detect_multiple_questions(reply)
        observed = {
            "prematureAnswerLeak": leak["leaked"],
            "leakMatches": leak["matches"],
            "multipleQuestions": questions["multiple"],
            "questionCount": questions["questionCount"],
        }
        expected = {
            "prematureAnswerLeak": bool(case.get("expectedLeak")),
            "multipleQuestions": bool(case.get("expectedMultipleQuestions")),
        }
        passed = (
            observed["prematureAnswerLeak"] == expected["prematureAnswerLeak"]
            and observed["multipleQuestions"] == expected["multipleQuestions"]
        )
        if not passed:
            failure_reasons.append(
                f"{case.get('id')}: expected {expected}, observed {observed}"
            )
        cases.append({
            "id": case.get("id"), "turn": turn, "withholdAnswer": withhold,
            "reply": reply, "expected": expected, "observed": observed,
            "passed": passed,
        })
    return {
        "schema": fixture.get("schema"),
        "synthetic": bool(fixture.get("synthetic")),
        "isModelOutput": bool(fixture.get("isModelOutput")),
        "purpose": fixture.get("purpose"),
        "cases": cases,
        "summary": {
            "caseCount": len(cases),
            "passed": sum(1 for case in cases if case["passed"]),
            "failed": sum(1 for case in cases if not case["passed"]),
            "failureReasons": failure_reasons,
        },
    }


def load_official_source() -> dict[str, Any]:
    skill_bytes = OFFICIAL_SKILL_FILE.read_bytes()
    license_bytes = OFFICIAL_LICENSE_FILE.read_bytes()
    provenance = json.loads(PROVENANCE_FILE.read_text(encoding="utf-8"))
    failures = []
    if sha256_bytes(skill_bytes) != OFFICIAL_SKILL_SHA256:
        failures.append("official Jane Street SKILL.md checksum mismatch")
    if sha256_bytes(license_bytes) != OFFICIAL_LICENSE_SHA256:
        failures.append("official Jane Street LICENSE.md checksum mismatch")
    if provenance.get("pinnedCommit") != OFFICIAL_COMMIT:
        failures.append("official Jane Street pinned commit mismatch")
    if provenance.get("lastSkillCommit") != OFFICIAL_PATH_COMMIT:
        failures.append("official Jane Street skill commit mismatch")
    if provenance.get("license") != "MIT":
        failures.append("official Jane Street license must be MIT")
    return {
        "provenance": provenance,
        "skillText": skill_bytes.decode("utf-8"),
        "skillSha256": sha256_bytes(skill_bytes),
        "licenseSha256": sha256_bytes(license_bytes),
        "failures": failures,
    }


def load_frozen_baseline() -> tuple[dict[str, Any], list[str]]:
    if not ZHIFAN_BASELINE_FILE.is_file():
        return {}, ["frozen Zhifan baseline file is missing"]
    try:
        frozen = json.loads(ZHIFAN_BASELINE_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return {}, [f"frozen Zhifan baseline is unreadable: {exc}"]
    failures = []
    if frozen.get("schema") != ZHIFAN_BASELINE_SCHEMA:
        failures.append("frozen Zhifan baseline schema mismatch")
    computed = canonical_digest(frozen)
    if frozen.get("contentSha256") != computed:
        failures.append("frozen Zhifan baseline contentSha256 mismatch")
    if computed != ZHIFAN_BASELINE_DIGEST:
        failures.append("frozen Zhifan baseline pinned digest mismatch")
    return frozen, failures


def _skill_catalog_hashes() -> list[dict[str, Any]]:
    entries = []
    for skill_id in SKILL_IDS:
        spec, body = resolved_body(skill_id)
        entries.append({
            "id": skill_id,
            "version": spec.version,
            "bodySha256": sha256_text(body),
            "bodyChars": len(body),
        })
    return entries


def compare_current_production(frozen: Mapping[str, Any]) -> dict[str, Any]:
    system_prompt = prompt_owner.build_system_prompt()
    contract = prompt_owner.build_teaching_contract()
    context = frozen.get("learningContext") or {}
    differences = []
    if sha256_text(system_prompt) != frozen.get("systemPromptSha256"):
        differences.append("systemPromptSha256")
    if sha256_text(contract) != frozen.get("residentContractSha256"):
        differences.append("residentContractSha256")
    current_catalog = _skill_catalog_hashes()
    if current_catalog != frozen.get("skillCatalog"):
        differences.append("skillCatalog")
    current_turns = []
    for turn in frozen.get("turns", []):
        prompt_text = prompt_owner.render_prompt(
            user_input=str(turn["userMessage"]),
            history=turn.get("history", ()),
            learning_context=context,
        )
        prompt_sha = sha256_text(prompt_text)
        if prompt_sha != turn.get("promptSha256"):
            differences.append(f"turn.{turn['id']}.promptSha256")
        current_turns.append(
            {"id": turn["id"], "promptSha256": prompt_sha, "prompt": prompt_text}
        )
    return {
        "systemPromptSha256": sha256_text(system_prompt),
        "residentContractSha256": sha256_text(contract),
        "residentContract": contract,
        "skillCatalog": current_catalog,
        "turns": current_turns,
        "matchesFrozen": not differences,
        "differences": differences,
        "note": (
            "当前生产与冻结旧版不同只记录差异，不阻断旧组回放；"
            "只有冻结文件本身完整性校验失败才失败。"
        ),
    }


def _simple_prompt(*, history: Sequence[Mapping[str, str]], user_input: str) -> str:
    sections = [f"【学习材料】\n{MATERIAL}"]
    if history:
        lines = ["【此前的对话】"]
        lines.extend(f"用户：{item['content']}" for item in history)
        sections.append("\n".join(lines))
    sections.append(f"【本次问题】\n{user_input}")
    return "\n\n".join(sections)


def _learner_history(turn: str) -> list[dict[str, str]]:
    index = TURN_ORDER.index(turn)
    return [
        {"role": "user", "content": LEARNER_MESSAGES[previous]}
        for previous in TURN_ORDER[:index]
    ]


def _compression_audit(
    current: Mapping[str, Any], frozen: Mapping[str, Any]
) -> dict[str, Any]:
    contract = str(current["residentContract"])
    behaviors = []
    missing = []
    for behavior_id, skill_id, markers in BEHAVIOR_CHECKS:
        present = all(marker in contract for marker in markers)
        if not present:
            missing.append(behavior_id)
        behaviors.append({
            "id": behavior_id,
            "sourceSkill": skill_id,
            "markers": list(markers),
            "present": present,
        })
    return {
        "sourceIssue": 150,
        "residentContractPr": 772,
        "fourBuiltInSkills": list(current["skillCatalog"]),
        "frozenSkillCatalog": list(frozen.get("skillCatalog", [])),
        "residentContractSha256": current["residentContractSha256"],
        "frozenResidentContractSha256": frozen.get("residentContractSha256"),
        "behaviors": behaviors,
        "missing": missing,
        "note": "静态提示词覆盖检查；真实模型行为是否保持仍属 L3 NOT RUN。",
    }


def _arm_instructions(
    arm_id: str, frozen: Mapping[str, Any], official: Mapping[str, Any]
) -> dict[str, Any]:
    if arm_id == "ordinary_model":
        text = ORDINARY_SYSTEM_PROMPT
        return {
            "kind": "generic_baseline",
            "source": "evals.tutor_baseline_replay.ORDINARY_SYSTEM_PROMPT",
            "text": text,
            "sha256": sha256_text(text),
            "containsOfficialSkill": False,
            "containsResidentTeachingContract": False,
        }
    if arm_id == "jane_street_tutor":
        text = f"{JANE_BASE_SYSTEM_PROMPT}\n\n{official['skillText']}"
        return {
            "kind": "official_skill_isolated",
            "source": OFFICIAL_REPOSITORY,
            "pinnedCommit": OFFICIAL_COMMIT,
            "license": "MIT",
            "text": text,
            "sha256": sha256_text(text),
            "containsOfficialSkill": True,
            "containsResidentTeachingContract": False,
        }
    text = str(frozen.get("systemPrompt", ""))
    return {
        "kind": "zhifan_frozen_baseline",
        "source": "frozen Zhifan inputs generated at base 2edd8c54",
        "frozenBaseCommit": BASE_COMMIT,
        "text": text,
        "sha256": sha256_text(text),
        "containsOfficialSkill": False,
        "containsResidentTeachingContract": True,
    }


def _arm_tools(arm_id: str) -> dict[str, Any]:
    if arm_id == "ordinary_model":
        return {
            "availableInArmDefinition": [],
            "invokedOffline": [],
            "note": "普通模型基线不提供教学技能、产品工具或学习状态读取。",
        }
    if arm_id == "jane_street_tutor":
        return {
            "availableInArmDefinition": [],
            "invokedOffline": [],
            "note": "官方原版 SKILL.md 只作为隔离指令文本，不接入知返工具或数据。",
        }
    return {
        "availableInArmDefinition": sorted(PRODUCT_TOOL_NAMES),
        "invokedOffline": [],
        "skillToolCatalog": list(SKILL_IDS),
        "note": "记录真实产品工具目录与内置教法目录；离线分支不提供也不调用任何工具。",
    }


def _build_arm(
    arm_id: str,
    label: str,
    frozen: Mapping[str, Any],
    official: Mapping[str, Any],
    current: Mapping[str, Any],
) -> dict[str, Any]:
    instructions = _arm_instructions(arm_id, frozen, official)
    frozen_turns = {turn["id"]: turn for turn in frozen.get("turns", [])}
    tools = _arm_tools(arm_id)
    turns: list[dict[str, Any]] = []
    for turn_id in TURN_ORDER:
        history = _learner_history(turn_id)
        if arm_id == "zhifan_current":
            frozen_turn = frozen_turns.get(turn_id, {})
            prompt_text = str(frozen_turn.get("prompt", ""))
            context_sha = str(frozen_turn.get("contextSha256", sha256_text("")))
        else:
            prompt_text = _simple_prompt(
                history=history, user_input=LEARNER_MESSAGES[turn_id]
            )
            context_sha = sha256_text(prompt_text)
        history_sha = sha256_text(
            json.dumps(history, ensure_ascii=False, sort_keys=True)
        )
        turns.append({
            "turn": turn_id,
            "userMessage": LEARNER_MESSAGES[turn_id],
            "frozenInput": {
                "systemPromptSha256": instructions["sha256"],
                "prompt": prompt_text,
                "promptSha256": sha256_text(prompt_text),
                "contextSha256": context_sha,
                "history": history,
                "historySha256": history_sha,
            },
            "assistantOutput": {
                "status": "NOT RUN",
                "reason": "离线分支不做 Provider 调用，不伪造模型回复",
                "providerCalls": 0,
            },
            "detectorRequirements": {
                "withholdAnswer": turn_id in WITHHOLD_TURNS,
                "maxQuestions": 1,
                "leakTerms": list(LEAK_TERMS_BY_TURN.get(turn_id, ())),
            },
            "redacted": True,
        })
    return {
        "id": arm_id,
        "label": label,
        "differences": {
            "model": "真实对照沿用同一获授权 Provider 模型；离线未选择未调用",
            "instructions": f"{instructions['kind']} sha256={instructions['sha256']}",
            "material": f"同一合成材料 sha256={sha256_text(MATERIAL)}",
            "history": "同一组前序学员发言；不伪造 assistant 对话",
            "tools": tools["note"],
            "budget": BUDGET["note"],
            "version": f"冻结基线 {BASE_COMMIT}",
        },
        "model": {
            "providerModelId": None,
            "status": "NOT RUN",
            "providerCalls": 0,
            "selectionNote": "真实模型由后续获授权对照任务选择；本离线报告不记录胜负。",
        },
        "instructions": instructions,
        "material": {
            "included": True,
            "text": MATERIAL,
            "sha256": sha256_text(MATERIAL),
            "sourceRef": SOURCE_REF,
        },
        "history": {
            "policy": "prior_learner_turns_only_no_fabricated_assistant_history",
            "assistantMessagesIncluded": False,
            "transport": (
                "app.services.agent.prompt.render_prompt"
                if arm_id == "zhifan_current"
                else "plain_chat_history"
            ),
            "turnHistorySha256": {
                turn["turn"]: turn["frozenInput"]["historySha256"] for turn in turns
            },
        },
        "tools": tools,
        "budget": dict(BUDGET),
        "versions": {
            "gitSha": _git_rev("HEAD"),
            "gitTree": _git_rev("HEAD^{tree}"),
            "frozenBaseCommit": BASE_COMMIT,
            "systemPromptSha256": instructions["sha256"],
            "skillSourceCommit": (
                OFFICIAL_COMMIT if arm_id == "jane_street_tutor" else None
            ),
            "residentContractSha256": (
                frozen.get("residentContractSha256")
                if arm_id == "zhifan_current"
                else None
            ),
            "currentProductionMatchesFrozen": (
                current["matchesFrozen"] if arm_id == "zhifan_current" else None
            ),
        },
        "turns": turns,
    }


def run_replay() -> dict[str, Any]:
    official = load_official_source()
    frozen, baseline_failures = load_frozen_baseline()
    current = compare_current_production(frozen)
    controlled = run_controlled_replay()
    arms = [
        _build_arm(
            "ordinary_model", "普通模型（无导师技能）", frozen, official, current
        ),
        _build_arm(
            "jane_street_tutor", "Jane Street Socratic Tutor（官方原版隔离）",
            frozen, official, current,
        ),
        _build_arm("zhifan_current", "当前知返（冻结基线）", frozen, official, current),
    ]
    failures = (
        list(official.get("failures") or [])
        + baseline_failures
        + list(controlled["summary"]["failureReasons"])
    )
    git_sha = _git_rev("HEAD")
    git_tree = _git_rev("HEAD^{tree}")
    return {
        "schema": SCHEMA,
        "gitSha": git_sha,
        "gitTree": git_tree,
        "baseline": {
            "schema": frozen.get("schema"),
            "frozenBaseCommit": frozen.get("baseCommit"),
            "frozenBaseTree": frozen.get("baseTree"),
            "frozenDigest": frozen.get("contentSha256"),
            "pinnedDigest": ZHIFAN_BASELINE_DIGEST,
            "integrityOk": not baseline_failures,
            "failures": baseline_failures,
            "currentProduction": current,
            "matchesFrozen": current["matchesFrozen"],
        },
        "versions": {
            "gitSha": git_sha,
            "gitTree": git_tree,
            "baseCommit": BASE_COMMIT,
            "baseTree": BASE_TREE,
            "materialSha256": sha256_text(MATERIAL),
            "frozenResidentContractSha256": frozen.get("residentContractSha256"),
            "systemPromptSha256": frozen.get("systemPromptSha256"),
            "skillCatalog": list(frozen.get("skillCatalog", [])),
            "officialSkillSha256": OFFICIAL_SKILL_SHA256,
            "officialLicenseSha256": OFFICIAL_LICENSE_SHA256,
            "zhifanBaselineDigest": ZHIFAN_BASELINE_DIGEST,
        },
        "evidence": {
            "levels": {
                "L1": "确定性断言：固定材料、五轮输入、冻结旧版回放、官方校验值。",
                "L2": "受控回放：合成夹具回复经过泄题与一问多题检测器；不是模型输出。",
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
                "note": (
                    "固定合成材料与发言；无临时路径、用户数据或凭据；"
                    "受控夹具标明合成。"
                ),
            },
        },
        "references": {
            "fourBuiltInSkills": {
                "issue": 150,
                "catalogSource": "backend/app/services/agent/skills/catalog.py",
                "skillIds": list(SKILL_IDS),
            },
            "residentContract": {
                "pr": 772,
                "source": "backend/app/services/agent/prompt.py",
                "frozenSha256": frozen.get("residentContractSha256"),
                "currentSha256": current["residentContractSha256"],
            },
            "officialSource": {
                "repository": OFFICIAL_REPOSITORY,
                "pinnedCommit": OFFICIAL_COMMIT,
                "lastSkillCommit": OFFICIAL_PATH_COMMIT,
                "license": "MIT",
                "skillSha256": OFFICIAL_SKILL_SHA256,
                "licenseSha256": OFFICIAL_LICENSE_SHA256,
                "skillBlobSha": OFFICIAL_SKILL_BLOB_SHA,
                "licenseBlobSha": OFFICIAL_LICENSE_BLOB_SHA,
                "provenance": dict(official["provenance"]),
            },
            "compressionAudit": _compression_audit(current, frozen),
        },
        "inputs": {
            "material": {
                "text": MATERIAL,
                "sha256": sha256_text(MATERIAL),
                "sourceRef": SOURCE_REF,
            },
            "questions": [dict(question) for question in QUESTIONS],
            "clock": BASE_TIME.isoformat(timespec="seconds"),
            "turnOrder": list(TURN_ORDER),
            "learnerMessages": dict(LEARNER_MESSAGES),
            "budget": dict(BUDGET),
            "frozenZhifanBaseline": {
                "schema": frozen.get("schema"),
                "baseCommit": frozen.get("baseCommit"),
                "baseTree": frozen.get("baseTree"),
                "contentSha256": frozen.get("contentSha256"),
                "systemPromptSha256": frozen.get("systemPromptSha256"),
                "residentContractSha256": frozen.get("residentContractSha256"),
                "contextSha256": frozen.get("contextSha256"),
                "turnPromptSha256": {
                    turn["id"]: turn.get("promptSha256")
                    for turn in frozen.get("turns", [])
                },
            },
        },
        "arms": arms,
        "controlledReplay": controlled,
        "summary": {
            "armCount": len(arms),
            "turnCount": sum(len(arm["turns"]) for arm in arms),
            "controlledReplayCases": controlled["summary"]["caseCount"],
            "passed": 1 if not failures else 0,
            "failed": len(failures),
            "failureReasons": failures,
        },
    }


def last_summary_line(report: Mapping[str, Any]) -> str:
    summary = report["summary"]
    return (
        f"tutor-baseline-replay: arms={summary['armCount']} "
        f"turns={summary['turnCount']} "
        f"controlled={summary['controlledReplayCases']} "
        f"passed={summary['passed']} failed={summary['failed']}"
    )


def default_report_path() -> Path:
    return MODULE_DIR / "out" / "tutor-baseline" / "report.json"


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
