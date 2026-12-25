"""The deterministic long-term-memory recall projection (read-only, no table).

What this module owns (``docs/architecture/LONGTERM_MEMORY_CONTRACT.md``):

* **which prior record may be mentioned now** (Layer 3). Three layers are three
  projections of the same domain facts, not a nesting: nothing here is a new
  fact, a new table, a new column or a new writer. Candidates come from the
  tables that already exist and whose owners already write them (§2.1).
* **the four recall keys** (§4.3): the same learning unit (K1), the same
  weakness (K2), the same objective lineage (K3), the same unfinished action
  (K4). **Time is never a key**: the day something happened only orders and
  budgets the result, so "yesterday" cannot drag unrelated material in.
* **the seven refusal rules** (§4.4): one counted code path each, so a test can
  assert a rule fired instead of asserting on prose. The counters stay on this
  object and are **not** rendered into the prompt: a refused record's existence,
  title and date are that record's content (R4), so the prompt only ever learns
  what was admitted.
* **the budget** (§4.2): ``MAX_RECALL_ITEMS`` items and ``MAX_RECALL_CHARS``
  characters of summary, with the exact omitted count reported - never a silent
  truncation.
* **the total order** (§4.5): ``(kind, occurredOn desc, ref domain, ref id)``,
  so the same database state produces identical output twice. A preview and the
  run it authorises must agree (ADR §1.3).

Three states, and they are not two (§5.4):

* ``recalled`` - at least one candidate;
* ``none`` - the run authorised recall, the reads succeeded, and there is
  nothing to mention;
* ``unavailable`` - **no binding authorised recall at all** (no goal, no
  material, no thread). It is never rendered as "there is nothing": the run
  never had the right to look.

A read that *fails* is neither of the last two: it leaves as
``ContextSourceUnavailable`` (503), so "cannot read" is never reported as
"nothing to recall" (§4.6).

The readers live in ``recall_sources`` and the shared strings in
``recall_vocabulary`` (G11 file-size budget); both are re-exported here, so
``recall_projection`` stays the one import a caller needs.

Not owned here: cross-thread verbatim text (M2 / #488), vector search,
embeddings, a model-chosen memory tool, and any write. There is no
``INSERT``/``UPDATE``/``DELETE`` in this module and none may be added; the
projection is recomputed per run from scratch (§5.3: scope is never inherited
from the previous run).
"""

from __future__ import annotations

import sqlite3
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from app.services.agent import memory_control
from app.services.agent.learning_context import (
    MAX_RECALL_CHARS,
    MAX_RECALL_ITEMS,
    ContextScopeMismatch,
    ContextSourceUnavailable,
    LearningContext,
)
from app.services.agent.recall_sources import (
    RecallRow,
    RecallScope,
    read_rows,
    scope_from_context,
    text_value,
)
from app.services.agent.recall_vocabulary import (
    AUTHORIZED_BY_EXPLICIT_GRANT,
    AUTHORIZED_BY_SCOPE,
    AUTHORIZED_BY_UNKNOWN,
    DOMAIN_ATTEMPT,
    DOMAIN_REVIEW_TASK,
    DOMAIN_THREAD,
    DOMAIN_WEAKNESS,
    KEY_SAME_ACTION,
    KEY_SAME_OBJECTIVE,
    KEY_SAME_UNIT,
    KEY_SAME_WEAKNESS,
    KIND_PENDING_ACTION,
    KIND_PRIORITY,
    KIND_SAME_MATERIAL_EVIDENCE,
    KIND_WEAKNESS_RECURRENCE,
    OWNER_ATTEMPT,
    OWNER_REVIEW_TASK,
    OWNER_THREAD,
    OWNER_WEAKNESS,
    RECALL_RULES,
    RECALL_SOURCE_DOMAINS,
    RULE_CROSS_SUBJECT,
    RULE_EXISTENCE,
    RULE_NO_REQUEST,
    RULE_NOT_A_SOURCE,
    RULE_SCOPE,
    RULE_STALE,
    RULE_UNAUTHORIZED,
    SOURCE_STATE_MISSING,
    SOURCE_STATE_READY,
    SOURCE_STATE_SUPERSEDED,
    STATE_NONE,
    STATE_RECALLED,
    STATE_UNAVAILABLE,
)


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def matched_keys(
    candidate_scope: Mapping[str, object], run_scope: RecallScope
) -> tuple[str, ...]:
    """Which structured keys tie one candidate to the run (§4.3). K1/K3/K4 here.

    K2 needs the row's own text (the same normalized concept twice inside one
    unit), so the recurrence detector adds it; it never matches alone.
    """

    keys: list[str] = []
    unit = text_value(candidate_scope.get("learningUnitId"))
    revision = text_value(candidate_scope.get("contentRevisionId"))
    if (
        unit is not None
        and unit == run_scope.learning_unit_id
        and text_value(candidate_scope.get("documentId")) == run_scope.document_id
        and revision is not None
        and revision == run_scope.content_revision_id
    ):
        keys.append(KEY_SAME_UNIT)
    objective_id = text_value(candidate_scope.get("objectiveId"))
    objective_version_id = text_value(candidate_scope.get("objectiveVersionId"))
    if (objective_id and objective_id in run_scope.objective_ids) or (
        objective_version_id and objective_version_id in run_scope.objective_version_ids
    ):
        keys.append(KEY_SAME_OBJECTIVE)
    same_thread = run_scope.study_thread_id is not None and (
        text_value(candidate_scope.get("studyThreadId")) == run_scope.study_thread_id
    )
    if bool(candidate_scope.get("unfinished")) and (keys or same_thread):
        keys.append(KEY_SAME_ACTION)
    return tuple(keys)


