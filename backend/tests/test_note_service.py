"""NoteService: revision conflicts, idempotent replay, soft delete, real SQLite.

The service owns the decisions (plan §5.4, DESKTOP_V1_CONTRACTS §1.3), so these
tests go through the public functions against a real migrated database instead
of mocking storage. Storage primitives are covered by `test_note_migration.py`.
"""
from __future__ import annotations

import hashlib
from contextlib import closing
from pathlib import Path

import pytest

from app.services import note_service
from app.storage import database


@pytest.fixture()
def db_path(tmp_path: Path) -> Path:
    path = tmp_path / "index" / "zhifan.sqlite3"
    database.init_database(path)
    return path


def _revisions(db_path: Path, note_id: str) -> list[tuple[int, str, str]]:
    with closing(database.get_connection(db_path)) as conn:
        return [
            (int(row["revision"]), row["title"], row["body_markdown"])
            for row in conn.execute(
                "SELECT revision, title, body_markdown FROM note_revisions"
                " WHERE note_id = ? ORDER BY revision",
                (note_id,),
            )
        ]


def _note_row(db_path: Path, note_id: str) -> dict:
    with closing(database.get_connection(db_path)) as conn:
        row = conn.execute("SELECT * FROM notes WHERE id = ?", (note_id,)).fetchone()
    return dict(row)


def test_create_returns_revision_one_and_the_exact_markdown(db_path: Path) -> None:
    body = '第一段\n\n- 列表项\n- 另一项\n\n```python\nprint("中文 IME 与空格保留")\n```\n'
    created = note_service.create_note(
        db_path=db_path,
        title="二分查找笔记",
        body_markdown=body,
        idempotency_key="key-create-1",
    )

    assert created["status"] == "applied"
    assert created["resourceIds"] == [created["note"]["id"]]
    assert created["revisions"] == {created["note"]["id"]: 1}
    note = note_service.get_note(created["note"]["id"], db_path=db_path)
    assert note["title"] == "二分查找笔记"
    assert note["bodyMarkdown"] == body
    assert note["revision"] == 1
    assert note["deletedAt"] is None
    # Exactly one revision row: creation writes no draft, no second copy.
    assert _revisions(db_path, note["id"]) == [(1, "二分查找笔记", body)]


def test_update_appends_a_revision_and_never_rewrites_the_previous_one(db_path: Path) -> None:
    created = note_service.create_note(
        db_path=db_path, title="草稿", body_markdown="第一版", idempotency_key="create"
    )
    note_id = created["note"]["id"]

    updated = note_service.update_note(
        note_id,
        expected_revision=1,
        idempotency_key="save-1",
        db_path=db_path,
        body_markdown="第二版",
    )

    assert updated["status"] == "applied"
    assert updated["note"]["revision"] == 2
    assert updated["note"]["bodyMarkdown"] == "第二版"
    assert _revisions(db_path, note_id) == [(1, "草稿", "第一版"), (2, "草稿", "第二版")]


def test_a_stale_expected_revision_is_refused_and_writes_nothing(db_path: Path) -> None:
    created = note_service.create_note(
        db_path=db_path, title="笔记", body_markdown="v1", idempotency_key="create"
    )
    note_id = created["note"]["id"]
    note_service.update_note(
        note_id, expected_revision=1, idempotency_key="save-1", db_path=db_path, body_markdown="v2"
    )

    with pytest.raises(note_service.NoteError) as raised:
        note_service.update_note(
            note_id,
            expected_revision=1,  # stale: another writer already produced revision 2
            idempotency_key="save-2",
            db_path=db_path,
            body_markdown="覆盖别人",
        )

    assert raised.value.code == "REVISION_CONFLICT"
    assert raised.value.status == 409
    assert raised.value.details == {"noteId": note_id, "currentRevision": 2}
    assert note_service.get_note(note_id, db_path=db_path)["revision"] == 2
    assert len(_revisions(db_path, note_id)) == 2, "a refused write must not append"


