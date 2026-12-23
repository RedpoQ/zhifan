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
from dataclasses import replace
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
                f"{schedule_id}:{revision}".encode()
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


def _ranked(card_id: str, *, due_at: str = PAST, priority: int = 0) -> tuple:
    return (priority, due_at, card_id, _due_review(card_id, due_at=due_at))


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


def _needs_review() -> TodayNeedsReviewItem:
    return TodayNeedsReviewItem(
        thread_id="thread-1",
        thread_title="线性代数",
        item_id="item-1",
        prompt_summary="什么是特征值",
        last_revealed_at="2026-12-20T00:00:00+00:00",
    )


def _queue_identity(db_path: Path, *, ranked, recoverable_slots=(),
                    limit: int = 5) -> dict:
    return review_recovery.assemble_today_queue(
        _connection(db_path),
        ranked=list(ranked),
        recoverable_slots=list(recoverable_slots),
        comparison_cache={},
        reviewed_count=0,
        limit=limit,
        now=NOW,
    ).identity


def _connection(db_path: Path):
    return database.get_readonly_connection(db_path)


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


def test_the_queue_identity_names_every_surface_and_nothing_rendered(
    db_path: Path,
) -> None:
    tokens = review_recovery.queue_tokens(
        ranked=[_ranked("release:u1")],
        recoverable=[_recoverable("release:u2")],
        needs_review=[_needs_review()],
    )
    identity = _queue_identity(
        db_path,
        ranked=[_ranked("release:u1")],
        recoverable_slots=[(PAST, "release:u2", "u2", "相似对角化")],
    )

    assert [token["kind"] for token in tokens] == [
        "due",
        "recoverable",
        "needs_review",
    ]
    assert tokens[2]["itemId"] == "item-1"
    assert identity["stamp"].startswith(projection_identity.STAMP_PREFIX)
    assert identity["asOf"] == NOW.isoformat()
    assert identity["scope"]["reported"] == 2
    assert identity["projectionVersion"] == TodayReviews.QUEUE_PROJECTION_VERSION
    serialized = projection_identity.canonical_json(tokens)
    for rendered in ("线性代数", "什么是特征值", "特征值", "相似对角化"):
        assert rendered not in serialized


def test_a_title_or_prompt_rewrite_does_not_move_the_queue_stamp(
    db_path: Path,
) -> None:
    """Model-written text is rendered, so it cannot be part of the identity."""
    renamed = DueReview(
        card_id="release:u1",
        target_kind="unit",
        learning_unit_id="u1",
        objective_version_id=None,
        unit_title="另一个标题",
        due_at=PAST,
        coverage=None,
    )
    first = _queue_identity(db_path, ranked=[_ranked("release:u1")])
    second = _queue_identity(
        db_path, ranked=[(0, PAST, "release:u1", renamed)]
    )

    assert first["stamp"] == second["stamp"]


def test_a_card_identity_or_due_instant_moves_the_queue_stamp(db_path: Path) -> None:
    base = _queue_identity(db_path, ranked=[_ranked("release:u1")])
    other_card = _queue_identity(db_path, ranked=[_ranked("release:objective:v1")])
    other_due = _queue_identity(
        db_path, ranked=[_ranked("release:u1", due_at=FUTURE)]
    )

    assert base["stamp"] != other_card["stamp"]
    assert base["stamp"] != other_due["stamp"]
    assert base["stamp"] == _queue_identity(
        db_path, ranked=[_ranked("release:u1")]
    )["stamp"]