def admit(
    kind: str,
    domain: str,
    *,
    candidate_scope: Mapping[str, object],
    run_scope: RecallScope,
    construct_family: str | None = None,
    source_state: str = SOURCE_STATE_READY,
    explicitly_granted: bool = False,
) -> str:
    """One rule chain: ``""`` when admitted, else the rule that refused it.

    The order is the contract's order and it matters: a row that is not a
    permitted source (R7) is refused before its scope is looked at, an
    unauthorised thread (R2) before a cross-subject row (R6), and staleness (R5)
    only after the row is proven to be in scope - a superseded row of *another*
    thread must not be counted anywhere, because counting it would announce that
    something exists there (R4).
    """

    if domain not in RECALL_SOURCE_DOMAINS:
        return RULE_NOT_A_SOURCE
    keys = matched_keys(candidate_scope, run_scope)
    if not explicitly_granted:
        if domain == DOMAIN_THREAD:
            same_thread = run_scope.study_thread_id is not None and (
                text_value(candidate_scope.get("studyThreadId"))
                == run_scope.study_thread_id
            )
            if not same_thread and not keys:
                return RULE_UNAUTHORIZED
        if not keys:
            other_document = (
                text_value(candidate_scope.get("documentId")) != run_scope.document_id
            )
            other_family = (
                construct_family is not None
                and bool(run_scope.construct_families)
                and construct_family not in run_scope.construct_families
            )
            return (
                RULE_CROSS_SUBJECT
                if (other_document or other_family)
                else RULE_SCOPE
            )
    if source_state != SOURCE_STATE_READY:
        return RULE_STALE
    if (
        kind == KIND_PENDING_ACTION
        and not explicitly_granted
        and KEY_SAME_ACTION not in keys
    ):
        # "An unfinished action" only counts as a recall key when it is *this*
        # run's action: the same task id alone is not a reason to interrupt.
        return RULE_SCOPE
    # K2 is not checked here: a recurrence is K1 (same unit) plus the same
    # normalized concept twice, and the reader that counted the repetitions
    # supplies the second half. ``_candidate`` records it on the candidate.
    return ""


# ---------------------------------------------------------------------------
# The projection
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class RecallCandidate:
    """One prior record this run may mention, with a stable way back to it.

    ``summary`` is a projection of structured fields, never the user's words:
    M2 (#488) owns verbatim read-back, so ``verbatim_allowed`` is false for
    everything this slice produces.
    """

    kind: str
    domain: str
    id: str
    version_no: int | None
    matched_keys: tuple[str, ...]
    scope: Mapping[str, object]
    occurred_on: str | None
    summary: str
    owner: str
    read_at: str
    source_state: str
    verbatim_allowed: bool = False
    authorized_by: str = AUTHORIZED_BY_SCOPE

    def ref(self) -> str:
        return f"{self.domain}:{self.id}"

    def to_wire(self) -> dict[str, object]:
        return {
            "kind": self.kind,
            "ref": {
                "domain": self.domain,
                "id": self.id,
                "versionNo": self.version_no,
            },
            "matchedKeys": list(self.matched_keys),
            "scope": dict(self.scope),
            "occurredOn": self.occurred_on,
            "summary": self.summary,
            "provenance": {
                "owner": self.owner,
                "readAt": self.read_at,
                "sourceState": self.source_state,
            },
            "verbatimAllowed": self.verbatim_allowed,
            "authorizedBy": self.authorized_by,
        }


