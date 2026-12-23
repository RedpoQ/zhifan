"""Publish one explainer revision and settle its attempt in one transaction.

The revision and the durable record that names it are two facts about one event.
Writing them in sequence leaves a window in which the second write is decided by
whoever arrives later, and the loser overwrites a fact the learner was already told:
a published revision beside a ``cancelled`` row. One transaction closes that window,
because the settle hook either commits with the publish or refuses it.

This module exists so the explainer service keeps owning the *content* contract
(document shape, sources, CAS token) while the unit of work that makes publication
and settlement indivisible lives in one readable place.
"""
from __future__ import annotations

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
from app.storage import artifact_repository, database


class PublishRefused(Exception):
    """The settle hook refused this publish inside its own transaction."""


def publish(
    *,
    binding: Mapping[str, Any],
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
    existing = read_cached_explainer(binding, db_path)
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
                view = _refresh(
                    conn=conn,
                    artifact_id=str(existing["artifactId"]),
                    existing=existing,
                    document=document,
                    title=title,
                    summary_markdown=summary_markdown,
                    sources=sources,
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


def _refresh(
    *,
    conn: sqlite3.Connection,
    artifact_id: str,
    existing: Mapping[str, Any],
    document: Mapping[str, Any],
    title: str,
    summary_markdown: str,
    sources: object,
) -> dict[str, Any]:
    """Advance the stored revision with the CAS token it was read at."""
    advanced = artifact_repository.refresh_explainer(
        conn,
        artifact_id=artifact_id,
        revision=int(existing["revision"]),
        title=title,
        document_json=artifact_service._serialize_document(document),
        raw=artifact_service._require_raw(summary_markdown),
        sources_json=artifact_service._serialize_sources(sources),
        updated_at=artifact_service._now(),
    )
    if not advanced:
        raise ExplainerError("REVISION_CONFLICT", "交互内容版本反复变化，请重试。", 409)
    row = artifact_repository.get_artifact(conn, artifact_id)
    if row is None:
        raise RuntimeError("artifact row was not readable after update")
    return artifact_service._view(row)


__all__ = ["PublishRefused", "publish"]
