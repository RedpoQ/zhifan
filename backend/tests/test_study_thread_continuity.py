"""Study thread continuity: shelve, return, wrap up, replay and reopen."""
from __future__ import annotations

from contextlib import closing
from pathlib import Path

import pytest

from app.services import study_thread_continuity, study_thread_service
from app.storage import database


@pytest.fixture()
def db_path(tmp_path: Path) -> Path:
    path = tmp_path / "index" / "zhifan.sqlite3"
    database.init_database(path)
    return path


def _conn(db_path: Path):
    return closing(database.get_connection(db_path))


def _create(db_path: Path, **overrides) -> dict:
    payload = {
        "problem_statement": "准备实验报告汇报",
        "idempotency_key": "create-1",
    }
    payload.update(overrides)
    return study_thread_service.create_thread(db_path=db_path, **payload)


def _table_count(db_path: Path, table: str) -> int:
    with _conn(db_path) as conn:
        return int(conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])


def _counts(db_path: Path, tables: tuple[str, ...]) -> dict[str, int]:
    return {table: _table_count(db_path, table) for table in tables}


def _set_mainline(
    db_path: Path,
    thread: dict,
    *,
    expected_revision: int,
    key: str,
    summary: str | None = None,
    next_action: str | None = None,
) -> dict:
    kwargs: dict = {}
    if summary is not None:
        kwargs["checkpoint_summary"] = summary
    if next_action is not None:
        kwargs["next_action"] = next_action
    return study_thread_service.update_thread(
        thread["id"],
        db_path=db_path,
        idempotency_key=key,
        expected_thread_revision=expected_revision,
        **kwargs,
    )


def test_shelving_a_question_preserves_mainline_and_creates_no_goal(
    db_path: Path,
) -> None:
    created = _create(db_path)["bundle"]
    thread = created["thread"]
    _set_mainline(
        db_path,
        thread,
        expected_revision=1,
        key="mainline-1",
        summary="讲稿已到图 3",
        next_action="拿图 3 再讲一次",
    )
    tables = ("goals", "objective_versions", "study_threads")
    before = _counts(db_path, tables)

    shelved = study_thread_continuity.shelve_question(
        thread["id"],
        db_path=db_path,
        idempotency_key="shelve-1",
        expected_thread_revision=2,
        question="CDN 为什么还要先查缓存？",
    )

    checkpoint = shelved["checkpoint"]
    assert shelved["status"] == "applied"
    assert checkpoint["entryKind"] == "open_question"
    assert checkpoint["learnerQuote"] == "CDN 为什么还要先查缓存？"
    assert checkpoint["checkpointSummary"] == "讲稿已到图 3"
    assert checkpoint["nextAction"] == "拿图 3 再讲一次"
    assert shelved["thread"]["checkpointSummary"] == "讲稿已到图 3"
    assert shelved["thread"]["nextAction"] == "拿图 3 再讲一次"
    assert shelved["thread"]["revision"] == 3
    assert shelved["continuityState"] == {
        "mainline": {
            "checkpointSummary": "讲稿已到图 3",
            "nextAction": "拿图 3 再讲一次",
        },
        "activeQuestion": {
            "checkpointId": checkpoint["id"],
            "question": "CDN 为什么还要先查缓存？",
            "mainlineCheckpointSummary": "讲稿已到图 3",
            "mainlineNextAction": "拿图 3 再讲一次",
            "sequence": 1,
            "createdAt": checkpoint["createdAt"],
        },
    }

    bundle = study_thread_service.get_thread_bundle(thread["id"], db_path=db_path)
    assert bundle["thread"]["checkpointSummary"] == "讲稿已到图 3"
    assert bundle["thread"]["nextAction"] == "拿图 3 再讲一次"
    assert bundle["continuityState"] == shelved["continuityState"]

    after = _counts(db_path, tables)
    assert after["goals"] == before["goals"] == 0
    assert after["objective_versions"] == before["objective_versions"] == 0

    checkpoint_rows = _table_count(db_path, "study_thread_checkpoints")
    receipt_rows = _table_count(db_path, "study_thread_receipts")
    replay = study_thread_continuity.shelve_question(
        thread["id"],
        db_path=db_path,
        idempotency_key="shelve-1",
        expected_thread_revision=2,
        question="CDN 为什么还要先查缓存？",
    )
    assert replay["status"] == "already_applied"
    assert replay["checkpoint"]["id"] == checkpoint["id"]
    assert _table_count(db_path, "study_thread_checkpoints") == checkpoint_rows
    assert _table_count(db_path, "study_thread_receipts") == receipt_rows
    assert _table_count(db_path, "study_threads") == before["study_threads"]


