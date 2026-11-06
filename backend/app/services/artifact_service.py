"""Teaching artifacts: create once, read after (contract §6).

What this module owns:

* the artifact identity — ``art_<32 hex>``, a domain-stable id. A file path,
  URL or paneId would not survive a restart and is not an id (§6.1);
* the artifact *envelope* — ``kind``, ``title``, ``rendererKind``,
  ``schemaVersion``, ``catalogVersion``, ``sources``, ``ephemeral``, ``runId``
  and the timestamps. ``schemaVersion`` / ``catalogVersion`` are written once at
  creation and echoed unchanged afterwards; a read never rewrites them, because
  the frontend decoder decides from those two numbers whether it can render the
  document at all (§6.2);
* the ``revision``. It starts at 1 and this slice has **no** ``update_artifact``:
  one creation writes one row, and every later access is a read. Returning a
  revision the store did not produce would invite a client to send an
  ``expectedRevision`` that can never match.

What it does **not** own: the component tree. ``document`` is opaque here — it is
stored verbatim and read back byte-identical; validity, whitelisting and
degradation belong to the frontend ``decodeOpenUIArtifact`` /
``validateOpenUIDocument`` (§6.1). Also not owned: the tool that produces
artifacts (W2) and the cleanup policy for ``ephemeral`` rows.

All SQL lives in ``app/storage/artifact_repository.py``; the API layer only
validates input and maps error codes, so it never imports ``app.storage``
(gate G10) and asks :func:`default_db_path` instead.
"""
from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Mapping, Sequence, TypedDict

from app.services.activity_service import ActivityError
from app.storage import database as storage_database
from app.storage.artifact_repository import get_artifact as _get_artifact_row
from app.storage.artifact_repository import insert_artifact
from app.storage.database import connection, readonly_connection

#: The domain error class this module raises, reused rather than redefined: a
#: teaching artifact is produced inside a learning activity, and the only frozen
#: code this slice can report is ``RESOURCE_NOT_FOUND`` (§1.5). Adding an
#: ``ArtifactError`` class here would be a second implementation of the same
#: thing, so the alias only names what the API layer catches.
ArtifactError = ActivityError

#: Mirrors the ``CHECK`` on ``artifacts.kind``. ``lesson`` is the plan's second
#: teaching shape; ``openui`` is the only one this slice renders.
ARTIFACT_KINDS = ("openui", "lesson")

#: The renderer that interprets a ``kind``. One kind, one renderer — the column
#: exists so a future kind can point at a different renderer without a migration.
RENDERER_KINDS: Mapping[str, str] = {"openui": "openui", "lesson": "lesson"}

#: An artifact is created at revision 1; later slices may add an update path.
FIRST_REVISION = 1

#: Ids are ``art_`` + 32 hex. Anything longer cannot be a stored id.
MAX_IDENTIFIER_LENGTH = 200


class ArtifactView(TypedDict):
    """The wire shape of contract §6.2 (camelCase, everything the decoder reads)."""

    artifactId: str
    kind: str
    title: str
    rendererKind: str
    schemaVersion: int
    catalogVersion: int
    raw: str
    document: Any
    sources: list[Any]
    ephemeral: bool
    revision: int
    runId: str | None
    createdAt: str
    updatedAt: str


def default_db_path() -> Path:
    """Resolve the active database path for callers that may not import storage.

    The API layer is forbidden from importing ``app.storage`` (gate G10), so it
    asks the application layer instead. The attribute is read at call time so
    tests can monkeypatch the storage module.
    """
    return storage_database.get_default_database_path()


