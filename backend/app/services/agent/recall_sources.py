"""The read side of the recall projection: which existing rows may be looked at.

Every reader here calls a table owner's own read function and adds exactly one
thing: the scope columns a rule needs (``documentId``/``learningUnitId``/
``contentRevisionId``/``objectiveId``/``objectiveVersionId``/``studyThreadId`` and
``unfinished``). Nothing decides whether a row may be *mentioned* - that is
``recall_projection.admit``.

Bounded reads (``docs/architecture/LONGTERM_MEMORY_CONTRACT.md`` §4): the run's
own document/unit/thread rows, review tasks of its document, and a snapshot
window of threads filtered by its objective lineage; out-of-scope rows only
reach internal admission counters that never reach the wire, never a candidate.

No write exists here and none may be added.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Mapping
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

from app.models.choice_criterion import display_verdict_texts
from app.services import review_task_service
from app.services.agent.learning_context import (
    MAX_THREAD_QUOTE_CHARS,
    SNAPSHOT_READ_WINDOW,
    ContextSourceUnavailable,
    LearningContext,
    require_thread_scope,
)
from app.services.agent.recall_vocabulary import (
    DOMAIN_ATTEMPT,
    DOMAIN_REVIEW_TASK,
    DOMAIN_THREAD,
    DOMAIN_WEAKNESS,
    KIND_PENDING_ACTION,
    KIND_SAME_MATERIAL_EVIDENCE,
    KIND_WEAKNESS_RECURRENCE,
    OWNER_ATTEMPT,
    OWNER_REVIEW_TASK,
    OWNER_THREAD,
    OWNER_WEAKNESS,
    SOURCE_STATE_MISSING,
    SOURCE_STATE_READY,
    SOURCE_STATE_SUPERSEDED,
)
from app.storage import (
    get_readonly_connection,
    goal_objective_repository,
    repositories as storage_repositories,
    study_thread_repository,
)


def text_value(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    stripped = value.strip()
    return stripped or None


def clip_text(value: str, limit: int) -> str:
    return value if len(value) <= limit else value[: limit - 1] + "…"


def int_value(value: object) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value


def decode_source_json(value: object) -> dict[str, object] | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        decoded = json.loads(value)
    except ValueError:
        return None
    return decoded if isinstance(decoded, dict) else None


# ---------------------------------------------------------------------------
# Scope: what this run is allowed to recall from
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class RecallScope:
    """The run's read scope, derived from its resolved context - never inherited.

    ``authorized`` is the R3 question: does this run have anything that *can*
    authorise a look at history? A goal (objective lineage), a selected learning
    unit, or a study thread each do; an ordinary question with no selection does
    not.
    """

    goal_id: str | None = None
    objective_ids: frozenset[str] = frozenset()
    objective_version_ids: frozenset[str] = frozenset()
    construct_families: frozenset[str] = frozenset()
    document_id: str | None = None
    learning_unit_id: str | None = None
    content_revision_id: str | None = None
    study_thread_id: str | None = None

    def authorized(self) -> bool:
        return bool(
            self.study_thread_id
            or (self.document_id and self.learning_unit_id)
            or self.objective_ids
            or self.objective_version_ids
        )

    def to_wire(self) -> dict[str, object]:
        return {
            "goalId": self.goal_id,
            "objectiveIds": sorted(self.objective_ids),
            "objectiveVersionIds": sorted(self.objective_version_ids),
            "constructFamilies": sorted(self.construct_families),
            "documentId": self.document_id,
            "learningUnitId": self.learning_unit_id,
            "contentRevisionId": self.content_revision_id,
            "studyThreadId": self.study_thread_id,
        }


def scope_from_context(
    context: LearningContext, *, db_path: Path | str
) -> RecallScope:
    """Project the run's own bindings into a read scope (no write, one check).

    The scope comes from **this** run's context only (§5.3): there is nothing to
    inherit from, so a thread switch cannot carry the previous run's rights.

    The material/unit a recall would read from is re-checked against the thread's
    binding through :func:`learning_context.require_thread_scope` - the same
    function the resolver uses, so a context whose material was swapped after
    resolution is refused here too (``REVISION_CONFLICT``, before any read).
    """

    material = context.material
    thread = context.thread
    if material is not None and thread is not None:
        require_thread_scope(
            thread,
            document_id=material.document_id,
            learning_unit_id=material.learning_unit_id,
            note_id=None,
        )
    document_id: str | None = None
    learning_unit_id: str | None = None
    content_revision_id: str | None = None
    if material is not None:
        document_id = material.document_id
        learning_unit_id = material.learning_unit_id
        content_revision_id = material.content_revision_id
    elif thread is not None and isinstance(thread.source, Mapping):
        document_id = text_value(thread.source.get("documentId"))
        learning_unit_id = text_value(thread.source.get("learningUnitId"))
        content_revision_id = text_value(thread.source.get("contentRevisionId"))
    objective_ids: set[str] = set()
    objective_version_ids: set[str] = set()
    construct_families: set[str] = set()
    goal = context.goal
    if goal is not None:
        with closing(get_readonly_connection(db_path)) as conn:
            for goal_version in goal_objective_repository.list_goal_versions(
                conn, goal.id
            ):
                for binding in goal_objective_repository.get_goal_bindings(
                    conn, str(goal_version["id"])
                ):
                    objective_ids.add(str(binding["objective_id"]))
                    objective_version_ids.add(str(binding["objective_version_id"]))
                    version = goal_objective_repository.get_objective_version(
                        conn, str(binding["objective_version_id"])
                    )
                    if version is not None:
                        construct_families.add(str(version["construct_family"]))
    return RecallScope(
        goal_id=None if goal is None else goal.id,
        objective_ids=frozenset(objective_ids),
        objective_version_ids=frozenset(objective_version_ids),
        construct_families=frozenset(construct_families),
        document_id=document_id,
        learning_unit_id=learning_unit_id,
        content_revision_id=content_revision_id,
        study_thread_id=None if thread is None else thread.id,
    )


# ---------------------------------------------------------------------------
# Rows read from the existing owners
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class RecallRow:
    """One unadmitted candidate: what was read, before any rule ran."""

    kind: str
    domain: str
    id: str
    scope: dict[str, object]
    occurred_on: str | None
    summary: str
    owner: str
    construct_family: str | None = None
    source_state: str = SOURCE_STATE_READY
    version_no: int | None = None


def read_rows(
    context: LearningContext,
    scope: RecallScope,
    *,
    db_path: Path | str,
    granted_refs: frozenset[str] = frozenset(),
    revoked_refs: frozenset[str] = frozenset(),
) -> list[RecallRow]:
    """Every row this run is allowed to *look at*, from the tables that own it.

    Bounded reads: the run's own document/unit rows, threads bound to that
    unit, its document's review tasks, one snapshot window of thread rows
    admitted only on the run's objective lineage, and the exact source refs
    granted for this scope. Rows outside that scope are rejected before any
    candidate is built and only increment internal counters that never reach
    the wire (R4/R6). Revoked refs are filtered before admission; history stays.
    """

    rows: list[RecallRow] = []
    with closing(get_readonly_connection(db_path)) as conn:
        if scope.document_id and scope.learning_unit_id:
            rows.extend(_weakness_rows(conn, scope))
            rows.extend(_attempt_rows(conn, scope))
            rows.extend(_unit_thread_rows(conn, scope))
        if scope.objective_ids or scope.objective_version_ids:
            rows.extend(_lineage_thread_rows(conn, scope, seen=scope.study_thread_id))
        if scope.document_id:
            rows.extend(_review_task_rows(conn, scope, db_path=db_path))
        seen = {f"{row.domain}:{row.id}" for row in rows}
        extra = sorted(
            ref
            for ref in granted_refs
            if ref not in revoked_refs and ref not in seen
        )
        if extra:
            rows.extend(_granted_rows(conn, extra))
    return [
        row
        for row in rows
        if f"{row.domain}:{row.id}" not in revoked_refs
    ]


def _unit_row(conn: sqlite3.Connection, unit_id: str, document_id: str):
    row = storage_repositories.get_learning_unit(conn, unit_id)
    if row is None or str(row["document_id"]) != document_id:
        return None
    return row


def _unit_state(conn: sqlite3.Connection, unit_id: str, document_id: str) -> tuple[str, str | None]:
    """``(sourceState, contentRevisionId)`` for one unit, from the owner's rows."""

    document = storage_repositories.get_document(conn, document_id)
    unit = _unit_row(conn, unit_id, document_id)
    if document is None or unit is None:
        return SOURCE_STATE_MISSING, None
    revision = text_value(unit["content_revision_id"])
    current = text_value(document["current_content_revision_id"])
    if revision is None or current is None:
        return SOURCE_STATE_MISSING, revision
    if revision != current:
        return SOURCE_STATE_SUPERSEDED, revision
    return SOURCE_STATE_READY, revision


