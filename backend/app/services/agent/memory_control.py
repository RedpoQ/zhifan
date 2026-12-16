"""Explicit per-scope grants and revocations for long-term-memory recall.

Owner of the user-control rules in ``docs/architecture/LONGTERM_MEMORY_CONTRACT.md``
§5.2 / §5.3 and the A14 owner ruling (#865):

* **scope comes from this run only** — a grant is bound to the canonical scope
  of one resolved ``LearningContext`` (goal, document/unit/revision, objective
  lineage, thread). Another thread or another resolved run does not inherit it;
* **cross-scope needs an explicit grant** — an existing source row outside the
  run's own keys is read only when the user granted that exact ``domain:id`` for
  this scope. Granting a background never grants its source thread or other
  thread bodies (verbatim stays forbidden and only the bounded projection is
  read);
* **revocation is global and permanent** — a revoked source ref is filtered out
  of every future run/session before admission. The original history row stays
  where its owner wrote it; recall never deletes or rewrites it, and no summary
  or index row exists that a rebuild could restore.

Nothing here writes a learning fact. The only persistence is the append-only
control log in ``memory_recall_controls`` (m0865).
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

from app.services.agent.learning_context import (
    ContextScopeMismatch,
    ContextSourceUnavailable,
    LearningContext,
)
from app.services.agent.recall_vocabulary import (
    DOMAIN_ATTEMPT,
    DOMAIN_REVIEW_TASK,
    DOMAIN_THREAD,
    DOMAIN_WEAKNESS,
)
from app.storage import get_readonly_connection, memory_control_repository as repository

if TYPE_CHECKING:
    from app.services.agent.recall_sources import RecallScope

GLOBAL_SCOPE = "*"
ACTION_GRANT = "grant"
ACTION_REVOKE = "revoke"

GRANTABLE_DOMAINS = frozenset(
    {DOMAIN_WEAKNESS, DOMAIN_ATTEMPT, DOMAIN_REVIEW_TASK, DOMAIN_THREAD}
)


@dataclass(frozen=True, slots=True)
class RecallControlState:
    """The controls that apply to one exact run scope (never a global grant)."""

    scope_key: str
    granted_refs: frozenset[str] = frozenset()
    revoked_refs: frozenset[str] = frozenset()

    def to_wire(self) -> dict[str, object]:
        return {
            "scopeKey": self.scope_key,
            "grantedRefs": sorted(self.granted_refs),
            "revokedRefs": sorted(self.revoked_refs),
        }


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _control_id(action: str, scope_key: str, source_ref: str) -> str:
    digest = hashlib.sha256(
        f"{action}\n{scope_key}\n{source_ref}".encode()
    ).hexdigest()
    return f"memctl_{digest}"


def parse_source_ref(source_ref: str) -> tuple[str, str]:
    text = (source_ref or "").strip()
    domain, sep, identifier = text.partition(":")
    if not sep or not domain or not identifier or len(text) > 240:
        raise ContextScopeMismatch(
            "记忆来源必须写成「表:id」，只接受已有学习记录的稳定引用。"
        )
    return domain, identifier


def canonical_scope_key(scope) -> str:
    """Stable serialization of this run's resolved scope (no inherited state)."""

    payload = {
        "goalId": scope.goal_id,
        "objectiveIds": sorted(scope.objective_ids),
        "objectiveVersionIds": sorted(scope.objective_version_ids),
        "constructFamilies": sorted(scope.construct_families),
        "documentId": scope.document_id,
        "learningUnitId": scope.learning_unit_id,
        "contentRevisionId": scope.content_revision_id,
        "studyThreadId": scope.study_thread_id,
    }
    return json.dumps(
        payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )


def _scope_from_context(
    context: LearningContext, *, db_path: Path | str
) -> RecallScope:
    from app.services.agent import recall_sources

    try:
        return recall_sources.scope_from_context(context, db_path=db_path)
    except sqlite3.Error as exc:
        raise ContextSourceUnavailable(
            "读取记忆授权记录失败，本次请求没有发送。",
            detail={
                "reason": "memory_control_unavailable",
                "error": type(exc).__name__,
            },
        ) from exc


