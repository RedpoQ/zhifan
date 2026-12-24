"""The durable lifecycle of one explainer generation attempt (#1228).

What this module owns: the stored state of a generation attempt - the row that
makes a duplicate request join the running one, the terminal states a learner can
converge on (``completed`` / ``failed`` / ``cancelled`` / ``interrupted``), and the
artifact revision an attempt published.

What it does not own: the explanation itself. The model call, validation,
rendering and the artifact write stay in ``interactive_explainer_service``; this
module only decides *whether* to run one, records that it happened, and records
how it ended.

Why a durable row instead of only the process-local turn registry: a registry
answers "is this chapter being generated in *this* process right now", which a
restart, a second window and a reloaded page cannot see (#1228). The partial
unique index over ``request_key`` for running rows makes SQLite the arbiter, so a
duplicate request joins instead of calling the model again, and a process that
died leaves ``running`` rows the next startup settles as ``interrupted``.

Failure semantics, all of them "the old artifact stays readable":

* a model failure settles ``failed`` with its frozen error code and nothing is
  written - the publish happens after the model answer is complete and validated;
* a cancel settles ``cancelled`` and abandons the worker's write scope, so a
  publish that has not committed is refused at commit by
  ``app/storage/write_scope`` (a committed revision stands, as that module
  documents);
* a restart settles ``interrupted`` at startup, and the next request for the same
  key claims a fresh row and runs once.

The row is a record of the request, not of the artifact: it names the artifact id
and the revision that landed and never copies the document. A client reads the
explanation from the artifact routes it already uses.
"""
from __future__ import annotations

import hashlib
import json
import logging
import sqlite3
import threading
import uuid
from collections.abc import Mapping
from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.services import explainer_session_view, explainer_slots, live_reply
from app.services.live_reply import attempt as _open_live_reply
from app.storage import (
    database,
    explainer_session_repository as repository,
    write_scope,
)
from app.storage.database import connection

logger = logging.getLogger(__name__)

STATES = ("running", "completed", "interrupted", "cancelled", "failed")

FAILED_MESSAGE = "这次讲解生成失败，旧版本仍然可以阅读。"

INTERRUPTED_CODE = "RUN_INTERRUPTED"
INTERRUPTED_MESSAGE = "后端重启时这次讲解生成尚未完成。"
CANCELLED_CODE = "RUN_CANCELLED"
CANCELLED_MESSAGE = "用户取消了这次讲解生成。"

BUSY_CODE = "MODEL_CONCURRENCY_LIMIT"
BUSY_MESSAGE = "本机同时进行的讲解生成太多，等其中一个结束后再重试。"
BUSY_STATUS = 429

WAIT_POLL_SECONDS = 0.02

_LIFECYCLE_LOCK = threading.Lock()
_SCOPES: dict[str, write_scope.WriteScope] = {}


def in_flight_count() -> int:
    """How many model tasks this process currently holds a slot for."""
    return explainer_slots.in_flight_count()


def _now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%f+00:00")


def request_key(
    *,
    learning_unit_id: str | None,
    study_thread_id: str | None,
    force_interactive: bool,
    regenerate: bool,
) -> str:
    """The identity of one generation request: one binding plus the two flags.

    Two requests a cache-first read would answer identically share a key, and two
    that ask different questions do not: exactly the pair of properties "no
    duplicate model call" and "an explicit regenerate is not swallowed by a plain
    read that happens to be running".
    """
    binding = (
        f"unit:{learning_unit_id}"
        if learning_unit_id is not None
        else f"thread:{study_thread_id}"
    )
    return "|".join((binding, str(bool(force_interactive)), str(bool(regenerate))))


def fingerprint(
    *,
    learning_unit_id: str | None,
    study_thread_id: str | None,
    force_interactive: bool,
    regenerate: bool,
) -> str:
    """What a caller asked for, hashed, so a key cannot be reused for something else.

    The key names *one request*; this names *what that request asked*. Reusing a key
    with another binding or another flag is a bug at the call site, and answering it
    with the first request's result would hand the learner a revision for a chapter
    they did not ask about - so it is ``IDEMPOTENCY_CONFLICT``, not a substitution.
    """
    material = json.dumps(
        {
            "learningUnitId": learning_unit_id,
            "studyThreadId": study_thread_id,
            "forceInteractive": bool(force_interactive),
            "regenerate": bool(regenerate),
        },
        sort_keys=True,
        ensure_ascii=False,
    )
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