def test_replaying_the_same_save_returns_the_recorded_revision(db_path: Path) -> None:
    created = note_service.create_note(
        db_path=db_path, title="笔记", body_markdown="v1", idempotency_key="create"
    )
    note_id = created["note"]["id"]

    first = note_service.update_note(
        note_id, expected_revision=1, idempotency_key="save-1", db_path=db_path, body_markdown="v2"
    )
    replay = note_service.update_note(
        note_id, expected_revision=1, idempotency_key="save-1", db_path=db_path, body_markdown="v2"
    )

    assert first["status"] == "applied"
    assert replay["status"] == "already_applied"
    assert replay["note"]["revision"] == 2
    assert replay["revisions"] == {note_id: 2}
    assert len(_revisions(db_path, note_id)) == 2


def test_reusing_a_key_for_different_content_is_an_idempotency_conflict(db_path: Path) -> None:
    created = note_service.create_note(
        db_path=db_path, title="笔记", body_markdown="v1", idempotency_key="create"
    )
    note_id = created["note"]["id"]
    note_service.update_note(
        note_id, expected_revision=1, idempotency_key="save-1", db_path=db_path, body_markdown="v2"
    )

    with pytest.raises(note_service.NoteError) as raised:
        note_service.update_note(
            note_id,
            expected_revision=2,
            idempotency_key="save-1",
            db_path=db_path,
            body_markdown="换了内容",
        )

    assert raised.value.code == "IDEMPOTENCY_CONFLICT"
    assert raised.value.status == 409
    assert len(_revisions(db_path, note_id)) == 2


def test_create_replay_creates_one_note_and_rejects_a_changed_payload(db_path: Path) -> None:
    first = note_service.create_note(
        db_path=db_path, title="只建一次", body_markdown="正文", idempotency_key="create-1"
    )
    replay = note_service.create_note(
        db_path=db_path, title="只建一次", body_markdown="正文", idempotency_key="create-1"
    )
    assert replay["status"] == "already_applied"
    assert replay["note"]["id"] == first["note"]["id"]
    assert note_service.list_notes(db_path=db_path)["total"] == 1

    with pytest.raises(note_service.NoteError) as raised:
        note_service.create_note(
            db_path=db_path, title="只建一次", body_markdown="改了正文", idempotency_key="create-1"
        )
    assert raised.value.code == "IDEMPOTENCY_CONFLICT"


def test_a_reused_note_id_is_refused_instead_of_forking_history(db_path: Path) -> None:
    note_service.create_note(
        db_path=db_path, title="一", body_markdown="", idempotency_key="create-1", note_id="note-x"
    )
    with pytest.raises(note_service.NoteError) as raised:
        note_service.create_note(
            db_path=db_path, title="二", body_markdown="", idempotency_key="create-2", note_id="note-x"
        )
    assert raised.value.code == "IDEMPOTENCY_CONFLICT"
    assert note_service.list_notes(db_path=db_path)["total"] == 1


def test_soft_delete_keeps_history_and_hides_the_note(db_path: Path) -> None:
    created = note_service.create_note(
        db_path=db_path, title="要删的", body_markdown="保留正文", idempotency_key="create"
    )
    note_id = created["note"]["id"]

    deleted = note_service.soft_delete_note(note_id, db_path=db_path, expected_revision=1)
    assert deleted["status"] == "applied"
    assert deleted["note"]["deletedAt"] is not None
    assert deleted["note"]["revision"] == 1

    with pytest.raises(note_service.NoteError) as missing:
        note_service.get_note(note_id, db_path=db_path)
    assert missing.value.code == "RESOURCE_NOT_FOUND"
    assert note_service.get_note(note_id, db_path=db_path, include_deleted=True)["deletedAt"]
    assert note_service.list_notes(db_path=db_path)["total"] == 0
    assert note_service.list_notes(db_path=db_path, include_deleted=True)["total"] == 1
    # The revision trail is intact: deletion is a state, not a purge.
    assert _revisions(db_path, note_id) == [(1, "要删的", "保留正文")]

    stamp = _note_row(db_path, note_id)["deleted_at"]
    again = note_service.soft_delete_note(note_id, db_path=db_path, expected_revision=1)
    assert again["status"] == "already_applied"
    assert _note_row(db_path, note_id)["deleted_at"] == stamp