def test_shelving_refuses_a_stale_revision_without_writing(
    db_path: Path,
) -> None:
    thread = _create(db_path)["bundle"]["thread"]
    before = _counts(
        db_path,
        ("study_threads", "study_thread_checkpoints", "study_thread_receipts"),
    )

    with pytest.raises(study_thread_service.StudyThreadError) as excinfo:
        study_thread_continuity.shelve_question(
            thread["id"],
            db_path=db_path,
            idempotency_key="shelve-stale",
            expected_thread_revision=99,
            question="一个疑问",
        )

    assert excinfo.value.code == "REVISION_CONFLICT"
    assert excinfo.value.status == 409
    assert _counts(
        db_path,
        ("study_threads", "study_thread_checkpoints", "study_thread_receipts"),
    ) == before


def test_return_requires_an_explicit_next_action_and_clears_the_question(
    db_path: Path,
) -> None:
    thread = _create(db_path)["bundle"]["thread"]
    _set_mainline(
        db_path,
        thread,
        expected_revision=1,
        key="mainline-1",
        summary="停在图 3 因果链",
    )
    study_thread_continuity.shelve_question(
        thread["id"],
        db_path=db_path,
        idempotency_key="shelve-1",
        expected_thread_revision=2,
        question="先不讲 CDN",
    )
    before = _counts(
        db_path,
        ("study_threads", "study_thread_checkpoints", "study_thread_receipts"),
    )

    with pytest.raises(study_thread_service.StudyThreadError) as excinfo:
        study_thread_continuity.return_to_mainline(
            thread["id"],
            db_path=db_path,
            idempotency_key="return-missing",
            expected_thread_revision=3,
        )
    assert excinfo.value.code == "NEXT_ACTION_REQUIRED"
    assert excinfo.value.status == 422
    assert _counts(
        db_path,
        ("study_threads", "study_thread_checkpoints", "study_thread_receipts"),
    ) == before

    returned = study_thread_continuity.return_to_mainline(
        thread["id"],
        db_path=db_path,
        idempotency_key="return-1",
        expected_thread_revision=3,
        next_action="回到图 3 再讲一次",
    )
    checkpoint = returned["checkpoint"]
    assert returned["status"] == "applied"
    assert checkpoint["entryKind"] == "next_action"
    assert checkpoint["learnerQuote"] is None
    assert checkpoint["checkpointSummary"] == "停在图 3 因果链"
    assert checkpoint["nextAction"] == "回到图 3 再讲一次"
    assert returned["thread"]["nextAction"] == "回到图 3 再讲一次"
    assert returned["thread"]["checkpointSummary"] == "停在图 3 因果链"
    assert returned["thread"]["revision"] == 4
    assert returned["continuityState"]["activeQuestion"] is None
    assert returned["continuityState"]["mainline"] == {
        "checkpointSummary": "停在图 3 因果链",
        "nextAction": "回到图 3 再讲一次",
    }

    bundle = study_thread_service.get_thread_bundle(thread["id"], db_path=db_path)
    assert bundle["continuityState"]["activeQuestion"] is None
    assert bundle["thread"]["nextAction"] == "回到图 3 再讲一次"
    assert [item["entryKind"] for item in bundle["checkpoints"]] == [
        "next_action",
        "open_question",
    ]

    checkpoint_rows = _table_count(db_path, "study_thread_checkpoints")
    receipt_rows = _table_count(db_path, "study_thread_receipts")
    replay = study_thread_continuity.return_to_mainline(
        thread["id"],
        db_path=db_path,
        idempotency_key="return-1",
        expected_thread_revision=3,
        next_action="回到图 3 再讲一次",
    )
    assert replay["status"] == "already_applied"
    assert replay["checkpoint"]["id"] == checkpoint["id"]
    assert _table_count(db_path, "study_thread_checkpoints") == checkpoint_rows
    assert _table_count(db_path, "study_thread_receipts") == receipt_rows

    with pytest.raises(study_thread_service.StudyThreadError) as excinfo:
        study_thread_continuity.return_to_mainline(
            thread["id"],
            db_path=db_path,
            idempotency_key="return-again",
            expected_thread_revision=4,
            next_action="再回一次",
        )
    assert excinfo.value.code == "NO_ACTIVE_QUESTION"
    assert excinfo.value.status == 409
    assert _table_count(db_path, "study_thread_checkpoints") == checkpoint_rows
    assert _table_count(db_path, "study_thread_receipts") == receipt_rows