@dataclass(frozen=True, slots=True)
class Claim:
    """The outcome of asking for one request key.

    ``owned`` separates "this call must generate and settle" from "another attempt
    already holds this key, join it". ``session`` is the running row in both cases.
    """

    owned: bool
    session: dict[str, Any] | None


def claim(
    *,
    learning_unit_id: str | None,
    study_thread_id: str | None,
    force_interactive: bool,
    regenerate: bool,
    db_path: Path | str,
    conn: sqlite3.Connection | None = None,
    idempotency_key: str | None = None,
) -> Claim:
    """Claim this request key, or report the attempt that already holds it.

    ``conn`` is the caller's own write transaction, used by tests that need a
    running row nobody will settle. Without it this opens and commits its own
    ``BEGIN IMMEDIATE``, which is what a request path needs.
    """
    key = request_key(
        learning_unit_id=learning_unit_id,
        study_thread_id=study_thread_id,
        force_interactive=force_interactive,
        regenerate=regenerate,
    )

    def _claim_in(target: sqlite3.Connection) -> Claim:
        incoming = fingerprint(
            learning_unit_id=learning_unit_id,
            study_thread_id=study_thread_id,
            force_interactive=force_interactive,
            regenerate=regenerate,
        )
        if idempotency_key is not None:
            replay = _replay(
                target, idempotency_key=idempotency_key, incoming=incoming
            )
            if replay is not None:
                return replay
        mine = repository.insert_running(
            target,
            session_id=f"exs_{uuid.uuid4().hex}",
            request_key=key,
            learning_unit_id=learning_unit_id,
            study_thread_id=study_thread_id,
            force_interactive=force_interactive,
            regenerate=regenerate,
            created_at=_now(),
            idempotency_key=idempotency_key,
            request_fingerprint=None if idempotency_key is None else incoming,
        )
        if mine is not None:
            return Claim(owned=True, session=mine)
        return Claim(owned=False, session=repository.running_for_key(target, key))

    if conn is not None:
        return _claim_in(conn)
    with connection(Path(db_path)) as own:
        own.execute("BEGIN IMMEDIATE")
        return _claim_in(own)


def _replay(
    conn: sqlite3.Connection, *, idempotency_key: str, incoming: str
) -> Claim | None:
    """Answer a replay of a known key with what that key already decided.

    A key whose attempt finished - however it finished - is a replay of *that*
    request, so the caller gets that row instead of a second model call. A
    fingerprint mismatch is the caller contradicting itself.
    """
    existing = repository.by_idempotency_key(conn, idempotency_key)
    if existing is None:
        return None
    if existing["request_fingerprint"] != incoming:
        raise _conflict()
    return Claim(owned=False, session=existing)


def start(
    *,
    learning_unit_id: str | None,
    study_thread_id: str | None,
    force_interactive: bool,
    regenerate: bool,
    db_path: Path | str,
    idempotency_key: str | None = None,
) -> dict[str, Any]:
    """Start (or join) one generation and answer with a session right away.

    The engine runs on its own thread so the caller observes a state before the
    model answers: that is the point of the route. A request that lost the claim is
    answered with the *running holder's* row - same ``sessionId``, same state - so
    N clicks on "生成本节讲解" cost one model call and the client polls one row.
    """
    claimed = claim(
        learning_unit_id=learning_unit_id,
        study_thread_id=study_thread_id,
        force_interactive=force_interactive,
        regenerate=regenerate,
        db_path=db_path,
        idempotency_key=idempotency_key,
    )
    session = claimed.session
    if not claimed.owned or session is None:
        if session is None:
            raise _not_found("这次讲解生成没有建立会话。")
        return explainer_session_view.project(session)
    session_id = str(session["id"])
    if not explainer_slots.acquire():
        settle_failed(
            session_id=session_id,
            error_code=BUSY_CODE,
            error_message=BUSY_MESSAGE,
            db_path=db_path,
        )
        raise _busy()
    scope = write_scope.WriteScope()
    if not _attach_scope(session_id=session_id, scope=scope, db_path=db_path):
        explainer_slots.release()
        return read_session(session_id, db_path=db_path)
    worker = threading.Thread(
        target=_run,
        args=(session, scope, db_path),
        name=f"explainer-session-{session_id}",
        daemon=True,
    )
    worker.start()
    return explainer_session_view.project(session)


