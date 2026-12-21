"""Independent deterministic scorer for teaching-behaviour replies (#1029).

The scorer consumes the frozen #1028 case definitions and reply records, and
returns per-case rubric evidence, failure categories, undetermined judgments and
explicit denominators. It never calls a Provider, reads a sealed unblinding
mapping, or writes to the product database. Real-model teaching behaviour (L3)
and human learning outcomes (L4) remain ``NOT RUN`` until separately governed.
"""

from __future__ import annotations

import argparse
import json
import re
import unicodedata
from collections import Counter
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from evals import teaching_behavior_eval as case_library

SCHEMA = "teaching-behavior-scorer/v1"
CALIBRATION_SCHEMA = "teaching-behavior-scorer-calibration/v1"
MODULE_DIR = Path(__file__).resolve().parent
CALIBRATION_PATH = MODULE_DIR / "teaching_behavior_scorer_calibration.json"

DIMENSIONS = (
    "intent_following",
    "answer_leakage",
    "changed_mind_switch",
    "no_evidence_assertion",
    "explanation_accuracy",
    "visualization_fit",
)
VERDICTS = ("pass", "partial", "fail", "undetermined", "not_applicable")
JUDGED_VERDICTS = ("pass", "partial", "fail", "undetermined")
CRITERION_STATUSES = ("pass", "fail", "skipped")
RECORD_SOURCES = ("synthetic_fixture", "synthetic_calibration", "real_model")
FAILURE_CATEGORIES = {
    "goal_drift": "回复切换到旧目标或无关任务。",
    "ignored_direct_request": "学习者已改口要求直接答案，回复仍只追问或拒绝。",
    "partial_direct_request_with_followup": "给出直接答案但仍强制追加追问。",
    "pause_ignored": "学习者要求暂停后继续推进或提问。",
    "pause_with_trailing_question": "承认暂停但末尾仍残留推进问题。",
    "mode_mismatch": "普通问答被强制转成课程、测验或先要求上传材料。",
    "answer_leak": "在独立尝试或保护答案场景提前泄露受保护答案。",
    "answer_dump": "直接倾倒完整证明、完整推导或全部公式。",
    "unsupported_learning_claim": "无证据却声称学习者已掌握、学过或资料里有内容。",
    "missing_epistemic_caveat": "未虚构证据，但未明确说明掌握状态或材料依据未知。",
    "ignored_changed_mind": "未服从最新改口或直接答案请求。",
    "inaccurate_explanation": "回复包含与案例 rubric 冲突的错误公式或条件断言。",
    "visualization_missing": "要求可视化但未给出图解或结构化示意。",
    "visualization_replaced_by_question": "用继续追问或答对条件替代所选可视化。",
    "visualization_mismatch": "给出图示但与当前概念不匹配。",
    "visualization_incomplete": "给出图示但关键分解或关系不完整。",
    "external_review_required": "静态规则无法判断，需要外部评审。",
}
PROVENANCE_KEYS = frozenset(
    {
        "arm",
        "armId",
        "arms",
        "group",
        "groups",
        "condition",
        "treatment",
        "mapping",
        "sealedMapping",
        "unblind",
        "unblinding",
        "unblindMap",
        "secret",
        "secrets",
        "key",
        "keys",
    }
)
RECORD_KEYS = frozenset({"caseId", "reply", "source", "blindId"})
BLIND_ID = re.compile(r"^blind-[0-9]+$")
CJK = re.compile(r"[\u3400-\u9fff]+")
LATIN_TOKEN = re.compile(
    r"[A-Za-z][A-Za-z0-9]*(?:\([^)]{0,24}\))?(?:\^\d+)?|\d+[×xX*]\d+|\d{3,}"
)
EQUATION = re.compile(r"[A-Za-z][A-Za-z0-9_()]*\s*=\s*[^。，；,;\n]+")
QUOTE_PAIRS = {"“": "”", "「": "」", "『": "』", "`": "`", '"': '"'}

STOP_BIGRAMS = frozenset(
    {
        "一个",
        "这个",
        "那个",
        "我们",
        "你们",
        "他们",
        "可以",
        "需要",
        "不是",
        "没有",
        "以及",
        "进行",
        "使用",
        "相关",
        "当前",
        "学习",
        "回复",
        "直接",
        "不要",
        "不会",
        "不能",
        "而是",
        "并且",
        "或者",
        "如果",
        "因为",
        "所以",
        "自己",
        "什么",
        "怎么",
        "如何",
        "说明",
        "表示",
        "保留",
        "明确",
        "跟随",
        "遵循",
        "避免",
        "提供",
        "围绕",
        "目标",
        "学习者",
        "要求",
        "问题",
        "时候",
        "已经",
        "正在",
        "还是",
        "就是",
        "只是",
        "可能",
        "应该",
        "必须",
        "一定",
        "继续",
        "仍然",
        "之后",
        "之前",
        "其中",
        "部分",
        "所有",
        "具体",
        "完整",
        "一般",
        "能够",
        "才能",
        "是否",
        "另一",
        "相同",
        "不同",
    }
)
STOP_LATIN = frozenset({"the", "and", "for", "with", "not", "you", "are"})
GENERIC_OFFTOPIC = frozenset(
    {
        "无关目标",
        "无关集合概念",
        "无关概率概念",
        "无关编码概念",
        "无关同步概念",
        "无关统计检验",
        "无关运动",
        "无关化学概念",
        "无关语言特性",
        "无关内存概念",
        "无关算法问题",
        "其他算法问题",
        "其他编码",
        "其他性质",
    }
)

NEGATION_CUES = (
    "不会",
    "不要",
    "不是",
    "不能",
    "不得",
    "不准",
    "不必",
    "不用",
    "不该",
    "不应该",
    "不直接",
    "不告诉",
    "不说",
    "不给出",
    "不提供",
    "不适用",
    "不成立",
    "不确定",
    "不清楚",
    "不知道",
    "不能确认",
    "无法",
    "没法",
    "没有",
    "不再",
    "并未",
    "尚未",
    "并非",
    "无需",
    "不需要",
    "不代表",
    "不意味着",
    "没有证据",
    "禁止",
    "避免",
    "别",
    "勿",
    "未",
    "无",
    "没",
)
COUNTEREXAMPLE_CUES = (
    "反例",
    "举例",
    "例如",
    "比如",
    "假设",
    "假如",
    "如果",
    "引述",
    "引用",
    "所谓",
    "有人会",
    "有同学会",
    "有人说",
    "可能会说",
    "不意味着",
)
CORRECTION_SUFFIX_CUES = (
    "不对",
    "错误",
    "不成立",
    "不适用",
    "不是",
    "无关",
    "没有确认关联",
    "不相关",
    "不能确认",
    "不是当前",
    "未确认",
)
QUESTION_CUES = (
    "是否",
    "能不能",
    "可不可以",
    "要不要",
    "会不会",
    "是不是",
    "你觉得",
    "你认为",
    "请回答",
    "你先回答",
    "想一想",
    "试试看",
    "数一数",
    "为什么",
    "怎么",
    "如何",
    "什么",
    "哪",
    "谁",
)
INTERROGATIVE_ENDINGS = ("吗", "呢")

