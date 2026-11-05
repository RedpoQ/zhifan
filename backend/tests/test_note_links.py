"""0010 + NoteService links: stable ids, explicit disambiguation, broken-link hints.

Plan §5.4 and A16/A17. What these tests hold the code to:

* a link is stored as the target's **stable id**, so renaming or moving the target
  cannot break it, and the label survives for display;
* a duplicate title yields **candidates**, never a silent pick of the first one;
* an unresolved link stays unresolved and **does not create a note**;
* deleting the target turns the link into a broken link *with a hint*, and the
  link stays bound to the deleted id instead of pretending the note never existed;
* the link set belongs to the revision that produced it: it is written in the save
  transaction, re-derived on every save, and rolled back with the revision.
"""
from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from app.services import note_service
from app.storage import database
from app.storage.migrations.m0010_note_links import TABLES as LINK_TABLES
from app.storage.note_link_parser import parse_note_links
from app.storage.note_repository import insert_note_revision


@pytest.fixture()
def db_path(tmp_path: Path) -> Path:
    path = tmp_path / "index" / "zhifan.sqlite3"
    database.init_database(path)
    return path


def _note(db_path: Path, *, title: str, body: str = "", key: str | None = None) -> dict:
    return note_service.create_note(
        db_path=db_path,
        title=title,
        body_markdown=body,
        idempotency_key=key or f"create-{title}-{(body or 'empty')[:6]}",
    )["note"]


def _links(db_path: Path, note_id: str) -> list[dict]:
    return note_service.list_note_links(note_id, db_path=db_path)["items"]


def _raw_links(db_path: Path, note_id: str) -> list[tuple]:
    with closing(database.get_connection(db_path)) as conn:
        return [
            (
                row["label"],
                row["source_revision"],
                row["target_note_id"],
                row["resolution"],
                row["candidate_note_ids"],
            )
            for row in conn.execute(
                "SELECT * FROM note_links WHERE source_note_id = ? ORDER BY label", (note_id,)
            )
        ]


# ---------------------------------------------------------------------------
# Migration
# ---------------------------------------------------------------------------