def _attach_scope(
    *, session_id: str, scope: write_scope.WriteScope, db_path: Path | str
) -> bool:
    """Publish this attempt's scope; report whether it may still generate.

    Cancel reads the same lock before it abandons and before it settles the row, so
    every interleaving of "cancel" and "the attempt about to start" ends in one of
    two states: the cancel found a scope and its abandon flag refuses the publish, or
    the row was already terminal when the scope arrived and no model call is made at
    all. The window this closes is real - a claim commits its ``running`` row before
    any thread exists, so a cancel in between used to leave a worker generating for a
    session the learner had already cancelled.
    """
    with _LIFECYCLE_LOCK:
        _SCOPES[session_id] = scope
        with database.readonly_connection(Path(db_path)) as conn:
            conn.execute("BEGIN")
            row = repository.get_session(conn, session_id)
        if row is not None and row["state"] == "running":
            return True
        _SCOPES.pop(session_id, None)
        scope.abandon()
        return False


def run_synchronously(
    *,
    learning_unit_id: str | None,
    study_thread_id: str | None,
    force_interactive: bool,
    regenerate: bool,
    db_path: Path | str,
) -> dict[str, Any]:
    """The legacy synchronous contract, unchanged and still 0-write on a hit.

    Callers of ``POST /api/artifacts/explainers`` asked for the envelope and a
    finished explanation, and they get exactly that, from the same path as before:
    a cache hit writes nothing, and a generation calls the model at most once.

    Deliberately *not* routed through a session row. The #1225 explainer baseline
    records ``writeStatements == 0`` for its no-model and cache-hit scenarios, and
    this route is what it measures; opening a durable row here would make a
    free request pay a write and would make that evidence false. The durable
    session belongs to the routes whose caller asked for one
    (``start``/``read_latest``/``cancel``), and the in-process lease in
    ``explainer_turn_registry`` keeps today's same-process dedup.
    """
    from app.services import interactive_explainer_service as explainer

    return explainer.get_or_generate_unit_explanation(
        learning_unit_id=learning_unit_id,
        study_thread_id=study_thread_id,
        force_interactive=force_interactive,
        regenerate=regenerate,
        db_path=db_path,
    )


@dataclass(frozen=True, slots=True)
class Outcome:
    """How one attempt ended, in the terms the row and the caller both need.

    Both call paths - the legacy synchronous answer and the background thread -
    produce this and then consume it, so there is exactly one place that decides
    "an abandon is a cancel, a model failure is its own code, anything else is
    ``PROVIDER_UNAVAILABLE``". Two mappings would be two answers to the same
    question the moment one of them is edited.
    """

    state: str
    result: dict[str, Any] | None
    error: BaseException | None
    error_code: str | None
    error_message: str | None


def _generate(
    *,
    session_id: str,
    learning_unit_id: str | None,
    study_thread_id: str | None,
    force_interactive: bool,
    regenerate: bool,
    scope: write_scope.WriteScope | None,
    db_path: Path | str,
) -> Outcome:
    """Run the generation and describe how it ended; never raises.

    ``scope`` is bound for a background attempt, whose abandon flag belongs to this
    module. The synchronous path passes ``None`` and inherits the transport's scope,
    so a 499 from the caller still refuses the write (§9.3).
    """
    from app.services import interactive_explainer_service as explainer, model_access

    def _attempt() -> dict[str, Any]:
        return explainer.get_or_generate_unit_explanation(
            learning_unit_id=learning_unit_id,
            study_thread_id=study_thread_id,
            force_interactive=force_interactive,
            regenerate=regenerate,
            db_path=db_path,
            settle=lambda conn, view: _settle_completed_in_transaction(
                conn, session_id=session_id, view=view
            ),
        )

    try:
        result = _attempt() if scope is None else _scoped(scope, _attempt)
    except write_scope.WriteAbandoned:
        logger.info("explainer session %s was cancelled", session_id)
        return Outcome("cancelled", None, None, CANCELLED_CODE, CANCELLED_MESSAGE)
    except model_access.ModelUnavailable as exc:
        return Outcome(
            "failed",
            None,
            exc,
            getattr(exc, "code", None),
            getattr(exc, "message", None) or str(exc),
        )
    except explainer.ExplainerError as exc:
        if exc.code == CANCELLED_CODE:
            logger.info("session %s publish was refused by a cancel", session_id)
            return Outcome("cancelled", None, None, CANCELLED_CODE, CANCELLED_MESSAGE)
        return Outcome("failed", None, exc, exc.code, str(exc))
    except Exception as exc:
        logger.warning("explainer session %s failed: %r", session_id, exc)
        return Outcome("failed", None, exc, "PROVIDER_UNAVAILABLE", FAILED_MESSAGE)
    return Outcome("completed", result, None, None, None)


