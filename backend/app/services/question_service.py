"""Question generation service for schema-backed practice questions."""

from __future__ import annotations

import json
import re
import secrets
import sqlite3
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.services.llm_client import (
    LLMClient,
    LLMConfigurationError,
    NotConfiguredLLMClient,
    create_llm_client_from_env,
)
from app.services.question_llm_service import (
    LLMContextChunk,
    generate_question_candidates_with_llm,
)
from app.services.question_delivery import independent_free_response_prompt
from app.services.question_types import normalize_question_type
from app.storage import (
    get_connection,
    get_learning_unit,
    insert_question,
    list_chunks,
)

DEFAULT_MAX_QUESTIONS = 6

# 悬空代词模式 - 句首出现且无明确先行词
_DANGLING_PRONOUN_PATTERNS = [
    r'^它[的们]?',
    r'^这个(?:概念|方法|理论|观点|内容|东西)?',
    r'^该(?:内容|概念|方法|理论|观点|问题)?',
    r'^上述(?:内容|概念|方法|理论|观点|问题)?',
    r'^本题(?:答案|内容|问题)?',
    r'^这个概念',
    r'^前面(?:提到|讲|说)的',
    r'^这(?:种|些)(?:方法|方式|理论|观点|概念)?',
]

# 句子特征 - 表明文本是完整句子而非概念名
_SENTENCE_INDICATORS = [
    r'[，,].*(?:因此|所以|从而|然后|但是|但|然而|而且|并且|且|或|或者)',
    r'[。！？!?]$',
    r'^(?:如果|当|因为|由于|虽然|尽管|即使)',
    r'(?:要求|认为|指出|说明|表示|可以|能够|需要|应该|必须)(?:学习者|用户|我们|人们|大家)',
]


def _has_dangling_pronoun(text: str) -> bool:
    """检测文本是否以悬空代词开头。"""
    if not text:
        return False
    text = text.strip()
    for pattern in _DANGLING_PRONOUN_PATTERNS:
        if re.match(pattern, text):
            return True
    return False


def _is_good_concept_candidate(text: str) -> bool:
    """判断文本是否是好的概念名候选。"""
    if not text:
        return False
    text = text.strip()

    # 以悬空代词开头 - 不好
    if _has_dangling_pronoun(text):
        return False

    # 太长（超过 24 个中文字符）且包含句子特征 - 不好
    if len(text) > 24:
        for indicator in _SENTENCE_INDICATORS:
            if re.search(indicator, text):
                return False

    # 包含明显的句子结构 - 不好
    if re.search(r'[。！？]$', text):
        return False

    # 包含动词+宾语结构（像完整句子）- 不好
    # 例如：内在认知负荷来自知识元素的相互依赖关系，学习单元 01要求学习者...
    if re.search(r'(?:来自|源于|基于|通过|利用|使用|需要|要求|可以|能够|应该|必须)', text):
        # 如果前面有2+个非标点字符，说明是完整句子
        if re.match(r'^[^，。]{2,}(?:来自|源于|基于|通过|利用|使用|需要|要求|可以|能够|应该|必须)', text):
            return False

    return True


def _extract_noun_phrase(text: str) -> str | None:
    """尝试从文本中提取名词短语作为概念名。"""
    if not text:
        return None

    # 尝试匹配「XXX」或 "XXX"
    match = re.search(r'[「""]([^」""]+)[」""]', text)
    if match:
        concept = match.group(1).strip()
        if _is_good_concept_candidate(concept):
            return concept

    # 尝试匹配 "XXX是/指/属于" 格式
    match = re.match(r'^([^，。]{2,20})(?:是|指|属于|称为|来源于|来自)', text)
    if match:
        concept = match.group(1).strip()
        if _is_good_concept_candidate(concept):
            return concept

    # 尝试匹配 "XXX可以/能够/需要/应该/必须" 格式
    match = re.match(r'^([^，。]{2,20})(?:可以|能够|需要|应该|必须)', text)
    if match:
        concept = match.group(1).strip()
        if _is_good_concept_candidate(concept):
            return concept

    return None


