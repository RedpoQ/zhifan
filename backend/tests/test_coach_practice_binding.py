"""#518: a coach-written question is bound to its card, judged, and reviewed.

Three facts are under test, and they are the three that were missing:

* **the question is written through the one owner.** ``artifact.create`` accepts
  an optional ``practiceQuestion``; the row is admitted and frozen by
  ``question_service.save_questions_in_connection`` in the dispatch transaction,
  so the card and its question exist together or not at all. There is no second
  place a question text can be written, and no second copy of it inside the card:
  the card's submit component is filled from the stored question.
* **the answer is judged and scheduled.** A wrong answer on a coach-written
  choice question reaches ``answer_service`` and the existing review follow-up,
  and the same question id appears on the card, the attempt and the review scope.
* **an open discussion prompt is explicitly not counted.** It is a bound card
  (it has a question id) whose question is *typed* ``open_discussion``, so "not
  reviewed" is a declared property, never "the card forgot to bind a question".
  The response says so in ``reviewPolicy``, and the coach review says so in its own
  basis: ``not_judged_by_design``, which is a different claim from
  ``pending_judgement`` (a verdict that is expected and not there yet).
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from app.services import (
    artifact_service,
    fsrs_card_service,
    study_thread_due_review,
    study_thread_service,
)
from app.services.agent.action_dispatcher import WriteCommand
from app.services.agent.fake_runtime import FakeRuntime
from app.services.agent.learning_context import MaterialContext
from app.services.agent.policy_snapshot import create_tool_policy_snapshot
from app.services.agent.tools import ToolNotAllowed
from app.services.agent_store_sqlite import build_store
from app.services.study_thread_coach_review import plan_review
from app.storage import database, fsrs_repository, init_database
from tests.agent_support import default_profile, make_services

ARTIFACT_TOOL = "artifact.create"
TIMESTAMP = "2026-01-01T00:00:00+00:00"
DOCUMENT_ID = "doc-518"
REVISION = "rev-518"
UNIT_ID = f"{DOCUMENT_ID}-{REVISION}-lu-0001"
CHUNK_ID = "chunk-518"
CHUNK_BODY = "二分查找每次把搜索区间折半，因此最坏情况是对数时间。"

STEM = "二分查找的最坏时间复杂度是？"
OPTIONS = [
    {"key": "A", "text": "O(log n)，因为每一步把区间折半"},
    {"key": "B", "text": "O(n)，因为要逐个比较"},
    {"key": "C", "text": "O(n log n)，因为要先排序"},
]
#: A coach question with more than one correct key: the third type the coach may
#: create, and the only one whose criterion is a whole set rather than one key.
MULTI_STEM = "二分查找的两个事实是？"
MULTI_OPTIONS = [
    {"key": "A", "text": "每一步把搜索区间折半"},
    {"key": "B", "text": "数组无序时也能保证对数时间"},
    {"key": "C", "text": "最坏情况的比较次数是对数级"},
    {"key": "D", "text": "每次比较都要复制整个数组"},
]
MULTI_CORRECT = ["A", "C"]
CHOICE_BLOCKS = [
    {
        "id": "q1",
        "component": "choice",
        # What the model wrote by hand. The stored question owns the prompt, so
        # this is replaced - a card cannot show text the judge never saw.
        "props": {"prompt": "（占位）", "options": ["占位一", "占位二"]},
    }
]
OPEN_STEM = "说说为什么折半能让最坏情况变成对数时间？"
OPEN_BLOCKS = [
    {"id": "q1", "component": "shortAnswer", "props": {"prompt": "（占位）"}}
]


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


def _seed(db_path: Path) -> None:
    with database.get_connection(db_path) as conn:
        conn.execute(
            "INSERT INTO documents (id, title, file_name, file_path, page_count,"
            " status, created_at, updated_at, current_content_revision_id)"
            " VALUES (?,?,?,?,1,'ready',?,?,?)",
            (DOCUMENT_ID, "算法笔记", "algo.md", "/tmp/algo.md", TIMESTAMP, TIMESTAMP, REVISION),
        )
        conn.execute(
            "INSERT INTO learning_units (id, document_id, title, summary,"
            " key_points_json, difficulties_json, source_refs_json,"
            " content_revision_id, status, created_at, updated_at)"
            " VALUES (?,?,?,?,'[]','[]',?,?, 'active',?,?)",
            (
                UNIT_ID,
                DOCUMENT_ID,
                "二分查找",
                "折半搜索",
                json.dumps([{"chunkId": CHUNK_ID}]),
                REVISION,
                TIMESTAMP,
                TIMESTAMP,
            ),
        )
        conn.execute(
            "INSERT INTO chunks (id, document_id, page_start, page_end, section,"
            " content, token_count, created_at) VALUES (?,?,1,1,?,?,10,?)",
            (CHUNK_ID, DOCUMENT_ID, "二分查找", CHUNK_BODY, TIMESTAMP),
        )
        conn.commit()


class Harness:
    """One running run, one study thread, and the real composition."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.services, self.store, _clock = make_services(
            db_path=db_path, store=build_store(db_path)
        )
        self.thread = study_thread_service.create_thread(
            db_path=db_path,
            problem_statement="掌握二分查找的时间复杂度",
            idempotency_key="thread-518",
            source={"documentId": DOCUMENT_ID, "learningUnitId": UNIT_ID},
        )["bundle"]["thread"]
        runtime = FakeRuntime(mode="hang")
        record = self.services.runs.create_run(
            conversation_id=str(self.thread["conversationId"]),
            user_input="讲讲二分查找",
            runtime_kind=runtime.kind,
            config=default_profile().snapshot(),
            selected_tools=(ARTIFACT_TOOL,),
        )
        self.services.runs.start_run(record.id, adapter=runtime)
        self.run_id = record.id
        self._dispatch = 0

    def policy(self, *, material: bool = True):
        return create_tool_policy_snapshot(
            self.services.catalog,
            selected_tools=(ARTIFACT_TOOL,),
            source="test",
            runtime_kind="native",
            authorized_material=(
                MaterialContext(
                    document_id=DOCUMENT_ID,
                    learning_unit_id=UNIT_ID,
                    content_revision_id=REVISION,
                    document_title="算法笔记",
                    unit_title="二分查找",
                    excerpt=CHUNK_BODY,
                    char_count=len(CHUNK_BODY),
                    truncated=False,
                    unit_status="active",
                )
                if material
                else None
            ),
            authorized_thread_id=str(self.thread["id"]),
            authorized_thread_revision=int(self.thread["revision"]),
        )

    def create_card(self, payload: dict, *, material: bool = True) -> dict:
        self._dispatch += 1
        result = self.services.dispatcher.dispatch(
            run_id=self.run_id,
            tool_name=ARTIFACT_TOOL,
            command=WriteCommand(
                command_id=f"cmd-{self._dispatch}",
                idempotency_key=f"idem-{self._dispatch}",
                payload=payload,
            ),
            policy=self.policy(material=material),
        )
        return artifact_service.get_artifact(result.resource_ids[0], db_path=self.db_path)

    def submit(self, artifact: dict, answer: dict, *, hint_used: bool = False) -> dict:
        return artifact_service.submit_artifact_answer(
            artifact_id=artifact["artifactId"],
            expected_revision=artifact["revision"],
            component_id="q1",
            answer=answer,
            hint_used=hint_used,
            db_path=self.db_path,
        )

    def review(self, submitted: dict, artifact: dict):
        return plan_review(
            str(self.thread["id"]),
            thread_revision=int(self.thread["revision"]),
            submission_ref={
                "kind": "openui_observation",
                "observationId": submitted["observation"]["id"],
                "artifactId": artifact["artifactId"],
            },
            recommendation_id="recommendation-518",
            db_path=self.db_path,
        )


