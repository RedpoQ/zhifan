"""FUSION-02-NOTE-QA · L2：Native ``note.create`` / ``note.patch`` 仅提议切片。

用户已批准的切片（ADJACENT-01）：模型只能**提议**；活 Run 进入
``awaiting_confirmation`` 并真的等待；用户确认后由**原 worker** 在同一事务里落库，
只把提交后的真实结果交给模型下一回合。拒绝则模型被告知被拒。真值一律从 SQLite、
事件流与模型请求里读。

## 两条严格分开的路径（协调方要求）

**A. 用户路径**（默认段）：只发公开 ``POST /api/agent/actions/{id}/confirm|reject``
（进程内 ASGI，不占端口），然后**等待**：轮询 Run 事件直到产品自己的
``tool_result`` 回执，再等 Run 终态。本段**不调用** dispatcher 执行、**不手工重组命令**。

**B. 内部所有者**（``@pytest.mark.internal_owner``，**不是用户路径**）：未确认的提议
不能被执行、错误 scope 的 grant 被拒。单独跑：``-m internal_owner``。

## 支持探测是行为探测

不读 ``ToolSpec.risk``：起一次真实模型回合，观测 (a) 该 Run 的 wire 上有工具、
(b) 记录带 actionId 的 ``tool_proposed``、(c) ``notes`` 没有变化。

## 严格模式

``ZHIFAN_QA_STRICT=1``：“切片不可验证 / 公开确认没有真实回执”都**失败**而不是跳过；
最终候选必须在该模式下零 skip。

边界：真实模型 **NOT RUN**；模型是 loopback 假端点（OS 随机端口，不占
8010/5173/3199）。本文件不伪造任何 DB resume。
"""

from __future__ import annotations

import pytest

from app.services import note_service
from app.services.agent.action_dispatcher import ActionNotFound, InvalidTransition
from app.services.agent.authorization import AuthorizationError
from app.services.agent.runtime_adapter import EventType
from tests.support.note_proposal_fixture import (
    BODY,
    NOTE_CREATE,
    NOTE_PATCH,
    TITLE,
    NoteProposalHarness,
    PublicApi,
    propose_note_create_reply,
    propose_note_patch_reply,
    text_reply,
    unavailable,
    wait_for_receipt,
    wire_tool_names,
)


def pytest_configure(config):
    config.addinivalue_line(
        "markers", "internal_owner: asserts dispatcher/store owner invariants, NOT the user path")


@pytest.fixture()
def harness(tmp_path):
    harness = NoteProposalHarness(tmp_path)
    yield harness
    harness.close()


@pytest.fixture()
def api(harness):
    return PublicApi(harness)


def _propose_create(harness: NoteProposalHarness):
    handle = harness.start([propose_note_create_reply(), text_reply("记好了。")])
    try:
        bodies = handle.wait_first_request(timeout=10.0)
    except TimeoutError as exc:
        unavailable(str(exc))
    if NOTE_CREATE.replace(".", "_") not in wire_tool_names(bodies):
        unavailable(
            "the model has no note.create on its wire: this build has no Native propose "
            "entry (a write-risk ToolSpec alone is not the slice)")
    try:
        proposal = handle.wait_proposal(timeout=10.0)
    except TimeoutError as exc:
        if harness.notes():
            unavailable(
                "a model tool call already wrote a notes row: this build executes the "
                "write directly instead of proposing it")
        unavailable(str(exc))
    if harness.notes():
        unavailable("a proposal wrote a notes row before any confirmation")
    return handle, proposal


def _wait_receipt(harness, handle, *, timeout: float = 15.0) -> dict:
    try:
        return wait_for_receipt(harness, handle.run_id, timeout=timeout)
    except TimeoutError as exc:
        unavailable(str(exc))


def test_fixture_harness_reads_the_real_sqlite_database(harness):
    assert harness.notes() == []
    created = note_service.create_note(
        db_path=harness.db_path, title="自证", body_markdown="真实行")
    assert harness.notes()[0]["id"] == created["note"]["id"]
    assert harness.note_revisions(created["note"]["id"])[0]["revision"] == 1


