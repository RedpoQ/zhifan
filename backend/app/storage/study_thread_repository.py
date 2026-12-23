"""Row-level storage for study threads, their history, challenges and receipts.

Ownership (docs/architecture/STUDY_THREAD_V1_HANDOFF.md): this module owns the
SQL for the four tables created by ``migrations/m0020_study_threads.py``. Like
every module in ``app/storage`` it receives an open connection and never
commits, rolls back, begins a transaction, or opens its own (G8); it never
imports ``app.services`` (G1).

Deliberate boundaries:

* this module stores and returns rows. Deciding what a command means, whether a
  write is a replay, how a revision conflict is reported and which Review /
  Note / Conversation entry performs a related write is
  ``app/services/study_thread_service.py``;
* **no row is ever deleted here.** Threads are soft-deleted through
  ``deleted_at``; checkpoints are append-only at the schema level, so this
  module deliberately exposes no ``update_checkpoint`` / ``delete_checkpoint``;
* every thread mutation of editable content carries ``revision`` in its
  ``WHERE`` clause, so a stale writer cannot slip a change in between its read
  and its write. The caller sees ``rowcount == 0`` and reports
  ``REVISION_CONFLICT``. The one exception is the Objective binding
  (``bind_objective_version``): it is a pointer to the version the learner just
  sealed, not editable content, and it is written in the same transaction that
  seals that version;
* the challenge binding (thread, session, prompt) is immutable; only ``state``
  and ``updated_at`` move, and only along the transitions the caller allows.
"""
from __future__ import annotations

import sqlite3


class UnsetType:
    __slots__ = ()


#: Marker for "the caller did not mention this column". ``None`` means "clear".
UNSET = UnsetType()


def _set_clause(column: str, value: object, assignments: list[str], params: list[object]) -> None:
    if value is UNSET:
        return
    assignments.append(f"{column} = ?")
    params.append(value)


# ---------------------------------------------------------------------------
# study_threads
# ---------------------------------------------------------------------------


def get_thread(
    conn: sqlite3.Connection, thread_id: str, *, include_deleted: bool = False
) -> sqlite3.Row | None:
    """One thread by id. A soft-deleted row is hidden unless asked for."""
    sql = "SELECT * FROM study_threads WHERE id = ?"
    if not include_deleted:
        sql += " AND deleted_at IS NULL"
    return conn.execute(sql + ";", (thread_id,)).fetchone()


def insert_thread(
    conn: sqlite3.Connection,
    *,
    id: str,
    title: str | None,
    problem_statement: str,
    revision: int,
    source_json: str | None,
    note_id: str | None,
    conversation_id: str | None,
    checkpoint_summary: str | None,
    next_action: str | None,
    created_at: str,
    updated_at: str,
    review_session_id: str | None = None,
    deleted_at: str | None = None,
    explicit_start: bool = False,
) -> None:
    explicit_column = ", explicit_start" if explicit_start else ""
    explicit_value = ", 1" if explicit_start else ""
    conn.execute(
        f"""
        INSERT INTO study_threads (
          id, title, problem_statement, checkpoint_summary, next_action,
          revision, source_json, note_id, conversation_id, review_session_id,
          deleted_at, created_at, updated_at{explicit_column}
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?{explicit_value});
        """,
        (
            id, title, problem_statement, checkpoint_summary, next_action,
            revision, source_json, note_id, conversation_id, review_session_id,
            deleted_at, created_at, updated_at,
        ),
    )