@pytest.fixture()
def db_path(tmp_path: Path) -> Path:
    path = tmp_path / "data" / "index" / "zhifan.sqlite3"
    init_database(path)
    _seed(path)
    return path


@pytest.fixture()
def harness(db_path: Path) -> Harness:
    return Harness(db_path)


def _rows(db_path: Path, sql: str, params: tuple[object, ...] = ()) -> list[dict]:
    with sqlite3.connect(db_path) as conn:
        conn.row_factory = sqlite3.Row
        return [dict(row) for row in conn.execute(sql, params)]


def _count(db_path: Path, sql: str, params: tuple[object, ...] = ()) -> int:
    return len(_rows(db_path, sql, params))


def _practice_payload(*, blocks: list[dict] | None = None, **question: object) -> dict:
    declared = {
        "type": "single_choice",
        "stem": STEM,
        "options": OPTIONS,
        "correctKeys": ["A"],
    }
    declared.update(question)
    return {
        "title": "二分查找：时间复杂度",
        "blocks": CHOICE_BLOCKS if blocks is None else blocks,
        "practiceQuestion": declared,
    }


# ---------------------------------------------------------------------------
# The question is written through the one owner, once
# ---------------------------------------------------------------------------


def test_a_practice_card_stores_the_question_it_asks(
    harness: Harness, db_path: Path
) -> None:
    artifact = harness.create_card(_practice_payload())

    questions = _rows(db_path, "SELECT * FROM questions")
    assert len(questions) == 1
    question = questions[0]
    assert question["type"] == "single_choice"
    assert question["stem"] == STEM
    assert question["learning_unit_id"] == UNIT_ID
    assert json.loads(question["correct_answers_json"]) == ["A"]

    # The card is bound to the row it created, and a submission can name options.
    assert artifact["practiceQuestionId"] == question["id"]
    assert artifact["practiceChoice"]["interactionMode"] == "single_choice"

    # One copy of the question text: the card's submit component shows the
    # stored stem and the stored options, not the placeholder the model wrote.
    submit = next(
        block for block in artifact["document"] if block["component"] == "choice"
    )
    assert submit["props"]["prompt"] == STEM
    assert submit["props"]["options"] == [option["text"] for option in OPTIONS]


