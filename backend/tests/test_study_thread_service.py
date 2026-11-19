"""Study-thread service: one transaction per command, receipts, owners, history.

These tests run against a real migrated SQLite file. They prove the parts the
handoff makes non-negotiable: thread + artifact note + conversation commit
together, idempotent retries replay instead of duplicating, stale thread/note
revisions are refused, a checkpoint and its note append are all-or-nothing, hint
use is read before the answer, and a free-text challenge is never scored.
"""
from __future__ import annotations

from contextlib import closing
from pathlib import Path

import pytest

from app.services import note_service, study_thread_service
from app.storage import database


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


def _create(db_path: Path, **overrides) -> dict:
    payload = {
        "problem_statement": "准备实验报告汇报",
        "idempotency_key": "create-1",
    }
    payload.update(overrides)
    return study_thread_service.create_thread(db_path=db_path, **payload)


def _add_hint(db_path: Path, session_id: str, prompt_id: str) -> None:
    with _conn(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        from app.services import review_session_service

        review_session_service.record_hint_in_tx(
            conn, session_id, body="先讲图 3 的因果链", prompt_id=prompt_id
        )
        conn.commit()


def test_create_binds_thread_note_and_conversation_in_one_command(db_path: Path) -> None:
    result = _create(db_path)

    assert result["status"] == "applied"
    bundle = result["bundle"]
    thread = bundle["thread"]
    assert thread["title"] is None
    assert thread["problemStatement"] == "准备实验报告汇报"
    assert thread["revision"] == 1
    assert thread["noteId"] is not None
    assert thread["conversationId"] is not None
    assert bundle["artifactNoteState"]["status"] == "ready"
    assert bundle["artifactNoteState"]["note"]["id"] == thread["noteId"]
    assert bundle["artifactNoteState"]["note"]["revision"] == 1
    assert bundle["sourceState"] == {"status": "none", "source": None, "detail": None}

    with _conn(db_path) as conn:
        assert conn.execute(
            "SELECT COUNT(*) FROM study_threads"
        ).fetchone()[0] == 1
        assert conn.execute(
            "SELECT COUNT(*) FROM notes WHERE id = ?", (thread["noteId"],)
        ).fetchone()[0] == 1
        assert conn.execute(
            "SELECT COUNT(*) FROM conversations WHERE id = ?",
            (thread["conversationId"],),
        ).fetchone()[0] == 1


def test_create_retry_replays_and_a_changed_payload_conflicts(db_path: Path) -> None:
    first = _create(db_path)
    replay = _create(db_path)

    assert first["status"] == "applied"
    assert replay["status"] == "already_applied"
    assert replay["bundle"]["thread"]["id"] == first["bundle"]["thread"]["id"]

    with pytest.raises(study_thread_service.StudyThreadError) as excinfo:
        _create(db_path, problem_statement="换一个课题")
    assert excinfo.value.code == "IDEMPOTENCY_CONFLICT"
    assert excinfo.value.status == 409

    with _conn(db_path) as conn:
        assert conn.execute(
            "SELECT COUNT(*) FROM study_threads"
        ).fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM notes").fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM conversations").fetchone()[0] == 1