def update_thread(
    conn: sqlite3.Connection,
    *,
    thread_id: str,
    expected_revision: int,
    updated_at: str,
    title: object = UNSET,
    problem_statement: object = UNSET,
    checkpoint_summary: object = UNSET,
    next_action: object = UNSET,
    source_json: object = UNSET,
    note_id: object = UNSET,
    conversation_id: object = UNSET,
    review_session_id: object = UNSET,
    deleted_at: object = UNSET,
    clear_source: bool = False,
    clear_note: bool = False,
) -> int:
    """Apply the caller's final values, only at ``expected_revision``.

    Omitted (``UNSET``) means "leave unchanged"; explicit ``None`` means "clear
    to NULL". ``clear_source`` / ``clear_note`` are accepted as the explicit
    spelling of clearing the source location or detaching the artifact note.

    Returns the number of updated rows. ``0`` means the thread moved, was
    soft-deleted, or the caller's revision was stale; the caller must report a
    conflict instead of pretending the write happened.
    """
    assignments: list[str] = []
    params: list[object] = []

    _set_clause("title", title, assignments, params)
    _set_clause("problem_statement", problem_statement, assignments, params)
    _set_clause("checkpoint_summary", checkpoint_summary, assignments, params)
    _set_clause("next_action", next_action, assignments, params)
    _set_clause("source_json", None if clear_source else source_json, assignments, params)
    _set_clause("note_id", None if clear_note else note_id, assignments, params)
    _set_clause("conversation_id", conversation_id, assignments, params)
    _set_clause("review_session_id", review_session_id, assignments, params)
    _set_clause("deleted_at", deleted_at, assignments, params)

    assignments.append("revision = revision + 1")
    assignments.append("updated_at = ?")
    params.append(updated_at)
    params.extend([thread_id, expected_revision])

    cursor = conn.execute(
        f"UPDATE study_threads SET {', '.join(assignments)}"
        " WHERE id = ? AND revision = ? AND deleted_at IS NULL;",
        params,
    )
    return cursor.rowcount


def bind_objective_version(
    conn: sqlite3.Connection,
    *,
    thread_id: str,
    objective_version_id: str,
    updated_at: str,
) -> int:
    """Point this thread at one sealed Objective version.

    The binding is the last version the learner sealed *in this thread*, so it is
    written without ``expected_revision`` and without bumping ``revision``: it is
    not part of the revision-guarded editable content (title, source, note, next
    action), and a stale editor must not be told it conflicts when the learner
    sealed a goal in another tab. ``updated_at`` moves because it is a real
    touch of the thread.

    Returns the number of updated rows; ``0`` means the thread does not exist or
    was soft-deleted, and the caller reports ``RESOURCE_NOT_FOUND``.
    """
    cursor = conn.execute(
        "UPDATE study_threads SET objective_version_id = ?, updated_at = ?"
        " WHERE id = ? AND deleted_at IS NULL;",
        (objective_version_id, updated_at, thread_id),
    )
    return cursor.rowcount


def list_threads(
    conn: sqlite3.Connection,
    *,
    limit: int = 50,
    before_updated_at: str | None = None,
    before_id: str | None = None,
    include_deleted: bool = False,
) -> list[sqlite3.Row]:
    """Newest first, stable by id, keyset-paged by ``(updated_at, id)``.

    The cursor is strictly "after" the row the client already has:
    ``updated_at < cursor`` or (equal and ``id < cursor_id``), which is exact
    even when several threads share one timestamp.
    """
    clauses: list[str] = []
    params: list[object] = []
    if not include_deleted:
        clauses.append("deleted_at IS NULL")
    if before_updated_at is not None:
        if before_id is None:
            clauses.append("updated_at < ?")
            params.append(before_updated_at)
        else:
            clauses.append("(updated_at < ? OR (updated_at = ? AND id < ?))")
            params.extend([before_updated_at, before_updated_at, before_id])
    where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    params.append(int(limit))
    return list(
        conn.execute(
            "SELECT * FROM study_threads"
            f"{where} ORDER BY updated_at DESC, id DESC LIMIT ?;",
            params,
        )
    )


