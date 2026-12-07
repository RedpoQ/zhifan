"""0008 + NoteService organization/search: folders, tags, goal links, FTS index.

Plan §5.4 and the A16/A17 acceptance rows. What these tests hold the code to:

* organization never copies a body and never moves the revision counter;
* "未整理" is ``folder_id IS NULL`` - one definition, no synthetic row;
* deleting a folder or a tag never deletes a note;
* the search index follows the *current* revision and is written in the same
  transaction as the revision (a rollback takes the index entry with it);
* an empty query, an empty result and a failing database are three different
  outcomes, not one "empty" state.
"""
from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from app.services import note_service
from app.storage import database
from app.storage.migrations.m0008_note_organization import TABLES as ORG_TABLES
from app.storage.note_repository import (
    get_note_view,
    insert_note_revision,
)


@pytest.fixture()
def db_path(tmp_path: Path) -> Path:
    path = tmp_path / "index" / "zhifan.sqlite3"
    database.init_database(path)
    return path


def _note(db_path: Path, *, title: str = "二分查找", body: str = "每次把区间减半") -> dict:
    return note_service.create_note(
        db_path=db_path,
        title=title,
        body_markdown=body,
        idempotency_key=f"create-{title}-{body[:8]}",
    )["note"]


def _seed_goal(db_path: Path, goal_id: str) -> str:
    with closing(database.get_connection(db_path)) as conn:
        conn.execute(
            "INSERT INTO goals (id, created_at) VALUES (?, '2026-11-05T00:00:00+00:00')",
            (goal_id,),
        )
        conn.commit()
    return goal_id


def _revision_rows(db_path: Path, note_id: str) -> list[tuple[int, str, str]]:
    with closing(database.get_connection(db_path)) as conn:
        return [
            (int(row["revision"]), row["title"], row["body_markdown"])
            for row in conn.execute(
                "SELECT revision, title, body_markdown FROM note_revisions"
                " WHERE note_id = ? ORDER BY revision",
                (note_id,),
            )
        ]


def _index_rows(db_path: Path) -> list[tuple[str, int]]:
    with closing(database.get_connection(db_path)) as conn:
        return [
            (row["note_id"], int(row["revision"]))
            for row in conn.execute("SELECT note_id, revision FROM note_search_fts ORDER BY note_id")
        ]


# ---------------------------------------------------------------------------
# Migration
# ---------------------------------------------------------------------------