def _normalize(value: object) -> str:
    text = text_value(value) or ""
    return "".join(text.split()).casefold()


def _weakness_rows(conn: sqlite3.Connection, scope: RecallScope) -> list[RecallRow]:
    """Weaknesses of the document; the run's unit may recur, others are refused.

    ``list_weakness_items`` (not the current-revision variant) is used on purpose:
    a row whose unit revision is no longer current must be *reported* as
    superseded (R5), not silently missing from the window.
    """

    rows = storage_repositories.list_weakness_items(conn, str(scope.document_id))
    counts: dict[str, int] = {}
    for row in rows:
        if str(row["learning_unit_id"]) != scope.learning_unit_id:
            continue
        key = _normalize(row["concept"]) or _normalize(row["missing_point"])
        if key:
            counts[key] = counts.get(key, 0) + 1
    result: list[RecallRow] = []
    # One candidate per repeated concept: P2 is one teaching input, and two rows
    # of the same concept are the same fact counted twice, not two candidates.
    repeated: dict[str, object] = {}
    for row in rows:
        if str(row["learning_unit_id"]) != scope.learning_unit_id:
            continue
        concept_key = _normalize(row["concept"]) or _normalize(row["missing_point"])
        if concept_key and counts.get(concept_key, 0) >= 2:
            previous = repeated.get(concept_key)
            # The oldest surviving row for that concept represents it, tie-broken
            # by id: the choice must be stable across calls (§4.5), and "when did
            # this start" is the honest anchor for a recurrence.
            if previous is None or (str(row["created_at"]), str(row["id"])) < (
                str(previous["created_at"]),
                str(previous["id"]),
            ):
                repeated[concept_key] = row
    questions: dict[str, object] = {}
    for row in rows:
        unit_id = str(row["learning_unit_id"])
        state, revision = _unit_state(conn, unit_id, str(scope.document_id))
        unit = _unit_row(conn, unit_id, str(scope.document_id))
        raw_concept = text_value(row["concept"]) or ""
        raw_missing = text_value(row["missing_point"]) or ""
        question_id = str(row["question_id"] or "")
        if question_id not in questions:
            questions[question_id] = (
                storage_repositories.get_question(conn, question_id)
                if question_id
                else None
            )
        points, _ = display_verdict_texts(
            questions[question_id],
            missing_points=[raw_missing],
            error_reason=row["error_reason"],
        )
        missing = (points[0] if points else "") or raw_missing
        concept = raw_concept or missing
        concept_key = _normalize(raw_concept) or _normalize(raw_missing)
        repeats = counts.get(concept_key, 0) >= 2
        if repeats and repeated.get(concept_key) is not row:
            continue
        unit_title = "" if unit is None else str(unit["title"] or "")
        if repeats:
            kind = KIND_WEAKNESS_RECURRENCE
            count = counts[_normalize(raw_concept) or _normalize(raw_missing)]
            summary = (
                f"《{unit_title}》里「{clip_text(concept, 80)}」这个点此前 "
                f"{count} 次都没有答到。"
            )
        else:
            kind = KIND_SAME_MATERIAL_EVIDENCE
            summary = (
                f"《{unit_title}》里「{clip_text(concept, 80)}」此前有一次作答没答到："
                f"{clip_text(missing, 100)}"
            )
        result.append(
            RecallRow(
                kind=kind,
                domain=DOMAIN_WEAKNESS,
                id=str(row["id"]),
                scope={
                    "documentId": str(row["document_id"]),
                    "learningUnitId": unit_id,
                    "contentRevisionId": revision,
                    "unfinished": False,
                },
                occurred_on=text_value(row["created_at"]),
                summary=clip_text(summary, MAX_THREAD_QUOTE_CHARS),
                owner=OWNER_WEAKNESS,
                source_state=state,
            )
        )
    return result