def _extract_clean_concept(primary: str, unit_title: str) -> str:
    """从 primary 和 unit_title 中提取干净的概念名。

    优先级：
    1. primary 本身是好概念 -> 直接使用
    2. primary 中包含名词短语 -> 提取
    3. unit_title 是好概念 -> 使用
    4. 从 unit_title 中提取 -> 使用
    5. 返回 unit_title（最后 fallback）
    """
    if not primary:
        return unit_title

    primary = primary.strip()

    # primary 本身是好概念
    if _is_good_concept_candidate(primary):
        return primary

    # 尝试从 primary 中提取名词短语
    noun_phrase = _extract_noun_phrase(primary)
    if noun_phrase:
        return noun_phrase

    # unit_title 是好概念
    if _is_good_concept_candidate(unit_title):
        return unit_title

    # 尝试从 unit_title 中提取
    noun_phrase = _extract_noun_phrase(unit_title)
    if noun_phrase:
        return noun_phrase

    # 最后 fallback
    return unit_title


def _is_valid_claim(text: str) -> bool:
    """判断文本是否是有效的结论陈述（比概念名宽松，但不能悬空开头，不能是太长的句子）。"""
    if not text:
        return False
    text = text.strip()

    # 以悬空代词开头 - 无效
    if _has_dangling_pronoun(text):
        return False

    # 包含动词+宾语结构且是完整句子 - 无效（太长的句子不适合做结论引用）
    # 检查模式：主语 + 动词 + 学习者/用户/我们
    if re.search(r'(?:要求|认为|指出|说明|表示)(?:学习者|用户|我们|人们|大家)', text):
        return False

    return True


def _build_clean_claim(primary: str, concept: str) -> str | None:
    """构建干净的结论陈述。

    要求：
    1. 不能以悬空代词开头
    2. 必须包含明确主语
    3. 如果 primary 代词悬空，结合 concept 改写
    4. 改写后的 claim 不能是太长的完整句子（超过 50 字符且包含多个从句）
    """
    if not primary:
        return None

    primary = primary.strip()

    # 如果 primary 不是悬空开头，检查是否是合理的 claim
    if not _has_dangling_pronoun(primary):
        # 对于非悬空开头的文本，如果是太长的句子，截取关键部分
        if len(primary) > 50:
            # 尝试在句号、逗号处截断
            for sep in ["。", "，"]:
                idx = primary.find(sep)
                if 10 < idx < 50:
                    return primary[:idx]
        return primary

    # 尝试将悬空代词替换为 concept
    if concept:
        # 替换开头的代词
        claim = primary
        for pattern in _DANGLING_PRONOUN_PATTERNS:
            claim = re.sub(pattern, concept, claim, count=1)
            if claim != primary:
                break

        # 确保替换后不重复且有效
        if claim != primary and not claim.startswith(concept + concept):
            if _is_valid_claim(claim):
                return claim

    # 无法安全改写
    return None


@dataclass(slots=True)
class GeneratedQuestion:
    id: str
    learning_unit_id: str
    type: str
    stem: str
    answer: str
    explanation: str
    source_refs: list[dict]
    interaction_mode: str = "text"
    options: list[dict[str, Any]] = field(default_factory=list)
    correct_answers: list[str] = field(default_factory=list)
    distractors: list[str] = field(default_factory=list)
    evaluation: dict[str, Any] = field(default_factory=dict)
    difficulty: str | None = None


@dataclass(slots=True)
class QuestionGenerationResult:
    questions: list[GeneratedQuestion]
    strategy: str
    llm_status: str | None = None