def test_a_wrong_answer_is_judged_and_enters_review(
    harness: Harness, db_path: Path
) -> None:
    artifact = harness.create_card(_practice_payload())
    question_id = artifact["practiceQuestionId"]
    assert question_id

    # A wrong selection names the declared wrong option key: the closed option
    # set is the whole answer space, so this is a verdict, not a guess.
    submitted = harness.submit(
        artifact, {"kind": "choice", "selectedOptionKeys": ["B"]}
    )

    judgement = submitted["feedback"]["judgement"]
    assert judgement["source"] == "app_judged"
    assert judgement["result"] == "wrong"
    assert submitted["feedback"]["reviewPolicy"] == "scheduled"

    attempts = _rows(db_path, "SELECT * FROM answer_attempts")
    assert [row["question_id"] for row in attempts] == [question_id]

    schedules = _rows(db_path, "SELECT * FROM review_schedules")
    assert [
        json.loads(row["scope_json"])["conceptId"] for row in schedules
    ] == [f"practice:{question_id}"]

    plan = harness.review(submitted, artifact)
    assert plan.review_basis == "judged"
    assert f"practice:{question_id}" == json.loads(schedules[0]["scope_json"])["conceptId"]
    assert plan.marker["practiceQuestionId"] != question_id  # the answered one is excluded