def test_a_deleted_note_cannot_be_edited(db_path: Path) -> None:
    created = note_service.create_note(
        db_path=db_path, title="已删", body_markdown="v1", idempotency_key="create"
    )
    note_id = created["note"]["id"]
    note_service.soft_delete_note(note_id, db_path=db_path, expected_revision=1)

    with pytest.raises(note_service.NoteError) as raised:
        note_service.update_note(
            note_id, expected_revision=1, idempotency_key="save-1", db_path=db_path, body_markdown="v2"
        )
    assert raised.value.code == "RESOURCE_NOT_FOUND"
    assert len(_revisions(db_path, note_id)) == 1


def test_deleting_with_a_stale_revision_conflicts(db_path: Path) -> None:
    created = note_service.create_note(
        db_path=db_path, title="笔记", body_markdown="v1", idempotency_key="create"
    )
    note_id = created["note"]["id"]
    note_service.update_note(
        note_id, expected_revision=1, idempotency_key="save-1", db_path=db_path, body_markdown="v2"
    )

    with pytest.raises(note_service.NoteError) as raised:
        note_service.soft_delete_note(note_id, db_path=db_path, expected_revision=1)
    assert raised.value.code == "REVISION_CONFLICT"
    assert _note_row(db_path, note_id)["deleted_at"] is None


def test_list_reports_total_and_orders_by_recent_update(db_path: Path) -> None:
    older = note_service.create_note(
        db_path=db_path, title="旧", body_markdown="", idempotency_key="create-old"
    )["note"]["id"]
    newer = note_service.create_note(
        db_path=db_path, title="新", body_markdown="", idempotency_key="create-new"
    )["note"]["id"]
    note_service.update_note(
        older, expected_revision=1, idempotency_key="touch-old", db_path=db_path, body_markdown="改"
    )

    page = note_service.list_notes(db_path=db_path)
    assert page["total"] == 2
    assert page["limit"] == note_service.DEFAULT_LIST_LIMIT
    assert page["offset"] == 0
    assert [item["id"] for item in page["items"]] == [older, newer]

    second = note_service.list_notes(db_path=db_path, limit=1, offset=1)
    assert second["total"] == 2
    assert [item["id"] for item in second["items"]] == [newer]


def test_reads_do_not_modify_the_database_file(db_path: Path) -> None:
    created = note_service.create_note(
        db_path=db_path, title="只读", body_markdown="正文", idempotency_key="create"
    )
    before = hashlib.sha256(db_path.read_bytes()).hexdigest()

    note_service.get_note(created["note"]["id"], db_path=db_path)
    note_service.list_notes(db_path=db_path)

    assert hashlib.sha256(db_path.read_bytes()).hexdigest() == before


def test_an_unmigrated_database_reports_migration_required(tmp_path: Path) -> None:
    empty = tmp_path / "index" / "zhifan.sqlite3"
    empty.parent.mkdir(parents=True)

    with pytest.raises(note_service.NoteError) as created:
        note_service.create_note(
            db_path=empty, title="笔记", body_markdown="", idempotency_key="create"
        )
    assert created.value.code == "MIGRATION_REQUIRED"
    assert created.value.status == 503

    with pytest.raises(note_service.NoteError) as listed:
        note_service.list_notes(db_path=empty)
    assert listed.value.code == "MIGRATION_REQUIRED"


def test_input_validation_refuses_states_the_schema_would_have_to_guess(db_path: Path) -> None:
    with pytest.raises(note_service.NoteError) as blank_title:
        note_service.create_note(db_path=db_path, title="   ", body_markdown="")
    assert blank_title.value.code == "INVALID_NOTE_INPUT"

    with pytest.raises(note_service.NoteError) as long_title:
        note_service.create_note(db_path=db_path, title="长" * 201, body_markdown="")
    assert long_title.value.code == "INVALID_NOTE_INPUT"

    created = note_service.create_note(
        db_path=db_path, title="笔记", body_markdown="v1", idempotency_key="create"
    )
    note_id = created["note"]["id"]

    with pytest.raises(note_service.NoteError) as nothing:
        note_service.update_note(
            note_id, expected_revision=1, idempotency_key="save-1", db_path=db_path
        )
    assert nothing.value.code == "INVALID_NOTE_INPUT"

    with pytest.raises(note_service.NoteError) as bad_revision:
        note_service.update_note(
            note_id, expected_revision=0, idempotency_key="save-2", db_path=db_path, title="新"
        )
    assert bad_revision.value.code == "INVALID_NOTE_INPUT"

    with pytest.raises(note_service.NoteError) as no_key:
        note_service.update_note(
            note_id, expected_revision=1, idempotency_key="  ", db_path=db_path, title="新"
        )
    assert no_key.value.code == "INVALID_NOTE_INPUT"

    with pytest.raises(note_service.NoteError) as bad_limit:
        note_service.list_notes(db_path=db_path, limit=0)
    assert bad_limit.value.code == "INVALID_NOTE_INPUT"