def _attempt_rows(conn: sqlite3.Connection, scope: RecallScope) -> list[RecallRow]:
    """The unit's own answer history, one row per attempt, verbatim never sent."""

    state, revision = _unit_state(
        conn, str(scope.learning_unit_id), str(scope.document_id)
    )
    unit = _unit_row(conn, str(scope.learning_unit_id), str(scope.document_id))
    unit_title = "" if unit is None else str(unit["title"] or "")
    result: list[RecallRow] = []
    for question in storage_repositories.list_questions(conn, str(scope.learning_unit_id)):
        for attempt in storage_repositories.list_answer_attempts(
            conn, str(question["id"])
        ):
            result.append(
                RecallRow(
                    kind=KIND_SAME_MATERIAL_EVIDENCE,
                    domain=DOMAIN_ATTEMPT,
                    id=str(attempt["id"]),
                    scope={
                        "documentId": str(scope.document_id),
                        "learningUnitId": str(scope.learning_unit_id),
                        "contentRevisionId": revision,
                        "unfinished": False,
                    },
                    occurred_on=text_value(attempt["created_at"]),
                    summary=clip_text(
                        f"《{unit_title}》中的一道题此前作答结果为 {attempt['result']}，"
                        "原文没有发送。",
                        MAX_THREAD_QUOTE_CHARS,
                    ),
                    owner=OWNER_ATTEMPT,
                    source_state=state,
                )
            )
    return result


