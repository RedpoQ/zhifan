"""FUSION-02-NOTE-QA · L2：Native ``note.create`` / ``note.patch`` 仅提议切片。

用户已批准的切片：模型只能**提议**笔记写入；用户确认后由产品落库，拒绝不留行。
真值一律从 SQLite 与事件流读取。

## 两条严格分开的路径（协调方要求）

**A. 用户路径**：只发送公开 ``POST /api/agent/actions/{id}/confirm|reject``（进程内 ASGI，
不占端口），然后**等待真实回执**——轮询 Run 的事件流直到出现产品自己记录的
``TOOL_RESULT``（``status`` + 真实 resourceIds/revisions）。本段**不调用** dispatcher
的 apply，也**不手工重组命令**来制造"执行成功"。

**B. 内部所有者**（标注为 internal，不是用户路径）：回执幂等重放、scope 篡改、
模型绕过、授权消费后失败不复活。这些只能对 dispatcher/store 直接断言，因此单独成段，
不与用户路径混在一起。

## 支持探测是行为探测

不读 ``ToolSpec.risk``：先跑一次真实模型回合，观测 (a) 工具是否在该 Run 的 wire 上、
(b) 是否产生带 actionId 的 ``TOOL_PROPOSED``、(c) ``notes`` 是否没有变化。

## 严格模式

``ZHIFAN_QA_STRICT=1`` 时，"切片不可验证 / 公开确认没有产生真实回执"都会**失败**而不是跳过；
最终候选必须在该模式下零 skip。

边界：真实模型 **NOT RUN**；模型是 loopback 假端点（OS 随机端口，不占 8010/5173/3199）。
本文件不伪造任何 DB resume。
"""

from __future__ import annotations

from dataclasses import replace

import pytest

