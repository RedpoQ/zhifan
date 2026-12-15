"""The closed option-set instrument a bound practice card may present.

A choice question is a *closed* instrument: its declared options are the whole
answer space, and "which of these did the learner pick" is decidable without any
semantic scoring. This module owns that fact and the one criterion built on it,
so every caller (artifact creation, the answer service, the follow-up service)
derives the same option set from the same Question row instead of restating it.

Separating :class:`ChoiceInstrument` from :class:`ChoiceCriterion` is the point
of the module:

* the **instrument** is what may be shown before a submission - the ordered
  options and whether more than one may be selected. It carries no correctness
  information at all, so it is the only shape allowed to leave the server (the
  artifact metadata the frontend renders from);
* the **criterion** adds the correct key set and never leaves the server while
  an attempt is being made; the verdict names what was missing or extra but does
  not quote which options are correct.

What is *not* here: any mapping from a submission's option *index* back to a
question key. An index means "the n-th option this client rendered", which the
server cannot verify; only a selection expressed in the question's own option
keys can be checked against the criterion. That is why the criterion and the
answer-service entry accept keys, never indices.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Final

from app.models.question_types import (
    EVIDENCE_TRACING,
    JUDGMENT,
    MULTIPLE_CHOICE,
    SINGLE_CHOICE,
    normalize_question_type,
)

#: Question types whose persisted options are a closed answer space.
CLOSED_OPTION_TYPES: Final[frozenset[str]] = frozenset(
    {SINGLE_CHOICE, MULTIPLE_CHOICE, JUDGMENT, EVIDENCE_TRACING}
)

#: Types that admit exactly one selected option.
SINGLE_SELECT_TYPES: Final[frozenset[str]] = CLOSED_OPTION_TYPES - {MULTIPLE_CHOICE}

#: The criterion identity recorded on an Attempt that used this contract.
CRITERION_IDENTITY: Final = "closed_option_set_v1"
CRITERION_VERSION: Final = 1

#: Verdict texts. They say what this submission did and never quote the correct
#: options. Missing/extra wording belongs to a multi-select question, where
#: "missed one correct option" is a real shape of a submission. A single-select
#: question (single choice, judgment, evidence tracing) has one correct option,
#: so a wrong selection is only a mismatch - saying "漏选" there would describe a
#: multi-select rule the question never had.
MISSING_ONLY_POINT: Final = "漏选了正确选项中的一部分。"
MISSING_ONLY_REASON: Final = "所选选项未覆盖全部正确选项。"
EXTRA_ONLY_POINT: Final = "所选选项中包含不属于正确选项的内容。"
EXTRA_ONLY_REASON: Final = "所选选项与本题的正确选项集合不一致。"
MISSING_AND_EXTRA_POINT: Final = "漏选了正确选项，并选了不属于正确选项的内容。"
MISSING_AND_EXTRA_REASON: Final = "所选选项与本题的正确选项集合不一致。"
OPTION_MISMATCH_POINT: Final = "选项不匹配。"
OPTION_MISMATCH_REASON: Final = "选项不匹配。"

#: Every sentence this criterion can have stored. A read projection uses this
#: closed set to recognise a historical choice verdict without guessing at prose.
CHOICE_VERDICT_TEXTS: Final[frozenset[str]] = frozenset(
    {
        MISSING_ONLY_POINT,
        MISSING_ONLY_REASON,
        EXTRA_ONLY_POINT,
        EXTRA_ONLY_REASON,
        MISSING_AND_EXTRA_POINT,
        MISSING_AND_EXTRA_REASON,
        OPTION_MISMATCH_POINT,
        OPTION_MISMATCH_REASON,
    }
)


@dataclass(frozen=True, slots=True)
class ChoiceOption:
    """One declared option: its stable key and the text a learner reads."""

    key: str
    text: str


@dataclass(frozen=True, slots=True)
class ChoiceInstrument:
    """The closed option set of one question, without any answer information."""

    interaction_mode: str
    options: tuple[ChoiceOption, ...]

    @property
    def keys(self) -> frozenset[str]:
        return frozenset(option.key for option in self.options)

    @property
    def allows_multiple(self) -> bool:
        return self.interaction_mode == MULTIPLE_CHOICE

    def option_texts(self) -> dict[str, str]:
        return {option.key: option.text for option in self.options}


@dataclass(frozen=True, slots=True)
class ChoiceCriterion:
    """The instrument plus the answer, i.e. everything judging needs."""

    instrument: ChoiceInstrument
    correct_keys: frozenset[str]


@dataclass(frozen=True, slots=True)
class ChoiceVerdict:
    """The deterministic verdict for one selection, plus machine-readable counts."""

    result: str  # correct | wrong
    missing_points: tuple[str, ...]
    error_reason: str
    evaluation: dict[str, Any]


def _json(value: object, fallback: Any) -> Any:
    if not value:
        return fallback
    try:
        return json.loads(str(value))
    except (json.JSONDecodeError, TypeError):
        return fallback


def _string_list(value: object) -> list[str]:
    parsed = _json(value, [])
    if not isinstance(parsed, list):
        return []
    return [str(item).strip() for item in parsed if str(item).strip()]


def _declared_options(question_row: object) -> list[ChoiceOption] | None:
    """Parse ``options_json`` into unique, non-empty (key, text) pairs.

    Any malformed shape returns ``None``: a half-readable option list cannot
    define a closed answer space, and guessing the missing half would invent a
    criterion the persisted question does not have.
    """

    options = _option_pairs(question_row)
    if options is None:
        return None
    keys = [option.key for option in options]
    texts = [option.text for option in options]
    if len(set(keys)) != len(keys) or len(set(texts)) != len(texts):
        # Duplicate keys or texts make "which option did this key text name"
        # ambiguous, so no criterion can be built from them.
        return None
    return options


def _option_pairs(question_row: object) -> list[ChoiceOption] | None:
    """``options_json`` as non-empty (key, text) pairs, uniqueness aside.

    ``None`` means the row does not state a readable option list at all: no
    options, an unparsable value, or an entry missing its key or text.
    """

    parsed = _json(question_row["options_json"], [])
    if not isinstance(parsed, list):
        return None
    options: list[ChoiceOption] = []
    for raw in parsed:
        if not isinstance(raw, dict):
            return None
        key = str(raw.get("key") or "").strip()
        text = str(raw.get("text") or "").strip()
        if not key or not text:
            return None
        options.append(ChoiceOption(key=key, text=text))
    return options


def declares_option_set(question_row: object) -> bool:
    """Whether the row states an option list, readable as a criterion or not.

    This separates two rows that both yield no criterion (#537):

    * a row that *declares* options and whose list no criterion can be built from
      - duplicate keys or texts, or a correct-key set that contradicts the
      options. It claims a closed answer space and fails to state one, so an
      answer to it deserves a named abstention;
    * a row that declares no options at all - the legacy open row, whose
      ``options_json`` is ``[]``. It never claimed a closed answer space, and
      saying nothing is the honest answer for it.
    """

    options = _option_pairs(question_row)
    return options is not None and len(options) >= 2


def choice_instrument(question_row: object) -> ChoiceInstrument | None:
    """The closed option set of a persisted question, or ``None``.

    ``None`` means "this question is not a closed-option instrument" (a text
    question, a recall task, or a malformed legacy row). Callers must treat it
    as "cannot judge by selection", never as "no options were declared".
    """

    question_type = normalize_question_type(str(question_row["type"] or ""))
    if question_type not in CLOSED_OPTION_TYPES:
        return None
    options = _declared_options(question_row)
    if options is None or len(options) < 2:
        return None
    instrument = ChoiceInstrument(interaction_mode=question_type, options=tuple(options))
    if not _correct_keys(question_row) <= instrument.keys:
        return None
    return instrument


def _correct_keys(question_row: object) -> frozenset[str]:
    return frozenset(_string_list(question_row["correct_answers_json"]))


def choice_criterion(question_row: object) -> ChoiceCriterion | None:
    """The instrument plus its correct key set, or ``None`` when unusable.

    Shape rules mirror what question generation already enforces, so a question
    that could not be generated cannot be judged here either:

    * every correct key must be a declared option key;
    * at least one option is correct;
    * a single-select question has exactly one correct option;
    * a multi-select question is not "every option is correct" (such a question
      cannot distinguish a selection made from understanding from one made by
      ticking everything).
    """

    instrument = choice_instrument(question_row)
    if instrument is None:
        return None
    correct = _correct_keys(question_row)
    if not correct:
        return None
    if instrument.interaction_mode in SINGLE_SELECT_TYPES:
        if len(correct) != 1:
            return None
    else:
        if len(correct) >= len(instrument.options):
            return None
    return ChoiceCriterion(instrument=instrument, correct_keys=correct)


def normalize_option_text(text: object) -> str:
    """The only normalization a typed answer gets before option comparison."""

    return " ".join(str(text).split())


def _option_keys_by_text(instrument: ChoiceInstrument) -> dict[str, str | None]:
    """Normalized option text -> its key, or ``None`` when several options claim it.

    Two declared options can differ only in whitespace the comparison normalizes
    away (``答案 正确`` vs ``答案  正确``). Such a text names no single option, so it
    is recorded as unresolvable here instead of letting "whichever option is
    declared last" decide - which would make the same typed answer correct or
    wrong depending on declaration order.
    """

    by_text: dict[str, str | None] = {}
    for option in instrument.options:
        normalized = normalize_option_text(option.text)
        by_text[normalized] = None if normalized in by_text else option.key
    return by_text


def resolve_option_text(criterion: ChoiceCriterion, typed: object) -> frozenset[str] | None:
    """Resolve a typed answer to declared option keys, or ``None`` when it names none.

    A closed option set is the whole answer space of a choice question, so the one
    typed answer it can settle is the text of its own declared options. This is a
    lookup, never a similarity score: an answer that is not exactly one of the
    declared texts resolves to nothing and the caller abstains, so free text can
    never be rounded up into a correct option. A multi-select answer names one
    option per line, the same shape :func:`judge_choice_selection` callers use for
    the stored answer text.

    ``None`` covers "names no option", "names only part of a line's option" - a
    half match is not a selection the learner made - and "names a text that more
    than one declared option reduces to", which no lookup can resolve honestly.
    """

    by_text = _option_keys_by_text(criterion.instrument)
    resolved: set[str] = set()
    for line in str(typed).splitlines():
        normalized = normalize_option_text(line)
        if not normalized:
            continue
        key = by_text.get(normalized)
        if key is None:
            return None
        resolved.add(key)
    return frozenset(resolved) or None


def judge_choice_selection(
    criterion: ChoiceCriterion, selected_keys: object
) -> ChoiceVerdict:
    """Judge one key selection against a closed option set.

    The selection must already be a subset of the declared keys - resolving an
    index to a key is the caller's job and is only sound when the caller rendered
    the instrument itself. A selection that is not a subset is a caller defect,
    not a learner verdict, so it raises ``ValueError`` instead of being judged
    "wrong".
    """

    selected = frozenset(str(key).strip() for key in selected_keys if str(key).strip())
    if not selected:
        raise ValueError("choice selection must name at least one option key")
    if not selected <= criterion.instrument.keys:
        raise ValueError("choice selection names an option this question does not declare")

    correct = criterion.correct_keys
    missing = correct - selected
    extra = selected - correct
    evaluation: dict[str, Any] = {
        "interactionMode": criterion.instrument.interaction_mode,
        "criterion": CRITERION_IDENTITY,
        "criterionVersion": CRITERION_VERSION,
        "selectedCount": len(selected),
        "matchedCount": len(selected & correct),
        "missingCount": len(missing),
        "extraCount": len(extra),
        # Ratio of the correct set this submission matched; 0.0 when nothing
        # matched. It is a count, not a partial-credit verdict.
        "matchRatio": len(selected & correct) / len(correct),
    }
    if not missing and not extra:
        return ChoiceVerdict(result="correct", missing_points=(), error_reason="", evaluation=evaluation)
    if not criterion.instrument.allows_multiple:
        point, reason = OPTION_MISMATCH_POINT, OPTION_MISMATCH_REASON
    elif missing and extra:
        point, reason = MISSING_AND_EXTRA_POINT, MISSING_AND_EXTRA_REASON
    elif missing:
        point, reason = MISSING_ONLY_POINT, MISSING_ONLY_REASON
    else:
        point, reason = EXTRA_ONLY_POINT, EXTRA_ONLY_REASON
    return ChoiceVerdict(
        result="wrong",
        missing_points=(point,),
        error_reason=reason,
        evaluation=evaluation,
    )


def _question_interaction_mode(question_row: object | None) -> str | None:
    if question_row is None:
        return None
    try:
        raw = question_row["type"]  # type: ignore[index]
    except (KeyError, IndexError, TypeError):
        return None
    mode = normalize_question_type(str(raw or ""))
    return mode or None


def display_verdict_texts(
    question_row: object | None,
    *,
    missing_points: object = (),
    error_reason: object = "",
) -> tuple[tuple[str, ...], str]:
    """Read-time wording a coach may see for a stored verdict, never written back.

    Historical single-choice and judgment rows stored the multi-select sentence
    ("漏选了..."), so quoting the Attempt or WeaknessItem verbatim would tell the
    coach a rule the question never had. Those stored rows stay frozen; only this
    view is corrected. A multi-select record keeps its own missing/extra wording.
    When the question row is gone or unreadable and the stored text is one of the
    criterion's own sentences, the evidence cannot settle the mode, so the only
    claim left is ``OPTION_MISMATCH_POINT``/``OPTION_MISMATCH_REASON``.
    """

    if isinstance(missing_points, str):
        points = [missing_points.strip()] if missing_points.strip() else []
    else:
        points = []
        for item in missing_points or ():
            if item is None:
                continue
            text = str(item).strip()
            if text:
                points.append(text)
    reason = str(error_reason or "").strip()
    if not points and not reason:
        return (), ""
    mode = _question_interaction_mode(question_row)
    if mode is not None and mode not in CLOSED_OPTION_TYPES:
        return tuple(points), reason
    if not any(text in CHOICE_VERDICT_TEXTS for text in (*points, reason)):
        return tuple(points), reason
    if mode == MULTIPLE_CHOICE:
        return tuple(points), reason
    return ((OPTION_MISMATCH_POINT,) if points else ()), (
        OPTION_MISMATCH_REASON if reason else ""
    )


#: Said when a typed answer to a closed-choice question names no declared option.
#: It is an abstention with a reason, never a wrong answer.
CLOSED_CHOICE_TEXT_NOT_AN_OPTION = (
    "本题的答案是一个选项，作答需要与某个选项的完整文字一致；"
    "这次作答没有对上任何选项，因此不判定、不进入复习。"
)


def judge_typed_option_text(criterion: ChoiceCriterion, typed: object) -> ChoiceVerdict | None:
    """The verdict for a typed answer that names declared options, or ``None`` to abstain.

    A closed option set leaves a typed answer one thing to settle: which of its own
    declared options the text names. ``None`` means the text names none, and the
    caller must abstain with :data:`CLOSED_CHOICE_TEXT_NOT_AN_OPTION` rather than
    score it. Nothing here is a similarity measure, so no answer is rounded up.
    """

    keys = resolve_option_text(criterion, typed)
    if keys is None:
        return None
    return judge_choice_selection(criterion, keys)


def instrument_metadata(instrument: ChoiceInstrument) -> dict[str, Any]:
    """The wire/storage shape of an instrument: options only, never the answer."""

    return {
        "interactionMode": instrument.interaction_mode,
        "options": [{"key": option.key, "text": option.text} for option in instrument.options],
    }


def instrument_from_metadata(raw: object) -> ChoiceInstrument | None:
    """Rebuild an instrument from stored metadata, or ``None`` if it is not one.

    Unknown fields are ignored rather than trusted: the metadata is a projection
    of the question row, so anything it does not declare cannot participate.
    """

    if not isinstance(raw, dict):
        return None
    interaction_mode = normalize_question_type(str(raw.get("interactionMode") or ""))
    if interaction_mode not in CLOSED_OPTION_TYPES:
        return None
    parsed = raw.get("options")
    if not isinstance(parsed, list):
        return None
    options: list[ChoiceOption] = []
    for item in parsed:
        if not isinstance(item, dict):
            return None
        key = str(item.get("key") or "").strip()
        text = str(item.get("text") or "").strip()
        if not key or not text:
            return None
        options.append(ChoiceOption(key=key, text=text))
    if len(options) < 2:
        return None
    keys = [option.key for option in options]
    texts = [option.text for option in options]
    if len(set(keys)) != len(keys) or len(set(texts)) != len(texts):
        return None
    return ChoiceInstrument(interaction_mode=interaction_mode, options=tuple(options))