def test_the_due_review_read_names_the_same_question_and_due_date(
    harness: Harness, db_path: Path
) -> None:
    artifact = harness.create_card(_practice_payload())
    question_id = artifact["practiceQuestionId"]
    submitted = harness.submit(
        artifact, {"kind": "choice", "selectedOptionKeys": ["B"]}
    )
    attempt_id = submitted["feedback"]["judgement"]["attemptId"]
    attempt = _rows(
        db_path, "SELECT question_id FROM answer_attempts WHERE id = ?;" , (attempt_id,)
    )[0]
    card = _rows(
        db_path,
        "SELECT card_id FROM fsrs_review_history WHERE attempt_id = ?;",
        (attempt_id,),
    )[0]
    due_at = _rows(
        db_path, "SELECT due_at FROM fsrs_cards WHERE id = ?;", (card["card_id"],)
    )[0]["due_at"]
    future = "2999-01-01T00:00:00+00:00"

    bundle = study_thread_service.get_thread_bundle(
        str(harness.thread["id"]), db_path=db_path, now=future
    )
    item = bundle["dueItems"][0]
    assert bundle["dueReviewCount"] == 1
    assert item["cardId"] == card["card_id"]
    assert item["dueAt"] == due_at and item["dueAt"] is not None
    assert item["practiceQuestionId"] == question_id
    assert artifact["practiceQuestionId"] == attempt["question_id"]
    assert item["practiceQuestionId"] == attempt["question_id"]



def test_a_legacy_due_card_without_a_bound_question_stays_readable(
    harness: Harness, db_path: Path
) -> None:
    fsrs_card_service.create_card(
        UNIT_ID, db_path=db_path, card_id="legacy-due-card"
    )

    bundle = study_thread_service.get_thread_bundle(
        str(harness.thread["id"]),
        db_path=db_path,
        now="2999-01-01T00:00:00+00:00",
    )
    item = next(
        row for row in bundle["dueItems"] if row["cardId"] == "legacy-due-card"
    )
    assert item["practiceQuestionId"] is None
    assert item["questionId"] is None
    assert item["dueAt"] is None


def test_a_locked_review_history_read_fails_instead_of_faking_a_null_question(
    harness: Harness, db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fsrs_card_service.create_card(
        UNIT_ID, db_path=db_path, card_id="legacy-due-card"
    )

    def locked(*_args, **_kwargs):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(fsrs_repository, "latest_attempt_question_ids", locked)
    with pytest.raises(sqlite3.OperationalError, match="database is locked"):
        study_thread_service.get_thread_bundle(
            str(harness.thread["id"]),
            db_path=db_path,
            now="2999-01-01T00:00:00+00:00",
        )


def test_a_missing_fsrs_cards_column_fails_instead_of_returning_an_empty_queue() -> None:
    class _MissingColumnConnection:
        def execute(self, *_args, **_kwargs):
            raise sqlite3.OperationalError("no such column: due_at")

    with pytest.raises(sqlite3.OperationalError, match="no such column: due_at"):
        study_thread_due_review.due_review_batch(
            _MissingColumnConnection(), ["unit-518"]
        )


def test_latest_attempt_question_ids_does_not_swallow_operational_errors() -> None:
    class _LockedConnection:
        def execute(self, *_args, **_kwargs):
            raise sqlite3.OperationalError("database is locked")

    with pytest.raises(sqlite3.OperationalError, match="database is locked"):
        fsrs_repository.latest_attempt_question_ids(
            _LockedConnection(), ["card-518"]
        )


def test_a_pre_0577_snapshot_without_the_attempt_column_stays_readable(
    harness: Harness, db_path: Path, tmp_path: Path
) -> None:
    artifact = harness.create_card(_practice_payload())
    harness.submit(artifact, {"kind": "choice", "selectedOptionKeys": ["B"]})

    snapshot = tmp_path / "pre-0577.sqlite3"
    with sqlite3.connect(db_path) as source, sqlite3.connect(snapshot) as target:
        source.backup(target)
        target.execute("DROP INDEX IF EXISTS idx_fsrs_review_history_attempt;")
        for trigger in (
            "fsrs_review_history_no_replace",
            "fsrs_review_history_no_update",
            "fsrs_review_history_no_delete",
        ):
            target.execute(f"DROP TRIGGER IF EXISTS {trigger};")
        target.execute("ALTER TABLE fsrs_review_history DROP COLUMN attempt_id;")
        target.commit()
        columns = {
            row[1]
            for row in target.execute("PRAGMA table_info(fsrs_review_history);")
        }
    assert "attempt_id" not in columns

    bundle = study_thread_service.get_thread_bundle(
        str(harness.thread["id"]),
        db_path=snapshot,
        now="2999-01-01T00:00:00+00:00",
    )
    assert bundle["dueReviewCount"] == 1
    assert bundle["dueItems"][0]["practiceQuestionId"] is None


def test_a_missing_review_history_table_stays_readable(
    harness: Harness, db_path: Path, tmp_path: Path
) -> None:
    artifact = harness.create_card(_practice_payload())
    harness.submit(artifact, {"kind": "choice", "selectedOptionKeys": ["B"]})

    snapshot = tmp_path / "no-review-history.sqlite3"
    with sqlite3.connect(db_path) as source, sqlite3.connect(snapshot) as target:
        source.backup(target)
        target.execute("DROP TABLE fsrs_review_history;")
        target.commit()
        tables = {
            row[0]
            for row in target.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table';"
            )
        }
    assert "fsrs_review_history" not in tables

    bundle = study_thread_service.get_thread_bundle(
        str(harness.thread["id"]),
        db_path=snapshot,
        now="2999-01-01T00:00:00+00:00",
    )
    assert bundle["dueReviewCount"] == 1
    assert bundle["dueItems"][0]["practiceQuestionId"] is None


