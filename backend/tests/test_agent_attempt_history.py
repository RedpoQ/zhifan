"""On-demand history search and single-attempt detail tools (#802)."""

from __future__ import annotations

import io
import json
import threading
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from app.services import study_thread_service
from app.services.agent.action_dispatcher import ActionDispatcher
from app.services.agent.authorization import AuthorizationService
from app.services.agent.fake_runtime import FakeRuntime
from app.services.agent.learning_context import MaterialContext
from app.services.agent.learning_state_projection import recent_unit_attempts
from app.services.agent.mcp_stdio import McpStdioServer
from app.services.agent.memory_store import MemoryAgentStore
from app.services.agent.policy_snapshot import (
    ATTEMPT_DETAIL_TOOL,
    ATTEMPT_SEARCH_TOOL,
    UNIT_READ_TOOL,
    ToolPolicyReason,
)
from app.services.agent.run_service import RunNotActive, RunService
from app.services.agent.tools import (
    ToolContext,
    ToolNotAllowed,
    ToolResourceNotFound,
    build_default_catalog,
)
from app.services.answer_service import submit_answer_in_connection
from app.storage import database, init_database
from app.storage.repositories import insert_question
from tests.agent_support import default_profile
from tests.support import memory_recall_fixtures as recall_fixtures
from tests.support.database_bytes import checkpointed_bytes

BASE = datetime(2026, 1, 1, 9, 0, tzinfo=UTC)
ANSWER_ONLY = "STANDARD-ANSWER-ONLY-802"
EXPLANATION_ONLY = "EXPLANATION-ONLY-802"


@pytest.fixture()
def db_path(tmp_path: Path) -> Path:
    path = tmp_path / "index" / "zhifan.sqlite3"
    init_database(path)
    return path


def _seed_judgment(db: Path, unit_id: str, question_id: str, stem: str) -> None:
    full_stem = (
        f"命题：{stem}是这一单元需要掌握的概念。请只输入“正确”或“错误”。"
    )
    recall_fixtures.add_judgment_questions(
        db, unit_id, (question_id,), stem=full_stem
    )


def _seed_open(
    db: Path,
    unit_id: str,
    question_id: str,
    *,
    stem: str = "说说这个概念和你已有经验的联系。",
    answer: str = ANSWER_ONLY,
    explanation: str = EXPLANATION_ONLY,
) -> None:
    with database.get_connection(db) as conn:
        insert_question(
            conn,
            id=question_id,
            learning_unit_id=unit_id,
            type="open_discussion",
            stem=stem,
            answer=answer,
            explanation=explanation,
            source_refs_json="[]",
            difficulty=None,
            created_at="2026-01-01T00:00:00+00:00",
        )
        conn.commit()


def _submit(
    db: Path,
    question_id: str,
    answer: str,
    *,
    day: int = 0,
    hour: int = 0,
    **kwargs: object,
) -> str:
    timestamp = (BASE + timedelta(days=day, hours=hour)).isoformat()
    with database.get_connection(db) as conn:
        conn.execute("BEGIN IMMEDIATE;")
        result = submit_answer_in_connection(
            conn,
            question_id,
            answer,
            timestamp=timestamp,
            **kwargs,
        )
        conn.commit()
    assert result is not None and result.attempt_id is not None
    return result.attempt_id


def _unit_revision(db: Path, unit_id: str) -> str:
    with database.get_connection(db) as conn:
        row = conn.execute(
            "SELECT content_revision_id FROM learning_units WHERE id = ?",
            (unit_id,),
        ).fetchone()
    revision = row["content_revision_id"]
    assert revision is not None
    return str(revision)


def _material(
    db: Path, unit_id: str, *, revision: str | None = None
) -> MaterialContext:
    return MaterialContext(
        document_id="doc-1",
        learning_unit_id=unit_id,
        content_revision_id=revision or _unit_revision(db, unit_id),
        document_title="资料",
        unit_title="单元",
        excerpt="节选",
        char_count=2,
        truncated=False,
        unit_status="RESOLVED",
        fingerprint="material-fp",
    )


def _thread(db: Path, unit_id: str, *, key: str) -> dict[str, Any]:
    created = study_thread_service.create_thread(
        db_path=db,
        problem_statement="讲清这个概念",
        idempotency_key=key,
        source={"documentId": "doc-1", "learningUnitId": unit_id},
    )
    return created["bundle"]["thread"]


