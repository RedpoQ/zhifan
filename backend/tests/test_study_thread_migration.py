"""0020_study_threads: the thread, its append-only history, challenges, receipts.

Contract: the migration contract in ``app/storage/migrations/__init__.py`` plus
``docs/architecture/STUDY_THREAD_V1_HANDOFF.md``:

* a thread is a stable problem statement with pointers to a note, a
  conversation and a source location - not a copy of their content;
* checkpoints are append-only. ``UPDATE`` and ``DELETE`` are refused, so a
  correction is a new row and yesterday's quote keeps its own evidence;
* ``revision`` guards every thread write, ``deleted_at`` is a soft delete;
* a challenge names one server review prompt, the prompt must belong to the
  session it names, the binding is immutable, and a thread may hold at most one
  open challenge;
* a receipt is the answer a retry replays; the fingerprint comparison is the
  service's job, the row is stored verbatim and cannot be rewritten.

Everything runs against a temporary database built by ``init_database``; no
service row outside these four tables is written by this step.
"""
from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from app.services import note_service
from app.storage import database, migrations
from app.storage import review_session_repository as review_repo
from app.storage import study_thread_repository as repo
from app.storage.migrations import m0020_study_threads
from app.storage.migrations.m0020_study_threads import (
    CHALLENGE_STATES,
    ENTRY_KINDS,
    TABLES,
)

STEP = "0020_study_threads"
T = "2026-01-01T00:00:00+00:00"
T2 = "2026-01-01T00:01:00+00:00"
T3 = "2026-01-01T00:02:00+00:00"


@pytest.fixture()
def db_path(tmp_path: Path) -> Path:
    path = tmp_path / "index" / "zhifan.sqlite3"
    database.init_database(path)
    return path


@pytest.fixture()
def conn(db_path: Path):
    with closing(database.get_connection(db_path)) as connection:
        yield connection
        connection.rollback()


def _seed_note(db_path: Path, note_id: str = "note-1") -> None:
    note_service.create_note(
        db_path=db_path, note_id=note_id, title="汇报讲稿", body_markdown="第一版"
    )


def _seed_session_and_prompt(
    conn: sqlite3.Connection, *, session_id: str = "rs-1", prompt_id: str = "rp-1"
) -> None:
    review_repo.insert_session(
        conn,
        id=session_id,
        scope_kind="note",
        scope_json='{"noteId": "note-1"}',
        state="active",
        revision=1,
        activity_id=None,
        title="复查",
        idempotency_key=f"key-{session_id}",
        request_fingerprint="a" * 64,
        created_at=T,
        updated_at=T,
        started_at=T,
        ended_at=None,
    )
    review_repo.insert_prompt(
        conn,
        id=prompt_id,
        session_id=session_id,
        sequence=1,
        interaction="explain",
        body="用图 3 再讲一次因果链。",
        origin="user",
        origin_ref=None,
        dedupe_key=f"dedupe-{prompt_id}",
        request_fingerprint="b" * 64,
        created_at=T,
    )


def _insert_thread(
    conn: sqlite3.Connection,
    thread_id: str = "th-1",
    *,
    updated_at: str = T,
    **overrides: object,
) -> None:
    fields = {
        "id": thread_id,
        "title": "实验报告汇报",
        "problem_statement": "把因果链讲清楚",
        "revision": 1,
        "source_json": None,
        "note_id": None,
        "conversation_id": None,
        "checkpoint_summary": None,
        "next_action": None,
        "created_at": T,
        "updated_at": updated_at,
    }
    fields.update(overrides)
    repo.insert_thread(conn, **fields)  # type: ignore[arg-type]


def _insert_checkpoint(
    conn: sqlite3.Connection,
    *,
    checkpoint_id: str = "cp-1",
    thread_id: str = "th-1",
    sequence: int = 1,
    entry_kind: str = "learning_record",
    **overrides: object,
) -> None:
    fields: dict[str, object] = {
        "id": checkpoint_id,
        "thread_id": thread_id,
        "sequence": sequence,
        "entry_kind": entry_kind,
        "learner_quote": "因果链先因后果，不是相关。",
        "source_json": None,
        "evidence_quote": None,
        "checkpoint_summary": None,
        "next_action": None,
        "note_id": None,
        "note_revision": None,
        "review_session_id": None,
        "prompt_id": None,
        "response_id": None,
        "created_at": T,
    }
    fields.update(overrides)
    repo.insert_checkpoint(conn, **fields)  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# Fresh install
# ---------------------------------------------------------------------------