def test_a_missing_note_is_not_found_on_every_entry_point(db_path: Path) -> None:
    for call in (
        lambda: note_service.get_note("nope", db_path=db_path),
        lambda: note_service.update_note(
            "nope", expected_revision=1, idempotency_key="save-1", db_path=db_path, title="x"
        ),
        lambda: note_service.soft_delete_note("nope", db_path=db_path),
    ):
        with pytest.raises(note_service.NoteError) as raised:
            call()
        assert raised.value.code == "RESOURCE_NOT_FOUND"
        assert raised.value.status == 404


def test_title_only_update_keeps_the_body_and_vice_versa(db_path: Path) -> None:
    created = note_service.create_note(
        db_path=db_path, title="原标题", body_markdown="原正文", idempotency_key="create"
    )
    note_id = created["note"]["id"]

    renamed = note_service.update_note(
        note_id, expected_revision=1, idempotency_key="save-1", db_path=db_path, title="新标题"
    )
    assert renamed["note"]["title"] == "新标题"
    assert renamed["note"]["bodyMarkdown"] == "原正文"

    retitled = note_service.update_note(
        note_id, expected_revision=2, idempotency_key="save-2", db_path=db_path, body_markdown="新正文"
    )
    assert retitled["note"]["title"] == "新标题"
    assert retitled["note"]["bodyMarkdown"] == "新正文"


# ---------------------------------------------------------------------------
# The idempotency key is refused at the owner, not by SQLite (#576)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("blank", ["", " ", "   ", "\t", "\n  "])
def test_a_blank_idempotency_key_is_a_client_error_not_an_integrity_error(
    db_path: Path, blank: str
) -> None:
    """``"   "`` is not a key.

    The public wrappers already refused it, but ``create_note_in_tx`` /
    ``update_note_in_tx`` are the owners the study-thread service and the agent's
    ``note.create`` tool call directly. A blank key reached SQLite there and came
    back as ``CHECK constraint failed: idempotency_key`` — a 500 for what is a
    caller's input error.
    """
    with closing(database.get_connection(db_path)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        with pytest.raises(note_service.NoteError) as raised:
            note_service.create_note_in_tx(conn, title="标题", idempotency_key=blank)
        assert raised.value.code == "INVALID_NOTE_INPUT"
        conn.rollback()

    created = note_service.create_note(db_path=db_path, title="标题", body_markdown="正文")
    note_id = created["note"]["id"]

    with closing(database.get_connection(db_path)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        with pytest.raises(note_service.NoteError) as raised:
            note_service.update_note_in_tx(
                conn, note_id, expected_revision=1, body_markdown="新正文", idempotency_key=blank
            )
        assert raised.value.code == "INVALID_NOTE_INPUT"
        conn.rollback()

    # Nothing was written by either refusal.
    assert _revisions(db_path, note_id) == [(1, "标题", "正文")]


def test_a_blank_idempotency_key_never_reaches_the_revision_table(db_path: Path) -> None:
    with closing(database.get_connection(db_path)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        with pytest.raises(note_service.NoteError):
            note_service.create_note_in_tx(conn, title="标题", idempotency_key="  ")
        conn.rollback()

    with closing(database.get_connection(db_path)) as conn:
        assert conn.execute("SELECT COUNT(*) FROM notes").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM note_revisions").fetchone()[0] == 0