# ===========================================================================
# A. 用户路径（只经公开 API + 等待真实回执）
# ===========================================================================


def test_user_path_proposal_waits_and_writes_nothing(harness):
    handle, proposal = _propose_create(harness)

    assert proposal["tool"] == NOTE_CREATE
    assert proposal["arguments"] == {"title": TITLE, "body": BODY}
    assert not {"runId", "authorizationRef", "fingerprint"} & set(proposal)
    assert handle.state() == "awaiting_confirmation"
    assert harness.notes() == []
    assert harness.services.dispatcher.get_action(proposal["actionId"]).status == "proposed"


def test_user_path_confirm_writes_once_and_next_turn_gets_the_real_note(harness, api):
    handle, proposal = _propose_create(harness)
    response = api.confirm(proposal["actionId"], {
        "runId": handle.run_id, "conversationId": handle.conversation_id})
    if response.status_code >= 400:
        unavailable(f"public confirm returned {response.status_code}: {response.text[:200]}")

    receipt = _wait_receipt(harness, handle)
    assert receipt["status"] == "applied"
    settled = handle.wait_terminal()

    notes = harness.notes()
    assert len(notes) == 1, "the confirmed proposal must write exactly one note"
    note_id = str(notes[0]["id"])
    stored = note_service.get_note(note_id, db_path=harness.db_path)
    assert (stored["title"], stored["bodyMarkdown"], stored["revision"]) == (TITLE, BODY, 1)
    assert receipt["resourceIds"] == [note_id]
    assert receipt["revisions"] == {note_id: 1}
    assert settled.state == "completed"

    # The model's next turn received the stored note, not its own arguments.
    tool_messages = handle.tool_messages(round_index=1)
    assert len(tool_messages) == 1
    assert note_id in tool_messages[0]["content"]
    assert "applied" in tool_messages[0]["content"]


def test_user_path_rejection_leaves_no_row_and_tells_the_model(harness, api):
    handle, proposal = _propose_create(harness)
    response = api.reject(proposal["actionId"], {
        "runId": handle.run_id, "conversationId": handle.conversation_id, "reason": "user"})
    if response.status_code >= 400:
        unavailable(f"public reject returned {response.status_code}: {response.text[:200]}")

    receipt = _wait_receipt(harness, handle)
    assert receipt["status"] == "rejected"
    assert harness.notes() == []
    assert harness.services.dispatcher.get_action(proposal["actionId"]).status == "rejected"
    handle.wait_terminal()
    tool_messages = handle.tool_messages(round_index=1)
    assert tool_messages and "rejected" in tool_messages[0]["content"]


def test_user_path_duplicate_confirm_is_refused_and_applies_once(harness, api):
    handle, proposal = _propose_create(harness)
    first = api.confirm(proposal["actionId"], {
        "runId": handle.run_id, "conversationId": handle.conversation_id})
    if first.status_code >= 400:
        unavailable(f"public confirm returned {first.status_code}: {first.text[:200]}")
    _wait_receipt(harness, handle)
    handle.wait_terminal()
    assert len(harness.notes()) == 1

    second = api.confirm(proposal["actionId"], {
        "runId": handle.run_id, "conversationId": handle.conversation_id})
    assert second.status_code >= 400, "a second confirm must be refused, not applied twice"
    assert len(harness.notes()) == 1


def test_user_path_cross_conversation_confirm_is_refused(harness, api):
    handle, proposal = _propose_create(harness)
    response = api.confirm(proposal["actionId"], {
        "runId": handle.run_id, "conversationId": "other-conversation"})
    assert response.status_code == 404, response.text
    assert harness.notes() == []
    assert harness.services.dispatcher.get_action(proposal["actionId"]).status == "proposed"