def scope_key_for_context(context: LearningContext, *, db_path: Path | str) -> str:
    """Resolve the run scope through its one owner and serialize it."""

    scope = _scope_from_context(context, db_path=db_path)
    if not scope.authorized():
        raise ContextScopeMismatch(
            "当前学习范围什么也没有绑定，不能授权或停用跨范围背景。"
        )
    return canonical_scope_key(scope)


def read_control_state(scope, *, db_path: Path | str) -> RecallControlState:
    """Read grants for ``scope`` plus every global revocation. Pure read."""

    scope_key = canonical_scope_key(scope)
    try:
        with closing(get_readonly_connection(db_path)) as conn:
            rows = repository.list_controls_for_scope(conn, scope_key=scope_key)
    except sqlite3.Error as exc:
        raise ContextSourceUnavailable(
            "读取记忆授权记录失败，本次请求没有发送。",
            detail={
                "reason": "memory_control_unavailable",
                "error": type(exc).__name__,
            },
        ) from exc
    revoked = frozenset(
        str(row["source_ref"]) for row in rows if str(row["action"]) == ACTION_REVOKE
    )
    granted = frozenset(
        str(row["source_ref"])
        for row in rows
        if str(row["action"]) == ACTION_GRANT
        and str(row["scope_key"]) == scope_key
    ) - revoked
    return RecallControlState(
        scope_key=scope_key, granted_refs=granted, revoked_refs=revoked
    )


def read_global_revoked_refs(*, db_path: Path | str) -> frozenset[str]:
    """Every globally revoked source ref, without needing a run scope.

    Same append-only control owner as :func:`read_control_state`; pure read so
    other projections (personal facts) can filter revoked rows before sending.
    """

    try:
        with closing(get_readonly_connection(db_path)) as conn:
            rows = repository.list_controls_for_scope(conn, scope_key=GLOBAL_SCOPE)
    except sqlite3.Error as exc:
        raise ContextSourceUnavailable(
            "读取记忆授权记录失败，本次请求没有发送。",
            detail={
                "reason": "memory_control_unavailable",
                "error": type(exc).__name__,
            },
        ) from exc
    return frozenset(
        str(row["source_ref"]) for row in rows if str(row["action"]) == ACTION_REVOKE
    )


def _source_revoked(source_ref: str, *, db_path: Path | str) -> bool:
    try:
        with closing(get_readonly_connection(db_path)) as conn:
            rows = repository.list_controls_for_scope(conn, scope_key=GLOBAL_SCOPE)
    except sqlite3.Error as exc:
        raise ContextSourceUnavailable(
            "读取记忆授权记录失败，本次请求没有发送。",
            detail={
                "reason": "memory_control_unavailable",
                "error": type(exc).__name__,
            },
        ) from exc
    return any(
        str(row["action"]) == ACTION_REVOKE and str(row["source_ref"]) == source_ref
        for row in rows
    )


def _write_control(
    *, action: str, scope_key: str, source_ref: str, db_path: Path | str
) -> dict[str, object]:
    from app.storage.database import connection

    event_id = _control_id(action, scope_key, source_ref)
    created_at = _now()
    try:
        with connection(db_path) as conn:
            repository.insert_control(
                conn,
                id=event_id,
                action=action,
                scope_key=scope_key,
                source_ref=source_ref,
                created_at=created_at,
            )
            stored = repository.get_control(
                conn, action=action, scope_key=scope_key, source_ref=source_ref
            )
    except sqlite3.Error as exc:
        raise ContextSourceUnavailable(
            "保存记忆控制记录失败。",
            detail={
                "reason": "memory_control_unavailable",
                "error": type(exc).__name__,
            },
        ) from exc
    if stored is None:
        raise ContextSourceUnavailable(
            "保存记忆控制记录失败。",
            detail={"reason": "memory_control_unavailable"},
        )
    return {
        "id": str(stored["id"]),
        "action": str(stored["action"]),
        "scopeKey": str(stored["scope_key"]),
        "sourceRef": str(stored["source_ref"]),
        "createdAt": str(stored["created_at"]),
    }