def test_a_row_the_page_never_shows_still_moves_the_queue_stamp(
    db_path: Path,
) -> None:
    """The capacity cut is an input: a deferred sixth card changes the answer.

    Five cards fill the page and nothing is deferred; a sixth is read, ranked and
    cut, which turns ``deferred_reason`` into ``daily_limit``. The page is the
    same five cards, so a stamp taken from the page would call that one read.
    """
    five = [_ranked(f"release:u{index}") for index in range(5)]
    six = five + [_ranked("release:u5")]

    before = review_recovery.assemble_today_queue(
        _connection(db_path),
        ranked=five,
        recoverable_slots=[],
        comparison_cache={},
        reviewed_count=0,
        limit=5,
        now=NOW,
    )
    after = review_recovery.assemble_today_queue(
        _connection(db_path),
        ranked=six,
        recoverable_slots=[],
        comparison_cache={},
        reviewed_count=0,
        limit=5,
        now=NOW,
    )

    assert [item.card_id for item in before.items] == [
        item.card_id for item in after.items
    ] == [f"release:u{index}" for index in range(5)]
    assert before.deferred_reason is None
    assert after.deferred_reason == "daily_limit"
    assert before.identity["scope"]["eligibleDue"] == 5
    assert after.identity["scope"]["eligibleDue"] == 6
    assert before.identity["stamp"] != after.identity["stamp"]