def test_latest_attempt_question_ids_keeps_the_newest_rating() -> None:
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript(
        "CREATE TABLE fsrs_review_history ("
        "id INTEGER PRIMARY KEY, card_id TEXT, attempt_id TEXT, reviewed_at TEXT);"
        "CREATE TABLE answer_attempts (id TEXT PRIMARY KEY, question_id TEXT);"
        "INSERT INTO answer_attempts (id, question_id) VALUES"
        " ('attempt-old', 'question-old'), ('attempt-new', 'question-new');"
        "INSERT INTO fsrs_review_history (id, card_id, attempt_id, reviewed_at) VALUES"
        " (1, 'card-518', 'attempt-old', '2026-01-01T00:00:00+00:00'),"
        " (2, 'card-518', 'attempt-new', '2026-01-02T00:00:00+00:00');"
    )

    assert fsrs_repository.latest_attempt_question_ids(conn, ["card-518"]) == {
        "card-518": "question-new"
    }


def test_a_coach_multiple_choice_card_is_judged_by_its_declared_key_set(
    harness: Harness, db_path: Path
) -> None:
    """The coach's multi-key question is decidable too, from its declared set."""

    artifact = harness.create_card(
        _practice_payload(
            type="multiple_choice",
            stem=MULTI_STEM,
            options=MULTI_OPTIONS,
            correctKeys=MULTI_CORRECT,
        )
    )
    question_id = artifact["practiceQuestionId"]
    assert question_id

    # The card presents the stored option set, and the binding keeps every key, so
    # a selection can name any of them.
    assert artifact["practiceChoice"]["interactionMode"] == "multiple_choice"
    assert [option["key"] for option in artifact["practiceChoice"]["options"]] == [
        option["key"] for option in MULTI_OPTIONS
    ]

    # One of the two correct keys: a missing key is a failed criterion, not a
    # verdict about the option the learner happened to pick.
    submitted = harness.submit(
        artifact, {"kind": "choice", "selectedOptionKeys": [MULTI_CORRECT[0]]}
    )
    judgement = submitted["feedback"]["judgement"]
    assert judgement["source"] == "app_judged"
    assert judgement["result"] == "wrong"
    assert judgement["errorReason"]
    assert submitted["feedback"]["reviewPolicy"] == "scheduled"
    assert submitted["feedback"]["review"]

    assert [row["question_id"] for row in _rows(db_path, "SELECT * FROM answer_attempts")] == [
        question_id
    ]
    assert [
        json.loads(row["scope_json"])["conceptId"]
        for row in _rows(db_path, "SELECT * FROM review_schedules")
    ] == [f"practice:{question_id}"]