def _validate_grantable(source_ref: str, *, db_path: Path | str) -> str:
    domain, identifier = parse_source_ref(source_ref)
    if domain not in GRANTABLE_DOMAINS:
        raise ContextScopeMismatch(
            "这条引用不属于可召回的已有学习记录，不能授权使用。"
        )
    from app.services.agent import recall_sources

    if not recall_sources.source_ref_exists(domain, identifier, db_path=db_path):
        raise ContextScopeMismatch("记忆来源不存在，不能授权使用。")
    return f"{domain}:{identifier}"


def grant_source(
    context: LearningContext, *, source_ref: str, db_path: Path | str
) -> dict[str, object]:
    """Explicitly allow one existing source for this exact resolved scope."""

    scope_key = scope_key_for_context(context, db_path=db_path)
    normalized = _validate_grantable(source_ref, db_path=db_path)
    if _source_revoked(normalized, db_path=db_path):
        raise ContextScopeMismatch("这条背景已经撤回，不能重新授权复活。")
    return _write_control(
        action=ACTION_GRANT,
        scope_key=scope_key,
        source_ref=normalized,
        db_path=db_path,
    )


def revoke_source(*, source_ref: str, db_path: Path | str) -> dict[str, object]:
    """Disable one source globally for all future recall. History is untouched."""

    domain, identifier = parse_source_ref(source_ref)
    if domain not in GRANTABLE_DOMAINS:
        raise ContextScopeMismatch(
            "只能撤回可召回的已有学习记录。"
        )
    normalized = f"{domain}:{identifier}"
    return _write_control(
        action=ACTION_REVOKE,
        scope_key=GLOBAL_SCOPE,
        source_ref=normalized,
        db_path=db_path,
    )


def list_controls(
    context: LearningContext, *, db_path: Path | str
) -> dict[str, object]:
    """What is granted for this exact scope and what is disabled globally."""

    scope = _scope_from_context(context, db_path=db_path)
    scope_key = canonical_scope_key(scope)
    try:
        with closing(get_readonly_connection(db_path)) as conn:
            rows = repository.list_controls_for_scope(conn, scope_key=scope_key)
    except sqlite3.Error as exc:
        raise ContextSourceUnavailable(
            "读取记忆授权记录失败。",
            detail={
                "reason": "memory_control_unavailable",
                "error": type(exc).__name__,
            },
        ) from exc
    items = [
        {
            "id": str(row["id"]),
            "action": str(row["action"]),
            "scopeKey": str(row["scope_key"]),
            "sourceRef": str(row["source_ref"]),
            "createdAt": str(row["created_at"]),
        }
        for row in rows
    ]
    revoked = {
        str(item["sourceRef"])
        for item in items
        if item["action"] == ACTION_REVOKE
    }
    grants = [
        item
        for item in items
        if item["action"] == ACTION_GRANT
        and item["scopeKey"] == scope_key
        and str(item["sourceRef"]) not in revoked
    ]
    revocations = [item for item in items if item["action"] == ACTION_REVOKE]
    return {
        "scopeKey": scope_key,
        "grants": grants,
        "revocations": revocations,
    }


__all__ = [
    "ACTION_GRANT",
    "ACTION_REVOKE",
    "GLOBAL_SCOPE",
    "GRANTABLE_DOMAINS",
    "RecallControlState",
    "canonical_scope_key",
    "grant_source",
    "list_controls",
    "parse_source_ref",
    "read_control_state",
    "read_global_revoked_refs",
    "revoke_source",
    "scope_key_for_context",
]