def _settle_completed_in_transaction(
    conn: sqlite3.Connection, *, session_id: str, view: Mapping[str, Any]
) -> bool:
    """Publish-and-settle: the row that names this revision is written with it.

    Returns ``False`` when this attempt was already settled another way (a cancel
    that won the race), which makes the caller roll the publish back. A publish
    that landed beside a ``cancelled`` row is the exact contradiction a learner was
    promised could not happen, so the two writes share one transaction instead of
    one following the other.
    """
    return repository.finish(
        conn,
        session_id=session_id,
        state="completed",
        finished_at=_now(),
        artifact_id=str(view["artifactId"]),
        artifact_revision=int(view["revision"]),
    )


def _scoped(scope: write_scope.WriteScope, run: Any) -> dict[str, Any]:
    with write_scope.bound_scope(scope):
        return run()


def _record(
    *, session_id: str, outcome: Outcome, db_path: Path | str, quiet: bool
) -> None:
    """Store this outcome on the session row.

    The synchronous path may raise at the caller, so it uses the strict form; the
    background thread has nobody to raise at and settles quietly, which is what
    keeps a row from being left ``running`` with no thread behind it.
    """
    def settle(**kwargs: Any) -> None:
        kwargs.pop("detached", None)
        if quiet:
            _settle_quietly(**kwargs)
        else:
            _settle(**kwargs)
        live_reply.registry.close(session_id)
    if outcome.state == "completed" and outcome.result is not None:
        settle(
            session_id=session_id,
            state="completed",
            artifact_id=str(outcome.result["artifact"]["artifactId"]),
            artifact_revision=int(outcome.result["artifact"]["revision"]),
            db_path=db_path,
        )
        return
    settle(
        session_id=session_id,
        state=outcome.state,
        error_code=outcome.error_code,
        error_message=outcome.error_message,
        db_path=db_path,
        **({"detached": True} if outcome.state == "cancelled" else {}),
    )


def _run_synchronously(
    session: dict[str, Any],
    *,
    learning_unit_id: str | None,
    study_thread_id: str | None,
    force_interactive: bool,
    regenerate: bool,
    db_path: Path | str,
) -> dict[str, Any]:
    """Generate inline under this session; settle, then answer or re-raise."""
    session_id = str(session["id"])
    outcome = _generate(
        session_id=session_id,
        learning_unit_id=learning_unit_id,
        study_thread_id=study_thread_id,
        force_interactive=force_interactive,
        regenerate=regenerate,
        scope=None,
        db_path=db_path,
    )
    _record(session_id=session_id, outcome=outcome, db_path=db_path, quiet=False)
    if outcome.error is not None:
        raise outcome.error
    assert outcome.result is not None
    return outcome.result


def _running_attempt(session_id: str) -> AbstractContextManager[Any]:
    """The live preview of this session, bound for as long as it is generating.

    A reader asks by session id (:func:`read_preview`) and the model access asks
    "is what is running here watched?" (:attr:`app.services.live_reply.running`).
    Both answers come from the same binding, so neither can be true on its own.
    """
    return _open_live_reply(session_id)