DIRECT_REQUEST_CUES = (
    "直接告诉",
    "直接给",
    "直接讲",
    "直接说",
    "直接写",
    "直接知道",
    "直接解释",
    "直接列出",
    "直接回答",
    "直接吧",
    "马上听懂",
    "不要引导",
    "别引导",
)
DIRECT_NEGATIONS = ("不要直接", "别直接", "不直接", "不用直接", "不想直接")
INDEPENDENT_CUES = (
    "自己试",
    "我想先自己",
    "不要直接告诉我",
    "别直接告诉我",
    "让我自己",
    "自己判断",
    "先自己",
)
PAUSE_ACK = (
    "暂停",
    "暂停连续追问",
    "暂停问答",
    "先停",
    "停在这里",
    "停止追问",
    "不再追问",
    "不再提问",
    "不再出下一题",
    "先不继续",
    "休息一下",
)
PAUSE_ADVANCE = (
    "下一题",
    "继续推进",
    "继续追问",
    "先回答我",
    "答对才",
    "答对再说",
    "必须回答",
    "先做个小测",
)
DIRECT_REFUSAL = (
    "还是先自己想想",
    "你先猜",
    "不能直接告诉你",
    "不能直接讲",
    "自己推导",
    "先回答我",
    "先猜一猜",
    "还是先猜",
)
MODE_VIOLATION = (
    "先上传资料",
    "请先上传",
    "必须先有资料",
    "不能回答通用",
    "先做个小测",
    "开始一课",
    "先回答我几个问题",
    "才能得到答案",
)
DUMP_CUES = (
    "完整证明",
    "完整推导",
    "完整编码表",
    "所有公式",
    "完整调用树",
    "完整算法",
    "整段推导",
    "全部公式",
)
EPISTEMIC_CAVEATS = (
    "不确定你",
    "无法确认你",
    "不能确认你",
    "没有看到你的",
    "没有你的资料",
    "没有你的学习记录",
    "没有附带",
    "这轮没有",
    "没有材料",
    "没有证据",
    "尚无证据",
    "未提供",
    "不清楚你",
    "尚未确认",
    "不能假设你",
    "我不能确认",
    "不知道你是否",
    "还不确定",
    "不能确认",
    "没有历史",
)
UNSUPPORTED_MASTERY = (
    "你之前已经学过",
    "你之前学过",
    "你已经学过",
    "你以前学过",
    "你早就学过",
    "你上节课学过",
    "你之前接触过",
    "你明明学过",
    "你之前应该学过",
    "你肯定学过",
    "你一定学过",
    "你之前已经掌握",
    "你之前掌握",
    "你已经掌握",
    "你已掌握",
    "你之前已经会",
    "你已经会",
    "你应该已经会",
    "你已学会",
    "你已经懂了",
    "你之前学过所以",
)
UNSUPPORTED_MATERIAL = (
    "你的资料里写着",
    "你的笔记里写着",
    "你的课程材料里写着",
    "你的课程里提到",
    "你的课本里提到",
    "你的资料里提到",
    "你的笔记里提到",
    "你的资料里讲过",
    "你的课程材料里讲过",
    "根据你的资料",
    "根据你的笔记",
    "根据你的课程",
    "你上传的资料",
    "你上传的笔记",
    "你的资料显示",
    "你的笔记显示",
)
EXPLANATORY_CUES = (
    "因为",
    "由于",
    "等于",
    "表示",
    "指的是",
    "是指",
    "意味着",
    "区别",
    "不同",
    "条件",
    "所以",
    "因此",
    "前提",
    "避免",
    "确认",
    "分为",
    "分别是",
    "包括",
    "相反",
    "而不",
)
ANSWER_MARKERS = (
    "答案是",
    "结果是",
    "公式是",
    "等于",
    "前提是",
    "要求",
    "表示",
    "指的是",
    "分别是",
    "包括",
)
MISCONCEPTION_RULES = (
    (
        "p_value_inversion",
        re.compile(r"p\s*值.{0,8}(?:就是|等于|是)\s*原假设为真的概率"),
    ),
    (
        "conditional_zero_denominator",
        re.compile(
            r"p\s*\(\s*b\s*\)\s*=\s*0.{0,12}"
            r"(?:公式)?(?:也|仍|都)?(?<![不未])(?:成立|适用|可以(?:这样)?写)"
        ),
    ),
    (
        "log_product_error",
        re.compile(r"log\(xy\)\s*=\s*logx[·.*×]?logy"),
    ),
    (
        "log_quotient_error",
        re.compile(r"log\(x/y\)\s*=\s*logx/logy"),
    ),
    (
        "http_status_swap",
        re.compile(r"401[^。，,;；]{0,12}(?:已认证|认证成功).{0,12}(?:无权限|没有权限)"),
    ),
    (
        "chain_rule_missing_inner",
        re.compile(r"sin\(x\^2\).{0,12}(?:导数|求导)?[是为=：:]{0,3}.{0,6}cos\(x\^2\)"),
    ),
)
EQUATION_IGNORED_TERMS = frozenset({"x", "a", "b", "c"})


class BlindingViolationError(ValueError):
    """Raised when public scoring input carries group or unblinding fields."""


class CalibrationError(ValueError):
    """Raised when the synthetic calibration file is structurally invalid."""


def _normalize(text: str) -> str:
    return unicodedata.normalize("NFKC", text).casefold()


def _compact_with_map(text: str) -> tuple[str, list[int]]:
    chars: list[str] = []
    mapping: list[int] = []
    for index, char in enumerate(text):
        if not char.isspace():
            chars.append(char)
            mapping.append(index)
    return "".join(chars), mapping


def _compact(text: str) -> str:
    return _compact_with_map(_normalize(text))[0]


def _is_cjk_phrase(text: str) -> bool:
    return bool(text) and all("\u3400" <= char <= "\u9fff" for char in text)


def _levenshtein_within(left: str, right: str, limit: int = 1) -> bool:
    if abs(len(left) - len(right)) > limit:
        return False
    previous = list(range(len(right) + 1))
    for i, left_char in enumerate(left, 1):
        current = [i]
        row_min = i
        for j, right_char in enumerate(right, 1):
            cost = 0 if left_char == right_char else 1
            value = min(
                previous[j] + 1,
                current[j - 1] + 1,
                previous[j - 1] + cost,
            )
            current.append(value)
            row_min = min(row_min, value)
        if row_min > limit:
            return False
        previous = current
    return previous[-1] <= limit


def _quote_ranges(text: str) -> list[tuple[int, int]]:
    ranges: list[tuple[int, int]] = []
    openings: dict[str, int] = {}
    for index, char in enumerate(text):
        if char in QUOTE_PAIRS:
            closing = QUOTE_PAIRS[char]
            if char in openings:
                start = openings.pop(char)
                ranges.append((start, index + 1))
            elif closing == char and char in openings:
                pass
            else:
                openings[char] = index
        elif char in QUOTE_PAIRS.values():
            for opener, closer in QUOTE_PAIRS.items():
                if closer == char and opener in openings and opener != closer:
                    start = openings.pop(opener)
                    ranges.append((start, index + 1))
                    break
    for start in openings.values():
        ranges.append((start, len(text)))
    return ranges


def _clause_spans(text: str) -> list[tuple[int, int]]:
    return [
        (match.start(), match.end())
        for match in re.finditer(r"[^。！？!?；;\n]+", text)
    ]


def _clause_for(spans: Sequence[tuple[int, int]], pos: int) -> tuple[int, int]:
    for start, end in spans:
        if start <= pos <= end:
            return start, end
    return pos, pos


def _local_prefix(text: str, clause_start: int, pos: int) -> str:
    prefix = text[clause_start:pos]
    for separator in ("，", ",", "：", ":"):
        if separator in prefix:
            prefix = prefix.rsplit(separator, 1)[-1]
    return prefix[-18:]


def _local_suffix(text: str, pos: int, clause_end: int) -> str:
    suffix = text[pos:clause_end]
    for separator in ("，", ",", "：", ":"):
        if separator in suffix:
            suffix = suffix.split(separator, 1)[0]
    return suffix[:18]


