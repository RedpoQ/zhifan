"""Desktop IPC worker: NDJSON over stdio into the real FastAPI app.

This module is transport only. Routing, validation, persistence and error
mapping stay in FastAPI; the worker owns framing, request correlation,
cancellation and size limits. A quit frame (or EOF) stops accepting calls,
then converges the runs this process was hosting (``RunService.shutdown`` owns
that sequence) and only then leaves. stdout carries protocol frames exclusively,
so fd 1 is redirected to stderr before any application module is imported and
the original stdout is used for frames only.

Run as ``python -u -m app.ipc_worker`` (cwd: backend directory).
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import json
import logging
import os
import sys
from pathlib import Path
from typing import Any

PROTOCOL_VERSION = 1
MAX_FRAME_BYTES = 32 * 1024 * 1024
MAX_UPLOAD_BYTES = 24 * 1024 * 1024
CANCELLED_STATUS = 499
#: Cancels remembered per process for ids whose call frame has not arrived yet.
#: Bounded because a cancel for an id that never becomes a call must not grow
#: this record for the life of the worker; 256 is far above the number of
#: requests in flight at once, so a real pairing is never evicted.
CANCELLED_TOMBSTONE_LIMIT = 256
#: A desktop quit stops this worker, and the runs it was hosting have to settle
#: first: nothing else stops a POSIX runtime child once this process is gone.
SHUTDOWN_REASON = "desktop quit"
SHUTDOWN_TIMEOUT_SECONDS = 5.0
# The desktop shell force-kills this process 10 s after ``shutdown`` (``IPC_STOP_TIMEOUT``
# in lib.rs), so this budget has to stay strictly below that window. A run whose state
# write waits on a locked database can consume several seconds on its own, so the margin
# is deliberately larger than the per-runtime close timeout. Whatever is left converges
# at the next startup (``reconcile_after_restart``).
SHUTDOWN_BUDGET_SECONDS = 8.0
#: PATCH carries the Study Thread update command (revision-guarded edits).
ALLOWED_METHODS = frozenset({"GET", "POST", "PUT", "PATCH", "DELETE"})

# The health probe is an internal lifecycle signal, not a business call, and
# /health is deliberately outside the /api namespace. Everything the frontend
# can reach still has to start with /api/.
HEALTH_PATH = "/health"


def _cancelled_result(call_id: str) -> dict[str, Any]:
    """The one shape a cancelled request is answered with."""
    return {
        "op": "result",
        "id": call_id,
        "status": CANCELLED_STATUS,
        "contentType": "application/json",
        "body": '{"detail":"Request cancelled"}',
    }


def _protocol_error(code: str, message: str) -> dict[str, str]:
    return {"code": code, "message": message}


def _exit(code: int) -> None:
    """Leave immediately: a reader thread may still be blocked on stdin."""
    try:
        sys.stderr.flush()
    except Exception:
        pass
    os._exit(code)


def _claim_protocol_stdout():
    """Return the original stdout and point fd 1 at stderr.

    Any accidental print from the app, a library or a C extension then lands
    in the log stream instead of corrupting the protocol pipe.
    """
    protocol_fd = os.dup(1)
    try:
        os.dup2(2, 1)
    except OSError:
        # stderr is closed; keeping fd 1 is safer than losing protocol output.
        pass
    sys.stdout = sys.stderr
    return os.fdopen(protocol_fd, "wb", buffering=0)


def _install_test_data_dir() -> None:
    """Redirect the default data root when an isolated test run asks for it.

    Production never sets ZHIFAN_IPC_DATA_DIR, so the storage module keeps its
    repository-relative layout. Tests must not write the checked-out data/.
    """
    raw = os.environ.get("ZHIFAN_IPC_DATA_DIR")
    if not raw:
        return
    data_dir = Path(raw).resolve()
    from app.storage import database

    database.get_default_data_dir = lambda: data_dir
    database.get_default_database_path = lambda: data_dir / "index" / "zhifan.sqlite3"


def _converge_live_runs() -> None:
    """Settle this session's live runs before the worker exits.

    ``RunService.shutdown`` owns the whole sequence: converge each live run to
    a terminal state, then ``cancel``/``close`` its runtime. Nothing here
    repeats that, and nothing else can do it for this process: a DSH child is
    spawned with ``start_new_session=True`` (``dsh_transport.RuntimeProcess``),
    so killing this process's group leaves it running on POSIX.

    Best effort on purpose: a failing run must not block the quit. Whatever is
    left converges at the next startup (``reconcile_after_restart``).
    """

    try:
        from app.services.agent.wiring import peek_services

        services = peek_services()
        if services is None:
            return
        services.runs.shutdown(
            reason=SHUTDOWN_REASON,
            timeout_seconds=SHUTDOWN_TIMEOUT_SECONDS,
            total_deadline_seconds=SHUTDOWN_BUDGET_SECONDS,
        )
    except Exception:  # noqa: BLE001 - a failed quit is still a quit
        logging.exception("failed to converge live agent runs during shutdown")


def _configure_logging() -> None:
    logging.basicConfig(
        level=logging.INFO,
        stream=sys.stderr,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)


class FrameWriter:
    def __init__(self, out) -> None:
        self._out = out
        self._lock = asyncio.Lock()

    async def send(self, message: dict[str, Any]) -> None:
        data = json.dumps(message, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        async with self._lock:
            await asyncio.to_thread(self._write, data + b"\n")

    def _write(self, data: bytes) -> None:
        self._out.write(data)
        self._out.flush()


def _valid_path(path: str) -> bool:
    # `/api/../health` satisfies the literal prefix but normalises to `/health`
    # inside ASGITransport, so the prefix alone does not bound the namespace.
    if any(segment in ("..", ".") for segment in path.split("/")):
        return False
    return path.startswith("/api/") or path == HEALTH_PATH


class _TooLarge(Exception):
    pass


def _write_scope():
    """The abandon flag module, imported lazily.

    This module claims fd 1 before any application module is imported, so the
    storage package is reached on demand rather than at import time.
    """
    from app.storage import write_scope as module

    return module


class _InFlight:
    """One in-flight call: its task, and the flag a cancel must abandon."""

    __slots__ = ("task", "scope")

    def __init__(self, task: asyncio.Task, scope: Any) -> None:
        self.task = task
        self.scope = scope


class Worker:
    def __init__(self, app, writer: FrameWriter) -> None:
        self._app = app
        self._writer = writer
        self._client = None
        # One entry per in-flight call: the awaiting task and the write scope
        # ``_cancel`` abandons before it answers the caller with 499.
        self._tasks: dict[str, _InFlight] = {}
        # Ids cancelled before their call frame was read, in arrival order.
        self._cancelled: dict[str, bool] = {}

    async def run(self) -> None:
        import httpx

        self._client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self._app, raise_app_exceptions=False),
            base_url="http://ipc",
            timeout=None,
        )
        await self._writer.send(
            {"op": "ready", "protocol": PROTOCOL_VERSION, "pid": os.getpid()}
        )

        stdin = sys.stdin.buffer
        while True:
            raw = await asyncio.to_thread(stdin.readline, MAX_FRAME_BYTES + 1)
            if not raw:
                break  # EOF from the desktop shell: normal shutdown.
            message = self._decode_frame(raw)
            op = message.get("op")
            if op == "shutdown":
                break
            if op == "call":
                self._start_call(message)
            elif op == "cancel":
                self._cancel(message)
            else:
                logging.error("unsupported IPC op: %r", op)
                _exit(4)

        # Ordering: the read loop has already stopped accepting calls, and this
        # is the last step that still writes for this session. Off the event
        # loop because closing a runtime joins its worker thread.
        await asyncio.to_thread(_converge_live_runs)

    def _decode_frame(self, raw: bytes) -> dict[str, Any]:
        if len(raw) > MAX_FRAME_BYTES + 1:
            _exit(3)
        if not raw.endswith(b"\n"):
            # EOF in the middle of a frame: do not guess a boundary.
            if len(raw) > MAX_FRAME_BYTES:
                _exit(3)
            logging.error("IPC frame is not newline terminated")
            _exit(4)
        body = raw[:-1]
        if len(body) > MAX_FRAME_BYTES:
            _exit(3)
        try:
            message = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            logging.error("IPC frame is not valid UTF-8 JSON")
            _exit(4)
        if not isinstance(message, dict):
            logging.error("IPC frame is not a JSON object")
            _exit(4)
        return message

    def _start_call(self, message: dict[str, Any]) -> None:
        call_id = message.get("id")
        method = message.get("method")
        path = message.get("path")
        if (
            not isinstance(call_id, str)
            or not call_id
            or method not in ALLOWED_METHODS
            or not isinstance(path, str)
        ):
            logging.error("malformed call frame")
            _exit(4)
        if call_id in self._tasks:
            asyncio.create_task(
                self._writer.send(
                    {
                        "op": "error",
                        "id": call_id,
                        "error": _protocol_error("IPC_INTERNAL", "duplicate request id"),
                    }
                )
            )
            return
        if self._cancelled.pop(call_id, False):
            # Cancelled before its own frame arrived: answer it the way a cancel
            # of a running call is answered, and never build the request.
            asyncio.create_task(self._writer.send(_cancelled_result(call_id)))
            return
        # Correlate cancellations with the request itself. The awaiting task
        # stays untracked so cancelling before it starts still yields a 499.
        scope = _write_scope().WriteScope()
        inner = asyncio.create_task(self._perform(call_id, message, scope))
        entry = _InFlight(inner, scope)
        self._tasks[call_id] = entry
        asyncio.create_task(self._await_call(call_id, message, entry))

    async def _await_call(
        self, call_id: str, message: dict[str, Any], entry: _InFlight
    ) -> None:
        inner = entry.task
        timeout_ms = message.get("timeoutMs")
        timeout = (
            timeout_ms / 1000.0
            if isinstance(timeout_ms, (int, float)) and timeout_ms > 0
            else None
        )
        try:
            if timeout is None:
                response = await inner
            else:
                response = await asyncio.wait_for(inner, timeout)
        except asyncio.TimeoutError:
            # Same rule as cancel: the caller is answered now, so the write this
            # handler has not committed yet must not land afterwards.
            entry.scope.abandon()
            await self._writer.send(
                {
                    "op": "error",
                    "id": call_id,
                    "error": _protocol_error(
                        "IPC_TIMEOUT", f"request exceeded {int(timeout * 1000)} ms"
                    ),
                }
            )
        except asyncio.CancelledError:
            if not inner.cancelled():
                raise
            await self._writer.send(_cancelled_result(call_id))
        except Exception as exc:  # noqa: BLE001 - protocol-level failure
            logging.exception(
                "IPC request failed: %s %s", message.get("method"), message.get("path")
            )
            await self._writer.send(
                {
                    "op": "error",
                    "id": call_id,
                    "error": _protocol_error("IPC_INTERNAL", str(exc)),
                }
            )
        else:
            await self._writer.send(response)
        finally:
            if self._tasks.get(call_id) is entry:
                self._tasks.pop(call_id, None)

    def _cancel(self, message: dict[str, Any]) -> None:
        call_id = message.get("id")
        if not isinstance(call_id, str) or not call_id:
            logging.error("malformed cancel frame")
            _exit(4)
        entry = self._tasks.get(call_id)
        if entry is not None:
            # Abandon first: the 499 below is what the caller sees, and a handler
            # thread still inside its own transaction must not commit after it.
            entry.scope.abandon()
            entry.task.cancel()
            return
        # The cancel beat the call it belongs to onto the wire. Frames are
        # correlated by id alone, so dropping an unknown id here would let the
        # very next frame run the request the user aborted; remembering it is
        # what keeps that call from being built (see ``_start_call``).
        self._cancelled.pop(call_id, None)
        self._cancelled[call_id] = True
        while len(self._cancelled) > CANCELLED_TOMBSTONE_LIMIT:
            self._cancelled.pop(next(iter(self._cancelled)))

    def _build_request(self, message: dict[str, Any]) -> dict[str, Any]:
        query = message.get("query")
        if query is not None and not isinstance(query, dict):
            raise ValueError("query must be an object")
        params = None
        if query:
            params = {str(key): str(value) for key, value in query.items()}

        body_json = message.get("json")
        form = message.get("form")
        if body_json is not None and form is not None:
            raise ValueError("json and form are mutually exclusive")

        kwargs: dict[str, Any] = {}
        if params:
            kwargs["params"] = params
        if form is not None:
            kwargs.update(self._parse_form(form))
        elif body_json is not None:
            kwargs["json"] = body_json
        return kwargs

    def _parse_form(self, form: Any) -> dict[str, Any]:
        if not isinstance(form, dict):
            raise ValueError("form must be an object")
        fields = form.get("fields") or {}
        if not isinstance(fields, dict):
            raise ValueError("form.fields must be an object")
        data = {str(key): str(value) for key, value in fields.items()}

        file_spec = form.get("file")
        if file_spec is None:
            return {"data": data}
        if not isinstance(file_spec, dict):
            raise ValueError("form.file must be an object")
        name = file_spec.get("name")
        encoded = file_spec.get("base64")
        if not isinstance(name, str) or not name or not isinstance(encoded, str):
            raise ValueError("form.file requires name and base64")
        try:
            content = base64.b64decode(encoded, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise ValueError(f"form.file.base64 is not valid base64: {exc}") from exc
        if len(content) > MAX_UPLOAD_BYTES:
            raise _TooLarge("decoded upload exceeds 24 MiB")
        content_type = file_spec.get("contentType") or "application/octet-stream"
        return {"data": data, "files": {"file": (name, content, content_type)}}

    async def _perform(
        self, call_id: str, message: dict[str, Any], scope: Any
    ) -> dict[str, Any]:
        path = message["path"]
        if not _valid_path(path):
            return {
                "op": "error",
                "id": call_id,
                "error": _protocol_error(
                    "IPC_INVALID_PATH", "path must start with /api/"
                ),
            }
        try:
            kwargs = self._build_request(message)
        except _TooLarge as exc:
            return {
                "op": "error",
                "id": call_id,
                "error": _protocol_error("IPC_TOO_LARGE", str(exc)),
            }
        except ValueError as exc:
            return {
                "op": "error",
                "id": call_id,
                "error": _protocol_error("IPC_INTERNAL", str(exc)),
            }

        # The scope is bound for the request only: Starlette copies this context
        # into the thread that runs a ``sync def`` handler, which is where the
        # commit boundary reads it (``app/storage/write_scope``).
        with _write_scope().bound_scope(scope):
            response = await self._client.request(message["method"], path, **kwargs)
        try:
            body = response.content.decode("utf-8")
            encoding = None
        except UnicodeDecodeError:
            body = base64.b64encode(response.content).decode("ascii")
            encoding = "base64"
        result = {
            "op": "result",
            "id": call_id,
            "status": response.status_code,
            "contentType": response.headers.get("content-type", ""),
            "body": body,
        }
        if encoding is not None:
            result["encoding"] = encoding
        return result


def main() -> None:
    _configure_logging()
    protocol_out = _claim_protocol_stdout()
    _install_test_data_dir()

    # Import after isolation is installed: app.main binds the database path at
    # import time for its startup hook.
    from app import main as app_main
    from app.storage import database

    app_main.get_default_database_path = database.get_default_database_path
    app_main.init_app_state()

    writer = FrameWriter(protocol_out)
    try:
        asyncio.run(Worker(app_main.app, writer).run())
    except KeyboardInterrupt:
        _exit(0)
    _exit(0)


if __name__ == "__main__":
    main()