def _challenge_attempt(
    db: Path, thread_id: str, question_id: str, *, key: str, answer: str = "错误"
) -> str:
    bundle = study_thread_service.get_thread_bundle(thread_id, db_path=db)
    started = study_thread_service.start_challenge(
        thread_id,
        db_path=db,
        idempotency_key=f"{key}-start",
        expected_thread_revision=bundle["thread"]["revision"],
        mode="manual",
        practice_question_id=question_id,
    )
    study_thread_service.submit_challenge(
        thread_id,
        started["challenge"]["promptId"],
        db_path=db,
        idempotency_key=f"{key}-submit",
        answer_text=answer,
    )
    with database.get_connection(db) as conn:
        row = conn.execute(
            "SELECT id FROM answer_attempts"
            " WHERE json_extract(answer_payload_json, '$.challengeId') = ?",
            (started["challenge"]["id"],),
        ).fetchone()
    assert row is not None
    return str(row["id"])


def _thread_revision(db: Path, thread_id: str) -> int:
    bundle = study_thread_service.get_thread_bundle(thread_id, db_path=db)
    return int(bundle["thread"]["revision"])


class ReadHarness:
    def __init__(
        self,
        db: Path,
        *,
        global_scope: bool = False,
        material: MaterialContext | None = None,
        thread_id: str | None = None,
        thread_revision: int | None = None,
        selected: tuple[str, ...] = (ATTEMPT_SEARCH_TOOL, ATTEMPT_DETAIL_TOOL),
        runtime_kind: str = "dsh",
    ) -> None:
        self.catalog = build_default_catalog()
        self.store = MemoryAgentStore()
        self.runs = RunService(self.store, tool_catalog=self.catalog)
        self.runtime = FakeRuntime(mode="hang")
        record = self.runs.create_run(
            conversation_id="conv-attempt-history",
            user_input="查一下旧题",
            runtime_kind=runtime_kind,
            config=default_profile().snapshot(),
            selected_tools=selected,
            authorized_global_scope=global_scope,
            authorized_material=material,
            authorized_thread_id=thread_id,
            authorized_thread_revision=thread_revision,
        )
        self.run_id = record.id
        self.runs.start_run(record.id, adapter=self.runtime)
        self.policy = self.runs.tool_policy_for(record.id)
        assert self.policy is not None
        self.dispatcher = ActionDispatcher(
            store=self.store,
            runs=self.runs,
            authorizations=AuthorizationService(self.store),
            catalog=self.catalog,
            context=ToolContext(db_path=db),
        )

    def read(self, tool: str, arguments: dict[str, object]) -> dict[str, object]:
        return dict(
            self.dispatcher.execute_read(
                run_id=self.run_id, tool_name=tool, arguments=arguments
            ).payload
        )

    def close(self) -> None:
        if self.runs.get_run(self.run_id).state in {"queued", "running"}:
            self.runs.cancel(self.run_id)


def _search(harness: ReadHarness, **arguments: object) -> dict[str, object]:
    return harness.read(ATTEMPT_SEARCH_TOOL, arguments)


def _detail(harness: ReadHarness, attempt_id: str) -> dict[str, object]:
    return harness.read(ATTEMPT_DETAIL_TOOL, {"attemptId": attempt_id})["attempt"]