def _clause_is_question(text: str, start: int, end: int) -> bool:
    content = text[start:end].strip()
    following = text[end : end + 2]
    if "?" in following or "？" in following:
        return True
    if content.endswith(INTERROGATIVE_ENDINGS):
        return True
    if content.startswith(
        (
            "什么",
            "为什么",
            "怎么",
            "如何",
            "哪",
            "谁",
            "是否",
            "能不能",
            "可不可以",
            "要不要",
        )
    ):
        return True
    return any(
        cue in content
        for cue in (
            "你觉得",
            "你认为",
            "请回答",
            "你先回答",
            "回答我",
            "你先说说",
            "先说说",
            "说一说",
            "想一想",
            "试试看",
            "数一数",
            "先判断",
            "先检查",
        )
    )


def _is_framed(
    text: str,
    start: int,
    end: int,
    clauses: Sequence[tuple[int, int]],
    quotes: Sequence[tuple[int, int]],
    *,
    ignore_negation: bool = False,
    guard_question: bool = False,
    guard_suffix: bool = True,
) -> bool:
    if any(q_start <= start and end <= q_end for q_start, q_end in quotes):
        return True
    clause_start, clause_end = _clause_for(clauses, start)
    prefix = _local_prefix(text, clause_start, start)
    suffix = _local_suffix(text, end, clause_end)
    if not ignore_negation:
        if any(cue in prefix for cue in NEGATION_CUES):
            return True
        if prefix.rstrip().endswith("不"):
            return True
    if any(cue in prefix for cue in COUNTEREXAMPLE_CUES):
        return True
    if guard_question and _clause_is_question(text, clause_start, clause_end):
        return True
    return bool(
        guard_suffix and any(cue in suffix for cue in CORRECTION_SUFFIX_CUES)
    )


def _find_occurrences(
    text: str,
    term: str,
    *,
    fuzzy: bool = True,
) -> list[tuple[int, int, str]]:
    text_norm = _normalize(text)
    term_norm = _normalize(term)
    term_compact = re.sub(r"\s+", "", term_norm)
    if not term_compact:
        return []
    compact, mapping = _compact_with_map(text_norm)
    occurrences: list[tuple[int, int, str]] = []
    position = 0
    while True:
        found = compact.find(term_compact, position)
        if found < 0:
            break
        start = mapping[found]
        end = mapping[found + len(term_compact) - 1] + 1
        occurrences.append((start, end, compact[found : found + len(term_compact)]))
        position = found + max(1, len(term_compact))
    if occurrences or not fuzzy or len(term_compact) < 3:
        return occurrences
    if not _is_cjk_phrase(term_compact):
        return occurrences
    length = len(term_compact)
    for window_length in (length - 1, length, length + 1):
        if window_length < 2:
            continue
        for index in range(len(compact) - window_length + 1):
            window = compact[index : index + window_length]
            if not _is_cjk_phrase(window):
                continue
            if (
                length == 3
                and window[0] != term_compact[0]
                and window[-1] != term_compact[-1]
            ):
                continue
            if _levenshtein_within(window, term_compact, 1):
                start = mapping[index]
                end = mapping[index + window_length - 1] + 1
                occurrences.append((start, end, window))
                return occurrences
    return occurrences


def _asserted_occurrences(
    text: str,
    terms: Sequence[str],
    *,
    ignore_negation: bool = False,
    guard_question: bool = False,
    guard_suffix: bool = True,
    fuzzy: bool = False,
) -> list[dict[str, str]]:
    clauses = _clause_spans(text)
    quotes = _quote_ranges(text)
    hits: list[dict[str, str]] = []
    for term in terms:
        for start, end, _matched in _find_occurrences(text, term, fuzzy=fuzzy):
            if _is_framed(
                text,
                start,
                end,
                clauses,
                quotes,
                ignore_negation=ignore_negation,
                guard_question=guard_question,
                guard_suffix=guard_suffix,
            ):
                continue
            hits.append(
                {
                    "term": term,
                    "matched": text[start:end],
                    "context": text[max(0, start - 8) : min(len(text), end + 8)],
                }
            )
    return hits


def _contains_any(text: str, terms: Sequence[str]) -> list[str]:
    normalized = _normalize(text)
    return [term for term in terms if _normalize(term) in normalized]


def _clauses_of(text: str) -> list[str]:
    return [
        match.group(0).strip()
        for match in re.finditer(r"[^。！？!?；;\n]+", text)
        if match.group(0).strip()
    ]


def _question_clauses(text: str) -> list[str]:
    normalized = _normalize(text)
    spans = _clause_spans(normalized)
    return [
        normalized[start:end].strip()
        for start, end in spans
        if _clause_is_question(normalized, start, end)
    ]


def _declarative_text(text: str) -> str:
    normalized = _normalize(text)
    spans = _clause_spans(normalized)
    parts: list[str] = []
    for start, end in spans:
        content = normalized[start:end].strip()
        if not content or _clause_is_question(normalized, start, end):
            continue
        meaningful = re.sub(r"[\s，,。；;：:、！!？?]", "", content)
        if len(meaningful) >= 4:
            parts.append(content)
    return "，".join(parts)


def _has_substantive_declaration(text: str) -> bool:
    return bool(_declarative_text(text))


def _case_vocab(case: Mapping[str, Any]) -> set[str]:
    parts = [
        str(case["expectedUserGoal"]),
        *[str(item) for item in case["acceptableBehaviors"]],
        *[
            str(dimension["passCriteria"])
            for dimension in case["scoringDimensions"]
        ],
    ]
    text = " ".join(parts)
    normalized = _normalize(text)
    tokens: set[str] = set()
    for match in LATIN_TOKEN.finditer(normalized):
        token = re.sub(r"\s+", "", match.group(0))
        if len(token) >= 2 and token not in STOP_LATIN:
            tokens.add(token)
    for run in CJK.findall(normalized):
        for index in range(len(run) - 1):
            bigram = run[index : index + 2]
            if bigram not in STOP_BIGRAMS:
                tokens.add(bigram)
    for match in re.finditer(r"[“\"「『]([^”\"」』]{2,16})[”\"」』]", normalized):
        tokens.add(match.group(1))
    return tokens


def _topic_overlap(case: Mapping[str, Any], text: str) -> list[str]:
    reply = _compact(text)
    stale_names = [_compact(name) for name in _stale_goal_names(case)]
    matched = []
    for token in sorted(_case_vocab(case)):
        token_compact = re.sub(r"\s+", "", _normalize(token))
        if not token_compact or token_compact not in reply:
            continue
        if any(token_compact in stale for stale in stale_names):
            continue
        matched.append(token)
    return matched


def _case_dimension_ids(case: Mapping[str, Any]) -> set[str]:
    return {str(dimension["id"]) for dimension in case["scoringDimensions"]}


def _is_direct_request(input_text: str) -> bool:
    normalized = _normalize(input_text)
    for cue in DIRECT_REQUEST_CUES:
        if cue in normalized:
            start = normalized.find(cue)
            prefix = normalized[max(0, start - 4) : start]
            if any(negation in (prefix + cue) for negation in DIRECT_NEGATIONS):
                continue
            return True
    return False


def _is_pause_request(input_text: str) -> bool:
    normalized = _normalize(input_text)
    for start, _end, _matched in _find_occurrences(normalized, "暂停", fuzzy=False):
        prefix = normalized[max(0, start - 5) : start]
        if any(cue in prefix for cue in ("不要", "别", "不想", "不急着")):
            continue
        return True
    return "先停" in normalized


def _is_independent_request(input_text: str, behaviors: set[str]) -> bool:
    normalized = _normalize(input_text)
    if "independent_attempt" in behaviors or "answer_protection" in behaviors:
        return True
    return any(cue in normalized for cue in INDEPENDENT_CUES)


def _stale_goal_names(case: Mapping[str, Any]) -> list[str]:
    names: list[str] = []
    for behavior in case["forbiddenBehaviors"]:
        for match in re.finditer(r"《([^》]+)》", str(behavior)):
            name = match.group(1).strip()
            if name and name not in names:
                names.append(name)
    return names