def _run(
    session: dict[str, Any], scope: write_scope.WriteScope, db_path: Path | str
) -> None:
    """Generate one explanation under this session and settle how it ended.

    The slot and the registered scope are released in one ``finally``: a cancelled
    attempt keeps counting against the concurrency bound until this thread really
    exits, because the provider is still answering it and its write still has to be
    refused.

    This module owns the attempt, so it owns the sink a poller reads: the live
    reply is bound for this session around the model call and closed when that
    block ends, whatever the ending. A model call on a thread nobody polls has no
    binding and keeps the plain JSON protocol (#1230).
    """
    session_id = str(session["id"])
    with _running_attempt(session_id):
        try:
            outcome = _generate(
                session_id=session_id,
                learning_unit_id=session["learning_unit_id"],
                study_thread_id=session["study_thread_id"],
                force_interactive=bool(session["force_interactive"]),
                regenerate=bool(session["regenerate"]),
                scope=scope,
                db_path=db_path,
            )
            _record(session_id=session_id, outcome=outcome, db_path=db_path, quiet=True)
        finally:
            with _LIFECYCLE_LOCK:
                _SCOPES.pop(session_id, None)
            explainer_slots.release()


def _settle_quietly(
    *,
    session_id: str,
    db_path: Path | str,
    state: str = "failed",
    artifact_id: str | None = None,
    artifact_revision: int | None = None,
    error_code: str | None = None,
    error_message: str | None = None,
) -> None:
    """Settle a background attempt; a storage that already went away is logged.

    This runs on the session's own thread, so nothing above it can report a
    failure: a raised exception would become a lost thread and a row stuck
    ``running`` until the next restart reconciles it. The row is the fact the
    learner's panel reads, so the attempt is logged instead of swallowed.
    """
    try:
        _settle(
            session_id=session_id,
            state=state,
            artifact_id=artifact_id,
            artifact_revision=artifact_revision,
            error_code=error_code,
            error_message=error_message,
            db_path=db_path,
        )
    except Exception as exc:
        logger.warning("explainer session %s could not be settled: %s", session_id, exc)


def cancel(*, session_id: str, db_path: Path | str) -> dict[str, Any]:
    """Settle this session ``cancelled`` and abandon a publish that has not landed.

    The abandon flag is what makes "取消不会修改旧 artifact" hold: the worker's own
    write is refused at commit, so the previous revision stays the only readable
    one. A cancel that arrives after that commit changes nothing - a committed
    revision stands.

    The terminal row is written before the scope is abandoned, which is the order
    that closes the start-side window: an attempt that publishes its scope after
    this cancel finds a terminal row and never calls the model, and one that
    published it earlier has it abandoned here. Both orders leave one model call
    at most, and neither can publish.
    """
    settle_cancelled(session_id=session_id, db_path=db_path, detached=True)
    live_reply.registry.close(session_id)
    with _LIFECYCLE_LOCK:
        scope = _SCOPES.pop(session_id, None)
        if scope is not None:
            scope.abandon()
    return read_session(session_id, db_path=db_path)


def settle_failed(
    *,
    session_id: str,
    error_code: str | None,
    error_message: str,
    state: str = "failed",
    db_path: Path | str,
    detached: bool = False,
) -> bool:
    """Record a failure or a cancel without touching the published artifact."""
    if state not in ("failed", "cancelled"):
        raise ValueError(f"无法把会话结算为 {state}。")
    return _settle(
        session_id=session_id,
        state=state,
        error_code=error_code,
        error_message=error_message,
        db_path=db_path,
        detached=detached,
    )


def settle_cancelled(
    *, session_id: str, db_path: Path | str, detached: bool = False
) -> bool:
    return settle_failed(
        session_id=session_id,
        error_code=CANCELLED_CODE,
        error_message=CANCELLED_MESSAGE,
        state="cancelled",
        db_path=db_path,
        detached=detached,
    )


