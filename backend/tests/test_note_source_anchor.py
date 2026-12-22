"""#1186: an excerpted reading location, frozen and checked against its owners.

Two facts are asserted here and nowhere else:

* the note owner stores **one** frozen location for a note, written in the same
  transaction as note revision 1;
* whether that location still reads is derived on every read from the material's
  own evidence (``documents.current_content_revision_id`` /
  ``learning_units.content_revision_id``) and its own reader - never stored, never
  re-pointed at the current revision.

The verification of the selection itself is ``selection_context``'s contract and
has its own tests (``test_agent_reading_selection``); this file only asserts that
its refusals reach the note command unchanged, and that an accepted one becomes a
row.
"""
from __future__ import annotations

from contextlib import closing
from pathlib import Path

import pytest

from app.services import document_reading, note_service, note_source_anchor
from app.services.agent import selection_context
from app.services.document_ingestion import ingest_parsed_document
from app.services.document_parsers import parse_markdown
from app.services.learning_unit_service import (
    generate_learning_units_for_document,
    save_learning_units,
)
from app.storage import database
from app.storage.note_source_anchor_repository import insert_note_source_anchor

SOURCE = (
    "# 第三章 推理\n\n"
    "## 第一节 相关性\n\n"
    "相关性不等于因果性，这是本段要记住的判断。\n\n"
    "## 第二节 验证\n\n"
    "第二段的独有标记：验证要靠可复现的例子。\n"
)
QUOTE = "相关性不等于因果性"
LEARNING_FACT_TABLES = (
    "answer_attempts",
    "learning_observations",
    "learning_activities",
    "weakness_items",
    "review_tasks",
    "review_sessions",
    "fsrs_cards",
    "artifacts",
    "study_threads",
    "decision_traces",
)


@pytest.fixture()
def material(tmp_path: Path) -> tuple[Path, str, str, dict]:
    data_dir = tmp_path / "excerpt-data"
    db_path = data_dir / "index" / "zhifan.sqlite3"
    database.init_database(db_path)
    source_path = tmp_path / "excerpt.md"
    source_path.write_text(SOURCE, encoding="utf-8", newline="\n")
    ingested = ingest_parsed_document(
        parse_markdown(source_path), source_path, db_path=db_path, data_dir=data_dir
    )
    units = generate_learning_units_for_document(ingested.documentId, db_path=db_path)
    save_learning_units(ingested.documentId, units, db_path=db_path)
    reading = document_reading.read_learning_unit(
        ingested.documentId, units[0].id, db_path=db_path
    )
    return db_path, ingested.documentId, units[0].id, reading


def _block(reading: dict) -> dict:
    return next(block for block in reading["blocks"] if QUOTE in block["text"])


def _selection(document_id: str, unit_id: str, reading: dict, **overrides) -> dict:
    block = _block(reading)
    start = block["text"].index(QUOTE)
    payload = {
        "documentId": document_id,
        "learningUnitId": unit_id,
        "contentRevisionId": reading["contentRevisionId"],
        "blockId": block["id"],
        "charStart": start,
        "charEnd": start + len(QUOTE),
        "quote": QUOTE,
    }
    payload.update(overrides)
    return payload


def _excerpt(db_path: Path, document_id: str, unit_id: str, reading: dict, **overrides):
    payload = {
        "selection": _selection(document_id, unit_id, reading),
        "idempotency_key": "excerpt-1",
    }
    payload.update(overrides)
    return note_source_anchor.create_note_excerpt(db_path=db_path, **payload)


def _counts(db_path: Path) -> dict[str, int]:
    with closing(database.get_connection(db_path)) as conn:
        return {
            table: conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            for table in LEARNING_FACT_TABLES
        }


def _anchor_row(db_path: Path, note_id: str):
    with closing(database.get_connection(db_path)) as conn:
        return conn.execute(
            "SELECT * FROM note_source_anchors WHERE note_id = ?", (note_id,)
        ).fetchone()