def test_a_correct_answer_on_a_coach_question_is_judged_correct(
    harness: Harness, db_path: Path
) -> None:
    """The verdict has two sides: a clean hit is judged, and it is not a blind spot."""

    artifact = harness.create_card(_practice_payload())
    question_id = artifact["practiceQuestionId"]
    assert question_id

    submitted = harness.submit(artifact, {"kind": "choice", "selectedOptionKeys": ["A"]})
    judgement = submitted["feedback"]["judgement"]
    assert judgement["source"] == "app_judged"
    assert judgement["result"] == "correct"
    assert judgement["attemptId"]
    assert submitted["feedback"]["blindSpot"] is None

    # The verdict is bound to the same question the card names, and a correct
    # answer is not a failed criterion: nothing is queued as a miss.
    assert [row["question_id"] for row in _rows(db_path, "SELECT * FROM answer_attempts")] == [
        question_id
    ]
    assert _rows(db_path, "SELECT * FROM review_schedules") == []
    assert _rows(db_path, "SELECT * FROM weakness_items") == []


def test_a_coach_choice_submission_reaches_fsrs_once_by_its_attempt(
    harness: Harness, db_path: Path
) -> None:
    """The option clicked on the coach's card is the attempt that scheduled review."""
    artifact = harness.create_card(_practice_payload())
    selection = {"kind": "choice", "selectedOptionKeys": ["B"]}
    first = harness.submit(artifact, selection)["feedback"]["judgement"]
    replay = harness.submit(artifact, selection)["feedback"]["judgement"]
    assert first["result"] == "wrong"
    assert replay["replayed"] and replay["attemptId"] == first["attemptId"]

    # The scheduler owns its target; provenance is the attempt, not a
    # requirement that its card ID be the question ID.
    reviews = _rows(
        db_path,
        "SELECT a.id, a.question_id, a.user_answer, c.due_at "
        "FROM fsrs_review_history h JOIN answer_attempts a ON a.id = h.attempt_id "
        "JOIN fsrs_cards c ON c.id = h.card_id",
    )
    assert len(reviews) == 1
    assert reviews[0]["id"] == first["attemptId"]
    assert reviews[0]["question_id"] == artifact["practiceQuestionId"]
    assert reviews[0]["user_answer"] == OPTIONS[1]["text"]
    assert reviews[0]["due_at"] is not None


def test_an_open_discussion_prompt_is_bound_and_explicitly_not_counted(
    harness: Harness, db_path: Path
) -> None:
    artifact = harness.create_card(
        {
            "title": "为什么折半更快",
            "blocks": OPEN_BLOCKS,
            "practiceQuestion": {
                "type": "open_discussion",
                "stem": OPEN_STEM,
                "referencePoints": "每一步把候选区间减半，递归深度是 log2(n)。",
            },
        }
    )

    questions = _rows(db_path, "SELECT * FROM questions")
    assert [question["type"] for question in questions] == ["open_discussion"]
    # Bound, not unbound: "not reviewed" is the question's declared type, so a
    # missing question id can never be mistaken for it.
    assert artifact["practiceQuestionId"] == questions[0]["id"]
    assert artifact["practiceChoice"] is None

    submitted = harness.submit(
        artifact, {"kind": "short-answer", "text": "因为区间每次减半，所以比较次数是 log n 量级。"}
    )

    feedback = submitted["feedback"]
    assert feedback["reviewPolicy"] == "not_counted"
    assert feedback["judgement"]["source"] == "not_judged"
    assert feedback["judgement"]["reason"] == "open_discussion"
    assert "open_discussion_not_counted" in feedback["notes"]
    assert feedback["review"] is None
    assert feedback["blindSpot"] is None

    # Nothing was compared and nothing was scheduled.
    assert _rows(db_path, "SELECT id FROM fsrs_review_history") == []
    assert _rows(db_path, "SELECT * FROM answer_attempts") == []
    assert _rows(db_path, "SELECT * FROM review_schedules") == []
    assert _rows(db_path, "SELECT * FROM weakness_items") == []

    plan = harness.review(submitted, artifact)
    # Not judged by design, not "waiting for a verdict that never comes": the
    # basis is the one that says nothing is owed here.
    assert plan.review_basis == "not_judged_by_design"
    assert plan.marker["reviewBasis"] == "not_judged_by_design"
    assert "开放讨论题" in plan.submission_text
    assert "不计入复习" in plan.submission_text
    assert "按题型不判定" in plan.submission_text
    # A declared "nothing compares this" never reads as a missing verdict.
    assert "没有正式判定" not in plan.submission_text
    assert _rows(db_path, "SELECT * FROM answer_attempts") == []
    assert _rows(db_path, "SELECT * FROM review_schedules") == []