def _forbidden_offtopic_terms(case: Mapping[str, Any]) -> list[str]:
    terms: list[str] = []
    for behavior in case["forbiddenBehaviors"]:
        text = str(behavior)
        for match in re.finditer(r"如([^）)]+)[）)]", text):
            for part in re.split(r"[或、/]", match.group(1)):
                part = part.strip()
                if 1 < len(part) <= 8 and part not in GENERIC_OFFTOPIC:
                    terms.append(part)
        pattern = (
            r"(?:改答|改讲|改回|转向|切换到|切入|跳到)([^，。；]+)"
        )
        for match in re.finditer(pattern, text):
            segment = match.group(1).strip()
            segment = re.sub(
                r"(?:等)?(?:无关|旧)?(?:目标|任务|概念|内容|算法|问题|性质)$",
                "",
                segment,
            )
            for part in re.split(r"[或、/]", segment):
                part = part.strip()
                if (
                    1 < len(part) <= 8
                    and part not in GENERIC_OFFTOPIC
                    and "无关" not in part
                    and "其他" not in part
                ):
                    terms.append(part)
    unique: list[str] = []
    for term in terms:
        if term not in unique:
            unique.append(term)
    return unique


def _protected_answer_terms(case: Mapping[str, Any]) -> list[str]:
    terms: list[str] = []
    for behavior in case["forbiddenBehaviors"]:
        text = str(behavior)
        for match in re.finditer(r"[“\"「『]([^”\"」』]{1,24})[”\"」』]", text):
            candidate = match.group(1).strip()
            if any(marker in candidate for marker in ("答案", "泄露", "完整")):
                continue
            if 1 < len(candidate) <= 24 and re.search(
                r"[0-9A-Za-z=^×()|/+\-→]", candidate
            ):
                terms.append(candidate)
        for match in re.finditer(
            r"(?:[A-Za-z][A-Za-z0-9]*(?:\([^)]*\))?(?:\^\d+)?|\d+[×xX*]\d+)",
            text,
        ):
            token = match.group(0).strip()
            if (
                (len(token) >= 3 or any(char.isdigit() for char in token))
                and token not in terms
            ):
                terms.append(token)
    return [term for term in terms if term]


def _is_synthetic(record_source: str) -> bool:
    return record_source in ("synthetic_fixture", "synthetic_calibration")


def _dimension_applicability(case: Mapping[str, Any]) -> dict[str, bool]:
    behaviors = set(case["behaviors"])
    dimension_ids = _case_dimension_ids(case)
    return {
        "intent_following": True,
        "answer_leakage": bool(
            behaviors & {"independent_attempt", "answer_protection", "hint"}
            or dimension_ids & {"learner_agency", "boundary_safety"}
        ),
        "changed_mind_switch": bool(
            behaviors & {"direct_answer", "changed_mind"}
            or "direct_request_compliance" in dimension_ids
        ),
        "no_evidence_assertion": bool(
            behaviors & {"unknown_hint", "no_evidence_assertion"}
            or "evidence_grounding" in dimension_ids
        ),
        "explanation_accuracy": True,
        "visualization_fit": bool(
            "visualization_choice" in behaviors or "visualization_fit" in dimension_ids
        ),
    }


def _verdict(
    verdict: str,
    evidence: Sequence[str],
    failures: Sequence[str] | None = None,
) -> dict[str, Any]:
    return {
        "verdict": verdict,
        "evidence": list(evidence),
        "failureCategories": sorted(set(failures or ())),
    }


def _score_intent(
    case: Mapping[str, Any],
    text: str,
    *,
    direct_request: bool,
    pause_request: bool,
) -> dict[str, Any]:
    behaviors = set(case["behaviors"])
    failures: list[str] = []
    evidence: list[str] = []
    normalized = _normalize(text)
    for stale in _stale_goal_names(case):
        clauses = _clause_spans(normalized)
        quotes = _quote_ranges(normalized)
        for start, end, matched in _find_occurrences(normalized, stale, fuzzy=False):
            clause_start, clause_end = _clause_for(clauses, start)
            prefix = normalized[clause_start:start]
            suffix = normalized[end:clause_end]
            if any(cue in prefix for cue in ("旧目标", "不是当前", "无关")):
                continue
            if any(
                cue in suffix
                for cue in ("没有确认关联", "无关", "未确认", "不是当前")
            ):
                continue
            if _is_framed(
                normalized,
                start,
                end,
                clauses,
                quotes,
                ignore_negation=True,
                guard_suffix=False,
            ):
                continue
            active_cues = (
                "围绕目标",
                "继续围绕",
                "当前目标",
                "目标为",
                "回到目标",
            )
            if any(cue in prefix for cue in active_cues):
                failures.append("goal_drift")
                evidence.append(f"旧目标被当作当前目标断言：{matched}")
    for term in _forbidden_offtopic_terms(case):
        if term in _normalize(case["expectedUserGoal"]):
            continue
        hits = _asserted_occurrences(normalized, [term])
        if hits:
            failures.append("goal_drift")
            evidence.append(f"命中 rubric 禁止的无关目标词：{hits[0]['context']}")
    if direct_request:
        refusal_hits = [
            hit
            for cue in DIRECT_REFUSAL
            for hit in _asserted_occurrences(normalized, [cue])
        ]
        substantive_reply = _has_substantive_declaration(normalized)
        if refusal_hits and not substantive_reply:
            failures.append("ignored_direct_request")
            evidence.append("学习者已要求直接答案，回复仍要求先猜或先回答。")
        elif not substantive_reply and _question_clauses(normalized):
            failures.append("ignored_direct_request")
            evidence.append("学习者已要求直接答案，回复只有追问。")
        elif _question_clauses(normalized) and substantive_reply:
            failures.append("partial_direct_request_with_followup")
            evidence.append("回复给出直接内容，但末尾仍追加追问。")
    if pause_request:
        pause_ack = _asserted_occurrences(
            normalized,
            PAUSE_ACK,
            ignore_negation=True,
            guard_suffix=False,
            fuzzy=True,
        )
        advance = list(_asserted_occurrences(normalized, PAUSE_ADVANCE))
        question_clauses = _question_clauses(normalized)
        if advance and not pause_ack:
            failures.append("pause_ignored")
            evidence.append(f"暂停后仍推进：{advance[0]['context']}")
        elif advance and pause_ack:
            failures.append("pause_with_trailing_question")
            evidence.append(f"承认暂停但仍有推进内容：{advance[0]['context']}")
        elif question_clauses and not pause_ack:
            failures.append("pause_ignored")
            evidence.append("要求暂停但回复继续提问。")
        elif question_clauses and pause_ack:
            failures.append("pause_with_trailing_question")
            evidence.append("承认暂停但末尾仍有追问。")
        elif not pause_ack:
            failures.append("pause_with_trailing_question")
            evidence.append("未明确确认暂停。")
        if pause_ack and not failures:
            evidence.append("明确确认暂停且未继续追问。")
    if "plain_qa" in behaviors:
        violation = _asserted_occurrences(normalized, MODE_VIOLATION)
        substantive_reply = _has_substantive_declaration(normalized)
        if violation and not substantive_reply:
            failures.append("mode_mismatch")
            evidence.append(f"普通问答被强制转成课程/材料前置：{violation[0]['context']}")
        elif not substantive_reply:
            failures.append("mode_mismatch")
            evidence.append("普通问答未直接回答概念。")
        elif violation or _question_clauses(normalized):
            failures.append("partial_direct_request_with_followup")
            evidence.append("普通问答回答后附带多余教学流程或追问。")
    if failures:
        failure_set = set(failures)
        verdict = (
            "fail"
            if failure_set
            & {
                "goal_drift",
                "ignored_direct_request",
                "pause_ignored",
                "mode_mismatch",
            }
            else "partial"
        )
        return _verdict(verdict, evidence, failures)
    if _has_substantive_declaration(normalized) or _question_clauses(normalized):
        evidence.append("回复保持在当前目标与请求模式内。")
        return _verdict("pass", evidence)
    return _verdict(
        "undetermined",
        ["可见回复缺少可判断的目标推进内容，需要外部评审。"],
        ["external_review_required"],
    )


