"""Two read-side projections, one identity each: the desk and the daily queue.

``docs/BUSINESS_CLOSURE_EVIDENCE.md`` §3 asks every recorded learning path for a
``projection stamp`` beside its input identity, its revision and its observable
result. The workspace family already publishes one. The two reads checked here
did not, and without a stamp "both surfaces agree" is a statement about their
outputs only — it cannot tell an agreement that comes from one set of facts from
an agreement that comes from two.

So these tests hold the stamp to the properties that make it evidence:

* one input set and one revision give one stamp, on a repeat read and across the
  surfaces that read it;
* a moved row revision moves the stamp;
* the read order, the page size and the clock do not move it — a different page
  or a different instant is a declared read, not drift;
* an unusable date is ``unknown``, never "not yet due";
* the read writes nothing (``tests.support.database_bytes.checkpointed_bytes``,
  gate G17).
"""
from __future__ import annotations

import hashlib
import json
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from app.services import (
    note_service,
    projection_identity,
    review_recovery,
    review_schedule_projection as desk,
    review_session_service,
)
from app.services.release_projection_service import (
    DAILY_REVIEW_LIMIT,
    DueReview,
    TodayReviews,
)
from app.services.review_recovery import RecoverableReview
from app.services.today_needs_review import TodayNeedsReviewItem
from app.storage import database, init_database
from app.storage.review_session_repository import insert_schedule
from tests.support.database_bytes import checkpointed_bytes

NOW = datetime(2026, 12, 23, 12, 0, tzinfo=UTC)
PAST = "2026-12-01T09:00:00+00:00"
FUTURE = "2026-12-30T09:00:00+00:00"


@pytest.fixture()
def db_path(tmp_path: Path) -> Path:
    path = tmp_path / "desk.sqlite3"
    init_database(path)
    return path


def _insert_schedule(
    db_path: Path,
    *,
    schedule_id: str,
    due_at: str | None,
    session_id: str | None = None,
    state: str = "scheduled",
    revision: int = 1,
    scope_kind: str = "note",
) -> None:
    stamp = "2026-12-01T00:00:00+00:00"
    with closing(database.get_connection(db_path)) as conn:
        insert_schedule(
            conn,
            id=schedule_id,
            session_id=session_id,
            scope_kind=scope_kind,
            scope_json=json.dumps({"noteId": "note-1"}),
            due_at=due_at,
            state=state,
            reason="test",
            evidence_json="{}",
            revision=revision,
            dedupe_key=f"dedupe-{schedule_id}-{revision}",
            request_fingerprint=hashlib.sha256(
                f"{schedule_id}:{revision}".encode("utf-8")
            ).hexdigest(),
            created_at=stamp,
            updated_at=stamp,
        )
        conn.commit()


def _read(db_path: Path, *, now: datetime = NOW, limit: int = desk.DEFAULT_LIMIT):
    return desk.read_today_checks(db_path=db_path, now=now, limit=limit)


def _due_review(card_id: str, *, due_at: str = PAST) -> DueReview:
    return DueReview(
        card_id=card_id,
        target_kind="unit",
        learning_unit_id="u1",
        objective_version_id=None,
        unit_title="特征值",
        due_at=due_at,
        coverage=None,
    )


def _recoverable(card_id: str) -> RecoverableReview:
    return RecoverableReview(
        card_id=card_id,
        target_kind="unit",
        learning_unit_id="u2",
        objective_version_id=None,
        unit_title="相似对角化",
        due_at=PAST,
        document_id="doc-1",
        content_revision_id="rev-2",
        can_read=False,
        reason="SOURCE_NOT_READABLE",
        message="来源不可读。",
    )


def _queue(*, items=(), recoverable=(), needs_review=()) -> TodayReviews:
    return TodayReviews(
        items=list(items),
        remaining_today=len(items),
        deferred_reason=None,
        recoverable=list(recoverable),
        needs_review=list(needs_review),
    )


def _stamp_of(db_path: Path, *, now: datetime = NOW, limit: int = desk.DEFAULT_LIMIT):
    return _read(db_path, now=now, limit=limit)["stamp"]


