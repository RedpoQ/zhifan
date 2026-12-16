"""The one entry point for a question the coach writes for a card (#518).

Why this module exists at all: a coach card used to be bindable only to a
question that some *other* flow had already produced, so a card the coach wrote
itself had nothing to bind to - it stayed ``pending_judgement`` and never reached
review. The fix is not a second question store. It is this thin layer, which:

* turns the card tool's arguments into a :class:`question_service.GeneratedQuestion`
  and hands it to :func:`question_service.save_questions_in_connection` - the
  single owner of admission, freezing and the learner-visible text contract. No
  rule is restated here, so a stem that owner refuses is refused here too;
* adds the one fact admission cannot know: whether the stored question is
  *decidable*. A practice question is read back and put to the answer service's
  own predicate; an undecidable one is a refusal, not a stored prompt that can
  only ever be pending;
* writes an open discussion prompt as the type that means "nothing compares
  this" (``app.models.question_types.OPEN_DISCUSSION``), so "not counted in
  review" is a declared property instead of a missing binding.
"""

from __future__ import annotations

import sqlite3
import uuid

from app.models.question_types import (
    MULTIPLE_CHOICE,
    OPEN_DISCUSSION,
    SINGLE_CHOICE,
    normalize_question_type,
)
from app.storage import get_question


def _question_owner():
    """The question owner, imported at call time.

    ``question_service`` pulls in model access, which the agent tool layer also
    reaches while it is still initializing; importing it at module level makes
    that a cycle. The names are not aliased anywhere else - this is the same
    module object every other caller imports.
    """

    from app.services.question_service import (
        GeneratedQuestion,
        save_questions_in_connection,
    )

    return GeneratedQuestion, save_questions_in_connection


#: The question types a coach-authored card may create (#518).
#:
#: Closed on purpose. The two choice types have a criterion built from their own
#: declared option set, and an open discussion prompt is explicitly *not* a judged
#: item; every other type would land exactly where the coach's cards used to land -
#: a stored question nothing can decide, i.e. ``pending_judgement`` forever.
COACH_QUESTION_TYPES = (
    SINGLE_CHOICE,
    MULTIPLE_CHOICE,
    OPEN_DISCUSSION,
)

#: The ``generation_path`` recorded on a question a coach wrote for a card.
COACH_QUESTION_GENERATION_PATH = "coach_card_v1"


class CoachQuestionRefused(ValueError):
    """A coach question this owner refused, naming the argument at fault.

    ``field`` is the *card argument* the caller has to change (``referencePoints``,
    ``options``, ...), so the tool layer can report the path the model sent
    (``practiceQuestion.referencePoints``) instead of leaving it to guess which
    part of a nested object was wrong (#762). The message stays the domain's own.
    """

    def __init__(self, message: str, *, field: str) -> None:
        super().__init__(message)
        self.field = field


def create_coach_question_in_connection(
    conn: sqlite3.Connection,
    *,
    question_type: str,
    stem: str,
    learning_unit_id: str | None,
    content_revision_id: str | None = None,
    options: list[dict[str, str]] | None = None,
    correct_keys: list[str] | None = None,
    reference_points: str = "",
    explanation: str = "",
) -> sqlite3.Row:
    """Write one coach-authored question through the batch owner, and read it back.

    This is the *only* new entry point for coach-written question text, and it is
    not a second question write: the row is admitted and frozen by
    :func:`save_questions_in_connection`, in the caller's transaction, exactly
    like every other creation path. Nothing here repeats the admission rules, so
    a stem the learner-visible text contract refuses is refused here too.

    What this function *adds* is the one fact admission cannot know: whether the
    stored question is decidable. A practice question is read back and put to
    :func:`answer_service.is_locally_judgeable_question` - the same predicate the
    review queue and the answer path use - and an undecidable one is a refusal
    rather than a stored prompt that can only ever be ``pending_judgement``.
    An open discussion prompt is the opposite case by declaration: it has no
    criterion by design, so it is written as its own type and never judged.
    """

    GeneratedQuestion, save_questions_in_connection = _question_owner()
    normalized_type = normalize_question_type(question_type)
    if normalized_type not in COACH_QUESTION_TYPES:
        raise CoachQuestionRefused(
            "coach questions must be a closed-option practice question or an "
            "open discussion prompt",
            field="type",
        )
    declared_options = list(options or [])
    declared_keys = list(correct_keys or [])
    reference = reference_points.strip()
    open_discussion = normalized_type == OPEN_DISCUSSION
    if open_discussion:
        if not reference:
            raise CoachQuestionRefused(
                "an open discussion question needs its reference points",
                field="referencePoints",
            )
        answer = reference
    else:
        if len(declared_options) < 2 or not declared_keys:
            raise CoachQuestionRefused(
                "a practice question needs declared options and the correct keys",
                field="options",
            )
        texts = {
            str(option.get("key") or "").strip(): str(option.get("text") or "").strip()
            for option in declared_options
        }
        missing = [key for key in declared_keys if not texts.get(key)]
        if missing:
            raise CoachQuestionRefused(
                "every correct key must name a declared option", field="correctKeys"
            )
        answer = "\n".join(texts[key] for key in declared_keys)

    question = GeneratedQuestion(
        id=f"question-{uuid.uuid4().hex}",
        learning_unit_id=learning_unit_id,
        type=normalized_type,
        stem=stem,
        answer=answer,
        explanation=explanation,
        # A coach-authored question cites no passage: this layer cannot prove the
        # card shows one, so claiming a source would be a false citation (§6.4).
        source_refs=[],
        interaction_mode="text" if open_discussion else normalized_type,
        options=[] if open_discussion else declared_options,
        correct_answers=[] if open_discussion else declared_keys,
        content_revision_id=content_revision_id,
        generation_path=COACH_QUESTION_GENERATION_PATH,
    )
    save_questions_in_connection(conn, [question])
    stored = get_question(conn, question.id)
    if stored is None:  # pragma: no cover - the insert above either worked or raised
        raise ValueError("the coach question was not readable after it was stored")

    if not open_discussion:
        # Lazy import: the answer service reads persisted questions and must not be
        # pulled in while the question service itself is initializing.
        from app.services.answer_service import is_locally_judgeable_question

        if not is_locally_judgeable_question(stored):
            raise CoachQuestionRefused(
                "the coach question has no criterion, so it could never be judged",
                field="options",
            )
    return stored