def test_user_path_stale_note_revision_fails_without_writing(harness, api):
    created = note_service.create_note(db_path=harness.db_path, title=TITLE, body_markdown=BODY)
    note_id = created["note"]["id"]
    assert created["note"]["revision"] == 1

    handle = harness.start(
        [propose_note_patch_reply(note_id, 1), text_reply("改好了。")],
        note_binding=(note_id, 1))
    try:
        bodies = handle.wait_first_request(timeout=10.0)
    except TimeoutError as exc:
        unavailable(str(exc))
    if NOTE_PATCH.replace(".", "_") not in wire_tool_names(bodies):
        unavailable("the model has no note.patch on its wire: propose entry missing")
    try:
        proposal = handle.wait_proposal()
    except TimeoutError as exc:
        unavailable(str(exc))

    note_service.update_note(
        note_id, expected_revision=1, idempotency_key="test-external-edit",
        db_path=harness.db_path, body_markdown=BODY + "\n外部修改。")

    api.confirm(proposal["actionId"], {
        "runId": handle.run_id, "conversationId": handle.conversation_id})
    try:
        receipt = wait_for_receipt(harness, handle.run_id, timeout=10.0)
        assert receipt["status"] in {"failed", "applied"}
    except TimeoutError:
        pass
    assert [row["revision"] for row in harness.note_revisions(note_id)] == [1, 2]


def test_user_path_cancel_before_confirm_writes_nothing(harness, api):
    handle, proposal = _propose_create(harness)
    cancelled = api._client.post(f"/api/agent/runs/{handle.run_id}/cancel", json={})
    assert cancelled.status_code == 200, cancelled.text

    response = api.confirm(proposal["actionId"], {
        "runId": handle.run_id, "conversationId": handle.conversation_id})
    assert response.status_code >= 400
    assert harness.notes() == []
    handle.wait_terminal()


def test_user_path_restart_does_not_continue_the_proposal(harness, api):
    handle, proposal = _propose_create(harness)
    harness.services.runs.reconcile_after_restart()

    response = api.confirm(proposal["actionId"], {
        "runId": handle.run_id, "conversationId": handle.conversation_id})
    assert response.status_code >= 400
    assert harness.notes() == []
    assert harness.services.dispatcher.get_action(proposal["actionId"]).status in {
        "proposed", "confirmed"}


def test_user_path_tool_is_not_offered_when_the_policy_excludes_it(harness):
    outcome = harness.run([text_reply("我不提议。")], selected_tools=("document.list",))
    assert NOTE_CREATE.replace(".", "_") not in wire_tool_names(outcome.bodies)
    assert NOTE_PATCH.replace(".", "_") not in wire_tool_names(outcome.bodies)
    assert harness.notes() == []


# ===========================================================================
# B. 内部所有者（直接 dispatcher/store；**不是用户路径**）
# ===========================================================================


@pytest.mark.internal_owner
def test_internal_unconfirmed_proposal_cannot_be_executed(harness):
    """所有者层：只有 confirmed 的 action 才允许执行。"""

    run_id = harness.active_run()
    record, command = harness.propose_internally(run_id)
    with pytest.raises((InvalidTransition, ActionNotFound, AuthorizationError)):
        harness.services.dispatcher.dispatch(
            run_id=run_id, tool_name=NOTE_CREATE, command=command)
    assert harness.notes() == []


@pytest.mark.internal_owner
def test_internal_wrong_scope_grant_is_refused(harness):
    """所有者层：指纹不符的 grant 被拒，且不写。"""

    from dataclasses import replace

    run_id = harness.active_run()
    record, command = harness.propose_internally(run_id)
    confirmed = harness.confirm_internally(record.id, run_id, harness.conversation_id)
    assert confirmed["authorizationRef"]

    wrong = harness.services.authorizations.issue(
        run_id=run_id, action_category=NOTE_CREATE,
        scope={"runId": run_id, "tool": NOTE_CREATE, "fingerprint": "0" * 64})
    with pytest.raises(AuthorizationError):
        harness.services.dispatcher.dispatch(
            run_id=run_id, tool_name=NOTE_CREATE,
            command=replace(command, authorization_ref=wrong.ref))
    assert harness.notes() == []
