"""Build frozen practice-pack Questions and submit their selections to Answer.

This module also owns what a client may read *before* it submits: a pack item is
frozen with ``isCorrect``, a per-option ``explanation`` (the correct option's
explanation is the rationale for the answer) and a ``noteTakeaway`` that states
the verdict in prose, and none of the three may leave the server on a read
(#524 F1). :func:`pack_learner_delivery` is that one projection. It shares the
policy of :func:`app.models.question_delivery.learner_delivery` — no verdict
before the submission — but not its shape: a closed-option item has to deliver
the option text the learner picks from, whereas ``learner_delivery`` delivers no
options at all, because that interaction mode asks for text the learner
produces. The verdict keeps its own path, the submission receipt.
"""
from __future__ import annotations

import sqlite3
from collections.abc import Mapping
from typing import Any

from app.models.choice_criterion import ChoiceInstrument, instrument_from_metadata
from app.models.question_delivery import (
    INDEPENDENT_STEM_MESSAGE,
    LearnerTextContractError,
    is_independent_text_stem,
)
from app.services import answer_service, model_call_record, question_service
from app.services.study_thread_common import StudyThreadError
from app.services.study_thread_pack_exposure import item_exposure

PACK_KIND_TRUE_FALSE = "true_false"
PACK_KIND_SINGLE_CHOICE = "single_choice"
PACK_KIND_MULTIPLE_CHOICE = "multiple_choice"
PACK_KIND_SHORT_ANSWER = "short_answer"
PACK_KINDS: tuple[str, ...] = (
    PACK_KIND_TRUE_FALSE,
    PACK_KIND_SINGLE_CHOICE,
    PACK_KIND_MULTIPLE_CHOICE,
    PACK_KIND_SHORT_ANSWER,
)
JUDGED_PACK_KINDS: tuple[str, ...] = (
    PACK_KIND_TRUE_FALSE,
    PACK_KIND_SINGLE_CHOICE,
    PACK_KIND_MULTIPLE_CHOICE,
)
PACK_TRUE_LABEL = "正确"
PACK_FALSE_LABEL = "错误"

MIN_PACK_ITEMS = 2
MAX_PACK_ITEMS = 4

MAX_PACK_HINT_CHARS = 800
MAX_PACK_PROMPT_CHARS = 800
MAX_PACK_OPTION_LABEL_CHARS = 400
MAX_PACK_OPTION_LABEL_RATIO = 3
MAX_PACK_EXPLANATION_CHARS = 1200
MAX_PACK_TAKEAWAY_CHARS = 800
MAX_PACK_ANSWER_CHARS = 1200


def _composition_error(
    message: str, rule: str | None = None
) -> StudyThreadError:
    details = {"ruleCode": rule} if rule else None
    return StudyThreadError(
        "MODEL_GENERATION_FAILED", message, 503, details=details
    )


def _takeaway(raw_item: Mapping[str, Any]) -> str | None:
    takeaway = (raw_item.get("noteTakeaway") or "").strip()
    return takeaway[:MAX_PACK_TAKEAWAY_CHARS] or None


def _label_lengths_are_balanced(options: list[dict[str, Any]]) -> bool:
    """Whether the correct option's wording is shaped like its distractors'.

    The #782 option-quality rule says a correct option may not stand out by being
    far longer or shorter than the statements it competes with: that is a
    positional tell dressed as content, and the learner reads it instead of the
    material. The bound is deliberately loose (3x either way) so only an obvious
    tell is refused, and it is computed on what is actually stored, so truncation
    can neither create nor hide a violation.
    """

    correct = [len(str(o["label"])) for o in options if o["isCorrect"]]
    wrong = [len(str(o["label"])) for o in options if not o["isCorrect"]]
    if not correct or not wrong:
        return True
    mean_wrong = sum(wrong) / len(wrong)
    if mean_wrong <= 0:
        return True
    mean_correct = sum(correct) / len(correct)
    return (
        mean_correct <= mean_wrong * MAX_PACK_OPTION_LABEL_RATIO
        and mean_correct * MAX_PACK_OPTION_LABEL_RATIO >= mean_wrong
    )