def test_checkpoint_append_and_note_append_are_one_atomic_command(db_path: Path) -> None:
    bundle = _create(db_path)["bundle"]
    thread = bundle["thread"]
    note = bundle["artifactNoteState"]["note"]

    result = study_thread_service.append_checkpoint(
        thread["id"],
        db_path=db_path,
        idempotency_key="checkpoint-1",
        expected_thread_revision=1,
        entry_kind="learning_record",
        learner_quote="先讲图 3 的因果链，再补数据。",
        evidence_quote="图 3 展示因果链",
        checkpoint_summary="讲稿已到因果链",
        next_action="拿图 3 再讲一次",
        note={
            "confirmed": True,
            "expectedRevision": note["revision"],
            "appendMarkdown": "- 下次先讲图 3",
        },
    )

    assert result["status"] == "applied"
    assert result["checkpoint"]["entryKind"] == "learning_record"
    assert result["checkpoint"]["learnerQuote"].startswith("先讲图 3")
    assert result["checkpoint"]["noteRevision"] == 2
    assert result["thread"]["revision"] == 2
    assert result["thread"]["checkpointSummary"] == "讲稿已到因果链"
    assert result["thread"]["nextAction"] == "拿图 3 再讲一次"
    stored_note = note_service.get_note(note["id"], db_path=db_path)
    assert stored_note["revision"] == 2
    assert "先讲图 3 的因果链，再补数据。" not in stored_note["bodyMarkdown"]
    assert stored_note["bodyMarkdown"].endswith("- 下次先讲图 3")

    refreshed = study_thread_service.get_thread_bundle(thread["id"], db_path=db_path)
    assert refreshed["checkpoints"][0]["id"] == result["checkpoint"]["id"]
    assert refreshed["artifactNoteState"]["note"]["revision"] == 2


def test_checkpoint_note_conflict_leaves_no_checkpoint_behind(db_path: Path) -> None:
    bundle = _create(db_path)["bundle"]
    thread = bundle["thread"]
    stale_note_revision = bundle["artifactNoteState"]["note"]["revision"]

    with pytest.raises(study_thread_service.StudyThreadError) as excinfo:
        study_thread_service.append_checkpoint(
            thread["id"],
            db_path=db_path,
            idempotency_key="checkpoint-stale-note",
            expected_thread_revision=1,
            entry_kind="correction",
            learner_quote="订正因果表述",
            note={
                "confirmed": True,
                "expectedRevision": stale_note_revision + 1,
                "appendMarkdown": "不会被写入",
            },
        )
    assert excinfo.value.code == "REVISION_CONFLICT"
    assert excinfo.value.details["currentRevision"] == stale_note_revision

    refreshed = study_thread_service.get_thread_bundle(thread["id"], db_path=db_path)
    assert refreshed["checkpoints"] == []
    assert refreshed["thread"]["revision"] == 1


def test_stale_thread_revision_is_refused_with_the_current_version(db_path: Path) -> None:
    thread = _create(db_path)["bundle"]["thread"]
    study_thread_service.append_checkpoint(
        thread["id"],
        db_path=db_path,
        idempotency_key="checkpoint-1",
        expected_thread_revision=1,
        entry_kind="open_question",
        learner_quote="引言和方法的过渡还没想好",
    )

    with pytest.raises(study_thread_service.StudyThreadError) as excinfo:
        study_thread_service.append_checkpoint(
            thread["id"],
            db_path=db_path,
            idempotency_key="checkpoint-2",
            expected_thread_revision=1,
            entry_kind="open_question",
            learner_quote="第二个问题",
        )
    assert excinfo.value.code == "REVISION_CONFLICT"
    assert excinfo.value.details["currentRevision"] == 2