def test_a_repeat_read_is_one_identity_and_writes_nothing(db_path: Path) -> None:
    _insert_schedule(db_path, schedule_id="s-due", due_at=PAST)
    _insert_schedule(db_path, schedule_id="s-future", due_at=FUTURE)
    before = checkpointed_bytes(db_path)

    first = _read(db_path)
    second = _read(db_path)

    assert first["stamp"].startswith(projection_identity.STAMP_PREFIX)
    assert first["stamp"] == second["stamp"]
    assert first["asOf"] == second["asOf"] == NOW.isoformat()
    assert checkpointed_bytes(db_path) == before
    assert first["projectionVersion"] == desk.PROJECTION_VERSION


def test_a_moved_row_revision_moves_the_stamp(db_path: Path) -> None:
    _insert_schedule(db_path, schedule_id="s-due", due_at=PAST, revision=1)
    first = _stamp_of(db_path)

    with closing(database.get_connection(db_path)) as conn:
        conn.execute(
            "UPDATE review_schedules SET revision = 2 WHERE id = ?", ("s-due",)
        )
        conn.commit()

    assert _stamp_of(db_path) != first


def test_a_different_page_does_not_move_the_stamp(db_path: Path) -> None:
    """``limit`` decides what is shown, never which facts were read."""
    for index in range(3):
        _insert_schedule(db_path, schedule_id=f"s-{index}", due_at=PAST)

    whole = _read(db_path, limit=10)
    page = _read(db_path, limit=1)

    assert page["stamp"] == whole["stamp"]
    assert page["scope"]["limit"] == 1
    assert len(page["items"]) == 1
    assert page["total"] == whole["total"] == 3
    assert sum(page["counts"].values()) == len(page["items"])


def test_the_clock_moves_the_bucket_not_the_identity(db_path: Path) -> None:
    """A check that becomes due while you look is a classification, not drift."""
    _insert_schedule(db_path, schedule_id="s-later", due_at=FUTURE)

    before = _read(db_path, now=NOW)
    after = _read(db_path, now=NOW + timedelta(days=30))

    assert before["stamp"] == after["stamp"]
    assert before["counts"] == {desk.DUE: 0, desk.FUTURE: 1, desk.UNKNOWN: 0}
    assert after["counts"] == {desk.DUE: 1, desk.FUTURE: 0, desk.UNKNOWN: 0}


def test_an_unusable_date_is_unknown_and_never_not_yet_due(db_path: Path) -> None:
    _insert_schedule(db_path, schedule_id="s-none", due_at=None)
    _insert_schedule(db_path, schedule_id="s-garbled", due_at="not-a-date")
    _insert_schedule(db_path, schedule_id="s-future", due_at=FUTURE)

    result = _read(db_path)

    assert [item["dueStatus"] for item in result["items"]] == [
        desk.FUTURE,
        desk.UNKNOWN,
        desk.UNKNOWN,
    ]
    assert result["counts"] == {desk.DUE: 0, desk.FUTURE: 1, desk.UNKNOWN: 2}
    assert sum(result["counts"].values()) == len(result["items"])


def test_an_unlocatable_source_is_reported_and_keeps_its_row(db_path: Path) -> None:
    """A schedule with no source stays on the desk, marked missing, not dropped."""
    _insert_schedule(db_path, schedule_id="s-orphan", due_at=PAST)

    result = _read(db_path)

    assert [item["scheduleId"] for item in result["items"]] == ["s-orphan"]
    assert result["items"][0]["sourceStatus"] == desk.MISSING
    assert result["items"][0]["threadId"] is None
    assert result["items"][0]["mastery"] is None
    assert result["counts"][desk.DUE] == 1