def test_return_keeps_the_existing_mainline_next_action_when_omitted(
    db_path: Path,
) -> None:
    thread = _create(db_path)["bundle"]["thread"]
    _set_mainline(
        db_path,
        thread,
        expected_revision=1,
        key="mainline-1",
        summary="讲稿已到因果链",
        next_action="拿图 3 再讲一次",
    )
    study_thread_continuity.shelve_question(
        thread["id"],
        db_path=db_path,
        idempotency_key="shelve-1",
        expected_thread_revision=2,
        question="顺带问问 CDN",
    )

    returned = study_thread_continuity.return_to_mainline(
        thread["id"],
        db_path=db_path,
        idempotency_key="return-1",
        expected_thread_revision=3,
    )

    assert returned["checkpoint"]["nextAction"] == "拿图 3 再讲一次"
    assert returned["thread"]["nextAction"] == "拿图 3 再讲一次"
    assert returned["thread"]["checkpointSummary"] == "讲稿已到因果链"
    assert returned["continuityState"]["activeQuestion"] is None


def test_a_later_checkpoint_does_not_hide_the_shelved_question(
    db_path: Path,
) -> None:
    thread = _create(db_path)["bundle"]["thread"]
    _set_mainline(
        db_path,
        thread,
        expected_revision=1,
        key="mainline-1",
        summary="主线断点",
        next_action="主线下一步",
    )
    shelved = study_thread_continuity.shelve_question(
        thread["id"],
        db_path=db_path,
        idempotency_key="shelve-1",
        expected_thread_revision=2,
        question="岔开的疑问",
    )

    continued = study_thread_service.append_checkpoint(
        thread["id"],
        db_path=db_path,
        idempotency_key="continue-1",
        expected_thread_revision=3,
        entry_kind="learning_record",
        learner_quote="继续讲图 3",
    )
    assert continued["status"] == "applied"

    bundle = study_thread_service.get_thread_bundle(thread["id"], db_path=db_path)
    assert bundle["continuityState"]["activeQuestion"] == (
        shelved["continuityState"]["activeQuestion"]
    )

    returned = study_thread_continuity.return_to_mainline(
        thread["id"],
        db_path=db_path,
        idempotency_key="return-1",
        expected_thread_revision=4,
        next_action="回到图 3",
    )
    assert returned["status"] == "applied"
    assert returned["continuityState"]["activeQuestion"] is None