def test_fresh_database_creates_the_thread_tables_and_records_the_step(db_path: Path) -> None:
    with closing(database.get_connection(db_path)) as conn:
        ledger = [
            row["version"]
            for row in conn.execute("SELECT version FROM schema_migrations ORDER BY version")
        ]
        tables = {
            row["name"]
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
        }
        violations = list(conn.execute("PRAGMA foreign_key_check"))

    assert ledger.count(STEP) == 1
    assert ledger == list(migrations.baseline_and_steps())
    assert set(TABLES) <= tables
    assert set(migrations.created_tables()) <= tables
    assert [row for row in violations] == []


def test_each_study_table_is_declared_by_its_migration(db_path: Path) -> None:
    with closing(database.get_connection(db_path)) as conn:
        study_tables = {
            row["name"]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
                " AND name LIKE 'study_thread%'"
            )
        }
    assert study_tables == {table for table in migrations.created_tables() if table.startswith("study_thread")}


def test_the_closed_sets_are_the_ones_the_service_compiles_against() -> None:
    assert set(ENTRY_KINDS) == {
        "learning_record",
        "open_question",
        "correction",
        "next_action",
        "challenge_result",
    }
    assert set(CHALLENGE_STATES) == {"prepared", "active", "submitted", "abandoned"}