def _rephrase_as_question(key_point: str, unit_title: str = "") -> str:
    """将核心要点改写为回忆题题干。"""
    # 提取干净的概念名
    concept = _extract_clean_concept(key_point, unit_title or key_point)

    match = re.match(r"^(.{2,20})(是|指|属于|称为|来源于|来自)", key_point)
    if match:
        subject = match.group(1).strip()
        if _is_good_concept_candidate(subject):
            return f"请用自己的话说明「{subject}」的定义或主要特点。"

    match = re.match(r"^(.{2,30})(可以|能够|需要|应该|必须)", key_point)
    if match:
        subject = match.group(1).strip()
        if _is_good_concept_candidate(subject):
            return f"请用自己的话说明「{subject}」应该如何理解。"

    # 使用提取的干净概念
    if concept and concept != key_point:
        return f"请用自己的话说明「{concept}」的核心思想、定义或主要特点。"

    # 尝试截取
    short = key_point[:30].strip()
    if len(key_point) > 30:
        for sep in ["。", "，", "、", "；"]:
            idx = short.find(sep)
            if idx > 5:
                short = short[:idx]
                break

    # 最后检查截取结果
    if _is_good_concept_candidate(short):
        return f"请用自己的话说明「{short}」的含义。"

    # 使用 unit_title 作为 fallback
    if unit_title:
        return f"请用自己的话说明「{unit_title}」的核心思想或主要特点。"

    return f"请用自己的话说明「{short}」的含义。"


def _build_explanation(key_point: str, unit_title: str) -> str:
    return f"标准要点：{key_point}\n来源：{unit_title}"


def create_question_llm_client() -> LLMClient:
    try:
        return create_llm_client_from_env().client
    except LLMConfigurationError:
        return NotConfiguredLLMClient()


def _build_llm_context_chunks(
    conn: sqlite3.Connection,
    *,
    document_id: str,
    source_refs: list[dict],
) -> list[LLMContextChunk]:
    if not source_refs:
        return []

    chunk_rows = list_chunks(conn, document_id)
    chunk_map = {row["id"]: row for row in chunk_rows}
    context_chunks: list[LLMContextChunk] = []
    seen_chunk_ids: set[str] = set()

    for ref in source_refs:
        chunk_id = str(ref.get("chunkId") or "").strip()
        if not chunk_id or chunk_id in seen_chunk_ids:
            continue

        chunk_row = chunk_map.get(chunk_id)
        if chunk_row is None:
            continue

        content = str(chunk_row["content"] or "").strip()
        if not content:
            continue

        seen_chunk_ids.add(chunk_id)
        context_chunks.append(
            LLMContextChunk(
                chunk_id=chunk_id,
                page=int(ref.get("page") or chunk_row["page_start"] or 0),
                content=content,
            )
        )

    return context_chunks


def _interaction_mode_for_type(question_type: str) -> str:
    canonical = normalize_question_type(question_type)
    if canonical in {"single_choice", "multiple_choice", "judgment", "evidence_tracing"}:
        return canonical
    return "text"


def _default_evaluation(*, rubric: str, difficulty_level: str, source_refs: list[dict]) -> dict[str, Any]:
    return {
        "rubric": rubric,
        "difficultyLevel": difficulty_level,
        "expectedEvidenceChunkIds": [str(ref.get("chunkId")) for ref in source_refs if ref.get("chunkId")],
    }


def _shuffled_choice_options(
    option_specs: list[tuple[str, bool]],
    *,
    randomizer: Any | None = None,
) -> tuple[list[dict[str, str]], list[str], list[str]]:
    """Assign visible keys only after a cryptographically random shuffle."""
    shuffled = list(option_specs)
    (randomizer or secrets.SystemRandom()).shuffle(shuffled)
    options = [
        {"key": chr(65 + index), "text": text}
        for index, (text, _) in enumerate(shuffled)
    ]
    correct_answers = [
        option["key"]
        for option, (_, is_correct) in zip(options, shuffled, strict=True)
        if is_correct
    ]
    distractors = [
        option["key"]
        for option, (_, is_correct) in zip(options, shuffled, strict=True)
        if not is_correct
    ]
    return options, correct_answers, distractors


def _shuffled_judgment_options(*, randomizer: Any | None = None) -> list[dict[str, str]]:
    options = [{"key": "true", "text": "正确"}, {"key": "false", "text": "错误"}]
    (randomizer or secrets.SystemRandom()).shuffle(options)
    return options


