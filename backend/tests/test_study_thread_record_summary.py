"""Task summaries over a study thread's saved records stay read-only and scoped.

Each bucket is asserted against the owner-written record it names: a correct
bound challenge with no hint is independent progress, one answered after a
recorded hint is assisted progress, a wrong attempt remains a help need, a
self-assessment conflict stays to-verify with a limitation, a learner's
checkpoint quote is self-reported and never promoted to verified progress, and
withdrawn records or threads are not counted as progress.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import study_threads as study_threads_api
from app.services import (
    model_access,
    review_session_service,
    study_thread_service,
    thread_record_summary,
)
from app.services.agent import memory_control
from app.services.study_thread_common import StudyThreadError
from app.storage import (
    database,
    init_database,
    insert_chunks,
    insert_document,
    insert_learning_unit,
)
from app.storage.repositories import insert_question
from app.storage.study_thread_repository import insert_receipt

DOCUMENT_ID = "doc-summary"
UNIT_ID = "unit-summary"
QUESTION_IDS = tuple(f"question-summary-{index}" for index in range(1, 6))


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _no_model(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse():  # pragma: no cover - a frozen standard must never call a model
        raise AssertionError("the record summary must never call a model")

    monkeypatch.setattr(model_access, "require_client", refuse)


@pytest.fixture()
def db_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "index" / "zhifan.sqlite3"
    init_database(path)
    timestamp = _now()
    with database.get_connection(path) as conn:
        insert_document(
            conn,
            id=DOCUMENT_ID,
            title="子网划分笔记",
            file_name="subnet.pdf",
            file_path="/tmp/subnet.pdf",
            page_count=1,
            status="ready",
            created_at=timestamp,
            updated_at=timestamp,
        )
        insert_chunks(
            conn,
            [
                {
                    "id": f"{DOCUMENT_ID}-chunk-0001",
                    "document_id": DOCUMENT_ID,
                    "page_start": 1,
                    "page_end": 1,
                    "section": "",
                    "content": "/24 的块大小是 256。",
                    "token_count": 20,
                    "created_at": timestamp,
                }
            ],
        )
        insert_learning_unit(
            conn,
            id=UNIT_ID,
            document_id=DOCUMENT_ID,
            title="子网划分",
            summary="按掩码求网络地址。",
            key_points_json=json.dumps(["块大小"], ensure_ascii=False),
            difficulties_json=json.dumps(["第三段混淆"], ensure_ascii=False),
            source_refs_json=json.dumps([{"chunkId": f"{DOCUMENT_ID}-chunk-0001"}]),
            status="active",
            created_at=timestamp,
            updated_at=timestamp,
        )
        options = [
            {"key": "A", "text": "192.168.1.0"},
            {"key": "B", "text": "192.168.1.32"},
        ]
        for index, question_id in enumerate(QUESTION_IDS, start=1):
            insert_question(
                conn,
                id=question_id,
                learning_unit_id=UNIT_ID,
                type="multiple_choice",
                interaction_mode="multiple_choice",
                stem=f"第 {index} 题：主机 192.168.1.20 使用 /24 掩码，网络地址是？",
                answer="192.168.1.0",
                explanation="按块大小分组。",
                options_json=json.dumps(options, ensure_ascii=False),
                correct_answers_json=json.dumps(["A"]),
                source_refs_json="[]",
                difficulty="L2",
                created_at=timestamp,
            )
        conn.commit()
    monkeypatch.setattr(database, "get_default_database_path", lambda: path)
    _no_model(monkeypatch)
    return path


def _create_thread(db_path: Path, key: str, *, source: bool = True) -> dict:
    created = study_thread_service.create_thread(
        db_path=db_path,
        problem_statement="讲清子网掩码如何改变同网判断",
        idempotency_key=key,
        source=(
            {"documentId": DOCUMENT_ID, "learningUnitId": UNIT_ID}
            if source
            else None
        ),
    )
    return created["bundle"]["thread"]


def _start(db_path: Path, thread: dict, question_id: str, key: str) -> dict:
    return study_thread_service.start_challenge(
        thread["id"],
        db_path=db_path,
        idempotency_key=key,
        expected_thread_revision=thread["revision"],
        mode="manual",
        practice_question_id=question_id,
    )["challenge"]


def _revision(db_path: Path, thread_id: str) -> int:
    return int(
        study_thread_service.get_thread_bundle(thread_id, db_path=db_path)["thread"][
            "revision"
        ]
    )


def _thread_bundle(db_path: Path, thread_id: str) -> dict:
    return study_thread_service.get_thread_bundle(thread_id, db_path=db_path)["thread"]


def _summary_for(db_path: Path, thread_id: str) -> dict:
    listed = study_thread_service.list_threads(db_path=db_path)
    matches = [item for item in listed["threads"] if item["id"] == thread_id]
    assert len(matches) == 1
    return matches[0]["recordSummary"]


def _task(summary: dict, task_key: str) -> dict:
    matches = [item for item in summary["items"] if item["taskKey"] == task_key]
    assert len(matches) == 1, summary
    return matches[0]


def _table_rows(db_path: Path, table: str) -> list[dict]:
    with database.get_connection(db_path) as conn:
        rows = conn.execute(f"SELECT * FROM {table} ORDER BY rowid;").fetchall()
    return [dict(row) for row in rows]


def test_summary_shows_independent_assisted_self_report_unknown_and_help(
    db_path: Path,
) -> None:
    thread = _create_thread(db_path, "summary-main")
    independent = _start(db_path, thread, QUESTION_IDS[0], "q1-open")
    study_thread_service.submit_challenge(
        thread["id"],
        independent["promptId"],
        db_path=db_path,
        idempotency_key="q1-answer",
        selected_option_keys=["A"],
    )
    thread = _thread_bundle(db_path, thread["id"])

    assisted = _start(db_path, thread, QUESTION_IDS[1], "q2-open")
    review_session_service.record_hint(
        assisted["reviewSessionId"],
        prompt_id=assisted["promptId"],
        body="先按 /24 的块大小算出网络地址。",
        level=1,
        db_path=db_path,
    )
    study_thread_service.submit_challenge(
        thread["id"],
        assisted["promptId"],
        db_path=db_path,
        idempotency_key="q2-answer",
        selected_option_keys=["A"],
    )
    thread = _thread_bundle(db_path, thread["id"])

    wrong = _start(db_path, thread, QUESTION_IDS[2], "q3-open")
    wrong_submitted = study_thread_service.submit_challenge(
        thread["id"],
        wrong["promptId"],
        db_path=db_path,
        idempotency_key="q3-answer",
        selected_option_keys=["B"],
    )["submission"]
    thread = _thread_bundle(db_path, thread["id"])

    conflict = _start(db_path, thread, QUESTION_IDS[3], "q4-open")
    conflict_submitted = study_thread_service.submit_challenge(
        thread["id"],
        conflict["promptId"],
        db_path=db_path,
        idempotency_key="q4-answer",
        selected_option_keys=["A"],
        self_assessment="partial",
    )["submission"]
    thread = _thread_bundle(db_path, thread["id"])

    checkpoint = study_thread_service.append_checkpoint(
        thread["id"],
        db_path=db_path,
        idempotency_key="self-report",
        expected_thread_revision=thread["revision"],
        entry_kind="learning_record",
        learner_quote="我能在不看提示的情况下说出 /24 的网络地址",
    )["checkpoint"]

    summary = _summary_for(db_path, thread["id"])
    assert summary["version"] == "thread_record_summary_v1"
    assert summary["state"] == "ready"
    assert summary["threadId"] == thread["id"]

    independent_item = _task(summary, f"question:{QUESTION_IDS[0]}")
    assert independent_item["category"] == "independent"
    assert independent_item["categoryLabel"] == "独立完成"
    assert independent_item["bucket"] == "progress"
    assert independent_item["record"]["kind"] == "challenge"
    assert independent_item["record"]["attemptId"]
    assert independent_item["record"]["documentId"] == DOCUMENT_ID
    assert independent_item["record"]["promptId"] == independent["promptId"]
    assert "未展示提示" in independent_item["basis"]
    assert any("应用内记录" in item for item in independent_item["limitations"])

    assisted_item = _task(summary, f"question:{QUESTION_IDS[1]}")
    assert assisted_item["category"] == "assisted"
    assert assisted_item["categoryLabel"] == "辅助完成"
    assert assisted_item["bucket"] == "progress"
    assert assisted_item["record"]["attemptId"]
    assert "已展示提示" in assisted_item["basis"]
    assert any("不直接宣称独立" in item for item in assisted_item["limitations"])

    help_item = _task(summary, f"question:{QUESTION_IDS[2]}")
    assert help_item["category"] == "unknown"
    assert help_item["bucket"] == "needs_help"
    assert help_item["record"]["attemptId"]
    assert "错误" in help_item["basis"]

    conflict_item = _task(summary, f"question:{QUESTION_IDS[3]}")
    assert conflict_item["category"] == "unknown"
    assert conflict_item["bucket"] == "to_verify"
    assert conflict_item["record"]["attemptId"]
    assert any("证据不一致" in item for item in conflict_item["limitations"])

    self_item = _task(summary, f"checkpoint:{checkpoint['id']}")
    assert self_item["category"] == "self_reported"
    assert self_item["categoryLabel"] == "自述"
    assert self_item["bucket"] == "to_verify"
    assert self_item["record"]["kind"] == "checkpoint"
    assert self_item["record"]["checkpointId"] == checkpoint["id"]
    assert any("未经正式验证" in item for item in self_item["limitations"])

    assert [item["taskKey"] for item in summary["progress"]] == [
        f"question:{QUESTION_IDS[1]}",
        f"question:{QUESTION_IDS[0]}",
    ]
    assert [item["taskKey"] for item in summary["needsHelp"]] == [
        f"question:{QUESTION_IDS[2]}"
    ]
    assert summary["counts"] == {"progress": 2, "needsHelp": 1, "toVerify": 2}
    serialized = json.dumps(summary, ensure_ascii=False)
    assert "掌握率" not in serialized
    assert "masteryScore" not in serialized
    assert summary["withdrawnCount"] == 0
    assert independent_item["record"]["attemptId"] != target_id(wrong_submitted)
    assert assisted_item["record"]["attemptId"] != target_id(conflict_submitted)


def target_id(submission: dict) -> str:
    return str(submission["formalJudgement"]["attemptId"])


def test_summary_scopes_each_item_to_its_own_thread(db_path: Path) -> None:
    thread_a = _create_thread(db_path, "scope-a")
    challenge_a = _start(db_path, thread_a, QUESTION_IDS[0], "scope-a-open")
    submitted_a = study_thread_service.submit_challenge(
        thread_a["id"],
        challenge_a["promptId"],
        db_path=db_path,
        idempotency_key="scope-a-answer",
        selected_option_keys=["A"],
    )["submission"]

    thread_b = _create_thread(db_path, "scope-b")
    challenge_b = study_thread_service.start_challenge(
        thread_b["id"],
        db_path=db_path,
        idempotency_key="scope-b-open",
        expected_thread_revision=thread_b["revision"],
        mode="manual",
        prompt_body="用自己的话解释 /24 的块大小",
    )["challenge"]
    study_thread_service.submit_challenge(
        thread_b["id"],
        challenge_b["promptId"],
        db_path=db_path,
        idempotency_key="scope-b-answer",
        answer_text="块大小是 256，所以网络地址不同。",
    )

    thread_c = _create_thread(db_path, "scope-c")
    summary_a = _summary_for(db_path, thread_a["id"])
    summary_b = _summary_for(db_path, thread_b["id"])
    summary_c = _summary_for(db_path, thread_c["id"])

    assert summary_a["items"]
    assert all(item["threadId"] == thread_a["id"] for item in summary_a["items"])
    assert all(
        (
            item["record"]["attemptId"] != target_id(submitted_a)
            or item["threadId"] == thread_a["id"]
        )
        for item in summary_a["items"]
    )
    serialized_a = json.dumps(summary_a, ensure_ascii=False)
    assert challenge_b["promptId"] not in serialized_a
    assert "用自己的话解释" not in serialized_a

    assert summary_b["items"]
    assert all(item["threadId"] == thread_b["id"] for item in summary_b["items"])
    assert summary_b["items"][0]["category"] == "unknown"
    assert summary_b["items"][0]["bucket"] == "to_verify"
    assert summary_b["items"][0]["record"]["promptId"] == challenge_b["promptId"]
    assert target_id(submitted_a) not in json.dumps(summary_b, ensure_ascii=False)

    assert summary_c["state"] == "no_records"
    assert summary_c["items"] == []
    assert summary_c["progress"] == []
    assert summary_c["needsHelp"] == []
    assert summary_c["toVerify"] == []
    assert summary_c["counts"] == {"progress": 0, "needsHelp": 0, "toVerify": 0}


def test_withdrawn_records_and_threads_do_not_invent_progress(db_path: Path) -> None:
    thread_abandoned = _create_thread(db_path, "withdraw-session")
    challenge_abandoned = _start(
        db_path, thread_abandoned, QUESTION_IDS[0], "withdraw-session-open"
    )
    study_thread_service.submit_challenge(
        thread_abandoned["id"],
        challenge_abandoned["promptId"],
        db_path=db_path,
        idempotency_key="withdraw-session-answer",
        selected_option_keys=["A"],
    )
    review_session_service.close_session(
        challenge_abandoned["reviewSessionId"],
        db_path=db_path,
        expected_revision=2,
        state="abandoned",
    )
    abandoned_summary = _summary_for(db_path, thread_abandoned["id"])
    assert abandoned_summary["progress"] == []
    assert abandoned_summary["withdrawnCount"] == 1
    assert abandoned_summary["state"] == "no_records"
    assert any("已撤回" in item for item in abandoned_summary["limitations"])

    thread_revoked = _create_thread(db_path, "withdraw-thread")
    challenge_revoked = _start(
        db_path, thread_revoked, QUESTION_IDS[1], "withdraw-thread-open"
    )
    study_thread_service.submit_challenge(
        thread_revoked["id"],
        challenge_revoked["promptId"],
        db_path=db_path,
        idempotency_key="withdraw-thread-answer",
        selected_option_keys=["A"],
    )
    memory_control.revoke_source(
        source_ref=f"study_threads:{thread_revoked['id']}", db_path=db_path
    )
    revoked_summary = _summary_for(db_path, thread_revoked["id"])
    assert revoked_summary["state"] == "withdrawn"
    assert revoked_summary["items"] == []
    assert revoked_summary["progress"] == []
    assert any("已撤回" in item for item in revoked_summary["limitations"])


def test_pack_receipt_withdraws_with_its_answer_attempt(db_path: Path) -> None:
    thread = _create_thread(db_path, "pack-attempt-withdraw")
    result = {
        "itemId": "pack-item-1",
        "questionId": QUESTION_IDS[0],
        "packId": "pack-1",
        "result": "correct",
        "judged": True,
        "hintUsed": False,
        "attemptId": "attempt-pack-withdraw",
        "prompt": "第 1 题",
    }
    with database.get_connection(db_path) as conn:
        insert_receipt(
            conn,
            idempotency_key="pack-attempt-withdraw-key",
            thread_id=thread["id"],
            command=thread_record_summary.PACK_SUBMIT_COMMAND,
            request_fingerprint="a" * 64,
            result_json=json.dumps(result, ensure_ascii=False),
            created_at=_now(),
        )
        conn.commit()

    shown = _summary_for(db_path, thread["id"])
    progress = _task(shown, f"question:{QUESTION_IDS[0]}")
    assert progress["category"] == "independent"
    assert progress["record"]["attemptId"] == "attempt-pack-withdraw"

    memory_control.revoke_source(
        source_ref="answer_attempts:attempt-pack-withdraw", db_path=db_path
    )
    withdrawn = _summary_for(db_path, thread["id"])
    assert withdrawn["state"] == "no_records"
    assert withdrawn["progress"] == []
    assert withdrawn["withdrawnCount"] == 1


def test_refresh_reads_the_same_facts_without_writing(db_path: Path) -> None:
    thread = _create_thread(db_path, "refresh-stable")
    challenge = _start(db_path, thread, QUESTION_IDS[0], "refresh-open")
    study_thread_service.submit_challenge(
        thread["id"],
        challenge["promptId"],
        db_path=db_path,
        idempotency_key="refresh-answer",
        selected_option_keys=["A"],
    )
    tables = (
        "study_threads",
        "study_thread_challenges",
        "study_thread_checkpoints",
        "study_thread_receipts",
        "review_session_responses",
        "answer_attempts",
        "fsrs_cards",
    )
    before = {table: _table_rows(db_path, table) for table in tables}

    first = _summary_for(db_path, thread["id"])
    second = _summary_for(db_path, thread["id"])

    after = {table: _table_rows(db_path, table) for table in tables}
    assert first == second
    assert before == after


def test_list_api_exposes_the_read_only_record_summary(db_path: Path) -> None:
    thread = _create_thread(db_path, "api-summary")
    challenge = _start(db_path, thread, QUESTION_IDS[0], "api-summary-open")
    study_thread_service.submit_challenge(
        thread["id"],
        challenge["promptId"],
        db_path=db_path,
        idempotency_key="api-summary-answer",
        selected_option_keys=["A"],
    )
    app = FastAPI()
    app.include_router(study_threads_api.router, prefix="/api")
    with TestClient(app) as client:
        response = client.get("/api/study-threads")
    assert response.status_code == 200, response.text
    body = response.json()
    listed = [item for item in body["threads"] if item["id"] == thread["id"]]
    assert len(listed) == 1
    summary = listed[0]["recordSummary"]
    assert summary["state"] == "ready"
    assert summary["progress"][0]["category"] == "independent"
    assert summary["progress"][0]["record"]["attemptId"]

def test_pending_challenge_and_failed_revocation_read_stay_honest(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    thread = _create_thread(db_path, "pending-summary")
    challenge = _start(db_path, thread, QUESTION_IDS[0], "pending-open")

    summary = _summary_for(db_path, thread["id"])
    item = _task(summary, f"challenge:{challenge['id']}")
    assert item["category"] == "unknown"
    assert item["bucket"] == "to_verify"
    assert item["record"]["promptId"] == challenge["promptId"]
    assert "尚未提交" in item["basis"]
    assert summary["progress"] == []

    def fail_read(**_kwargs: object) -> frozenset[str]:
        raise RuntimeError("control store unavailable")

    monkeypatch.setattr(thread_record_summary, "read_global_revoked_refs", fail_read)
    with pytest.raises(StudyThreadError) as exc:
        study_thread_service.list_threads(db_path=db_path)
    assert exc.value.code == "SOURCE_UNAVAILABLE"
    assert exc.value.status == 503
