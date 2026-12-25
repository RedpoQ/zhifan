"""Read-only seam onto the study-thread owner (Study Thread V1).

Ownership (``docs/ARCHITECTURE_CONTRACT.md`` §5): the study-thread schema, its
commands, its transactions and every checkpoint write belong to
``app.services.study_thread_service``. The Agent needs exactly **one read** from
it — the bundle a context preview and a run both project from — so this module
is a thin adapter, not a second thread service:

* ``get_thread_bundle(thread_id, *, db_path, now=None)`` is the agreed read
  interface (agreed with the thread-service owner; see
  ``docs/architecture/STUDY_THREAD_AGENT_READ_CONTRACT.md``). It is pure: no
  model call, no write, no run.
* The owner's typed error (``StudyThreadError(code, status)``, the same shape as
  ``NoteError``/``ReviewSessionError``) is normalised here into the Agent's own
  error vocabulary, so the API maps status codes and never sees a domain class.
* ``app.services.study_thread_service`` is imported **lazily**. The thread
  service lands in its own worktree; until it is merged, a run that selects a
  thread must fail visibly (``SOURCE_UNAVAILABLE``, nothing sent) instead of
  crashing the process at import time.

Nothing here caches, retries or repairs. A bundle is read once per request.

No write path exists in this module and none may be added: a preview must stay
read-only, and a run may never advance the thread pointer (that is the thread
command's job).
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from importlib import import_module
from pathlib import Path
from threading import RLock

from app.services.agent.run_service import AgentError

#: The single function this module is allowed to call on the thread owner.
BUNDLE_FUNCTION = "get_thread_bundle"
THREAD_MODULE = "app.services.study_thread_service"

#: A reader returns the bundle mapping the normaliser in ``learning_context``
#: understands. Keyword-only ``db_path`` is part of the contract.
BundleReader = Callable[..., Mapping[str, object]]


class ThreadNotFound(AgentError):
    """The selected thread does not exist (404, never a silent empty preview)."""

    code = "RESOURCE_NOT_FOUND"


class ThreadUnavailable(AgentError):
    """The thread owner is missing, unreadable or returned garbage (503)."""

    code = "SOURCE_UNAVAILABLE"


_LOCK = RLock()
_READER: BundleReader | None = None


def configure_reader(reader: BundleReader | None) -> None:
    """Composition seam (tests and integration wiring); ``None`` restores default.

    Mirrors ``wiring.configure``: the default reads the real owner, and a test
    may substitute a deterministic bundle without touching the database.
    """

    global _READER
    with _LOCK:
        _READER = reader


def reset_reader() -> None:
    configure_reader(None)


def read_bundle(
    thread_id: str, *, db_path: Path | str, now: str | None = None
) -> Mapping[str, object]:
    """Read one thread bundle, mapping every failure onto an ``AgentError``.

    ``now`` is the frozen snapshot time the context resolves at, so the owner's
    due projection is read at that instant instead of the wall clock.
    """

    identifier = str(thread_id or "").strip()
    if not identifier:
        raise ThreadNotFound("没有指定学习线程。")
    reader = _READER or _default_reader
    try:
        bundle = reader(identifier, db_path=db_path, now=now)
    except AgentError:
        raise
    except Exception as exc:  # noqa: BLE001 - the owner's codes are normalised below
        raise _typed_failure(exc) from exc
    if not isinstance(bundle, Mapping) or not isinstance(bundle.get("thread"), Mapping):
        raise ThreadUnavailable(
            "学习线程读取失败，本次请求没有发送。",
            detail={"reason": "study_thread_bundle_malformed"},
        )
    return bundle


def _default_reader(
    thread_id: str, *, db_path: Path | str, now: str | None = None
) -> Mapping[str, object]:
    """Call the thread owner's agreed read function (no write, no model)."""

    try:
        module = import_module(THREAD_MODULE)
    except ModuleNotFoundError as exc:
        raise ThreadUnavailable(
            "学习线程服务尚未装配，本次请求没有发送。",
            detail={"reason": "study_thread_owner_unavailable"},
        ) from exc
    reader = getattr(module, BUNDLE_FUNCTION, None)
    if not callable(reader):
        raise ThreadUnavailable(
            "学习线程服务缺少约定的只读接口，本次请求没有发送。",
            detail={
                "reason": "study_thread_owner_contract_missing",
                "expected": f"{THREAD_MODULE}.{BUNDLE_FUNCTION}",
            },
        )
    return reader(thread_id, db_path=db_path, now=now)


def _typed_failure(exc: Exception) -> AgentError:
    """Translate the owner's ``(code, status)`` error into the Agent's codes.

    ``RESOURCE_NOT_FOUND`` keeps its meaning (404). ``REVISION_CONFLICT`` and the
    other domain conflicts stay 409-class refusals; everything else is an
    unavailable source, because a failed read must not be reported as a stale
    preview the user could "fix" by looking again.
    """

    code = getattr(exc, "code", None)
    message = str(exc) or "学习线程读取失败，本次请求没有发送。"
    if code == "RESOURCE_NOT_FOUND":
        return ThreadNotFound(message)
    if code in {"REVISION_CONFLICT", "STALE_CONTEXT"}:
        return ThreadUnavailable(message, detail={"reason": str(code)})
    return ThreadUnavailable(
        message, detail={"reason": str(code or "study_thread_read_failed")}
    )


__all__ = [
    "BUNDLE_FUNCTION",
    "THREAD_MODULE",
    "BundleReader",
    "ThreadNotFound",
    "ThreadUnavailable",
    "configure_reader",
    "read_bundle",
    "reset_reader",
]