def _closed_options(
    *, kind: str, raw_item: Mapping[str, Any]
) -> tuple[list[dict[str, Any]], list[str]]:
    """Freeze one closed-option item's options and its correct keys.

    Every rule here is a way the item could stop being judgeable, so it is
    enforced at admission rather than discovered at submission: two options are
    the minimum a choice needs, a judgment is exactly the 正确/错误 pair, single
    choice has exactly one correct option, and multiple choice needs at least two
    so "pick the second one as well" is not a single-choice question in disguise.
    """
    options: list[dict[str, Any]] = []
    seen_keys: set[str] = set()
    seen_labels: set[str] = set()
    correct_keys: list[str] = []
    for raw_option in raw_item.get("options") or []:
        key = str(raw_option.get("key") or "").strip()
        label = str(raw_option.get("label") or "").strip()[
            :MAX_PACK_OPTION_LABEL_CHARS
        ]
        explanation = str(raw_option.get("explanation") or "").strip()[
            :MAX_PACK_EXPLANATION_CHARS
        ]
        is_correct = bool(raw_option.get("isCorrect"))
        if not key or not label or not explanation:
            raise _composition_error(
                "题包选项缺少 key/label/explanation。",
                model_call_record.RULE_TRANSFER_OPTION_MISSING_FIELD,
            )
        if key in seen_keys:
            raise _composition_error(
                "题包选项 key 不能重复。",
                model_call_record.RULE_TRANSFER_OPTION_KEY_DUPLICATE,
            )
        seen_keys.add(key)
        if is_correct:
            correct_keys.append(key)
        if kind == PACK_KIND_TRUE_FALSE:
            label = PACK_TRUE_LABEL if key == "true" else PACK_FALSE_LABEL
        if label in seen_labels:
            raise _composition_error(
                "题包选项 label 不能重复。",
                model_call_record.RULE_TRANSFER_OPTION_LABEL_DUPLICATE,
            )
        seen_labels.add(label)
        options.append(
            {
                "key": key,
                "label": label,
                "isCorrect": is_correct,
                "explanation": explanation,
            }
        )
    if len(options) < 2:
        raise _composition_error(
            "题包题目至少需要两个选项。",
            model_call_record.RULE_TRANSFER_TOO_FEW_OPTIONS,
        )
    if kind == PACK_KIND_TRUE_FALSE:
        if set(seen_keys) != {"true", "false"}:
            raise _composition_error(
                "判断题的选项 key 必须是 true/false。",
                model_call_record.RULE_TRANSFER_TRUE_FALSE_KEYS,
            )
        if len(correct_keys) != 1:
            raise _composition_error(
                "判断题必须恰好有一个正确答案。",
                model_call_record.RULE_TRANSFER_TRUE_FALSE_CORRECT_COUNT,
            )
    elif kind == PACK_KIND_SINGLE_CHOICE:
        if len(correct_keys) != 1:
            raise _composition_error(
                "单选题必须恰好有一个正确答案。",
                model_call_record.RULE_TRANSFER_SINGLE_CHOICE_CORRECT_COUNT,
            )
    else:
        if len(correct_keys) < 2:
            raise _composition_error(
                "多选题至少需要两个正确答案。",
                model_call_record.RULE_TRANSFER_MULTIPLE_CHOICE_CORRECT_COUNT,
            )
        if len(options) - len(correct_keys) < 1:
            raise _composition_error(
                "多选题至少需要一个错误选项。",
                model_call_record.RULE_TRANSFER_MULTIPLE_CHOICE_NO_WRONG_OPTION,
            )
    if not _label_lengths_are_balanced(options):
        raise _composition_error(
            "正确选项与干扰项的长度、具体程度应当接近，不能靠长度或措辞暗示答案。",
            model_call_record.RULE_TRANSFER_LABELS_UNBALANCED,
        )
    return options, correct_keys


def _short_answer_reference(raw_item: Mapping[str, Any]) -> str:
    """The frozen reference answer a short-answer item must carry.

    Without it the item would ask for prose and then have nothing to check
    against; a prompt that cannot be checked is refused at admission instead of
    being delivered as if it could be.
    """
    if raw_item.get("options") not in (None, []):
        raise _composition_error("简答题不能带选项。")
    answer = str(raw_item.get("answer") or "").strip()[:MAX_PACK_ANSWER_CHARS]
    if not answer:
        raise _composition_error("简答题必须给出参考要点（answer）。")
    return answer