def _review_task_rows(
    conn: sqlite3.Connection, scope: RecallScope, *, db_path: Path | str
) -> list[RecallRow]:
    """Non-terminal review tasks of the document (K4 = the action is unfinished)."""

    completed = review_task_service.VALIDATED
    tasks = review_task_service.list_review_tasks_for_document(
        str(scope.document_id), db_path=db_path
    )
    result: list[RecallRow] = []
    for task in tasks:
        if task.status == completed:
            continue
        state, revision = _unit_state(conn, task.learning_unit_id, task.document_id)
        question = storage_repositories.get_question(conn, task.question_id)
        objective_version_id = (
            None if question is None else text_value(question["objective_version_id"])
        )
        objective_id: str | None = None
        family: str | None = None
        if objective_version_id is not None:
            version = goal_objective_repository.get_objective_version(
                conn, objective_version_id
            )
            if version is not None:
                objective_id = str(version["objective_id"])
                family = str(version["construct_family"])
        result.append(
            RecallRow(
                kind=KIND_PENDING_ACTION,
                domain=DOMAIN_REVIEW_TASK,
                id=task.id,
                scope={
                    "documentId": task.document_id,
                    "learningUnitId": task.learning_unit_id,
                    "contentRevisionId": revision,
                    "objectiveId": objective_id,
                    "objectiveVersionId": objective_version_id,
                    "unfinished": True,
                },
                occurred_on=text_value(task.created_at),
                summary=clip_text(
                    f"《{task.learning_unit_title}》还有一条未完成的复习动作"
                    f"（{task.status}），此前没有做完。",
                    MAX_THREAD_QUOTE_CHARS,
                ),
                owner=OWNER_REVIEW_TASK,
                construct_family=family,
                source_state=state,
            )
        )
    return result