def list_live_threads(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    """Every non-deleted thread, stable by id, for read-only projections."""
    return list(
        conn.execute(
            "SELECT * FROM study_threads WHERE deleted_at IS NULL ORDER BY id ASC;"
        )
    )


def get_current_unit_thread(
    conn: sqlite3.Connection, *, document_id: str, learning_unit_id: str
) -> sqlite3.Row | None:
    return conn.execute(
        """
        SELECT t.* FROM study_thread_current_bindings AS binding
        JOIN study_threads AS t ON t.id = binding.thread_id
        WHERE binding.document_id = ? AND binding.learning_unit_id = ?
        """,
        (document_id, learning_unit_id),
    ).fetchone()


def revision_is_locatable(
    conn: sqlite3.Connection,
    *,
    document_id: str,
    learning_unit_id: str,
    content_revision_id: str | None,
) -> bool:
    """Whether a material pointer still names a revision this document can read.

    ``study_thread_locatable_revisions`` (m0580) is the one owner of that rule:
    it states, per material unit, the revision a pointer to it may still name —
    the unit's own retained revision (#414 keeps it readable after reprocessing),
    or the document's own when the unit names none — plus whether that revision is
    also the document's, which is what lets a pointer stored before revisions
    existed be re-anchored. The same view backs ``study_thread_ready_bindings``,
    so a thread a reader can open and the thread a unit's current binding picks
    cannot disagree.

    Callers pass the pointer they hold — a stored one or the one they are about
    to freeze — and add only their own paragraph check, which is a separate fact
    (the chunk row and the unit's ``source_refs``), not a second copy of this.
    """
    return conn.execute(
        "SELECT 1 FROM study_thread_locatable_revisions"
        " WHERE document_id IS ? AND learning_unit_id IS ?"
        " AND (content_revision_id IS ? OR (? IS NULL AND names_document_revision = 1))",
        (document_id, learning_unit_id, content_revision_id, content_revision_id),
    ).fetchone() is not None


def find_threads_for_unit(
    conn: sqlite3.Connection,
    *,
    document_id: str,
    learning_unit_id: str,
) -> list[sqlite3.Row]:
    """Live threads whose stored pointer names exactly this document and unit.

    A targeted lookup, not a dedupe sweep: the returned rows are candidates, and
    deciding whether a binding is still current belongs to the service. Oldest
    first, so a reuse lands on the unit's original thread rather than on the most
    recently touched one.
    """
    return list(
        conn.execute(
            "SELECT * FROM study_threads"
            " WHERE deleted_at IS NULL"
            " AND json_extract(source_json, '$.documentId') = ?"
            " AND json_extract(source_json, '$.learningUnitId') = ?"
            " ORDER BY created_at ASC, id ASC;",
            (document_id, learning_unit_id),
        )
    )


def thread_id_for_review_session(
    conn: sqlite3.Connection, review_session_id: str
) -> str | None:
    """The live thread page that owns this review session, if any.

    Two pointers can name one session: the thread's own ``review_session_id``
    and a challenge inside it (``study_thread_challenges.review_session_id``),
    which is the session a thread's manual check schedule is usually written
    against. The thread's own pointer wins, so a desk row returns to the thread
    that started the work rather than to the newest challenge that referenced
    the same session.

    This is a reverse read of the bindings, not a second authority over them:
    both columns stay the fact, and nothing is written here.
    """
    row = conn.execute(
        "SELECT id AS thread_id FROM study_threads"
        " WHERE deleted_at IS NULL AND review_session_id = ?"
        " UNION ALL "
        "SELECT t.id AS thread_id FROM study_thread_challenges c"
        " JOIN study_threads t ON t.id = c.thread_id"
        " WHERE t.deleted_at IS NULL AND c.review_session_id = ?"
        " LIMIT 1;",
        (review_session_id, review_session_id),
    ).fetchone()
    return None if row is None else str(row["thread_id"])


def list_threads_for_notes(
    conn: sqlite3.Connection, note_ids: list[str]
) -> dict[str, dict[str, str]]:
    """Return the newest live study thread bound to each note id."""
    ids = [item for item in dict.fromkeys(note_ids) if item]
    if not ids:
        return {}
    placeholders = ",".join("?" for _ in ids)
    rows = conn.execute(
        "SELECT id, note_id, title, problem_statement FROM study_threads"
        f" WHERE deleted_at IS NULL AND note_id IN ({placeholders})"
        " ORDER BY updated_at DESC, id ASC;",
        tuple(ids),
    ).fetchall()
    result: dict[str, dict[str, str]] = {}
    for row in rows:
        note_id = str(row["note_id"])
        if note_id in result:
            continue
        label = (
            str(row["title"] or "").strip()
            or str(row["problem_statement"] or "").strip()
        )
        result[note_id] = {"id": str(row["id"]), "title": label}
    return result


# ---------------------------------------------------------------------------
# study_thread_checkpoints (append-only)
# ---------------------------------------------------------------------------


def next_checkpoint_sequence(conn: sqlite3.Connection, thread_id: str) -> int:
    row = conn.execute(
        "SELECT COALESCE(MAX(sequence), 0) + 1 FROM study_thread_checkpoints"
        " WHERE thread_id = ?;",
        (thread_id,),
    ).fetchone()
    return int(row[0])


def count_checkpoints(conn: sqlite3.Connection, thread_id: str) -> int:
    row = conn.execute(
        "SELECT COUNT(*) FROM study_thread_checkpoints WHERE thread_id = ?;",
        (thread_id,),
    ).fetchone()
    return int(row[0])


def insert_checkpoint(
    conn: sqlite3.Connection,
    *,
    id: str,
    thread_id: str,
    sequence: int,
    entry_kind: str,
    learner_quote: str | None,
    source_json: str | None,
    evidence_quote: str | None,
    checkpoint_summary: str | None,
    next_action: str | None,
    note_id: str | None,
    note_revision: int | None,
    review_session_id: str | None,
    prompt_id: str | None,
    response_id: str | None,
    created_at: str,
) -> None:
    conn.execute(
        """
        INSERT INTO study_thread_checkpoints (
          id, thread_id, sequence, entry_kind, learner_quote, source_json,
          evidence_quote, checkpoint_summary, next_action, note_id,
          note_revision, review_session_id, prompt_id, response_id, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
        """,
        (
            id, thread_id, sequence, entry_kind, learner_quote, source_json,
            evidence_quote, checkpoint_summary, next_action, note_id,
            note_revision, review_session_id, prompt_id, response_id, created_at,
        ),
    )


def get_checkpoint(conn: sqlite3.Connection, checkpoint_id: str) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM study_thread_checkpoints WHERE id = ?;", (checkpoint_id,)
    ).fetchone()