def test_a_legacy_database_gains_the_tables_without_rewriting_existing_rows(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    db_path = tmp_path / "index" / "zhifan.sqlite3"
    before = tuple(migration for migration in migrations.registered() if migration.version < STEP)
    with monkeypatch.context() as patch:
        patch.setattr(migrations, "registered", lambda: before)
        database.init_database(db_path)
    _seed_note(db_path)

    with database.readonly_connection(db_path) as conn:
        tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        assert set(TABLES).isdisjoint(tables)

    database.init_database(db_path)

    with closing(database.get_connection(db_path)) as conn:
        ledger = [
            row["version"]
            for row in conn.execute("SELECT version FROM schema_migrations ORDER BY version")
        ]
        tables = {
            row["name"]
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
        }
        note = conn.execute(
            "SELECT title FROM note_revisions WHERE note_id = 'note-1' AND revision = 1"
        ).fetchone()
        violations = list(conn.execute("PRAGMA foreign_key_check"))

    assert ledger.count(STEP) == 1
    assert ledger == list(migrations.baseline_and_steps())
    assert set(TABLES) <= tables
    assert set(migrations.created_tables()) <= tables
    assert note["title"] == "汇报讲稿"
    assert violations == []


def test_reapplying_the_step_is_a_no_op(db_path: Path) -> None:
    with closing(database.get_connection(db_path)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        m0020_study_threads.apply(conn)
        m0020_study_threads.apply(conn)
        conn.commit()
        tables = {
            row["name"]
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
        }
    assert set(TABLES) <= tables


# ---------------------------------------------------------------------------
# study_threads
# ---------------------------------------------------------------------------


def test_a_thread_keeps_pointers_not_copies(conn: sqlite3.Connection) -> None:
    _insert_thread(
        conn,
        source_json='{"documentId": "doc-1", "learningUnitId": "lu-1"}',
    )
    row = repo.get_thread(conn, "th-1")
    assert row is not None
    assert row["revision"] == 1
    assert row["deleted_at"] is None
    assert row["source_json"] == '{"documentId": "doc-1", "learningUnitId": "lu-1"}'


def test_source_json_must_be_a_json_object(conn: sqlite3.Connection) -> None:
    with pytest.raises(sqlite3.IntegrityError):
        _insert_thread(conn, thread_id="th-1", source_json="[1, 2]")


def test_update_is_revision_guarded_and_zero_rows_means_conflict(
    conn: sqlite3.Connection,
) -> None:
    _insert_thread(conn)

    changed = repo.update_thread(
        conn, thread_id="th-1", expected_revision=1, checkpoint_summary="已讲到图 3", updated_at=T2
    )
    stale = repo.update_thread(
        conn, thread_id="th-1", expected_revision=1, checkpoint_summary="旧窗口的写入", updated_at=T3
    )

    assert changed == 1
    assert stale == 0, "a stale writer must not move the thread"
    row = repo.get_thread(conn, "th-1")
    assert row is not None
    assert (row["revision"], row["checkpoint_summary"], row["updated_at"]) == (
        2,
        "已讲到图 3",
        T2,
    )


def test_omitted_fields_are_unchanged_and_none_clears(conn: sqlite3.Connection) -> None:
    _insert_thread(conn, title="讲稿", checkpoint_summary="先讲结论")
    repo.update_thread(
        conn,
        thread_id="th-1",
        expected_revision=1,
        next_action="补一句对照实验",
        updated_at=T2,
    )
    row = repo.get_thread(conn, "th-1")
    assert row is not None
    assert (row["title"], row["checkpoint_summary"], row["next_action"]) == (
        "讲稿",
        "先讲结论",
        "补一句对照实验",
    )

    repo.update_thread(
        conn,
        thread_id="th-1",
        expected_revision=2,
        title=None,
        clear_source=True,
        updated_at=T3,
    )
    row = repo.get_thread(conn, "th-1")
    assert row is not None
    assert row["title"] is None
    assert row["next_action"] == "补一句对照实验", "unrelated fields stay"


def test_note_and_source_are_cleared_by_the_explicit_flags(
    conn: sqlite3.Connection, db_path: Path
) -> None:
    _seed_note(db_path)
    _insert_thread(
        conn,
        note_id="note-1",
        source_json='{"documentId": "doc-1"}',
    )
    repo.update_thread(
        conn,
        thread_id="th-1",
        expected_revision=1,
        clear_note=True,
        clear_source=True,
        updated_at=T2,
    )
    row = repo.get_thread(conn, "th-1")
    assert row is not None
    assert (row["note_id"], row["source_json"]) == (None, None)


def test_a_soft_deleted_thread_is_hidden_and_cannot_be_updated(
    conn: sqlite3.Connection,
) -> None:
    _insert_thread(conn)
    assert repo.update_thread(
        conn, thread_id="th-1", expected_revision=1, deleted_at=T2, updated_at=T2
    ) == 1

    assert repo.get_thread(conn, "th-1") is None
    assert repo.get_thread(conn, "th-1", include_deleted=True) is not None
    assert repo.update_thread(
        conn, thread_id="th-1", expected_revision=2, checkpoint_summary="x", updated_at=T3
    ) == 0
    assert repo.list_threads(conn) == []
    assert len(repo.list_threads(conn, include_deleted=True)) == 1


def test_a_thread_id_cannot_be_renamed(conn: sqlite3.Connection) -> None:
    _insert_thread(conn)
    with pytest.raises(sqlite3.IntegrityError, match="id is immutable"):
        conn.execute("UPDATE study_threads SET id = 'th-2' WHERE id = 'th-1'")


def test_list_threads_is_newest_first_and_keyset_paged(conn: sqlite3.Connection) -> None:
    # Two rows share one timestamp: the id is the tiebreaker, so a page boundary
    # cannot skip or repeat a row.
    _insert_thread(conn, "th-a", updated_at=T)
    _insert_thread(conn, "th-b", updated_at=T)
    _insert_thread(conn, "th-c", updated_at=T3)

    first_page = repo.list_threads(conn, limit=2)
    assert [row["id"] for row in first_page] == ["th-c", "th-b"]

    second_page = repo.list_threads(
        conn,
        limit=2,
        before_updated_at=first_page[-1]["updated_at"],
        before_id=first_page[-1]["id"],
    )
    assert [row["id"] for row in second_page] == ["th-a"]


# ---------------------------------------------------------------------------
# checkpoints: append-only history
# ---------------------------------------------------------------------------


def test_checkpoints_are_append_only(conn: sqlite3.Connection) -> None:
    _insert_thread(conn)
    _insert_checkpoint(conn)

    assert repo.next_checkpoint_sequence(conn, "th-1") == 2
    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        conn.execute(
            "UPDATE study_thread_checkpoints SET learner_quote = '改过的话' WHERE id = 'cp-1'"
        )
    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        conn.execute("DELETE FROM study_thread_checkpoints WHERE id = 'cp-1'")

    # A correction is a new row that keeps the earlier one.
    _insert_checkpoint(
        conn,
        checkpoint_id="cp-2",
        sequence=2,
        entry_kind="correction",
        learner_quote="更正：先果后因是倒推，不是因果链。",
    )
    assert [row["id"] for row in repo.list_checkpoints(conn, "th-1")] == ["cp-2", "cp-1"]
    assert repo.latest_checkpoint(conn, "th-1")["id"] == "cp-2"
    assert repo.count_checkpoints(conn, "th-1") == 2


def test_a_checkpoint_sequence_is_unique_per_thread(conn: sqlite3.Connection) -> None:
    _insert_thread(conn)
    _insert_checkpoint(conn)
    with pytest.raises(sqlite3.IntegrityError):
        _insert_checkpoint(conn, checkpoint_id="cp-2", sequence=1)


def test_a_checkpoint_note_pointer_is_all_or_nothing(
    conn: sqlite3.Connection, db_path: Path
) -> None:
    _seed_note(db_path)
    _insert_thread(conn)
    with pytest.raises(sqlite3.IntegrityError):
        _insert_checkpoint(conn, note_id="note-1", note_revision=None)

    _insert_checkpoint(conn, note_id="note-1", note_revision=1)
    assert repo.latest_checkpoint(conn, "th-1")["note_revision"] == 1


def test_a_checkpoint_prompt_must_belong_to_its_named_session(
    conn: sqlite3.Connection,
) -> None:
    _seed_session_and_prompt(conn, session_id="rs-1", prompt_id="rp-1")
    _seed_session_and_prompt(conn, session_id="rs-2", prompt_id="rp-2")
    _insert_thread(conn)

    with pytest.raises(sqlite3.IntegrityError, match="prompt does not belong"):
        _insert_checkpoint(
            conn, review_session_id="rs-2", prompt_id="rp-1", entry_kind="challenge_result"
        )

    _insert_checkpoint(
        conn, review_session_id="rs-1", prompt_id="rp-1", entry_kind="challenge_result"
    )
    assert repo.latest_checkpoint(conn, "th-1")["prompt_id"] == "rp-1"


def test_a_checkpoint_response_must_belong_to_its_prompt(conn: sqlite3.Connection) -> None:
    _seed_session_and_prompt(conn, session_id="rs-1", prompt_id="rp-1")
    review_repo.insert_response(
        conn,
        id="resp-1",
        session_id="rs-1",
        prompt_id="rp-1",
        body="先果后因。",
        self_assessment=None,
        source_type="user_report",
        hint_used=0,
        occurred_at=T,
        observation_id=None,
        dedupe_key="resp-dedupe-1",
        request_fingerprint="c" * 64,
        created_at=T,
    )
    _insert_thread(conn)

    with pytest.raises(sqlite3.IntegrityError, match="response does not belong"):
        _insert_checkpoint(conn, prompt_id="rp-2", response_id="resp-1")

    _insert_checkpoint(
        conn,
        entry_kind="challenge_result",
        review_session_id="rs-1",
        prompt_id="rp-1",
        response_id="resp-1",
    )
    assert repo.latest_checkpoint(conn, "th-1")["response_id"] == "resp-1"


def test_history_without_a_live_source_is_still_readable(
    conn: sqlite3.Connection, db_path: Path
) -> None:
    """A deleted note must not delete what the learner already said."""
    _seed_note(db_path)
    _insert_thread(conn, note_id="note-1")
    _insert_checkpoint(
        conn,
        source_json='{"documentId": "doc-1", "contentRevisionId": "rev-1"}',
        note_id="note-1",
        note_revision=1,
    )
    conn.commit()
    note_service.soft_delete_note("note-1", db_path=db_path)

    history = repo.list_checkpoints(conn, "th-1")
    assert len(history) == 1
    assert history[0]["source_json"] == '{"documentId": "doc-1", "contentRevisionId": "rev-1"}'
    assert history[0]["note_revision"] == 1


# ---------------------------------------------------------------------------
# challenges
# ---------------------------------------------------------------------------


def _insert_challenge(
    conn: sqlite3.Connection,
    *,
    challenge_id: str = "ch-1",
    thread_id: str = "th-1",
    session_id: str = "rs-1",
    prompt_id: str = "rp-1",
    state: str = "active",
    created_at: str = T,
    sequence: int | None = None,
) -> None:
    repo.insert_challenge(
        conn,
        id=challenge_id,
        thread_id=thread_id,
        review_session_id=session_id,
        prompt_id=prompt_id,
        sequence=(
            repo.next_challenge_sequence(conn, thread_id)
            if sequence is None
            else sequence
        ),
        mode="manual",
        target_source_json='{"figure": "图 3"}',
        state=state,
        created_at=created_at,
        updated_at=created_at,
    )


def test_a_thread_holds_at_most_one_open_challenge(
    conn: sqlite3.Connection,
) -> None:
    _seed_session_and_prompt(conn, session_id="rs-1", prompt_id="rp-1")
    _seed_session_and_prompt(conn, session_id="rs-2", prompt_id="rp-2")
    _insert_thread(conn)
    _insert_challenge(conn, challenge_id="ch-1", session_id="rs-1", prompt_id="rp-1")

    with pytest.raises(sqlite3.IntegrityError):
        _insert_challenge(conn, challenge_id="ch-2", session_id="rs-2", prompt_id="rp-2")

    # Submitting the first frees the slot for the next "tell it again" prompt.
    assert repo.update_challenge_state(
        conn, challenge_id="ch-1", from_state="active", to_state="submitted", updated_at=T2
    ) == 1
    _insert_challenge(
        conn, challenge_id="ch-2", session_id="rs-2", prompt_id="rp-2", created_at=T2
    )
    assert repo.find_active_challenge(conn, "th-1")["id"] == "ch-2"


def test_a_challenge_prompt_must_belong_to_its_named_session(
    conn: sqlite3.Connection,
) -> None:
    _seed_session_and_prompt(conn, session_id="rs-1", prompt_id="rp-1")
    _seed_session_and_prompt(conn, session_id="rs-2", prompt_id="rp-2")
    _insert_thread(conn)

    with pytest.raises(sqlite3.IntegrityError, match="prompt does not belong"):
        _insert_challenge(conn, session_id="rs-2", prompt_id="rp-1")


def test_a_challenge_binding_is_immutable_and_only_the_state_moves(
    conn: sqlite3.Connection,
) -> None:
    _seed_session_and_prompt(conn)
    _insert_thread(conn)
    _insert_challenge(conn)

    with pytest.raises(sqlite3.IntegrityError, match="binding is immutable"):
        conn.execute(
            "UPDATE study_thread_challenges SET prompt_id = 'rp-other' WHERE id = 'ch-1'"
        )

    assert repo.update_challenge_state(
        conn, challenge_id="ch-1", from_state="prepared", to_state="submitted", updated_at=T2
    ) == 0, "a stale from_state must not move the challenge"
    assert repo.update_challenge_state(
        conn, challenge_id="ch-1", from_state="active", to_state="submitted", updated_at=T2
    ) == 1
    row = repo.get_challenge(conn, "ch-1")
    assert (row["state"], row["updated_at"]) == ("submitted", T2)
    assert repo.find_challenge_by_prompt(conn, "th-1", "rp-1")["id"] == "ch-1"
    assert repo.get_challenge_by_prompt(conn, "rs-1", "rp-1")["id"] == "ch-1"
    assert repo.find_challenge_by_prompt(conn, "other-thread", "rp-1") is None


def test_a_prompt_cannot_be_bound_to_two_challenges(conn: sqlite3.Connection) -> None:
    _seed_session_and_prompt(conn)
    _insert_thread(conn, "th-1")
    _insert_thread(conn, "th-2", updated_at=T2)
    _insert_challenge(conn, challenge_id="ch-1", thread_id="th-1", state="submitted")

    with pytest.raises(sqlite3.IntegrityError):
        _insert_challenge(conn, challenge_id="ch-2", thread_id="th-2")


# ---------------------------------------------------------------------------
# receipts
# ---------------------------------------------------------------------------


def test_a_receipt_is_the_replay_payload_and_is_immutable(conn: sqlite3.Connection) -> None:
    _insert_thread(conn)
    repo.insert_receipt(
        conn,
        idempotency_key="cmd-key-1",
        thread_id="th-1",
        command="append_checkpoint",
        request_fingerprint="d" * 64,
        result_json='{"threadRevision": 2}',
        created_at=T,
    )

    row = repo.find_receipt(conn, "cmd-key-1")
    assert (row["command"], row["result_json"]) == ("append_checkpoint", '{"threadRevision": 2}')
    assert repo.find_receipt(conn, "unknown") is None

    with pytest.raises(sqlite3.IntegrityError, match="immutable"):
        conn.execute(
            "UPDATE study_thread_receipts SET result_json = '{}' WHERE idempotency_key = 'cmd-key-1'"
        )


def test_a_receipt_key_is_one_command_and_the_payload_is_a_json_object(
    conn: sqlite3.Connection,
) -> None:
    _insert_thread(conn)
    repo.insert_receipt(
        conn,
        idempotency_key="cmd-key-1",
        thread_id="th-1",
        command="create_thread",
        request_fingerprint="e" * 64,
        result_json="{}",
        created_at=T,
    )
    with pytest.raises(sqlite3.IntegrityError):
        repo.insert_receipt(
            conn,
            idempotency_key="cmd-key-1",
            thread_id="th-1",
            command="create_thread",
            request_fingerprint="f" * 64,
            result_json="{}",
            created_at=T,
        )
    with pytest.raises(sqlite3.IntegrityError):
        repo.insert_receipt(
            conn,
            idempotency_key="cmd-key-2",
            thread_id="th-1",
            command="create_thread",
            request_fingerprint="e" * 64,
            result_json="[]",
            created_at=T,
        )
