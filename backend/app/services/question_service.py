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
    LLMQuestionCandidate,
    generate_question_candidates_with_llm,
)
from app.services.question_delivery import (
    LearnerTextContractError,
    is_independent_text_stem,
    judgment_proposition,
    require_learner_text_contract,
)
from app.models.question_types import normalize_question_type
from app.storage.history import require_current_unit, require_revision

from app.storage import (
    connection,
    get_connection,
    insert_question,
    list_chunks,
)

DEFAULT_MAX_QUESTIONS = 6

_LLM_SUPPORTED_QUESTION_TYPES = frozenset(
    {
        "concept_recall",
        "understanding",
        "application",
        "judgment",
        "single_choice",
        "multiple_choice",
        "evidence_tracing",
    }
)
_LLM_TEXT_QUESTION_TYPES = frozenset(
    {"concept_recall", "understanding", "application"}
)
_LLM_EVIDENCE_MIN_EXCERPT_LENGTH = 6
_LLM_EXCERPT_AMBIGUITY_LIMIT = 1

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


def _rule_judgment_proposition(primary: str) -> str | None:
    """Keep only a complete source-derived proposition; never invent a fallback."""

    proposition = primary.strip().rstrip("。.!！")
    if not proposition or _has_dangling_pronoun(proposition):
        return None
    prompt = f"命题：{proposition}。请只输入“正确”或“错误”。"
    return proposition if judgment_proposition(prompt) is not None else None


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
    content_revision_id: str | None = None
    generation_path: str = "unknown"
    objective_version_id: str | None = None


def _serialized_question_values(question: GeneratedQuestion) -> dict[str, Any]:
    """Return the exact normalized values used for a persisted Question row."""

    return {
        "id": question.id,
        "learning_unit_id": question.learning_unit_id,
        "type": normalize_question_type(question.type),
        "interaction_mode": question.interaction_mode,
        "stem": question.stem,
        "answer": question.answer,
        "explanation": question.explanation,
        "options_json": json.dumps(question.options, ensure_ascii=False),
        "correct_answers_json": json.dumps(question.correct_answers, ensure_ascii=False),
        "distractors_json": json.dumps(question.distractors, ensure_ascii=False),
        "evaluation_json": json.dumps(question.evaluation, ensure_ascii=False),
        "source_refs_json": json.dumps(question.source_refs, ensure_ascii=False),
        "difficulty": question.difficulty,
        "objective_version_id": question.objective_version_id,
    }


def _is_learner_deliverable_question(question: GeneratedQuestion) -> bool:
    try:
        require_learner_text_contract(_serialized_question_values(question))
    except LearnerTextContractError:
        return False
    return True


@dataclass(slots=True)
class _LearningUnitEvidenceScope:
    """The closed evidence set that an LLM question may cite.

    A LearningUnit's persisted refs are an allowlist, not merely hints for
    retrieval.  If any persisted ref cannot be proven against the current
    document, the whole LLM context is closed so a model cannot widen the
    scope to a sibling chunk.
    """

    document_id: str
    material_by_chunk: dict[str, sqlite3.Row]
    material_refs: list[dict[str, Any]]
    unresolved_ref_count: int = 0

    @property
    def allowed_chunk_ids(self) -> frozenset[str]:
        return frozenset(self.material_by_chunk)

    @property
    def resolved(self) -> bool:
        return bool(self.material_by_chunk) and self.unresolved_ref_count == 0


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


def _canonical_chunk_excerpt(content: str) -> str:
    excerpt = content[:150].replace("\n", " ").strip()
    if len(content) > 150:
        excerpt += "..."
    return excerpt


def _strict_source_ref_parts(ref: object) -> tuple[str, int, str] | None:
    """Return a source locator only when its primitive fields are strict."""

    if not isinstance(ref, dict):
        return None
    chunk_id = ref.get("chunkId")
    page = ref.get("page")
    excerpt = ref.get("excerpt")
    if not isinstance(chunk_id, str) or not chunk_id or chunk_id != chunk_id.strip():
        return None
    if type(page) is not int:
        return None
    if not isinstance(excerpt, str) or not excerpt or excerpt != excerpt.strip():
        return None
    return chunk_id, page, excerpt


