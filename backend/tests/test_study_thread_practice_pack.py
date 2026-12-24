"""Structured practice packs (BA-3): cache, per-item submit, review aggregation.

The pack is generated from the thread's own unit text + note draft and persisted
as a content-addressed receipt (chapter identity + document revision), so a cache
hit is 0-token and an ordinary note edit never invalidates it. A submission is
judged from the frozen options (zero model call); a wrong answer or a used hint
commits the Attempt + weakness + learning observation + FSRS rating and the
command receipt in one transaction. The result/hint -> rating rule is the answer
path's own rule (#393), so the same submission scores the same way on both paths.
"""
from __future__ import annotations

import json
import time
from contextlib import closing
from pathlib import Path

import pytest

from app.services import (
    answer_review_service,
    answer_service,
    fsrs_card_service,
    provider_headers,
    study_thread_service,
)
from app.services.fsrs_card_service import RATING_MAP_VERSION
from app.services.fsrs_inference import FSRS7_PARAMETERS, MODEL_VERSION
from app.storage import database
from app.storage.repositories import insert_question
from app.storage.study_thread_repository import insert_receipt

RAW_PACK = {
    "hint": "先回想图 3 的因果链。",
    "items": [
        {
            "kind": "true_false",
            "prompt": "图 3 中两个变量同时变化。",
            "options": [
                {
                    "key": "true",
                    "label": "正确",
                    "isCorrect": False,
                    "explanation": "两个变量是先后关系，不是同时变化。",
                },
                {
                    "key": "false",
                    "label": "错误",
                    "isCorrect": True,
                    "explanation": "图中两个变量确实不是同时变化。",
                },
            ],
            "noteTakeaway": "两个变量是先后关系。",
        },
        {
            "kind": "single_choice",
            "prompt": "图 3 展示的因果方向是？",
            "options": [
                {
                    "key": "A",
                    "label": "甲导致乙",
                    "isCorrect": True,
                    "explanation": "图中箭头从甲指向乙。",
                },
                {
                    "key": "B",
                    "label": "乙导致甲",
                    "isCorrect": False,
                    "explanation": "图中箭头方向相反。",
                },
                {
                    "key": "C",
                    "label": "两者无关",
                    "isCorrect": False,
                    "explanation": "图中两者存在关系。",
                },
            ],
            "noteTakeaway": "因果方向是甲到乙。",
        },
    ],
}


@pytest.fixture()
def db_path(tmp_path: Path) -> Path:
    path = tmp_path / "index" / "zhifan.sqlite3"
    database.init_database(path)
    return path


def _conn(db_path: Path):
    return closing(database.get_connection(db_path))


def _seed_source(db_path: Path) -> dict[str, str]:
    revision = "rev-1"
    with _conn(db_path) as conn:
        conn.execute(
            """
            INSERT INTO documents
              (id, title, file_name, file_path, page_count, status,
               created_at, updated_at, current_content_revision_id)
            VALUES ('doc-1','实验报告','report.md','/tmp/report.md',1,'ready',
                    '2026-01-01T00:00:00+00:00','2026-01-01T00:00:00+00:00',?)
            """,
            (revision,),
        )
        conn.execute(
            """
            INSERT INTO learning_units
              (id, document_id, title, summary, key_points_json, difficulties_json,
               source_refs_json, content_revision_id, status, created_at, updated_at)
            VALUES ('unit-1','doc-1','图 3','摘要','[]','[]','[{"chunkId":"chunk-1"}]',?,'active',
                    '2026-01-01T00:00:00+00:00','2026-01-01T00:00:00+00:00')
            """,
            (revision,),
        )
        conn.execute(
            """
            INSERT INTO chunks
              (id, document_id, page_start, page_end, section, content,
               token_count, created_at)
            VALUES ('chunk-1','doc-1',1,1,'图 3','图 3 展示因果链',10,
                    '2026-01-01T00:00:00+00:00')
            """
        )
        conn.commit()
    return {
        "documentId": "doc-1",
        "learningUnitId": "unit-1",
        "chunkId": "chunk-1",
        "contentRevisionId": revision,
    }


def _seed_unit(db_path: Path, unit_id: str) -> dict[str, str]:
    """Another LearningUnit of the same document: its own card, its own window.

    A review target is a Unit (#577), so legs that must each start from a card
    with no history need one unit each.
    """
    with _conn(db_path) as conn:
        conn.execute(
            """
            INSERT INTO learning_units
              (id, document_id, title, summary, key_points_json, difficulties_json,
               source_refs_json, content_revision_id, status, created_at, updated_at)
            VALUES (?,'doc-1',?,'摘要','[]','[]','[{"chunkId":"chunk-1"}]','rev-1','active',
                    '2026-01-01T00:00:00+00:00','2026-01-01T00:00:00+00:00')
            """,
            (unit_id, f"图 3（{unit_id}）"),
        )
        conn.commit()
    return {
        "documentId": "doc-1",
        "learningUnitId": unit_id,
        "chunkId": "chunk-1",
        "contentRevisionId": "rev-1",
    }


def _create_thread(db_path: Path, *, key: str = "thread-1", **overrides) -> dict:
    payload: dict = {"problem_statement": "讲清图 3 的因果链", "idempotency_key": key}
    payload.update(overrides)
    return study_thread_service.create_thread(db_path=db_path, **payload)["bundle"][
        "thread"
    ]


def _fake_pack_generator(monkeypatch: pytest.MonkeyPatch, *, counter: list | None = None):
    def fake(snapshot, *, focus_hint=None, retry_feedback=None, conversation_id=None):
        if counter is not None:
            counter.append(snapshot)
        return json.loads(json.dumps(RAW_PACK))

    monkeypatch.setattr(study_thread_service, "_pack_model_generation", fake)


def _generate(db_path: Path, thread_id: str, monkeypatch: pytest.MonkeyPatch, **kwargs):
    _fake_pack_generator(monkeypatch, **kwargs)
    return study_thread_service.generate_structured_practice_pack(
        thread_id, db_path=db_path
    )


def _ratings(db_path: Path, card_id: str) -> list[int]:
    """The card's committed FSRS ratings, in review order."""
    return [
        review["rating"]
        for review in fsrs_card_service.list_reviews(card_id, db_path=db_path)
    ]