def _text_question(
    *,
    id: str,
    learning_unit_id: str,
    question_type: str,
    stem: str,
    answer: str,
    explanation: str,
    source_refs: list[dict],
    rubric: str,
    difficulty_level: str,
) -> GeneratedQuestion:
    return GeneratedQuestion(
        id=id,
        learning_unit_id=learning_unit_id,
        type=question_type,
        stem=stem,
        answer=answer,
        explanation=explanation,
        source_refs=source_refs,
        interaction_mode="text",
        correct_answers=[answer],
        evaluation=_default_evaluation(
            rubric=rubric,
            difficulty_level=difficulty_level,
            source_refs=source_refs,
        ),
        difficulty=difficulty_level,
    )


def _validate_question_stem(stem: str, question_type: str) -> str:
    """验证并修复题干，确保自包含，无悬空指代。"""
    if not stem:
        return stem

    # 检测题干中引用的概念/结论是否包含悬空代词
    # 匹配 「XXX」 或 "XXX" 格式
    quoted_matches = re.finditer(r'[「""]([^」""]+)[」""]', stem)

    for match in quoted_matches:
        quoted_text = match.group(1).strip()
        if _has_dangling_pronoun(quoted_text):
            # 尝试修复：提取更明确的概念
            # 这种情况下返回原始 stem，让上层逻辑处理
            pass

    # 检测整个 stem 是否以悬空代词开头（针对非引用格式）
    # 例如："它要求学习者...是否正确？"
    stem_without_prefix = re.sub(r'^(判断|请选择|请回忆|请说明)[：:]?\s*', '', stem)
    if _has_dangling_pronoun(stem_without_prefix):
        # 对于 "这个说法是否正确？" 等判断题，允许 "这个" 开头
        if question_type == 'judgment' and re.match(r'^这个说法', stem_without_prefix):
            return stem
        # 返回空字符串表示验证失败
        return ""

    return stem


def _build_generated_questions_from_llm_candidates(
    *,
    learning_unit_id: str,
    unit_title: str,
    candidates: list,
) -> list[GeneratedQuestion]:
    questions: list[GeneratedQuestion] = []
    for idx, candidate in enumerate(candidates, start=1):
        question_type = normalize_question_type(candidate.question_type)
        interaction_mode = _interaction_mode_for_type(question_type)

        # Every persisted LLM row must be independently answerable.  This
        # replaces selection-style wording without consulting the answer,
        # explanation, or source evidence.
        validated_stem = independent_free_response_prompt(
            question_type=question_type,
            learning_unit_title=unit_title,
            original_stem=_validate_question_stem(candidate.question, question_type),
        )

        # 如果验证失败（返回空字符串），跳过该题
        if not validated_stem:
            continue

        # 对于证据追溯题，确保题干包含明确结论
        if question_type == 'evidence_tracing':
            # 检查题干中引用的结论是否包含悬空代词
            claim_match = re.search(r'[「""]([^」""]+)[」""]', validated_stem)
            if claim_match:
                claim_text = claim_match.group(1).strip()
                if _has_dangling_pronoun(claim_text):
                    # 尝试从 answer 中提取结论
                    if candidate.answer and len(candidate.answer) > 10 and not _has_dangling_pronoun(candidate.answer):
                        validated_stem = f"请选择最能支持以下结论的原文依据：\n「{candidate.answer[:100]}」"
                    else:
                        # 无法修复，跳过该题
                        continue

        # 对于证据追溯题，确保选项使用字母 key
        options = list(candidate.source_refs) if candidate.source_refs else []
        if question_type == 'evidence_tracing' and options:
            # 重新映射选项 key 为字母
            remapped_options = []
            correct_answers = []
            for i, opt in enumerate(options[:4]):  # 最多4个选项
                letter = chr(65 + i)  # A, B, C, D
                remapped_options.append({
                    "key": letter,
                    "text": opt.get("excerpt", opt.get("text", "")),
                    "chunkId": opt.get("chunkId", ""),
                    "page": opt.get("page"),
                })
                if i == 0:  # 第一个是正确答案
                    correct_answers.append(letter)
            options = remapped_options
            answer_key = "A"
        else:
            answer_key = candidate.answer
            correct_answers = [candidate.answer]

        questions.append(
            GeneratedQuestion(
                id=f"{learning_unit_id}-q-{idx:04d}",
                learning_unit_id=learning_unit_id,
                type=question_type,
                stem=validated_stem,
                answer=answer_key,
                explanation=_build_explanation(candidate.answer, unit_title),
                source_refs=candidate.source_refs,
                interaction_mode=interaction_mode,
                correct_answers=correct_answers,
                options=options if question_type in ('single_choice', 'multiple_choice', 'evidence_tracing', 'judgment') else [],
                evaluation=_default_evaluation(
                    rubric="覆盖标准答案中的关键语义。",
                    difficulty_level="L2",
                    source_refs=candidate.source_refs,
                ),
                difficulty="L2",
            )
        )
    return questions