def test_the_excerpt_stores_one_frozen_location_and_no_learning_fact(
    material: tuple[Path, str, str, dict],
) -> None:
    db_path, document_id, unit_id, reading = material
    before = _counts(db_path)
    block = _block(reading)

    result = _excerpt(db_path, document_id, unit_id, reading)

    note = result["note"]
    assert result["status"] == "applied"
    assert result["revisions"] == {note["id"]: 1}
    assert note["title"] == QUOTE
    assert note["bodyMarkdown"] == QUOTE
    anchor = note["sourceAnchor"]
    assert anchor["documentId"] == document_id
    assert anchor["learningUnitId"] == unit_id
    assert anchor["contentRevisionId"] == reading["contentRevisionId"]
    assert anchor["blockId"] == block["id"]
    assert anchor["charStart"] == block["text"].index(QUOTE)
    assert anchor["charEnd"] == anchor["charStart"] + len(QUOTE)
    assert anchor["quote"] == QUOTE
    assert anchor["chunkIds"] == block["chunkIds"]
    assert anchor["section"] == block["section"]
    assert anchor["documentTitle"] == reading["documentTitle"]
    assert anchor["unitTitle"] == reading["unitTitle"]
    assert (anchor["status"], anchor["reason"]) == ("ready", None)
    assert _counts(db_path) == before, "an excerpt is a note write, not a learning fact"

    row = _anchor_row(db_path, note["id"])
    assert row["content_revision_id"] == reading["contentRevisionId"]
    assert row["char_start"] == anchor["charStart"]


def test_the_body_stays_the_learners_text_and_a_save_keeps_the_anchor(
    material: tuple[Path, str, str, dict],
) -> None:
    db_path, document_id, unit_id, reading = material
    note = _excerpt(db_path, document_id, unit_id, reading)["note"]

    saved = note_service.update_note(
        note["id"],
        expected_revision=1,
        idempotency_key="save-1",
        body_markdown="自己的理解：相关性不是因果性。",
        db_path=db_path,
    )["note"]

    assert saved["revision"] == 2
    assert saved["bodyMarkdown"] == "自己的理解：相关性不是因果性。"
    fetched = note_source_anchor.get_note_with_source_anchor(note["id"], db_path=db_path)
    assert fetched["sourceAnchor"]["quote"] == QUOTE
    assert fetched["sourceAnchor"]["contentRevisionId"] == reading["contentRevisionId"]
    assert fetched["sourceAnchor"]["status"] == "ready"


def test_a_replay_returns_the_same_note_and_a_changed_payload_conflicts(
    material: tuple[Path, str, str, dict],
) -> None:
    db_path, document_id, unit_id, reading = material
    first = _excerpt(db_path, document_id, unit_id, reading)
    replay = _excerpt(db_path, document_id, unit_id, reading)

    assert replay["status"] == "already_applied"
    assert replay["note"]["id"] == first["note"]["id"]
    with closing(database.get_connection(db_path)) as conn:
        assert conn.execute("SELECT COUNT(*) FROM notes").fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM note_source_anchors").fetchone()[0] == 1

    with pytest.raises(note_service.NoteError) as conflict:
        _excerpt(db_path, document_id, unit_id, reading, body_markdown="另一个正文")
    assert conflict.value.code == "IDEMPOTENCY_CONFLICT"


def test_a_descriptor_without_a_revision_is_refused_before_any_write(
    material: tuple[Path, str, str, dict],
) -> None:
    db_path, document_id, unit_id, reading = material

    with pytest.raises(selection_context.InvalidSelection) as refused:
        _excerpt(db_path, document_id, unit_id, reading, selection=_selection(
            document_id, unit_id, reading, contentRevisionId=None
        ))

    assert refused.value.code == "VALIDATION_FAILED"
    assert "修订" in str(refused.value), "the refusal must name the missing revision"
    with closing(database.get_connection(db_path)) as conn:
        assert conn.execute("SELECT COUNT(*) FROM notes").fetchone()[0] == 0


def test_an_unorganized_document_cannot_be_anchored(
    material: tuple[Path, str, str, dict],
) -> None:
    db_path, document_id, unit_id, reading = material

    with pytest.raises(selection_context.InvalidSelection) as refused:
        _excerpt(
            db_path,
            document_id,
            unit_id,
            reading,
            selection=_selection(document_id, unit_id, reading, learningUnitId=None),
        )

    assert refused.value.code == "VALIDATION_FAILED"
    assert "learningUnitId" in str(refused.value)


def test_a_selected_revision_the_material_no_longer_reads_is_stale(
    material: tuple[Path, str, str, dict],
) -> None:
    db_path, document_id, unit_id, reading = material

    with pytest.raises(selection_context.SelectionRevisionStale) as stale:
        _excerpt(
            db_path,
            document_id,
            unit_id,
            reading,
            selection=_selection(document_id, unit_id, reading, contentRevisionId="rev_gone"),
        )

    assert stale.value.code == "STALE_CONTEXT"
    with closing(database.get_connection(db_path)) as conn:
        assert conn.execute("SELECT COUNT(*) FROM notes").fetchone()[0] == 0