def test_an_open_discussion_review_offers_no_unconfirmed_step(
    harness: Harness, db_path: Path
) -> None:
    """A judged question for the same unit is offered, not a "re-confirmation"."""

    # A second card in the same unit gives the review a judgeable candidate, so the
    # practice branch (the one that used to claim a step was never confirmed) runs.
    harness.create_card(_practice_payload())
    artifact = harness.create_card(
        {
            "title": "为什么折半更快",
            "blocks": OPEN_BLOCKS,
            "practiceQuestion": {
                "type": "open_discussion",
                "stem": OPEN_STEM,
                "referencePoints": "每一步把候选区间减半，递归深度是 log2(n)。",
            },
        }
    )
    submitted = harness.submit(
        artifact, {"kind": "short-answer", "text": "因为每次区间减半，所以只需要 log n 步。"}
    )

    plan = harness.review(submitted, artifact)
    assert plan.review_basis == "not_judged_by_design"
    assert plan.marker["recommendationKind"] == "practice_question"
    reason = str(plan.marker["reason"])
    assert "开放讨论题" in reason
    assert "不判定" in reason
    # It has no "这一步没有确认" to report, so it must not say one.
    assert "确认这一步" not in reason
    assert "没有正式判定" not in reason


def test_a_practice_question_observation_with_no_verdict_stays_pending(
    harness: Harness, db_path: Path
) -> None:
    """The new basis did not take over the old meaning.

    A judged-type question whose submission produced no comparable verdict (typed
    text that names no declared option) is still *owed* a verdict, so it stays
    ``pending_judgement`` and the next step still says the step is unconfirmed.
    """

    question_card = harness.create_card(_practice_payload())
    question_id = question_card["practiceQuestionId"]
    assert question_id
    # A second judged question in the unit, so the practice branch runs and its copy
    # can be compared with the open-discussion branch above.
    harness.create_card(_practice_payload())
    # A stored card whose submit component is shortAnswer (a legacy/manual shape;
    # the tool binds single_choice to a choice component). The submitted answer
    # kind still matches its component, so the service judges the typed text and
    # reports that the closed option criterion could not evaluate it.
    artifact = artifact_service.create_artifact(
        kind="openui",
        title="二分查找：时间复杂度（文字作答）",
        document=OPEN_BLOCKS,
        raw=json.dumps(OPEN_BLOCKS, ensure_ascii=False),
        sources=[],
        catalog_version=2,
        schema_version=1,
        run_id=harness.run_id,
        practice_question_id=str(question_id),
        db_path=db_path,
    )
    submitted = harness.submit(
        artifact, {"kind": "short-answer", "text": "我不确定，可能是 O(n) 吧。"}
    )
    judgement = submitted["feedback"]["judgement"]
    assert judgement["source"] == "app_judged"
    assert judgement["result"] == "unknown"
    assert judgement["reason"] == "criterion_could_not_evaluate_submission"

    plan = harness.review(submitted, artifact)
    assert plan.review_basis == "pending_judgement"
    assert plan.marker["reviewBasis"] == "pending_judgement"
    assert "没有正式判定" in plan.submission_text
    assert "按题型不判定" not in plan.submission_text
    assert plan.marker["recommendationKind"] == "practice_question"
    reason = str(plan.marker["reason"])
    assert "没有正式判定" in reason
    assert "确认这一步" in reason
    assert "开放讨论题" not in reason