def _try_generate_questions_with_llm(
    *,
    conn: sqlite3.Connection,
    learning_unit_id: str,
    unit_row: sqlite3.Row,
    key_points: list[str],
    difficulties: list[str],
    source_refs: list[dict],
    llm_client: LLMClient | None,
    max_questions: int,
) -> QuestionGenerationResult:
    context_chunks = _build_llm_context_chunks(
        conn,
        document_id=unit_row["document_id"],
        source_refs=source_refs,
    )
    client = llm_client if llm_client is not None else create_question_llm_client()
    result = generate_question_candidates_with_llm(
        learning_unit_title=unit_row["title"],
        learning_unit_summary=unit_row["summary"] or "",
        key_points=key_points,
        difficulties=difficulties,
        chunks=context_chunks,
        source_refs=source_refs,
        llm_client=client,
        max_questions=max_questions,
    )
    if isinstance(client, NotConfiguredLLMClient):
        return QuestionGenerationResult([], "fallback_not_configured", result.status)
    if result.status != "generated":
        return QuestionGenerationResult([], _fallback_strategy_from_llm_status(result.status), result.status)
    if not result.candidates:
        return QuestionGenerationResult([], "fallback_empty_candidates", result.status)

    return QuestionGenerationResult(
        questions=_build_generated_questions_from_llm_candidates(
            learning_unit_id=learning_unit_id,
            unit_title=unit_row["title"],
            candidates=result.candidates,
        ),
        strategy="llm_generated",
        llm_status=result.status,
    )


def _fallback_strategy_from_llm_status(status: str | None) -> str:
    if status == "no_context":
        return "fallback_no_context"
    if status == "llm_failed":
        return "fallback_llm_failed"
    if status == "parse_failed":
        return "fallback_parse_failed"
    return "fallback_rule_only"


def _fallback_point(key_points: list[str], index: int, fallback: str) -> str:
    if index < len(key_points) and key_points[index].strip():
        return key_points[index].strip()
    return fallback