def test_wrap_up_keeps_the_shelved_question_reachable(db_path: Path) -> None:
    thread = _create(db_path)["bundle"]["thread"]
    _set_mainline(
        db_path,
        thread,
        expected_revision=1,
        key="mainline-1",
        summary="主线断点",
        next_action="主线下一步",
    )
    shelved = study_thread_continuity.shelve_question(
        thread["id"],
        db_path=db_path,
        idempotency_key="shelve-1",
        expected_thread_revision=2,
        question="岔开的疑问",
    )

    wrapped = study_thread_continuity.wrap_up_thread(
        thread["id"],
        db_path=db_path,
        idempotency_key="wrap-1",
        expected_thread_revision=3,
        next_action="明天继续",
    )
    assert wrapped["continuityState"]["activeQuestion"] == (
        shelved["continuityState"]["activeQuestion"]
    )

    bundle = study_thread_service.get_thread_bundle(thread["id"], db_path=db_path)
    assert bundle["continuityState"]["activeQuestion"] == (
        shelved["continuityState"]["activeQuestion"]
    )

    returned = study_thread_continuity.return_to_mainline(
        thread["id"],
        db_path=db_path,
        idempotency_key="return-1",
        expected_thread_revision=4,
        next_action="回到主线",
    )
    assert returned["status"] == "applied"
    assert returned["continuityState"]["activeQuestion"] is None


def test_shelving_refuses_a_second_question_until_the_first_returns(
    db_path: Path,
) -> None:
    thread = _create(db_path)["bundle"]["thread"]
    shelved = study_thread_continuity.shelve_question(
        thread["id"],
        db_path=db_path,
        idempotency_key="shelve-1",
        expected_thread_revision=1,
        question="第一个疑问",
    )
    after_first = _counts(
        db_path,
        ("study_threads", "study_thread_checkpoints", "study_thread_receipts"),
    )

    with pytest.raises(study_thread_service.StudyThreadError) as excinfo:
        study_thread_continuity.shelve_question(
            thread["id"],
            db_path=db_path,
            idempotency_key="shelve-2",
            expected_thread_revision=2,
            question="第二个疑问",
        )
    assert excinfo.value.code == "ACTIVE_QUESTION_EXISTS"
    assert excinfo.value.status == 409
    assert _counts(
        db_path,
        ("study_threads", "study_thread_checkpoints", "study_thread_receipts"),
    ) == after_first

    replay = study_thread_continuity.shelve_question(
        thread["id"],
        db_path=db_path,
        idempotency_key="shelve-1",
        expected_thread_revision=1,
        question="第一个疑问",
    )
    assert replay["status"] == "already_applied"
    assert replay["checkpoint"]["id"] == shelved["checkpoint"]["id"]
    assert _counts(
        db_path,
        ("study_threads", "study_thread_checkpoints", "study_thread_receipts"),
    ) == after_first

    returned = study_thread_continuity.return_to_mainline(
        thread["id"],
        db_path=db_path,
        idempotency_key="return-1",
        expected_thread_revision=2,
        next_action="回到主线",
    )
    second = study_thread_continuity.shelve_question(
        thread["id"],
        db_path=db_path,
        idempotency_key="shelve-3",
        expected_thread_revision=returned["thread"]["revision"],
        question="第二个疑问",
    )
    assert second["status"] == "applied"
    assert second["continuityState"]["activeQuestion"]["question"] == "第二个疑问"