def test_search_reaches_beyond_recent_snapshot_and_detail_traces_original(
    db_path: Path,
) -> None:
    units = recall_fixtures.seed_document(db_path, unit_count=1)
    unit = units[0]
    attempts: list[str] = []
    for index in range(7):
        question_id = f"q-old-{index}"
        _seed_judgment(db_path, unit, question_id, f"旧题 {index}：网络分层是什么？")
        attempts.append(
            _submit(
                db_path,
                question_id,
                "错误",
                day=index,
                hint_used=index == 0,
            )
        )
    recent = recent_unit_attempts(
        db_path=db_path,
        document_id="doc-1",
        learning_unit_id=unit,
        as_of=BASE.isoformat(),
    )
    visible = {item["attemptId"] for item in recent["items"]}
    assert attempts[0] not in visible

    harness = ReadHarness(db_path, global_scope=True)
    try:
        page = _search(harness, keyword="旧题 0")
        assert page["state"] == "records"
        assert page["total"] == 1
        summary = page["items"][0]
        assert summary["attemptId"] == attempts[0]
        assert summary["result"] == "wrong"
        assert summary["hintState"]["state"] == "shown"

        detail = _detail(harness, attempts[0])
        assert detail["attemptId"] == attempts[0]
        assert detail["stem"].startswith("命题：旧题 0")
        assert detail["userAnswer"] == "错误"
        assert detail["verdict"]["label"] == "错误"
        assert detail["verdict"]["source"].endswith("display_verdict_texts")
        assert detail["hintState"]["state"] == "shown"
        assert detail["learningUnitId"] == unit
        assert detail["documentId"] == "doc-1"
        assert detail["threadId"] is None
        assert detail["occurredAt"] == summary["occurredAt"]
        assert detail["stemTruncated"] is False
        assert detail["userAnswerTruncated"] is False
    finally:
        harness.close()


def test_search_filters_time_keyword_unit_and_paginates_finitely(
    db_path: Path,
) -> None:
    units = recall_fixtures.seed_document(db_path, unit_count=2)
    unit_a, unit_b = units
    for index in range(5):
        question_id = f"q-a-{index}"
        _seed_judgment(db_path, unit_a, question_id, f"网络题 {index}")
        _submit(db_path, question_id, "错误", day=index)
    for index in range(2):
        question_id = f"q-b-{index}"
        _seed_judgment(db_path, unit_b, question_id, f"存储题 {index}")
        _submit(db_path, question_id, "错误", day=index + 2)
    _seed_open(db_path, unit_a, "q-open-secret")
    secret_attempt = _submit(
        db_path, "q-open-secret", "我的回答含特殊词", day=6
    )

    harness = ReadHarness(db_path, global_scope=True)
    try:
        seen: list[str] = []
        offset = 0
        while True:
            page = _search(harness, limit=2, offset=offset)
            assert page["total"] == 8
            assert page["count"] == len(page["items"])
            assert page["count"] <= 2
            seen.extend(str(item["attemptId"]) for item in page["items"])
            if not page["hasMore"]:
                assert page["nextOffset"] is None
                break
            assert page["nextOffset"] == offset + page["count"]
            offset = int(page["nextOffset"])
        assert len(seen) == 8
        assert len(set(seen)) == 8

        by_keyword = _search(harness, keyword="网络题 3")
        assert by_keyword["total"] == 1
        assert by_keyword["items"][0]["stem"].startswith("命题：网络题 3")

        by_answer = _search(harness, keyword="特殊词")
        assert by_answer["total"] == 1
        assert by_answer["items"][0]["attemptId"] == secret_attempt

        by_time = _search(
            harness,
            since=(BASE + timedelta(days=2)).date().isoformat(),
            until=(BASE + timedelta(days=2)).date().isoformat(),
        )
        assert by_time["total"] == 2
        assert all(
            str(item["occurredAt"]).startswith("2026-01-03")
            for item in by_time["items"]
        )

        by_unit = _search(harness, learningUnitId=unit_b)
        assert by_unit["total"] == 2
        assert all(item["learningUnitId"] == unit_b for item in by_unit["items"])

        by_document = _search(harness, documentId="doc-1", keyword="存储题")
        assert by_document["total"] == 2

        secret = _search(harness, keyword=ANSWER_ONLY)
        assert secret["total"] == 0
        assert secret["items"] == []
        assert secret["state"] == "no_records"
    finally:
        harness.close()


def test_search_refuses_invalid_paging_and_missing_references(db_path: Path) -> None:
    units = recall_fixtures.seed_document(db_path, unit_count=1)
    _seed_judgment(db_path, units[0], "q-one", "旧题一")
    attempt = _submit(db_path, "q-one", "错误")

    harness = ReadHarness(db_path, global_scope=True)
    try:
        with pytest.raises(ToolNotAllowed) as too_large:
            harness.read(ATTEMPT_SEARCH_TOOL, {"limit": 21})
        assert too_large.value.detail["reason"] == "invalid_arguments"
        assert too_large.value.detail["field"] == "limit"
        with pytest.raises(ToolNotAllowed) as negative:
            harness.read(ATTEMPT_SEARCH_TOOL, {"offset": -1})
        assert negative.value.detail["field"] == "offset"
        with pytest.raises(ToolResourceNotFound):
            _detail(harness, "missing-attempt")
        empty = _search(harness, threadId="missing-thread")
        assert empty["state"] == "no_records"
        assert empty["items"] == []
        assert _detail(harness, attempt)["attemptId"] == attempt
    finally:
        harness.close()