def _build_rule_based_questions(
    *,
    learning_unit_id: str,
    key_points: list[str],
    unit_title: str,
    source_refs: list[dict],
    max_questions: int,
) -> list[GeneratedQuestion]:
    primary = _fallback_point(key_points, 0, unit_title)
    secondary = _fallback_point(key_points, 1, f"{unit_title} 的关键区别")
    transfer = _fallback_point(key_points, 2, f"{unit_title} 可迁移到新场景中使用")
    first_ref = source_refs[0] if source_refs else {}
    evidence_chunk_id = str(first_ref.get("chunkId") or "source-1")
    evidence_excerpt = str(first_ref.get("excerpt") or primary)
    evidence_page = first_ref.get("page")

    # 提取干净的概念名
    concept = _extract_clean_concept(primary, unit_title)

    # 构建干净的结论（用于 evidence_tracing）
    clean_claim = _build_clean_claim(primary, concept)

    single_options, single_correct_answers, single_distractors = _shuffled_choice_options(
        [
            (concept, True),
            ("仅按材料出现顺序整理信息", False),
            ("把相关术语都视为同一个概念", False),
            ("不考虑概念适用的具体条件", False),
        ]
    )
    multiple_options, multiple_correct_answers, multiple_distractors = _shuffled_choice_options(
        [
            (concept, True),
            (secondary, True),
            ("概念之间不需要比较其使用条件", False),
            ("理解概念时可以忽略材料中的限定", False),
        ]
    )

    questions = []

    # 判断题 - 使用干净的概念构建题干
    judgment_claim = clean_claim or f"{concept}是一种有效的学习方法"
    if _is_good_concept_candidate(judgment_claim):
        questions.append(GeneratedQuestion(
            id=f"{learning_unit_id}-q-0001",
            learning_unit_id=learning_unit_id,
            type="judgment",
            interaction_mode="judgment",
            stem=f"请用自己的话说明「{unit_title}」中「{concept}」相关结论为何成立，并给出理由。",
            answer="正确",
            explanation=_build_explanation(judgment_claim, unit_title),
            source_refs=source_refs,
            options=_shuffled_judgment_options(),
            correct_answers=["true"],
            distractors=["false"],
            evaluation=_default_evaluation(
                rubric="判断说法是否符合原文，并能说明依据。",
                difficulty_level="L1",
                source_refs=source_refs,
            ),
            difficulty="L1",
        ))

    # 单选题 - 使用 unit_title 构建题干
    questions.append(GeneratedQuestion(
        id=f"{learning_unit_id}-q-0002",
        learning_unit_id=learning_unit_id,
        type="single_choice",
        interaction_mode="single_choice",
        stem=f"请用自己的话说明「{unit_title}」中「{concept}」的含义、作用或成立条件。",
        answer=concept,
        explanation=_build_explanation(concept, unit_title),
        source_refs=source_refs,
        options=single_options,
        correct_answers=single_correct_answers,
        distractors=single_distractors,
        evaluation=_default_evaluation(
            rubric="从相近表述中识别正确概念。",
            difficulty_level="L2",
            source_refs=source_refs,
        ),
        difficulty="L2",
    ))

    # 多选题 - 使用 unit_title 构建题干
    questions.append(GeneratedQuestion(
        id=f"{learning_unit_id}-q-0003",
        learning_unit_id=learning_unit_id,
        type="multiple_choice",
        interaction_mode="multiple_choice",
        stem=f"请用自己的话说明「{unit_title}」中「{concept}」与「{secondary}」的关键关系或特点。",
        answer=f"{concept}；{secondary}",
        explanation=_build_explanation(f"{concept}；{secondary}", unit_title),
        source_refs=source_refs,
        options=multiple_options,
        correct_answers=multiple_correct_answers,
        distractors=multiple_distractors,
        evaluation=_default_evaluation(
            rubric="同时识别多个正确特征，排除相近干扰项。",
            difficulty_level="L2",
            source_refs=source_refs,
        ),
        difficulty="L2",
    ))

    # 概念理解题 - 使用 _rephrase_as_question 并传入 unit_title
    questions.append(_text_question(
        id=f"{learning_unit_id}-q-0004",
        learning_unit_id=learning_unit_id,
        question_type="understanding",
        stem=_rephrase_as_question(primary, unit_title),
        answer=concept,
        explanation=_build_explanation(concept, unit_title),
        source_refs=source_refs,
        rubric="用自己的话解释概念，并覆盖标准要点。",
        difficulty_level="L3",
    ))

    # 应用迁移题 - 使用 unit_title 构建题干
    questions.append(_text_question(
        id=f"{learning_unit_id}-q-0005",
        learning_unit_id=learning_unit_id,
        question_type="application",
        stem=f"如果你在一个新的学习场景中遇到相似材料，应该如何应用「{unit_title}」里的方法？",
        answer=transfer,
        explanation=_build_explanation(transfer, unit_title),
        source_refs=source_refs,
        rubric="把概念迁移到新场景，说明使用方式和限制。",
        difficulty_level="L4",
    ))

    # 依据追溯题 - 只有当 clean_claim 有效时才生成
    if clean_claim and _is_valid_claim(clean_claim):
        questions.append(GeneratedQuestion(
            id=f"{learning_unit_id}-q-0006",
            learning_unit_id=learning_unit_id,
            type="evidence_tracing",
            interaction_mode="evidence_tracing",
            stem=f"请用自己的话说明「{unit_title}」中「{concept}」相关结论的资料依据。",
            answer="A",
            explanation=f"依据片段：{evidence_excerpt}",
            source_refs=source_refs,
            options=[
                {"key": "A", "text": evidence_excerpt, "chunkId": evidence_chunk_id, "page": evidence_page},
                {"key": "B", "text": "这是相近但不能直接支持结论的干扰依据", "chunkId": "distractor-1", "page": None},
            ],
            correct_answers=["A"],
            distractors=["B"],
            evaluation=_default_evaluation(
                rubric="能从原文片段中追溯支持结论的依据。",
                difficulty_level="L3",
                source_refs=source_refs,
            ),
            difficulty="L3",
        ))

    return questions[:max_questions]


