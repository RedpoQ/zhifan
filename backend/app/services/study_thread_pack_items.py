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
    LearnerTextContractError,
    is_independent_text_stem,
)
from app.services import answer_service, question_service
from app.services.study_thread_common import StudyThreadError

PACK_KIND_TRUE_FALSE = "true_false"
PACK_KIND_SINGLE_CHOICE = "single_choice"
PACK_KINDS: tuple[str, ...] = (PACK_KIND_TRUE_FALSE, PACK_KIND_SINGLE_CHOICE)
PACK_TRUE_LABEL = "正确"
PACK_FALSE_LABEL = "错误"

MAX_PACK_HINT_CHARS = 800
MAX_PACK_PROMPT_CHARS = 800
MAX_PACK_OPTION_LABEL_CHARS = 400
MAX_PACK_EXPLANATION_CHARS = 1200
MAX_PACK_TAKEAWAY_CHARS = 800


def normalize_pack(
    *, pack_id: str, thread_id: str, unit_id: str, raw: Mapping[str, Any]
) -> dict[str, Any]:
    """Freeze a model pack into the persisted shape with stable ids.

    Enforces the composition contract here (one ``true_false`` plus one or two
    ``single_choice``) and assigns the item/question/card ids deterministically
    from the cache fingerprint so a cache hit returns the same pack.
    """
    hint = raw.get("hint") or ""
    if not isinstance(hint, str):
        hint = ""
    hint = hint.strip()[:MAX_PACK_HINT_CHARS]

    raw_items = raw.get("items")
    if not isinstance(raw_items, list) or not raw_items:
        raise StudyThreadError(
            "MODEL_GENERATION_FAILED", "模型没有返回题包题目，请重新生成。", 503
        )
    true_false = [item for item in raw_items if item.get("kind") == PACK_KIND_TRUE_FALSE]
    single_choice = [
        item for item in raw_items if item.get("kind") == PACK_KIND_SINGLE_CHOICE
    ]
    if len(true_false) != 1 or not 1 <= len(single_choice) <= 2:
        raise StudyThreadError(
            "MODEL_GENERATION_FAILED",
            "题包必须恰好包含 1 道判断题和 1～2 道单选题，请重新生成。",
            503,
        )
    if len(true_false) + len(single_choice) != len(raw_items):
        raise StudyThreadError(
            "MODEL_GENERATION_FAILED", "题包包含不受支持的题型，请重新生成。", 503
        )

    ordered = true_false + single_choice
    items: list[dict[str, Any]] = []
    for index, raw_item in enumerate(ordered, start=1):
        kind = raw_item["kind"]
        prompt = str(raw_item["prompt"] or "").strip()[:MAX_PACK_PROMPT_CHARS]
        if not is_independent_text_stem(question_type="single_choice", stem=prompt):
            raise StudyThreadError(
                "MODEL_GENERATION_FAILED",
                "题面必须自包含，不能包含“请选择/下列/选项/哪一项”等选择措辞。",
                503,
            )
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
                raise StudyThreadError(
                    "MODEL_GENERATION_FAILED", "题包选项缺少 key/label/explanation。", 503
                )
            if key in seen_keys:
                raise StudyThreadError(
                    "MODEL_GENERATION_FAILED", "题包选项 key 不能重复。", 503
                )
            seen_keys.add(key)
            if is_correct:
                correct_keys.append(key)
            if kind == PACK_KIND_TRUE_FALSE:
                label = PACK_TRUE_LABEL if key == "true" else PACK_FALSE_LABEL
            # The stored label *is* the choice the learner picks from, so two
            # options that store the same one are one choice rendered twice and
            # nothing downstream can tell them apart (#537). Checked after the
            # judgment pair is forced above, so a fixed ``正确``/``错误`` pair never
            # trips it. Labels that differ only in whitespace are *not* this
            # rule: they stay distinguishable as stored text and are refused by
            # name when a typed answer has to resolve one of them.
            if label in seen_labels:
                raise StudyThreadError(
                    "MODEL_GENERATION_FAILED", "题包选项 label 不能重复。", 503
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
            raise StudyThreadError(
                "MODEL_GENERATION_FAILED", "题包题目至少需要两个选项。", 503
            )
        if len(correct_keys) != 1:
            raise StudyThreadError(
                "MODEL_GENERATION_FAILED", "题包题目必须恰好有一个正确答案。", 503
            )
        if kind == PACK_KIND_TRUE_FALSE and set(seen_keys) != {"true", "false"}:
            raise StudyThreadError(
                "MODEL_GENERATION_FAILED", "判断题的选项 key 必须是 true/false。", 503
            )
        takeaway = (raw_item.get("noteTakeaway") or "").strip()
        items.append(
            {
                "itemId": f"{pack_id}-item-{index}",
                "questionId": f"{pack_id}-q-{index}",
                "kind": kind,
                "prompt": prompt,
                "options": options,
                "noteTakeaway": takeaway[:MAX_PACK_TAKEAWAY_CHARS] or None,
            }
        )
    return {
        "packId": pack_id,
        "threadId": thread_id,
        "unitId": unit_id,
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
#: | ``kind``                    | yes       | chooses the input control (true/false vs single choice) |
#: | ``prompt``                  | yes       | the question itself; the item is what the answer answers |
#: | ``options[].key``           | yes       | the value the submit call sends back |
#: | ``options[].label``         | yes       | the choice text; without ``isCorrect`` the correct one is indistinguishable |
#: | ``options[].isCorrect``     | no        | names the correct option outright |
#: | ``options[].explanation``   | no        | the prompt asks for the *correct* option's rationale, so this text is the answer |
#: | ``noteTakeaway``            | no        | one-sentence restatement of the answer: 判断题「两个变量同时变化。」的 takeaway 就是「两个变量是先后关系。」 |


def pack_learner_delivery(pack: Mapping[str, Any]) -> dict[str, Any]:
    """The only pack shape a client may receive before it submits an answer.

    Built field by field from the table above: identity, ``kind``, the stem, and
    each option's ``key``/``label``. Nothing that answers the item leaves the
    server, including ``item``-level prose — ``noteTakeaway`` states the verdict
    in words just as ``isCorrect`` does in a boolean. The frozen pack keeps all
    of it, because judging, regeneration and the attempt history read it; only
    the delivered copy loses it. After a submission the client reads the
    solution from the submission receipt (``correctKey`` / ``correctLabel`` /
    ``correctExplanation`` / ``noteTakeaway``), which is the path that already
    exists — this function adds no second one.
    """

    return {
        "packId": str(pack["packId"]),
        "threadId": str(pack["threadId"]),
        "unitId": str(pack["unitId"]),
        "hint": pack.get("hint"),
        "items": [
            {
                "itemId": str(item["itemId"]),
                "questionId": str(item["questionId"]),
                "kind": str(item["kind"]),
                "prompt": str(item["prompt"]),
                "options": [
                    {"key": str(option["key"]), "label": str(option["label"])}
                    for option in item["options"]
                ],
            }
            for item in pack["items"]
        ],
    }


def _pack_item_instrument(item: Mapping[str, Any]) -> ChoiceInstrument | None:
    return instrument_from_metadata(
        {
            "interactionMode": "single_choice",
            "options": [
                {"key": str(option["key"]), "text": str(option["label"])}
                for option in item["options"]
            ],
        }
    )


def pack_to_questions(
    pack: Mapping[str, Any], *, unit_id: str, content_revision_id: str
) -> list[Any]:
    """Map each pack item to a persisted single-choice Question row.

    Both ``true_false`` and ``single_choice`` are stored as ``single_choice``
    questions (with ``true``/``false`` or ``A``/``B`` keys): the learner sees the
    pack's own ``kind`` and labels, and the Question row is the closed-option
    standard the answer owner judges against without a model call.
    """
    questions: list[Any] = []
    for item in pack["items"]:
        options = [{"key": str(o["key"]), "text": str(o["label"])} for o in item["options"]]
        correct = next(o for o in item["options"] if o["isCorrect"])
        questions.append(
            question_service.GeneratedQuestion(
                id=str(item["questionId"]),
                learning_unit_id=unit_id,
                type="single_choice",
                stem=str(item["prompt"]),
                answer=str(correct["label"]),
                explanation=str(correct["explanation"]),
                source_refs=[],
                interaction_mode="single_choice",
                options=options,
                correct_answers=[str(correct["key"])],
                distractors=[
                    str(o["key"]) for o in item["options"] if not o["isCorrect"]
                ],
                evaluation={"rubric": "按冻结选项集判题，零模型调用。"},
                difficulty="L2",
                content_revision_id=content_revision_id,
                generation_path="structured_practice_pack",
                objective_version_id=None,
            )
        )
    return questions


def submit_pack_answer_in_tx(
    conn: sqlite3.Connection,
    *,
    item: Mapping[str, Any],
    selected_key: str,
    hint_used: bool,
    idempotency_key: str,
    timestamp: str,
) -> answer_service.AnswerResult | None:
    """Judge one pack item through the answer owner, in the caller's transaction.

    The Attempt and (on wrong/hint) the weakness row commit with the receipt, or
    all roll back. Zero model call: the standard is the frozen option set.
    """
    instrument = _pack_item_instrument(item)
    if instrument is None:
        raise StudyThreadError(
            "INVALID_RESPONSE", "题包选项无法形成判题标准。", 422
        )
    try:
        return answer_service.submit_answer_in_connection(
            conn,
            str(item["questionId"]),
            "",
            answer_payload={
                "source": "study_thread_practice_pack",
                "itemId": str(item["itemId"]),
                "questionId": str(item["questionId"]),
                "selectedOptionKeys": [selected_key],
            },
            timestamp=timestamp,
            # One attempt per client submission: the submit receipt is the retry
            # boundary, and the service rejects a fresh key for an answered item.
            idempotency_key=f"pack:{idempotency_key}",
            hint_used=hint_used,
            choice_selection=answer_service.ChoiceSelection(
                selected_keys=(selected_key,),
                binding=instrument,
                artifact_id=str(item["itemId"]),
                revision=1,
                component_id=str(item["itemId"]),
            ),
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