@dataclass(frozen=True, slots=True)
class RecallProjection:
    """What the recall produced, in the order and budget the prompt will use."""

    state: str
    candidates: tuple[RecallCandidate, ...] = ()
    omitted_count: int = 0
    omitted_chars: int = 0
    superseded_count: int = 0
    rejections: Mapping[str, int] = field(default_factory=dict)
    read_at: str = ""
    budget_items: int = MAX_RECALL_ITEMS
    budget_chars: int = MAX_RECALL_CHARS

    def recalled_ids(self) -> tuple[str, ...]:
        return tuple(candidate.ref() for candidate in self.candidates)

    def to_wire(self) -> dict[str, object]:
        return {
            "state": self.state,
            "candidates": [candidate.to_wire() for candidate in self.candidates],
            "recalledIds": list(self.recalled_ids()),
            "omitted": self.omitted_count,
            "omittedChars": self.omitted_chars,
            "superseded": self.superseded_count,
            "readAt": self.read_at,
            "budget": {"items": self.budget_items, "chars": self.budget_chars},
        }


def recall_prior_records(
    context: LearningContext,
    *,
    db_path: Path | str,
    read_at: str | None = None,
    budget_items: int | None = None,
    budget_chars: int | None = None,
) -> RecallProjection:
    """Select what this run may mention about prior work. Pure read.

    ``read_at`` defaults to the run's frozen ``snapshotAt``: a preview and the run
    it authorised are two resolutions of the same snapshot, so their projections
    must be byte-identical (§4.5), and only a frozen read time can guarantee it.
    """

    stamp = read_at or context.snapshot_at or _now()
    items_budget = MAX_RECALL_ITEMS if budget_items is None else budget_items
    chars_budget = MAX_RECALL_CHARS if budget_chars is None else budget_chars
    rejections = dict.fromkeys(RECALL_RULES, 0)
    try:
        scope = scope_from_context(context, db_path=db_path)
    except sqlite3.Error as exc:
        raise ContextSourceUnavailable(
            "读取此前的学习记录失败，本次请求没有发送。",
            detail={"reason": "recall_scope_unavailable", "error": type(exc).__name__},
        ) from exc
    if not scope.authorized():
        # R3: an ordinary question with no selection has no right to look, and
        # saying "nothing found" would imply we did.
        rejections[RULE_NO_REQUEST] = 1
        return RecallProjection(
            state=STATE_UNAVAILABLE,
            rejections=rejections,
            read_at=stamp,
            budget_items=items_budget,
            budget_chars=chars_budget,
        )
    controls = memory_control.read_control_state(scope, db_path=db_path)
    granted = controls.granted_refs
    try:
        rows = read_rows(
            context,
            scope,
            db_path=db_path,
            granted_refs=granted,
            revoked_refs=controls.revoked_refs,
        )
    except sqlite3.Error as exc:
        # §4.6: a reader that fails is not a reader that found nothing.
        raise ContextSourceUnavailable(
            "读取此前的学习记录失败，本次请求没有发送。",
            detail={"reason": "recall_read_failed", "error": type(exc).__name__},
        ) from exc
    admitted: list[RecallCandidate] = []
    superseded = 0
    for row in rows:
        granted_row = f"{row.domain}:{row.id}" in granted
        rule = admit(
            row.kind,
            row.domain,
            candidate_scope=row.scope,
            run_scope=scope,
            construct_family=row.construct_family,
            source_state=row.source_state,
            explicitly_granted=granted_row,
        )
        if rule:
            rejections[rule] += 1
            if rule == RULE_STALE:
                # In scope but no longer valid: reported as such (R5), never
                # replaced by a different record the user did not ask about.
                superseded += 1
            continue
        admitted.append(_candidate(row, scope, stamp, granted=granted_row))
    ordered = sorted(admitted, key=_order_key)
    kept, omitted, omitted_chars = _apply_budget(ordered, items_budget, chars_budget)
    return RecallProjection(
        state=STATE_RECALLED if kept else STATE_NONE,
        candidates=tuple(kept),
        omitted_count=omitted,
        omitted_chars=omitted_chars,
        superseded_count=superseded,
        rejections=rejections,
        read_at=stamp,
        budget_items=items_budget,
        budget_chars=chars_budget,
    )



# ---------------------------------------------------------------------------
# Ordering and budget
# ---------------------------------------------------------------------------