def test_manual_challenge_creates_review_prompt_and_is_not_scored(db_path: Path) -> None:
    thread = _create(db_path)["bundle"]["thread"]

    started = study_thread_service.start_challenge(
        thread["id"],
        db_path=db_path,
        idempotency_key="challenge-1",
        expected_thread_revision=1,
        mode="manual",
        prompt_body="用自己的话解释图 3 的因果链。",
    )

    challenge = started["challenge"]
    assert started["status"] == "applied"
    assert challenge["state"] == "active"
    assert challenge["promptBody"] == "用自己的话解释图 3 的因果链。"
    assert challenge["reviewSessionId"] is not None
    assert started["thread"]["revision"] == 2

    replay = study_thread_service.start_challenge(
        thread["id"],
        db_path=db_path,
        idempotency_key="challenge-1",
        expected_thread_revision=1,
        mode="manual",
        prompt_body="用自己的话解释图 3 的因果链。",
    )
    assert replay["status"] == "already_applied"
    assert replay["challenge"]["promptId"] == challenge["promptId"]

    # A second start while one challenge is open reuses it instead of opening two.
    reused = study_thread_service.start_challenge(
        thread["id"],
        db_path=db_path,
        idempotency_key="challenge-2",
        expected_thread_revision=2,
        mode="manual",
        prompt_body="另一道题",
    )
    assert reused["status"] == "reused"
    assert reused["challenge"]["promptId"] == challenge["promptId"]

    _add_hint(db_path, challenge["reviewSessionId"], challenge["promptId"])
    submitted = study_thread_service.submit_challenge(
        thread["id"],
        challenge["promptId"],
        db_path=db_path,
        idempotency_key="submit-1",
        answer_text="图 3 的结果来自两个变量，因此不能直接说其中一个导致另一个。",
    )

    submission = submitted["submission"]
    assert submission["hintUsed"] is True
    assert [hint["body"] for hint in submission["hints"]] == ["先讲图 3 的因果链"]
    assert submission["formalJudgement"] == {
        "result": "unknown",
        "source": "not_judged",
        "reason": "no_frozen_rubric",
        "capabilityStatus": "unverified",
    }
    assert submission["response"]["body"].startswith("图 3 的结果")
    assert submitted["checkpoint"]["entryKind"] == "challenge_result"
    assert submitted["checkpoint"]["responseId"] == submission["response"]["id"]
    assert submitted["checkpoint"]["promptId"] == challenge["promptId"]

    replay_submit = study_thread_service.submit_challenge(
        thread["id"],
        challenge["promptId"],
        db_path=db_path,
        idempotency_key="submit-1",
        answer_text="图 3 的结果来自两个变量，因此不能直接说其中一个导致另一个。",
    )
    assert replay_submit["status"] == "already_applied"
    assert replay_submit["submission"]["response"]["id"] == submission["response"]["id"]

    with pytest.raises(study_thread_service.StudyThreadError) as excinfo:
        study_thread_service.submit_challenge(
            thread["id"],
            challenge["promptId"],
            db_path=db_path,
            idempotency_key="submit-2",
            answer_text="换个说法再交一次",
        )
    assert excinfo.value.code == "CHALLENGE_ALREADY_SUBMITTED"

    refreshed = study_thread_service.get_thread_bundle(thread["id"], db_path=db_path)
    assert refreshed["activeChallenge"] is None
    assert refreshed["checkpoints"][0]["entryKind"] == "challenge_result"


def test_a_new_challenge_after_submit_uses_a_new_prompt(db_path: Path) -> None:
    thread = _create(db_path)["bundle"]["thread"]
    first = study_thread_service.start_challenge(
        thread["id"],
        db_path=db_path,
        idempotency_key="challenge-1",
        expected_thread_revision=1,
        mode="manual",
        prompt_body="第一题",
    )["challenge"]
    study_thread_service.submit_challenge(
        thread["id"],
        first["promptId"],
        db_path=db_path,
        idempotency_key="submit-1",
        answer_text="第一次回答",
    )

    second = study_thread_service.start_challenge(
        thread["id"],
        db_path=db_path,
        idempotency_key="challenge-2",
        expected_thread_revision=3,
        mode="manual",
        prompt_body="再练一次：只看图 3 重讲一遍。",
    )["challenge"]

    assert second["promptId"] != first["promptId"]
    assert second["reviewSessionId"] == first["reviewSessionId"]
    assert second["state"] == "active"