def list_checkpoints(
    conn: sqlite3.Connection, thread_id: str, *, limit: int | None = None
) -> list[sqlite3.Row]:
    """Newest confirmed step first. ``limit`` bounds the bundle projection."""
    sql = (
        "SELECT * FROM study_thread_checkpoints WHERE thread_id = ?"
        " ORDER BY sequence DESC"
    )
    params: list[object] = [thread_id]
    if limit is not None:
        sql += " LIMIT ?"
        params.append(int(limit))
    return list(conn.execute(sql + ";", params))


def latest_checkpoint(conn: sqlite3.Connection, thread_id: str) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM study_thread_checkpoints WHERE thread_id = ?"
        " ORDER BY sequence DESC LIMIT 1;",
        (thread_id,),
    ).fetchone()


def active_open_question(
    conn: sqlite3.Connection, thread_id: str, *, closing_command: str
) -> sqlite3.Row | None:
    """The thread's shelved question that has not been taken back to the mainline.

    A shelved question stays the thread's active question until a committed
    ``return_to_mainline`` command names the checkpoint that closed it. Recording
    any other checkpoint (an ordinary entry, a challenge result, a wrap-up) leaves
    it active, because the command receipts are the fact of the return, not which
    checkpoint happens to be the newest row.
    """
    return conn.execute(
        """
        SELECT * FROM study_thread_checkpoints
         WHERE thread_id = ?
           AND entry_kind = 'open_question'
           AND sequence > COALESCE((
             SELECT MAX(returned.sequence)
               FROM study_thread_receipts AS receipt
               JOIN study_thread_checkpoints AS returned
                 ON returned.thread_id = receipt.thread_id
                AND returned.id = json_extract(
                      receipt.result_json, '$.checkpoint.id'
                    )
              WHERE receipt.thread_id = ?
                AND receipt.command = ?
                AND returned.entry_kind = 'next_action'
           ), 0)
         ORDER BY sequence DESC
         LIMIT 1;
        """,
        (thread_id, thread_id, closing_command),
    ).fetchone()


# ---------------------------------------------------------------------------
# study_thread_challenges
# ---------------------------------------------------------------------------


def next_challenge_sequence(conn: sqlite3.Connection, thread_id: str) -> int:
    """The next 1-based challenge order for this thread.

    Timestamps are second-precision, so they cannot order two challenges started
    in the same tick; the explicit sequence is the durable "which came later".
    """
    row = conn.execute(
        "SELECT COALESCE(MAX(sequence), 0) + 1 FROM study_thread_challenges"
        " WHERE thread_id = ?;",
        (thread_id,),
    ).fetchone()
    return int(row[0])


def insert_challenge(
    conn: sqlite3.Connection,
    *,
    id: str,
    thread_id: str,
    review_session_id: str,
    prompt_id: str,
    sequence: int,
    mode: str,
    target_source_json: str | None,
    state: str,
    created_at: str,
    updated_at: str,
    practice_question_id: str | None = None,
    practice_instrument_json: str | None = None,
) -> None:
    conn.execute(
        """
        INSERT INTO study_thread_challenges (
          id, thread_id, review_session_id, prompt_id, sequence, mode,
          target_source_json, state, created_at, updated_at,
          practice_question_id, practice_instrument_json
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
        """,
        (
            id, thread_id, review_session_id, prompt_id, int(sequence), mode,
            target_source_json, state, created_at, updated_at,
            practice_question_id, practice_instrument_json,
        ),
    )