def _unit_thread_rows(conn: sqlite3.Connection, scope: RecallScope) -> list[RecallRow]:
    """Other threads on the *same* unit that carry an unfinished next action."""

    rows = study_thread_repository.find_threads_for_unit(
        conn,
        document_id=str(scope.document_id),
        learning_unit_id=str(scope.learning_unit_id),
    )
    state, revision = _unit_state(
        conn, str(scope.learning_unit_id), str(scope.document_id)
    )
    result: list[RecallRow] = []
    for row in rows:
        thread_id = str(row["id"])
        if thread_id == scope.study_thread_id:
            # The run's own thread's next action is already in the prompt; it is
            # not a memory of an earlier one.
            continue
        next_action = text_value(row["next_action"])
        if next_action is None:
            continue
        result.append(
            _thread_row(
                thread_id=thread_id,
                scope={
                    "documentId": str(scope.document_id),
                    "learningUnitId": str(scope.learning_unit_id),
                    "contentRevisionId": revision,
                    "studyThreadId": thread_id,
                    "unfinished": True,
                },
                next_action=next_action,
                occurred_on=text_value(row["updated_at"]),
                state=state,
            )
        )
    return result


def _lineage_thread_rows(
    conn: sqlite3.Connection, scope: RecallScope, *, seen: str | None
) -> list[RecallRow]:
    """Threads bound to an Objective version of the run's own goal lineage (K3)."""

    result: list[RecallRow] = []
    for row in study_thread_repository.list_threads(
        conn, limit=SNAPSHOT_READ_WINDOW
    ):
        thread_id = str(row["id"])
        if thread_id == seen:
            continue
        next_action = text_value(row["next_action"])
        if next_action is None:
            continue
        version_id = text_value(row["objective_version_id"])
        if version_id is None:
            continue
        version = goal_objective_repository.get_objective_version(conn, version_id)
        if version is None:
            continue
        source = decode_source_json(row["source_json"])
        state, revision = (
            _unit_state(conn, str(source["learningUnitId"]), str(source["documentId"]))
            if source and source.get("learningUnitId") and source.get("documentId")
            else (SOURCE_STATE_READY, None)
        )
        result.append(
            _thread_row(
                thread_id=thread_id,
                scope={
                    "documentId": None if not source else source.get("documentId"),
                    "learningUnitId": None if not source else source.get("learningUnitId"),
                    "contentRevisionId": revision,
                    "objectiveId": str(version["objective_id"]),
                    "objectiveVersionId": version_id,
                    "studyThreadId": thread_id,
                    "unfinished": True,
                },
                next_action=next_action,
                occurred_on=text_value(row["updated_at"]),
                state=state,
                construct_family=str(version["construct_family"]),
                version_no=int_value(version["version_no"]),
            )
        )
    return result


def _thread_row(
    *,
    thread_id: str,
    scope: dict[str, object],
    next_action: str,
    occurred_on: str | None,
    state: str,
    construct_family: str | None = None,
    version_no: int | None = None,
) -> RecallRow:
    return RecallRow(
        kind=KIND_PENDING_ACTION,
        domain=DOMAIN_THREAD,
        id=thread_id,
        scope=scope,
        occurred_on=occurred_on,
        summary=clip_text(f"同一范围里还有一件没做完的下一步：{next_action}", MAX_THREAD_QUOTE_CHARS),
        owner=OWNER_THREAD,
        construct_family=construct_family,
        source_state=state,
        version_no=version_no,
    )



