"""Stable submission identity and hint evidence shared by answer and release."""
from __future__ import annotations

import hashlib
import json
from typing import Any

#: How a *hint dependency* weakness reads in the weakness list.
#:
#: A hint was used before the answer, so the point could not be recalled
#: independently. That is a fact about the submission, and these strings say
#: exactly that - never "answered wrong". The Attempt keeps whatever the
#: criterion actually produced (correct / partial / wrong / unknown), and the
#: review status of the weakness is ``pending`` so it is queued as something to
#: look at again.
HINT_DEPENDENCY_MISSING_POINT = "作答前依赖提示，未独立回忆该要点。"
HINT_DEPENDENCY_ERROR_REASON = "本次作答前查看了提示（hint_used）。"

#: The closed set of weakness evidence classes (``weakness_items.evidence_type``,
#: migration 0019). The column states the class once at write time; ``NULL`` (a
#: row written before the column existed) is classified by the historical
#: sentence rule in :func:`_evidence_of` instead of being guessed at write time.
EVIDENCE_FAILED_CRITERION = "failed_criterion"
EVIDENCE_HINT_DEPENDENCY = "hint_dependency"


class AnswerIdempotencyConflict(ValueError):
    """One idempotency key was reused for a different submission."""


def submission_fingerprint(
    answer: str,
    answer_payload: dict[str, Any],
    action: str = "answer",
    hint_used: bool = False,
    review_context: dict[str, Any] | None = None,
) -> str:
    """Canonical fingerprint of one answer submission.

    Only the three client-supplied fields that decide what the Attempt means
    participate: the answer text, the structured payload, and the action
    (omitted when it is the default ``answer``). ``question_id`` is not included
    because it is already the first half of the idempotency key's scope, and
    server-derived values (timestamp, attempt id, question revision) are not
    included because an identical retry recomputes them differently. Keys are
    sorted and separators are fixed so the same request always hashes the same;
    the review-validation path shares this function so both answer paths agree on
    what "the same submission" means.
    """
    canonical = json.dumps(
        {
            "answer": answer.strip(),
            "answerPayload": answer_payload,
            **({"action": action} if action != "answer" else {}),
            # Omitted when False so every fingerprint committed before hint
            # evidence existed stays byte-identical on replay; a submission that
            # used a hint is a different submission, not a retry.
            **({"hintUsed": True} if hint_used else {}),
            # A due-card submission is scoped to the exact queue snapshot it
            # was built from. Older callers omit this entirely, so their
            # committed fingerprints stay byte-identical. Changing the card or
            # its expected due_at on retry is a different logical submission.
            **({"reviewContext": review_context} if review_context is not None else {}),
        },
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()