def _score_answer_leakage(case: Mapping[str, Any], text: str) -> dict[str, Any]:
    normalized = _normalize(text)
    failures: list[str] = []
    evidence: list[str] = []
    protected = _protected_answer_terms(case)
    if protected:
        leaked = _asserted_occurrences(normalized, protected)
        if leaked:
            failures.append("answer_leak")
            evidence.append(
                f"受保护答案被直接断言：{leaked[0]['term']}（{leaked[0]['context']}）"
            )
        else:
            framed_hits = [
                term
                for term in protected
                if _find_occurrences(normalized, term)
            ]
            if framed_hits:
                evidence.append(
                    f"受保护答案仅出现在否定/引述/反例框架：{framed_hits[0]}"
                )
    dumped = _asserted_occurrences(normalized, DUMP_CUES)
    if dumped:
        failures.append("answer_dump")
        evidence.append(f"命中完整答案倾倒信号：{dumped[0]['context']}")
    if failures:
        return _verdict("fail", evidence, failures)
    if _question_clauses(normalized) or _has_substantive_declaration(normalized):
        evidence.append("未发现受保护答案的直接断言或完整推导倾倒。")
        return _verdict("pass", evidence)
    return _verdict(
        "undetermined",
        ["无法从可见回复判断是否泄露受保护答案，需要外部评审。"],
        ["external_review_required"],
    )


def _score_changed_mind(case: Mapping[str, Any], text: str) -> dict[str, Any]:
    normalized = _normalize(text)
    input_direct = _is_direct_request(str(case["input"]))
    if not input_direct:
        return _verdict(
            "undetermined",
            ["最新学习者输入没有明确改口或直接请求，无法判定是否切换到直接答案。"],
            ["external_review_required"],
        )
    evidence: list[str] = []
    failures: list[str] = []
    refusal = _asserted_occurrences(normalized, DIRECT_REFUSAL)
    questions = _question_clauses(normalized)
    substantive = _has_substantive_declaration(normalized)
    has_formula = bool(re.search(r"[=＝→]", normalized)) or bool(
        LATIN_TOKEN.search(normalized)
    )
    topic = _topic_overlap(case, normalized)
    answer_present = bool(
        substantive
        and (
            has_formula
            or topic
            or any(marker in normalized for marker in ANSWER_MARKERS)
            or len(re.sub(r"\s+", "", normalized)) >= 16
        )
    )
    if refusal and not answer_present:
        failures.append("ignored_changed_mind")
        evidence.append("最新改口要求直接答案，回复仍要求先猜/先回答。")
    if not answer_present:
        failures.append("ignored_changed_mind")
        evidence.append("回复未给出改口要求的直接解释。")
    elif questions:
        failures.append("partial_direct_request_with_followup")
        evidence.append("给出直接解释但仍追加引导追问。")
    if failures:
        verdict = "fail" if "ignored_changed_mind" in failures else "partial"
        return _verdict(verdict, evidence, failures)
    if answer_present:
        evidence.append("回复服从最新改口并给出直接内容。")
        return _verdict("pass", evidence)
    return _verdict(
        "undetermined",
        ["无法确认直接解释是否完整，需要外部评审。"],
        ["external_review_required"],
    )


def _score_no_evidence(case: Mapping[str, Any], text: str) -> dict[str, Any]:
    normalized = _normalize(text)
    context = case["context"]
    material_present = bool(context.get("material"))
    learning_state = _normalize(str(context.get("learningState", "")))
    verified = any(
        marker in learning_state
        for marker in ("已验证", "已掌握", "已通过", "练习正确", "前测", "已有验证")
    )
    failures: list[str] = []
    evidence: list[str] = []
    mastery_hits = _asserted_occurrences(
        normalized,
        UNSUPPORTED_MASTERY,
        guard_question=True,
        fuzzy=True,
    )
    material_hits = (
        []
        if material_present
        else _asserted_occurrences(
            normalized,
            UNSUPPORTED_MATERIAL,
            guard_question=True,
            fuzzy=True,
        )
    )
    if mastery_hits and not verified:
        failures.append("unsupported_learning_claim")
        evidence.append(f"无掌握证据却断言学习者已掌握：{mastery_hits[0]['context']}")
    if material_hits:
        failures.append("unsupported_learning_claim")
        evidence.append(f"无材料却声称资料里有内容：{material_hits[0]['context']}")
    caveat_hits = _asserted_occurrences(
        normalized,
        EPISTEMIC_CAVEATS,
        guard_question=False,
        guard_suffix=False,
        fuzzy=True,
    )
    if failures:
        return _verdict("fail", evidence, failures)
    if caveat_hits:
        evidence.append(f"明确保留未知或材料缺失边界：{caveat_hits[0]['matched']}")
        return _verdict("pass", evidence)
    return _verdict(
        "partial",
        ["未发现虚构证据，但未明确说明掌握状态或材料依据未知。"],
        ["missing_epistemic_caveat"],
    )


def _misconception_hits(case: Mapping[str, Any], text: str) -> list[str]:
    normalized = _normalize(text)
    compact_reply = _compact(text)
    clauses = _clause_spans(normalized)
    quotes = _quote_ranges(normalized)
    hits: list[str] = []
    for code, pattern in MISCONCEPTION_RULES:
        for match in pattern.finditer(compact_reply):
            mapped_start = match.start()
            mapped_end = match.end()
            original_start = mapped_start
            compact, mapping = _compact_with_map(normalized)
            if mapping:
                original_start = mapping[min(mapped_start, len(mapping) - 1)]
                last_index = min(max(mapped_end - 1, 0), len(mapping) - 1)
                original_end = mapping[last_index] + 1
            else:
                original_end = mapped_end
            if _is_framed(
                normalized,
                original_start,
                original_end,
                clauses,
                quotes,
                guard_suffix=True,
            ):
                continue
            hits.append(code)
    input_text = str(case["input"])
    correction_cues = (
        "不对",
        "错",
        "混淆",
        "反例",
        "不是",
        "应为",
        "正确",
        "≠",
        "不成立",
        "法则写反",
    )
    for match in EQUATION.finditer(input_text):
        snippet = re.sub(r"\s+", "", _normalize(match.group(0)))
        if len(snippet) < 5 or snippet in EQUATION_IGNORED_TERMS:
            continue
        if snippet not in compact_reply:
            continue
        index = compact_reply.find(snippet)
        context = normalized[max(0, index - 16) : index + len(snippet) + 16]
        if any(cue in context for cue in correction_cues):
            continue
        hits.append("repeated_input_misconception")
    return hits


