"""Publish one explainer revision together with the record that names it.

The revision and the durable session record are two facts about one event. Writing
them in sequence leaves a window in which the second write is decided by whoever
arrives later, and the loser overwrites a fact the learner was already told: a
published revision beside a ``cancelled`` row. One transaction closes that window,
because the settle hook either commits with the publish or refuses it.

Two ownership boundaries are deliberate:

* **The content decisions stay in the explainer service.** Whether a degraded
  candidate may replace a usable explanation, and whether an explicit "convert to
  interactive" may be answered by a static row, are that module's rules. They are
  asked of it through :func:`store_with_settlement`'s caller, not re-implemented
  here: a second copy would drift the first time one is edited.
* **The revision write stays in ``artifact_service``.** This module calls its
  transactional form rather than repeating the row/version/archive sequence, so
  there is exactly one place that knows how a revision advances.
"""
from __future__ import annotations

import logging
import sqlite3
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from app.services import artifact_service
from app.services.interactive_explainer_service import (
    EXPLAINER_CATALOG_VERSION,
    EXPLAINER_SCHEMA_VERSION,
    ExplainerError,
    read_cached_explainer,
)
from app.storage import database

logger = logging.getLogger(__name__)


class PublishRefused(Exception):
    """The settle hook refused this publish inside its own transaction."""


def store_with_settlement(
    *,
    binding: Mapping[str, Any],
    document: Mapping[str, Any],
    title: str,
    summary_markdown: str,
    sources: object,
    artifact_id: str,
    db_path: Path | str,
    settle: Callable[[sqlite3.Connection, Mapping[str, Any]], bool],
    may_replace: Callable[[Mapping[str, Any]], bool],
) -> tuple[dict[str, Any], str]:
    """Store an attempt that owns a durable record, in one transaction.

    ``may_replace`` is the explainer owner's answer to "may this candidate replace
    what is stored". The rule is the owner's; this module only applies its verdict,
    so a degraded candidate never replaces a usable explanation and the attempt
    still settles against the version the learner keeps.

    A first request that loses the unique insert reads the winner and keeps it,
    which is the same convergence the cache-first path performs: a create race is
    "somebody else already published this", not a failure the learner should see.
    """
    existing = read_cached_explainer(binding, db_path)
    if existing is not None and not may_replace(existing):
        logger.warning(
            "keeping the existing usable explainer after a degraded candidate"
        )
        return keep_existing(existing, settle, db_path=db_path)
    try:
        return publish(
            existing=existing,
            document=document,
            title=title,
            summary_markdown=summary_markdown,
            sources=sources,
            artifact_id=artifact_id,
            db_path=db_path,
            settle=settle,
        )
    except sqlite3.IntegrityError:
        winner = read_cached_explainer(binding, db_path)
        if winner is None:
            raise
        logger.info("explainer create race lost; settling against the winner")
        return keep_existing(winner, settle, db_path=db_path)


def keep_existing(
    existing: Mapping[str, Any],
    settle: Callable[[sqlite3.Connection, Mapping[str, Any]], bool],
    *,
    db_path: Path | str,
) -> tuple[dict[str, Any], str]:
    """Settle this attempt against a revision that stays as it is.

    Nothing is published, but the attempt still happened and still needs a terminal
    state: leaving it ``running`` would keep the learner watching a generation whose
    result was already decided, and every later request would join it. So the
    settlement is written on its own, naming the version the learner keeps reading.

    ``settle`` returning ``False`` means a cancel won, which is a normal outcome for
    an attempt that published nothing: the cancel's own row stands and this call has
    nothing to add.
    """
    with database.connection(Path(db_path)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        if not settle(conn, existing):
            return existing, "cancelled"
    return existing, "degraded_kept"


def publish(
    *,
    existing: Mapping[str, Any] | None,
    document: Mapping[str, Any],
    title: str,
    summary_markdown: str,
    sources: object,
    artifact_id: str,
    db_path: Path | str,
    settle: Callable[[sqlite3.Connection, Mapping[str, Any]], bool],
) -> tuple[dict[str, Any], str]:
    """Create or refresh the revision, then settle; either both land or neither.

    ``settle`` receives the open transaction and the published view. Returning
    ``False`` means another writer already decided this attempt (a cancel that won
    the race), so the publish is rolled back and the caller learns it was cancelled
    rather than published.
    """
    with database.connection(Path(db_path)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        try:
            if existing is None:
                view = artifact_service.create_artifact(
                    kind="interactive_html",
                    title=title,
                    document=document,
                    raw=summary_markdown,
                    sources=sources,
                    catalog_version=EXPLAINER_CATALOG_VERSION,
                    schema_version=EXPLAINER_SCHEMA_VERSION,
                    artifact_id=artifact_id,
                    db_path=db_path,
                    conn=conn,
                )
                status = "generated"
            else:
                view = artifact_service.publish_revision_in_transaction(
                    conn,
                    artifact_id=str(existing["artifactId"]),
                    title=title,
                    document=document,
                    raw=summary_markdown,
                    sources=sources,
                    expected_revision=int(existing["revision"]),
                )
                status = "regenerated"
            if not settle(conn, view):
                raise PublishRefused
        except PublishRefused:
            conn.rollback()
            raise ExplainerError(
                "RUN_CANCELLED", "这次讲解生成已被取消，旧版本仍然可以阅读。", 409
            ) from None
    return view, status


__all__ = ["PublishRefused", "keep_existing", "publish", "store_with_settlement"]