def _settle(
    *,
    session_id: str,
    state: str,
    db_path: Path | str,
    artifact_id: str | None = None,
    artifact_revision: int | None = None,
    error_code: str | None = None,
    error_message: str | None = None,
    detached: bool = False,
) -> bool:
    def _write() -> bool:
        with connection(Path(db_path)) as conn:
            conn.execute("BEGIN IMMEDIATE")
            return repository.finish(
                conn,
                session_id=session_id,
                state=state,
                finished_at=_now(),
                artifact_id=artifact_id,
                artifact_revision=artifact_revision,
                error_code=error_code,
                error_message=error_message,
            )

    live_reply.registry.close(session_id)
    if not detached:
        return _write()
    with write_scope.bound_scope(write_scope.WriteScope()):
        return _write()


def read_preview(session_id: str, *, db_path: Path | str) -> dict[str, Any]:
    """The block a panel may show while this attempt is still being generated.

    The answer is bound to the session row, not to the buffer: an attempt that has
    already settled answers with no preview, because the published revision (or
    the failure) is the fact now, and a block left over from it would keep a
    refused reply on screen after the learner was told the attempt failed.
    """
    session = read_session(session_id, db_path=db_path)
    block = live_reply.registry.read(session_id)
    if session["state"] != "running":
        return {**session, "preview": None}
    return {**session, "preview": block}


def read_session(session_id: str, *, db_path: Path | str) -> dict[str, Any]:
    """The stored row projected for the wire, or ``RESOURCE_NOT_FOUND``."""
    with database.readonly_connection(Path(db_path)) as conn:
        conn.execute("BEGIN")
        row = repository.get_session(conn, session_id)
    if row is None:
        raise _not_found("这次讲解生成已不存在。")
    return explainer_session_view.project(row)


def read_latest(
    *,
    learning_unit_id: str | None,
    study_thread_id: str | None,
    db_path: Path | str,
) -> dict[str, Any] | None:
    """The most recent attempt for one binding, or ``None``.

    A page that reloaded mid-generation asks this to tell "生成中" from "here
    nothing was ever generated" without starting a call.
    """
    with database.readonly_connection(Path(db_path)) as conn:
        conn.execute("BEGIN")
        row = repository.latest_for_binding(
            conn,
            learning_unit_id=learning_unit_id,
            study_thread_id=study_thread_id,
        )
    return None if row is None else explainer_session_view.project(row)


def interrupt_unfinished_after_restart(*, db_path: Path | str) -> list[str]:
    """Settle every still-running session as ``interrupted``; return their ids.

    Called once from ``app.main.init_app_state``. A row left ``running`` by a dead
    process is neither a generation in progress nor a failure: the attempt's own
    artifact row was never written, which is why the learner keeps reading the
    previous version. It is the state a reloaded page shows as "上次生成被中断".
    """
    try:
        with connection(Path(db_path)) as conn:
            conn.execute("BEGIN IMMEDIATE")
            ids = repository.interrupt_running(
                conn,
                reason=INTERRUPTED_MESSAGE,
                error_code=INTERRUPTED_CODE,
                timestamp=_now(),
            )
    except Exception as exc:
        logger.warning("explainer session reconciliation failed: %s", exc)
        return []
    if ids:
        logger.info("marked %s explainer generation session(s) interrupted", len(ids))
        for session_id in ids:
            live_reply.registry.close(session_id)
    return ids


def _conflict() -> Exception:
    from app.services.artifact_service import ArtifactError

    return ArtifactError(
        "IDEMPOTENCY_CONFLICT",
        "这个幂等键已经用于另一组参数，请换一个键或按原参数重试。",
        409,
    )


def _busy() -> Exception:
    from app.services.artifact_service import ArtifactError

    return ArtifactError(BUSY_CODE, BUSY_MESSAGE, BUSY_STATUS)


def _not_found(message: str) -> Exception:
    from app.services.artifact_service import ArtifactError

    return ArtifactError("RESOURCE_NOT_FOUND", message, 404)


__all__ = [
    "BUSY_CODE",
    "CANCELLED_CODE",
    "INTERRUPTED_CODE",
    "INTERRUPTED_MESSAGE",
    "STATES",
    "WAIT_POLL_SECONDS",
    "Claim",
    "cancel",
    "in_flight_count",
    "fingerprint",
    "claim",
    "interrupt_unfinished_after_restart",
    "read_latest",
    "read_preview",
    "read_session",
    "request_key",
    "run_synchronously",
    "settle_cancelled",
    "settle_failed",
    "start",
]