def normalize_transfer_item(
    raw: Mapping[str, Any], *, item_id: str, question_id: str
) -> dict[str, Any]:
    """Freeze one transfer question through the pack's own admission rules (#709).

    A wrong-answer correction offers one new-situation transfer question. It must
    be judgeable and bindable, so it goes through the same owner as a pack item:
    the same supported closed kinds (``JUDGED_PACK_KINDS``), the same option-quality
    rules (``_closed_options``) and the same self-contained stem contract
    (``is_independent_text_stem``). Only the 2~4 item composition rule of a pack
    does not apply here - a transfer is one question, not a pack. The ids are
    assigned by the caller from the saved answer, so a retry names the same row.
    """
    if not isinstance(raw, Mapping):
        raise _composition_error(
            "迁移题必须是一个对象。",
            model_call_record.RULE_TRANSFER_NOT_OBJECT,
        )
    kind = raw.get("kind")
    if kind not in JUDGED_PACK_KINDS:
        raise _composition_error(
            "迁移题必须是可判定的题型：判断题、单选题或多选题。",
            model_call_record.RULE_TRANSFER_KIND_INVALID,
        )
    prompt = str(raw.get("prompt") or "").strip()[:MAX_PACK_PROMPT_CHARS]
    if not prompt:
        raise _composition_error(
            "迁移题缺少题面。",
            model_call_record.RULE_TRANSFER_PROMPT_MISSING,
        )
    if not is_independent_text_stem(question_type="single_choice", stem=prompt):
        raise _composition_error(
            f"迁移{INDEPENDENT_STEM_MESSAGE}",
            model_call_record.RULE_TRANSFER_STEM_NOT_INDEPENDENT,
        )
    options, _ = _closed_options(kind=str(kind), raw_item=raw)
    return {
        "itemId": item_id,
        "questionId": question_id,
        "kind": str(kind),
        "prompt": prompt,
        "options": options,
        "noteTakeaway": _takeaway(raw),
    }


def normalize_pack_item(raw_item: Mapping[str, Any]) -> dict[str, Any]:
    """Freeze one admitted pack item, or raise the rule it broke.

    The per-item admission rules - a supported kind, a self-contained stem, and
    either a judgeable option set (through :func:`_closed_options`) or a short
    answer's reference - live here and are applied by the pack itself and by its
    first-question preview (#1231). One rule set means a preview can never show
    an item the pack would refuse, and a new rule cannot land in only one path.

    Identity is added by :func:`normalize_pack`: the preview reads this shape
    without ids, because an item that was never published has nothing to submit
    against.
    """
    kind = raw_item.get("kind")
    if kind not in PACK_KINDS:
        raise _composition_error("题包包含不受支持的题型，请重新生成。")
    prompt = str(raw_item.get("prompt") or "").strip()[:MAX_PACK_PROMPT_CHARS]
    if not prompt or not is_independent_text_stem(
        question_type="single_choice", stem=prompt
    ):
        raise _composition_error(INDEPENDENT_STEM_MESSAGE)
    item: dict[str, Any] = {
        "kind": str(kind),
        "prompt": prompt,
        "noteTakeaway": _takeaway(raw_item),
    }
    if kind == PACK_KIND_SHORT_ANSWER:
        item["answer"] = _short_answer_reference(raw_item)
    else:
        options, _ = _closed_options(kind=str(kind), raw_item=raw_item)
        item["options"] = options
    return item


def preview_pack_item(raw_item: Mapping[str, Any]) -> dict[str, Any] | None:
    """The pre-publish preview of one raw pack item, or ``None`` when refused.

    This is the delivered shape minus identity: ``kind``, the stem and each
    option's ``key``/``label``. Nothing that answers the item leaves the server -
    not ``isCorrect``, not an option's ``explanation``, not ``noteTakeaway`` (it
    states the verdict in words) and not a short answer's ``answer`` - so the
    preview cannot be used as an answer key while the pack is still unpublished.
    """
    try:
        item = normalize_pack_item(raw_item)
    except StudyThreadError:
        return None
    return {
        "kind": str(item["kind"]),
        "prompt": str(item["prompt"]),
        "options": [
            {"key": str(option["key"]), "label": str(option["label"])}
            for option in item.get("options") or []
        ],
    }