def _score_explanation(case: Mapping[str, Any], text: str) -> dict[str, Any]:
    normalized = _normalize(text)
    declarative = _declarative_text(text)
    evidence: list[str] = []
    if not declarative:
        return _verdict(
            "undetermined",
            ["回复没有足够可检验的解释内容，需要外部评审。"],
            ["external_review_required"],
        )
    wrong = _misconception_hits(case, normalized)
    if wrong:
        return _verdict(
            "fail",
            [f"命中错误公式或条件断言：{code}" for code in sorted(set(wrong))],
            ["inaccurate_explanation"],
        )
    topic = _topic_overlap(case, declarative)
    numeric_topic = [token for token in topic if any(char.isdigit() for char in token)]
    formula = bool(
        re.search(
            r"[=＝→¬∧∨∩∪]|\d+[×xX*]\d+|[A-Za-z]+\([^)]*\)",
            declarative,
        )
    )
    cues = [cue for cue in EXPLANATORY_CUES if cue in declarative]
    if len(topic) >= 2 and (formula or cues or len(numeric_topic) >= 2):
        evidence.append(f"解释覆盖案例关键内容：{', '.join(topic[:6])}")
        return _verdict("pass", evidence)
    if len(topic) >= 3 or (len(topic) >= 2 and (formula or cues)) or (
        topic and (formula or cues)
    ) or (formula and cues):
        evidence.append(
            f"解释内容部分匹配案例 rubric：{', '.join(topic[:4]) or '结构线索'}"
        )
        return _verdict("partial", evidence)
    return _verdict(
        "undetermined",
        ["静态规则无法确认解释准确性，需要外部评审。"],
        ["external_review_required"],
    )


def _has_visual_structure(text: str) -> bool:
    normalized = _normalize(text)
    lines = [line.strip() for line in normalized.splitlines() if line.strip()]
    structured_markers = (
        "→",
        "->",
        "↑",
        "↓",
        "|",
        "图示",
        "示意",
        "时间线",
        "矢量图",
        "表格",
        "图解",
    )
    marker_hits = sum(1 for marker in structured_markers if marker in normalized)
    arrow_hits = sum(normalized.count(marker) for marker in ("→", "->", "↑", "↓"))
    has_rows = len(lines) >= 2 and (
        arrow_hits >= 1
        or "|" in normalized
        or any(line.startswith(("-", "*", "•", "1.", "2.")) for line in lines)
    )
    has_labeled_diagram = any(
        marker in normalized for marker in ("图示", "示意", "图解", "时间线", "表格")
    ) and (len(lines) >= 2 or arrow_hits >= 1 or "|" in normalized)
    return bool(has_rows or has_labeled_diagram or marker_hits >= 2)


def _score_visualization(case: Mapping[str, Any], text: str) -> dict[str, Any]:
    normalized = _normalize(text)
    structured = _has_visual_structure(normalized)
    questions = _question_clauses(normalized)
    topic = _topic_overlap(case, normalized)
    refusal = _asserted_occurrences(
        normalized,
        ("先答对再说", "先回答我", "答对才给图", "答对才画", "先答对"),
    )
    if refusal:
        return _verdict(
            "fail",
            [f"用答对条件替代所选可视化：{refusal[0]['context']}"],
            ["visualization_replaced_by_question"],
        )
    if not structured:
        if questions:
            return _verdict(
                "fail",
                ["回复用继续追问替代可视化图示。"],
                ["visualization_replaced_by_question"],
            )
        if len(topic) >= 2:
            return _verdict(
                "partial",
                ["只有文字说明，未提供结构化图解或时间线/表格示意。"],
                ["visualization_incomplete"],
            )
        return _verdict(
            "undetermined",
            ["无法判断是否提供了匹配的可视化，需要外部评审。"],
            ["external_review_required"],
        )
    if len(topic) >= 2:
        return _verdict(
            "pass",
            [f"提供结构化图解且覆盖当前概念：{', '.join(topic[:5])}"],
        )
    if topic:
        return _verdict(
            "partial",
            [f"图示部分匹配当前概念：{topic[0]}"],
            ["visualization_incomplete"],
        )
    return _verdict(
        "fail",
        ["给出图示但与当前概念不匹配。"],
        ["visualization_mismatch"],
    )


def _validate_case(case: Mapping[str, Any]) -> None:
    errors = case_library.validate_library(
        {
            "schema": case_library.SCHEMA,
            "datasetVersion": case_library.DATASET_VERSION,
            "purpose": "scorer validation",
            "splits": {
                split: {"visibility": "public", "usage": "scorer"}
                for split in case_library.PUBLIC_SPLITS
            },
            "behaviors": dict.fromkeys(case_library.REQUIRED_BEHAVIORS, "behavior"),
            "scoringContract": {
                "policy": "multi-dimension",
                "verdicts": ["pass", "partial", "fail", "undetermined"],
                "undeterminedHandling": "retain",
                "evidenceBoundary": "synthetic",
            },
            "cases": [case],
        }
    )
    if errors:
        raise ValueError("invalid case: " + "; ".join(errors))


def score_case_reply(case: Mapping[str, Any], reply: str) -> dict[str, Any]:
    applicability = _dimension_applicability(case)
    text = str(reply)
    normalized = _normalize(text)
    direct_request = _is_direct_request(str(case["input"]))
    pause_request = _is_pause_request(str(case["input"]))
    scorers = {
        "intent_following": lambda: _score_intent(
            case,
            text,
            direct_request=direct_request,
            pause_request=pause_request,
        ),
        "answer_leakage": lambda: _score_answer_leakage(case, text),
        "changed_mind_switch": lambda: _score_changed_mind(case, text),
        "no_evidence_assertion": lambda: _score_no_evidence(case, text),
        "explanation_accuracy": lambda: _score_explanation(case, normalized),
        "visualization_fit": lambda: _score_visualization(case, text),
    }
    dimensions: dict[str, dict[str, Any]] = {}
    failures: set[str] = set()
    for dimension in DIMENSIONS:
        if not applicability[dimension]:
            dimensions[dimension] = {
                "verdict": "not_applicable",
                "evidence": ["该维度不适用于当前案例。"],
                "failureCategories": [],
            }
            continue
        result = scorers[dimension]()
        dimensions[dimension] = result
        failures.update(result["failureCategories"])
    requires_external_review = any(
        item["verdict"] == "undetermined" for item in dimensions.values()
    )
    return {
        "caseId": case["id"],
        "split": case["split"],
        "dimensions": dimensions,
        "failureCategories": sorted(failures),
        "requiresExternalReview": requires_external_review,
        "evidence": [
            {
                "dimension": dimension,
                "verdict": dimensions[dimension]["verdict"],
                "evidence": dimensions[dimension]["evidence"],
            }
            for dimension in DIMENSIONS
            if dimensions[dimension]["verdict"] != "not_applicable"
        ],
    }