def get_challenge(conn: sqlite3.Connection, challenge_id: str) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM study_thread_challenges WHERE id = ?;", (challenge_id,)
    ).fetchone()


def get_challenge_by_prompt(
    conn: sqlite3.Connection, review_session_id: str, prompt_id: str
) -> sqlite3.Row | None:
    """The one challenge that names this prompt (``UNIQUE(session, prompt)``)."""
    return conn.execute(
        "SELECT * FROM study_thread_challenges"
        " WHERE review_session_id = ? AND prompt_id = ?;",
        (review_session_id, prompt_id),
    ).fetchone()


def find_challenge_by_prompt(
    conn: sqlite3.Connection, thread_id: str, prompt_id: str
) -> sqlite3.Row | None:
    """The challenge of *this thread* for a prompt; a foreign thread's is ignored."""
    return conn.execute(
        "SELECT * FROM study_thread_challenges"
        " WHERE thread_id = ? AND prompt_id = ?;",
        (thread_id, prompt_id),
    ).fetchone()


def find_active_challenge(
    conn: sqlite3.Connection, thread_id: str
) -> sqlite3.Row | None:
    """The thread's one open challenge, if any (``prepared`` or ``active``)."""
    return conn.execute(
        "SELECT * FROM study_thread_challenges"
        " WHERE thread_id = ? AND state IN ('prepared', 'active')"
        " ORDER BY sequence DESC LIMIT 1;",
        (thread_id,),
    ).fetchone()


def list_challenges(
    conn: sqlite3.Connection, thread_id: str, *, limit: int | None = None
) -> list[sqlite3.Row]:
    # Newest first by the per-thread sequence, never by a random UUID tiebreak.
    sql = (
        "SELECT * FROM study_thread_challenges WHERE thread_id = ?"
        " ORDER BY sequence DESC"
    )
    params: list[object] = [thread_id]
    if limit is not None:
        sql += " LIMIT ?"
        params.append(int(limit))
    return list(conn.execute(sql + ";", params))


def update_challenge_state(
    conn: sqlite3.Connection,
    *,
    challenge_id: str,
    from_state: str,
    to_state: str,
    updated_at: str,
    judgement_json: object = UNSET,
) -> int:
    """Move one challenge, only from the expected state.

    ``judgement_json`` is written in the same statement as the transition, so a
    submitted challenge can never exist without the verdict it was committed
    with (and a verdict can never appear on an open one). Omitted means "leave
    unchanged" (the unbound free-text path stores no verdict).

    Returns the number of updated rows; ``0`` means another writer already moved
    it (or the caller's state was stale) and the caller must report a conflict.
    """
    if judgement_json is UNSET:
        cursor = conn.execute(
            "UPDATE study_thread_challenges"
            " SET state = ?, updated_at = ?"
            " WHERE id = ? AND state = ?;",
            (to_state, updated_at, challenge_id, from_state),
        )
    else:
        cursor = conn.execute(
            "UPDATE study_thread_challenges"
            " SET state = ?, updated_at = ?, judgement_json = ?"
            " WHERE id = ? AND state = ?"
            "   AND judgement_json IS NULL;",
            (to_state, updated_at, judgement_json, challenge_id, from_state),
        )
    return cursor.rowcount


# ---------------------------------------------------------------------------
# study_thread_receipts
# ---------------------------------------------------------------------------