def test_search_filters_by_thread_and_keeps_same_thread_items_distinct(
    db_path: Path,
) -> None:
    units = recall_fixtures.seed_document(db_path, unit_count=1)
    unit = units[0]
    _seed_judgment(db_path, unit, "q-repeat", "同题：重复提交")
    first = _submit(db_path, "q-repeat", "错误", day=0)
    second = _submit(db_path, "q-repeat", "正确", day=1)
    _seed_judgment(db_path, unit, "q-other", "同线程不同题")
    _seed_judgment(db_path, unit, "q-thread-a", "线程题甲")
    _seed_judgment(db_path, unit, "q-thread-b", "线程题乙")
    thread = _thread(db_path, unit, key="thread-attempts")
    thread_a = _challenge_attempt(db_path, thread["id"], "q-thread-a", key="ta")
    thread_b = _challenge_attempt(db_path, thread["id"], "q-thread-b", key="tb")
    _submit(db_path, "q-other", "错误", day=5)

    harness = ReadHarness(db_path, global_scope=True)
    try:
        repeated = _search(harness, keyword="重复提交")
        assert repeated["total"] == 2
        assert {item["attemptId"] for item in repeated["items"]} == {first, second}
        assert {item["result"] for item in repeated["items"]} == {"wrong", "correct"}

        threaded = _search(harness, threadId=thread["id"])
        assert threaded["total"] == 2
        items = {item["attemptId"]: item for item in threaded["items"]}
        assert set(items) == {thread_a, thread_b}
        assert all(item["threadId"] == thread["id"] for item in items.values())
        assert {item["questionId"] for item in items.values()} == {
            "q-thread-a",
            "q-thread-b",
        }
        assert all("concept" not in item for item in items.values())
    finally:
        harness.close()


def test_local_material_scope_restricts_search_and_detail_to_frozen_revision(
    db_path: Path,
) -> None:
    units = recall_fixtures.seed_document(db_path, unit_count=2)
    unit_a, unit_b = units
    _seed_judgment(db_path, unit_a, "q-a", "甲单元题")
    _seed_judgment(db_path, unit_b, "q-b", "乙单元题")
    attempt_a = _submit(db_path, "q-a", "错误")
    attempt_b = _submit(db_path, "q-b", "错误")

    harness = ReadHarness(db_path, material=_material(db_path, unit_a))
    try:
        page = _search(harness)
        assert page["total"] == 1
        assert page["items"][0]["attemptId"] == attempt_a
        assert _detail(harness, attempt_a)["attemptId"] == attempt_a
        with pytest.raises(ToolNotAllowed) as other_unit:
            _detail(harness, attempt_b)
        assert (
            other_unit.value.detail["reason"]
            == ToolPolicyReason.OUTSIDE_READ_SCOPE.value
        )
        with pytest.raises(ToolNotAllowed) as foreign_filter:
            _search(harness, learningUnitId=unit_b)
        assert (
            foreign_filter.value.detail["reason"]
            == ToolPolicyReason.OUTSIDE_READ_SCOPE.value
        )
        with pytest.raises(ToolNotAllowed) as foreign_document:
            _search(harness, documentId="doc-other")
        assert (
            foreign_document.value.detail["reason"]
            == ToolPolicyReason.OUTSIDE_READ_SCOPE.value
        )
        with pytest.raises(ToolNotAllowed) as thread_filter:
            _search(harness, threadId="thread-any")
        assert (
            thread_filter.value.detail["reason"]
            == ToolPolicyReason.OUTSIDE_READ_SCOPE.value
        )
    finally:
        harness.close()

    stale = ReadHarness(
        db_path, material=_material(db_path, unit_a, revision="rev-stale")
    )
    try:
        with pytest.raises(ToolNotAllowed) as stale_search:
            _search(stale)
        assert (
            stale_search.value.detail["reason"]
            == ToolPolicyReason.OUTSIDE_READ_SCOPE.value
        )
        with pytest.raises(ToolNotAllowed) as stale_detail:
            _detail(stale, attempt_a)
        assert (
            stale_detail.value.detail["reason"]
            == ToolPolicyReason.OUTSIDE_READ_SCOPE.value
        )
    finally:
        stale.close()


