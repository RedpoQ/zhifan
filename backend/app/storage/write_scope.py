"""The abandon flag one in-flight call's writes must obey.

``app/ipc_worker.py`` answers ``cancel`` with ``status`` 499 (and a declared
timeout with ``IPC_TIMEOUT``) without waiting for the handler. Almost every
write route is ``sync def``, so Starlette runs it in a worker thread the event
loop cannot interrupt: cancelling the awaiting task says nothing to the thread
that is still inside its own transaction. Answering alone would therefore let a
write commit after the caller was already told the request was cancelled, which
``docs/ARCHITECTURE_CONTRACT.md`` §9.3 forbids ("不能用超时或仅丢弃结果声称完整业务取消").

This module is the one place that signal lives:

* the transport owns exactly one :class:`WriteScope` per in-flight call, binds it
  with :func:`bound_scope` for the duration of that call, and calls ``abandon()``
  *before* it writes the 499/``IPC_TIMEOUT`` frame;
* Starlette copies the request's context into the handler thread, so
  :func:`refuse_abandoned_transaction` sees the same scope from inside a
  ``sync def`` handler;
* :class:`WriteGuardedConnection` is what ``app/storage/database.py::
  get_connection`` builds, so both commit channels — an explicit
  ``connection.commit()`` and the implicit one from ``with connection:`` — read
  the flag before they commit.

A second invariant rides the same connection: a write may not overlap the data
root's maintenance window (`app/storage/write_gate.py`). The maintenance thread
owns that gate exclusively; every other writable connection checks it before it
opens, before a statement starts and before it commits, so a restore cannot
return success to a write it then overwrites.

Two limits are deliberate, and they are the contract, not an implementation
shortcut:

* **A committed transaction stands.** Nothing here rolls back or compensates a
  write that already committed; the flag is only ever read *before* a COMMIT.
  A cancel that lands after the COMMIT leaves the rows in place.
* **A transaction that changed no rows is never refused.** A cancelled read
  must not turn into an error on its way out.

``WriteAbandoned`` is not a business error and never reaches a live client: by
the time it is raised, the transport has already answered this call with 499 or
``IPC_TIMEOUT``.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any

from . import write_gate


class WriteAbandoned(RuntimeError):
    """A write refused to commit because its caller was already answered.

    Inherits ``RuntimeError`` on purpose: the storage layer's
    ``except sqlite3.Error`` handlers must not turn "the user already got a 499"
    into a business error or a retry.
    """


class WriteScope:
    """One call's abandon flag, owned by whoever may answer that call."""

    __slots__ = ("_abandoned",)

    def __init__(self) -> None:
        self._abandoned = False

    def abandon(self) -> None:
        """Record that this call was answered as cancelled or timed out."""
        self._abandoned = True

    @property
    def abandoned(self) -> bool:
        return self._abandoned


#: The scope the current context runs under. Set per call by the transport; the
#: default is "no call owns this write", which is what startup, migrations,
#: background work and every non-IPC caller see.
_current_scope: ContextVar[WriteScope | None] = ContextVar(
    "zhifan_write_scope", default=None
)


@contextmanager
def bound_scope(scope: WriteScope) -> Iterator[None]:
    """Run this context's writes under ``scope``."""
    token = _current_scope.set(scope)
    try:
        yield
    finally:
        _current_scope.reset(token)


def refuse_abandoned_write(uncommitted_rows: int) -> None:
    """Raise when ``uncommitted_rows`` are about to land for an abandoned call.

    No scope, a live scope, or nothing left to commit all pass: the refusal is
    only about *uncommitted rows* whose caller was already told the request was
    cancelled.
    """
    scope = _current_scope.get()
    if scope is None or not scope.abandoned or uncommitted_rows <= 0:
        return
    raise WriteAbandoned(
        "call was already answered as cancelled; these uncommitted writes "
        "were rolled back instead of committed"
    )


class WriteGuardedConnection(sqlite3.Connection):
    """A writable connection whose commit honors the call's abandon flag.

    Built by ``app/storage/database.py::get_connection`` through
    ``sqlite3.connect(..., factory=...)``, so it covers both commit channels: an
    explicit ``connection.commit()`` that services own themselves, and the
    implicit commit of ``with connection:``. Everything else is a plain
    ``sqlite3.Connection``.

    ``_settled_changes`` is what makes "uncommitted" mean *this* transaction
    rather than the connection's lifetime: a handler that committed one row and
    then reads in a second transaction must not be refused for the row that is
    already on disk. ``_write_gate`` is this connection's maintenance gate; it
    refuses statements and commits inside a restore window and commits through a
    connection whose database file a restore has already replaced.
    """

    _settled_changes: int
    _write_gate: write_gate.ConnectionGate | None = None

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._settled_changes = 0
        self._write_gate = None

    def bind_write_gate(self, gate: write_gate.ConnectionGate) -> None:
        self._write_gate = gate

    def execute(self, sql: str, parameters: Any = (), /) -> sqlite3.Cursor:
        if self._write_gate is not None:
            self._write_gate.refuse_if_closed()
        return super().execute(sql, parameters)

    def executemany(self, sql: str, parameters: Any, /) -> sqlite3.Cursor:
        if self._write_gate is not None:
            self._write_gate.refuse_if_closed()
        return super().executemany(sql, parameters)

    def executescript(self, sql_script: str, /) -> sqlite3.Cursor:
        gate = self._write_gate
        if gate is None:
            return super().executescript(sql_script)
        with write_gate.commit_window(gate):
            return super().executescript(sql_script)

    def commit(self) -> None:
        refuse_abandoned_write(self._uncommitted_rows())
        gate = self._write_gate
        if gate is not None and self.in_transaction:
            with write_gate.commit_window(gate):
                super().commit()
        else:
            super().commit()
        self._settled_changes = self.total_changes

    def rollback(self) -> None:
        super().rollback()
        self._settled_changes = self.total_changes

    def __exit__(self, exc_type, exc, tb):  # noqa: ANN001 - sqlite3 signature
        gate = self._write_gate
        try:
            if exc_type is None:
                refuse_abandoned_write(self._uncommitted_rows())
                if gate is not None and self.in_transaction:
                    with write_gate.commit_window(gate):
                        return super().__exit__(exc_type, exc, tb)
            return super().__exit__(exc_type, exc, tb)
        except (WriteAbandoned, write_gate.WriteRefused):
            super().rollback()
            raise
        finally:
            self._settled_changes = self.total_changes

    def _uncommitted_rows(self) -> int:
        if not self.in_transaction:
            return 0
        return self.total_changes - self._settled_changes