def _seed_fsrs_card(
    db_path: Path,
    *,
    card_id: str,
    unit_id: str,
    state: str,
    due_at: str | None = None,
    last_review_at: str | None = None,
) -> None:
    with _conn(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        if state == "new":
            conn.execute(
                """
                INSERT INTO fsrs_cards
                  (id, learning_unit_id, model_version, params_hash,
                   rating_map_version, difficulty, stability, stability_fast,
                   state, due_at, last_review_at, review_count, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, NULL, NULL, NULL, 'new', NULL, NULL, 0, ?, ?)
                """,
                (
                    card_id,
                    unit_id,
                    MODEL_VERSION,
                    FSRS7_PARAMETERS.sha256,
                    RATING_MAP_VERSION,
                    "2026-01-01T00:00:00+00:00",
                    "2026-01-01T00:00:00+00:00",
                ),
            )
        else:
            conn.execute(
                """
                INSERT INTO fsrs_cards
                  (id, learning_unit_id, model_version, params_hash,
                   rating_map_version, difficulty, stability, stability_fast,
                   state, due_at, last_review_at, review_count, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, 3.0, 1.0, 1.0, 'review', ?, ?, 1, ?, ?)
                """,
                (
                    card_id,
                    unit_id,
                    MODEL_VERSION,
                    FSRS7_PARAMETERS.sha256,
                    RATING_MAP_VERSION,
                    due_at,
                    last_review_at,
                    "2026-01-01T00:00:00+00:00",
                    "2026-01-01T00:00:00+00:00",
                ),
            )
        conn.commit()


class _PackReplyClient:
    """A model that answers the pack prompt with one fixed reply."""

    def __init__(self, reply: dict) -> None:
        self.reply = json.dumps(reply)

    def answer_with_context(self, **_kwargs: object) -> str:
        return self.reply


def test_a_thread_pack_generation_follows_the_thread_conversation(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#520: the pack is this thread's, so its direct call follows that conversation.

    The pack pipeline already holds the thread row; the row's conversation is what
    reaches the model client here, not the process-wide session it used before --
    the same id the DSH run path pins for that conversation.
    """
    source = _seed_source(db_path)
    thread = _create_thread(db_path, source=source)
    thread_conversation = thread["conversationId"]
    assert thread_conversation
    seen: list[str | None] = []

    def _require_client(conversation_id: str | None = None):
        seen.append(conversation_id)
        return _PackReplyClient(RAW_PACK), "fixture"

    # The real pipeline is under test here (no injected generator): only the model
    # client is replaced, so the identity has to travel the whole way itself.
    monkeypatch.setattr(
        "app.services.study_thread_coaching.client_for_attempt", _require_client
    )

    generated = study_thread_service.generate_structured_practice_pack(
        thread["id"], db_path=db_path
    )

    assert generated["status"] == "applied"
    assert seen == [thread_conversation]
    assert thread_conversation != provider_headers.default_session_id()


def test_generate_persists_questions_and_replays_from_cache(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = _seed_source(db_path)
    thread = _create_thread(db_path, source=source)
    calls: list = []
    _fake_pack_generator(monkeypatch, counter=calls)

    first = study_thread_service.generate_structured_practice_pack(
        thread["id"], db_path=db_path
    )
    assert first["status"] == "applied"
    pack = first["pack"]
    assert pack["packId"].startswith("practice-pack-")
    assert pack["threadId"] == thread["id"]
    assert pack["unitId"] == "unit-1"
    assert pack["hint"] == RAW_PACK["hint"]
    assert [item["kind"] for item in pack["items"]] == ["true_false", "single_choice"]
    for item in pack["items"]:
        # #577: a pack item is a Question, not a card. The card it files under is
        # the unit's review target, which the submit receipt reports.
        assert item["itemId"] and item["questionId"]
        # The delivered pack is the pre-submit projection (#524 F1): the frozen
        # answer key stays on the server, and the option text is what is sent.
        assert set(item) == {
            "itemId",
            "questionId",
            "kind",
            "prompt",
            "options",
            "needsReview",
            "coachRevealed",
            "lastRevealedAt",
        }, item
        assert all(set(option) == {"key", "label"} for option in item["options"])
    with _conn(db_path) as conn:
        frozen_json = conn.execute(
            "SELECT result_json FROM study_thread_receipts WHERE command = ? "
            "ORDER BY rowid DESC LIMIT 1;",
            ("generate_structured_practice_pack",),
        ).fetchone()[0]
    frozen = json.loads(frozen_json)["pack"]["items"][0]["options"]
    assert sum(1 for option in frozen if option["isCorrect"]) == 1
    assert all(option["explanation"] for option in frozen)
    # The frozen item keeps its takeaway; only the delivered copy drops it.
    assert json.loads(frozen_json)["pack"]["items"][0]["noteTakeaway"]
    with _conn(db_path) as conn:
        count = conn.execute(
            "SELECT COUNT(*) FROM questions WHERE learning_unit_id = 'unit-1'"
        ).fetchone()[0]
    assert count == 2
    assert len(calls) == 1

    # Same content replays from the cache without another model call.
    replay = study_thread_service.generate_structured_practice_pack(
        thread["id"], db_path=db_path
    )
    assert replay["status"] == "already_applied"
    assert replay["pack"]["packId"] == pack["packId"]
    assert len(calls) == 1

    got = study_thread_service.get_practice_pack(thread["id"], db_path=db_path)
    assert got["status"] == "ready"
    assert got["pack"]["packId"] == pack["packId"]
    assert len(calls) == 1


def test_get_before_generation_is_missing_and_pure(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = _seed_source(db_path)
    thread = _create_thread(db_path, source=source)

    def never_called(**kwargs):
        raise AssertionError("GET must never generate or call the model")

    monkeypatch.setattr(study_thread_service, "_pack_model_generation", never_called)
    got = study_thread_service.get_practice_pack(thread["id"], db_path=db_path)
    assert got["status"] == "missing"
    assert got["pack"] is None
    assert got["reason"] == "not_generated"


def test_pack_scope_identity_survives_note_edits_for_unit_and_objective_threads(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Note drift recovers each target from its own identity, never another one."""

    from app.services import note_service, study_thread_objective

    source = _seed_source(db_path)
    _seed_unit(db_path, "unit-2")
    unit_thread = _create_thread(db_path, key="unit-scope-one", source=source)
    other_unit_thread = _create_thread(
        db_path,
        key="unit-scope-two",
        source={**source, "learningUnitId": "unit-2"},
    )
    objective_thread = _create_thread(db_path, key="objective-scope")
    sealed = study_thread_objective.seal_objective_version(
        objective_thread["id"],
        db_path=db_path,
        idempotency_key="objective-scope-seal",
        action_text="回忆并写出",
        content_text="三个必要条件：定义域、对应法则、值域。",
        criterion={
            "type": "retrieval_text_set_v1",
            "responseMode": "text",
            "completion": "all_required",
            "requiredElements": [
                {
                    "id": "r1",
                    "acceptedTexts": ["三个必要条件：定义域、对应法则、值域。"],
                }
            ],
        },
    )
    version_id = sealed["objectiveVersion"]["id"]

    _fake_pack_generator(monkeypatch)
    unit_pack = study_thread_service.generate_structured_practice_pack(
        unit_thread["id"], db_path=db_path
    )["pack"]
    other_unit_pack = study_thread_service.generate_structured_practice_pack(
        other_unit_thread["id"], db_path=db_path
    )["pack"]
    objective_pack = study_thread_service.generate_structured_practice_pack(
        objective_thread["id"], db_path=db_path
    )["pack"]

    for thread, key in (
        (unit_thread, "unit-note-one"),
        (other_unit_thread, "unit-note-two"),
        (objective_thread, "objective-note"),
    ):
        note = note_service.get_note(thread["noteId"], db_path=db_path)
        note_service.update_note(
            thread["noteId"],
            expected_revision=note["revision"],
            body_markdown="【笔记】写笔记后仍按各自目标恢复。",
            idempotency_key=key,
            db_path=db_path,
        )

    read_unit = study_thread_service.get_practice_pack(
        unit_thread["id"], db_path=db_path
    )
    read_other = study_thread_service.get_practice_pack(
        other_unit_thread["id"], db_path=db_path
    )
    read_objective = study_thread_service.get_practice_pack(
        objective_thread["id"], db_path=db_path
    )
    assert read_unit["status"] == "ready"
    assert read_unit["unitId"] == "unit-1"
    assert read_unit["pack"]["packId"] == unit_pack["packId"]
    assert read_other["status"] == "ready"
    assert read_other["unitId"] == "unit-2"
    assert read_other["pack"]["packId"] == other_unit_pack["packId"]
    assert unit_pack["packId"] != other_unit_pack["packId"]
    assert read_objective["status"] == "ready"
    assert read_objective["objectiveVersionId"] == version_id
    assert read_objective["pack"]["packId"] == objective_pack["packId"]


def test_generate_requires_a_source_unit_and_rejects_bad_composition(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    thread = _create_thread(db_path)
    with pytest.raises(study_thread_service.StudyThreadError) as excinfo:
        study_thread_service.generate_structured_practice_pack(
            thread["id"], db_path=db_path
        )
    assert excinfo.value.code == "INVALID_STUDY_THREAD_INPUT"
    assert excinfo.value.details["detail"] == "thread_has_no_source_unit"

    _seed_source(db_path)
    bound = _create_thread(
        db_path,
        key="thread-2",
        source={
            "documentId": "doc-1",
            "learningUnitId": "unit-1",
            "chunkId": "chunk-1",
            "contentRevisionId": "rev-1",
        },
    )

    def bad_pack(snapshot, *, focus_hint=None, retry_feedback=None, conversation_id=None):
        return {"hint": "", "items": [RAW_PACK["items"][0]]}  # only one item

    monkeypatch.setattr(study_thread_service, "_pack_model_generation", bad_pack)
    with pytest.raises(study_thread_service.StudyThreadError) as excinfo:
        study_thread_service.generate_structured_practice_pack(
            bound["id"], db_path=db_path
        )
    assert excinfo.value.code == "MODEL_GENERATION_FAILED"
    with _conn(db_path) as conn:
        assert (
            conn.execute("SELECT COUNT(*) FROM questions").fetchone()[0] == 0
        )
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM study_thread_receipts"
                " WHERE command = 'generate_structured_practice_pack'"
            ).fetchone()[0]
            == 0
        )


@pytest.mark.parametrize("verdict", ["overturned", "ambiguous"])
def test_pack_review_conflict_overrides_independent_progress(
    db_path: Path, monkeypatch: pytest.MonkeyPatch, verdict: str
) -> None:
    thread = _create_thread(db_path, source=_seed_source(db_path))
    pack = _generate(db_path, thread["id"], monkeypatch)["pack"]
    item = next(item for item in pack["items"] if item["kind"] == "true_false")
    answer = study_thread_service.submit_practice_pack_item(
        thread["id"],
        item["itemId"],
        db_path=db_path,
        idempotency_key="pack-review",
        selected_key="false",
        hint_used=False,
    )

    def summary() -> dict:
        listed = study_thread_service.list_threads(db_path=db_path)
        return listed["threads"][0]["recordSummary"]

    assert summary()["progress"][0]["category"] == "independent"
    answer_review_service.append_attempt_review(
        answer["attemptId"],
        verdict=verdict,
        reason="题目的时间范围不明确",
        idempotency_key="review-pack-answer",
        db_path=db_path,
    )
    reviewed = summary()
    assert reviewed["progress"] == []
    (pending,) = reviewed["toVerify"]
    assert pending["category"] == "unknown"
    assert pending["record"]["attemptId"] == answer["attemptId"]
    decision = "复核推翻了原判" if verdict == "overturned" else "复核发现判定有歧义"
    assert decision in pending["basis"]
    assert verdict not in pending["basis"]
    assert "correct" not in pending["basis"]
    assert item["itemId"] not in pending["basis"]
    assert any("原判不用于显示进展" in text for text in pending["limitations"])


def test_submit_judges_writes_weakness_and_schedules_review(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = _seed_source(db_path)
    thread = _create_thread(db_path, source=source)
    pack = _generate(db_path, thread["id"], monkeypatch)["pack"]
    items = {item["kind"]: item for item in pack["items"]}
    tf = items["true_false"]
    sc = items["single_choice"]

    # Correct, no hint: observation still lands, with no weakness/review.
    correct = study_thread_service.submit_practice_pack_item(
        thread["id"],
        tf["itemId"],
        db_path=db_path,
        idempotency_key="sub-correct",
        selected_key="false",
    )
    assert correct["result"] == "correct"
    assert correct["weaknessItemId"] is None
    assert correct["observationId"] is not None
    assert correct["review"] is None
    with _conn(db_path) as conn:
        correct_observation = conn.execute(
            "SELECT method, hint_used FROM learning_observations WHERE id = ?",
            (correct["observationId"],),
        ).fetchone()
    assert correct_observation is not None
    assert correct_observation["method"] == "practice_pack_submission"
    assert correct_observation["hint_used"] == 0

    # Retry replays the receipt instead of writing a second Attempt.
    replay = study_thread_service.submit_practice_pack_item(
        thread["id"],
        tf["itemId"],
        db_path=db_path,
        idempotency_key="sub-correct",
        selected_key="false",
    )
    assert replay["status"] == "already_applied"
    assert replay["itemId"] == tf["itemId"]

    # Wrong answer: weakness + observation + FSRS again, all committed.
    wrong = study_thread_service.submit_practice_pack_item(
        thread["id"],
        sc["itemId"],
        db_path=db_path,
        idempotency_key="sub-wrong",
        selected_key="B",
    )
    assert wrong["result"] == "wrong"
    assert wrong["weaknessItemId"] is not None
    assert wrong["observationId"] is not None
    assert wrong["review"]["scheduled"] is True
    # #577: the pack answer files under the unit's review card, the same id the
    # release queue and the standard answer path use.
    assert wrong["review"]["cardId"] == "release:unit-1"
    assert wrong["cardId"] == "release:unit-1"
    card = fsrs_card_service.get_card("release:unit-1", db_path=db_path)
    assert card is not None
    assert card["state"] == "review"
    assert card["due_at"] is not None
    # A wrong answer is Again in the FSRS history, not just any scheduled review.
    assert _ratings(db_path, "release:unit-1") == [1]
    with _conn(db_path) as conn:
        weakness = conn.execute(
            "SELECT review_status FROM weakness_items WHERE id = ?",
            (wrong["weaknessItemId"],),
        ).fetchone()
    assert weakness is not None and weakness["review_status"] == "pending"

    # Hint used on a correct answer is hint-dependency evidence + review. One unit
    # holds one card, so this leg needs a target of its own.
    hint_source = _seed_unit(db_path, "unit-2")
    hint_thread = _create_thread(db_path, key="thread-hint", source=hint_source)
    hint_pack = _generate(db_path, hint_thread["id"], monkeypatch)["pack"]
    hint_tf = next(item for item in hint_pack["items"] if item["kind"] == "true_false")
    hinted = study_thread_service.submit_practice_pack_item(
        hint_thread["id"],
        hint_tf["itemId"],
        db_path=db_path,
        idempotency_key="sub-hint",
        selected_key="false",
        hint_used=True,
    )
    assert hinted["result"] == "correct"
    assert hinted["hintUsed"] is True
    assert hinted["weaknessItemId"] is not None
    assert hinted["review"]["scheduled"] is True
    # #393: a hint is an answer condition, not a failure. The same fact on the
    # standard answer path is Hard, so the pack path must store Hard too.
    assert _ratings(db_path, "release:unit-2") == [2]
    assert hinted["weaknessEvidence"] == "hint_dependency"
    with _conn(db_path) as conn:
        observation = conn.execute(
            "SELECT hint_used FROM learning_observations WHERE id = ?",
            (hinted["observationId"],),
        ).fetchone()
    assert observation is not None and observation["hint_used"] == 1

    # A same-key retry replays the receipt and must not rate the card twice.
    replay_hinted = study_thread_service.submit_practice_pack_item(
        hint_thread["id"],
        hint_tf["itemId"],
        db_path=db_path,
        idempotency_key="sub-hint",
        selected_key="false",
        hint_used=True,
    )
    assert replay_hinted["status"] == "already_applied"
    assert _ratings(db_path, "release:unit-2") == [2]


def test_both_practice_paths_score_one_submission_the_same_way(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#393: one rating rule, whichever practice path takes the submission.

    Every leg starts from the same state: a fresh, never-reviewed card under the
    same FSRS-7 parameters. The pack path rates a wrong answer (Again) and a
    hinted correct answer (Hard); an independent correct answer is rated only by
    the standard answer path, which must land on the same rule (Good).
    """
    source = _seed_source(db_path)

    def pack_item(thread_key: str, unit_id: str) -> tuple[dict, dict, str]:
        unit_source = _seed_unit(db_path, unit_id)
        thread = _create_thread(db_path, key=thread_key, source=unit_source)
        pack = _generate(db_path, thread["id"], monkeypatch)["pack"]
        return thread, next(
            item for item in pack["items"] if item["kind"] == "true_false"
        ), f"release:{unit_id}"

    wrong_thread, wrong_item, wrong_card = pack_item("thread-control-wrong", "unit-2")
    wrong = study_thread_service.submit_practice_pack_item(
        wrong_thread["id"],
        wrong_item["itemId"],
        db_path=db_path,
        idempotency_key="control-wrong",
        selected_key="true",
    )
    assert wrong["result"] == "wrong"
    assert _ratings(db_path, wrong_card) == [1]  # Again
    with _conn(db_path) as conn:
        wrong_observation = conn.execute(
            "SELECT hint_used FROM learning_observations WHERE id = ?",
            (wrong["observationId"],),
        ).fetchone()
    assert wrong_observation is not None and wrong_observation["hint_used"] == 0

    hint_thread, hint_item, hint_card = pack_item("thread-control-hint", "unit-3")
    hinted = study_thread_service.submit_practice_pack_item(
        hint_thread["id"],
        hint_item["itemId"],
        db_path=db_path,
        idempotency_key="control-hint",
        selected_key="false",
        hint_used=True,
    )
    assert hinted["result"] == "correct"
    assert hinted["hintUsed"] is True
    assert _ratings(db_path, hint_card) == [2]  # Hard, not Again
    with _conn(db_path) as conn:
        hint_observation = conn.execute(
            "SELECT hint_used FROM learning_observations WHERE id = ?",
            (hinted["observationId"],),
        ).fetchone()
    assert hint_observation is not None and hint_observation["hint_used"] == 1

    with _conn(db_path) as conn:
        insert_question(
            conn,
            id="std-q-independent",
            learning_unit_id=source["learningUnitId"],
            type="judgment",
            stem="命题：两个变量是先后关系。请只输入“正确”或“错误”。",
            answer="正确",
            explanation="",
            source_refs_json="[]",
            difficulty=None,
            created_at="2026-01-01T00:00:00+00:00",
        )
        conn.commit()
    independent = answer_service.submit_answer(
        "std-q-independent", "正确", db_path=db_path
    )
    assert independent is not None and independent.result == "correct"
    standard_card = fsrs_card_service.get_card("release:unit-1", db_path=db_path)
    assert standard_card is not None and standard_card["state"] == "review"
    assert _ratings(db_path, "release:unit-1") == [3]  # Good


def test_get_practice_pack_returns_committed_item_submissions(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    thread, pack = _seed_thread_with_pack(db_path, monkeypatch)
    tf = next(item for item in pack["items"] if item["kind"] == "true_false")
    submitted = study_thread_service.submit_practice_pack_item(
        thread["id"],
        tf["itemId"],
        db_path=db_path,
        idempotency_key="sub-read-back",
        selected_key="false",
    )

    fetched = study_thread_service.get_practice_pack(thread["id"], db_path=db_path)

    assert fetched["submissions"] == {tf["itemId"]: submitted}
    with _conn(db_path) as conn:
        attempt = conn.execute("SELECT id FROM answer_attempts").fetchone()
    assert attempt is not None and submitted["attemptId"] == attempt[0]


def test_new_key_cannot_submit_an_active_pack_item_twice(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    thread, pack = _seed_thread_with_pack(db_path, monkeypatch)
    tf = next(item for item in pack["items"] if item["kind"] == "true_false")
    first = study_thread_service.submit_practice_pack_item(
        thread["id"],
        tf["itemId"],
        db_path=db_path,
        idempotency_key="sub-once",
        selected_key="false",
    )

    with pytest.raises(study_thread_service.StudyThreadError) as excinfo:
        study_thread_service.submit_practice_pack_item(
            thread["id"],
            tf["itemId"],
            db_path=db_path,
            idempotency_key="sub-twice-new-key",
            selected_key="true",
        )
    assert excinfo.value.code == "PRACTICE_PACK_ITEM_ALREADY_SUBMITTED"
    assert excinfo.value.status == 409
    with _conn(db_path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM answer_attempts").fetchone()[0] == 1
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM study_thread_receipts"
                " WHERE command = 'submit_practice_pack_item'"
            ).fetchone()[0]
            == 1
        )

    replay = study_thread_service.submit_practice_pack_item(
        thread["id"],
        tf["itemId"],
        db_path=db_path,
        idempotency_key="sub-once",
        selected_key="false",
    )
    assert replay["status"] == "already_applied"
    assert replay["itemId"] == first["itemId"]
    with _conn(db_path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM answer_attempts").fetchone()[0] == 1


def test_submit_rolls_back_when_fsrs_fails_and_retry_lands_once(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = _seed_source(db_path)
    thread = _create_thread(db_path, source=source)
    pack = _generate(db_path, thread["id"], monkeypatch)["pack"]
    sc = next(item for item in pack["items"] if item["kind"] == "single_choice")

    original_rate = fsrs_card_service.record_rating_in_connection

    def boom(conn, card_id, rating, *, now=None, desired_retention=0.9, attempt_id=None):
        raise RuntimeError("fsrs write failed")

    monkeypatch.setattr(fsrs_card_service, "record_rating_in_connection", boom)
    with pytest.raises(RuntimeError):
        study_thread_service.submit_practice_pack_item(
            thread["id"],
            sc["itemId"],
            db_path=db_path,
            idempotency_key="sub-fail",
            selected_key="B",
        )

    # Nothing leaked: the whole BEGIN IMMEDIATE rolled back.
    with _conn(db_path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM answer_attempts").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM weakness_items").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM learning_observations").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM fsrs_cards").fetchone()[0] == 0
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM study_thread_receipts WHERE command = 'submit_practice_pack_item'"
            ).fetchone()[0]
            == 0
        )

    # After the failure clears, one submission lands exactly one Attempt/rating.
    monkeypatch.setattr(
        fsrs_card_service,
        "record_rating_in_connection",
        original_rate,
    )
    ok = study_thread_service.submit_practice_pack_item(
        thread["id"],
        sc["itemId"],
        db_path=db_path,
        idempotency_key="sub-ok",
        selected_key="B",
    )
    assert ok["result"] == "wrong"
    with _conn(db_path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM answer_attempts").fetchone()[0] == 1
        assert (
            conn.execute("SELECT COUNT(*) FROM fsrs_review_history").fetchone()[0] == 1
        )

    # The exact retry replays without a second rating.
    replay = study_thread_service.submit_practice_pack_item(
        thread["id"],
        sc["itemId"],
        db_path=db_path,
        idempotency_key="sub-ok",
        selected_key="B",
    )
    assert replay["status"] == "already_applied"
    with _conn(db_path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM answer_attempts").fetchone()[0] == 1
        assert (
            conn.execute("SELECT COUNT(*) FROM fsrs_review_history").fetchone()[0] == 1
        )


def test_due_review_projection_covers_canonical_cards_and_next_due(
    db_path: Path,
) -> None:
    source = _seed_source(db_path)
    thread = _create_thread(db_path, source=source)
    _seed_fsrs_card(
        db_path,
        card_id="canonical-due",
        unit_id="unit-1",
        state="review",
        due_at="2020-01-01T00:00:00+00:00",
        last_review_at="2019-12-01T00:00:00+00:00",
    )
    _seed_fsrs_card(
        db_path,
        card_id="pack-card-future-q",
        unit_id="unit-1",
        state="review",
        due_at="2999-01-01T00:00:00+00:00",
        last_review_at="2026-01-01T00:00:00+00:00",
    )

    proj = study_thread_service.list_due_reviews_for_document(
        "doc-1", db_path=db_path, now="2026-06-01T00:00:00+00:00"
    )
    assert proj["unit-1"]["dueReviewCount"] == 1
    assert proj["unit-1"]["dueItems"][0]["cardId"] == "canonical-due"
    assert proj["unit-1"]["dueItems"][0]["questionId"] is None
    assert proj["unit-1"]["nextDueAt"] == "2999-01-01T00:00:00+00:00"

    listed = study_thread_service.list_threads(db_path=db_path)
    summary = listed["threads"][0]
    assert summary["dueReviewCount"] == 1
    assert summary["dueItems"][0]["cardId"] == "canonical-due"
    assert summary["nextDueAt"] == "2999-01-01T00:00:00+00:00"

    bundle = study_thread_service.get_thread_bundle(thread["id"], db_path=db_path)
    assert bundle["dueReviewCount"] == 1
    assert bundle["nextDueAt"] == "2999-01-01T00:00:00+00:00"


def test_pack_submit_rejects_unknown_option_and_unknown_item(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = _seed_source(db_path)
    thread = _create_thread(db_path, source=source)
    pack = _generate(db_path, thread["id"], monkeypatch)["pack"]
    tf = next(item for item in pack["items"] if item["kind"] == "true_false")

    with pytest.raises(study_thread_service.StudyThreadError) as excinfo:
        study_thread_service.submit_practice_pack_item(
            thread["id"],
            tf["itemId"],
            db_path=db_path,
            idempotency_key="sub-bad-key",
            selected_key="A",
        )
    assert excinfo.value.code == "INVALID_RESPONSE"

    with pytest.raises(study_thread_service.StudyThreadError) as excinfo:
        study_thread_service.submit_practice_pack_item(
            thread["id"],
            "no-such-item",
            db_path=db_path,
            idempotency_key="sub-bad-item",
            selected_key="true",
        )
    assert excinfo.value.code == "RESOURCE_NOT_FOUND"


def test_practice_pack_api_wire_contract(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from app.api.study_threads import router

    path = tmp_path / "index" / "zhifan.sqlite3"
    monkeypatch.setattr(database, "get_default_database_path", lambda: path)
    database.init_database(path)
    _seed_source(path)

    app = FastAPI()
    app.include_router(router, prefix="/api")
    api = TestClient(app)

    created = api.post(
        "/api/study-threads",
        json={
            "idempotencyKey": "create-1",
            "problemStatement": "讲清图 3 的因果链",
            "sourceRef": {
                "documentId": "doc-1",
                "learningUnitId": "unit-1",
                "chunkId": "chunk-1",
            },
        },
    )
    assert created.status_code == 201, created.text
    thread_id = created.json()["bundle"]["thread"]["id"]

    _fake_pack_generator(monkeypatch)
    generated = api.post(f"/api/study-threads/{thread_id}/practice-pack", json={})
    assert generated.status_code == 200, generated.text
    pack = generated.json()["pack"]
    assert len(pack["items"]) == 2

    tf = next(item for item in pack["items"] if item["kind"] == "true_false")
    submitted = api.post(
        f"/api/study-threads/{thread_id}/practice-pack/items/{tf['itemId']}/submit",
        json={"idempotencyKey": "submit-api-1", "selectedKey": "false"},
    )
    assert submitted.status_code == 200, submitted.text
    body = submitted.json()
    assert body["result"] == "correct"
    assert body["correctKey"] == "false"
    assert body["weaknessItemId"] is None
    assert body["review"] is None

    fetched = api.get(f"/api/study-threads/{thread_id}/practice-pack")
    assert fetched.status_code == 200
    assert fetched.json()["status"] == "ready"
    assert fetched.json()["pack"]["packId"] == pack["packId"]
    assert fetched.json()["submissions"] == {tf["itemId"]: body}

    duplicate = api.post(
        f"/api/study-threads/{thread_id}/practice-pack/items/{tf['itemId']}/submit",
        json={"idempotencyKey": "submit-api-duplicate", "selectedKey": "true"},
    )
    assert duplicate.status_code == 409
    assert duplicate.json()["detail"]["code"] == "PRACTICE_PACK_ITEM_ALREADY_SUBMITTED"

    retry = api.post(
        f"/api/study-threads/{thread_id}/practice-pack/items/{tf['itemId']}/submit",
        json={"idempotencyKey": "submit-api-1", "selectedKey": "false"},
    )
    assert retry.status_code == 200
    assert retry.json()["status"] == "already_applied"


# ---------------------------------------------------------------------------
# BA-3 follow-up: explicit ``regenerate=true`` + retry idempotency
# ---------------------------------------------------------------------------


def _pack_item_ids(pack: dict) -> set[str]:
    """Every id a pack item claims: item and Question row (#577: no card id)."""
    ids: set[str] = set()
    for item in pack["items"]:
        ids.update({item["itemId"], item["questionId"]})
    return ids


def _seed_thread_with_pack(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[dict, dict]:
    source = _seed_source(db_path)
    thread = _create_thread(db_path, source=source)
    calls: list = []
    _fake_pack_generator(monkeypatch, counter=calls)
    pack = study_thread_service.generate_structured_practice_pack(
        thread["id"], db_path=db_path
    )["pack"]
    return thread, pack


def test_plain_post_replays_active_pack_with_client_identity(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    thread, pack = _seed_thread_with_pack(db_path, monkeypatch)
    calls: list = []
    _fake_pack_generator(monkeypatch, counter=calls)

    replay = study_thread_service.generate_structured_practice_pack(
        thread["id"], db_path=db_path
    )
    assert replay["status"] == "already_applied"
    assert replay["threadId"] == thread["id"]
    assert replay["unitId"] == "unit-1"
    assert replay["pack"]["packId"] == pack["packId"]
    assert calls == []  # ordinary POST cache hit: zero model calls


def test_regenerate_appends_new_active_version_and_replays_by_key(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    thread, old_pack = _seed_thread_with_pack(db_path, monkeypatch)
    calls: list = []
    _fake_pack_generator(monkeypatch, counter=calls)

    new = study_thread_service.generate_structured_practice_pack(
        thread["id"],
        db_path=db_path,
        regenerate=True,
        idempotency_key="regen-1",
    )
    assert new["status"] == "applied"
    assert new["threadId"] == thread["id"]
    assert new["unitId"] == "unit-1"
    assert new["pack"]["packId"] != old_pack["packId"]
    assert len(calls) == 1

    # The exact retry replays the committed version: no model, no new questions.
    replay = study_thread_service.generate_structured_practice_pack(
        thread["id"],
        db_path=db_path,
        regenerate=True,
        idempotency_key="regen-1",
    )
    assert replay["status"] == "already_applied"
    assert replay["pack"]["packId"] == new["pack"]["packId"]
    assert len(calls) == 1
    with _conn(db_path) as conn:
        assert (
            conn.execute("SELECT COUNT(*) FROM questions").fetchone()[0] == 4
        )
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM study_thread_receipts"
                " WHERE idempotency_key = 'regen-1'"
            ).fetchone()[0]
            == 1
        )

    # GET and a plain POST both read the same new active version.
    got = study_thread_service.get_practice_pack(thread["id"], db_path=db_path)
    assert got["status"] == "ready"
    assert got["pack"]["packId"] == new["pack"]["packId"]
    plain = study_thread_service.generate_structured_practice_pack(
        thread["id"], db_path=db_path
    )
    assert plain["status"] == "already_applied"
    assert plain["pack"]["packId"] == new["pack"]["packId"]
    assert len(calls) == 1

    # Restart-style read-back: re-running init does not change the active pack.
    database.init_database(db_path)
    after_restart = study_thread_service.get_practice_pack(
        thread["id"], db_path=db_path
    )
    assert after_restart["pack"]["packId"] == new["pack"]["packId"]

    # Same key, different payload is a conflict instead of a silent second pack.
    with pytest.raises(study_thread_service.StudyThreadError) as excinfo:
        study_thread_service.generate_structured_practice_pack(
            thread["id"],
            db_path=db_path,
            regenerate=True,
            idempotency_key="regen-1",
            focus_hint="换成计算题",
        )
    assert excinfo.value.code == "IDEMPOTENCY_CONFLICT"
    assert excinfo.value.status == 409
    assert len(calls) == 1


def test_regenerate_failure_keeps_previous_pack_and_retry_lands_once(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    thread, old_pack = _seed_thread_with_pack(db_path, monkeypatch)
    old_items = {item["kind"]: item for item in old_pack["items"]}

    def boom(snapshot, *, focus_hint=None, retry_feedback=None, conversation_id=None):
        raise study_thread_service.StudyThreadError(
            "MODEL_GENERATION_FAILED", "模型出题失败，请稍后再试。", 503
        )

    monkeypatch.setattr(study_thread_service, "_pack_model_generation", boom)
    with pytest.raises(study_thread_service.StudyThreadError) as excinfo:
        study_thread_service.generate_structured_practice_pack(
            thread["id"],
            db_path=db_path,
            regenerate=True,
            idempotency_key="regen-fail",
        )
    assert excinfo.value.code == "MODEL_GENERATION_FAILED"

    # The old pack is still the single active version, and nothing was written.
    got = study_thread_service.get_practice_pack(thread["id"], db_path=db_path)
    assert got["pack"]["packId"] == old_pack["packId"]
    with _conn(db_path) as conn:
        assert (
            conn.execute("SELECT COUNT(*) FROM questions").fetchone()[0] == 2
        )
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM study_thread_receipts"
                " WHERE idempotency_key = 'regen-fail'"
            ).fetchone()[0]
            == 0
        )

    calls: list = []
    _fake_pack_generator(monkeypatch, counter=calls)
    retried = study_thread_service.generate_structured_practice_pack(
        thread["id"],
        db_path=db_path,
        regenerate=True,
        idempotency_key="regen-fail",
    )
    assert retried["status"] == "applied"
    assert retried["pack"]["packId"] != old_pack["packId"]
    assert len(calls) == 1
    with _conn(db_path) as conn:
        assert (
            conn.execute("SELECT COUNT(*) FROM questions").fetchone()[0] == 4
        )
    # The old pack's rows still exist; submission now reads the new version.
    with pytest.raises(study_thread_service.StudyThreadError) as excinfo:
        study_thread_service.submit_practice_pack_item(
            thread["id"],
            old_items["true_false"]["itemId"],
            db_path=db_path,
            idempotency_key="sub-old-item",
            selected_key="false",
        )
    assert excinfo.value.code == "RESOURCE_NOT_FOUND"


def test_regenerate_preserves_old_attempt_and_fsrs_rows(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    thread, old_pack = _seed_thread_with_pack(db_path, monkeypatch)
    old_sc = next(
        item for item in old_pack["items"] if item["kind"] == "single_choice"
    )
    first = study_thread_service.submit_practice_pack_item(
        thread["id"],
        old_sc["itemId"],
        db_path=db_path,
        idempotency_key="sub-old",
        selected_key="B",
    )
    assert first["result"] == "wrong"

    new_pack = study_thread_service.generate_structured_practice_pack(
        thread["id"],
        db_path=db_path,
        regenerate=True,
        idempotency_key="regen-after-answer",
    )["pack"]
    new_sc = next(
        item for item in new_pack["items"] if item["kind"] == "single_choice"
    )
    submitted = study_thread_service.submit_practice_pack_item(
        thread["id"],
        new_sc["itemId"],
        db_path=db_path,
        idempotency_key="sub-new",
        selected_key="B",
    )
    assert submitted["result"] == "wrong"

    with _conn(db_path) as conn:
        # Old Attempt/weakness/rating survive regeneration; each item commits once.
        assert (
            conn.execute("SELECT COUNT(*) FROM answer_attempts").fetchone()[0] == 2
        )
        assert (
            conn.execute("SELECT COUNT(*) FROM weakness_items").fetchone()[0] == 2
        )
        # #577: both answers file under the one card of the unit, and the second
        # lands in the first one's three-minute window, so the plan advanced once.
        assert (
            conn.execute("SELECT COUNT(*) FROM fsrs_review_history").fetchone()[0]
            == 1
        )
        assert (
            conn.execute("SELECT COUNT(*) FROM fsrs_cards").fetchone()[0] == 1
        )
        assert (
            conn.execute("SELECT COUNT(*) FROM questions").fetchone()[0] == 4
        )


def test_two_regenerate_keys_produce_two_versions_without_pk_collision(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Same chapter + same ``focusHint``, different keys → two usable versions.

    Regression: the version id used to be derived from the key-less
    ``request_fingerprint``, so the second ``regenerate=true`` re-used the first
    version's Question ids and its insert hit the live primary key.
    """
    thread, old_pack = _seed_thread_with_pack(db_path, monkeypatch)
    old_sc = next(
        item for item in old_pack["items"] if item["kind"] == "single_choice"
    )
    first_answer = study_thread_service.submit_practice_pack_item(
        thread["id"],
        old_sc["itemId"],
        db_path=db_path,
        idempotency_key="sub-before-regen",
        selected_key="B",
    )
    assert first_answer["result"] == "wrong"

    calls: list = []
    _fake_pack_generator(monkeypatch, counter=calls)

    version_a = study_thread_service.generate_structured_practice_pack(
        thread["id"],
        db_path=db_path,
        regenerate=True,
        idempotency_key="regen-key-a",
        focus_hint="只看图 3 的因果链",
    )
    version_b = study_thread_service.generate_structured_practice_pack(
        thread["id"],
        db_path=db_path,
        regenerate=True,
        idempotency_key="regen-key-b",
        focus_hint="只看图 3 的因果链",
    )
    assert version_a["status"] == "applied"
    assert version_b["status"] == "applied"
    assert len(calls) == 2  # two distinct keys are two real generations

    packs = [old_pack, version_a["pack"], version_b["pack"]]
    assert len({pack["packId"] for pack in packs}) == 3
    id_sets = [_pack_item_ids(pack) for pack in packs]
    for left in range(len(id_sets)):
        for right in range(left + 1, len(id_sets)):
            assert id_sets[left].isdisjoint(id_sets[right])

    # The newest version is usable: its own item judges and schedules a review.
    new_sc = next(
        item for item in version_b["pack"]["items"] if item["kind"] == "single_choice"
    )
    second_answer = study_thread_service.submit_practice_pack_item(
        thread["id"],
        new_sc["itemId"],
        db_path=db_path,
        idempotency_key="sub-after-two-regen",
        selected_key="B",
    )
    assert second_answer["result"] == "wrong"
    # The newest version's answer files under the unit's one card (#577).
    assert second_answer["review"]["cardId"] == "release:unit-1"

    with _conn(db_path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM questions").fetchone()[0] == 6
        # The pre-regeneration answer is retained, still bound to the old item.
        assert conn.execute("SELECT COUNT(*) FROM answer_attempts").fetchone()[0] == 2
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM answer_attempts WHERE question_id = ?",
                (old_sc["questionId"],),
            ).fetchone()[0]
            == 1
        )
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM questions WHERE id = ?", (old_sc["questionId"],)
            ).fetchone()[0]
            == 1
        )
        assert (
            conn.execute("SELECT COUNT(*) FROM weakness_items").fetchone()[0] == 2
        )
        # #577: one card per unit; both wrong answers are inside one three-minute
        # window, so the plan advanced once and the second attempt is history-free.
        assert (
            conn.execute("SELECT COUNT(*) FROM fsrs_cards").fetchone()[0] == 1
        )
        assert (
            conn.execute("SELECT COUNT(*) FROM fsrs_review_history").fetchone()[0]
            == 1
        )

    # Each key's receipt is still a valid replay, including the superseded one.
    replay_a = study_thread_service.generate_structured_practice_pack(
        thread["id"],
        db_path=db_path,
        regenerate=True,
        idempotency_key="regen-key-a",
        focus_hint="只看图 3 的因果链",
    )
    assert replay_a["status"] == "already_applied"
    assert replay_a["pack"]["packId"] == version_a["pack"]["packId"]
    replay_b = study_thread_service.generate_structured_practice_pack(
        thread["id"],
        db_path=db_path,
        regenerate=True,
        idempotency_key="regen-key-b",
        focus_hint="只看图 3 的因果链",
    )
    assert replay_b["status"] == "already_applied"
    assert replay_b["pack"]["packId"] == version_b["pack"]["packId"]
    assert len(calls) == 2

    # GET and a plain POST read the newest version; no extra writes happened.
    got = study_thread_service.get_practice_pack(thread["id"], db_path=db_path)
    assert got["pack"]["packId"] == version_b["pack"]["packId"]
    plain = study_thread_service.generate_structured_practice_pack(
        thread["id"], db_path=db_path
    )
    assert plain["status"] == "already_applied"
    assert plain["pack"]["packId"] == version_b["pack"]["packId"]
    with _conn(db_path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM questions").fetchone()[0] == 6


def test_cache_hit_never_reads_the_model_inputs(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A hit resolves identity first; only a real miss opens text + note."""
    source = _seed_source(db_path)
    thread = _create_thread(db_path, source=source)
    calls: list = []
    _fake_pack_generator(monkeypatch, counter=calls)
    pack = study_thread_service.generate_structured_practice_pack(
        thread["id"], db_path=db_path
    )["pack"]
    assert len(calls) == 1

    reads: list[str] = []
    original_inputs = study_thread_service._pack_inputs

    def counting_inputs(conn, row):
        reads.append(str(row["id"]))
        return original_inputs(conn, row)

    monkeypatch.setattr(study_thread_service, "_pack_inputs", counting_inputs)

    plain = study_thread_service.generate_structured_practice_pack(
        thread["id"], db_path=db_path
    )
    assert plain["status"] == "already_applied"
    assert plain["pack"]["packId"] == pack["packId"]
    assert reads == []
    assert len(calls) == 1

    regenerated = study_thread_service.generate_structured_practice_pack(
        thread["id"], db_path=db_path, regenerate=True, idempotency_key="regen-cache"
    )
    assert regenerated["status"] == "applied"
    assert len(reads) == 1  # a real miss does read the inputs
    replay = study_thread_service.generate_structured_practice_pack(
        thread["id"], db_path=db_path, regenerate=True, idempotency_key="regen-cache"
    )
    assert replay["status"] == "already_applied"
    assert replay["pack"]["packId"] == regenerated["pack"]["packId"]
    assert len(reads) == 1
    assert len(calls) == 2

    # Hard proof: with the input reader rigged to explode, every hit still works.
    def explode(*args, **kwargs):
        raise AssertionError("a cache hit must not read the model inputs")

    monkeypatch.setattr(study_thread_service, "_pack_inputs", explode)
    hit = study_thread_service.generate_structured_practice_pack(
        thread["id"], db_path=db_path
    )
    assert hit["status"] == "already_applied"
    assert hit["pack"]["packId"] == regenerated["pack"]["packId"]
    replayed = study_thread_service.generate_structured_practice_pack(
        thread["id"], db_path=db_path, regenerate=True, idempotency_key="regen-cache"
    )
    assert replayed["status"] == "already_applied"
    assert replayed["pack"]["packId"] == regenerated["pack"]["packId"]
    got = study_thread_service.get_practice_pack(thread["id"], db_path=db_path)
    assert got["status"] == "ready"
    assert got["pack"]["packId"] == regenerated["pack"]["packId"]
    assert len(calls) == 2


def test_regenerate_requires_an_idempotency_key(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    thread, _ = _seed_thread_with_pack(db_path, monkeypatch)

    for key in (None, "", "   "):
        with pytest.raises(study_thread_service.StudyThreadError) as excinfo:
            study_thread_service.generate_structured_practice_pack(
                thread["id"],
                db_path=db_path,
                regenerate=True,
                idempotency_key=key,
            )
        assert excinfo.value.code == "INVALID_IDEMPOTENCY_KEY"
    with _conn(db_path) as conn:
        assert (
            conn.execute("SELECT COUNT(*) FROM questions").fetchone()[0] == 2
        )


def test_practice_pack_api_regenerate_wire_contract(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from app.api.study_threads import router

    path = tmp_path / "index" / "zhifan.sqlite3"
    monkeypatch.setattr(database, "get_default_database_path", lambda: path)
    database.init_database(path)
    _seed_source(path)

    app = FastAPI()
    app.include_router(router, prefix="/api")
    api = TestClient(app)

    created = api.post(
        "/api/study-threads",
        json={
            "idempotencyKey": "create-regen",
            "problemStatement": "讲清图 3 的因果链",
            "sourceRef": {
                "documentId": "doc-1",
                "learningUnitId": "unit-1",
                "chunkId": "chunk-1",
            },
        },
    )
    assert created.status_code == 201, created.text
    thread_id = created.json()["bundle"]["thread"]["id"]

    calls: list = []
    _fake_pack_generator(monkeypatch, counter=calls)
    generated = api.post(f"/api/study-threads/{thread_id}/practice-pack", json={})
    assert generated.status_code == 200, generated.text
    seed_body = generated.json()
    assert seed_body["status"] == "applied"
    assert seed_body["threadId"] == thread_id
    assert seed_body["unitId"] == "unit-1"
    old_pack_id = seed_body["pack"]["packId"]

    # Legacy plain POST after a generation is a zero-model cache hit.
    cached = api.post(f"/api/study-threads/{thread_id}/practice-pack", json={})
    assert cached.status_code == 200
    assert cached.json()["status"] == "already_applied"
    assert cached.json()["pack"]["packId"] == old_pack_id
    assert len(calls) == 1

    regenerated = api.post(
        f"/api/study-threads/{thread_id}/practice-pack",
        json={"regenerate": True, "idempotencyKey": "regen-api-1"},
    )
    assert regenerated.status_code == 200, regenerated.text
    new_body = regenerated.json()
    assert new_body["status"] == "applied"
    assert new_body["threadId"] == thread_id
    assert new_body["unitId"] == "unit-1"
    assert new_body["pack"]["packId"] != old_pack_id

    replayed = api.post(
        f"/api/study-threads/{thread_id}/practice-pack",
        json={"regenerate": True, "idempotencyKey": "regen-api-1"},
    )
    assert replayed.status_code == 200
    assert replayed.json()["status"] == "already_applied"
    assert replayed.json()["pack"]["packId"] == new_body["pack"]["packId"]
    assert len(calls) == 2

    fetched = api.get(f"/api/study-threads/{thread_id}/practice-pack")
    assert fetched.status_code == 200
    assert fetched.json()["pack"]["packId"] == new_body["pack"]["packId"]

    # Restart read-back through a fresh app instance.
    restarted = FastAPI()
    restarted.include_router(router, prefix="/api")
    restarted_api = TestClient(restarted)
    assert (
        restarted_api.get(f"/api/study-threads/{thread_id}/practice-pack")
        .json()["pack"]["packId"]
        == new_body["pack"]["packId"]
    )

    missing_key = api.post(
        f"/api/study-threads/{thread_id}/practice-pack",
        json={"regenerate": True},
    )
    assert missing_key.status_code == 422
    assert missing_key.json()["detail"]["code"] == "INVALID_IDEMPOTENCY_KEY"


def _insert_pack_receipt(
    db_path: Path,
    *,
    key: str,
    thread_id: str,
    fingerprint: str,
    pack: dict,
    unit_id: str | None = None,
    revision: str | None = None,
    created_at: str = "2026-01-01T00:00:00+00:00",
) -> None:
    """Append a receipt directly, as another version of the cache would have."""
    if len(fingerprint) != 64:
        fingerprint = study_thread_service._fingerprint({"noise": fingerprint})
    result: dict = {"pack": pack}
    if unit_id is not None:
        result.update(
            {"threadId": thread_id, "unitId": unit_id, "contentRevisionId": revision}
        )
    with _conn(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        insert_receipt(
            conn,
            idempotency_key=key,
            thread_id=thread_id,
            command=study_thread_service.PACK_COMMAND,
            request_fingerprint=fingerprint,
            result_json=json.dumps(result, ensure_ascii=False, sort_keys=True),
            created_at=created_at,
        )
        conn.commit()


def _fake_pack(pack_id: str, *, thread_id: str, unit_id: str = "unit-1") -> dict:
    return {
        "packId": pack_id,
        "threadId": thread_id,
        "unitId": unit_id,
        "hint": None,
        "items": [],
    }


def _add_second_unit(db_path: Path) -> None:
    with _conn(db_path) as conn:
        conn.execute(
            """
            INSERT INTO learning_units
              (id, document_id, title, summary, key_points_json, difficulties_json,
               source_refs_json, content_revision_id, status, created_at, updated_at)
            VALUES ('unit-2','doc-1','图 4','摘要','[]','[]',
                    '[{"chunkId":"chunk-2"}]','rev-1','active',
                    '2026-01-01T00:00:00+00:00','2026-01-01T00:00:00+00:00')
            """
        )
        conn.execute(
            """
            INSERT INTO chunks
              (id, document_id, page_start, page_end, section, content,
               token_count, created_at)
            VALUES ('chunk-2','doc-1',2,2,'图 4','图 4 展示另一条因果链',10,
                    '2026-01-01T00:00:00+00:00')
            """
        )
        conn.commit()


def test_active_pack_filters_scope_before_limit_and_orders_by_insert(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = _seed_source(db_path)
    thread = _create_thread(db_path, source=source)
    calls: list = []
    _fake_pack_generator(monkeypatch, counter=calls)
    old_pack = study_thread_service.generate_structured_practice_pack(
        thread["id"], db_path=db_path
    )["pack"]
    assert len(calls) == 1

    # Another chapter's real pack, then a rebind back to the first chapter.
    _add_second_unit(db_path)
    revision = study_thread_service.get_thread_bundle(
        thread["id"], db_path=db_path
    )["thread"]["revision"]
    study_thread_service.update_thread(
        thread["id"],
        db_path=db_path,
        idempotency_key="bind-unit-2",
        expected_thread_revision=revision,
        source={
            "documentId": "doc-1",
            "learningUnitId": "unit-2",
            "chunkId": "chunk-2",
            "contentRevisionId": "rev-1",
        },
    )
    other_pack = study_thread_service.generate_structured_practice_pack(
        thread["id"], db_path=db_path
    )["pack"]
    assert other_pack["unitId"] == "unit-2"
    revision = study_thread_service.get_thread_bundle(
        thread["id"], db_path=db_path
    )["thread"]["revision"]
    study_thread_service.update_thread(
        thread["id"],
        db_path=db_path,
        idempotency_key="bind-unit-1-again",
        expected_thread_revision=revision,
        source=source,
    )

    # More than any fixed window of receipts for the other chapter, all newer
    # by insert order: the first chapter's pack must still be found.
    for index in range(80):
        _insert_pack_receipt(
            db_path,
            key=f"noise-{index}",
            thread_id=thread["id"],
            fingerprint=f"noise-fingerprint-{index}",
            pack=_fake_pack(f"noise-pack-{index}", thread_id=thread["id"], unit_id="unit-2"),
            unit_id="unit-2",
            revision="rev-1",
            created_at="2999-01-01T00:00:00+00:00",
        )

    got = study_thread_service.get_practice_pack(thread["id"], db_path=db_path)
    assert got["status"] == "ready"
    assert got["unitId"] == "unit-1"
    assert got["pack"]["packId"] == old_pack["packId"]

    # Insertion order, not wall-clock time: the later row wins even though its
    # created_at is earlier (a local clock rollback would otherwise reorder them).
    _insert_pack_receipt(
        db_path,
        key="clock-future",
        thread_id=thread["id"],
        fingerprint="clock-future",
        pack=_fake_pack("clock-future-pack", thread_id=thread["id"]),
        unit_id="unit-1",
        revision="rev-1",
        created_at="2999-01-01T00:00:00+00:00",
    )
    _insert_pack_receipt(
        db_path,
        key="clock-past",
        thread_id=thread["id"],
        fingerprint="clock-past",
        pack=_fake_pack("clock-past-pack", thread_id=thread["id"]),
        unit_id="unit-1",
        revision="rev-1",
        created_at="2000-01-01T00:00:00+00:00",
    )
    got = study_thread_service.get_practice_pack(thread["id"], db_path=db_path)
    assert got["pack"]["packId"] == "clock-past-pack"

    # A plain POST reads the same active version and spends no model call.
    assert len(calls) == 2
    plain = study_thread_service.generate_structured_practice_pack(
        thread["id"], db_path=db_path
    )
    assert plain["status"] == "already_applied"
    assert plain["pack"]["packId"] == "clock-past-pack"
    assert len(calls) == 2


PRE_UPGRADE_THREAD_ID = "thread-upgrade-cache-1"
PRE_UPGRADE_CONTENT_FINGERPRINT = (
    "fe56240588e69d62a5e25679b0799fe7a883db384f291149ada1520539045bd5"
)
PRE_UPGRADE_REGENERATE_FINGERPRINT = (
    "cc02ed4ca4421048a7031c4612814ff442cea8dad0ebc45f84c311a1fe03e177"
)


def test_a_receipt_committed_before_718_still_replays_at_its_own_identity(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Both pre-upgrade spellings replay, and neither spends a model call.

    The two fingerprints above are literals of the pre-#718 payload (sha256 over
    the JSON that carries no ``objectiveVersionId`` key, with the pre-#718
    operation names) — deliberately *not* values recomputed by the function under
    test, because an expectation the code computes for itself agrees with any
    payload change and proves nothing. Upgrading must not orphan a committed
    receipt, so a Unit pack's identity has to stay exactly the bytes #718 replaced.

    The ``regenerate=true`` leg is the sharper one: a fingerprint that moved by
    even one key denies the client its committed answer with 409
    ``IDEMPOTENCY_CONFLICT``. The other leg is the oldest spelling (only ``pack``),
    resolved at its own content key + fingerprint, which a moved identity would
    silently turn into a second pack and a second model call.
    """
    source = _seed_source(db_path)
    thread = _create_thread(
        db_path,
        key="upgrade-1",
        thread_id=PRE_UPGRADE_THREAD_ID,
        source=source,
    )
    _insert_pack_receipt(
        db_path,
        key=f"practice-pack:{thread['id']}:{PRE_UPGRADE_CONTENT_FINGERPRINT[:24]}",
        thread_id=thread["id"],
        fingerprint=PRE_UPGRADE_CONTENT_FINGERPRINT,
        pack=_fake_pack("pack-upgrade-legacy", thread_id=thread["id"]),
    )
    _insert_pack_receipt(
        db_path,
        key="client-upgrade-regenerate",
        thread_id=thread["id"],
        fingerprint=PRE_UPGRADE_REGENERATE_FINGERPRINT,
        pack=_fake_pack("pack-upgrade-regenerated", thread_id=thread["id"]),
    )

    calls: list = []
    _fake_pack_generator(monkeypatch, counter=calls)

    replayed = study_thread_service.generate_structured_practice_pack(
        thread["id"],
        db_path=db_path,
        regenerate=True,
        idempotency_key="client-upgrade-regenerate",
        focus_hint="图 3 的因果",
    )
    assert replayed["status"] == "already_applied"
    assert replayed["pack"]["packId"] == "pack-upgrade-regenerated"

    plain = study_thread_service.generate_structured_practice_pack(
        thread["id"], db_path=db_path
    )
    assert plain["status"] == "already_applied"
    assert plain["pack"]["packId"] == "pack-upgrade-legacy"

    assert calls == []


def test_legacy_pack_receipt_resolves_only_at_its_own_content_key(
    db_path: Path,
) -> None:
    source = _seed_source(db_path)
    thread = _create_thread(db_path, source=source)
    fingerprint = study_thread_service._pack_content_fingerprint(
        thread_id=thread["id"], unit_id="unit-1", content_revision_id="rev-1"
    )
    legacy_key = study_thread_service._pack_receipt_key(thread["id"], fingerprint)
    legacy_pack = _fake_pack("legacy-pack", thread_id=thread["id"])
    _insert_pack_receipt(
        db_path,
        key=legacy_key,
        thread_id=thread["id"],
        fingerprint=fingerprint,
        pack=legacy_pack,
    )

    # Newer receipts for another chapter must not hide the legacy one either.
    for index in range(80):
        _insert_pack_receipt(
            db_path,
            key=f"legacy-noise-{index}",
            thread_id=thread["id"],
            fingerprint=f"legacy-noise-{index}",
            pack=_fake_pack(f"legacy-noise-pack-{index}", thread_id=thread["id"], unit_id="unit-2"),
            unit_id="unit-2",
            revision="rev-1",
        )

    got = study_thread_service.get_practice_pack(thread["id"], db_path=db_path)
    assert got["status"] == "ready"
    assert got["pack"]["packId"] == "legacy-pack"

    # A later current-scope receipt supersedes it, still by insertion order.
    _insert_pack_receipt(
        db_path,
        key="current-scope-new",
        thread_id=thread["id"],
        fingerprint="current-scope-new",
        pack=_fake_pack("current-scope-new-pack", thread_id=thread["id"]),
        unit_id="unit-1",
        revision="rev-1",
    )
    got = study_thread_service.get_practice_pack(thread["id"], db_path=db_path)
    assert got["pack"]["packId"] == "current-scope-new-pack"


# ---------------------------------------------------------------------------
# #449: one reclaimable rejection. The #438 soak measured 20 of 116 real
# generations (17%) rejected by the pack's own prompt rule -- the reply parsed,
# but a stem carried choice wording ("请选择/下列/选项/哪一项"). The service
# called the model once and handed the user a 503 to pay a second call for.
# ---------------------------------------------------------------------------

#: A pack whose stems break the self-contained-prompt rule, everything else valid.
VIOLATING_PACK = json.loads(json.dumps(RAW_PACK))
VIOLATING_PACK["items"][1]["prompt"] = "请选择图 3 展示的因果方向？"


def _rule_violation_attempts(counter: list):
    """A generator that answers with ``VIOLATING_PACK`` then ``RAW_PACK``."""

    def generate(snapshot, *, focus_hint=None, retry_feedback=None, conversation_id=None):
        counter.append({"snapshot": snapshot, "retryFeedback": retry_feedback})
        reply = VIOLATING_PACK if len(counter) == 1 else RAW_PACK
        return json.loads(json.dumps(reply))

    return generate


def test_rule_violation_regenerates_once_with_the_rule_as_feedback(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#449: the first rejected reply costs a retry, not the user's request."""
    source = _seed_source(db_path)
    thread = _create_thread(db_path, source=source)
    calls: list = []
    monkeypatch.setattr(
        study_thread_service, "_pack_model_generation", _rule_violation_attempts(calls)
    )

    result = study_thread_service.generate_structured_practice_pack(
        thread["id"], db_path=db_path
    )

    assert result["status"] == "applied"
    # Two model calls: the rejected one and the regenerated one.
    assert len(calls) == 2
    assert calls[0]["retryFeedback"] is None
    feedback = calls[1]["retryFeedback"]
    assert isinstance(feedback, str) and feedback.strip()
    # The violated rule text travels back to the model verbatim, together with
    # the offending formulation the first reply used.
    assert "题面必须自包含" in feedback
    assert "请选择" in feedback
    # The committed pack is the compliant second reply, with the second call's
    # snapshot unchanged (the feedback rides beside the context, not inside it).
    assert calls[1]["snapshot"] == calls[0]["snapshot"]
    assert result["pack"]["items"][1]["prompt"] == RAW_PACK["items"][1]["prompt"]
    with _conn(db_path) as conn:
        assert (
            conn.execute("SELECT COUNT(*) FROM questions").fetchone()[0] == 2
        )
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM study_thread_receipts"
                " WHERE command = 'generate_structured_practice_pack'"
            ).fetchone()[0]
            == 1
        )


def test_two_rule_violations_fail_with_their_own_reason(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#449: "twice non-compliant" is its own answer, not a provider failure."""
    source = _seed_source(db_path)
    thread = _create_thread(db_path, source=source)
    attempts: list = []

    def always_violating(snapshot, *, focus_hint=None, retry_feedback=None, conversation_id=None):
        attempts.append(retry_feedback)
        return json.loads(json.dumps(VIOLATING_PACK))

    monkeypatch.setattr(
        study_thread_service, "_pack_model_generation", always_violating
    )
    with pytest.raises(study_thread_service.StudyThreadError) as excinfo:
        study_thread_service.generate_structured_practice_pack(
            thread["id"], db_path=db_path
        )

    error = excinfo.value
    assert error.code == "MODEL_GENERATION_FAILED"
    assert error.status == 503
    # The retry cap is one: two calls, the second one carrying feedback.
    assert len(attempts) == 2
    assert attempts[0] is None
    assert "题面必须自包含" in attempts[1]
    # The reason distinguishes "generated twice and still non-compliant" from
    # the provider-failure sentence the user would otherwise see.
    assert error.details["reason"] == "pack_rule_violation"
    assert error.details["attempts"] == 2
    message = str(error)
    assert "两次" in message
    assert message != "模型出题失败，请稍后再试。"
    with _conn(db_path) as conn:
        assert (
            conn.execute("SELECT COUNT(*) FROM questions").fetchone()[0] == 0
        )
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM study_thread_receipts"
                " WHERE command = 'generate_structured_practice_pack'"
            ).fetchone()[0]
            == 0
        )


# ---------------------------------------------------------------------------
# #577: the pack answers under the release projection's one card identity
# ---------------------------------------------------------------------------


def test_pack_answer_card_is_the_today_queue_card(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Acceptance 1: pack answer, ``GET /review/today`` and ``POST .../answer`` agree.

    Before #577 the pack wrote ``pack-card-<pack>-q-<n>`` while the queue and the
    answer guard worked the unit's ``release:<unit>`` card, so the card a learner
    was handed and the card the answer filed under could differ.
    """
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from app.api.questions import router as questions_router
    from app.api.release import router as release_router
    from app.api.study_threads import router as threads_router

    path = tmp_path / "index" / "zhifan.sqlite3"
    monkeypatch.setattr(database, "get_default_database_path", lambda: path)
    database.init_database(path)
    source = _seed_source(path)

    app = FastAPI()
    app.include_router(threads_router, prefix="/api")
    app.include_router(questions_router, prefix="/api")
    app.include_router(release_router, prefix="/api")
    api = TestClient(app)

    created = api.post(
        "/api/study-threads",
        json={
            "idempotencyKey": "create-577",
            "problemStatement": "讲清图 3 的因果链",
            "sourceRef": source,
        },
    )
    assert created.status_code == 201, created.text
    thread_id = created.json()["bundle"]["thread"]["id"]

    _fake_pack_generator(monkeypatch)
    generated = api.post(f"/api/study-threads/{thread_id}/practice-pack", json={})
    assert generated.status_code == 200, generated.text
    pack = generated.json()["pack"]
    assert all("cardId" not in item for item in pack["items"])
    sc = next(item for item in pack["items"] if item["kind"] == "single_choice")

    submitted = api.post(
        f"/api/study-threads/{thread_id}/practice-pack/items/{sc['itemId']}/submit",
        json={"idempotencyKey": "submit-577", "selectedKey": "B"},
    )
    assert submitted.status_code == 200, submitted.text
    receipt = submitted.json()
    assert receipt["result"] == "wrong"
    assert receipt["cardId"] == "release:unit-1"
    assert receipt["review"]["cardId"] == "release:unit-1"

    # The queue hands out that same card — not a second card of the same unit.
    # An Again rating on a fresh card falls due a few seconds after the review,
    # so wait for the card to actually be due instead of faking the clock.
    time.sleep(4)
    today = api.get("/api/review/today").json()
    queued = {item["card_id"]: item for item in today["items"]}
    assert "release:unit-1" in queued
    assert not [card_id for card_id in queued if card_id.startswith("pack-card")]

    answered = api.post(
        f"/api/questions/{sc['questionId']}/answer",
        json={
            "answer": receipt["correctLabel"],
            "reviewCardId": "release:unit-1",
            "expectedReviewDueAt": queued["release:unit-1"]["due_at"],
            "idempotencyKey": "answer-577",
        },
    )
    assert answered.status_code == 200, answered.text
    assert answered.json()["result"] == "correct"
    with _conn(path) as conn:
        assert [
            row["id"] for row in conn.execute("SELECT id FROM fsrs_cards ORDER BY id")
        ] == ["release:unit-1"]