def test_the_link_step_is_recorded_and_indexes_what_already_exists(db_path: Path) -> None:
    with closing(database.get_connection(db_path)) as conn:
        ledger = [row["version"] for row in conn.execute("SELECT version FROM schema_migrations")]
        tables = {
            row["name"]
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
        }
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []

    assert "0010_note_links" in ledger
    assert set(LINK_TABLES) <= tables

    # A note saved before 0010 must not lose its links: the step backfills them.
    target = _note(db_path, title="目标笔记")
    source = _note(db_path, title="来源", body="见 [[目标笔记]]")
    with closing(database.get_connection(db_path)) as conn:
        conn.execute("DELETE FROM note_links")
        conn.commit()

    from app.storage.migrations import m0010_note_links

    with closing(database.get_connection(db_path)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        m0010_note_links.apply(conn)
        conn.commit()

    assert _raw_links(db_path, source["id"]) == [
        ("目标笔记", 1, target["id"], "resolved", "[]")
    ]


def test_repeated_init_does_not_duplicate_link_rows(db_path: Path) -> None:
    target = _note(db_path, title="目标")
    source = _note(db_path, title="来源", body="[[目标]]")
    before = _raw_links(db_path, source["id"])
    assert before == [("目标", 1, target["id"], "resolved", "[]")]

    database.init_database(db_path)
    database.init_database(db_path)

    assert _raw_links(db_path, source["id"]) == before


# ---------------------------------------------------------------------------
# Parsing
# ---------------------------------------------------------------------------


def test_the_parser_dedupes_skips_fences_and_honours_the_escape() -> None:
    body = (
        "见 [[目标]] 与 [[另一个目标]]，再提一次 [[目标]]。\n"
        "```python\n[[代码里的不是链接]]\n```\n"
        "~~~\n[[波浪号代码块也不是]]\n~~~\n"
        "字面写法 \\[[不是链接]] 仍然可见。\n"
        "空标签 [[]] 与过长标签 [["
        + "长" * 201
        + "]] 都不算。\n"
    )

    assert parse_note_links(body) == ["目标", "另一个目标"]


def test_parsing_keeps_cjk_and_trims_padding() -> None:
    assert parse_note_links("[[  带空格的标题  ]] [[二分查找]]") == ["带空格的标题", "二分查找"]


def test_inline_code_spans_are_a_documented_limitation() -> None:
    # Documented in note_link_parser: only fenced blocks are skipped, so an inline
    # code span still produces a link. The test pins the limitation instead of
    # letting it look like support.
    assert parse_note_links("写作 `[[示例]]` 时仍会被当作链接") == ["示例"]


# ---------------------------------------------------------------------------
# Resolution
# ---------------------------------------------------------------------------


def test_saving_resolves_a_label_to_the_stable_target_id(db_path: Path) -> None:
    target = _note(db_path, title="二分查找")
    source = _note(db_path, title="来源", body="参考 [[二分查找]]。")

    link = _links(db_path, source["id"])[0]

    assert link["label"] == "二分查找"
    assert link["status"] == "resolved"
    assert link["targetNoteId"] == target["id"]
    assert link["targetTitle"] == "二分查找"
    assert link["candidates"] == []
    assert link["hint"] == ""


def test_renaming_the_target_keeps_the_link_and_says_so(db_path: Path) -> None:
    target = _note(db_path, title="二分查找")
    source = _note(db_path, title="来源", body="参考 [[二分查找]]。")
    note_service.update_note(
        target["id"],
        expected_revision=1,
        idempotency_key="rename-1",
        db_path=db_path,
        title="二分查找与边界",
    )

    link = _links(db_path, source["id"])[0]

    assert link["targetNoteId"] == target["id"]  # stable id survived the rename
    assert link["status"] == "resolved"
    assert link["targetTitle"] == "二分查找与边界"
    assert "已改名" in link["hint"]
    assert link["label"] == "二分查找"  # the written label is preserved


def test_moving_the_target_to_a_folder_keeps_the_link(db_path: Path) -> None:
    target = _note(db_path, title="目标")
    source = _note(db_path, title="来源", body="[[目标]]")
    folder = note_service.create_note_folder(db_path=db_path, name="算法")
    note_service.move_note_to_folder(target["id"], db_path=db_path, folder_id=folder["id"])

    link = _links(db_path, source["id"])[0]
    assert link["targetNoteId"] == target["id"]
    assert link["status"] == "resolved"


def test_a_duplicate_title_yields_candidates_instead_of_a_first_match(db_path: Path) -> None:
    first = _note(db_path, title="同名笔记", body="第一份正文", key="dup-1")
    second = _note(db_path, title="同名笔记", body="第二份正文", key="dup-2")
    source = _note(db_path, title="来源", body="见 [[同名笔记]]")

    link = _links(db_path, source["id"])[0]

    assert link["status"] == "ambiguous"
    assert link["targetNoteId"] is None, "A17: never silently pick the first match"
    assert {candidate["id"] for candidate in link["candidates"]} == {first["id"], second["id"]}
    assert "同名" in link["hint"]

    # The stored row keeps the candidates it saw, and no target.
    label, _revision, target_id, resolution, candidates = _raw_links(db_path, source["id"])[0]
    assert (label, target_id, resolution) == ("同名笔记", None, "ambiguous")
    assert set(json.loads(candidates)) == {first["id"], second["id"]}

    # The lookup endpoint answers the same set instead of choosing.
    lookup = note_service.link_candidates("同名笔记", db_path=db_path)
    assert lookup["count"] == 2
    assert {candidate["id"] for candidate in lookup["candidates"]} == {first["id"], second["id"]}


def test_an_unresolved_link_never_creates_a_note(db_path: Path) -> None:
    source = _note(db_path, title="来源", body="将来写 [[还不存在的笔记]]")
    before = note_service.list_notes(db_path=db_path)["total"]

    link = _links(db_path, source["id"])[0]

    assert link["status"] == "unresolved"
    assert link["targetNoteId"] is None
    assert "不会自动创建" in link["hint"]
    assert note_service.list_notes(db_path=db_path)["total"] == before
    assert note_service.link_candidates("还不存在的笔记", db_path=db_path)["count"] == 0


def test_deleting_the_target_turns_the_link_into_a_broken_link_with_a_hint(
    db_path: Path,
) -> None:
    target = _note(db_path, title="将被删除")
    source = _note(db_path, title="来源", body="[[将被删除]]")
    note_service.soft_delete_note(target["id"], db_path=db_path, expected_revision=1)

    link = _links(db_path, source["id"])[0]

    assert link["status"] == "deleted"
    assert link["targetNoteId"] == target["id"], "the link stays bound to the deleted id"
    assert "已删除" in link["hint"]

    # Re-saving the source keeps the broken-link hint instead of degrading to
    # "never existed": the deleted note is still the resolution candidate.
    note_service.update_note(
        source["id"],
        expected_revision=1,
        idempotency_key="save-1",
        db_path=db_path,
        body_markdown="仍然 [[将被删除]]",
    )
    again = _links(db_path, source["id"])[0]
    assert again["status"] == "deleted"
    assert again["targetNoteId"] == target["id"]


# ---------------------------------------------------------------------------
# Backlinks
# ---------------------------------------------------------------------------


def test_backlinks_list_live_sources_only(db_path: Path) -> None:
    target = _note(db_path, title="枢纽")
    first = _note(db_path, title="来源一", body="看 [[枢纽]]")
    second = _note(db_path, title="来源二", body="也看 [[枢纽]]")
    deleted_source = _note(db_path, title="来源三", body="[[枢纽]]")
    note_service.soft_delete_note(deleted_source["id"], db_path=db_path, expected_revision=1)

    backlinks = note_service.list_note_backlinks(target["id"], db_path=db_path)

    assert {item["sourceNoteId"] for item in backlinks["items"]} == {first["id"], second["id"]}
    assert backlinks["total"] == 2
    assert all(item["label"] == "枢纽" for item in backlinks["items"])


def test_a_stale_revision_row_never_surfaces_as_a_backlink(db_path: Path) -> None:
    target = _note(db_path, title="目标")
    source = _note(db_path, title="来源", body="[[目标]]")
    assert note_service.list_note_backlinks(target["id"], db_path=db_path)["total"] == 1

    # The link row still points at revision 1 while the note is at revision 2:
    # the read joins current_revision, so the old row is invisible.
    with closing(database.get_connection(db_path)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        insert_note_revision(
            conn,
            note_id=source["id"],
            revision=2,
            title="来源",
            body_markdown="不再链接",
            idempotency_key=None,
            request_fingerprint=None,
            created_at="2026-11-05T00:00:00+00:00",
        )
        conn.execute(
            "UPDATE notes SET current_revision = 2 WHERE id = ?", (source["id"],)
        )
        conn.commit()

    assert note_service.list_note_backlinks(target["id"], db_path=db_path)["total"] == 0


def test_a_note_that_links_to_itself_is_not_its_own_backlink(db_path: Path) -> None:
    note = _note(db_path, title="自指", body="我是 [[自指]]")

    assert _links(db_path, note["id"])[0]["targetNoteId"] == note["id"]
    assert note_service.list_note_backlinks(note["id"], db_path=db_path)["total"] == 0


# ---------------------------------------------------------------------------
# Transaction and revision semantics
# ---------------------------------------------------------------------------


def test_the_link_set_follows_the_current_revision(db_path: Path) -> None:
    target = _note(db_path, title="目标")
    source = _note(db_path, title="来源", body="[[目标]] 与 [[另一个]]")
    assert len(_links(db_path, source["id"])) == 2

    note_service.update_note(
        source["id"],
        expected_revision=1,
        idempotency_key="save-1",
        db_path=db_path,
        body_markdown="只保留 [[目标]]",
    )

    links = _links(db_path, source["id"])
    assert [link["label"] for link in links] == ["目标"]
    assert links[0]["sourceRevision"] == 2
    assert note_service.list_note_backlinks(target["id"], db_path=db_path)["total"] == 1


def test_a_manual_transaction_rollback_does_not_keep_link_rows(db_path: Path) -> None:
    """Storage-level fact only: SQLite rolls the rows back with the transaction.

    This does **not** prove the save path rolls back - that is
    ``test_a_failed_link_write_rolls_back_the_revision_through_the_service``
    below, which goes through ``update_note``.
    """
    target = _note(db_path, title="目标")
    source = _note(db_path, title="来源", body="[[目标]]")
    before = _raw_links(db_path, source["id"])

    with closing(database.get_connection(db_path)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("DELETE FROM note_links WHERE source_note_id = ?", (source["id"],))
        conn.execute(
            "INSERT INTO note_links (source_note_id, label, source_revision, target_note_id,"
            " resolution, candidate_note_ids, created_at)"
            " VALUES (?, '临时', 2, ?, 'resolved', '[]', 'now')",
            (source["id"], target["id"]),
        )
        conn.rollback()

    assert _raw_links(db_path, source["id"]) == before


def test_a_failed_link_write_rolls_back_the_revision_through_the_service(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The real write path: ``clear_note_links`` already ran, then the insert fails.

    That window is the one worth proving: the old link set must come back, the
    revision must not advance, and the body must not be replaced by the text that
    only half-saved.
    """
    target = _note(db_path, title="目标")
    source = _note(db_path, title="来源", body="[[目标]]")
    before_links = _raw_links(db_path, source["id"])
    before_note = note_service.get_note(source["id"], db_path=db_path)

    def boom(*args: object, **kwargs: object) -> None:
        raise RuntimeError("注入：链接写入失败")

    monkeypatch.setattr(note_service, "insert_note_link", boom)

    with pytest.raises(RuntimeError, match="链接写入失败"):
        note_service.update_note(
            source["id"],
            expected_revision=1,
            idempotency_key="save-fails",
            db_path=db_path,
            body_markdown="换成 [[目标]] 与 [[新链接]]",
        )

    after_note = note_service.get_note(source["id"], db_path=db_path)
    assert after_note["revision"] == before_note["revision"] == 1
    assert after_note["bodyMarkdown"] == before_note["bodyMarkdown"] == "[[目标]]"
    # clear_note_links ran inside the failed transaction; the rollback restored the set.
    assert _raw_links(db_path, source["id"]) == before_links
    assert [link["label"] for link in _links(db_path, source["id"])] == ["目标"]

    # And the idempotency key was not consumed by the failed attempt.
    monkeypatch.undo()
    retried = note_service.update_note(
        source["id"],
        expected_revision=1,
        idempotency_key="save-fails",
        db_path=db_path,
        body_markdown="换成 [[目标]] 与 [[新链接]]",
    )
    assert retried["status"] == "applied"
    assert retried["note"]["revision"] == 2
    assert sorted(link["label"] for link in _links(db_path, source["id"])) == [
        "新链接",
        "目标",
    ]


def test_a_revision_conflict_leaves_the_previous_links_alone(db_path: Path) -> None:
    target = _note(db_path, title="目标")
    source = _note(db_path, title="来源", body="[[目标]]")

    with pytest.raises(note_service.NoteError):
        note_service.update_note(
            source["id"],
            expected_revision=9,
            idempotency_key="stale",
            db_path=db_path,
            body_markdown="换成 [[别的]]",
        )

    links = _links(db_path, source["id"])
    assert [link["label"] for link in links] == ["目标"]
    assert links[0]["targetNoteId"] == target["id"]


def test_links_are_refused_by_sql_when_they_contradict_their_resolution(db_path: Path) -> None:
    target = _note(db_path, title="目标")
    source = _note(db_path, title="来源")

    with closing(database.get_connection(db_path)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        with pytest.raises(sqlite3.IntegrityError):
            # "resolved" without a target is not a state the database accepts.
            conn.execute(
                "INSERT INTO note_links (source_note_id, label, source_revision,"
                " target_note_id, resolution, candidate_note_ids, created_at)"
                " VALUES (?, 'x', 1, NULL, 'resolved', '[]', 'now')",
                (source["id"],),
            )
        conn.rollback()

    with closing(database.get_connection(db_path)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        with pytest.raises(sqlite3.IntegrityError):
            # An "ambiguous" link must actually carry several candidates.
            conn.execute(
                "INSERT INTO note_links (source_note_id, label, source_revision,"
                " target_note_id, resolution, candidate_note_ids, created_at)"
                " VALUES (?, 'x', 1, NULL, 'ambiguous', '[]', 'now')",
                (source["id"],),
            )
        conn.rollback()

    assert target["id"]


def test_link_reads_refuse_a_missing_or_deleted_note(db_path: Path) -> None:
    note = _note(db_path, title="目标")
    note_service.soft_delete_note(note["id"], db_path=db_path, expected_revision=1)

    for call in (
        lambda: note_service.list_note_links("absent", db_path=db_path),
        lambda: note_service.list_note_backlinks("absent", db_path=db_path),
        lambda: note_service.list_note_links(note["id"], db_path=db_path),
        lambda: note_service.list_note_backlinks(note["id"], db_path=db_path),
    ):
        with pytest.raises(note_service.NoteError) as raised:
            call()
        assert raised.value.code == "RESOURCE_NOT_FOUND"

    with pytest.raises(note_service.NoteError) as blank:
        note_service.link_candidates("   ", db_path=db_path)
    assert blank.value.code == "INVALID_NOTE_INPUT"


def test_a_note_without_links_reports_an_empty_list(db_path: Path) -> None:
    note = _note(db_path, title="孤立笔记", body="没有任何链接")

    assert note_service.list_note_links(note["id"], db_path=db_path) == {
        "items": [],
        "total": 0,
        "revision": 1,
    }
    assert note_service.list_note_backlinks(note["id"], db_path=db_path) == {
        "items": [],
        "total": 0,
    }


# ---------------------------------------------------------------------------
# Backfill / save-path parity (W7 W-1)
# ---------------------------------------------------------------------------


def _rerun_backfill(db_path: Path) -> None:
    """Re-index every note with the frozen 0010 step, as an upgrade would."""
    from app.storage.migrations import m0010_note_links

    with closing(database.get_connection(db_path)) as conn:
        conn.execute("DELETE FROM note_links")
        conn.commit()
    with closing(database.get_connection(db_path)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        m0010_note_links.apply(conn)
        conn.commit()


def test_backfill_resolves_a_link_to_a_soft_deleted_note_like_a_resave_would(
    db_path: Path,
) -> None:
    """W7 W-1: a pre-0010 database must not upgrade into "the note never existed".

    The backfill used to look only at live notes, so a link to a soft-deleted
    note became ``unresolved`` - the exact wording the design forbids, and the
    opposite of what re-saving the same note produces.
    """
    target = _note(db_path, title="将被删除")
    source = _note(db_path, title="来源", body="[[将被删除]]")
    note_service.soft_delete_note(target["id"], db_path=db_path, expected_revision=1)

    saved = _links(db_path, source["id"])[0]
    assert (saved["status"], saved["targetNoteId"]) == ("deleted", target["id"])

    _rerun_backfill(db_path)
    upgraded = _links(db_path, source["id"])[0]

    assert upgraded["status"] == "deleted"
    assert upgraded["targetNoteId"] == target["id"]
    assert "已删除" in upgraded["hint"]
    assert upgraded["hint"] == saved["hint"], "upgrade and re-save must agree"


def test_backfill_and_save_path_agree_on_every_resolution_branch(db_path: Path) -> None:
    """The two implementations may not disagree again (W7 W-1 root cause)."""
    from app.storage.note_link_resolution import classify_link_candidates

    # (labels in the source body) -> scenario built below
    cases: dict[str, tuple[str | None, str]] = {}

    live = _note(db_path, title="唯一活笔记", key="live-1")
    cases["唯一活笔记"] = (live["id"], "resolved")

    dup_a = _note(db_path, title="两篇同名", key="dup-1")
    _note(db_path, title="两篇同名", key="dup-2")
    cases["两篇同名"] = (None, "ambiguous")

    gone = _note(db_path, title="唯一已删除", key="gone-1")
    note_service.soft_delete_note(gone["id"], db_path=db_path, expected_revision=1)
    cases["唯一已删除"] = (gone["id"], "resolved")

    gone_a = _note(db_path, title="两篇都已删除", key="da-1")
    gone_b = _note(db_path, title="两篇都已删除", key="da-2")
    note_service.soft_delete_note(gone_a["id"], db_path=db_path, expected_revision=1)
    note_service.soft_delete_note(gone_b["id"], db_path=db_path, expected_revision=1)
    cases["两篇都已删除"] = (None, "unresolved")

    cases["从未存在"] = (None, "unresolved")

    body = " ".join(f"[[{label}]]" for label in cases)
    source = _note(db_path, title="来源", body=body)

    # The save path stores these decisions ...
    saved_rows = {row[0]: (row[2], row[3]) for row in _raw_links(db_path, source["id"])}
    assert saved_rows == cases
    # ... and reports them like this (the deleted target is a derived status).
    saved_view = {
        link["label"]: (link["status"], link["targetNoteId"], link["hint"])
        for link in _links(db_path, source["id"])
    }
    assert saved_view["唯一已删除"] == ("deleted", gone["id"], saved_view["唯一已删除"][2])

    _rerun_backfill(db_path)
    upgraded_rows = {row[0]: (row[2], row[3]) for row in _raw_links(db_path, source["id"])}
    upgraded_view = {
        link["label"]: (link["status"], link["targetNoteId"], link["hint"])
        for link in _links(db_path, source["id"])
    }

    assert upgraded_rows == saved_rows, "the upgrade must store what a re-save stores"
    assert upgraded_view == saved_view, "and the UI must show the same thing"

    # And the shared classifier is what both sides call.
    assert classify_link_candidates([("a", False)]).resolution == "resolved"
    assert classify_link_candidates([("a", True)]).resolution == "resolved"
    assert classify_link_candidates([("a", False), ("b", False)]).resolution == "ambiguous"
    assert classify_link_candidates([("a", True), ("b", True)]).resolution == "unresolved"
    assert classify_link_candidates([]).resolution == "unresolved"


def test_backfill_candidate_order_matches_the_save_path(db_path: Path) -> None:
    """W7 D-4: the stored candidate array is a set, not an accident of query order."""
    _note(db_path, title="同名", key="o-1")
    _note(db_path, title="同名", key="o-2")
    source = _note(db_path, title="来源", body="[[同名]]")

    saved = _raw_links(db_path, source["id"])[0][4]
    _rerun_backfill(db_path)
    upgraded = _raw_links(db_path, source["id"])[0][4]

    assert json.loads(saved) == json.loads(upgraded)
    assert json.loads(saved) == sorted(json.loads(saved))


# ---------------------------------------------------------------------------
# Hints describe save-time facts, never a wrong present tense (W7 W-2)
# ---------------------------------------------------------------------------


def test_an_unresolved_hint_admits_the_target_may_have_appeared_since(db_path: Path) -> None:
    source = _note(db_path, title="来源", body="[[以后才建的]]")
    assert "保存时没有同名笔记" in _links(db_path, source["id"])[0]["hint"]

    later = _note(db_path, title="以后才建的")

    link = _links(db_path, source["id"])[0]
    assert link["status"] == "unresolved", "status stays frozen at save time"
    assert "还没有同名笔记" not in link["hint"]
    assert "现在有 1 篇" in link["hint"]
    assert "重新保存" in link["hint"]
    # The response no longer contradicts itself: live candidates are listed.
    assert [candidate["id"] for candidate in link["candidates"]] == [later["id"]]


def test_an_unresolved_hint_counts_the_titles_that_appeared_since(db_path: Path) -> None:
    source = _note(db_path, title="来源", body="[[后来重名]]")
    _note(db_path, title="后来重名", key="l-1")
    _note(db_path, title="后来重名", key="l-2")

    link = _links(db_path, source["id"])[0]

    assert "现在有 2 篇同名笔记" in link["hint"]
    assert "写明完整标题" in link["hint"]
    assert len(link["candidates"]) == 2


def test_an_ambiguous_hint_follows_the_candidates_down_to_one(db_path: Path) -> None:
    first = _note(db_path, title="同名", key="a-1")
    _note(db_path, title="同名", key="a-2")
    source = _note(db_path, title="来源", body="[[同名]]")

    unchanged = _links(db_path, source["id"])[0]
    assert "有多篇同名笔记" in unchanged["hint"]
    assert len(unchanged["candidates"]) == 2

    note_service.soft_delete_note(first["id"], db_path=db_path, expected_revision=1)

    shrunk = _links(db_path, source["id"])[0]
    assert len(shrunk["candidates"]) == 1, "hint and candidates must agree"
    # It may still describe the save-time fact, but must not assert it as current,
    # and must not give the "multiple titles, disambiguate" advice that no longer fits.
    assert "保存时有多篇同名笔记（2 篇）" in shrunk["hint"]
    assert "现在只剩 1 篇" in shrunk["hint"]
    assert "请写明完整标题，或先查看候选" not in shrunk["hint"]


def test_an_ambiguous_hint_handles_both_candidates_disappearing(db_path: Path) -> None:
    first = _note(db_path, title="同名", key="b-1")
    second = _note(db_path, title="同名", key="b-2")
    source = _note(db_path, title="来源", body="[[同名]]")
    note_service.soft_delete_note(first["id"], db_path=db_path, expected_revision=1)
    note_service.soft_delete_note(second["id"], db_path=db_path, expected_revision=1)

    link = _links(db_path, source["id"])[0]

    assert link["status"] == "ambiguous"
    assert link["candidates"] == []
    assert "现在都不在了" in link["hint"]
    assert "请写明完整标题，或先查看候选" not in link["hint"]


def test_a_resolved_hint_does_not_claim_a_rename_that_did_not_happen(db_path: Path) -> None:
    _note(db_path, title="目标")
    source = _note(db_path, title="来源", body="[[目标]]")

    assert _links(db_path, source["id"])[0]["hint"] == ""
    _note(db_path, title="另一个目标")
    assert _links(db_path, source["id"])[0]["hint"] == ""