def find_active_pack_receipt(
    conn: sqlite3.Connection,
    *,
    thread_id: str,
    command: str,
    unit_id: str,
    content_revision_id: str,
    legacy_key: str,
    legacy_fingerprint: str,
    objective_version_id: str = "",
) -> sqlite3.Row | None:
    """Latest pack receipt that is still valid for the current target.

    This is a read-only cache primitive. The scope filter runs **before** the
    single-row limit, so a thread with any number of unrelated receipts (other
    chapters, other revisions, another Objective version) can never push the
    active pack out of a window.

    Two spellings are accepted, and old data stays readable as written:

    * receipts written since ``regenerate`` store ``unitId`` + ``contentRevisionId``
      beside the pack and match on that metadata; a pack for a sealed Objective
      version stores ``objectiveVersionId`` instead (#718), and the caller passes
      the spelling its own target uses (``""`` for the other one, since a missing
      or null JSON field never equals a string);
    * legacy content-addressed receipts store only ``pack`` and match solely at
      their own unique content key + fingerprint (the fingerprint already covers
      target + revision), so a legacy row can never masquerade as another chapter.

    ``rowid DESC`` is the append-only insert order. ``created_at`` is deliberately
    not used: it is wall-clock time and can go backwards after a clock
    adjustment, while rowid order is the durable "which was committed later".
    """
    return conn.execute(
        """
        SELECT * FROM study_thread_receipts
         WHERE thread_id = ?
           AND command = ?
           AND json_extract(result_json, '$.pack') IS NOT NULL
           AND (
             (
               json_extract(result_json, '$.unitId') = ?
               AND json_extract(result_json, '$.contentRevisionId') = ?
             )
             OR json_extract(result_json, '$.objectiveVersionId') = ?
             OR (
               idempotency_key = ?
               AND request_fingerprint = ?
             )
           )
         ORDER BY rowid DESC
         LIMIT 1;
        """,
        (
            thread_id,
            command,
            unit_id,
            content_revision_id,
            objective_version_id,
            legacy_key,
            legacy_fingerprint,
        ),
    ).fetchone()


def list_practice_pack_submission_receipts(
    conn: sqlite3.Connection, *, thread_id: str, item_ids: list[str]
) -> list[sqlite3.Row]:
    """Committed item submissions for one thread, in append order."""
    if not item_ids:
        return []
    placeholders = ", ".join("?" for _ in item_ids)
    return list(
        conn.execute(
            "SELECT result_json FROM study_thread_receipts"
            " WHERE thread_id = ? AND command = 'submit_practice_pack_item'"
            f" AND json_extract(result_json, '$.itemId') IN ({placeholders})"
            " ORDER BY rowid ASC;",
            (thread_id, *item_ids),
        )
    )


def list_pack_retest_variant_receipts(
    conn: sqlite3.Connection, *, thread_id: str, item_id: str
) -> list[sqlite3.Row]:
    """Committed retest variants for one pack item, in append order."""
    return list(
        conn.execute(
            "SELECT result_json FROM study_thread_receipts"
            " WHERE thread_id = ? AND command = 'generate_practice_pack_retest_variant'"
            " AND json_extract(result_json, '$.sourceItemId') = ?"
            " ORDER BY rowid ASC;",
            (thread_id, item_id),
        )
    )


def latest_thread_command_receipt(
    conn: sqlite3.Connection, thread_id: str, command: str
) -> sqlite3.Row | None:
    """One committed command in this thread, without paging through its transcript."""
    return conn.execute(
        "SELECT * FROM study_thread_receipts WHERE thread_id = ? AND command = ?"
        " ORDER BY rowid DESC LIMIT 1", (thread_id, command),
    ).fetchone()


def list_thread_receipt_results(
    conn: sqlite3.Connection, thread_id: str
) -> list[sqlite3.Row]:
    """Committed receipt results for one thread, in append order."""
    return list(
        conn.execute(
            "SELECT command, request_fingerprint, result_json, created_at"
            " FROM study_thread_receipts WHERE thread_id = ? ORDER BY rowid ASC;",
            (thread_id,),
        )
    )


def find_receipt(conn: sqlite3.Connection, idempotency_key: str) -> sqlite3.Row | None:
    """The receipt a retry replays, or ``None`` for a first attempt."""
    return conn.execute(
        "SELECT * FROM study_thread_receipts WHERE idempotency_key = ?;",
        (idempotency_key,),
    ).fetchone()


def insert_receipt(
    conn: sqlite3.Connection,
    *,
    idempotency_key: str,
    thread_id: str | None,
    command: str,
    request_fingerprint: str,
    result_json: str,
    created_at: str,
) -> None:
    """Record one committed command's answer, in the command's transaction.

    ``result_json`` is stored verbatim: comparing fingerprints and deciding that
    the same key with a different payload is ``IDEMPOTENCY_CONFLICT`` belongs to
    the service.
    """
    conn.execute(
        """
        INSERT INTO study_thread_receipts (
          idempotency_key, thread_id, command, request_fingerprint,
          result_json, created_at
        ) VALUES (?, ?, ?, ?, ?, ?);
        """,
        (
            idempotency_key, thread_id, command, request_fingerprint,
            result_json, created_at,
        ),
    )