def test_wrap_up_can_skip_summary_and_the_thread_still_continues(
    db_path: Path,
) -> None:
    thread = _create(db_path)["bundle"]["thread"]
    _set_mainline(
        db_path,
        thread,
        expected_revision=1,
        key="mainline-1",
        summary="旧断点",
        next_action="旧下一步",
    )

    wrapped = study_thread_continuity.wrap_up_thread(
        thread["id"],
        db_path=db_path,
        idempotency_key="wrap-1",
        expected_thread_revision=2,
        next_action="明天复述图 3",
    )

    checkpoint = wrapped["checkpoint"]
    assert wrapped["status"] == "applied"
    assert wrapped["summarySkipped"] is True
    assert wrapped["thread"]["checkpointSummary"] == "旧断点"
    assert wrapped["thread"]["nextAction"] == "明天复述图 3"
    assert wrapped["thread"]["revision"] == 3
    assert checkpoint["entryKind"] == "next_action"
    assert checkpoint["checkpointSummary"] is None
    assert checkpoint["nextAction"] == "明天复述图 3"
    assert wrapped["continuityState"]["activeQuestion"] is None

    checkpoint_rows = _table_count(db_path, "study_thread_checkpoints")
    receipt_rows = _table_count(db_path, "study_thread_receipts")
    replay = study_thread_continuity.wrap_up_thread(
        thread["id"],
        db_path=db_path,
        idempotency_key="wrap-1",
        expected_thread_revision=2,
        next_action="明天复述图 3",
    )
    assert replay["status"] == "already_applied"
    assert replay["checkpoint"]["id"] == checkpoint["id"]
    assert _table_count(db_path, "study_thread_checkpoints") == checkpoint_rows
    assert _table_count(db_path, "study_thread_receipts") == receipt_rows

    continued = study_thread_service.append_checkpoint(
        thread["id"],
        db_path=db_path,
        idempotency_key="continue-1",
        expected_thread_revision=3,
        entry_kind="learning_record",
        learner_quote="明天先讲图 3 的因果链",
        next_action="讲完图 3 再补数据来源",
    )
    assert continued["status"] == "applied"
    assert continued["thread"]["revision"] == 4
    assert continued["thread"]["checkpointSummary"] == "旧断点"
    assert continued["thread"]["nextAction"] == "讲完图 3 再补数据来源"

    bundle = study_thread_service.get_thread_bundle(thread["id"], db_path=db_path)
    assert [item["entryKind"] for item in bundle["checkpoints"]] == [
        "learning_record",
        "next_action",
    ]


@pytest.mark.parametrize("blank", ["", "   "])
def test_wrap_up_reads_a_blank_summary_as_skipped(
    db_path: Path, blank: str
) -> None:
    thread = _create(db_path)["bundle"]["thread"]
    _set_mainline(
        db_path,
        thread,
        expected_revision=1,
        key="mainline-1",
        summary="旧断点",
        next_action="旧下一步",
    )

    wrapped = study_thread_continuity.wrap_up_thread(
        thread["id"],
        db_path=db_path,
        idempotency_key="wrap-blank",
        expected_thread_revision=2,
        next_action="明天复述图 3",
        checkpoint_summary=blank,
    )

    assert wrapped["summarySkipped"] is True
    assert wrapped["checkpoint"]["checkpointSummary"] is None
    assert wrapped["thread"]["checkpointSummary"] == "旧断点"
    assert wrapped["thread"]["nextAction"] == "明天复述图 3"


def test_wrap_up_with_summary_records_it_and_requires_a_next_action(
    db_path: Path,
) -> None:
    thread = _create(db_path)["bundle"]["thread"]
    before = _counts(
        db_path,
        ("study_threads", "study_thread_checkpoints", "study_thread_receipts"),
    )

    with pytest.raises(study_thread_service.StudyThreadError) as excinfo:
        study_thread_continuity.wrap_up_thread(
            thread["id"],
            db_path=db_path,
            idempotency_key="wrap-empty",
            expected_thread_revision=1,
            next_action="   ",
        )
    assert excinfo.value.code == "INVALID_STUDY_THREAD_INPUT"
    assert _counts(
        db_path,
        ("study_threads", "study_thread_checkpoints", "study_thread_receipts"),
    ) == before

    wrapped = study_thread_continuity.wrap_up_thread(
        thread["id"],
        db_path=db_path,
        idempotency_key="wrap-2",
        expected_thread_revision=1,
        next_action="明天从图 3 开始",
        checkpoint_summary="今晚先把因果链讲顺",
    )

    assert wrapped["summarySkipped"] is False
    assert wrapped["thread"]["checkpointSummary"] == "今晚先把因果链讲顺"
    assert wrapped["thread"]["nextAction"] == "明天从图 3 开始"
    assert wrapped["checkpoint"]["checkpointSummary"] == "今晚先把因果链讲顺"
    assert wrapped["checkpoint"]["nextAction"] == "明天从图 3 开始"
    assert wrapped["thread"]["revision"] == 2