def test_a_live_source_is_ready_and_still_only_read(db_path: Path) -> None:
    note_service.create_note(
        db_path=db_path, note_id="note-1", title="复习笔记", body_markdown="正文"
    )
    session = review_session_service.create_session(
        scope_kind="note",
        scope={"noteId": "note-1"},
        db_path=db_path,
        title="复习笔记",
    )["session"]
    activated = review_session_service.activate_session(
        session["id"], db_path=db_path, expected_revision=session["revision"]
    )
    review_session_service.schedule_next_check(
        activated["id"], db_path=db_path, due_at=PAST
    )
    before = checkpointed_bytes(db_path)

    result = _read(db_path)

    assert result["items"][0]["sourceStatus"] == desk.READY
    assert result["items"][0]["sessionState"] == "active"
    assert result["items"][0]["threadId"] is None
    assert checkpointed_bytes(db_path) == before


def test_the_desk_read_leaves_the_schedule_row_alone(db_path: Path) -> None:
    _insert_schedule(db_path, schedule_id="s-due", due_at=PAST, revision=4)

    _read(db_path)

    with closing(database.get_readonly_connection(db_path)) as conn:
        row = conn.execute(
            "SELECT state, due_at, revision FROM review_schedules WHERE id = ?",
            ("s-due",),
        ).fetchone()
    assert tuple(row) == ("scheduled", PAST, 4)


def test_the_queue_identity_names_every_surface_and_nothing_rendered() -> None:
    queue = _queue(
        items=[_due_review("release:u1")],
        recoverable=[_recoverable("release:u2")],
        needs_review=[
            TodayNeedsReviewItem(
                thread_id="thread-1",
                thread_title="线性代数",
                item_id="item-1",
                prompt_summary="什么是特征值",
                last_revealed_at="2026-12-20T00:00:00+00:00",
            )
        ],
    )

    identity = review_recovery.queue_identity(queue, limit=5, as_of=NOW)

    assert identity["stamp"].startswith(projection_identity.STAMP_PREFIX)
    assert identity["asOf"] == NOW.isoformat()
    assert identity["scope"] == {"limit": 5, "reported": 3}
    assert identity["projectionVersion"] == TodayReviews.QUEUE_PROJECTION_VERSION
    serialized = projection_identity.canonical_json(identity)
    assert "线性代数" not in serialized
    assert "什么是特征值" not in serialized
    assert "特征值" not in serialized
    assert "相似对角化" not in serialized


def test_a_title_or_prompt_rewrite_does_not_move_the_queue_stamp() -> None:
    """Model-written text is rendered, so it cannot be part of the identity."""
    first = review_recovery.queue_identity(
        _queue(items=[_due_review("release:u1")]), limit=5, as_of=NOW
    )
    renamed = DueReview(
        card_id="release:u1",
        target_kind="unit",
        learning_unit_id="u1",
        objective_version_id=None,
        unit_title="另一个标题",
        due_at=PAST,
        coverage=None,
    )
    second = review_recovery.queue_identity(
        _queue(items=[renamed]), limit=5, as_of=NOW
    )

    assert first["stamp"] == second["stamp"]


def test_a_card_identity_or_due_instant_moves_the_queue_stamp() -> None:
    base = review_recovery.queue_identity(
        _queue(items=[_due_review("release:u1")]), limit=5, as_of=NOW
    )
    other_card = review_recovery.queue_identity(
        _queue(items=[_due_review("release:objective:v1")]), limit=5, as_of=NOW
    )
    other_due = review_recovery.queue_identity(
        _queue(items=[_due_review("release:u1", due_at=FUTURE)]), limit=5, as_of=NOW
    )

    assert base["stamp"] != other_card["stamp"]
    assert base["stamp"] != other_due["stamp"]
    assert base["stamp"] == review_recovery.queue_identity(
        _queue(items=[_due_review("release:u1")]), limit=5, as_of=NOW
    )["stamp"]


def test_one_card_reported_on_two_surfaces_is_two_identities() -> None:
    """A card listed as due and as recoverable is counted twice, not folded."""
    once = review_recovery.queue_identity(
        _queue(items=[_due_review("release:u1")], recoverable=[_recoverable("u2")]),
        limit=5,
        as_of=NOW,
    )
    both = review_recovery.queue_identity(
        _queue(
            items=[_due_review("release:u1")],
            recoverable=[_recoverable("release:u1")],
        ),
        limit=5,
        as_of=NOW,
    )

    assert once["scope"]["reported"] == 2
    assert both["scope"]["reported"] == 2
    assert once["stamp"] != both["stamp"]