def test_the_organization_step_is_recorded_and_creates_every_declared_object(
    db_path: Path,
) -> None:
    with closing(database.get_connection(db_path)) as conn:
        ledger = [row["version"] for row in conn.execute("SELECT version FROM schema_migrations")]
        tables = {row["name"] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        columns = {row["name"] for row in conn.execute("PRAGMA table_info(notes)")}
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []

    assert "0008_note_organization" in ledger
    assert set(ORG_TABLES) <= tables
    assert {"notes", "note_revisions"} <= tables
    assert "folder_id" in columns
    # The body still lives only in the revisions table.
    assert "body_markdown" not in columns


def test_repeated_init_leaves_the_ledger_and_the_index_alone(db_path: Path) -> None:
    note = _note(db_path)
    before = _index_rows(db_path)
    with closing(database.get_connection(db_path)) as conn:
        ledger_before = [
            (row["version"], row["applied_at"])
            for row in conn.execute("SELECT version, applied_at FROM schema_migrations ORDER BY version")
        ]

    database.init_database(db_path)
    database.init_database(db_path)

    with closing(database.get_connection(db_path)) as conn:
        ledger_after = [
            (row["version"], row["applied_at"])
            for row in conn.execute("SELECT version, applied_at FROM schema_migrations ORDER BY version")
        ]
    assert ledger_after == ledger_before
    assert _index_rows(db_path) == before == [(note["id"], 1)]


def test_the_index_is_backfilled_for_notes_that_already_existed(db_path: Path) -> None:
    note = _note(db_path)
    # Simulate a database that reached 0003 without 0008: wipe the index and
    # re-run the step's own backfill on the same rows.
    with closing(database.get_connection(db_path)) as conn:
        conn.execute("DELETE FROM note_search_fts")
        conn.commit()
    from app.storage.migrations import m0008_note_organization

    with closing(database.get_connection(db_path)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        m0008_note_organization.apply(conn)
        conn.commit()

    assert _index_rows(db_path) == [(note["id"], 1)]


# ---------------------------------------------------------------------------
# Goal links: many relations, one body
# ---------------------------------------------------------------------------


def test_a_note_linked_to_two_goals_still_has_one_body(db_path: Path) -> None:
    note = _note(db_path, title="库存管理", body="唯一的一份正文")
    _seed_goal(db_path, "goal-1")
    _seed_goal(db_path, "goal-2")

    linked = note_service.set_note_goals(note["id"], db_path=db_path, goal_ids=["goal-1", "goal-2"])

    assert linked["goalIds"] == ["goal-1", "goal-2"]
    assert linked["revision"] == 1
    assert linked["bodyMarkdown"] == "唯一的一份正文"
    # One body: still a single revision row, and the API read agrees.
    assert _revision_rows(db_path, note["id"]) == [(1, "库存管理", "唯一的一份正文")]
    assert note_service.get_note(note["id"], db_path=db_path)["bodyMarkdown"] == "唯一的一份正文"

    # Removing one link leaves the other and, again, the body alone.
    only_second = note_service.set_note_goals(note["id"], db_path=db_path, goal_ids=["goal-2"])
    assert only_second["goalIds"] == ["goal-2"]
    assert _revision_rows(db_path, note["id"]) == [(1, "库存管理", "唯一的一份正文")]


def test_linking_an_unknown_goal_is_refused_and_writes_nothing(db_path: Path) -> None:
    note = _note(db_path)
    _seed_goal(db_path, "goal-1")
    note_service.set_note_goals(note["id"], db_path=db_path, goal_ids=["goal-1"])

    with pytest.raises(note_service.NoteError) as raised:
        note_service.set_note_goals(note["id"], db_path=db_path, goal_ids=["goal-1", "missing"])

    assert raised.value.code == "RESOURCE_NOT_FOUND"
    assert note_service.get_note(note["id"], db_path=db_path)["goalIds"] == ["goal-1"]


# ---------------------------------------------------------------------------
# Folders
# ---------------------------------------------------------------------------


def test_moving_a_note_to_a_folder_does_not_change_its_identity(db_path: Path) -> None:
    note = _note(db_path)
    folder = note_service.create_note_folder(db_path=db_path, name="算法")
    before = note_service.get_note(note["id"], db_path=db_path)

    moved = note_service.move_note_to_folder(note["id"], db_path=db_path, folder_id=folder["id"])

    assert moved["id"] == note["id"]
    assert moved["revision"] == before["revision"]
    assert moved["bodyMarkdown"] == before["bodyMarkdown"]
    assert moved["folderId"] == folder["id"]
    # Organizational change, not a content edit: the listing order is stable.
    assert moved["updatedAt"] == before["updatedAt"]
    assert _revision_rows(db_path, note["id"]) == [(1, "二分查找", "每次把区间减半")]

    in_folder = note_service.list_notes(db_path=db_path, folder_id=folder["id"])
    assert [item["id"] for item in in_folder["items"]] == [note["id"]]
    assert note_service.list_notes(db_path=db_path, unfiled=True)["total"] == 0


def test_unfiled_is_a_query_view_not_a_folder(db_path: Path) -> None:
    note = _note(db_path)
    folders = note_service.list_note_folders(db_path=db_path)

    assert folders["items"] == []
    assert folders["unfiledCount"] == 1
    assert note_service.get_note(note["id"], db_path=db_path)["folderId"] is None
    # Nothing named "未整理" exists as a row: the listing is derived.
    with closing(database.get_connection(db_path)) as conn:
        names = [row[0] for row in conn.execute("SELECT name FROM note_folders")]
    assert names == []


def test_renaming_a_folder_keeps_notes_inside_it(db_path: Path) -> None:
    note = _note(db_path)
    folder = note_service.create_note_folder(db_path=db_path, name="旧名")
    note_service.move_note_to_folder(note["id"], db_path=db_path, folder_id=folder["id"])

    renamed = note_service.rename_note_folder(folder["id"], db_path=db_path, name="新名")

    assert renamed["name"] == "新名"
    assert note_service.get_note(note["id"], db_path=db_path)["folderId"] == folder["id"]
    assert note_service.list_notes(db_path=db_path, folder_id=folder["id"])["total"] == 1


def test_deleting_a_folder_moves_its_notes_to_unfiled(db_path: Path) -> None:
    note = _note(db_path)
    folder = note_service.create_note_folder(db_path=db_path, name="要删的")
    note_service.move_note_to_folder(note["id"], db_path=db_path, folder_id=folder["id"])

    result = note_service.delete_note_folder(folder["id"], db_path=db_path)

    assert result["status"] == "applied"
    assert result["movedNoteCount"] == 1
    assert result["folder"]["deletedAt"] is not None

    still_there = note_service.get_note(note["id"], db_path=db_path)
    assert still_there["folderId"] is None
    assert still_there["bodyMarkdown"] == "每次把区间减半"
    assert note_service.list_note_folders(db_path=db_path)["items"] == []
    assert note_service.list_note_folders(db_path=db_path)["unfiledCount"] == 1
    with closing(database.get_connection(db_path)) as conn:
        assert conn.execute("SELECT COUNT(*) FROM note_folders").fetchone()[0] == 1


def test_folder_names_are_unique_among_live_siblings_only(db_path: Path) -> None:
    parent = note_service.create_note_folder(db_path=db_path, name="父")
    note_service.create_note_folder(db_path=db_path, name="子", parent_id=parent["id"])
    with pytest.raises(note_service.NoteError) as raised:
        note_service.create_note_folder(db_path=db_path, name="子", parent_id=parent["id"])
    assert raised.value.code == "IDEMPOTENCY_CONFLICT"

    # The same name under another parent is a different folder.
    other = note_service.create_note_folder(db_path=db_path, name="另一处")
    note_service.create_note_folder(db_path=db_path, name="子", parent_id=other["id"])

    # A deleted name becomes reusable; notes are not rewritten by that.
    child = next(
        item
        for item in note_service.list_note_folders(db_path=db_path)["items"]
        if item["name"] == "子" and item["parentId"] == parent["id"]
    )
    note_service.delete_note_folder(child["id"], db_path=db_path)
    again = note_service.create_note_folder(db_path=db_path, name="子", parent_id=parent["id"])
    assert again["name"] == "子"
    assert again["id"] != child["id"]


def test_a_folder_with_live_children_cannot_be_deleted(db_path: Path) -> None:
    parent = note_service.create_note_folder(db_path=db_path, name="父")
    child = note_service.create_note_folder(db_path=db_path, name="子", parent_id=parent["id"])

    with pytest.raises(note_service.NoteError) as raised:
        note_service.delete_note_folder(parent["id"], db_path=db_path)

    assert raised.value.code == "REVISION_CONFLICT"
    assert raised.value.details["childFolderIds"] == [child["id"]]
    assert len(note_service.list_note_folders(db_path=db_path)["items"]) == 2


def test_a_note_cannot_be_moved_to_a_missing_or_deleted_folder(db_path: Path) -> None:
    note = _note(db_path)
    folder = note_service.create_note_folder(db_path=db_path, name="临时")
    note_service.delete_note_folder(folder["id"], db_path=db_path)

    for target in ("missing", folder["id"]):
        with pytest.raises(note_service.NoteError) as raised:
            note_service.move_note_to_folder(note["id"], db_path=db_path, folder_id=target)
        assert raised.value.code == "RESOURCE_NOT_FOUND"


# ---------------------------------------------------------------------------
# Tags
# ---------------------------------------------------------------------------


def test_tags_are_relations_and_deleting_one_keeps_the_note(db_path: Path) -> None:
    note = _note(db_path)
    tag = note_service.create_note_tag(db_path=db_path, name="算法")
    other = note_service.create_note_tag(db_path=db_path, name="复习")

    tagged = note_service.set_note_tags(note["id"], db_path=db_path, tag_ids=[tag["id"], other["id"]])
    assert [item["name"] for item in tagged["tags"]] == ["复习", "算法"]
    assert tagged["bodyMarkdown"] == "每次把区间减半"
    assert _revision_rows(db_path, note["id"]) == [(1, "二分查找", "每次把区间减半")]

    deleted = note_service.delete_note_tag(tag["id"], db_path=db_path)
    assert deleted["detachedNoteCount"] == 1

    survived = note_service.get_note(note["id"], db_path=db_path)
    assert [item["name"] for item in survived["tags"]] == ["复习"]
    assert survived["bodyMarkdown"] == "每次把区间减半"
    assert note_service.list_note_tags(db_path=db_path)["items"][0]["noteCount"] == 1


def test_tag_names_are_case_insensitive_and_unique(db_path: Path) -> None:
    note_service.create_note_tag(db_path=db_path, name="Rust")
    with pytest.raises(note_service.NoteError) as raised:
        note_service.create_note_tag(db_path=db_path, name="rust")
    assert raised.value.code == "IDEMPOTENCY_CONFLICT"
    assert len(note_service.list_note_tags(db_path=db_path)["items"]) == 1


def test_setting_tags_is_idempotent_and_refuses_unknown_tags(db_path: Path) -> None:
    note = _note(db_path)
    tag = note_service.create_note_tag(db_path=db_path, name="a")

    first = note_service.set_note_tags(note["id"], db_path=db_path, tag_ids=[tag["id"]])
    second = note_service.set_note_tags(note["id"], db_path=db_path, tag_ids=[tag["id"], tag["id"]])
    assert first["tags"] == second["tags"]

    with pytest.raises(note_service.NoteError) as raised:
        note_service.set_note_tags(note["id"], db_path=db_path, tag_ids=["missing"])
    assert raised.value.code == "RESOURCE_NOT_FOUND"
    assert note_service.get_note(note["id"], db_path=db_path)["tags"] == second["tags"]


def test_organization_refuses_a_deleted_note(db_path: Path) -> None:
    note = _note(db_path)
    folder = note_service.create_note_folder(db_path=db_path, name="x")
    tag = note_service.create_note_tag(db_path=db_path, name="y")
    note_service.soft_delete_note(note["id"], db_path=db_path, expected_revision=1)

    for call in (
        lambda: note_service.move_note_to_folder(note["id"], db_path=db_path, folder_id=folder["id"]),
        lambda: note_service.set_note_tags(note["id"], db_path=db_path, tag_ids=[tag["id"]]),
        lambda: note_service.set_note_goals(note["id"], db_path=db_path, goal_ids=[]),
    ):
        with pytest.raises(note_service.NoteError) as raised:
            call()
        assert raised.value.code == "RESOURCE_NOT_FOUND"


# ---------------------------------------------------------------------------
# Search
# ---------------------------------------------------------------------------


def test_search_matches_title_and_body_with_an_excerpt(db_path: Path) -> None:
    note = _note(db_path, title="二分查找笔记", body="每次把区间减半，注意边界条件")

    by_body = note_service.search_notes(db_path=db_path, query="边界条件")
    assert by_body["mode"] == "fts"
    assert by_body["total"] == 1
    assert by_body["items"][0]["id"] == note["id"]
    assert by_body["items"][0]["revision"] == 1
    assert "边界条件" in by_body["items"][0]["excerpt"]

    by_title = note_service.search_notes(db_path=db_path, query="二分查找")
    assert [item["id"] for item in by_title["items"]] == [note["id"]]


def test_the_index_follows_the_current_revision_only(db_path: Path) -> None:
    note = _note(db_path, body="旧正文提到的词是冒泡排序")
    note_service.update_note(
        note["id"],
        expected_revision=1,
        idempotency_key="save-1",
        db_path=db_path,
        body_markdown="新正文提到的词是快速排序",
    )

    assert note_service.search_notes(db_path=db_path, query="冒泡排序")["total"] == 0
    refreshed = note_service.search_notes(db_path=db_path, query="快速排序")
    assert refreshed["total"] == 1
    assert refreshed["items"][0]["revision"] == 2
    # One index row per note, pointing at the current revision.
    assert _index_rows(db_path) == [(note["id"], 2)]


def test_the_index_entry_rolls_back_with_the_revision(db_path: Path) -> None:
    note = _note(db_path, body="原始正文")
    with closing(database.get_connection(db_path)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        insert_note_revision(
            conn,
            note_id=note["id"],
            revision=2,
            title="滚动测试",
            body_markdown="提交前的正文",
            idempotency_key=None,
            request_fingerprint=None,
            created_at="2026-11-05T00:00:00+00:00",
        )
        # Inside the transaction the trigger has already replaced the index row.
        inside = conn.execute(
            "SELECT revision FROM note_search_fts WHERE note_id = ?", (note["id"],)
        ).fetchall()
        assert [int(row[0]) for row in inside] == [2]
        conn.rollback()

    # ... and the rollback took the index row with it.
    assert _index_rows(db_path) == [(note["id"], 1)]
    assert note_service.search_notes(db_path=db_path, query="提交前的正文")["total"] == 0
    assert note_service.search_notes(db_path=db_path, query="原始正文")["total"] == 1


def test_short_queries_use_the_explicit_substring_path(db_path: Path) -> None:
    note = _note(db_path, body="每次把区间减半")

    short = note_service.search_notes(db_path=db_path, query="区间")

    assert short["mode"] == "substring"
    assert short["total"] == 1
    assert short["items"][0]["id"] == note["id"]


def test_empty_query_no_match_and_failure_are_three_different_outcomes(db_path: Path) -> None:
    _note(db_path)

    with pytest.raises(note_service.NoteError) as blank:
        note_service.search_notes(db_path=db_path, query="   ")
    assert blank.value.code == "INVALID_NOTE_INPUT"
    assert blank.value.status == 422

    empty = note_service.search_notes(db_path=db_path, query="完全不存在的词")
    assert empty == {"items": [], "total": 0, "limit": 20, "offset": 0, "mode": "fts"}

    missing = db_path.parent / "absent.sqlite3"
    with pytest.raises(note_service.NoteError) as failed:
        note_service.search_notes(db_path=missing, query="任意")
    assert failed.value.code == "MIGRATION_REQUIRED"


def test_search_excludes_deleted_notes_but_keeps_their_index_row(db_path: Path) -> None:
    note = _note(db_path, body="待删除的正文内容")
    note_service.soft_delete_note(note["id"], db_path=db_path, expected_revision=1)

    assert note_service.search_notes(db_path=db_path, query="待删除的正文")["total"] == 0
    # The row stays, so a future restore needs no re-indexing.
    assert _index_rows(db_path) == [(note["id"], 1)]


def test_search_pages_and_reports_totals(db_path: Path) -> None:
    for index in range(3):
        _note(db_path, title=f"笔记 {index}", body=f"共同关键词 编号{index}")

    first = note_service.search_notes(db_path=db_path, query="共同关键词", limit=2, offset=0)
    second = note_service.search_notes(db_path=db_path, query="共同关键词", limit=2, offset=2)

    assert first["total"] == second["total"] == 3
    assert len(first["items"]) == 2
    assert len(second["items"]) == 1
    assert {item["id"] for item in first["items"]} & {item["id"] for item in second["items"]} == set()

    with pytest.raises(note_service.NoteError) as raised:
        note_service.search_notes(db_path=db_path, query="共同关键词", limit=0)
    assert raised.value.code == "INVALID_NOTE_INPUT"


def test_search_treats_query_text_literally(db_path: Path) -> None:
    _note(db_path, title="百分比", body="完成度 50% 就算通过")

    # FTS path: quotes in the query are data, not syntax.
    quoted = note_service.search_notes(db_path=db_path, query='50%"')
    assert quoted["total"] == 0

    # Substring path: LIKE wildcards are escaped, so "%_" matches nothing
    # instead of matching every note.
    wildcard = note_service.search_notes(db_path=db_path, query="%_")
    assert wildcard["mode"] == "substring"
    assert wildcard["total"] == 0

    assert note_service.search_notes(db_path=db_path, query="50%")["total"] == 1


def test_folder_and_tag_state_survives_a_restart(db_path: Path) -> None:
    note = _note(db_path)
    folder = note_service.create_note_folder(db_path=db_path, name="持久化")
    tag = note_service.create_note_tag(db_path=db_path, name="标签")
    note_service.move_note_to_folder(note["id"], db_path=db_path, folder_id=folder["id"])
    note_service.set_note_tags(note["id"], db_path=db_path, tag_ids=[tag["id"]])

    database.init_database(db_path)

    restored = note_service.get_note(note["id"], db_path=db_path)
    assert restored["folderId"] == folder["id"]
    assert [item["name"] for item in restored["tags"]] == ["标签"]


def test_a_revision_conflict_does_not_touch_the_index(db_path: Path) -> None:
    note = _note(db_path, body="第一版正文内容")
    with pytest.raises(note_service.NoteError):
        note_service.update_note(
            note["id"],
            expected_revision=9,
            idempotency_key="stale",
            db_path=db_path,
            body_markdown="不该出现的正文",
        )
    assert _index_rows(db_path) == [(note["id"], 1)]
    assert note_service.search_notes(db_path=db_path, query="不该出现的正文")["total"] == 0
    assert note_service.search_notes(db_path=db_path, query="第一版正文")["total"] == 1


def test_organization_rows_are_visible_in_the_note_read(db_path: Path) -> None:
    note = _note(db_path)
    folder = note_service.create_note_folder(db_path=db_path, name="箱")
    tag = note_service.create_note_tag(db_path=db_path, name="标签")
    _seed_goal(db_path, "goal-1")
    note_service.move_note_to_folder(note["id"], db_path=db_path, folder_id=folder["id"])
    note_service.set_note_tags(note["id"], db_path=db_path, tag_ids=[tag["id"]])
    note_service.set_note_goals(note["id"], db_path=db_path, goal_ids=["goal-1"])

    listed = note_service.list_notes(db_path=db_path)["items"][0]

    assert listed["folderId"] == folder["id"]
    assert [item["id"] for item in listed["tags"]] == [tag["id"]]
    assert listed["goalIds"] == ["goal-1"]
    # And the listing still returns exactly one body field, not one per relation.
    assert listed["bodyMarkdown"] == "每次把区间减半"


def test_sql_state_matches_the_service_view_after_a_folder_move(db_path: Path) -> None:
    note = _note(db_path)
    folder = note_service.create_note_folder(db_path=db_path, name="x")
    note_service.move_note_to_folder(note["id"], db_path=db_path, folder_id=folder["id"])

    with closing(database.get_connection(db_path)) as conn:
        row = get_note_view(conn, note["id"])
        assert row is not None
        assert row["folder_id"] == folder["id"]
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
        assert conn.execute(
            "SELECT COUNT(*) FROM note_revisions WHERE note_id = ?", (note["id"],)
        ).fetchone()[0] == 1


def test_folder_rows_cannot_be_self_parented_or_renumbered_by_sql(db_path: Path) -> None:
    folder = note_service.create_note_folder(db_path=db_path, name="父")

    with closing(database.get_connection(db_path)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        with pytest.raises(sqlite3.IntegrityError, match="own parent"):
            conn.execute(
                "INSERT INTO note_folders (id, name, parent_id, created_at, updated_at)"
                " VALUES ('f-x', '自己', 'f-x', 'now', 'now')"
            )
        conn.rollback()

    with closing(database.get_connection(db_path)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        with pytest.raises(sqlite3.IntegrityError, match="immutable"):
            conn.execute("UPDATE note_folders SET id = 'renamed' WHERE id = ?", (folder["id"],))
        conn.rollback()


# ---------------------------------------------------------------------------
# The counts a folder/tag write reports (#576)
# ---------------------------------------------------------------------------


def test_renaming_a_folder_reports_the_live_notes_inside_it(db_path: Path) -> None:
    """A rename answers with the same ``noteCount`` the folder listing shows.

    It used to answer 0 for every folder, so a client that replaced its list row
    with the response showed an empty folder after a rename.
    """
    folder = note_service.create_note_folder(db_path=db_path, name="算法")
    for title in ("二分查找", "快速排序"):
        note = _note(db_path, title=title, body=f"{title} 的正文")
        note_service.move_note_to_folder(note["id"], db_path=db_path, folder_id=folder["id"])

    renamed = note_service.rename_note_folder(folder["id"], db_path=db_path, name="排序")

    assert renamed["name"] == "排序"
    assert renamed["noteCount"] == 2
    listed = next(
        item
        for item in note_service.list_note_folders(db_path=db_path)["items"]
        if item["id"] == folder["id"]
    )
    assert listed["noteCount"] == renamed["noteCount"]


def test_a_deleted_note_is_not_counted_as_moved_or_detached(db_path: Path) -> None:
    """Soft-deleted notes are not notes the learner can see losing a folder or tag."""
    folder = note_service.create_note_folder(db_path=db_path, name="要删的")
    tag = note_service.create_note_tag(db_path=db_path, name="算法")
    live = _note(db_path, title="留下的", body="正文一")
    gone = _note(db_path, title="删掉的", body="正文二")
    for note in (live, gone):
        note_service.move_note_to_folder(note["id"], db_path=db_path, folder_id=folder["id"])
        note_service.set_note_tags(note["id"], db_path=db_path, tag_ids=[tag["id"]])
    note_service.soft_delete_note(gone["id"], db_path=db_path)

    deleted_tag = note_service.delete_note_tag(tag["id"], db_path=db_path)
    deleted_folder = note_service.delete_note_folder(folder["id"], db_path=db_path)

    assert deleted_tag["detachedNoteCount"] == 1
    assert deleted_folder["movedNoteCount"] == 1
    # The deleted note keeps the placement and the tag it had: nothing rewrote it.
    with closing(database.get_connection(db_path)) as conn:
        row = get_note_view(conn, gone["id"])
        assert row is not None
        assert row["folder_id"] == folder["id"]
        assert conn.execute(
            "SELECT COUNT(*) FROM note_tag_relations WHERE note_id = ?", (gone["id"],)
        ).fetchone()[0] == 0
    assert note_service.get_note(live["id"], db_path=db_path)["folderId"] is None