def test_local_thread_scope_restricts_search_and_detail_to_frozen_thread(
    db_path: Path,
) -> None:
    units = recall_fixtures.seed_document(db_path, unit_count=2)
    unit_a, unit_b = units
    _seed_judgment(db_path, unit_a, "q-thread", "线程内题")
    _seed_judgment(db_path, unit_a, "q-loose", "线程外题")
    _seed_judgment(db_path, unit_b, "q-other-thread", "另一线程题")
    thread_a = _thread(db_path, unit_a, key="thread-a")
    thread_b = _thread(db_path, unit_b, key="thread-b")
    in_thread = _challenge_attempt(db_path, thread_a["id"], "q-thread", key="in")
    loose = _submit(db_path, "q-loose", "错误", day=2)
    other_thread = _challenge_attempt(
        db_path, thread_b["id"], "q-other-thread", key="other"
    )
    revision = _thread_revision(db_path, thread_a["id"])

    harness = ReadHarness(
        db_path,
        thread_id=thread_a["id"],
        thread_revision=revision,
    )
    try:
        page = _search(harness)
        assert page["total"] == 1
        assert page["items"][0]["attemptId"] == in_thread
        assert _detail(harness, in_thread)["threadId"] == thread_a["id"]
        with pytest.raises(ToolNotAllowed) as loose_detail:
            _detail(harness, loose)
        assert (
            loose_detail.value.detail["reason"]
            == ToolPolicyReason.OUTSIDE_READ_SCOPE.value
        )
        with pytest.raises(ToolNotAllowed) as other_detail:
            _detail(harness, other_thread)
        assert (
            other_detail.value.detail["reason"]
            == ToolPolicyReason.OUTSIDE_READ_SCOPE.value
        )
        with pytest.raises(ToolNotAllowed) as other_filter:
            _search(harness, threadId=thread_b["id"])
        assert (
            other_filter.value.detail["reason"]
            == ToolPolicyReason.OUTSIDE_READ_SCOPE.value
        )
        with pytest.raises(ToolNotAllowed) as unit_filter:
            _search(harness, learningUnitId=unit_a)
        assert (
            unit_filter.value.detail["reason"]
            == ToolPolicyReason.OUTSIDE_READ_SCOPE.value
        )
    finally:
        harness.close()

    stale = ReadHarness(
        db_path,
        thread_id=thread_a["id"],
        thread_revision=revision - 1,
    )
    try:
        with pytest.raises(ToolNotAllowed):
            _search(stale)
        with pytest.raises(ToolNotAllowed):
            _detail(stale, in_thread)
    finally:
        stale.close()


def test_none_scope_refuses_history_queries_even_on_unscoped_runtime(
    db_path: Path,
) -> None:
    units = recall_fixtures.seed_document(db_path, unit_count=1)
    _seed_judgment(db_path, units[0], "q-none", "无范围题")
    attempt = _submit(db_path, "q-none", "错误")
    harness = ReadHarness(db_path, runtime_kind="fake")
    try:
        with pytest.raises(ToolNotAllowed) as search_denied:
            _search(harness)
        assert (
            search_denied.value.detail["reason"]
            == ToolPolicyReason.OUTSIDE_READ_SCOPE.value
        )
        with pytest.raises(ToolNotAllowed) as detail_denied:
            _detail(harness, attempt)
        assert (
            detail_denied.value.detail["reason"]
            == ToolPolicyReason.OUTSIDE_READ_SCOPE.value
        )
    finally:
        harness.close()