def _epoch(value: str | None) -> int | None:
    if not value:
        return None
    try:
        return int(datetime.fromisoformat(value).timestamp())
    except ValueError:
        return None


def _order_key(candidate: RecallCandidate) -> tuple[int, int, str, str]:
    """§4.5: kind, then newest first, then the stable tie-breakers.

    A missing or unparsable date sorts last (``0`` beats no negative epoch), and
    the pair ``(domain, id)`` makes the order total: two candidates can never
    compare equal.
    """

    epoch = _epoch(candidate.occurred_on)
    return (
        KIND_PRIORITY.get(candidate.kind, len(KIND_PRIORITY)),
        0 if epoch is None else -epoch,
        candidate.domain,
        candidate.id,
    )


def _apply_budget(
    ordered: list[RecallCandidate], items_budget: int, chars_budget: int
) -> tuple[list[RecallCandidate], int, int]:
    """Fill in order; report exactly what did not fit (never a silent cut)."""

    kept: list[RecallCandidate] = []
    used = 0
    omitted_chars = 0
    for candidate in ordered:
        size = len(candidate.summary)
        if len(kept) >= items_budget or used + size > chars_budget:
            omitted_chars += size
            continue
        kept.append(candidate)
        used += size
    return kept, len(ordered) - len(kept), omitted_chars



def _candidate(
    row: RecallRow, scope: RecallScope, read_at: str, *, granted: bool = False
) -> RecallCandidate:
    """Build the wire-faithful candidate. Only admitted (in-scope) rows get here.

    This is where R4 is enforced structurally: a refused row never reaches this
    function, so its id, title and date cannot be materialised into anything the
    prompt could show. The explicit re-check below refuses to build a candidate
    for a row that has no key intersection, so a future caller cannot bypass the
    rule by calling the builder directly.
    """

    keys = matched_keys(row.scope, scope)
    if not keys and not granted:
        raise ContextScopeMismatch(
            "此前的学习记录不属于当前学习范围，本次请求没有发送。",
            detail={"recallRule": RULE_EXISTENCE},
        )
    if row.kind == KIND_WEAKNESS_RECURRENCE:
        keys = (*keys, KEY_SAME_WEAKNESS)
    return RecallCandidate(
        kind=row.kind,
        domain=row.domain,
        id=row.id,
        version_no=row.version_no,
        matched_keys=keys,
        scope=dict(row.scope),
        occurred_on=row.occurred_on,
        summary=row.summary,
        owner=row.owner,
        read_at=read_at,
        source_state=row.source_state,
        # M2 (#488) owns verbatim read-back; nothing here may carry user text.
        verbatim_allowed=False,
        authorized_by=(
            AUTHORIZED_BY_EXPLICIT_GRANT if granted else AUTHORIZED_BY_SCOPE
        ),
    )


__all__ = [
    "AUTHORIZED_BY_EXPLICIT_GRANT",
    "AUTHORIZED_BY_SCOPE",
    "AUTHORIZED_BY_UNKNOWN",
    "DOMAIN_ATTEMPT",
    "DOMAIN_REVIEW_TASK",
    "DOMAIN_THREAD",
    "DOMAIN_WEAKNESS",
    "KEY_SAME_ACTION",
    "KEY_SAME_OBJECTIVE",
    "KEY_SAME_UNIT",
    "KEY_SAME_WEAKNESS",
    "KIND_PENDING_ACTION",
    "KIND_PRIORITY",
    "KIND_SAME_MATERIAL_EVIDENCE",
    "KIND_WEAKNESS_RECURRENCE",
    "OWNER_ATTEMPT",
    "OWNER_REVIEW_TASK",
    "OWNER_THREAD",
    "OWNER_WEAKNESS",
    "RECALL_RULES",
    "RECALL_SOURCE_DOMAINS",
    "RULE_CROSS_SUBJECT",
    "RULE_EXISTENCE",
    "RULE_NOT_A_SOURCE",
    "RULE_NO_REQUEST",
    "RULE_SCOPE",
    "RULE_STALE",
    "RULE_UNAUTHORIZED",
    "SOURCE_STATE_MISSING",
    "SOURCE_STATE_READY",
    "SOURCE_STATE_SUPERSEDED",
    "STATE_NONE",
    "STATE_RECALLED",
    "STATE_UNAVAILABLE",
    "RecallCandidate",
    "RecallProjection",
    "RecallScope",
    "admit",
    "matched_keys",
    "recall_prior_records",
    "scope_from_context",
]