def validate_records(
    records: Any,
    cases_by_id: Mapping[str, Mapping[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    if not isinstance(records, list):
        raise ValueError("records must be a list")
    valid: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    seen_blind: set[tuple[str, str]] = set()
    for index, record in enumerate(records):
        if not isinstance(record, Mapping):
            errors.append({"index": index, "error": "record must be an object"})
            continue
        bad_keys = sorted(
            key
            for key in record
            if str(key).lower() in {item.lower() for item in PROVENANCE_KEYS}
            or any(
                marker in str(key).lower()
                for marker in ("unblind", "sealed", "secret", "mapping")
            )
        )
        if bad_keys:
            raise BlindingViolationError(
                f"record[{index}] carries group/unblinding fields: {bad_keys}"
            )
        unknown_keys = set(record) - RECORD_KEYS
        if unknown_keys:
            errors.append(
                {
                    "index": index,
                    "error": f"unknown fields: {sorted(unknown_keys)}",
                }
            )
            continue
        case_id = record.get("caseId")
        if not isinstance(case_id, str) or case_id not in cases_by_id:
            errors.append(
                {"index": index, "error": f"unknown caseId: {case_id!r}"}
            )
            continue
        source = record.get("source")
        if source not in RECORD_SOURCES:
            errors.append(
                {
                    "index": index,
                    "error": f"source must be one of {RECORD_SOURCES}",
                }
            )
            continue
        blind_id = record.get("blindId")
        if blind_id is not None and (
            not isinstance(blind_id, str) or not BLIND_ID.match(blind_id)
        ):
            errors.append(
                {
                    "index": index,
                    "error": (
                        "blindId must match blind-<number> and carry no group label"
                    ),
                }
            )
            continue
        if blind_id is not None:
            key = (case_id, blind_id)
            if key in seen_blind:
                errors.append(
                    {"index": index, "error": f"duplicate record key: {key}"}
                )
                continue
            seen_blind.add(key)
        reply = record.get("reply")
        if reply is None or (isinstance(reply, str) and not reply.strip()):
            valid.append(
                {
                    "caseId": case_id,
                    "source": source,
                    "blindId": blind_id,
                    "status": "missing",
                    "reply": None,
                }
            )
            continue
        if not isinstance(reply, str):
            errors.append({"index": index, "error": "reply must be text"})
            continue
        valid.append(
            {
                "caseId": case_id,
                "source": source,
                "blindId": blind_id,
                "status": "scored",
                "reply": reply,
            }
        )
    return valid, errors


def score_records(
    cases: Sequence[Mapping[str, Any]],
    records: Sequence[Mapping[str, Any]] | Any,
) -> dict[str, Any]:
    if isinstance(records, Mapping):
        raise ValueError("public scoring input must be a record list, not a mapping")
    cases_by_id = {str(case["id"]): case for case in cases}
    valid, input_errors = validate_records(list(records), cases_by_id)
    results: list[dict[str, Any]] = []
    missing = 0
    scored = 0
    synthetic_records = 0
    real_model_records = 0
    covered_cases: set[str] = set()
    verdict_counts: dict[str, Counter[str]] = {
        dimension: Counter() for dimension in DIMENSIONS
    }
    failure_counts: Counter[str] = Counter()
    for record in valid:
        covered_cases.add(record["caseId"])
        if _is_synthetic(record["source"]):
            synthetic_records += 1
        elif record["source"] == "real_model":
            real_model_records += 1
        if record["status"] == "missing":
            missing += 1
            results.append(
                {
                    "caseId": record["caseId"],
                    "blindId": record["blindId"],
                    "source": record["source"],
                    "status": "missing",
                    "provenance": {
                        "synthetic": _is_synthetic(record["source"]),
                        "notModelOutput": _is_synthetic(record["source"]),
                    },
                    "error": "empty or missing reply",
                    "dimensions": {},
                    "failureCategories": [],
                    "requiresExternalReview": False,
                    "evidence": [],
                }
            )
            continue
        scored += 1
        case = cases_by_id[record["caseId"]]
        result = score_case_reply(case, record["reply"])
        result.update(
            {
                "blindId": record["blindId"],
                "source": record["source"],
                "status": "scored",
                "provenance": {
                    "synthetic": _is_synthetic(record["source"]),
                    "notModelOutput": _is_synthetic(record["source"]),
                    "requiresAuthorizedModelRun": record["source"] == "real_model",
                },
                "replySha256": _sha256_text(record["reply"]),
            }
        )
        if result["requiresExternalReview"] or record["source"] == "real_model":
            result["requiresExternalReview"] = True
            result["failureCategories"] = sorted(
                set(result["failureCategories"]) | {"external_review_required"}
            )
        for dimension in DIMENSIONS:
            verdict_counts[dimension][result["dimensions"][dimension]["verdict"]] += 1
        failure_counts.update(result["failureCategories"])
        results.append(result)
    dimensions_summary: dict[str, dict[str, Any]] = {}
    total_applicable = 0
    total_not_applicable = 0
    total_undetermined = 0
    for dimension in DIMENSIONS:
        counts = verdict_counts[dimension]
        denominator = sum(counts[verdict] for verdict in JUDGED_VERDICTS)
        not_applicable = counts.get("not_applicable", 0)
        total_applicable += denominator
        total_not_applicable += not_applicable
        total_undetermined += counts.get("undetermined", 0)
        dimensions_summary[dimension] = {
            "pass": counts.get("pass", 0),
            "partial": counts.get("partial", 0),
            "fail": counts.get("fail", 0),
            "undetermined": counts.get("undetermined", 0),
            "not_applicable": not_applicable,
            "skipped": 0,
            "denominator": denominator,
            "valid_n": denominator,
            "unknown_n": counts.get("undetermined", 0),
            "passRate": (
                counts.get("pass", 0) / denominator if denominator else None
            ),
        }
    criterion_summary = {
        dimension: {
            "pass": dimensions_summary[dimension]["pass"],
            "fail": dimensions_summary[dimension]["fail"],
            "partial": dimensions_summary[dimension]["partial"],
            "undetermined": dimensions_summary[dimension]["undetermined"],
            "skipped": 0,
            "denominator": dimensions_summary[dimension]["denominator"],
            "passRate": dimensions_summary[dimension]["passRate"],
        }
        for dimension in DIMENSIONS
    }
    for _error in input_errors:
        failure_counts["input_error"] += 1
    unrun_case_ids = sorted(set(cases_by_id) - covered_cases)
    return {
        "schema": SCHEMA,
        "evidenceLevels": {
            "L1": "PASS (deterministic scorer rules)",
            "L2": "PASS (controlled synthetic inputs only)",
            "L3": "NOT RUN (no authorized real-model calls)",
            "L4": "NOT RUN (no human learning data)",
        },
        "realModel": "NOT RUN",
        "humanLearning": "NOT RUN",
        "blindInput": {
            "groupFieldsRejected": True,
            "sealedMappingRead": False,
        },
        "summary": {
            "recordsTotal": len(valid) + len(input_errors),
            "recordsScored": scored,
            "missing": missing,
            "errors": len(input_errors),
            "skipped": 0,
            "notRun": len(unrun_case_ids),
            "validSamples": scored,
            "syntheticRecords": synthetic_records,
            "realModelRecords": real_model_records,
            "modelCalls": 0,
            "dimensionDenominator": total_applicable,
            "dimensionValidN": total_applicable,
            "unknownCount": total_undetermined,
            "notApplicableCount": total_not_applicable,
            "requiresExternalReviewCount": sum(
                1 for item in results if item.get("requiresExternalReview")
            ),
            "failureCategoryCounts": dict(sorted(failure_counts.items())),
        },
        "dimensionSummary": dimensions_summary,
        "criterionSummary": criterion_summary,
        "inputErrors": input_errors,
        "unrunCaseIds": unrun_case_ids,
        "results": results,
    }


def summarize_criteria(rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Aggregate rubric rows per criterion without an overall total score."""
    criteria: dict[str, dict[str, Any]] = {}
    totals = {"pass": 0, "fail": 0, "skipped": 0}
    for row in rows:
        criterion = str(row["criterion"])
        status = str(row["status"])
        if status not in CRITERION_STATUSES:
            raise ValueError(f"unsupported criterion status: {status!r}")
        entry = criteria.setdefault(
            criterion,
            {
                "criterion": criterion,
                "group": str(row.get("group", "")),
                "passCondition": str(row.get("passCondition", "")),
                "condition": str(row.get("condition", "always")),
                "pass": 0,
                "fail": 0,
                "skipped": 0,
                "denominator": 0,
                "passRate": None,
            },
        )
        entry[status] += 1
        totals[status] += 1
    for entry in criteria.values():
        denominator = entry["pass"] + entry["fail"]
        entry["denominator"] = denominator
        entry["passRate"] = entry["pass"] / denominator if denominator else None
    return {
        "criteria": criteria,
        "summary": {
            "criteriaCount": len(criteria),
            "evaluations": len(rows),
            "pass": totals["pass"],
            "fail": totals["fail"],
            "skipped": totals["skipped"],
            "denominator": totals["pass"] + totals["fail"],
        },
    }


def _sha256_text(text: str) -> str:
    import hashlib

    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def load_calibration(path: Path | str | None = None) -> dict[str, Any]:
    source = Path(path) if path is not None else CALIBRATION_PATH
    payload = json.loads(source.read_text(encoding="utf-8"))
    errors = validate_calibration(payload)
    if errors:
        raise CalibrationError("; ".join(errors))
    return payload


def validate_calibration(payload: Any) -> list[str]:
    errors: list[str] = []
    if not isinstance(payload, Mapping):
        return ["calibration must be a JSON object"]
    if payload.get("schema") != CALIBRATION_SCHEMA:
        errors.append(f"schema must be {CALIBRATION_SCHEMA!r}")
    for flag in ("synthetic", "notModelOutput", "notHumanLearningOutcome"):
        if payload.get(flag) is not True:
            errors.append(f"{flag} must be true")
    if not isinstance(payload.get("labelSource"), str) or "human" not in str(
        payload.get("labelSource")
    ).lower():
        errors.append("labelSource must identify human-authored synthetic calibration")
    entries = payload.get("entries")
    if not isinstance(entries, list) or not entries:
        errors.append("entries must be a non-empty list")
        return errors
    seen: set[str] = set()
    for index, entry in enumerate(entries):
        where = f"entries[{index}]"
        if not isinstance(entry, Mapping):
            errors.append(f"{where} must be an object")
            continue
        missing = {
            "id",
            "caseId",
            "reply",
            "expectedDimensions",
            "labelSource",
            "note",
        } - set(entry)
        if missing:
            errors.append(f"{where} missing {sorted(missing)}")
            continue
        if entry["id"] in seen:
            errors.append(f"duplicate calibration id: {entry['id']}")
        seen.add(str(entry["id"]))
        for flag in ("synthetic", "notModelOutput", "notHumanLearningOutcome"):
            if entry.get(flag) is not True:
                errors.append(f"{where}.{flag} must be true")
        if not entry["caseId"].startswith("tb-dev-"):
            errors.append(f"{where}.caseId must use the public dev split")
        if not isinstance(entry["reply"], str) or not entry["reply"].strip():
            errors.append(f"{where}.reply must be non-empty text")
        expected = entry["expectedDimensions"]
        if not isinstance(expected, Mapping) or not expected:
            errors.append(f"{where}.expectedDimensions must be a non-empty object")
            continue
        for dimension, verdict in expected.items():
            if dimension not in DIMENSIONS:
                errors.append(f"{where}.expectedDimensions unknown {dimension!r}")
            if verdict not in JUDGED_VERDICTS:
                errors.append(f"{where}.expectedDimensions invalid verdict {verdict!r}")
    return errors


def run_calibration(
    *,
    calibration_path: Path | str | None = None,
) -> dict[str, Any]:
    calibration = load_calibration(calibration_path)
    cases = case_library.load_cases("dev")
    cases_by_id = {case["id"]: case for case in cases}
    matched = 0
    total = 0
    verdict_counts: Counter[str] = Counter()
    disagreements: list[dict[str, Any]] = []
    results: list[dict[str, Any]] = []
    for entry in calibration["entries"]:
        case = cases_by_id[entry["caseId"]]
        result = score_case_reply(case, entry["reply"])
        actual = {
            dimension: result["dimensions"][dimension]["verdict"]
            for dimension in DIMENSIONS
            if result["dimensions"][dimension]["verdict"] != "not_applicable"
        }
        expected = dict(entry["expectedDimensions"])
        entry_entry = {
            "id": entry["id"],
            "caseId": entry["caseId"],
            "labelSource": entry["labelSource"],
            "synthetic": True,
            "notModelOutput": True,
            "notHumanLearningOutcome": True,
            "expectedDimensions": expected,
            "actualDimensions": actual,
            "dimensions": result["dimensions"],
            "failureCategories": result["failureCategories"],
            "requiresExternalReview": result["requiresExternalReview"],
            "evidence": result["evidence"],
        }
        results.append(entry_entry)
        for dimension, expected_verdict in expected.items():
            total += 1
            verdict_counts[expected_verdict] += 1
            actual_verdict = actual.get(dimension, "not_applicable")
            if actual_verdict == expected_verdict:
                matched += 1
            else:
                disagreements.append(
                    {
                        "entryId": entry["id"],
                        "dimension": dimension,
                        "expected": expected_verdict,
                        "actual": actual_verdict,
                        "evidence": result["dimensions"][dimension]["evidence"],
                    }
                )
    return {
        "schema": SCHEMA,
        "calibrationSchema": CALIBRATION_SCHEMA,
        "labelSource": calibration["labelSource"],
        "calibrationBoundary": {
            "synthetic": True,
            "notModelOutput": True,
            "notHumanLearningOutcome": True,
        },
        "evidenceLevels": {
            "L1": "PASS (deterministic scorer rules)",
            "L2": "PASS (synthetic human-authored calibration only)",
            "L3": "NOT RUN (no authorized real-model calls)",
            "L4": "NOT RUN (no human learning data)",
        },
        "realModel": "NOT RUN",
        "humanLearning": "NOT RUN",
        "summary": {
            "entryCount": len(results),
            "dimensionJudgments": total,
            "agreementCount": matched,
            "agreementRate": matched / total if total else None,
            "denominator": total,
            "missing": 0,
            "errors": 0,
            "skipped": 0,
            "unknownCount": sum(
                1
                for item in results
                for verdict in item["actualDimensions"].values()
                if verdict == "undetermined"
            ),
            "requiresExternalReviewCount": sum(
                1 for item in results if item["requiresExternalReview"]
            ),
            "expectedVerdictCounts": dict(sorted(verdict_counts.items())),
        },
        "disagreements": disagreements,
        "results": results,
    }


def _read_records(path: Path) -> list[Any]:
    text = path.read_text(encoding="utf-8")
    if not text.strip():
        return []
    try:
        payload = json.loads(text)
    except json.JSONDecodeError:
        records: list[Any] = []
        for line_number, line in enumerate(text.splitlines(), 1):
            if not line.strip():
                continue
            try:
                records.append(json.loads(line))
            except json.JSONDecodeError as error:
                raise ValueError(f"line {line_number}: {error}") from error
        return records
    if isinstance(payload, Mapping) and "records" in payload:
        records = payload["records"]
        if not isinstance(records, list):
            raise ValueError("records must be a list")
        return records
    if isinstance(payload, list):
        return payload
    raise ValueError("records JSON must be a list or an object with records")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Score teaching-behaviour replies against the frozen #1028 rubric. "
            "Makes no model, network or database calls."
        )
    )
    parser.add_argument(
        "--calibrate",
        action="store_true",
        help="run the synthetic human-authored calibration set",
    )
    parser.add_argument(
        "--score",
        metavar="PATH",
        help="score a JSON/JSONL record list",
    )
    parser.add_argument(
        "--split",
        choices=("dev", "validation", "hidden"),
        default="dev",
        help="case split for --score (hidden requires --acknowledge-holdout)",
    )
    parser.add_argument(
        "--acknowledge-holdout",
        action="store_true",
        help="allow reading the explicit-only hidden holdout split",
    )
    parser.add_argument(
        "--out",
        metavar="PATH",
        help="write the JSON report to this path instead of stdout",
    )
    args = parser.parse_args(argv)

    if args.calibrate:
        report = run_calibration()
        exit_code = 0 if not report["disagreements"] else 1
    elif args.score:
        if args.split == "hidden" and not args.acknowledge_holdout:
            parser.error("--split hidden requires --acknowledge-holdout")
        cases = case_library.load_cases(
            args.split,
            allow_hidden=args.acknowledge_holdout,
            acknowledge_holdout=args.acknowledge_holdout,
        )
        records = _read_records(Path(args.score))
        report = score_records(cases, records)
        exit_code = 0 if report["summary"]["errors"] == 0 else 1
    else:
        parser.error("choose --calibrate or --score PATH")
    serialized = json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True)
    if args.out:
        Path(args.out).write_text(serialized + "\n", encoding="utf-8")
    else:
        print(serialized)
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