def test_continuity_flow_replays_without_duplicate_writes(db_path: Path) -> None:
    created = _create(db_path)["bundle"]["thread"]
    _set_mainline(
        db_path,
        created,
        expected_revision=1,
        key="mainline-1",
        summary="主线断点",
        next_action="主线下一步",
    )
    baseline = _counts(
        db_path,
        (
            "study_threads",
            "study_thread_checkpoints",
            "study_thread_receipts",
            "goals",
            "objective_versions",
        ),
    )

    shelved = study_thread_continuity.shelve_question(
        created["id"],
        db_path=db_path,
        idempotency_key="flow-shelve",
        expected_thread_revision=2,
        question="岔开疑问",
    )
    after_shelve = _counts(
        db_path,
        (
            "study_threads",
            "study_thread_checkpoints",
            "study_thread_receipts",
            "goals",
            "objective_versions",
        ),
    )
    assert after_shelve["study_thread_checkpoints"] == (
        baseline["study_thread_checkpoints"] + 1
    )
    assert after_shelve["study_thread_receipts"] == (
        baseline["study_thread_receipts"] + 1
    )

    study_thread_continuity.shelve_question(
        created["id"],
        db_path=db_path,
        idempotency_key="flow-shelve",
        expected_thread_revision=2,
        question="岔开疑问",
    )
    assert _counts(
        db_path,
        (
            "study_threads",
            "study_thread_checkpoints",
            "study_thread_receipts",
            "goals",
            "objective_versions",
        ),
    ) == after_shelve

    returned = study_thread_continuity.return_to_mainline(
        created["id"],
        db_path=db_path,
        idempotency_key="flow-return",
        expected_thread_revision=shelved["thread"]["revision"],
        next_action="回主线下一步",
    )
    after_return = _counts(
        db_path,
        (
            "study_threads",
            "study_thread_checkpoints",
            "study_thread_receipts",
            "goals",
            "objective_versions",
        ),
    )
    assert after_return["study_thread_checkpoints"] == (
        after_shelve["study_thread_checkpoints"] + 1
    )
    assert after_return["study_thread_receipts"] == (
        after_shelve["study_thread_receipts"] + 1
    )

    study_thread_continuity.return_to_mainline(
        created["id"],
        db_path=db_path,
        idempotency_key="flow-return",
        expected_thread_revision=shelved["thread"]["revision"],
        next_action="回主线下一步",
    )
    assert _counts(
        db_path,
        (
            "study_threads",
            "study_thread_checkpoints",
            "study_thread_receipts",
            "goals",
            "objective_versions",
        ),
    ) == after_return

    wrapped = study_thread_continuity.wrap_up_thread(
        created["id"],
        db_path=db_path,
        idempotency_key="flow-wrap",
        expected_thread_revision=returned["thread"]["revision"],
        next_action="收尾后的下一步",
    )
    after_wrap = _counts(
        db_path,
        (
            "study_threads",
            "study_thread_checkpoints",
            "study_thread_receipts",
            "goals",
            "objective_versions",
        ),
    )
    assert after_wrap["study_thread_checkpoints"] == (
        after_return["study_thread_checkpoints"] + 1
    )
    assert after_wrap["study_thread_receipts"] == (
        after_return["study_thread_receipts"] + 1
    )

    study_thread_continuity.wrap_up_thread(
        created["id"],
        db_path=db_path,
        idempotency_key="flow-wrap",
        expected_thread_revision=returned["thread"]["revision"],
        next_action="收尾后的下一步",
    )
    assert _counts(
        db_path,
        (
            "study_threads",
            "study_thread_checkpoints",
            "study_thread_receipts",
            "goals",
            "objective_versions",
        ),
    ) == after_wrap
    assert after_wrap["goals"] == baseline["goals"] == 0
    assert after_wrap["objective_versions"] == baseline["objective_versions"] == 0

    bundle = study_thread_service.get_thread_bundle(created["id"], db_path=db_path)
    assert bundle["thread"]["nextAction"] == "收尾后的下一步"
    assert bundle["continuityState"]["activeQuestion"] is None
    assert [item["entryKind"] for item in bundle["checkpoints"]] == [
        "next_action",
        "next_action",
        "open_question",
    ]
    assert wrapped["thread"]["revision"] == 5