def test_a_revision_that_moved_reads_as_stale_instead_of_jumping_to_now(
    material: tuple[Path, str, str, dict],
) -> None:
    db_path, document_id, unit_id, reading = material
    note = _excerpt(db_path, document_id, unit_id, reading)["note"]

    # The state a reprocess leaves once the chapter no longer retains the
    # revision it was excerpted from: the document moved on and nothing names the
    # frozen revision any more.
    with closing(database.get_connection(db_path)) as conn:
        conn.execute(
            "UPDATE documents SET current_content_revision_id = 'rev_next' WHERE id = ?",
            (document_id,),
        )
        conn.execute(
            "UPDATE learning_units SET content_revision_id = 'rev_next' WHERE id = ?",
            (unit_id,),
        )
        conn.commit()

    anchor = note_source_anchor.read_source_anchor(note["id"], db_path=db_path)
    assert anchor["status"] == "stale-revision"
    assert anchor["reason"] == "document_revision_changed"
    assert anchor["contentRevisionId"] == reading["contentRevisionId"], (
        "the frozen revision is never rewritten to the current one"
    )
    assert anchor["quote"] == QUOTE
    assert anchor["documentTitle"] == reading["documentTitle"]


def test_a_missing_unit_reads_as_missing_and_keeps_the_labels(
    material: tuple[Path, str, str, dict],
) -> None:
    db_path, document_id, unit_id, reading = material
    note = _excerpt(db_path, document_id, unit_id, reading)["note"]

    with closing(database.get_connection(db_path)) as conn:
        conn.execute("DELETE FROM learning_units WHERE document_id = ?", (document_id,))
        conn.commit()

    anchor = note_source_anchor.read_source_anchor(note["id"], db_path=db_path)
    assert (anchor["status"], anchor["reason"]) == ("missing", "learning_unit_not_found")
    assert anchor["unitTitle"] == reading["unitTitle"]
    assert anchor["documentTitle"] == reading["documentTitle"]


def _drifted_anchor(material: tuple[Path, str, str, dict], **overrides) -> str:
    """A second note whose stored location does not match the retained text.

    The excerpt's own row is frozen by a trigger, so the only way to state "this
    is what was stored" for a location the reader must refuse is to store it.
    """
    db_path, document_id, unit_id, reading = material
    block = _block(reading)
    start = block["text"].index(QUOTE)
    frozen = {
        "documentId": document_id,
        "learningUnitId": unit_id,
        "contentRevisionId": reading["contentRevisionId"],
        "blockId": block["id"],
        "charStart": start,
        "charEnd": start + len(QUOTE),
        "quote": QUOTE,
        "chunkIds": list(block["chunkIds"]),
        "pageNumber": None,
        "section": block["section"],
        "documentTitle": reading["documentTitle"],
        "unitTitle": reading["unitTitle"],
    }
    frozen.update(overrides)
    with closing(database.get_connection(db_path)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute(
            "INSERT INTO notes (id, current_revision, created_at, updated_at)"
            " VALUES ('note-drift', 1, '2026-01-01T00:00:00+00:00', '2026-01-01T00:00:00+00:00')"
        )
        conn.execute(
            "INSERT INTO note_revisions (note_id, revision, title, body_markdown, created_at)"
            " VALUES ('note-drift', 1, '漂移对照', '', '2026-01-01T00:00:00+00:00')"
        )
        insert_note_source_anchor(
            conn, note_id="note-drift", anchor=frozen, created_at="2026-01-01T00:00:00+00:00"
        )
        conn.commit()
    return "note-drift"


def test_a_block_that_left_the_unit_reads_as_block_missing(
    material: tuple[Path, str, str, dict],
) -> None:
    note_id = _drifted_anchor(material, blockId="block-not-here")

    anchor = note_source_anchor.read_source_anchor(note_id, db_path=material[0])
    assert (anchor["status"], anchor["reason"]) == (
        "block-missing",
        "block_not_in_learning_unit",
    )


def test_a_quote_that_no_longer_sits_at_the_offsets_is_reported(
    material: tuple[Path, str, str, dict],
) -> None:
    note_id = _drifted_anchor(material, charStart=0, charEnd=1)

    anchor = note_source_anchor.read_source_anchor(note_id, db_path=material[0])
    assert (anchor["status"], anchor["reason"]) == ("quote-mismatch", "quote_mismatch")


def test_a_note_without_an_anchor_reads_as_null(material: tuple[Path, str, str, dict]) -> None:
    db_path, _, _, _ = material
    created = note_service.create_note(
        title="独立笔记", body_markdown="没有摘录", idempotency_key="plain-1", db_path=db_path
    )

    assert note_source_anchor.read_source_anchor(
        created["note"]["id"], db_path=db_path
    ) is None
    assert (
        note_source_anchor.get_note_with_source_anchor(
            created["note"]["id"], db_path=db_path
        )["sourceAnchor"]
        is None
    )