def test_the_two_families_never_share_a_stamp(db_path: Path) -> None:
    """Same words, different projection: a stamp names its own kind."""
    _insert_schedule(db_path, schedule_id="s-due", due_at=PAST)
    desk_stamp = _stamp_of(db_path)

    queue = review_recovery.read_today_reviews(db_path=db_path, now=NOW)

    assert queue.identity["stamp"].startswith(projection_identity.STAMP_PREFIX)
    assert queue.identity["stamp"] != desk_stamp
    assert queue.identity["scope"]["limit"] == DAILY_REVIEW_LIMIT


def test_a_one_shot_iterator_is_not_silently_an_empty_identity() -> None:
    """A generator argument must hash the tokens it yields, not an empty set."""
    tokens = [
        {"kind": "due", "cardId": "release:u1", "dueAt": PAST},
        {"kind": "due", "cardId": "release:u2", "dueAt": PAST},
    ]

    listed = projection_identity.stamp(
        kind="review_schedule", version="v1", identity=tokens
    )
    streamed = projection_identity.stamp(
        kind="review_schedule", version="v1", identity=(token for token in tokens)
    )
    empty = projection_identity.stamp(
        kind="review_schedule", version="v1", identity=[]
    )

    assert streamed == listed
    assert streamed != empty


def test_the_token_order_is_not_part_of_the_identity() -> None:
    first = {"kind": "due", "cardId": "release:u1", "dueAt": PAST}
    second = {"kind": "due", "cardId": "release:u2", "dueAt": PAST}

    forwards = projection_identity.stamp(
        kind="review_schedule", version="v1", identity=[first, second]
    )
    backwards = projection_identity.stamp(
        kind="review_schedule", version="v1", identity=[second, first]
    )

    assert forwards == backwards


def test_a_source_session_revision_moves_the_desk_stamp(db_path: Path) -> None:
    """The desk reads the session too: its state is output, its revision is input."""
    note_service.create_note(
        db_path=db_path, note_id="note-1", title="复习笔记", body_markdown="正文"
    )
    session = review_session_service.create_session(
        scope_kind="note",
        scope={"noteId": "note-1"},
        db_path=db_path,
        title="复习笔记",
    )["session"]
    activated = review_session_service.activate_session(
        session["id"], db_path=db_path, expected_revision=session["revision"]
    )
    review_session_service.schedule_next_check(
        activated["id"], db_path=db_path, due_at=PAST
    )
    before = _read(db_path)

    review_session_service.close_session(
        activated["id"], db_path=db_path, expected_revision=activated["revision"]
    )
    after = _read(db_path)

    assert before["items"][0]["sessionState"] == "active"
    assert after["items"][0]["sessionState"] == "completed"
    assert before["items"][0]["revision"] == after["items"][0]["revision"]
    assert before["items"][0]["scheduleId"] == after["items"][0]["scheduleId"]
    assert before["stamp"] != after["stamp"]


def test_a_source_session_rename_does_not_move_the_desk_stamp(db_path: Path) -> None:
    """A title is rendered text, so renaming it is not an input change."""
    note_service.create_note(
        db_path=db_path, note_id="note-1", title="复习笔记", body_markdown="正文"
    )
    session = review_session_service.create_session(
        scope_kind="note",
        scope={"noteId": "note-1"},
        db_path=db_path,
        title="复习笔记",
    )["session"]
    activated = review_session_service.activate_session(
        session["id"], db_path=db_path, expected_revision=session["revision"]
    )
    review_session_service.schedule_next_check(
        activated["id"], db_path=db_path, due_at=PAST
    )
    before = _read(db_path)

    with closing(database.get_connection(db_path)) as conn:
        conn.execute(
            "UPDATE review_sessions SET title = ? WHERE id = ?",
            ("另一个标题", activated["id"]),
        )
        conn.commit()
    after = _read(db_path)

    assert before["items"][0]["title"] == "复习笔记"
    assert after["items"][0]["title"] == "另一个标题"
    assert before["stamp"] == after["stamp"]
