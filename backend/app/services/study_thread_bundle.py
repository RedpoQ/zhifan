"""Assemble a study-thread bundle from the thread and linked domain facts."""
from __future__ import annotations

import sqlite3
from collections.abc import Mapping
from typing import Any

from app.services import note_service
from app.services.study_thread_challenge_projection import (
    challenge_dict,
    challenge_is_answerable,
    latest_submission,
)
from app.services.study_thread_checkpoints import checkpoint_dict
from app.services.study_thread_common import load_json, now_iso, thread_dict
from app.services.study_thread_continuity import (
    COMMAND_RETURN_TO_MAINLINE,
    continuity_projection,
)
from app.services.study_thread_due_review import due_review_for_thread
from app.services.study_thread_pack_target import (
    committed_explainer_pack_receipt,
    explainer_context_for_connection,
)
from app.services.study_thread_scope import (
    SOURCE_KIND_DOCUMENT,
    source_kind,
    source_status,
)
from app.storage import explainer_session_repository, practice_pack_session_repository
from app.storage.review_session_repository import list_schedules
from app.storage.study_thread_repository import (
    active_open_question,
    count_checkpoints,
    find_active_challenge,
    list_checkpoints,
)


def _explainer_state(explainer: Any) -> dict[str, Any] | None:
    """The thread's explanation as a practice target, or ``None`` (#782).

    Ordinary practice is entry-able from an explanation alone, so the bundle
    states its identity and its source boundary: the same facts the pack command
    resolves, so "can this thread practise?" has one answer on both sides.
    """

    if explainer is None:
        return None
    return {
        "status": "ready",
        "artifactId": explainer.artifact_id,
        "revision": explainer.revision,
        "materialScope": explainer.material_scope,
    }


def _explainer_generation_state(
    conn: sqlite3.Connection, thread_id: str
) -> dict[str, Any] | None:
    """The explainer generation running for this thread, or ``None`` (#1228).

    A refresh throws away the panel's local knowledge but not the attempt: the row
    keeps saying ``running`` until its thread settles it. Publishing that fact with
    the bundle is what lets a re-mounted panel resume the *observation* of a
    generation it did not start, without a second request and, crucially, without
    starting one - a read never creates work a learner did not ask for (DEF-07).

    Only an in-flight attempt is reported. A finished one belongs to the normal
    explanation read, which already carries what published; repeating it here would
    make every mount re-read a body nobody changed.
    """
    row = explainer_session_repository.running_for_binding(
        conn, learning_unit_id=None, study_thread_id=thread_id
    )
    if row is None:
        return None
    return {
        "sessionId": row["id"],
        "state": row["state"],
        "forceInteractive": bool(row["force_interactive"]),
        "regenerate": bool(row["regenerate"]),
        "startedAt": row["created_at"],
    }


def _pack_generation_state(
    conn: sqlite3.Connection, thread_id: str
) -> dict[str, Any] | None:
    """The pack generation running for this thread, or ``None`` (#1229).

    A refresh throws away the pane's local phase but not the attempt: the row keeps
    saying ``running`` until its own request settles it. Publishing that fact with
    the bundle is what lets a re-mounted pane resume the *observation* of a
    generation it did not start, without a second request and without starting one
    - a read never creates work a learner did not ask for (DEF-07).

    Only an in-flight attempt is reported. A finished one belongs to the normal
    pack read, which already carries what committed.
    """
    row = practice_pack_session_repository.running_for_thread(conn, thread_id)
    if row is None:
        return None
    return {
        "sessionId": row["id"],
        "state": row["state"],
        "regenerate": bool(row["regenerate"]),
        "focusHint": row["focus_hint"],
        "startedAt": row["created_at"],
    }


def _pending_challenge(conn: sqlite3.Connection, thread_id: str) -> sqlite3.Row | None:
    """The thread's open challenge when it is a real question, else ``None`` (#782).

    A challenge whose prompt is not a question is not a pending question: an old
    model challenge stored whatever string the model returned, a refusal included.
    Reads withhold it; the next write that looks at the slot retires it.
    """

    active = find_active_challenge(conn, thread_id)
    if active is None or challenge_is_answerable(conn, active):
        return active
    return None