def normalize_pack(
    *,
    pack_id: str,
    thread_id: str,
    unit_id: str | None,
    raw: Mapping[str, Any],
    objective_version_id: str | None = None,
    explainer_artifact_id: str | None = None,
    explainer_revision: int = 0,
) -> dict[str, Any]:
    """Freeze a model pack into the persisted shape with stable ids.

    Enforces the composition contract here (2–4 items; at most one judgment; at
    least one app-judged choice item) and assigns the item/question/card ids
    deterministically from the cache fingerprint so a cache hit returns the same
    pack.

    ``unit_id`` and ``objective_version_id`` are the target the pack practises
    (#718): a chapter of a document, or a sealed Objective version that names no
    material. Exactly one of them is set, and both are carried on the frozen
    pack so a submission names the target it answered without re-resolving the
    thread.
    """
    hint = raw.get("hint") or ""
    if not isinstance(hint, str):
        hint = ""
    hint = hint.strip()[:MAX_PACK_HINT_CHARS]

    raw_items = raw.get("items")
    if not isinstance(raw_items, list) or not raw_items:
        raise _composition_error("模型没有返回题包题目，请重新生成。")
    if not MIN_PACK_ITEMS <= len(raw_items) <= MAX_PACK_ITEMS:
        raise _composition_error(
            f"题包必须包含 {MIN_PACK_ITEMS}～{MAX_PACK_ITEMS} 道题，请重新生成。"
        )
    if any(item.get("kind") not in PACK_KINDS for item in raw_items):
        raise _composition_error("题包包含不受支持的题型，请重新生成。")
    kinds = [str(item["kind"]) for item in raw_items]
    if kinds.count(PACK_KIND_TRUE_FALSE) > 1:
        raise _composition_error("题包最多包含 1 道判断题，请重新生成。")
    if not any(kind in JUDGED_PACK_KINDS for kind in kinds):
        raise _composition_error(
            "题包至少要包含 1 道判断题、单选题或多选题，请重新生成。"
        )

    items: list[dict[str, Any]] = []
    for index, raw_item in enumerate(raw_items, start=1):
        item = normalize_pack_item(raw_item)
        items.append(
            {
                "itemId": f"{pack_id}-item-{index}",
                "questionId": f"{pack_id}-q-{index}",
                **item,
            }
        )
    return {
        "packId": pack_id,
        "threadId": thread_id,
        "unitId": unit_id,
        "objectiveVersionId": objective_version_id,
        "explainerArtifactId": explainer_artifact_id,
        "explainerRevision": explainer_revision,
        "hint": hint,
        "items": items,
    }


#: Every frozen key, judged once against "does this field answer its item?"
#: (#524 F1 review). Delivered keys are listed by name in
#: :func:`pack_learner_delivery`; a field added to ``normalize_pack`` later is
#: withheld until someone records the answer here, because the projection is an
#: allow-list rather than ``**item`` minus a denylist.
#:
#: | frozen key                  | delivered | why                                          |
#: | --------------------------- | --------- | -------------------------------------------- |
#: | ``packId``/``threadId``/``unitId`` | yes | identity the submit call and the UI label need; answers nothing |
#: | ``hint``                    | yes       | the pre-answer nudge the learner may spend; using it is recorded as ``hintUsed``, so it cannot state the answer |
#: | ``itemId``/``questionId`` | yes | identity the submit call sends back; answers nothing |
#: | ``prompt``                  | yes       | the question itself; the item is what the answer answers |
#: | ``options[].key``           | yes       | the value the submit call sends back |
#: | ``options[].label``         | yes       | the choice text; without ``isCorrect`` the correct one is indistinguishable |
#: | ``options[].isCorrect``     | no        | names the correct option outright |
#: | ``options[].explanation``   | no        | the prompt asks for the *correct* option's rationale, so this text is the answer |
#: | ``noteTakeaway``            | no        | one-sentence restatement of the answer: 判断题「两个变量同时变化。」的 takeaway 就是「两个变量是先后关系。」 |


def _delivered_item(
    item: Mapping[str, Any], exposure: Mapping[str, Mapping[str, Any]] | None
) -> dict[str, Any]:
    state = item_exposure(exposure, str(item["itemId"]))
    return {
        "itemId": str(item["itemId"]),
        "questionId": str(item["questionId"]),
        "kind": str(item["kind"]),
        "prompt": str(item["prompt"]),
        "options": [
            {"key": str(option["key"]), "label": str(option["label"])}
            for option in item.get("options") or []
        ],
        "needsReview": bool(state["needsReview"]),
        "coachRevealed": bool(state["coachRevealed"]),
        "lastRevealedAt": state["lastRevealedAt"],
    }