def test_source_snapshot_survives_a_document_revision_change(db_path: Path) -> None:
    source = _seed_source(db_path)
    bundle = _create(db_path, source=source)["bundle"]
    thread = bundle["thread"]
    assert bundle["sourceState"]["status"] == "ready"
    note = bundle["artifactNoteState"]["note"]

    with _conn(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute(
            "UPDATE documents SET current_content_revision_id = 'rev-2' WHERE id = 'doc-1'"
        )
        conn.commit()

    refreshed = study_thread_service.get_thread_bundle(thread["id"], db_path=db_path)
    assert refreshed["sourceState"]["status"] == "unlocatable"
    assert refreshed["sourceState"]["source"] == source
    assert refreshed["checkpoints"] == []
    assert refreshed["artifactNoteState"]["note"]["revision"] == note["revision"]


def test_checkpoint_records_the_source_version_at_write_time(db_path: Path) -> None:
    source = _seed_source(db_path)
    bundle = _create(db_path, source=source)["bundle"]
    thread = bundle["thread"]

    result = study_thread_service.append_checkpoint(
        thread["id"],
        db_path=db_path,
        idempotency_key="checkpoint-1",
        expected_thread_revision=1,
        entry_kind="learning_record",
        learner_quote="图 3 的两个变量需要分开说",
        evidence_quote="图 3 展示因果链",
    )

    assert result["checkpoint"]["source"] == source
    with _conn(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute(
            "UPDATE documents SET current_content_revision_id = 'rev-2' WHERE id = 'doc-1'"
        )
        conn.commit()

    # History keeps the frozen pointer even though today's document moved on.
    historical = study_thread_service.get_thread_bundle(thread["id"], db_path=db_path)
    assert historical["sourceState"]["status"] == "unlocatable"
    assert historical["checkpoints"][0]["source"] == source


def test_source_revision_is_frozen_when_the_caller_omits_it(db_path: Path) -> None:
    source = _seed_source(db_path)
    source.pop("contentRevisionId")

    bundle = _create(db_path, source=source)["bundle"]

    assert bundle["sourceState"]["status"] == "ready"
    assert bundle["sourceState"]["source"]["contentRevisionId"] == "rev-1"
    assert bundle["thread"]["sourceRef"]["contentRevisionId"] == "rev-1"


def test_a_chunk_outside_the_selected_unit_is_refused(db_path: Path) -> None:
    source = _seed_source(db_path)
    with _conn(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute(
            """
            INSERT INTO learning_units
              (id, document_id, title, summary, key_points_json, difficulties_json,
               source_refs_json, content_revision_id, status, created_at, updated_at)
            VALUES ('unit-2','doc-1','别的单元','摘要','[]','[]','[]','rev-1','active',
                    '2026-01-01T00:00:00+00:00','2026-01-01T00:00:00+00:00')
            """
        )
        conn.commit()

    with pytest.raises(study_thread_service.StudyThreadError) as excinfo:
        _create(
            db_path,
            source={**source, "learningUnitId": "unit-2"},
        )
    assert excinfo.value.code == "INVALID_SOURCE_REF"
    assert excinfo.value.details["detail"] == "chunk_not_in_learning_unit"


def test_model_feedback_is_deduped_by_response_id(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    thread = _create(db_path)["bundle"]["thread"]
    challenge = study_thread_service.start_challenge(
        thread["id"],
        db_path=db_path,
        idempotency_key="challenge-1",
        expected_thread_revision=1,
        mode="manual",
        prompt_body="解释图 3 的因果链。",
    )["challenge"]
    study_thread_service.submit_challenge(
        thread["id"],
        challenge["promptId"],
        db_path=db_path,
        idempotency_key="submit-1",
        answer_text="图 3 有两个变量。",
    )

    calls: list[dict] = []

    def fake_comment(**kwargs):
        calls.append(kwargs)
        return "因果链表述已改善，下次补数据来源。", "model-ref-1"

    monkeypatch.setattr(study_thread_service, "_model_comment", fake_comment)

    first = study_thread_service.record_challenge_feedback(
        thread["id"], challenge["promptId"], db_path=db_path
    )
    second = study_thread_service.record_challenge_feedback(
        thread["id"], challenge["promptId"], db_path=db_path
    )

    assert first["status"] == "applied"
    assert first["feedback"]["sourceType"] == "model_inference"
    assert first["feedback"]["modelRef"] == "model-ref-1"
    assert second["status"] == "already_applied"
    assert second["feedback"]["id"] == first["feedback"]["id"]
    assert len(calls) == 1
