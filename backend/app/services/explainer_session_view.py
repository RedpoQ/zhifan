"""The wire shape of one explainer generation session.

One function owns the projection, because a session is read by three routes and a
client that saw two different shapes from them would have to guess which fields to
trust. The row's binding columns and its document are not exposed: the caller
already knows what it asked for, and the document belongs to the artifact routes.
"""
from __future__ import annotations

from typing import Any


def project(row: dict[str, Any]) -> dict[str, Any]:
    """The wire shape of one session. Explicit fields, never the row spread.

    ``artifactId`` and ``artifactRevision`` are what a client needs to know whether
    the explanation it already shows is the one this attempt published; the error
    pair is what a failure surface needs. The binding columns are not exposed - the
    caller already knows what it asked for - and neither is the document, which
    belongs to the artifact routes.
    """
    return {
        "sessionId": row["id"],
        "state": row["state"],
        "artifactId": row["artifact_id"],
        "artifactRevision": row["artifact_revision"],
        "forceInteractive": bool(row["force_interactive"]),
        "regenerate": bool(row["regenerate"]),
        "errorCode": row["error_code"],
        "errorMessage": row["error_message"],
        "createdAt": row["created_at"],
        "updatedAt": row["updated_at"],
        "finishedAt": row["finished_at"],
    }



__all__ = ["project"]
