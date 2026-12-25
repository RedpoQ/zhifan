"""The durable lifecycle of one practice-pack generation attempt (#1229).

What this module owns: the stored state of a pack generation - the row that makes
a duplicate request join the running one, the terminal states a learner can
converge on (``completed`` / ``failed`` / ``cancelled`` / ``interrupted``), and
the pack version an attempt published.

What it does not own: the pack itself. The model call, the rule feedback retry,
the composition rules and the receipt write stay in
``study_thread_practice_pack``; this module only decides *whether* to run one,
records that it happened, and records how it ended.

Why a durable row instead of a pane-local phase: the pack's model call is the
expensive half of "生成巩固测验". A reloaded page, a second window or a restarted
backend cannot see a phase that only exists in one React tree, so two clicks could
each pay for a whole pack. The partial unique index over ``request_key`` for
running rows makes SQLite the arbiter: a second request finds the holder and waits
for it instead of calling the model again.

Failure semantics, all of them "the previous pack stays readable":

* a model failure settles ``failed`` with its frozen error code and writes
  nothing - the pack is published after the reply is complete and validated;
* a cancel settles ``cancelled``, and a publish that has not committed is refused
  inside its own transaction: :func:`settle_completed_in_transaction` runs the
  compare-and-set on ``state = 'running'`` in the *same* transaction that writes
  the pack, so exactly one of "换上新题包" and "被取消" can commit;
* a restart settles ``interrupted`` at startup; nothing re-runs the attempt on the
  learner's behalf, so a restart costs no model call. The next request claims a
  fresh row and runs once.

The row is a record of the request, not of the pack: it names the ``pack_id``
that landed and never copies the items. The learner reads packs from the routes
they already use.
"""
from __future__ import annotations

import hashlib
import json
import logging
import sqlite3
import time
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.services import explainer_slots, live_reply, model_budget
from app.services.practice_pack_preview import PracticePackPreview
from app.services.study_thread_common import StudyThreadError
from app.storage import database, practice_pack_session_repository as repository
from app.storage.database import connection

logger = logging.getLogger(__name__)

STATES = ("running", "completed", "interrupted", "cancelled", "failed")

FAILED_CODE = "MODEL_GENERATION_FAILED"
FAILED_MESSAGE = "这次出题失败，原来的题组仍然可以练习。"

INTERRUPTED_CODE = "RUN_INTERRUPTED"
INTERRUPTED_MESSAGE = "后端重启时这次出题还没有完成。"
CANCELLED_CODE = "RUN_CANCELLED"
CANCELLED_MESSAGE = "用户取消了这次出题。"

BUSY_CODE = "MODEL_CONCURRENCY_LIMIT"
BUSY_MESSAGE = "本机同时进行的模型任务太多，等其中一个结束后再重试。"
BUSY_STATUS = 429

WAIT_POLL_SECONDS = 0.02


def in_flight_count() -> int:
    """How many model tasks this process currently holds a slot for.

    The bound is the shared one (``explainer_slots``): one provider, one process,
    one budget for every background generation a learner can start. A pack attempt
    asks the same owner instead of keeping a second counter that could disagree.
    """
    return explainer_slots.in_flight_count()


def _now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%f+00:00")


def request_key(*, thread_id: str, regenerate: bool) -> str:
    """The identity of one request: this thread plus the client-visible flag.

    Two requests the same cache would answer identically share a key, and an
    explicit regenerate is not swallowed by a plain request that happens to be
    running - the pair of properties "no duplicate model call" and "换一组 really
    means a new pack".
    """
    return f"thread:{thread_id}|regenerate:{str(bool(regenerate))}"


