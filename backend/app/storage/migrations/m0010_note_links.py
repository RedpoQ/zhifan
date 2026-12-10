"""0010: stable bidirectional links between notes.

Semantics (plan §5.4, A16/A17):

* a link is ``[[label]]`` written in the body, but it is **stored as an id**:
  ``target_note_id`` is the stable note id, resolved once, at save time. Renaming
  or moving the target therefore cannot break a link - the id never changes, and
  the readable ``label`` is kept next to it for display;
* resolution has three outcomes and the database stores which one happened:

  - ``resolved``   exactly one live note carries that title -> id recorded;
  - ``unresolved`` no live note carries it yet -> ``target_note_id`` stays NULL,
    and **no note is created**. A link is not a "create this note" request;
  - ``ambiguous``  several live notes share the title -> ``target_note_id`` stays
    NULL and the candidates are recorded. Picking the first one silently would be
    the exact bug A17 calls out, so the schema cannot express it: the CHECK below
    ties ``target_note_id`` to ``resolution``;

* "the target was deleted" is *not* a fourth stored state. It is derived on read
  from ``notes.deleted_at``; storing it would go stale the moment a note is
  restored, and the contract asks for a hint, not a duplicate lifecycle;
* ``note_links`` is **derived from the current revision**, not an append-only
  history: a save replaces the source's link set inside the same transaction as
  the revision insert. ``source_revision`` records which revision produced the
  rows, and every read joins on ``notes.current_revision`` so a stale row from a
  crash can never surface as a backlink;
* links are unique per ``(source, label)``: a body that mentions the same label
  twice produces one link, not two, because a link is a relation between notes,
  not an occurrence list. The parser is in ``note_service.parse_note_links`` -
  SQL cannot see ``[[...]]`` inside Markdown, so unlike the search index this
  one is maintained by the service, still inside the writer's transaction.

Backfill: notes that already had links in their current revision are indexed at
migration time, so a read right after the upgrade is not silently empty.
"""
from __future__ import annotations

import json
import sqlite3

from ..note_link_parser import parse_note_links
from ..note_link_resolution import classify_link_candidates
from . import Migration

RESOLUTIONS = ("resolved", "unresolved", "ambiguous")

TABLES = ("note_links",)

_RESOLUTION_CHECK = "(" + ", ".join(f"'{value}'" for value in RESOLUTIONS) + ")"

STATEMENTS: tuple[str, ...] = (
    f"""
    CREATE TABLE IF NOT EXISTS note_links (
      source_note_id TEXT NOT NULL,
      label TEXT NOT NULL CHECK(length(trim(label)) > 0 AND length(label) <= 200),
      source_revision INTEGER NOT NULL
        CHECK(typeof(source_revision) = 'integer' AND source_revision >= 1),
      target_note_id TEXT,
      resolution TEXT NOT NULL CHECK(resolution IN {_RESOLUTION_CHECK}),
      candidate_note_ids TEXT NOT NULL DEFAULT '[]'
        CHECK(json_valid(candidate_note_ids) AND json_type(candidate_note_ids) = 'array'),
      created_at TEXT NOT NULL CHECK(length(trim(created_at)) > 0),
      PRIMARY KEY (source_note_id, label),
      FOREIGN KEY(source_note_id) REFERENCES notes(id)
        ON DELETE RESTRICT ON UPDATE RESTRICT,
      FOREIGN KEY(target_note_id) REFERENCES notes(id)
        ON DELETE RESTRICT ON UPDATE RESTRICT,
      -- A resolved link must have a target; an unresolved/ambiguous one must not
      -- pretend to have one. This is the constraint that makes "silently link to
      -- the first same-titled note" unrepresentable.
      CHECK(
        (resolution = 'resolved' AND target_note_id IS NOT NULL)
        OR (resolution <> 'resolved' AND target_note_id IS NULL)
      ),
      CHECK(resolution <> 'ambiguous' OR json_array_length(candidate_note_ids) > 1)
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_note_links_target
    ON note_links(target_note_id, source_note_id)
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_note_links_source
    ON note_links(source_note_id, label)
    """,
    # The link set belongs to a revision, so it may be replaced - but only as a
    # set: a single row is never rewritten into a different relation.
    """
    CREATE TRIGGER IF NOT EXISTS note_links_no_target_rewrite
    BEFORE UPDATE ON note_links
    BEGIN
      SELECT RAISE(ABORT, 'note link rows are replaced, not rewritten')
        WHERE NEW.source_note_id <> OLD.source_note_id
           OR NEW.label <> OLD.label
           OR NEW.source_revision <> OLD.source_revision;
    END
    """,
)

#: Backfill labels that already exist in current revisions, so the first read
#: after the upgrade is not silently empty.
#:
#: Two pieces are shared with the live save path on purpose, because a second
#: copy of either would drift and the drift would be invisible (a wrong status,
#: not a crash):
#:
#: * the labels come from `note_link_parser` (one Markdown scanner);
#: * the decision comes from `note_link_resolution.classify_link_candidates`
#:   (one policy). An earlier version resolved in SQL against live notes only,
#:   so a link to a soft-deleted note was written as `unresolved` and the UI
#:   claimed the note never existed - the opposite of what a re-save produces.
#:
#: What stays local is only the *lookup*: this SELECT has to keep returning the
#: same rows a decade from now, so it is written out here rather than imported
#: from the evolving repository. It returns live and deleted notes alike, and the
#: shared classifier decides what that means.
_RESOLUTION_SQL = """
SELECT n.id AS id, n.deleted_at AS deleted_at
FROM notes AS n
JOIN note_revisions AS r ON r.note_id = n.id AND r.revision = n.current_revision
WHERE r.title = ?
ORDER BY n.id
"""

_INSERT_BACKFILL = """
INSERT OR IGNORE INTO note_links (
  source_note_id, label, source_revision, target_note_id, resolution,
  candidate_note_ids, created_at
) VALUES (?, ?, ?, ?, ?, ?, ?)
"""


def _resolve_target(connection: sqlite3.Connection, label: str) -> tuple[str | None, str, str]:
    """``(target_id, resolution, candidate_ids_json)`` for one label."""
    rows = connection.execute(_RESOLUTION_SQL, (label,)).fetchall()
    decision = classify_link_candidates(
        [(str(row[0]), row[1] is not None) for row in rows]
    )
    return (
        decision.target_note_id,
        decision.resolution,
        json.dumps(list(decision.candidate_note_ids), ensure_ascii=False),
    )


def _backfill(connection: sqlite3.Connection) -> None:
    rows = connection.execute(
        """
        SELECT n.id AS note_id, n.current_revision AS revision,
               r.body_markdown AS body_markdown, n.updated_at AS created_at
        FROM notes AS n
        JOIN note_revisions AS r ON r.note_id = n.id AND r.revision = n.current_revision
        """
    ).fetchall()
    for row in rows:
        for label in parse_note_links(str(row["body_markdown"] or "")):
            target, resolution, candidates = _resolve_target(connection, label)
            connection.execute(
                _INSERT_BACKFILL,
                (
                    row["note_id"],
                    label,
                    int(row["revision"]),
                    target,
                    resolution,
                    candidates,
                    row["created_at"],
                ),
            )


def apply(connection: sqlite3.Connection) -> None:
    """Create the link table and index the links the current revisions already hold."""
    for statement in STATEMENTS:
        connection.execute(statement)
    _backfill(connection)


MIGRATION = Migration(version="0010_note_links", name="note_links", apply=apply)