def test_one_card_reported_on_two_surfaces_is_two_identities(db_path: Path) -> None:
    """A card listed as due and as recoverable is counted twice, not folded."""
    once = _queue_identity(
        db_path,
        ranked=[_ranked("release:u1")],
        recoverable_slots=[(PAST, "release:u2", "u2", "相似对角化")],
    )
    both = _queue_identity(
        db_path,
        ranked=[_ranked("release:u1")],
        recoverable_slots=[(PAST, "release:u1", "u1", "特征值")],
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


def test_the_source_token_carries_the_revision_and_not_the_title() -> None:
    """A session title is rendered text; its revision is the input.

    ``review_sessions`` only changes through ``transition_session``, which bumps
    ``revision`` on every write, so a title cannot move without the revision
    moving too. The token has to follow the revision, not the title.
    """
    session = {"id": "s-1", "revision": 3, "title": "复习笔记", "state": "active"}

    tokens = desk._source_tokens({"s-1": (session, desk.READY, "thread-1")})
    renamed = desk._source_tokens(
        {"s-1": ({**session, "title": "另一个标题"}, desk.READY, "thread-1")}
    )
    revised = desk._source_tokens(
        {"s-1": ({**session, "revision": 4}, desk.READY, "thread-1")}
    )

    assert tokens == renamed
    assert tokens != revised
    assert projection_identity.canonical_json(tokens).count("复习笔记") == 0


def test_a_changed_coverage_profile_moves_the_queue_stamp(db_path: Path) -> None:
    """The Warranted Claim Profile is read per due card and has no revision."""

    def ranked_with(coverage: dict | None) -> list[tuple]:
        due = DueReview(
            card_id="release:objective:v1",
            target_kind="objective",
            learning_unit_id=None,
            objective_version_id="v1",
            unit_title="解释特征值",
            due_at=PAST,
            coverage=coverage,
        )
        return [(0, PAST, "release:objective:v1", due)]

    before = _queue_identity(db_path, ranked=ranked_with({"supported": []}))
    after = _queue_identity(
        db_path, ranked=ranked_with({"supported": ["concept-1"]})
    )
    without = _queue_identity(db_path, ranked=ranked_with(None))

    assert before["stamp"] != after["stamp"]
    assert without["stamp"] != before["stamp"]


def test_a_changed_material_revision_moves_the_queue_stamp() -> None:
    """A retained-material card is identified by the revision it was read at."""
    base = review_recovery.queue_tokens(
        ranked=[],
        recoverable=[_recoverable("release:u2")],
        needs_review=[],
    )
    moved = review_recovery.queue_tokens(
        ranked=[],
        recoverable=[replace(_recoverable("release:u2"), content_revision_id="rev-3")],
        needs_review=[],
    )

    first = projection_identity.stamp(
        kind="release_today_queue", version="v1", identity=base
    )
    second = projection_identity.stamp(
        kind="release_today_queue", version="v1", identity=moved
    )

    assert first != second


def test_the_rank_the_page_is_cut_on_moves_the_queue_stamp(db_path: Path) -> None:
    """Membership of the page is decided by priority, so priority is an input.

    Two reads over the same six cards can show different five of them, with every
    card field unchanged, because one card outranked another.
    """
    low = sorted(
        (_ranked(f"release:cap-{index}", priority=index) for index in range(6)),
        key=lambda row: (row[0], row[1], row[2]),
    )
    promoted = sorted(
        [
            *(_ranked(f"release:cap-{index}", priority=index) for index in range(5)),
            _ranked("release:cap-5", priority=-1),
        ],
        key=lambda row: (row[0], row[1], row[2]),
    )

    before = review_recovery.assemble_today_queue(
        _connection(db_path),
        ranked=low,
        recoverable_slots=[],
        comparison_cache={},
        reviewed_count=0,
        limit=5,
        now=NOW,
    )
    after = review_recovery.assemble_today_queue(
        _connection(db_path),
        ranked=promoted,
        recoverable_slots=[],
        comparison_cache={},
        reviewed_count=0,
        limit=5,
        now=NOW,
    )

    assert [item.card_id for item in before.items] == [
        f"release:cap-{index}" for index in range(5)
    ]
    assert [item.card_id for item in after.items] == [
        "release:cap-5",
        *[f"release:cap-{index}" for index in range(4)],
    ]
    assert before.identity["scope"]["eligibleDue"] == after.identity["scope"][
        "eligibleDue"
    ]
    assert before.identity["stamp"] != after.identity["stamp"]


def test_readability_is_resolved_for_the_page_only(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A retained card the page never shows costs an identity read, not a sidecar.

    Resolving readability for every retained slot made one queue read 11x more
    expensive on the text formats, because each resolve reads the evidence of
    every block of the unit.
    """
    resolved: list[str] = []
    resolved_state = review_recovery.unit_review_state

    def counting(conn, unit_id, **kwargs):
        if kwargs.get("resolve_readability", True):
            resolved.append(unit_id)
        return resolved_state(conn, unit_id, **kwargs)

    monkeypatch.setattr(review_recovery, "unit_review_state", counting)
    slots = [
        (PAST, f"release:u{index:02d}", f"u{index:02d}", "特征值")
        for index in range(12)
    ]

    today = review_recovery.assemble_today_queue(
        _connection(db_path),
        ranked=[],
        recoverable_slots=slots,
        comparison_cache={},
        reviewed_count=0,
        limit=5,
        now=NOW,
    )

    assert len(today.recoverable) == 5
    assert resolved == [f"u{index:02d}" for index in range(5)]
    assert today.identity["scope"]["recoverableConsumed"] == 12


def test_the_page_size_does_not_move_the_queue_stamp(db_path: Path) -> None:
    """The applied limit decides what is shown, never which facts were read.

    The slot that crosses the page boundary must keep one identity token, or a
    different ``limit`` over the same retained slots would change the stamp.
    """
    slots = [
        (PAST, f"release:u{index:02d}", f"u{index:02d}", "特征值")
        for index in range(12)
    ]

    four = review_recovery.assemble_today_queue(
        _connection(db_path),
        ranked=[],
        recoverable_slots=slots,
        comparison_cache={},
        reviewed_count=0,
        limit=4,
        now=NOW,
    )
    five = review_recovery.assemble_today_queue(
        _connection(db_path),
        ranked=[],
        recoverable_slots=slots,
        comparison_cache={},
        reviewed_count=0,
        limit=5,
        now=NOW,
    )

    assert [entry.card_id for entry in four.recoverable] == [
        f"release:u{index:02d}" for index in range(4)
    ]
    assert [entry.card_id for entry in five.recoverable] == [
        f"release:u{index:02d}" for index in range(5)
    ]
    assert four.identity["scope"]["limit"] == 4
    assert five.identity["scope"]["limit"] == 5
    assert four.identity["stamp"] == five.identity["stamp"]
