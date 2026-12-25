"""Which questions a typed answer is judged from a closed option set, and the refusal.

A closed-choice question's whole answer space *is* its stored option set, so the
one thing a typed answer to it can settle is which declared option it names
(#523). Two facts decide whether that applies, and neither is a judging step:

* **which rows** it covers - the two choice types, but never a self-checked task,
  whose completion only the learner can judge. A judgment row keeps its visible
  binary criterion, and an evidence-tracing or recall row keeps asking for the
  learner's own text: for those, naming a hidden option text is not the
  interaction being asked for;
* **the name of the refusal** when such a row states no closed option set at all
  (its stored options repeat a key or a label, or do not parse). The
  key-selection path refuses with the same name, so one condition keeps one name
  (#537) instead of the typed path inventing a second one or saying nothing.

The verdict itself stays with the closed-option owner
(:mod:`app.models.choice_criterion`); this module only decides whether that owner
has anything to say. It lives in its own module for the reason
:mod:`app.services.frozen_retrieval` does: the answer service sits at its G11
line budget, and "does this question have a closed option set" is a contract
question, not part of answering.
"""

from __future__ import annotations

from typing import Any, Final

from app.models.choice_criterion import (
    ChoiceCriterion,
    choice_criterion,
    declares_option_set,
)
from app.models.question_types import MULTIPLE_CHOICE, SINGLE_CHOICE, normalize_question_type
from app.storage.history import is_self_checked_task

#: Question types whose answer space *is* the stored option set. A typed answer
#: to one of them can only settle which declared option it names, so it is judged
#: by the closed-option owner and never by text similarity (#523).
CLOSED_CHOICE_TEXT_TYPES: Final[frozenset[str]] = frozenset(
    {SINGLE_CHOICE, MULTIPLE_CHOICE}
)

#: Why a closed-choice row states no answer space a typed answer could name: its
#: stored options repeat a key or a label, or are otherwise not a readable option
#: set. The key-selection path already refuses with this name, so the typed-answer
#: abstention reuses it rather than inventing a second one (#537).
NO_CLOSED_OPTION_SET: Final = "question_has_no_closed_option_set"


def is_closed_choice_text_question(question_row: Any) -> bool:
    """Whether a typed answer to this row is answered from its closed option set."""

    if is_self_checked_task(question_row):
        return False
    question_type = normalize_question_type(str(question_row["type"] or ""))
    return question_type in CLOSED_CHOICE_TEXT_TYPES


def closed_choice_text_criterion(question_row: Any) -> ChoiceCriterion | None:
    """The closed option criterion a typed answer may name, or ``None``.

    ``None`` therefore means one of two things, and the caller tells them apart
    with :func:`is_closed_choice_text_question` and
    :func:`declares_option_set`: "this is not a closed-choice question", or "it is
    one, and its stored options declare no closed answer space" (the case
    :data:`NO_CLOSED_OPTION_SET` names).
    """

    if not is_closed_choice_text_question(question_row):
        return None
    return choice_criterion(question_row)


def abstains_by_name(question_row: Any) -> bool:
    """Whether a closed-choice row claims an answer space it cannot state.

    Only a row that *declares* options gets the named abstention. A legacy open
    row (``options_json`` is ``[]``) never claimed a closed answer space, so it
    keeps the silent ``unknown`` that #524's legacy contract pins: telling it apart
    from a row whose options repeat a label is the whole point of this predicate.
    """

    return is_closed_choice_text_question(question_row) and declares_option_set(
        question_row
    )