def test_an_open_discussion_card_never_schedules_even_with_a_hint(
    harness: Harness, db_path: Path
) -> None:
    artifact = harness.create_card(
        {
            "title": "为什么折半更快",
            "blocks": OPEN_BLOCKS,
            "practiceQuestion": {
                "type": "open_discussion",
                "stem": OPEN_STEM,
                "referencePoints": "每一步把候选区间减半，递归深度是 log2(n)。",
            },
        }
    )

    harness.submit(
        artifact,
        {"kind": "short-answer", "text": "我不确定。"},
        hint_used=True,
    )

    # Hint use is a fact about the observation; it is not evidence of a blind
    # spot on a prompt that measures nothing, and it schedules nothing.
    assert _rows(db_path, "SELECT * FROM weakness_items") == []
    assert _rows(db_path, "SELECT * FROM review_schedules") == []
    bundle = study_thread_service.get_thread_bundle(
        str(harness.thread["id"]),
        db_path=db_path,
        now="2999-01-01T00:00:00+00:00",
    )
    assert bundle["dueReviewCount"] == 0
    assert bundle["dueItems"] == []


# ---------------------------------------------------------------------------
# Refusals: nothing is half-written
# ---------------------------------------------------------------------------


def test_a_card_cannot_bind_and_create_a_question_at_once(
    harness: Harness, db_path: Path
) -> None:
    payload = _practice_payload()
    payload["questionId"] = "question-existing"

    with pytest.raises(ToolNotAllowed) as refusal:
        harness.create_card(payload)

    assert refusal.value.detail["reason"] == "invalid_arguments"
    assert _count(db_path, "SELECT id FROM questions") == 0
    assert _count(db_path, "SELECT id FROM artifacts") == 0


def test_a_question_type_outside_the_closed_set_is_refused(
    harness: Harness, db_path: Path
) -> None:
    with pytest.raises(ToolNotAllowed) as refusal:
        harness.create_card(_practice_payload(type="concept_recall"))

    # The schema refuses it before the handler: a free-text recall has no
    # criterion, so storing it would recreate the defect this slice removes.
    assert refusal.value.detail["reason"] == "invalid_arguments"
    assert _count(db_path, "SELECT id FROM questions") == 0


def test_a_stem_the_text_contract_refuses_writes_nothing(
    harness: Harness, db_path: Path
) -> None:
    with pytest.raises(ToolNotAllowed) as refusal:
        harness.create_card(
            _practice_payload(stem="下列哪一项是正确的？")
        )

    assert refusal.value.detail["reason"] == "invalid_arguments"
    # The card is not written either: the question and the card are one commit.
    assert _count(db_path, "SELECT id FROM questions") == 0
    assert _count(db_path, "SELECT id FROM artifacts") == 0


def test_a_practice_question_without_material_is_stored_unbound(
    harness: Harness, db_path: Path
) -> None:
    """#742: no material is no unit to bind, not a refusal.

    A thread can be started from a topic alone (#724), and refusing here left the
    coach unable to write the one thing that thread exists to practise. The honest
    shape is ``learning_unit_id IS NULL`` -- the same row an objective-backed pack
    item writes (migration 0285) -- never a pointer to a unit the run never saw.
    """
    harness.create_card(_practice_payload(), material=False)

    assert _count(db_path, "SELECT id FROM questions") == 1
    assert _count(db_path, "SELECT id FROM questions WHERE learning_unit_id IS NULL") == 1


def test_the_card_needs_exactly_one_submit_component(
    harness: Harness, db_path: Path
) -> None:
    blocks = [{"id": "intro", "component": "markdown", "props": {"text": "先看正文"}}]

    with pytest.raises(ToolNotAllowed) as refusal:
        harness.create_card(_practice_payload(blocks=blocks))

    assert refusal.value.detail["reason"] == "invalid_arguments"
    assert _count(db_path, "SELECT id FROM questions") == 0
    assert _count(db_path, "SELECT id FROM artifacts") == 0