def _learning_unit_mounts(source: Any) -> list[dict[str, Any]]:
    if source_kind(source) != SOURCE_KIND_DOCUMENT:
        return []
    document_id = source.get("documentId")
    unit_id = source.get("learningUnitId")
    if not (
        isinstance(document_id, str)
        and document_id.strip()
        and isinstance(unit_id, str)
        and unit_id.strip()
    ):
        return []
    mount: dict[str, Any] = {
        "documentId": document_id.strip(),
        "learningUnitId": unit_id.strip(),
    }
    if source.get("chunkId") is not None:
        mount["chunkId"] = str(source["chunkId"])
    if source.get("contentRevisionId") is not None:
        mount["contentRevisionId"] = str(source["contentRevisionId"])
    return [mount]


def _workspace_projection(
    conn: sqlite3.Connection,
    thread: sqlite3.Row,
    source: Any,
    active: sqlite3.Row | None,
) -> dict[str, Any]:
    return {
        "identity": {
            "id": str(thread["id"]),
            "revision": int(thread["revision"]),
        },
        "title": thread["title"],
        "problemStatement": thread["problem_statement"],
        "mounts": {
            "learningUnits": _learning_unit_mounts(source),
            "objectiveVersionId": thread["objective_version_id"],
            "activities": {
                "noteId": thread["note_id"],
                "conversationId": thread["conversation_id"],
                "reviewSessionId": thread["review_session_id"],
                "activeChallengeId": (
                    None if active is None else str(active["id"])
                ),
                "checkpointCount": count_checkpoints(conn, str(thread["id"])),
            },
            "sources": (
                [dict(source)] if isinstance(source, Mapping) else []
            ),
        },
    }


def schedule_projection(conn: sqlite3.Connection, thread: sqlite3.Row) -> dict[str, Any] | None:
    session_id = thread["review_session_id"]
    if session_id is None:
        return None
    rows = list_schedules(conn, session_id=str(session_id), limit=1)
    if not rows:
        return None
    row = rows[0]
    return {"scheduleId": row["id"], "dueAt": row["due_at"], "state": row["state"]}


def build_thread_bundle(
    conn: sqlite3.Connection,
    thread: sqlite3.Row,
    *,
    checkpoint_limit: int,
    now: str | None = None,
    check_explainer_model: bool = False,
) -> dict[str, Any]:
    """Build one thread bundle; ``now`` freezes the due projection when supplied."""
    # Imported here because recommendation acceptance itself uses the challenge owner.
    from app.services.study_thread_coach_recommendation import latest_accepted_explanation

    note = (
        None
        if thread["note_id"] is None
        else note_service.get_note_in_tx(conn, str(thread["note_id"]))
    )
    if thread["note_id"] is None or note is None:
        artifact_state = {"status": "missing", "note": None}
    elif note["deletedAt"] is not None:
        artifact_state = {"status": "deleted", "note": note}
    else:
        artifact_state = {"status": "ready", "note": note}

    source = load_json(thread["source_json"], None)
    source_state_name, source_detail = source_status(conn, source)
    source_state = {
        "status": source_state_name,
        "source": source,
        "detail": source_detail,
    }
    explainer, miss = explainer_context_for_connection(
        conn, str(thread["id"]), thread=thread, check_model=check_explainer_model
    )
    has_practice_pack = (
        explainer is not None
        or committed_explainer_pack_receipt(conn, thread) is not None
    )
    active = _pending_challenge(conn, str(thread["id"]))
    active_question = active_open_question(
        conn, str(thread["id"]), closing_command=COMMAND_RETURN_TO_MAINLINE
    )
    checkpoints = [
        checkpoint_dict(row)
        for row in list_checkpoints(conn, str(thread["id"]), limit=checkpoint_limit)
    ]

    result = {
        "thread": thread_dict(thread),
        "workspace": _workspace_projection(conn, thread, source, active),
        "artifactNoteState": artifact_state,
        "sourceState": source_state,
        "explainerState": _explainer_state(explainer),
        "explainerGeneration": _explainer_generation_state(conn, str(thread["id"])),
        "practicePackGeneration": _pack_generation_state(conn, str(thread["id"])),
        "hasPracticePack": has_practice_pack,
        "explainerContext": (
            None if explainer is None else explainer.prompt_payload()
        ),
        "checkpoints": checkpoints,
        "activeChallenge": None if active is None else challenge_dict(conn, active),
        # Kept separate from ``activeChallenge``: after submission the prompt is no
        # longer open, but the answer/facts must still restore (and export).
        "latestSubmission": latest_submission(conn, thread),
        "acceptedExplanation": latest_accepted_explanation(conn, thread),
        "continuityState": continuity_projection(thread, active_question),
        "schedule": schedule_projection(conn, thread),
        **(due_review_for_thread(conn, thread, now=now or now_iso())),
    }
    if miss is not None:
        result["explainerMiss"] = miss
    return result