def _source_ref_matches_chunk(
    ref: object,
    chunk_row: sqlite3.Row,
    *,
    allow_canonical_excerpt: bool,
) -> bool:
    parts = _strict_source_ref_parts(ref)
    if parts is None:
        return False
    chunk_id, page, excerpt = parts
    content = chunk_row["content"]
    row_chunk_id = chunk_row["id"]
    row_page = chunk_row["page_start"]
    if (
        not isinstance(row_chunk_id, str)
        or chunk_id != row_chunk_id
        or type(row_page) is not int
        or page != row_page
        or not isinstance(content, str)
        or not content
    ):
        return False
    if allow_canonical_excerpt and excerpt == _canonical_chunk_excerpt(content):
        return True
    return excerpt == content


def _build_learning_unit_evidence_scope(
    conn: sqlite3.Connection,
    *,
    unit_row: sqlite3.Row,
    source_refs: object,
) -> _LearningUnitEvidenceScope:
    """Resolve the LU's persisted refs against only its current document."""

    document_id = unit_row["document_id"]
    if not isinstance(document_id, str) or not document_id:
        return _LearningUnitEvidenceScope("", {}, [], 1)

    chunk_rows = list_chunks(conn, document_id)
    chunk_map = {
        row["id"]: row
        for row in chunk_rows
        if isinstance(row["id"], str) and row["id"]
    }
    if not isinstance(source_refs, list) or not source_refs:
        return _LearningUnitEvidenceScope(document_id, {}, [], 1)

    resolved_refs: list[dict[str, Any]] = []
    material_by_chunk: dict[str, sqlite3.Row] = {}
    unresolved = 0
    for ref in source_refs:
        parts = _strict_source_ref_parts(ref)
        if parts is None:
            unresolved += 1
            continue
        chunk_id, page, excerpt = parts
        chunk_row = chunk_map.get(chunk_id)
        if chunk_row is None or not _source_ref_matches_chunk(
            ref,
            chunk_row,
            allow_canonical_excerpt=True,
        ):
            unresolved += 1
            continue
        material_by_chunk[chunk_id] = chunk_row
        resolved_refs.append({"page": page, "excerpt": excerpt, "chunkId": chunk_id})

    if unresolved:
        # Do not retain partially resolved material: a single stale or forged
        # LU ref must not leave a usable context that can be widened by the LLM.
        return _LearningUnitEvidenceScope(document_id, {}, [], unresolved)
    return _LearningUnitEvidenceScope(
        document_id,
        material_by_chunk,
        resolved_refs,
        0,
    )