def source_ref_exists(
    domain: str, identifier: str, *, db_path: Path | str
) -> bool:
    """Whether one grantable source row exists, read-only through its owner.

    A storage failure is not "does not exist": it maps onto the same 503
    contract as every other reader behind the snapshot, never a bare 500.
    """

    try:
        with closing(get_readonly_connection(db_path)) as conn:
            if domain == DOMAIN_WEAKNESS:
                row = storage_repositories.get_weakness_item(conn, identifier)
                return row is not None
            if domain == DOMAIN_ATTEMPT:
                row = storage_repositories.get_answer_attempt(conn, identifier)
                return row is not None
            if domain == DOMAIN_REVIEW_TASK:
                row = storage_repositories.get_review_task(conn, identifier)
                return row is not None
            if domain == DOMAIN_THREAD:
                row = study_thread_repository.get_thread(conn, identifier)
                return row is not None
    except sqlite3.Error as exc:
        raise ContextSourceUnavailable(
            "读取记忆来源失败，本次请求没有发送。",
            detail={
                "reason": "recall_source_exists_unavailable",
                "error": type(exc).__name__,
            },
        ) from exc
    return False


def _granted_rows(
    conn: sqlite3.Connection, refs: list[str]
) -> list[RecallRow]:
    """Project only the exact rows the user granted for this run scope."""

    result: list[RecallRow] = []
    for ref in refs:
        domain, separator, identifier = ref.partition(":")
        if not separator or not domain or not identifier:
            continue
        row = _granted_row(conn, domain, identifier)
        if row is not None:
            result.append(row)
    return result