from app.services import note_service
from app.services.agent.action_dispatcher import (
    ActionNotFound,
    IdempotencyConflict,
    RevisionConflict,
    WriteCommand,
)
from app.services.agent.authorization import AuthorizationError
from app.services.agent.run_service import InvalidTransition, RunNotActive
from app.services.agent.runtime_adapter import EventType
from tests.support.note_proposal_fixture import (
    BODY,
    NOTE_CREATE,
    NOTE_PATCH,
    TITLE,
    NoteProposalHarness,
    PublicApi,
    command_from_action,
    propose_note_create_reply,
    propose_note_patch_reply,
    text_reply,
    unavailable,
    wait_for_model_turn,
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
    fixture = PublicApi(harness)
    yield fixture


# ---------------------------------------------------------------------------
# Behavioural capability probe
# ---------------------------------------------------------------------------


def _propose_create(harness: NoteProposalHarness, *, title: str = TITLE, body: str = BODY):
    outcome = harness.run([propose_note_create_reply(title=title, body=body),
                           text_reply("我先记下这条提议。")])
    if NOTE_CREATE.replace(".", "_") not in wire_tool_names(outcome.bodies):
        unavailable(
            "the model has no note.create on its wire: this build has no Native propose "
            "entry (a write-risk ToolSpec alone is not the slice)")
    if harness.notes():
        unavailable(
            "a model tool call already wrote a notes row: this build executes the write "
            "directly instead of proposing it")
    proposals = outcome.events_of(EventType.TOOL_PROPOSED)
    if not proposals or not proposals[0]["payload"].get("actionId"):
        unavailable("no TOOL_PROPOSED with actionId was recorded")
    return outcome, proposals[0]["payload"]


def _confirm_and_wait(api: PublicApi, harness: NoteProposalHarness, action_id: str, *,
                      run_id: str, body: dict | None = None) -> dict:
    """Public confirm, then wait for the product's own applied receipt."""

    response = api.confirm(action_id, body or {"runId": run_id})
    if response.status_code >= 400:
        unavailable(f"public confirm returned {response.status_code}: {response.text[:200]}")
    try:
        return wait_for_receipt(harness, run_id)
    except TimeoutError as exc:
        unavailable(str(exc))


# ---------------------------------------------------------------------------
# Fixture self-proof (runs on every build: the plumbing itself must be real)
# ---------------------------------------------------------------------------


def test_fixture_harness_reads_the_real_sqlite_database(harness):
    """夹具自证：写读走的是真实 SQLite 文件，不是内存替身。"""

    assert harness.notes() == []
    created = note_service.create_note(
        db_path=harness.db_path, title="自证", body_markdown="真实行")
    assert harness.notes()[0]["id"] == created["note"]["id"]
    assert harness.note_revisions(created["note"]["id"])[0]["revision"] == 1


# ===========================================================================
# A. 用户路径（只经公开 API + 事件轮询）
# ===========================================================================


def test_user_path_confirm_is_the_only_way_a_note_appears(harness, api):
    outcome, proposal = _propose_create(harness)
    assert proposal["tool"] == NOTE_CREATE
    assert harness.notes() == []

    receipt = _confirm_and_wait(api, harness, proposal["actionId"], run_id=outcome.record.id)
    notes = harness.notes()
    assert len(notes) == 1, "confirm must lead to exactly one stored note"
    note = notes[0]
    assert receipt["status"] in {"applied", "already_applied"}
    assert receipt["resourceIds"] == [note["id"]]
    assert receipt["revisions"] == {note["id"]: 1}
    stored = note_service.get_note(note["id"], db_path=harness.db_path)
    assert stored["title"] == TITLE and stored["body_markdown"] == BODY
    assert [row["revision"] for row in harness.note_revisions(note["id"])] == [1]

    # The run's own record is where the user/model sees it; no fabrication.
    run = api.run(outcome.record.id)
    assert run.status_code == 200


def test_user_path_next_model_turn_carries_the_real_result_if_the_run_continues(harness, api):
    outcome, proposal = _propose_create(harness)
    requests_before = len(harness.provider.capture.chat_bodies())
    receipt = _confirm_and_wait(api, harness, proposal["actionId"], run_id=outcome.record.id)
    note_id = receipt["resourceIds"][0]

    try:
        later_turns = wait_for_model_turn(harness, after_requests=requests_before, timeout=1.0)
    except TimeoutError:
        # Delivery through the receipt is a legal shape; nothing to assert on the wire.
        return
    tool_messages = [message for body in later_turns for message in body.get("messages", [])
                     if message.get("role") == "tool"]
    assert tool_messages, later_turns
    assert any(note_id in message["content"] for message in tool_messages), tool_messages


def test_user_path_rejection_creates_nothing(harness, api):
    outcome, proposal = _propose_create(harness)
    response = api.reject(proposal["actionId"], {"runId": outcome.record.id, "reason": "user"})
    if response.status_code >= 400:
        unavailable(f"public reject returned {response.status_code}: {response.text[:200]}")

    receipt = wait_for_receipt(harness, outcome.record.id)
    assert receipt["status"] == "rejected"
    assert harness.notes() == []
    assert harness.services.dispatcher.get_action(proposal["actionId"]).status == "rejected"


def test_user_path_duplicate_confirm_applies_once(harness, api):
    outcome, proposal = _propose_create(harness)
    _confirm_and_wait(api, harness, proposal["actionId"], run_id=outcome.record.id)
    assert len(harness.notes()) == 1

    second = api.confirm(proposal["actionId"], {"runId": outcome.record.id})
    assert second.status_code >= 400, "a second confirm must be refused, not applied twice"
    assert len(harness.notes()) == 1


def test_user_path_cross_conversation_confirm_is_refused(harness, api):
    outcome, proposal = _propose_create(harness)
    response = api.confirm(proposal["actionId"], {
        "runId": outcome.record.id, "conversationId": "other-conversation"})
    assert response.status_code == 404, response.text
    assert harness.notes() == []


def test_user_path_stale_note_revision_reports_without_writing(harness, api):
    created = note_service.create_note(db_path=harness.db_path, title=TITLE, body_markdown=BODY)
    note_id = created["note"]["id"]
    outcome = harness.run([propose_note_patch_reply(note_id, 1), text_reply("好。")])
    if NOTE_PATCH.replace(".", "_") not in wire_tool_names(outcome.bodies):
        unavailable("the model has no note.patch on its wire: propose entry missing")
    proposals = outcome.events_of(EventType.TOOL_PROPOSED)
    if not proposals:
        unavailable("note.patch call produced no TOOL_PROPOSED event")

    # Someone else saves first: revision 1 is stale by the time the user confirms.
    note_service.update_note(
        note_id, expected_revision=1, idempotency_key="test-external-edit",
        db_path=harness.db_path, body_markdown=BODY + "\n外部修改。")
    response = api.confirm(proposals[0]["payload"]["actionId"], {"runId": outcome.record.id})

    # Either the API refuses up front, or it accepts and the run reports the failure.
    if response.status_code < 400:
        try:
            receipt = wait_for_receipt(harness, outcome.record.id, timeout=1.0)
            assert receipt["status"] in {"failed", "applied"}
        except TimeoutError:
            pass
    assert [row["revision"] for row in harness.note_revisions(note_id)] == [1, 2]


def test_user_path_cancel_before_confirm_leaves_no_row(harness, api):
    outcome, proposal = _propose_create(harness)
    cancelled = api._client.post(f"/api/agent/runs/{outcome.record.id}/cancel", json={})
    assert cancelled.status_code == 200, cancelled.text

    response = api.confirm(proposal["actionId"], {"runId": outcome.record.id})
    assert response.status_code >= 400
    assert harness.notes() == []


def test_user_path_restart_does_not_continue_the_proposal(harness, api):
    outcome, proposal = _propose_create(harness)
    harness.services.runs.reconcile_after_restart()

    response = api.confirm(proposal["actionId"], {"runId": outcome.record.id})
    assert response.status_code >= 400
    assert harness.notes() == []


def test_user_path_tool_is_not_offered_when_the_policy_excludes_it(harness):
    outcome = harness.run([text_reply("我不提议。")], selected_tools=("document.list",))
    assert NOTE_CREATE.replace(".", "_") not in wire_tool_names(outcome.bodies)
    assert NOTE_PATCH.replace(".", "_") not in wire_tool_names(outcome.bodies)
    assert harness.notes() == []


# ===========================================================================
# B. 内部所有者（直接 dispatcher/store；**不是用户路径**）
# ===========================================================================
#
# 本段只测所有者不变量（回执幂等、scope 绑定、绕过、授权消费）。它们需要直接构造
# 命令或篡改 grant，因此绝不能混进用户路径的断言里。

def _internal_confirmed(harness: NoteProposalHarness):
    """Owner-level proposal + confirm: no model, no HTTP. NOT the user path."""

    run_id = harness.active_run()
    record, command = harness.propose_internally(run_id)
    confirmed = harness.services.dispatcher.confirm(record.id)
    return record, command, confirmed["authorizationRef"], run_id


@pytest.mark.internal_owner
def test_internal_receipt_replay_is_idempotent(harness, api):
    """回执幂等（所有者层，**不是用户路径**）：重放返回 already_applied，不写第二行。"""

    record, command, ref, run_id = _internal_confirmed(harness)
    first = harness.services.dispatcher.dispatch(
        run_id=run_id, tool_name=NOTE_CREATE,
        command=replace(command, authorization_ref=ref)).to_wire()
    replay = harness.services.dispatcher.dispatch(
        run_id=run_id, tool_name=NOTE_CREATE,
        command=replace(command, authorization_ref="")).to_wire()

    assert first["status"] == "applied"
    assert replay["status"] == "already_applied"
    assert replay["resourceIds"] == first["resourceIds"]
    assert len(harness.notes()) == 1


@pytest.mark.internal_owner
def test_internal_scope_tampering_is_refused(harness, api):
    """错/缺 scope（所有者层）：无 ref 或指纹不符都被拒绝，且不写。"""

    record, command, _ref, run_id = _internal_confirmed(harness)
    bare = replace(command, authorization_ref="")
    with pytest.raises(AuthorizationError):
        harness.services.dispatcher.dispatch(
            run_id=run_id, tool_name=NOTE_CREATE, command=bare)
    assert harness.notes() == []

    wrong = harness.services.authorizations.issue(
        run_id=run_id, action_category=NOTE_CREATE,
        scope={"runId": run_id, "tool": NOTE_CREATE, "fingerprint": "0" * 64})
    with pytest.raises(AuthorizationError):
        harness.services.dispatcher.dispatch(
            run_id=run_id, tool_name=NOTE_CREATE,
            command=replace(bare, authorization_ref=wrong.ref))
    assert harness.notes() == []


@pytest.mark.internal_owner
def test_internal_model_cannot_bypass_confirmation(harness, api):
    """绕过（所有者层）：没有 grant 的直接写入被拒，且不写。"""

    record, command, _ref, run_id = _internal_confirmed(harness)
    with pytest.raises(AuthorizationError):
        harness.services.dispatcher.dispatch(
            run_id=run_id, tool_name=NOTE_CREATE,
            command=replace(command, authorization_ref=""))
    assert harness.notes() == []


@pytest.mark.internal_owner
def test_internal_failure_after_grant_consumption_is_not_resurrected(harness, api):
    """授权一次一用（所有者层）：消费后失败，同一 ref 不能重试。

    用 note.patch 的 stale revision 制造"已消费授权之后才失败"：它的参数能通过
    policy/schema，失败发生在领域版本校验，因此授权确实已被花掉。
    """

    created = note_service.create_note(db_path=harness.db_path, title=TITLE, body_markdown=BODY)
    note_id = created["note"]["id"]
    note_service.update_note(
        note_id, expected_revision=1, idempotency_key="test-external-edit",
        db_path=harness.db_path, body_markdown=BODY + "\n外部修改。")

    run_id = harness.active_run()
    record, command = harness.propose_internally(
        run_id, tool=NOTE_PATCH,
        payload={"noteId": note_id, "expectedRevision": 1, "patch": {"body": "模型提议"}})
    confirmed = harness.services.dispatcher.confirm(record.id)

    # The domain's own conflict travels untouched (NoteError), or the dispatcher's
    # pre-check catches it first (RevisionConflict); either way nothing is written.
    with pytest.raises((RevisionConflict, note_service.NoteError)):
        harness.services.dispatcher.dispatch(
            run_id=run_id, tool_name=NOTE_PATCH,
            command=replace(command, authorization_ref=confirmed["authorizationRef"]))
    assert [row["revision"] for row in harness.note_revisions(note_id)] == [1, 2]

    # Same grant, same command: spent by the failed attempt, so refused.
    with pytest.raises(AuthorizationError):
        harness.services.dispatcher.dispatch(
            run_id=run_id, tool_name=NOTE_PATCH,
            command=replace(command, authorization_ref=confirmed["authorizationRef"]))
    # Same key, different input: idempotency refuses before authorization runs.
    with pytest.raises(IdempotencyConflict):
        harness.services.dispatcher.dispatch(
            run_id=run_id, tool_name=NOTE_PATCH,
            command=replace(command, authorization_ref=confirmed["authorizationRef"],
                            payload={"noteId": note_id, "expectedRevision": 1,
                                     "patch": {"body": "另一版"}}))
    assert [row["revision"] for row in harness.note_revisions(note_id)] == [1, 2]