def test_global_policy_exposes_attempt_tools_and_dispatches_them(
    db_path: Path,
) -> None:
    units = recall_fixtures.seed_document(db_path, unit_count=1)
    _seed_judgment(db_path, units[0], "q-global", "全局旧题")
    attempt = _submit(db_path, "q-global", "错误")
    harness = ReadHarness(
        db_path,
        global_scope=True,
        selected=(ATTEMPT_SEARCH_TOOL, ATTEMPT_DETAIL_TOOL, UNIT_READ_TOOL),
    )
    try:
        assert ATTEMPT_SEARCH_TOOL in harness.policy.allowed_tools
        assert ATTEMPT_DETAIL_TOOL in harness.policy.allowed_tools
        assert UNIT_READ_TOOL not in harness.policy.allowed_tools
        page = _search(harness, keyword="全局旧题")
        assert page["items"][0]["attemptId"] == attempt
        assert _detail(harness, attempt)["attemptId"] == attempt
    finally:
        harness.close()


def test_detail_preserves_truncation_missing_markers_and_never_leaks_answer(
    db_path: Path,
) -> None:
    units = recall_fixtures.seed_document(db_path, unit_count=1)
    unit = units[0]
    _seed_open(
        db_path,
        unit,
        "q-long",
        stem="很长的题干内容" * 60,
        answer=ANSWER_ONLY,
        explanation=EXPLANATION_ONLY,
    )
    attempt = _submit(db_path, "q-long", "很长的实际答案" * 60)
    with database.get_connection(db_path) as conn:
        conn.execute(
            "UPDATE answer_attempts SET observation_context_json = NULL"
            " WHERE id = ?",
            (attempt,),
        )
        conn.commit()

    harness = ReadHarness(db_path, global_scope=True)
    try:
        detail = _detail(harness, attempt)
        assert detail["stemTruncated"] is True
        assert detail["stem"].endswith("（题目已截断）")
        assert detail["userAnswerTruncated"] is True
        assert detail["userAnswer"].endswith("（作答已截断）")
        assert detail["missing"] == ["observationContext"]
        dumped = json.dumps(detail, ensure_ascii=False)
        assert ANSWER_ONLY not in dumped
        assert EXPLANATION_ONLY not in dumped
        assert "answer" not in detail
        assert "explanation" not in detail
        page = _search(harness, keyword="很长的题干")
        assert ANSWER_ONLY not in json.dumps(page, ensure_ascii=False)
    finally:
        harness.close()


def test_submission_kinds_and_empty_history_stay_distinguishable(
    db_path: Path,
) -> None:
    units = recall_fixtures.seed_document(db_path, unit_count=1)
    unit = units[0]
    _seed_judgment(db_path, unit, "q-skip", "跳过题")
    _seed_judgment(db_path, unit, "q-declared", "声明不会题")
    _seed_open(db_path, unit, "q-unjudged", stem="未判定简答题")
    skip = _submit(db_path, "q-skip", "", action="skip", day=0)
    declared = _submit(
        db_path, "q-declared", "", action="unknown_declared", day=1
    )
    unjudged = _submit(db_path, "q-unjudged", "说说我的理解", day=2)

    harness = ReadHarness(db_path, global_scope=True)
    try:
        page = _search(harness)
        by_id = {item["attemptId"]: item for item in page["items"]}
        assert by_id[skip]["submissionKind"] == "skipped"
        assert by_id[declared]["submissionKind"] == "unknown_declared"
        assert by_id[unjudged]["submissionKind"] == "not_judged"
        assert by_id[unjudged]["result"] == "unknown"
        for attempt_id in (skip, declared, unjudged):
            assert _detail(harness, attempt_id)["submissionKind"] == by_id[
                attempt_id
            ]["submissionKind"]
    finally:
        harness.close()

    empty = ReadHarness(db_path, global_scope=True)
    try:
        none = _search(empty, keyword="完全不存在的关键词")
        assert none["state"] == "no_records"
        assert none["items"] == []
        assert none["total"] == 0
        assert none["hasMore"] is False
    finally:
        empty.close()


def test_history_queries_are_read_only_and_refuse_cancelled_runs(
    db_path: Path,
) -> None:
    units = recall_fixtures.seed_document(db_path, unit_count=1)
    _seed_judgment(db_path, units[0], "q-ro", "只读题")
    attempt = _submit(db_path, "q-ro", "错误")
    harness = ReadHarness(db_path, global_scope=True)
    try:
        before = checkpointed_bytes(db_path)
        page = _search(harness)
        detail = _detail(harness, attempt)
        assert page["total"] == 1
        assert detail["attemptId"] == attempt
        assert checkpointed_bytes(db_path) == before
        harness.runs.cancel(harness.run_id)
        with pytest.raises(RunNotActive):
            _search(harness)
    finally:
        harness.close()