def _granted_row(
    conn: sqlite3.Connection, domain: str, identifier: str
) -> RecallRow | None:
    if domain == DOMAIN_WEAKNESS:
        row = storage_repositories.get_weakness_item(conn, identifier)
        if row is None:
            return None
        document_id = str(row["document_id"])
        unit_id = str(row["learning_unit_id"])
        state, revision = _unit_state(conn, unit_id, document_id)
        unit = _unit_row(conn, unit_id, document_id)
        question_id = str(row["question_id"] or "")
        question = (
            storage_repositories.get_question(conn, question_id)
            if question_id
            else None
        )
        raw_concept = text_value(row["concept"]) or ""
        raw_missing = text_value(row["missing_point"]) or ""
        points, _ = display_verdict_texts(
            question, missing_points=[raw_missing], error_reason=row["error_reason"]
        )
        missing = (points[0] if points else "") or raw_missing
        concept = raw_concept or missing
        unit_title = "" if unit is None else str(unit["title"] or "")
        summary = (
            f"《{unit_title}》里「{clip_text(concept, 80)}」此前有一次作答没答到："
            f"{clip_text(missing, 100)}"
        )
        return RecallRow(
            kind=KIND_SAME_MATERIAL_EVIDENCE,
            domain=DOMAIN_WEAKNESS,
            id=str(row["id"]),
            scope={
                "documentId": document_id,
                "learningUnitId": unit_id,
                "contentRevisionId": revision,
                "unfinished": False,
            },
            occurred_on=text_value(row["created_at"]),
            summary=clip_text(summary, MAX_THREAD_QUOTE_CHARS),
            owner=OWNER_WEAKNESS,
            source_state=state,
        )
    if domain == DOMAIN_ATTEMPT:
        attempt = storage_repositories.get_answer_attempt(conn, identifier)
        if attempt is None:
            return None
        question = storage_repositories.get_question(conn, str(attempt["question_id"]))
        if question is None:
            return None
        unit_id = str(question["learning_unit_id"])
        unit = storage_repositories.get_learning_unit(conn, unit_id)
        if unit is None:
            return None
        document_id = str(unit["document_id"])
        state, revision = _unit_state(conn, unit_id, document_id)
        unit_title = str(unit["title"] or "")
        return RecallRow(
            kind=KIND_SAME_MATERIAL_EVIDENCE,
            domain=DOMAIN_ATTEMPT,
            id=str(attempt["id"]),
            scope={
                "documentId": document_id,
                "learningUnitId": unit_id,
                "contentRevisionId": revision,
                "unfinished": False,
            },
            occurred_on=text_value(attempt["created_at"]),
            summary=clip_text(
                f"《{unit_title}》中的一道题此前作答结果为 {attempt['result']}，"
                "原文没有发送。",
                MAX_THREAD_QUOTE_CHARS,
            ),
            owner=OWNER_ATTEMPT,
            source_state=state,
        )
    if domain == DOMAIN_REVIEW_TASK:
        task = storage_repositories.get_review_task(conn, identifier)
        if task is None or str(task["status"]) == review_task_service.VALIDATED:
            return None
        document_id = str(task["document_id"])
        unit_id = str(task["learning_unit_id"])
        state, revision = _unit_state(conn, unit_id, document_id)
        unit = _unit_row(conn, unit_id, document_id)
        question = storage_repositories.get_question(conn, str(task["question_id"]))
        objective_version_id = (
            None if question is None else text_value(question["objective_version_id"])
        )
        objective_id: str | None = None
        family: str | None = None
        if objective_version_id is not None:
            version = goal_objective_repository.get_objective_version(
                conn, objective_version_id
            )
            if version is not None:
                objective_id = str(version["objective_id"])
                family = str(version["construct_family"])
        unit_title = "" if unit is None else str(unit["title"] or "")
        return RecallRow(
            kind=KIND_PENDING_ACTION,
            domain=DOMAIN_REVIEW_TASK,
            id=str(task["id"]),
            scope={
                "documentId": document_id,
                "learningUnitId": unit_id,
                "contentRevisionId": revision,
                "objectiveId": objective_id,
                "objectiveVersionId": objective_version_id,
                "unfinished": True,
            },
            occurred_on=text_value(task["created_at"]),
            summary=clip_text(
                f"《{unit_title}》还有一条未完成的复习动作"
                f"（{task['status']}），此前没有做完。",
                MAX_THREAD_QUOTE_CHARS,
            ),
            owner=OWNER_REVIEW_TASK,
            construct_family=family,
            source_state=state,
        )
    if domain == DOMAIN_THREAD:
        row = study_thread_repository.get_thread(conn, identifier)
        if row is None:
            return None
        next_action = text_value(row["next_action"])
        if next_action is None:
            return None
        source = decode_source_json(row["source_json"])
        if source and source.get("documentId") and source.get("learningUnitId"):
            state, revision = _unit_state(
                conn, str(source["learningUnitId"]), str(source["documentId"])
            )
        else:
            state, revision = SOURCE_STATE_READY, None
        objective_version_id = text_value(row["objective_version_id"])
        version = (
            None
            if objective_version_id is None
            else goal_objective_repository.get_objective_version(
                conn, objective_version_id
            )
        )
        return _thread_row(
            thread_id=str(row["id"]),
            scope={
                "documentId": None if not source else source.get("documentId"),
                "learningUnitId": None if not source else source.get("learningUnitId"),
                "contentRevisionId": revision,
                "objectiveId": (
                    None if version is None else str(version["objective_id"])
                ),
                "objectiveVersionId": objective_version_id,
                "studyThreadId": str(row["id"]),
                "unfinished": True,
            },
            next_action=next_action,
            occurred_on=text_value(row["updated_at"]),
            state=state,
            construct_family=(
                None if version is None else str(version["construct_family"])
            ),
            version_no=None if version is None else int_value(version["version_no"]),
        )
    return None


__all__ = [
    "RecallRow",
    "RecallScope",
    "clip_text",
    "decode_source_json",
    "int_value",
    "read_rows",
    "scope_from_context",
    "source_ref_exists",
    "text_value",
]