def _build_llm_context_chunks(
    *,
    evidence_scope: _LearningUnitEvidenceScope,
) -> list[LLMContextChunk]:
    if not evidence_scope.resolved:
        return []

    context_chunks: list[LLMContextChunk] = []
    for chunk_id, chunk_row in evidence_scope.material_by_chunk.items():
        content = chunk_row["content"]
        page = chunk_row["page_start"]
        if not isinstance(content, str) or not content or type(page) is not int:
            return []
        context_chunks.append(
            LLMContextChunk(
                chunk_id=chunk_id,
                page=page,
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


def _strict_nonempty_string(value: object) -> str | None:
    if not isinstance(value, str) or not value or value != value.strip():
        return None
    return value


def _has_unique_literal_excerpt(content: object, excerpt: object) -> bool:
    if not isinstance(content, str) or not isinstance(excerpt, str):
        return False
    if (
        len(excerpt) < _LLM_EVIDENCE_MIN_EXCERPT_LENGTH
        or not excerpt
        or excerpt != excerpt.strip()
        or "..." in excerpt
        or "…" in excerpt
    ):
        return False
    return content.count(excerpt) == _LLM_EXCERPT_AMBIGUITY_LIMIT


def _validate_llm_source_refs(
    raw_refs: object,
    *,
    evidence_scope: _LearningUnitEvidenceScope,
) -> list[dict[str, Any]] | None:
    if not evidence_scope.resolved or not isinstance(raw_refs, list) or not raw_refs:
        return None

    validated_refs: list[dict[str, Any]] = []
    seen: set[tuple[str, int, str]] = set()
    for raw_ref in raw_refs:
        parts = _strict_source_ref_parts(raw_ref)
        if parts is None:
            return None
        chunk_id, page, excerpt = parts
        if chunk_id not in evidence_scope.allowed_chunk_ids:
            return None
        chunk_row = evidence_scope.material_by_chunk[chunk_id]
        if page != chunk_row["page_start"]:
            return None
        if not (
            _has_unique_literal_excerpt(chunk_row["content"], excerpt)
            or excerpt == _canonical_chunk_excerpt(chunk_row["content"])
        ):
            return None
        locator = (chunk_id, page, excerpt)
        if locator in seen:
            return None
        seen.add(locator)
        validated_refs.append(
            {"page": page, "excerpt": excerpt, "chunkId": chunk_id}
        )
    return validated_refs


def _validate_llm_options(
    raw_options: object,
    *,
    question_type: str,
    evidence_scope: _LearningUnitEvidenceScope,
) -> list[dict[str, Any]] | None:
    if not isinstance(raw_options, list):
        return None
    if question_type in _LLM_TEXT_QUESTION_TYPES:
        return [] if not raw_options else None

    options: list[dict[str, Any]] = []
    seen_keys: set[str] = set()
    seen_texts: set[str] = set()
    for raw_option in raw_options:
        if not isinstance(raw_option, dict):
            return None
        key = _strict_nonempty_string(raw_option.get("key"))
        text = _strict_nonempty_string(raw_option.get("text"))
        if key is None or text is None or key in seen_keys or text in seen_texts:
            return None
        seen_keys.add(key)
        seen_texts.add(text)

        if question_type != "evidence_tracing":
            if any(field in raw_option for field in ("chunkId", "page", "excerpt")):
                return None
            options.append({"key": key, "text": text})
            continue

        chunk_id = raw_option.get("chunkId")
        page = raw_option.get("page")
        if not isinstance(chunk_id, str) or not chunk_id or chunk_id != chunk_id.strip():
            return None
        if type(page) is not int or chunk_id not in evidence_scope.allowed_chunk_ids:
            return None
        chunk_row = evidence_scope.material_by_chunk[chunk_id]
        if page != chunk_row["page_start"] or not _has_unique_literal_excerpt(
            chunk_row["content"], text
        ):
            return None
        options.append({"key": key, "text": text, "chunkId": chunk_id, "page": page})

    return options


def _candidate_payload(candidate: object) -> object:
    if isinstance(candidate, LLMQuestionCandidate):
        return candidate.payload
    # Keep tests and injected transports that use the same opaque protocol
    # usable without restoring the old normalized candidate attributes.
    return getattr(candidate, "payload", None)


def _build_generated_question_from_llm_candidate(
    *,
    learning_unit_id: str,
    unit_title: str,
    candidate: object,
    index: int,
    evidence_scope: _LearningUnitEvidenceScope,
) -> GeneratedQuestion | None:
    payload = _candidate_payload(candidate)
    if not isinstance(payload, dict):
        return None

    question_type = payload.get("question_type")
    if (
        not isinstance(question_type, str)
        or question_type not in _LLM_SUPPORTED_QUESTION_TYPES
    ):
        return None

    # ``answer`` is not used to construct the question.  If an older client
    # still sends it, require a harmless scalar shape so malformed legacy
    # payloads fail closed rather than becoming an accidental side channel.
    if "answer" in payload and _strict_nonempty_string(payload["answer"]) is None:
        return None

    raw_stem = _strict_nonempty_string(payload.get("question"))
    if raw_stem is None:
        return None
    validated_stem = _validate_question_stem(raw_stem, question_type)
    if not validated_stem:
        return None

    source_refs = _validate_llm_source_refs(
        payload.get("source_refs"), evidence_scope=evidence_scope
    )
    if source_refs is None:
        return None

    options = _validate_llm_options(
        payload.get("options"),
        question_type=question_type,
        evidence_scope=evidence_scope,
    )
    if options is None:
        return None

    raw_correct_answers = payload.get("correct_answers")
    if not isinstance(raw_correct_answers, list) or not raw_correct_answers:
        return None
    correct_answers: list[str] = []
    for raw_answer in raw_correct_answers:
        answer = _strict_nonempty_string(raw_answer)
        if answer is None or answer in correct_answers:
            return None
        correct_answers.append(answer)

    answer_text: str
    difficulty = "L2"
    if question_type in _LLM_TEXT_QUESTION_TYPES:
        if len(correct_answers) != 1 or not is_independent_text_stem(
            question_type=question_type,
            stem=validated_stem,
        ):
            return None
        answer_text = correct_answers[0]
    elif question_type == "judgment":
        option_map = {option["key"]: option["text"] for option in options}
        if (
            set(option_map) != {"true", "false"}
            or option_map != {"true": "正确", "false": "错误"}
            or len(correct_answers) != 1
            or correct_answers[0] not in option_map
            or judgment_proposition(validated_stem) is None
        ):
            return None
        answer_text = option_map[correct_answers[0]]
    elif question_type == "single_choice":
        option_map = {option["key"]: option["text"] for option in options}
        if (
            len(options) < 2
            or len(correct_answers) != 1
            or correct_answers[0] not in option_map
            or not is_independent_text_stem(
                question_type=question_type,
                stem=validated_stem,
            )
        ):
            return None
        answer_text = option_map[correct_answers[0]]
    elif question_type == "multiple_choice":
        option_map = {option["key"]: option["text"] for option in options}
        if (
            len(options) < 2
            or any(answer not in option_map for answer in correct_answers)
            or len(correct_answers) >= len(options)
            or not is_independent_text_stem(
                question_type=question_type,
                stem=validated_stem,
            )
        ):
            return None
        answer_text = "；".join(option_map[key] for key in correct_answers)
    else:
        if (
            not 2 <= len(options) <= 4
            or len(correct_answers) != 1
            or correct_answers[0] not in {option["key"] for option in options}
            or len(source_refs) != 1
            or not is_independent_text_stem(
                question_type=question_type,
                stem=validated_stem,
            )
        ):
            return None
        correct_option = next(
            option for option in options if option["key"] == correct_answers[0]
        )
        if source_refs[0] != {
            "page": correct_option["page"],
            "excerpt": correct_option["text"],
            "chunkId": correct_option["chunkId"],
        }:
            return None
        answer_text = correct_option["text"]
        difficulty = "L3"

    distractors = [
        option["key"] for option in options if option["key"] not in correct_answers
    ]
    question = GeneratedQuestion(
        id=f"{learning_unit_id}-q-{index:04d}",
        learning_unit_id=learning_unit_id,
        type=question_type,
        stem=validated_stem,
        answer=answer_text,
        explanation=_build_explanation(answer_text, unit_title),
        source_refs=source_refs,
        interaction_mode=_interaction_mode_for_type(question_type),
        correct_answers=correct_answers,
        distractors=distractors,
        options=options if question_type not in _LLM_TEXT_QUESTION_TYPES else [],
        evaluation=_default_evaluation(
            rubric="覆盖标准答案中的关键语义。",
            difficulty_level=difficulty,
            source_refs=source_refs,
        ),
        difficulty=difficulty,
    )
    if not _is_learner_deliverable_question(question):
        return None
    return question


def _build_generated_questions_from_llm_candidates(
    *,
    learning_unit_id: str,
    unit_title: str,
    candidates: list,
    evidence_scope: _LearningUnitEvidenceScope,
) -> list[GeneratedQuestion]:
    questions: list[GeneratedQuestion] = []
    for idx, candidate in enumerate(candidates, start=1):
        question = _build_generated_question_from_llm_candidate(
            learning_unit_id=learning_unit_id,
            unit_title=unit_title,
            candidate=candidate,
            index=idx,
            evidence_scope=evidence_scope,
        )
        if question is not None:
            questions.append(question)
    return questions


def _try_generate_questions_with_llm(
    *,
    conn: sqlite3.Connection,
    learning_unit_id: str,
    unit_row: sqlite3.Row,
    key_points: list[str],
    difficulties: list[str],
    source_refs: list[dict],
    evidence_scope: _LearningUnitEvidenceScope,
    llm_client: LLMClient | None,
    max_questions: int,
) -> QuestionGenerationResult:
    context_chunks = _build_llm_context_chunks(
        evidence_scope=evidence_scope,
    )
    client = llm_client if llm_client is not None else create_question_llm_client()
    result = generate_question_candidates_with_llm(
        learning_unit_id=learning_unit_id,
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

    questions = _build_generated_questions_from_llm_candidates(
        learning_unit_id=learning_unit_id,
        unit_title=unit_row["title"],
        candidates=result.candidates,
        evidence_scope=evidence_scope,
    )
    return QuestionGenerationResult(
        questions=questions,
        strategy="llm_generated" if questions else "llm_rejected",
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

    # 判断题只使用资料中已有的完整命题；名词短语、标题、残句和
    # 虚构 fallback 均不生成 judgment。
    judgment_claim = _rule_judgment_proposition(primary)
    if judgment_claim is not None:
        questions.append(GeneratedQuestion(
            id=f"{learning_unit_id}-q-0001",
            learning_unit_id=learning_unit_id,
            type="judgment",
            interaction_mode="text",
            stem=f"命题：{judgment_claim}。请只输入“正确”或“错误”。",
            answer="正确",
            explanation=_build_explanation(judgment_claim, unit_title),
            source_refs=source_refs,
            options=[],
            correct_answers=["正确"],
            distractors=["错误"],
            evaluation=_default_evaluation(
                rubric="判断题干中的命题是否符合原文。",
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

    return [
        question
        for question in questions
        if _is_learner_deliverable_question(question)
    ][:max_questions]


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
        conn.execute("BEGIN;")
        unit_row = require_current_unit(conn, learning_unit_id)
        if unit_row is None:
            return QuestionGenerationResult([], "fallback_rule_only")
        key_points_json = unit_row["key_points_json"]
        key_points = json.loads(key_points_json) if key_points_json else []
        difficulties_json = unit_row["difficulties_json"]
        difficulties = json.loads(difficulties_json) if difficulties_json else []
        source_refs_json = unit_row["source_refs_json"]
        try:
            parsed_source_refs = json.loads(source_refs_json) if source_refs_json else []
        except (TypeError, json.JSONDecodeError):
            parsed_source_refs = []
        source_refs = parsed_source_refs if isinstance(parsed_source_refs, list) else []
        evidence_scope = _build_learning_unit_evidence_scope(
            conn,
            unit_row=unit_row,
            source_refs=parsed_source_refs,
        )

        # Input rows/context belong to one read snapshot. Release its read lock
        # before LLM work; the later write must check this exact revision again.
        conn.rollback()
        def tagged(result: QuestionGenerationResult) -> QuestionGenerationResult:
            for question in result.questions:
                question.content_revision_id = unit_row["content_revision_id"]
                question.generation_path = result.strategy
            return result

        llm_generated = _try_generate_questions_with_llm(
            conn=conn,
            learning_unit_id=learning_unit_id,
            unit_row=unit_row,
            key_points=key_points,
            difficulties=difficulties,
            source_refs=source_refs,
            evidence_scope=evidence_scope,
            llm_client=llm_client,
            max_questions=max_questions,
        )
        if llm_generated.questions:
            return tagged(llm_generated)

        # A configured LLM response containing only invalid candidates is a
        # contract failure.  Do not hide it with rule questions that appear to
        # be a successful LLM generation.
        if llm_generated.strategy == "llm_rejected":
            return tagged(llm_generated)

        if not key_points:
            return QuestionGenerationResult([], llm_generated.strategy, llm_generated.llm_status)

        return tagged(QuestionGenerationResult(
            questions=_build_rule_based_questions(
                learning_unit_id=learning_unit_id,
                key_points=key_points,
                unit_title=unit_row["title"],
                source_refs=source_refs,
                max_questions=max_questions,
            ),
            strategy=llm_generated.strategy,
            llm_status=llm_generated.llm_status,
        ))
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
    with connection(Path(db_path)) as conn:
        try:
            conn.execute("BEGIN IMMEDIATE;")
            save_questions_in_connection(conn, questions)
            conn.commit()
        except Exception:
            conn.rollback()
            raise


def save_questions_in_connection(conn: sqlite3.Connection, questions: list[GeneratedQuestion]) -> None:
    """Admit and freeze a complete batch in the caller's write transaction."""
    if not conn.in_transaction:
        raise ValueError("question write requires a transaction")
    serialized_questions = [
        _serialized_question_values(question) for question in questions
    ]
    execution_metadata = [(question.content_revision_id, question.generation_path) for question in questions]
    for question_values in serialized_questions:
        require_learner_text_contract(question_values)

    timestamp = datetime.now(UTC).isoformat(timespec="seconds")

    # Validate the complete batch before the first insert.
    for question_values, (revision, _) in zip(serialized_questions, execution_metadata):
        unit = require_current_unit(conn, question_values["learning_unit_id"])
        if unit is None:
            raise ValueError("LearningUnit does not exist")
        if revision is not None:
            require_revision(conn, unit["document_id"], revision)
        if question_values["objective_version_id"] is not None:
            from app.services.instrument_objective_service import admit_objective_question
            admit_objective_question(conn, question_values)
    for question_values, (_, generation_path) in zip(serialized_questions, execution_metadata):
        insert_question(
            conn,
            **question_values,
            created_at=timestamp,
            generation_path=generation_path,
        )