class _BlockingStdin:
    def __init__(self) -> None:
        self._queue: Any = _queue()

    def push(self, text: str) -> None:
        self._queue.put(text)

    def close(self) -> None:
        self._queue.put("")

    def readline(self) -> str:
        return self._queue.get()


def _queue() -> Any:
    import queue

    return queue.Queue()


class _McpClient:
    def __init__(
        self, server: McpStdioServer, stdin: _BlockingStdin, stdout: io.StringIO
    ):
        self.server = server
        self.stdin = stdin
        self.stdout = stdout
        self.thread = threading.Thread(
            target=server.serve, name="attempt-mcp", daemon=True
        )
        self.thread.start()

    def frames(self) -> list[dict[str, Any]]:
        return [
            json.loads(line)
            for line in self.stdout.getvalue().splitlines()
            if line.strip()
        ]

    def call(
        self,
        request_id: int,
        method: str,
        params: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        message: dict[str, Any] = {
            "jsonrpc": "2.0",
            "id": request_id,
            "method": method,
        }
        if params is not None:
            message["params"] = params
        self.stdin.push(json.dumps(message, ensure_ascii=False) + "\n")
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            for frame in self.frames():
                if frame.get("id") == request_id:
                    return frame
            time.sleep(0.01)
        raise AssertionError(f"no response for {request_id}: {self.frames()}")


def test_mcp_runtime_exposes_history_tools_and_returns_result_to_caller(
    db_path: Path,
) -> None:
    units = recall_fixtures.seed_document(db_path, unit_count=1)
    _seed_judgment(db_path, units[0], "q-mcp", "MCP 旧题")
    attempt = _submit(db_path, "q-mcp", "错误")
    catalog = build_default_catalog()
    store = MemoryAgentStore()
    runs = RunService(store, tool_catalog=catalog)
    dispatcher = ActionDispatcher(
        store=store,
        runs=runs,
        authorizations=AuthorizationService(store),
        catalog=catalog,
        context=ToolContext(db_path=db_path),
    )
    record = runs.create_run(
        conversation_id="conv-mcp-history",
        user_input="查一下旧题",
        runtime_kind="dsh",
        config=default_profile().snapshot(),
        selected_tools=tuple(catalog.names()),
        authorized_global_scope=True,
    )
    runs.start_run(record.id, adapter=FakeRuntime(mode="hang"))
    policy = runs.tool_policy_for(record.id)
    assert policy is not None
    assert ATTEMPT_SEARCH_TOOL in policy.allowed_tools
    assert ATTEMPT_DETAIL_TOOL in policy.allowed_tools
    stdin = _BlockingStdin()
    stdout = io.StringIO()
    server = McpStdioServer(
        dispatcher=dispatcher,
        run_id=record.id,
        policy=policy,
        catalog=catalog,
        stdin=stdin,
        stdout=stdout,
        log=io.StringIO(),
    )
    client = _McpClient(server, stdin, stdout)
    try:
        listed = client.call(1, "tools/list")
        names = {tool["name"] for tool in listed["result"]["tools"]}
        assert "attempt_search" in names
        assert "attempt_detail" in names
        searched = client.call(
            2,
            "tools/call",
            {"name": "attempt_search", "arguments": {"keyword": "MCP 旧题"}},
        )
        assert searched["result"]["isError"] is False
        payload = searched["result"]["structuredContent"]["payload"]
        assert payload["items"][0]["attemptId"] == attempt
        detailed = client.call(
            3,
            "tools/call",
            {"name": "attempt_detail", "arguments": {"attemptId": attempt}},
        )
        assert detailed["result"]["isError"] is False
        result = detailed["result"]["structuredContent"]["payload"]
        assert result["attempt"]["attemptId"] == attempt
        assert result["attempt"]["userAnswer"] == "错误"
    finally:
        stdin.close()
        server.close()
        if runs.get_run(record.id).state in {"queued", "running"}:
            runs.cancel(record.id)