def create_artifact(
    *,
    kind: str,
    title: str,
    document: Any,
    raw: str,
    sources: Sequence[Any],
    catalog_version: int,
    schema_version: int,
    run_id: str | None = None,
    ephemeral: bool = False,
    db_path: Path | str,
) -> ArtifactView:
    """Persist one artifact and return the row as it was stored.

    The view is built from the row that was just written, not from the
    arguments, so "what the client reads back is what the store holds" is
    checked on every creation instead of being assumed.
    """
    artifact_kind = _require_kind(kind)
    artifact_title = _require_title(title)
    artifact_raw = _require_raw(raw)
    document_json = _serialize_document(document)
    sources_json = _serialize_sources(sources)
    schema = _require_version(schema_version, field="schemaVersion")
    catalog = _require_version(catalog_version, field="catalogVersion")
    ephemeral_flag = _require_flag(ephemeral)
    artifact_run_id = _optional_text(run_id)

    artifact_id = f"art_{uuid.uuid4().hex}"
    timestamp = _now()

    with connection(Path(db_path)) as conn:
        insert_artifact(
            conn,
            artifact_id=artifact_id,
            kind=artifact_kind,
            title=artifact_title,
            renderer_kind=RENDERER_KINDS[artifact_kind],
            schema_version=schema,
            catalog_version=catalog,
            raw=artifact_raw,
            document_json=document_json,
            sources_json=sources_json,
            ephemeral=ephemeral_flag,
            revision=FIRST_REVISION,
            run_id=artifact_run_id,
            created_at=timestamp,
            updated_at=timestamp,
        )
        row = _get_artifact_row(conn, artifact_id)

    if row is None:  # pragma: no cover - the insert above either worked or raised
        raise RuntimeError("artifact row was not readable after insert")
    return _view(row)


def get_artifact(artifact_id: str, *, db_path: Path | str) -> ArtifactView:
    """Read one artifact on a read-only connection (§6.2: GET never writes)."""
    identifier = _readable_identifier(artifact_id)
    with readonly_connection(Path(db_path)) as conn:
        row = None if identifier is None else _get_artifact_row(conn, identifier)
    if row is None:
        # Frozen domain code; no new code is introduced for "this id has no row".
        raise ArtifactError("RESOURCE_NOT_FOUND", "交互内容不存在。", 404)
    return _view(row)


# ---------------------------------------------------------------------------
# Stored row -> wire view
# ---------------------------------------------------------------------------


def _view(row: Mapping[str, Any]) -> ArtifactView:
    return ArtifactView(
        artifactId=row["id"],
        kind=row["kind"],
        title=row["title"],
        rendererKind=row["renderer_kind"],
        schemaVersion=int(row["schema_version"]),
        catalogVersion=int(row["catalog_version"]),
        raw=row["raw"],
        document=json.loads(row["document_json"]),
        sources=json.loads(row["sources_json"]),
        ephemeral=bool(row["ephemeral"]),
        revision=int(row["revision"]),
        runId=row["run_id"],
        createdAt=row["created_at"],
        updatedAt=row["updated_at"],
    )


# ---------------------------------------------------------------------------
# Validation: shape only, never the component tree
# ---------------------------------------------------------------------------


def _require_kind(value: object) -> str:
    if not isinstance(value, str) or value not in ARTIFACT_KINDS:
        raise ValueError(f"kind 必须是 {'/'.join(ARTIFACT_KINDS)} 之一，收到 {value!r}。")
    return value


def _require_title(value: object) -> str:
    if not isinstance(value, str):
        raise ValueError("title 必须是字符串。")
    title = value.strip()
    if not title:
        raise ValueError("title 不能为空。")
    return title


def _require_raw(value: object) -> str:
    if not isinstance(value, str):
        raise ValueError("raw 必须是字符串。")
    return value


def _require_version(value: object, *, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"{field} 必须是从 1 开始的整数，收到 {value!r}。")
    return value


def _require_flag(value: object) -> bool:
    if not isinstance(value, bool):
        raise ValueError("ephemeral 必须是布尔值。")
    return value


def _optional_text(value: object) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError("run_id 必须是字符串或 None。")
    text = value.strip()
    return text or None


def _serialize_document(document: object) -> str:
    """Store the component tree verbatim; only serializability is checked here."""
    try:
        return json.dumps(document, ensure_ascii=False)
    except (TypeError, ValueError) as exc:
        raise ValueError("document 无法序列化为 JSON。") from exc


def _serialize_sources(sources: object) -> str:
    if isinstance(sources, (str, bytes)) or not isinstance(sources, Sequence):
        raise ValueError("sources 必须是数组。")
    for candidate in sources:
        if not isinstance(candidate, Mapping):
            raise ValueError("sources 的每一项都必须是对象。")
    try:
        return json.dumps(list(sources), ensure_ascii=False)
    except (TypeError, ValueError) as exc:
        raise ValueError("sources 无法序列化为 JSON。") from exc


def _readable_identifier(value: object) -> str | None:
    """A stored id is ``art_<hex>``; anything else cannot match a row."""
    if not isinstance(value, str):
        return None
    identifier = value.strip()
    if not identifier or len(identifier) > MAX_IDENTIFIER_LENGTH:
        return None
    return identifier


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")
