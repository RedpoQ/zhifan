"""The explicit learning context one Agent run may carry.

What this module owns:

* **which** learning context a run has, and how it is resolved. The client sends
  stable ids only (goal id, document id, learning unit id). It never sends text:
  the material is read here, through the bounded segment reader
  (``app.services.document_query_service.read_unit``, which owns segmentation
  over ``app.services.document_reading.read_learning_unit``) and the owner of
  goals (``app.services.goal_intent_service``), so a client cannot inject a
  "material" the user did not select.
* **the preview/send binding**. The preview a user sees and the text a run sends
  must be the same bytes. Every context therefore carries a stamp
  (``goalIntentVersionNo``, ``contentRevisionId``, ``materialFingerprint`` =
  SHA-256 of the excerpt); sending a context whose stamp no longer matches what
  is on disk is refused with ``STALE_CONTEXT`` and an explicit "look again"
  message instead of silently sending newer content.
* **one exception, and only one**: a thread-bound selection (``studyThreadId``)
  names a thread whose own content is server-managed - the thread owner
  auto-saves the artifact note and advances the thread revision on every
  recorded checkpoint. A stamp whose ``threadRevision``/``noteRevision`` moved
  *forward* is therefore adopted (the run sends the newest note) instead of
  being refused; a backwards, non-integer or identity-changing stamp is still
  ``STALE_CONTEXT``/``REVISION_CONFLICT``. See :func:`require_same_context`.
* **how much** is sent. The excerpt bound is a stated character budget, not an
  invented token window: this adapter has no measured context limit for the
  routed model. The material carries one bounded segment plus the outline and
  unread range that name what was not sent; the study-thread artifact note keeps
  its head **and** its tail (a draft's conclusion lives at its end) and names the
  omitted character count in the middle. ``truncated`` says so, and the prompt
  repeats it.
* **the study thread** (Study Thread V1). When a run selects ``studyThreadId``
  the thread owner's bundle is read **once**, read-only, through
  ``app.services.agent.study_thread_source``; the projection carries the
  thread's own task fields, the currently bound artifact note (one revision),
  the most recent saved answer (``latestSubmission``, #355 - its own module owns
  the acceptance rule and the budget) and the most recent bounded
  learning-history entries. The thread's binding is also the run's
  scope: a stamped selection that names a different document, unit or note is
  refused *before* any write, and a changed note revision, checkpoint set or
  thread revision is ``STALE_CONTEXT``.

Not owned here: no library traversal, no file paths, no "recent documents", no
cross-conversation context, and no thread write of any kind (the thread command
service owns checkpoints, revisions and the conversation binding). A run with no
ids has no learning context, which is a supported state (learning without a goal
or material).
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

from app.services import (
    document_query_service,
    document_reading as document_reading,
    goal_intent_service,
    note_service,
    review_session_service,
    study_thread_coach_review,
)
from app.services.agent import prompt as prompt_builder
from app.services.agent import study_thread_source


from app.services.agent.learning_state_projection import (
    DUE_NOT_PROVIDED_REASON as DUE_NOT_PROVIDED_REASON,
)
from app.services.agent.learning_state_projection import (
    MAX_SNAPSHOT_GOAL_CHARS as MAX_SNAPSHOT_GOAL_CHARS,
)
from app.services.agent.learning_state_projection import (
    MAX_SNAPSHOT_ITEMS as MAX_SNAPSHOT_ITEMS,
)
from app.services.agent.learning_state_projection import (
    MAX_SNAPSHOT_JUDGMENT_CHARS as MAX_SNAPSHOT_JUDGMENT_CHARS,
)
from app.services.agent.learning_state_projection import (
    MAX_SNAPSHOT_NOTES_CHARS as MAX_SNAPSHOT_NOTES_CHARS,
)
from app.services.agent.learning_state_projection import (
    MAX_SNAPSHOT_REVIEW_CHARS as MAX_SNAPSHOT_REVIEW_CHARS,
)
from app.services.agent.learning_state_projection import (
    MAX_SNAPSHOT_WEAKNESS_CHARS as MAX_SNAPSHOT_WEAKNESS_CHARS,
)
from app.services.agent.learning_state_projection import (
    NOT_PROVIDED as NOT_PROVIDED,
)
from app.services.agent.learning_state_projection import (
    SNAPSHOT_READ_WINDOW as SNAPSHOT_READ_WINDOW,
)
from app.services.agent.learning_state_projection import (
    WEAKNESS_SOURCE as WEAKNESS_SOURCE,
)
from app.services.agent.learning_state_projection import (
    bounded_mapping as bounded_mapping,
)
from app.services.agent.learning_state_projection import (
    bounded_records as bounded_records,
)
from app.services.agent.learning_state_projection import (
    resolve_learning_state as _resolve_learning_state,
)
from app.services.agent.global_learning_state import (
    resolve_global_learning_state as _resolve_global_learning_state,
)
from app.services.agent.learning_state_projection import (
    unit_weaknesses as unit_weaknesses,
)
from app.services.agent.thread_submission import (
    ThreadSubmission,
    project_thread_submission,
)

_bounded_mapping = bounded_mapping
_bounded_records = bounded_records
_read_unit_weaknesses = unit_weaknesses
from app.services.agent.run_service import AgentError
from app.services.study_thread_common import StudyThreadError

if TYPE_CHECKING:  # pragma: no cover - typing only; the import is local at runtime
    from app.services.agent.recall_projection import RecallProjection

#: Honest character budget for the material excerpt. Not derived from any
#: provider's context window: the routed model's limit is not known to this
#: adapter, so the product states its own bound and tells the user it truncated.
MAX_MATERIAL_CHARS = 1_200
MAX_GOAL_DESCRIPTION_CHARS = 800
#: Study thread budgets. The artifact body is one Markdown note: 2 400 characters is
#: enough to critique a spoken-report draft and small enough to keep the prompt
#: honest; the checkpoint window is a count, not a time window, because the
#: thread owner orders entries already. Over the note budget the excerpt keeps the
#: first 800 and the last 1 600 characters - a draft's conclusion lives at its end,
#: so cutting only the tail would lose the argument - and states the exact number
#: of characters the model cannot see.
MAX_THREAD_PROBLEM_CHARS = 600
MAX_THREAD_NOTE_CHARS = 2_400
THREAD_NOTE_HEAD_CHARS = 800
THREAD_NOTE_TAIL_CHARS = 1_600
MAX_THREAD_QUOTE_CHARS = 240
MAX_THREAD_CHECKPOINTS = 4
#: Long-term-memory recall budgets (``docs/architecture/LONGTERM_MEMORY_CONTRACT.md``
#: §4.2). Deliberately their own constants: recall spans several owners where the
#: checkpoint window is one thread, so reusing `MAX_THREAD_CHECKPOINTS` would give
#: one number two meanings. The per-candidate summary reuses the quote bound for
#: the same reason it exists: it is text quoted into the prompt.
MAX_RECALL_ITEMS = 3
MAX_RECALL_CHARS = 600
#: The thread's binding may be absent or unusable; the states are the owner's
#: vocabulary (bundle ``artifactNoteState`` / ``sourceState``) plus ``none``.
THREAD_NOTE_STATES = frozenset({"ready", "missing", "deleted"})
THREAD_SOURCE_STATES = frozenset({"none", "ready", "missing", "unlocatable"})
#: Reading statuses whose text may be sent. ``PAGE_SCOPE`` is page/slide level.
MATERIAL_STATUSES = frozenset({"RESOLVED", "PAGE_SCOPE"})
MATERIAL_TRUNCATION_MARK = "…（节选到此为止）"
GOAL_DESCRIPTION_TRUNCATION_MARK = "…（目标说明已截断）"
#: The middle of a truncated artifact note: ``{omitted}`` is the exact character
#: count the model cannot see, so "there is more" is never a vague claim.
THREAD_NOTE_TRUNCATION_MARK = "\n\n…（此处省略 {omitted} 字，作品开头与结尾已保留）…\n\n"
THREAD_QUOTE_TRUNCATION_MARK = "…（已截断）"
THREAD_PROBLEM_TRUNCATION_MARK = "…（题目已截断）"


class ContextUnavailable(AgentError):
    """The selected context cannot be resolved (missing, unreadable or stale)."""

    code = "STALE_CONTEXT"


class ContextScopeMismatch(AgentError):
    """The stamped selection is not the selected thread's binding (409).

    Not staleness: looking again cannot fix it. The caller sent ids that belong
    to a different thread (or to none), so the honest answer is a conflict that
    names the mismatch and lets the client refetch the thread it is on. It is
    raised during resolution, i.e. **before** a conversation, run or message is
    written.
    """

    code = "REVISION_CONFLICT"


class InvalidSubmissionSelection(AgentError):
    code = "VALIDATION_FAILED"


class ContextNotFound(AgentError):
    code = "RESOURCE_NOT_FOUND"


class ContextSourceUnavailable(AgentError):
    """A domain reader behind the snapshot failed (503, never a bare 500)."""

    code = "SOURCE_UNAVAILABLE"


@dataclass(frozen=True, slots=True)
class GoalContext:
    """The goal a run was explicitly given, frozen at its intent version."""

    id: str
    name: str
    intent_version_no: int
    goal_kind: str | None = None
    short_name: str | None = None
    deadline: str | None = None
    lifecycle_status: str | None = None
    description: str | None = None
    description_truncated: bool = False

    def to_wire(self) -> dict[str, object]:
        return {
            "id": self.id,
            "name": self.name,
            "intentVersionNo": self.intent_version_no,
            "goalKind": self.goal_kind,
            "shortName": self.short_name,
            "deadline": self.deadline,
            "lifecycleStatus": self.lifecycle_status,
            "description": self.description,
            "descriptionTruncated": self.description_truncated,
        }


@dataclass(frozen=True, slots=True)
class MaterialOutlineSegment:
    """One segment declaration in a material outline."""

    index: int
    section: str | None
    sections: tuple[str, ...]
    char_count: int
    char_start: int
    char_end: int

    def to_wire(self) -> dict[str, object]:
        return {
            "index": self.index,
            "section": self.section,
            "sections": list(self.sections),
            "charCount": self.char_count,
            "charStart": self.char_start,
            "charEnd": self.char_end,
        }

    @classmethod
    def from_wire(cls, value: Mapping[str, object]) -> MaterialOutlineSegment:
        raw_sections = value.get("sections")
        sections = (
            tuple(str(item) for item in raw_sections if isinstance(item, str))
            if isinstance(raw_sections, (list, tuple))
            else ()
        )
        section = value.get("section")
        return cls(
            index=int(value["index"]),
            section=section if isinstance(section, str) else None,
            sections=sections,
            char_count=int(value["charCount"]),
            char_start=int(value["charStart"]),
            char_end=int(value["charEnd"]),
        )


@dataclass(frozen=True, slots=True)
class MaterialContext:
    """One explicitly selected learning unit, frozen at its content revision."""

    document_id: str
    learning_unit_id: str
    content_revision_id: str | None
    document_title: str
    unit_title: str
    excerpt: str
    char_count: int
    truncated: bool
    unit_status: str
    fingerprint: str = ""
    limitations: tuple[str, ...] = ()
    segment_index: int = 1
    segment_count: int = 1
    segment_char_start: int = 0
    segment_char_end: int = 0
    total_chars: int = 0
    next_segment: int | None = None
    outline: tuple[MaterialOutlineSegment, ...] = ()

    def to_wire(self) -> dict[str, object]:
        return {
            "documentId": self.document_id,
            "learningUnitId": self.learning_unit_id,
            "contentRevisionId": self.content_revision_id,
            "documentTitle": self.document_title,
            "unitTitle": self.unit_title,
            "excerpt": self.excerpt,
            "charCount": self.char_count,
            "truncated": self.truncated,
            "unitStatus": self.unit_status,
            "fingerprint": self.fingerprint,
            "limitChars": MAX_MATERIAL_CHARS,
            "limitations": list(self.limitations),
            "segmentIndex": self.segment_index,
            "segmentCount": self.segment_count,
            "segmentCharStart": self.segment_char_start,
            "segmentCharEnd": self.segment_char_end,
            "totalChars": self.total_chars,
            "nextSegment": self.next_segment,
            "outline": [entry.to_wire() for entry in self.outline],
        }

    def reading_fingerprint(self) -> str:
        return fingerprint(
            json.dumps(
                self.to_wire(),
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            )
        )


@dataclass(frozen=True, slots=True)
class ThreadNote:
    """The artifact note the thread is currently bound to, at one revision.

    ``state`` is the thread owner's ``artifactNoteState`` reconciled with the
    note owner's own read: ``ready`` carries the bounded excerpt, ``missing`` and
    ``deleted`` carry the pointer only (the learning history is still readable,
    exactly what the recovery path needs).
    """

    note_id: str
    state: str
    revision: int | None
    title: str | None
    excerpt: str | None
    truncated: bool
    fingerprint: str | None
    #: How the note budget was applied: the kept head and tail windows and the exact
    #: number of characters in between that the model does not receive. An
    #: untruncated note is entirely "head" (``tail_chars == omitted_chars == 0``),
    #: so "omitted 0" is a real "nothing was cut".
    head_chars: int = 0
    tail_chars: int = 0
    omitted_chars: int = 0

    def to_wire(self) -> dict[str, object]:
        return {
            "noteId": self.note_id,
            "state": self.state,
            "revision": self.revision,
            "title": self.title,
            "excerpt": self.excerpt,
            "truncated": self.truncated,
            "fingerprint": self.fingerprint,
            "limitChars": MAX_THREAD_NOTE_CHARS,
            "headChars": self.head_chars,
            "tailChars": self.tail_chars,
            "omittedChars": self.omitted_chars,
        }


@dataclass(frozen=True, slots=True)
class ThreadCheckpoint:
    """One user-confirmed learning经过 entry, as it will be sent.

    A record, never a mastery judgement: the prompt repeats that these are the
    user's own words. Quotes are bounded here so the preview shows exactly the
    characters the model receives.
    """

    id: str
    sequence: int | None
    entry_kind: str
    learner_quote: str
    evidence_quote: str | None
    checkpoint_summary: str | None
    next_action: str | None
    source: dict[str, object] | None
    created_at: str | None

    def to_wire(self) -> dict[str, object]:
        return {
            "id": self.id,
            "sequence": self.sequence,
            "entryKind": self.entry_kind,
            "learnerQuote": self.learner_quote,
            "evidenceQuote": self.evidence_quote,
            "checkpointSummary": self.checkpoint_summary,
            "nextAction": self.next_action,
            "source": None if self.source is None else dict(self.source),
            "createdAt": self.created_at,
        }


@dataclass(frozen=True, slots=True)
class ThreadContext:
    """The study thread a run continues: task, bound artifact, recent history, scope.

    Everything here is projected from the thread owner's read-only bundle; no
    field is decided by this module. ``source_state``/``note_state`` are carried
    verbatim so a missing or deleted object is visible as such instead of looking
    like "nothing was recorded".

    ``active_challenge`` and ``due_review`` are the two facts #743 needed, both
    read from that same bundle: the thread owner's pre-answer challenge card
    (already answer-free) and its ``due_review_for_thread`` answer (count, items
    in the owner's order, next due). ``None`` means the bundle carried none -
    "this thread has no open challenge" or "no due answer" - and neither is ever
    turned into an empty or zero count here. Both stay off the wire: the
    learning-state snapshot's ``observed.activeChallenge`` and
    ``observed.review.due`` are their sent form, so a preview and a run print one
    shape.
    """

    id: str
    revision: int
    updated_at: str | None
    conversation_id: str | None
    title: str | None
    problem_statement: str | None
    checkpoint_summary: str | None
    next_action: str | None
    source_state: str
    source: dict[str, object] | None
    note_id: str | None
    note_state: str
    note: ThreadNote | None
    checkpoints: tuple[ThreadCheckpoint, ...]
    omitted_checkpoints: int
    objective_version_id: str | None = None
    #: The thread's most recent saved answer, projected from the bundle's
    #: ``latestSubmission`` (#355). ``None`` is "this thread has no saved answer";
    #: a row that cannot be sent safely is carried as ``unavailable`` instead, so
    #: the two never look alike. Omitted for a coach review, which sends its own
    #: precise submission block (``include_thread_submission=False``).
    submission: ThreadSubmission | None = None
    referenced_submission: dict[str, object] | None = None
    accepted_explanation: str | None = None
    active_challenge: Mapping[str, object] | None = None
    due_review: Mapping[str, object] | None = None

    def to_wire(self) -> dict[str, object]:
        wire: dict[str, object] = {
            "id": self.id,
            "revision": self.revision,
            "updatedAt": self.updated_at,
            "conversationId": self.conversation_id,
            "objectiveVersionId": self.objective_version_id,
            "title": self.title,
            "problemStatement": self.problem_statement,
            "checkpointSummary": self.checkpoint_summary,
            "nextAction": self.next_action,
            "sourceState": self.source_state,
            "source": None if self.source is None else dict(self.source),
            "noteId": self.note_id,
            "noteState": self.note_state,
            "note": None if self.note is None else self.note.to_wire(),
            "submission": (
                None if self.submission is None else self.submission.to_wire()
            ),
            "checkpoints": [entry.to_wire() for entry in self.checkpoints],
            "omittedCheckpoints": self.omitted_checkpoints,
            "checkpointLimit": MAX_THREAD_CHECKPOINTS,
        }
        if self.accepted_explanation:
            wire["acceptedExplanation"] = self.accepted_explanation
        if self.referenced_submission is not None:
            wire["referencedSubmission"] = self.referenced_submission
        return wire


@dataclass(frozen=True, slots=True)
class LearningContext:
    """What one run may send about the user's goal, material and learning state."""

    goal: GoalContext | None = None
    material: MaterialContext | None = None
    thread: ThreadContext | None = None
    learning_state: dict[str, object] | None = None
    snapshot_at: str | None = None
    #: The long-term-memory recall projection (LONGTERM_MEMORY_CONTRACT §4).
    #: ``None`` only for a context that was never resolved (a hand-built literal
    #: in a test); every resolved context carries a projection, including the
    #: ``none``/``unavailable`` states - "no candidates" must not be confused
    #: with "recall never ran". It is part of the model view, so the preview
    #: fingerprint covers the exact recall text.
    recall: RecallProjection | None = None

    def __bool__(self) -> bool:
        return self.goal is not None or self.material is not None or self.thread is not None

    def to_wire(self) -> dict[str, object]:
        return {
            "goal": None if self.goal is None else self.goal.to_wire(),
            "material": None if self.material is None else self.material.to_wire(),
            "thread": None if self.thread is None else self.thread.to_wire(),
            "learningState": self.learning_state,
            "recall": None if self.recall is None else self.recall.to_wire(),
            "stamp": {**self.stamp(), "snapshotAt": self.snapshot_at},
        }

    def stamp(self) -> dict[str, object]:
        """The identity a client must echo back for the send to be accepted.

        ``contextFingerprint`` is the authoritative field: it is the SHA-256 of the
        complete context text **as sent**, including the goal, material and
        bounded learning-state snapshot. The individual ids and versions are
        carried next to it for an actionable error ("which field went stale").
        """

        stamp: dict[str, object] = {
            "goalId": None if self.goal is None else self.goal.id,
            "goalIntentVersionNo": (
                None if self.goal is None else self.goal.intent_version_no
            ),
            "documentId": None if self.material is None else self.material.document_id,
            "learningUnitId": (
                None if self.material is None else self.material.learning_unit_id
            ),
            "contentRevisionId": (
                None if self.material is None else self.material.content_revision_id
            ),
            "materialFingerprint": (
                None if self.material is None else self.material.fingerprint
            ),
            "materialSegmentIndex": (
                None if self.material is None else self.material.segment_index
            ),
            "materialSegmentCount": (
                None if self.material is None else self.material.segment_count
            ),
            "materialReadingFingerprint": (
                None if self.material is None else self.material.reading_fingerprint()
            ),
            # The study thread's own identity: which thread the run continues,
            # which revision of it was previewed, and which artifact revision the
            # bounded excerpt came from. ``noteFingerprint`` is the digest of the
            # excerpt **as sent**, so "the note was retitled" or "a checkpoint was
            # appended" cannot sneak past a preview that showed something else.
            "studyThreadId": None if self.thread is None else self.thread.id,
            "threadRevision": None if self.thread is None else self.thread.revision,
            "objectiveVersionId": (
                None if self.thread is None else self.thread.objective_version_id
            ),
            "noteId": None if self.thread is None else self.thread.note_id,
            "noteRevision": (
                None
                if self.thread is None or self.thread.note is None
                else self.thread.note.revision
            ),
            "noteFingerprint": (
                None
                if self.thread is None or self.thread.note is None
                else self.thread.note.fingerprint
            ),
            "contextFingerprint": prompt_builder.context_fingerprint(self._model_view()),
            # The recall set is part of what the user previewed: the ids in the
            # order they were sent, plus a digest of the rendered recall text. A
            # database change that would recall something else therefore cannot
            # ride in behind an unchanged ``contextFingerprint`` alone - the error
            # names the field that moved.
            "recalledIds": (
                [] if self.recall is None else list(self.recall.recalled_ids())
            ),
            "recallFingerprint": (
                None
                if self.recall is None
                else prompt_builder.recall_fingerprint(self.recall.to_wire())
            ),
            "snapshotAt": self.snapshot_at,
        }
        if self.thread and self.thread.referenced_submission:
            stamp["submissionFingerprint"] = fingerprint(
                json.dumps(self.thread.referenced_submission, ensure_ascii=False, sort_keys=True)
            )
        return stamp

    def _model_view(self) -> dict[str, object]:
        """The goal/material/thread mappings exactly as they are sent to the model."""

        return {
            "goal": None if self.goal is None else self.goal.to_wire(),
            "material": None if self.material is None else self.material.to_wire(),
            "thread": None if self.thread is None else self.thread.to_wire(),
            "learningState": self.learning_state,
            "recall": None if self.recall is None else self.recall.to_wire(),
        }


def fingerprint(text: str) -> str:
    """Stable digest of exactly the bytes a preview showed."""

    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def note_binding_from_context(
    context: Mapping[str, object] | None,
) -> tuple[str, int] | None:
    """The server-verified ``(noteId, noteRevision)`` pair a run was sent with.

    Reads only the frozen ``learningContext.stamp`` the run API wrote after
    ``require_same_context``: the pair comes from the thread owner's binding, so
    neither model arguments nor a client-supplied stamp can widen it. Returns
    ``None`` when the run has no usable (live, versioned) note binding.
    """

    if not isinstance(context, Mapping):
        return None
    learning = context.get("learningContext")
    if not isinstance(learning, Mapping):
        return None
    stamp = learning.get("stamp")
    if not isinstance(stamp, Mapping):
        return None
    note_id = stamp.get("noteId")
    revision = stamp.get("noteRevision")
    if not isinstance(note_id, str) or not note_id.strip() or len(note_id) > 200:
        return None
    if isinstance(revision, bool) or not isinstance(revision, int) or revision < 1:
        return None
    return note_id.strip(), revision


def resolve_learning_context(
    *,
    db_path: Path | str,
    goal_id: str | None = None,
    document_id: str | None = None,
    learning_unit_id: str | None = None,
    study_thread_id: str | None = None,
    note_id: str | None = None,
    submission_observation_id: str | None = None,
    submission_artifact_id: str | None = None,
    snapshot_at: str | None = None,
    include_thread_submission: bool = True,
    global_scope: bool = False,
) -> LearningContext:
    """Resolve the context from stable ids only (nothing else is accepted).

    Every domain read failure leaves as an :class:`AgentError` (404/409/503):
    a storage or domain exception must never reach the API as a bare 500.

    When ``study_thread_id`` is given the thread's own binding wins: the bundle is
    read read-only, a stamped ``documentId``/``learningUnitId``/``noteId`` that
    contradicts it is a :class:`ContextScopeMismatch` (409, before any write), and
    the bound note + recent checkpoints are projected into the context. The
    thread's most recent saved answer travels with it (#355) unless the caller is
    a coach review (``include_thread_submission=False``) that sends its own
    precise submission block and must not have a second one compete with it.

    ``global_scope`` is Today's unbound navigation: no goal, material or thread
    is selected, and the context carries only the bounded global learning state
    (``global_learning_state.resolve_global_learning_state``). It cannot be
    combined with any selection id (409 before any write). The default (False)
    with no ids keeps the historical "no learning context" answer.
    """

    if global_scope and any(
        value is not None
        for value in (
            goal_id,
            document_id,
            learning_unit_id,
            study_thread_id,
            note_id,
            submission_observation_id,
            submission_artifact_id,
        )
    ):
        raise ContextScopeMismatch("全局学习范围不能同时选择目标、资料或线程。")
    selected = submission_observation_id is not None or submission_artifact_id is not None
    if selected and not (study_thread_id and all(
        value and value.strip() for value in (submission_observation_id, submission_artifact_id)
    )):
        raise InvalidSubmissionSelection("请在当前学习线程中同时选择作答与题卡。")
    with _typed_read_errors():
        thread = (
            None
            if study_thread_id is None
            else _resolve_thread(
                study_thread_id,
                db_path=db_path,
                include_submission=include_thread_submission and not selected,
            )
        )
        if thread is not None and submission_observation_id and submission_artifact_id:
            ref = study_thread_coach_review.read_referenced_submission(
                thread.id, submission_observation_id, submission_artifact_id, db_path=db_path
            )
            thread = replace(thread, referenced_submission=ref)
        document_id, learning_unit_id = _thread_scope(
            thread,
            document_id=document_id,
            learning_unit_id=learning_unit_id,
            note_id=note_id,
        )
        goal = None if goal_id is None else _resolve_goal(goal_id, db_path=db_path)
        material = None
        if (
            document_id is not None
            and learning_unit_id is not None
            and (thread is None or thread.source_state == "ready")
        ):
            material = _resolve_material(document_id, learning_unit_id, db_path=db_path)
        as_of = snapshot_at or datetime.now(UTC).isoformat(timespec="seconds")
        learning_state = None
        if global_scope:
            learning_state = _resolve_global_learning_state(
                db_path=db_path, as_of=as_of
            )
        elif goal is not None or material is not None or thread is not None:
            learning_state = _resolve_learning_state(
                db_path=db_path,
                goal=goal,
                material=material,
                thread=thread,
                as_of=as_of,
            )
    resolved = LearningContext(
        goal=goal,
        material=material,
        thread=thread,
        learning_state=learning_state,
        snapshot_at=as_of if learning_state is not None else None,
    )
    # The recall projection is the read-side selector of
    # `docs/architecture/LONGTERM_MEMORY_CONTRACT.md` §4: it runs **after** the
    # context is resolved and **before** anything is rendered, so a preview and a
    # run render the same bytes. The import is local because that module is built
    # on this one's public vocabulary: keeping it at module level would close an
    # import cycle (G6), and duplicating the budget constants or the scope check
    # there is exactly the second source of truth #148 forbids.
    from app.services.agent import recall_projection

    return replace(
        resolved,
        recall=recall_projection.recall_prior_records(resolved, db_path=db_path),
    )

def _resolve_thread(
    thread_id: str, *, db_path: Path | str, include_submission: bool = True
) -> ThreadContext:
    """Project the thread owner's read-only bundle into what a run may send.

    One read, no write. Field by field:

    * task fields come from ``bundle['thread']`` verbatim (bounded only where a
      user could paste a whole document into a problem statement);
    * the artifact is read from the **note** owner at its current revision, so
      the excerpt is the latest artifact revision and the stamp's
      ``noteRevision`` is the one that text came from; a deleted or missing note
      keeps the pointer and drops the text (recovery must still work);
    * the saved answer is projected from ``bundle['latestSubmission']`` through
      ``thread_submission`` - its own module owns the acceptance rule and the
      budget, so this adapter never re-derives either; it is skipped entirely for
      a caller that sends its own precise submission block;
    * checkpoints are ordered here (newest first, stable by id) and cut to
      ``MAX_THREAD_CHECKPOINTS``, with the omitted count reported honestly - the
      bundle's own order is the owner's business, the window is ours;
    * the open challenge and the due answer travel with the thread (#743) as the
      owner returned them, because the learning-state snapshot projects them and
      a second read from the Agent layer would be a second thread read path
      (``docs/architecture/STUDY_THREAD_AGENT_READ_CONTRACT.md``).
    """

    bundle = study_thread_source.read_bundle(thread_id, db_path=db_path)
    raw_thread = _as_mapping(bundle.get("thread")) or {}
    # The owner nests both binding states as ``{status, <object>}``; the object may
    # be absent when the binding is broken, which is why the status is read
    # separately from the payload.
    source_status, source_payload = _binding_state(bundle.get("sourceState"))
    source = _as_mapping(source_payload) or _as_mapping(raw_thread.get("sourceRef"))
    bounded_source = _thread_source(source)
    source_state = _thread_source_state(source_status, bounded_source)
    note_status, note_payload = _binding_state(bundle.get("artifactNoteState"))
    raw_note = _as_mapping(note_payload)
    note_pointer = _text(raw_thread.get("noteId")) or (
        None if raw_note is None else _text(raw_note.get("id"))
    )
    note = (
        None
        if note_pointer is None
        else _resolve_thread_note(
            note_pointer,
            db_path=db_path,
            hint_state=note_status,
        )
    )
    note_state = (
        "none"
        if note_pointer is None
        else (note.state if note is not None else _note_state_hint(note_status))
    )
    checkpoints, omitted = _thread_checkpoints(bundle.get("checkpoints"))
    problem_statement = _text(raw_thread.get("problemStatement"))
    if (
        problem_statement is not None
        and len(problem_statement) > MAX_THREAD_PROBLEM_CHARS
    ):
        problem_statement = (
            problem_statement[:MAX_THREAD_PROBLEM_CHARS]
            + THREAD_PROBLEM_TRUNCATION_MARK
        )
    revision = raw_thread.get("revision")
    owner_thread_id = str(raw_thread.get("id") or thread_id)
    return ThreadContext(
        id=owner_thread_id,
        revision=_int_or_none(revision) or 0,
        objective_version_id=_text(raw_thread.get("objectiveVersionId")),
        updated_at=_text(raw_thread.get("updatedAt")),
        conversation_id=_text(raw_thread.get("conversationId")),
        title=_text(raw_thread.get("title")),
        problem_statement=problem_statement,
        checkpoint_summary=_text(raw_thread.get("checkpointSummary")),
        next_action=_text(raw_thread.get("nextAction")),
        accepted_explanation=_bounded_quote(bundle.get("acceptedExplanation")) if include_submission else None,
        source_state=source_state,
        source=bounded_source,
        note_id=note_pointer,
        note_state=note_state,
        note=note,
        submission=(
            None
            if not include_submission
            else project_thread_submission(
                bundle.get("latestSubmission"), thread_id=owner_thread_id
            )
        ),
        checkpoints=checkpoints,
        omitted_checkpoints=omitted,
        active_challenge=_as_mapping(bundle.get("activeChallenge")),
        due_review=_bundle_due_review(bundle),
    )


def _bundle_due_review(
    bundle: Mapping[str, object],
) -> dict[str, object] | None:
    """The bundle's due answer, copied field by field, or ``None`` when absent.

    The count is not defaulted to 0: a bundle that carries no due answer is a
    fact this adapter does not have, and a real zero is only a zero when the
    owner said so.
    """

    count = bundle.get("dueReviewCount")
    if not isinstance(count, int) or isinstance(count, bool):
        return None
    items = bundle.get("dueItems")
    return {
        "dueReviewCount": count,
        "dueItems": [
            dict(item) for item in items if isinstance(item, Mapping)
        ] if isinstance(items, list) else [],
        "nextDueAt": _text(bundle.get("nextDueAt")),
    }


def _thread_scope(
    thread: ThreadContext | None,
    *,
    document_id: str | None,
    learning_unit_id: str | None,
    note_id: str | None,
) -> tuple[str | None, str | None]:
    """Refuse a selection that is not this thread's binding (409, pre-write).

    The rule is one sentence: *a run on a thread reads that thread's task, and a
    client may not point it at a different document, unit or note*. When the
    caller names none, the thread's own binding is adopted - that is what makes
    the conversation server-managed (the client needs no local selection state).
    """

    if thread is None:
        return document_id, learning_unit_id
    bound = thread.source or {}
    mismatched: list[str] = []
    if document_id is not None and document_id != bound.get("documentId"):
        mismatched.append("documentId")
    if learning_unit_id is not None and learning_unit_id != bound.get("learningUnitId"):
        mismatched.append("learningUnitId")
    if note_id is not None and note_id != thread.note_id:
        mismatched.append("noteId")
    if mismatched:
        raise ContextScopeMismatch(
            "选择的学习材料不属于当前学习线程，本次请求没有发送。请重新读取该线程后再发送。",
            detail={
                "mismatchedFields": mismatched,
                "studyThreadId": thread.id,
                "threadRevision": thread.revision,
                "boundSource": None if thread.source is None else dict(thread.source),
            },
        )
    if document_id is None and bound.get("documentId") and bound.get("learningUnitId"):
        return str(bound["documentId"]), str(bound["learningUnitId"])
    return document_id, learning_unit_id


def require_thread_scope(
    thread: ThreadContext | None,
    *,
    document_id: str | None,
    learning_unit_id: str | None,
    note_id: str | None,
) -> tuple[str | None, str | None]:
    """Public name for the one scope check, for readers outside this module.

    Not a second comparator: it calls :func:`_thread_scope` and nothing else. It
    exists because the recall projection (``recall_projection``) must refuse a
    context whose material is not the thread's binding *before* it reads
    anything, and importing the private name across modules is forbidden (G7).
    The rule, its error and its code stay in one place.
    """

    return _thread_scope(
        thread,
        document_id=document_id,
        learning_unit_id=learning_unit_id,
        note_id=note_id,
    )


def _resolve_thread_note(
    note_id: str, *, db_path: Path | str, hint_state: str | None
) -> ThreadNote:
    """Read the bound artifact from the note owner at its current revision."""

    row: dict[str, object] | None = None
    try:
        # The note owner, not the bundle, answers for the artifact text: the
        # excerpt must be the note's *current* revision, and ``include_deleted``
        # keeps a deleted note nameable (the thread still points at it; the user
        # needs to know why the text is gone).
        row = note_service.get_note(note_id, db_path=db_path, include_deleted=True)
    except note_service.NoteError as exc:
        if getattr(exc, "code", None) != "RESOURCE_NOT_FOUND":
            raise
    if row is None:
        return ThreadNote(
            note_id=note_id,
            state="deleted" if hint_state == "deleted" else "missing",
            revision=None,
            title=None,
            excerpt=None,
            truncated=False,
            fingerprint=None,
        )
    revision = row.get("revision")
    title = _text(row.get("title"))
    if row.get("deletedAt") is not None:
        return ThreadNote(
            note_id=note_id,
            state="deleted",
            revision=revision if isinstance(revision, int) else None,
            title=title,
            excerpt=None,
            truncated=False,
            fingerprint=None,
        )
    body = str(row.get("bodyMarkdown") or "").strip()
    excerpt, truncated, omitted = _bounded_note_excerpt(body)
    # An untruncated note is entirely "head": the fields describe the applied
    # window, and "omitted 0" is a real "nothing was cut".
    kept_head = THREAD_NOTE_HEAD_CHARS if truncated else len(body)
    kept_tail = THREAD_NOTE_TAIL_CHARS if truncated else 0
    return ThreadNote(
        note_id=note_id,
        state="ready",
        revision=revision if isinstance(revision, int) else None,
        title=title,
        excerpt=excerpt or None,
        truncated=truncated,
        fingerprint=fingerprint(excerpt) if excerpt else None,
        head_chars=kept_head,
        tail_chars=kept_tail,
        omitted_chars=omitted,
    )


def _bounded_note_excerpt(body: str) -> tuple[str, bool, int]:
    """Head + an exact omission notice + tail, so a draft's ending is not lost.

    The returned text is what the prompt prints **verbatim**: no later stage may
    re-truncate the note excerpt (the whole point of stating the budget here).
    """

    if len(body) <= MAX_THREAD_NOTE_CHARS:
        return body, False, 0
    head = body[:THREAD_NOTE_HEAD_CHARS]
    tail = body[-THREAD_NOTE_TAIL_CHARS:]
    omitted = len(body) - len(head) - len(tail)
    return (
        head + THREAD_NOTE_TRUNCATION_MARK.format(omitted=omitted) + tail,
        True,
        omitted,
    )


def _thread_checkpoints(raw: object) -> tuple[tuple[ThreadCheckpoint, ...], int]:
    """Newest-first, bounded learning-history window with an honest omit count."""

    entries = (
        [entry for entry in raw if isinstance(entry, Mapping)]
        if isinstance(raw, (list, tuple))
        else []
    )
    ordered = sorted(
        entries,
        key=lambda entry: (
            str(entry.get("createdAt") or ""),
            str(entry.get("id") or ""),
        ),
        reverse=True,
    )
    selected = ordered[:MAX_THREAD_CHECKPOINTS]
    built: list[ThreadCheckpoint] = []
    for entry in selected:
        built.append(
            ThreadCheckpoint(
                id=str(entry.get("id") or ""),
                sequence=_int_or_none(entry.get("sequence")),
                entry_kind=_text(entry.get("entryKind")) or "unspecified",
                learner_quote=_bounded_quote(entry.get("learnerQuote")) or "",
                evidence_quote=_bounded_quote(entry.get("evidenceQuote")),
                checkpoint_summary=_bounded_quote(entry.get("checkpointSummary")),
                next_action=_bounded_quote(entry.get("nextAction")),
                source=_thread_source(_as_mapping(entry.get("source"))),
                created_at=_text(entry.get("createdAt")),
            )
        )
    return tuple(built), max(len(ordered) - len(built), 0)


def _int_or_none(value: object) -> int | None:
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    return None


def _bounded_quote(value: object) -> str | None:
    text = _text(value)
    if text is None:
        return None
    if len(text) > MAX_THREAD_QUOTE_CHARS:
        return text[:MAX_THREAD_QUOTE_CHARS] + THREAD_QUOTE_TRUNCATION_MARK
    return text


def _thread_source(source: Mapping[str, object] | None) -> dict[str, object] | None:
    """The versioned bindings a source ref may carry (nothing else is copied)."""

    if not source:
        return None
    kept = {
        key: _text(source.get(key))
        for key in ("documentId", "learningUnitId", "chunkId", "contentRevisionId")
        if _text(source.get(key)) is not None
    }
    return kept or None


def _binding_state(value: object) -> tuple[str | None, object]:
    """Read one ``{status, <object>}`` binding state, tolerating a bare status."""

    if isinstance(value, Mapping):
        status = _text(value.get("status"))
        payload = next(
            (value[key] for key in ("note", "source") if key in value), None
        )
        return status, payload
    return _text(value), None


def _thread_source_state(value: object, source: Mapping[str, object] | None) -> str:
    state = _text(value)
    if state in THREAD_SOURCE_STATES:
        return state
    # An unknown label is never upgraded to "ready": what is unsure about the
    # location must not be sent as if it were exact text.
    return "none" if source is None else "unlocatable"


def _note_state_hint(state: str | None) -> str:
    return state if state in THREAD_NOTE_STATES else "missing"


def _as_mapping(value: object) -> Mapping[str, object] | None:
    return value if isinstance(value, Mapping) else None


def _text(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    stripped = value.strip()
    return stripped or None


@contextmanager
def _typed_read_errors() -> Iterator[None]:
    """Map the readers' own exceptions onto the Agent API's typed errors."""

    try:
        yield
    except study_thread_source.ThreadNotFound as exc:
        # One error vocabulary for this module: the seam speaks its own codes so
        # it can be tested alone, the context speaks one.
        raise ContextNotFound(str(exc)) from exc
    except study_thread_source.ThreadUnavailable as exc:
        raise ContextSourceUnavailable(str(exc), detail=dict(exc.detail)) from exc
    except AgentError:
        raise
    except StudyThreadError as exc:
        if exc.code == "RESOURCE_NOT_FOUND":
            raise ContextNotFound("当前学习线程中找不到这次作答。") from exc
        raise ContextSourceUnavailable("当前作答暂不可读取。") from exc
    except (
        goal_intent_service.GoalError,
        note_service.NoteError,
        review_session_service.ReviewSessionError,
    ) as exc:
        code = getattr(exc, "code", None)
        if code == "RESOURCE_NOT_FOUND":
            raise ContextNotFound(str(exc)) from exc
        raise ContextSourceUnavailable(
            "读取学习状态失败，本次请求没有发送。", detail={"reason": str(code or "domain_error")}
        ) from exc
    except sqlite3.Error as exc:
        raise ContextSourceUnavailable(
            "读取学习状态失败（数据库不可用），本次请求没有发送。",
            detail={"reason": "storage_unavailable"},
        ) from exc




#: Stamp fields that must match exactly: they name *which* goal, material, note
#: or thread is sent, and no drift may silently change that identity.
_STRICT_STAMP_FIELDS = (
    "snapshotAt",
    "studyThreadId",
    "objectiveVersionId",
    "noteId",
    "goalId",
    "goalIntentVersionNo",
    "documentId",
    "learningUnitId",
    "contentRevisionId",
    "materialFingerprint",
    "materialSegmentIndex",
    "materialSegmentCount",
    "materialReadingFingerprint",
    # The recall set a preview showed (LONGTERM_MEMORY_CONTRACT §5.1). Same table,
    # no second comparison function: what was recalled is part of what the user
    # agreed to send.
    "recalledIds",
    "recallFingerprint",
    "submissionFingerprint",
)
#: The thread's own mutable content: the thread owner auto-saves the artifact
#: note and bumps the thread revision on every checkpoint. Forward-only advances
#: of these two are adopted; see :func:`_adopted_thread_drift`.
_THREAD_REVISION_FIELDS = ("threadRevision", "noteRevision")
#: Digests derived from that mutable content. They move with the revisions above,
#: so they cannot be checked strictly without refusing every auto-save.
_THREAD_DERIVED_FIELDS = ("noteFingerprint", "contextFingerprint")


def require_same_context(
    expected: Mapping[str, object], actual: LearningContext
) -> None:
    """Refuse to send content the user did not preview - except thread drift.

    ``expected`` is the stamp echoed by the client. Field-by-field comparison,
    never a subset check: a missing field is a different context.

    A thread-bound selection is the one place where the preview cannot stay
    byte-identical to the send: the artifact note is auto-saved while the user
    reads the preview, and the thread revision advances whenever a checkpoint is
    recorded. Refusing that would make "continue this thread" fail on every
    normal edit, so a **forward-only** advance of ``threadRevision``/
    ``noteRevision`` is adopted and the run sends the newest note. Everything
    else stays strict: a backwards or non-integer revision (a stamp that claims a
    revision the owner never wrote) and every identity field - including a note
    that moved to another note id - are still refused.
    """

    current = actual.stamp()
    stale = [
        field for field in _STRICT_STAMP_FIELDS if expected.get(field) != current.get(field)
    ]
    drifted = [
        field
        for field in _THREAD_DERIVED_FIELDS
        if expected.get(field) != current[field]
    ]
    # Revisions are compared by type as well: ``True == 1`` in Python, and a
    # boolean is not a revision the owner ever wrote.
    drifted.extend(
        field
        for field in _THREAD_REVISION_FIELDS
        if not _same_revision(expected.get(field), current[field])
    )
    if drifted and not stale and _adopted_thread_drift(expected, current):
        # The preview showed the thread, not one frozen note revision: the note
        # owner's latest revision is what the user is writing into right now.
        return
    stale.extend(drifted)
    if stale:
        raise ContextUnavailable(
            "选择的学习目标或材料已经变化，本次请求没有发送。请重新查看将要发送的内容再发送。",
            detail={"staleFields": stale},
        )


def _adopted_thread_drift(
    expected: Mapping[str, object], current: Mapping[str, object]
) -> bool:
    """True when the only difference is the thread's own forward revision drift.

    ``False`` for a context with no thread, a different thread, or a revision
    pair that is not "same or one step forward": those are not drift, they are a
    different selection or an invalid version, and the caller must look again.
    """

    if current.get("studyThreadId") is None:
        return False
    if expected.get("studyThreadId") != current.get("studyThreadId"):
        return False
    advanced = False
    for field in _THREAD_REVISION_FIELDS:
        verdict = _forward_advance(expected.get(field), current.get(field))
        if verdict is None:
            return False
        advanced = advanced or verdict
    return advanced


def _forward_advance(expected: object, current: object) -> bool | None:
    """``True`` advanced, ``False`` unchanged, ``None`` not a valid forward pair."""

    if expected is None and current is None:
        return False
    if not isinstance(expected, int) or isinstance(expected, bool):
        return None
    if not isinstance(current, int) or isinstance(current, bool):
        return None
    if expected < 0 or current < expected:
        return None
    return current > expected


def _same_revision(expected: object, current: object) -> bool:
    """Exact revision equality: only two real ``int`` values can match.

    ``None`` equals only ``None``. A ``bool`` is not an ``int`` here, and neither
    is a same-valued ``float``: ``1.0 == 1`` and ``True == 1`` in Python, but the
    owner never wrote ``1.0``, so a stamp carrying it is an invalid version - not
    drift - and must be refused rather than adopted.
    """

    if expected is None or current is None:
        return expected is None and current is None
    if isinstance(expected, bool) or not isinstance(expected, int):
        return False
    if isinstance(current, bool) or not isinstance(current, int):
        return False
    return expected == current


def _resolve_goal(goal_id: str, *, db_path: Path | str) -> GoalContext:
    try:
        detail = goal_intent_service.get_goal(goal_id, db_path=db_path)
    except goal_intent_service.GoalError as exc:
        if exc.code == "RESOURCE_NOT_FOUND":
            raise ContextNotFound("选择的学习目标不存在。") from exc
        raise ContextUnavailable(str(exc), detail={"reason": exc.code}) from exc
    intent = detail.get("intent")
    if not isinstance(intent, Mapping):
        raise ContextUnavailable(
            "选择的学习目标还没有意图版本，无法作为学习目标发送。"
        )
    description = intent.get("description")
    truncated = False
    if isinstance(description, str) and description.strip():
        bounded = description.strip()
        if len(bounded) > MAX_GOAL_DESCRIPTION_CHARS:
            bounded = bounded[:MAX_GOAL_DESCRIPTION_CHARS] + GOAL_DESCRIPTION_TRUNCATION_MARK
            truncated = True
        description = bounded
    else:
        description = None
    version_no = intent.get("versionNo")
    return GoalContext(
        id=str(detail["id"]),
        name=str(intent.get("name") or ""),
        intent_version_no=int(version_no) if isinstance(version_no, int) else 0,
        goal_kind=_optional_str(intent.get("goalKind")),
        short_name=_optional_str(intent.get("shortName")),
        deadline=_optional_str(intent.get("deadline")),
        lifecycle_status=_optional_str(detail.get("lifecycleStatus")),
        description=description,
        description_truncated=truncated,
    )


def _resolve_material(
    document_id: str, learning_unit_id: str, *, db_path: Path | str
) -> MaterialContext:
    try:
        reading = document_query_service.read_unit(
            document_id,
            learning_unit_id,
            db_path=db_path,
            char_budget=MAX_MATERIAL_CHARS,
            segment=1,
        )
    except LookupError as exc:
        raise ContextNotFound("选择的学习单元或资料不存在。") from exc
    status = str(reading.get("status") or "UNLOCATABLE")
    segment = reading.get("segment")
    text = (
        str(segment.get("text") or "")
        if isinstance(segment, Mapping)
        else ""
    )
    # ``RESOLVED`` is exact character location; ``PAGE_SCOPE`` (PDF/PPTX) is the
    # page/slide the unit covers, which the reader already annotates with its
    # limitations. Both are usable material - the limitation travels into the
    # prompt and the preview instead of silently blocking the main document
    # formats. ``UNLOCATABLE`` has no trustworthy text and is refused.
    if status not in MATERIAL_STATUSES or not text or not isinstance(segment, Mapping):
        raise ContextUnavailable(
            "选择的学习单元正文暂时无法定位，本次请求没有发送。请改用其他单元或先重新解析资料。",
            detail={"status": status},
        )
    raw_outline = reading.get("outline") or []
    outline = tuple(
        MaterialOutlineSegment.from_wire(item)
        for item in raw_outline
        if isinstance(item, Mapping)
    )
    segment_index = int(segment.get("index") or 1)
    segment_count = int(reading.get("segmentCount") or len(outline) or 1)
    segment_char_start = int(segment.get("charStart") or 0)
    segment_char_end = int(segment.get("charEnd") or segment_char_start + len(text))
    next_segment_raw = reading.get("nextSegment")
    next_segment = (
        next_segment_raw
        if isinstance(next_segment_raw, int) and not isinstance(next_segment_raw, bool)
        else None
    )
    total_chars = outline[-1].char_end if outline else segment_char_end
    excerpt = text
    truncated = next_segment is not None
    limitations = tuple(
        str(item) for item in (reading.get("limitations") or []) if isinstance(item, str)
    )
    return MaterialContext(
        document_id=str(reading.get("documentId") or document_id),
        learning_unit_id=str(reading.get("learningUnitId") or learning_unit_id),
        content_revision_id=_optional_str(reading.get("contentRevisionId")),
        document_title=str(reading.get("documentTitle") or ""),
        unit_title=str(reading.get("unitTitle") or ""),
        excerpt=excerpt,
        char_count=len(excerpt),
        truncated=truncated,
        unit_status=status,
        fingerprint=fingerprint(excerpt),
        limitations=limitations,
        segment_index=segment_index,
        segment_count=segment_count,
        segment_char_start=segment_char_start,
        segment_char_end=segment_char_end,
        total_chars=total_chars,
        next_segment=next_segment,
        outline=outline,
    )


def _optional_str(value: object) -> str | None:
    return value if isinstance(value, str) and value else None


__all__ = [
    "GOAL_DESCRIPTION_TRUNCATION_MARK",
    "MATERIAL_STATUSES",
    "MATERIAL_TRUNCATION_MARK",
    "MAX_GOAL_DESCRIPTION_CHARS",
    "MAX_MATERIAL_CHARS",
    "MAX_RECALL_CHARS",
    "MAX_RECALL_ITEMS",
    "MAX_THREAD_CHECKPOINTS",
    "MAX_THREAD_NOTE_CHARS",
    "MAX_THREAD_PROBLEM_CHARS",
    "MAX_THREAD_QUOTE_CHARS",
    "THREAD_NOTE_HEAD_CHARS",
    "THREAD_NOTE_STATES",
    "THREAD_NOTE_TAIL_CHARS",
    "THREAD_SOURCE_STATES",
    "ContextNotFound",
    "ContextScopeMismatch",
    "ContextSourceUnavailable",
    "ContextUnavailable",
    "GoalContext",
    "LearningContext",
    "MaterialContext",
    "MaterialOutlineSegment",
    "ThreadCheckpoint",
    "ThreadContext",
    "ThreadNote",
    "ThreadSubmission",
    "fingerprint",
    "note_binding_from_context",
    "require_same_context",
    "require_thread_scope",
    "resolve_learning_context",
]