def _generate_questions_for_learning_unit_result(
    learning_unit_id: str,
    *,
    db_path: Path | str,
    max_questions: int = DEFAULT_MAX_QUESTIONS,
    llm_client: LLMClient | None = None,
) -> QuestionGenerationResult:
    resolved_db_path = Path(db_path)

    conn = get_connection(resolved_db_path)
    try:
        unit_row = get_learning_unit(conn, learning_unit_id)
        if unit_row is None:
            return QuestionGenerationResult([], "fallback_rule_only")
        key_points_json = unit_row["key_points_json"]
        key_points = json.loads(key_points_json) if key_points_json else []
        difficulties_json = unit_row["difficulties_json"]
        difficulties = json.loads(difficulties_json) if difficulties_json else []
        source_refs_json = unit_row["source_refs_json"]
        source_refs = json.loads(source_refs_json) if source_refs_json else []

        llm_generated = _try_generate_questions_with_llm(
            conn=conn,
            learning_unit_id=learning_unit_id,
            unit_row=unit_row,
            key_points=key_points,
            difficulties=difficulties,
            source_refs=source_refs,
            llm_client=llm_client,
            max_questions=max_questions,
        )
        if llm_generated.questions:
            return llm_generated

        if not key_points:
            return QuestionGenerationResult([], llm_generated.strategy, llm_generated.llm_status)

        return QuestionGenerationResult(
            questions=_build_rule_based_questions(
                learning_unit_id=learning_unit_id,
                key_points=key_points,
                unit_title=unit_row["title"],
                source_refs=source_refs,
                max_questions=max_questions,
            ),
            strategy=llm_generated.strategy,
            llm_status=llm_generated.llm_status,
        )
    finally:
        conn.close()


def generate_questions_for_learning_unit(
    learning_unit_id: str,
    *,
    db_path: Path | str,
    max_questions: int = DEFAULT_MAX_QUESTIONS,
    llm_client: LLMClient | None = None,
) -> list[GeneratedQuestion]:
    return _generate_questions_for_learning_unit_result(
        learning_unit_id,
        db_path=db_path,
        max_questions=max_questions,
        llm_client=llm_client,
    ).questions


def save_questions(
    questions: list[GeneratedQuestion],
    *,
    db_path: Path | str,
) -> None:
    resolved_db_path = Path(db_path)
    timestamp = datetime.now(UTC).isoformat(timespec="seconds")

    with get_connection(resolved_db_path) as conn:
        try:
            conn.execute("BEGIN;")
            for q in questions:
                insert_question(
                    conn,
                    id=q.id,
                    learning_unit_id=q.learning_unit_id,
                    type=normalize_question_type(q.type),
                    interaction_mode=q.interaction_mode,
                    stem=q.stem,
                    answer=q.answer,
                    explanation=q.explanation,
                    options_json=json.dumps(q.options, ensure_ascii=False),
                    correct_answers_json=json.dumps(q.correct_answers, ensure_ascii=False),
                    distractors_json=json.dumps(q.distractors, ensure_ascii=False),
                    evaluation_json=json.dumps(q.evaluation, ensure_ascii=False),
                    source_refs_json=json.dumps(q.source_refs, ensure_ascii=False),
                    difficulty=q.difficulty,
                    created_at=timestamp,
                )
            conn.commit()
        except Exception:
            conn.rollback()
            raise