def fingerprint(
    *, thread_id: str, regenerate: bool, focus_hint: str | None
) -> str:
    """What a caller asked for, hashed, so one key cannot be reused for another.

    The key names *one request*; this names *what that request asked*. Reusing a
    name with a different hint or a different flag is a bug at the call site, and
    answering it with the first request's pack would hand the learner a pack for a
    question they did not ask - so it is ``IDEMPOTENCY_CONFLICT``.
    """
    material = json.dumps(
        {
            "threadId": thread_id,
            "regenerate": bool(regenerate),
            "focusHint": focus_hint or "",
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
    thread_id: str,
    regenerate: bool,
    focus_hint: str | None,
    db_path: Path | str,
    idempotency_key: str | None = None,
    conn: sqlite3.Connection | None = None,
) -> Claim:
    """Claim this request key, or report the attempt that already holds it."""
    key = request_key(thread_id=thread_id, regenerate=regenerate)

    def _claim_in(target: sqlite3.Connection) -> Claim:
        incoming = fingerprint(
            thread_id=thread_id, regenerate=regenerate, focus_hint=focus_hint
        )
        if idempotency_key is not None:
            replayed = _replay(
                target, idempotency_key=idempotency_key, incoming=incoming
            )
            if replayed is not None:
                return replayed
        mine = repository.insert_running(
            target,
            session_id=f"pps_{uuid.uuid4().hex}",
            request_key=key,
            thread_id=thread_id,
            regenerate=regenerate,
            focus_hint=focus_hint,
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
    thread_id: str,
    regenerate: bool = False,
    focus_hint: str | None = None,
    idempotency_key: str | None = None,
    db_path: Path | str,
    generate: Any = None,
    read_inputs: Any = None,
) -> dict[str, Any]:
    """Generate the pack under a durable session, or join the running one.

    The answer is the legacy POST answer, unchanged: callers asked for a pack and
    they get one. What changes is who may run the model call - the row decides,
    so two clicks, two windows and a reload after a restart converge on one call.

    ``generate`` and ``read_inputs`` are the pack pipeline's own injected model
    hooks (the Python entry point passes them); a caller that passes neither gets
    the registered model path.
    """
    claimed = claim(
        thread_id=thread_id,
        regenerate=regenerate,
        focus_hint=focus_hint,
        db_path=db_path,
        idempotency_key=idempotency_key,
    )
    session = claimed.session
    if session is None:
        raise StudyThreadError(
            "RESOURCE_NOT_FOUND", "这次出题没有建立会话。", 404
        )
    if not claimed.owned:
        return _join(
            session,
            idempotency_key=idempotency_key,
            db_path=db_path,
            generate=generate,
            read_inputs=read_inputs,
        )

    session_id = str(session["id"])
    if not explainer_slots.acquire():
        settle_failed(
            session_id=session_id,
            error_code=BUSY_CODE,
            error_message=BUSY_MESSAGE,
            db_path=db_path,
        )
        raise StudyThreadError(BUSY_CODE, BUSY_MESSAGE, BUSY_STATUS)
    try:
        return _run_owned(
            session,
            focus_hint=focus_hint,
            idempotency_key=idempotency_key,
            db_path=db_path,
            generate=generate,
            read_inputs=read_inputs,
        )
    finally:
        explainer_slots.release()


def start_async(
    thread_id: str,
    *,
    regenerate: bool = False,
    focus_hint: str | None = None,
    idempotency_key: str | None = None,
    db_path: Path | str,
    generate: Any = None,
    read_inputs: Any = None,
) -> dict[str, Any]:
    """Start (or join) one generation and answer with a session right away.

    The pack itself is still answered by the legacy synchronous POST; this route
    exists for the pane that wants to show "生成中" before the model answers and to
    survive a reload while it runs. A request that lost the claim is answered with
    the *running holder's* row - same ``sessionId``, same state - so N clicks cost
    one model call and the client polls one row.
    """
    import threading

    claimed = claim(
        thread_id=thread_id,
        regenerate=regenerate,
        focus_hint=focus_hint,
        db_path=db_path,
        idempotency_key=idempotency_key,
    )
    session = claimed.session
    if session is None:
        raise StudyThreadError("RESOURCE_NOT_FOUND", "这次出题没有建立会话。", 404)
    if not claimed.owned:
        return read_session(str(session["id"]), db_path=db_path)
    session_id = str(session["id"])
    if not explainer_slots.acquire():
        settle_failed(
            session_id=session_id,
            error_code=BUSY_CODE,
            error_message=BUSY_MESSAGE,
            db_path=db_path,
        )
        raise StudyThreadError(BUSY_CODE, BUSY_MESSAGE, BUSY_STATUS)
    worker = threading.Thread(
        target=_run_background,
        args=(session, focus_hint, idempotency_key, db_path, generate, read_inputs),
        name=f"practice-pack-session-{session_id}",
        daemon=True,
    )
    try:
        worker.start()
    except BaseException:
        explainer_slots.release()
        settle_failed(
            session_id=session_id,
            error_code=FAILED_CODE,
            error_message=FAILED_MESSAGE,
            db_path=db_path,
        )
        raise
    return read_session(session_id, db_path=db_path)


def _run_background(
    session: dict[str, Any],
    focus_hint: str | None,
    idempotency_key: str | None,
    db_path: Path | str,
    generate: Any,
    read_inputs: Any,
) -> None:
    """Generate one pack on this session's own thread, then release its slot.

    Nobody is waiting to receive an exception on this path: the row is what the
    panel reads, so a failure is settled (which the ``try`` below already does) and
    only logged. The slot is released in ``finally``, because a cancelled attempt
    still holds a live provider call and its write still has to be refused.

    The attempt's fragment sink is bound *here*, in the owner of the attempt
    (#1231): the model seam asks "is the attempt running on this thread watched?"
    and only this block can answer yes. The block ends with the worker, so a
    settled, cancelled or failed attempt leaves no preview behind - and the legacy
    synchronous route, which never enters this block, keeps the plain JSON
    protocol unchanged.
    """
    session_id = str(session["id"])
    with live_reply.attempt(session_id, PracticePackPreview()):
        try:
            _run_owned(
                session,
                focus_hint=focus_hint,
                idempotency_key=idempotency_key,
                db_path=db_path,
                generate=generate,
                read_inputs=read_inputs,
            )
        except Exception as exc:
            logger.info("practice pack session %s ended as %s", session_id, exc)
        finally:
            explainer_slots.release()


def _pipeline(
    thread_id: str,
    *,
    db_path: Path | str,
    focus_hint: str | None,
    regenerate: bool,
    idempotency_key: str | None,
    generate: Any = None,
    read_inputs: Any = None,
    settle: Any = None,
) -> dict[str, Any]:
    """The pack command, with this attempt's settle hook and model hooks.

    Both hooks resolve at call time from the pack module, so a test that replaces
    the model path replaces it for this attempted generation too - one model path,
    not a second one for sessions.
    """
    from app.services import study_thread_practice_pack as packs

    kwargs: dict[str, Any] = {
        "db_path": db_path,
        "focus_hint": focus_hint,
        "regenerate": regenerate,
        "idempotency_key": idempotency_key,
        "settle": settle,
        "generate": generate or packs.generate_pack_from_model,
        "read_inputs": read_inputs or packs.read_pack_inputs,
    }
    return packs.generate_structured_practice_pack(thread_id, **kwargs)


def _join(
    session: dict[str, Any],
    *,
    idempotency_key: str | None,
    db_path: Path | str,
    generate: Any,
    read_inputs: Any,
) -> dict[str, Any]:
    """Wait for the attempt that holds this key, then answer as it did.

    A join never calls the model: a completed holder already committed the pack
    receipt, so replaying through the cache path is free; a failed, cancelled or
    interrupted holder is reported as itself, because that is the answer the
    learner's own click got. Silently starting a second paid attempt is exactly
    what this ticket removes.
    """
    session_id = str(session["id"])
    deadline = time.monotonic() + _wait_budget()
    while True:
        current = _read_state(session_id, db_path=db_path)
        if current is not None and current["state"] != "running":
            if current["state"] == "completed":
                return _pipeline(
                    str(current["thread_id"]),
                    db_path=db_path,
                    focus_hint=current["focus_hint"],
                    regenerate=bool(current["regenerate"]),
                    idempotency_key=idempotency_key,
                    generate=generate,
                    read_inputs=read_inputs,
                )
            raise _settled_error(current)
        if time.monotonic() >= deadline:
            raise StudyThreadError(
                BUSY_CODE, "这次出题还在进行中，请稍后读取题组。", BUSY_STATUS
            )
        time.sleep(WAIT_POLL_SECONDS)


def _wait_budget() -> float:
    """How long a joiner waits for the holder: the registered budget, not a guess.

    The number comes from the ``practice_pack`` row (one attempt plus one feedback
    retry) so a joiner cannot declare the holder dead while it is still inside its
    own declared window.
    """
    row = model_budget.PRACTICE_PACK
    return row.timeout_seconds * row.attempts + 5.0


def _read_state(session_id: str, *, db_path: Path | str) -> dict[str, Any] | None:
    """One bounded read of a session row, with its connection closed."""
    with database.readonly_connection(Path(db_path)) as conn:
        conn.execute("BEGIN")
        return repository.get_session(conn, session_id)


def _settled_error(session: dict[str, Any]) -> StudyThreadError:
    """The holder's terminal state, as the joiner's own answer."""
    state = session["state"]
    if state == "cancelled":
        return StudyThreadError(CANCELLED_CODE, CANCELLED_MESSAGE, 409)
    if state == "interrupted":
        return StudyThreadError(INTERRUPTED_CODE, INTERRUPTED_MESSAGE, 409)
    details: dict[str, Any] = {}
    if session.get("error_reason"):
        details["reason"] = session["error_reason"]
    return StudyThreadError(
        str(session.get("error_code") or FAILED_CODE),
        str(session.get("error_message") or FAILED_MESSAGE),
        503,
        details=details or None,
    )


def _run_owned(
    session: dict[str, Any],
    *,
    focus_hint: str | None,
    idempotency_key: str | None,
    db_path: Path | str,
    generate: Any,
    read_inputs: Any,
) -> dict[str, Any]:
    """Generate under this session, settle how it ended, then answer or raise.

    A pipeline answer can also be one that published nothing - a content-addressed
    hit or a replayed key returns the pack that already exists, so the settle hook
    never ran. That attempt still finished: a row left ``running`` would tell the
    next reload a generation is in flight and would hold the thread's key against
    it, so it is settled here too. The compare-and-set keeps a cancel that already
    landed as the verdict.
    """
    session_id = str(session["id"])
    thread_id = str(session["thread_id"])
    try:
        result = _pipeline(
            thread_id,
            db_path=db_path,
            focus_hint=focus_hint,
            regenerate=bool(session["regenerate"]),
            idempotency_key=idempotency_key,
            generate=generate,
            read_inputs=read_inputs,
            settle=_settler(session_id=session_id),
        )
        pack_id = (result.get("pack") or {}).get("packId")
        if pack_id:
            settle_completed(
                session_id=session_id, pack_id=str(pack_id), db_path=db_path
            )
        return result
    except StudyThreadError as exc:
        if exc.code == CANCELLED_CODE:
            logger.info("practice pack session %s was cancelled", session_id)
            settle_failed(
                session_id=session_id,
                error_code=CANCELLED_CODE,
                error_message=CANCELLED_MESSAGE,
                state="cancelled",
                db_path=db_path,
            )
            raise
        settle_failed(
            session_id=session_id,
            error_code=exc.code,
            error_message=str(exc),
            error_reason=_reason_of(exc),
            db_path=db_path,
        )
        raise
    except Exception as exc:
        logger.warning("practice pack session %s failed: %r", session_id, exc)
        settle_failed(
            session_id=session_id,
            error_code=FAILED_CODE,
            error_message=FAILED_MESSAGE,
            db_path=db_path,
        )
        raise


def _reason_of(error: StudyThreadError) -> str | None:
    """The model owner's own reason, so a client can show its guidance."""
    reason = error.details.get("reason")
    return None if reason is None else str(reason)


def _settler(*, session_id: str):
    """The publish transaction's settle hook; raising refuses the pack.

    ``conn`` is the transaction that is about to write the pack, so the record and
    the pack commit together. A cancel that already landed makes the
    compare-and-set lose, and the refusal rolls the pack write back with it.
    """

    def settle(conn: sqlite3.Connection, pack: Any) -> None:
        if settle_completed_in_transaction(
            conn, session_id=session_id, pack_id=str(pack["packId"])
        ):
            return
        raise StudyThreadError(CANCELLED_CODE, CANCELLED_MESSAGE, 409)

    return settle


def settle_completed_in_transaction(
    conn: sqlite3.Connection, *, session_id: str, pack_id: str
) -> bool:
    """Publish-and-settle: the row that names this pack is written with it.

    Returns ``False`` when this attempt was already settled another way (a cancel
    that won the race), which makes the caller roll the pack write back. A pack
    that landed beside a ``cancelled`` row is exactly the contradiction the learner
    was promised cannot happen, so the two writes share one transaction instead of
    one following the other.
    """
    return repository.finish(
        conn,
        session_id=session_id,
        state="completed",
        finished_at=_now(),
        pack_id=pack_id,
    )


def settle_completed(
    *, session_id: str, pack_id: str, db_path: Path | str
) -> bool:
    """Settle an attempt that answered from the cache, outside any pack write.

    Only used when the pack already existed, so there is nothing to write and
    nothing to roll back: the attempt's job was to establish that the answer is
    this pack.
    """
    with connection(Path(db_path)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        return settle_completed_in_transaction(
            conn, session_id=session_id, pack_id=pack_id
        )


def settle_failed(
    *,
    session_id: str,
    error_code: str | None,
    error_message: str,
    error_reason: str | None = None,
    state: str = "failed",
    db_path: Path | str,
) -> bool:
    """Record a failure or a cancel without touching the published pack."""
    if state not in ("failed", "cancelled"):
        raise ValueError(f"无法把会话结算为 {state}。")
    with connection(Path(db_path)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        return repository.finish(
            conn,
            session_id=session_id,
            state=state,
            finished_at=_now(),
            error_code=error_code,
            error_reason=error_reason,
            error_message=error_message,
        )


def cancel(
    *, session_id: str, thread_id: str | None = None, db_path: Path | str
) -> dict[str, Any]:
    """Settle this session ``cancelled``; a committed pack stands.

    The compare-and-set is what makes this exclusive with a publish: whichever
    transaction wins, the other writes nothing. A cancel that arrives after the
    pack committed returns the terminal row unchanged - a committed pack is not
    retracted by a later click.

    ``thread_id`` scopes the route to the thread in its path: a session id belongs
    to exactly one thread, and answering across threads would let one workbench
    cancel another's generation by guessing an id.
    """
    read_session(session_id, thread_id=thread_id, db_path=db_path)
    settle_failed(
        session_id=session_id,
        error_code=CANCELLED_CODE,
        error_message=CANCELLED_MESSAGE,
        state="cancelled",
        db_path=db_path,
    )
    live_reply.registry.close(session_id)
    return read_session(session_id, thread_id=thread_id, db_path=db_path)


def read_preview(
    session_id: str, *, thread_id: str | None = None, db_path: Path | str
) -> dict[str, Any]:
    """The first question a pane may show while this attempt is still generating.

    The answer is bound to the session row, not to the buffer: an attempt that has
    already settled answers with no preview, because the published pack (or the
    failure) is the fact now. A block left over from a refused reply would keep an
    unreviewed question on screen after the learner was told the attempt ended.

    Nothing here is durable: a reloaded pane reads the session, not a half-written
    reply, so a refresh has no preview to restore (#1231).
    """
    session = read_session(session_id, thread_id=thread_id, db_path=db_path)
    block = live_reply.registry.read(session_id)
    if session["state"] != "running":
        return {**session, "preview": None}
    return {**session, "preview": block}


def read_session(
    session_id: str, *, thread_id: str | None = None, db_path: Path | str
) -> dict[str, Any]:
    """The stored row projected for the wire, or ``RESOURCE_NOT_FOUND``."""
    with database.readonly_connection(Path(db_path)) as conn:
        conn.execute("BEGIN")
        row = repository.get_session(conn, session_id)
    if row is None or (thread_id is not None and str(row["thread_id"]) != thread_id):
        raise StudyThreadError("RESOURCE_NOT_FOUND", "这次出题已不存在。", 404)
    return _project(row)


def read_latest(thread_id: str, *, db_path: Path | str) -> dict[str, Any] | None:
    """The most recent attempt for this thread, or ``None``.

    A pane that reloaded mid-generation asks this to tell "生成中" from "here
    nothing was ever generated" without starting a call.
    """
    with database.readonly_connection(Path(db_path)) as conn:
        conn.execute("BEGIN")
        row = repository.latest_for_thread(conn, thread_id)
    return None if row is None else _project(row)


def interrupt_unfinished_after_restart(*, db_path: Path | str) -> list[str]:
    """Settle every still-running session as ``interrupted``; return their ids.

    Called once from ``app.main.init_app_state``. A row left ``running`` by a dead
    process is neither a generation in progress nor a failure: its pack was never
    written, which is why the learner keeps practising the previous one. Nothing
    is re-run here - a restart must not spend a model call on work whose answer
    nobody is waiting for any more.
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
        logger.warning("practice pack session reconciliation failed: %s", exc)
        return []
    if ids:
        logger.info("marked %s practice pack session(s) interrupted", len(ids))
        for session_id in ids:
            live_reply.registry.close(session_id)
    return ids


def _project(row: dict[str, Any]) -> dict[str, Any]:
    """The wire shape of one session. Explicit fields, never the row spread."""
    return {
        "sessionId": row["id"],
        "state": row["state"],
        "threadId": row["thread_id"],
        "regenerate": bool(row["regenerate"]),
        "focusHint": row["focus_hint"],
        "packId": row["pack_id"],
        "errorCode": row["error_code"],
        "errorReason": row["error_reason"],
        "errorMessage": row["error_message"],
        "createdAt": row["created_at"],
        "updatedAt": row["updated_at"],
        "finishedAt": row["finished_at"],
    }


def _conflict() -> StudyThreadError:
    return StudyThreadError(
        "IDEMPOTENCY_CONFLICT",
        "这个幂等键已经用于另一组参数，请换一个键或按原参数重试。",
        409,
    )


__all__ = [
    "BUSY_CODE",
    "CANCELLED_CODE",
    "FAILED_CODE",
    "INTERRUPTED_CODE",
    "STATES",
    "Claim",
    "cancel",
    "claim",
    "fingerprint",
    "interrupt_unfinished_after_restart",
    "read_latest",
    "read_preview",
    "read_session",
    "request_key",
    "settle_completed",
    "settle_completed_in_transaction",
    "settle_failed",
    "start",
    "start_async",
]