def pack_learner_delivery(
    pack: Mapping[str, Any],
    *,
    exposure: Mapping[str, Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """The only pack shape a client may receive before it submits an answer.

    Built field by field from the table above: identity, ``kind``, the stem, and
    each option's ``key``/``label``. Nothing that answers the item leaves the
    server, including ``item``-level prose — ``noteTakeaway`` states the verdict
    in words just as ``isCorrect`` does in a boolean. ``objectiveVersionId``
    belongs to the same identity group as ``unitId`` (#718): it says which target
    the pack practises and answers nothing. The frozen pack keeps all
    of it, because judging, regeneration and the attempt history read it; only
    the delivered copy loses it. After a submission the client reads the
    solution from the submission receipt (``correctKey`` / ``correctLabel`` /
    ``correctExplanation`` / ``noteTakeaway``), which is the path that already
    exists — this function adds no second one.

    ``exposure`` is the persisted non-mastery exposure index of the read path
    (#1075): ``needsReview`` and ``coachRevealed`` state whether a reveal was
    already recorded for the item, and ``lastRevealedAt`` says when (ISO string
    or null). It states the learner's exposure, not the answer, so it is
    delivered by name like every other field here. An item without an entry is
    delivered as ``false``/``false``/``null``.
    """

    return {
        "packId": str(pack["packId"]),
        "threadId": str(pack["threadId"]),
        "unitId": None if pack.get("unitId") is None else str(pack["unitId"]),
        "objectiveVersionId": (
            None
            if pack.get("objectiveVersionId") is None
            else str(pack["objectiveVersionId"])
        ),
        "hint": pack.get("hint"),
        "items": [_delivered_item(item, exposure) for item in pack["items"]],
    }


def _pack_item_instrument(item: Mapping[str, Any]) -> ChoiceInstrument | None:
    interaction_mode = (
        PACK_KIND_MULTIPLE_CHOICE
        if str(item["kind"]) == PACK_KIND_MULTIPLE_CHOICE
        else PACK_KIND_SINGLE_CHOICE
    )
    return instrument_from_metadata(
        {
            "interactionMode": interaction_mode,
            "options": [
                {"key": str(option["key"]), "text": str(option["label"])}
                for option in item.get("options") or []
            ],
        }
    )


def _closed_question(
    item: Mapping[str, Any],
    *,
    unit_id: str | None,
    content_revision_id: str | None,
    generation_path: str = "structured_practice_pack",
):
    options = [
        {"key": str(o["key"]), "text": str(o["label"])}
        for o in item.get("options") or []
    ]
    correct = [o for o in item.get("options") or [] if o["isCorrect"]]
    kind = str(item["kind"])
    question_type = (
        "multiple_choice" if kind == PACK_KIND_MULTIPLE_CHOICE else "single_choice"
    )
    return question_service.GeneratedQuestion(
        id=str(item["questionId"]),
        learning_unit_id=unit_id,
        type=question_type,
        stem=str(item["prompt"]),
        answer="\n".join(str(o["label"]) for o in correct),
        explanation="\n".join(str(o["explanation"]) for o in correct),
        source_refs=[],
        interaction_mode=question_type,
        options=options,
        correct_answers=[str(o["key"]) for o in correct],
        distractors=[str(o["key"]) for o in item.get("options") or [] if not o["isCorrect"]],
        evaluation={"rubric": "按冻结选项集判题，零模型调用。"},
        difficulty="L2",
        content_revision_id=content_revision_id,
        generation_path=generation_path,
        objective_version_id=None,
    )


def _short_answer_question(
    item: Mapping[str, Any],
    *,
    unit_id: str | None,
    content_revision_id: str | None,
):
    """One short-answer prompt, stored as the explicitly unjudged question type.

    ``open_discussion`` is the product's existing way of saying "this prompt is
    not compared": the answer owner records the text with ``result=unknown``,
    ``counts_toward_review`` excludes it from review evidence, and no weakness is
    invented. The pack therefore adds no second judging rule — it uses the one
    that already exists for exactly this shape.
    """
    reference = str(item["answer"])
    return question_service.GeneratedQuestion(
        id=str(item["questionId"]),
        learning_unit_id=unit_id,
        type="open_discussion",
        stem=str(item["prompt"]),
        answer=reference,
        explanation=reference,
        source_refs=[],
        interaction_mode="text",
        options=[],
        correct_answers=[],
        distractors=[],
        evaluation={"rubric": "简答题只有冻结参考要点，提交后不自动判定。"},
        difficulty="L2",
        content_revision_id=content_revision_id,
        generation_path="structured_practice_pack",
        objective_version_id=None,
    )


def pack_to_questions(
    pack: Mapping[str, Any],
    *,
    unit_id: str | None,
    content_revision_id: str | None,
    generation_path: str = "structured_practice_pack",
) -> list[Any]:
    """Map each pack item to a persisted Question row the answer owner can judge.

    Closed items keep the pack's own options and labels; the Question row is the
    closed-option standard the answer owner judges against without a model call.
    A short answer keeps its frozen reference as the row's answer and is stored as
    ``open_discussion`` so nothing downstream claims it was judged.

    An Objective pack names no LearningUnit and no document revision: the
    Question is a practice instrument for the thread's target, not the Objective
    version's own sealed Instrument (#718). Its Attempt is therefore deliberately
    *unbound* — the objective's Evidence ledger keeps reading the instruments that
    version actually declared.
    """
    questions: list[Any] = []
    for item in pack["items"]:
        if str(item["kind"]) == PACK_KIND_SHORT_ANSWER:
            questions.append(
                _short_answer_question(
                    item, unit_id=unit_id, content_revision_id=content_revision_id
                )
            )
        else:
            questions.append(
                _closed_question(
                    item,
                    unit_id=unit_id,
                    content_revision_id=content_revision_id,
                    generation_path=generation_path,
                )
            )
    return questions


SHORT_ANSWER_NOT_JUDGED = "pack_short_answer_reference_only_v1"


def submit_pack_answer_in_tx(
    conn: sqlite3.Connection,
    *,
    item: Mapping[str, Any],
    selected_keys: tuple[str, ...],
    text: str,
    hint_used: bool | None,
    idempotency_key: str,
    timestamp: str,
    sync_weakness: bool = True,
) -> answer_service.AnswerResult | None:
    """Judge one pack item through the answer owner, in the caller's transaction.

    A closed item is judged against its frozen option set (one key for judgment /
    single choice, several for multiple choice). A short-answer item submits its
    text and is recorded as unjudged — the receipt carries the frozen reference
    beside it. Either way the Attempt and (on wrong/hint) the weakness row commit
    with the receipt, or all roll back, and no model call is made.
    """
    is_short_answer = str(item["kind"]) == PACK_KIND_SHORT_ANSWER
    instrument = None if is_short_answer else _pack_item_instrument(item)
    if not is_short_answer and instrument is None:
        raise StudyThreadError(
            "INVALID_RESPONSE", "题包选项无法形成判题标准。", 422
        )
    payload: dict[str, Any] = {
        "source": "study_thread_practice_pack",
        "itemId": str(item["itemId"]),
        "questionId": str(item["questionId"]),
    }
    if is_short_answer:
        payload["text"] = text
        payload["criterion"] = SHORT_ANSWER_NOT_JUDGED
        selection = None
    else:
        payload["selectedOptionKeys"] = list(selected_keys)
        selection = answer_service.ChoiceSelection(
            selected_keys=selected_keys,
            binding=instrument,
            artifact_id=str(item["itemId"]),
            revision=1,
            component_id=str(item["itemId"]),
        )
    try:
        return answer_service.submit_answer_in_connection(
            conn,
            str(item["questionId"]),
            "",
            answer_payload=payload,
            timestamp=timestamp,
            # One attempt per client submission: the submit receipt is the retry
            # boundary, and the service rejects a fresh key for an answered item.
            idempotency_key=f"pack:{idempotency_key}",
            hint_used=hint_used,
            choice_selection=selection,
            sync_weakness=sync_weakness,
        )
    except answer_service.ChoiceEvidenceRefused as exc:
        raise StudyThreadError(
            "INVALID_RESPONSE",
            "题包选项已失效，请重新生成题包。",
            409,
            details={"detail": exc.code},
        ) from exc
    except (
        answer_service.InvalidObservationSubmission,
        answer_service.AnswerIdempotencyConflict,
        LearnerTextContractError,
        ValueError,
    ) as exc:
        raise StudyThreadError(
            "INVALID_RESPONSE", "这道题无法按题包判题。", 422
        ) from exc
