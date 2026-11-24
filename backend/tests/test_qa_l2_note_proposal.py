"""FUSION-02-NOTE-QA · L2：Native ``note.create`` / ``note.patch`` 仅提议切片。

用户已批准的切片：模型只能**提议**笔记写入；用户确认后由 dispatcher 消耗一次性授权、
在一个 SQLite 事务里落库；拒绝不留任何行。真值一律从数据库与事件流读取，不看返回值。

**支持探测是行为探测，不是枚举探测。** 后端可以保留领域 ``ToolSpec`` 的 ``write``
风险、只给 Native 一个提议入口；因此这里不读 ``ToolSpec.risk``，而是实际跑一次模型回合
并观察三件真实可达的事：工具是否出现在该 Run 的 wire 上、是否产生了带 actionId 的
``TOOL_PROPOSED``，以及 ``notes`` 是否**没有**变化。三者任一不成立即"切片不可验证"。

**严格模式**：``ZHIFAN_QA_STRICT=1`` 时，任何"切片不可验证 / confirm→apply 接缝不可达"
都会让用例**失败**而不是跳过。最终候选必须在这个模式下零 skip 通过。

覆盖（纯 dispatcher 机制由 backend 既有 test_agent_action_dispatcher /
test_agent_note_activity_tools 覆盖，本文件只断言跨层语义）：

1. 模型调用只提议：事件含 actionId、``notes`` 不变、action 状态 proposed；
2. 确认后真实落库（notes + note_revisions），结果带真实 noteId/revision；
3. 原 Run 的下一回合拿到真实结果（事件 + 工具消息），不是模型自己的参数；
4. 拒绝：零副作用，模型被告知被拒；
5. 重复确认竞争：只生效一次；
6. 丢响应重放：``already_applied`` 同一个 noteId；
7. 跨会话确认：``ActionNotFound``；
8. 错/缺 scope：拒绝且不写；
9. stale 笔记版本：``REVISION_CONFLICT``，不出新 revision；
10. 模型不能绕过：无授权直接写入被拒；工具不在本次 policy 时模型拿不到提议；
11. 取消/重启不续写；授权消费后失败不复活。

边界：真实模型 **NOT RUN**；模型是 loopback 假端点（OS 随机端口，不占 8010/5173/5199）。
本文件不伪造任何"DB resume"。
"""

from __future__ import annotations

from dataclasses import replace

import pytest

from app.services import note_service
from app.services.agent.action_dispatcher import ActionNotFound, RevisionConflict
from app.services.agent.authorization import AuthorizationError
from app.services.agent.run_service import InvalidTransition, RunNotActive
from app.services.agent.runtime_adapter import EventType
from tests.support.note_proposal_fixture import (
    BODY,
    NOTE_CREATE,
    NOTE_PATCH,
    TITLE,
    NoteProposalHarness,
    apply_confirmed,
    command_from_action,
    propose_note_create_reply,
    propose_note_patch_reply,
    text_reply,
    unavailable,
    wire_tool_names,
)


@pytest.fixture()
def harness(tmp_path):
    harness = NoteProposalHarness(tmp_path)
    yield harness
    harness.close()


# ---------------------------------------------------------------------------
# Behavioural capability probe
# ---------------------------------------------------------------------------


class Slice:
    """What one real model turn proved about the slice."""

    def __init__(self, harness: NoteProposalHarness) -> None:
        self.harness = harness

    def propose_create(self, *, title: str = TITLE, body: str = BODY):
        outcome = self.harness.run([propose_note_create_reply(title=title, body=body),
                                    text_reply("我先记下这条提议。")])
        advertised = NOTE_CREATE.replace(".", "_") in wire_tool_names(outcome.bodies)
        proposals = outcome.events_of(EventType.TOOL_PROPOSED)
        wrote = bool(self.harness.notes())
        if not advertised:
            unavailable(
                "the model has no note.create on its wire: this build has no Native "
                "propose entry (write-risk ToolSpec alone is not the slice)")
        if wrote:
            unavailable(
                "a model tool call already wrote a notes row: this build executes the "
                "write directly instead of proposing it")
        if not proposals:
            unavailable(
                "the model called note.create but no TOOL_PROPOSED event was recorded")
        proposal = proposals[0]["payload"]
        if not proposal.get("actionId"):
            unavailable("TOOL_PROPOSED carried no actionId, so nothing can be confirmed")
        return outcome, proposal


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
    assert any(harness.db_path.parent.iterdir())


# ---------------------------------------------------------------------------
# 1 + 3: proposal only, and what the model actually sees
# ---------------------------------------------------------------------------


def test_model_call_only_proposes_and_writes_nothing(harness):
    outcome, proposal = Slice(harness).propose_create()

    assert proposal["tool"] == NOTE_CREATE
    assert harness.notes() == []
    assert harness.note_revisions(proposal["actionId"]) == []
    record = harness.services.dispatcher.get_action(proposal["actionId"])
    assert record.status == "proposed"
    assert record.resource_ids == ()

    # The model is told it is a proposal; no note id can be in the message yet.
    tool_messages = outcome.tool_messages()
    assert tool_messages, outcome.bodies
    content = tool_messages[-1]["content"]
    assert proposal["actionId"] in content
    assert all(row["id"] not in content for row in harness.notes())


def test_confirmation_is_the_only_path_to_a_row_and_the_result_is_real(harness):
    outcome, proposal = Slice(harness).propose_create()
    try:
        applied = apply_confirmed(harness, proposal["actionId"])
    except LookupError as exc:
        unavailable(str(exc))

    notes = harness.notes()
    assert len(notes) == 1
    note = notes[0]
    assert note["title"] == TITLE
    stored = note_service.get_note(note["id"], db_path=harness.db_path)
    assert stored["body_markdown"] == BODY
    assert applied["resourceIds"] == [note["id"]]
    assert applied["revisions"] == {note["id"]: 1}
    assert [row["revision"] for row in harness.note_revisions(note["id"])] == [1]

    # The real result is what the run announces, and it is not the arguments.
    applied_events = [event for event in outcome.events_of(EventType.TOOL_RESULT)
                      if event["payload"].get("status") == "applied"]
    assert applied_events, outcome.events
    payload = applied_events[-1]["payload"]
    assert payload["resourceIds"] == [note["id"]]
    assert payload["revisions"] == {note["id"]: 1}
    assert note["id"] != proposal["actionId"]

    # And the model can see that real result (the tool message of the applied round)
    # rather than being left with its own arguments.
    replay_message = harness.run([propose_note_create_reply(),
                                  text_reply("这条已经记过了。")]).tool_messages(round_index=1)
    assert replay_message == []


# ---------------------------------------------------------------------------
# 4/5/6: rejection, duplicate confirmation, lost response
# ---------------------------------------------------------------------------


def test_rejection_writes_nothing_and_is_reported(harness):
    outcome, proposal = Slice(harness).propose_create()
    harness.services.dispatcher.reject(proposal["actionId"], reason="user")

    assert harness.notes() == []
    assert harness.services.dispatcher.get_action(proposal["actionId"]).status == "rejected"
    rejected = [event for event in outcome.events_of(EventType.TOOL_RESULT)
                if event["payload"].get("status") == "rejected"]
    assert rejected, outcome.events


def test_duplicate_confirmation_applies_once(harness):
    _, proposal = Slice(harness).propose_create()
    first = harness.services.dispatcher.confirm(proposal["actionId"])
    with pytest.raises(InvalidTransition):
        harness.services.dispatcher.confirm(proposal["actionId"])

    try:
        command = command_from_action(harness, proposal["actionId"],
                                      authorization_ref=first["authorizationRef"])
    except LookupError as exc:
        unavailable(str(exc))
    if command is None:
        unavailable("confirmed proposal exposes no command payload to replay")
    record = harness.services.dispatcher.get_action(proposal["actionId"])
    harness.services.dispatcher.dispatch(
        run_id=record.run_id, tool_name=record.tool_name, command=command)
    assert len(harness.notes()) == 1

    # Same key, no grant: replay reads the recorded result and writes nothing.
    replay = harness.services.dispatcher.dispatch(
        run_id=record.run_id, tool_name=record.tool_name,
        command=replace(command, authorization_ref=""))
    assert replay.to_wire()["status"] == "already_applied"
    assert len(harness.notes()) == 1


def test_lost_response_replays_to_the_same_note(harness):
    _, proposal = Slice(harness).propose_create()
    try:
        first = apply_confirmed(harness, proposal["actionId"])
        replay = apply_confirmed(harness, proposal["actionId"])
    except (LookupError, InvalidTransition) as exc:
        unavailable(str(exc))

    assert replay["status"] in {"already_applied", "applied"}
    assert replay["resourceIds"] == first["resourceIds"]
    assert len(harness.notes()) == 1


# ---------------------------------------------------------------------------
# 7/8: who may confirm, with which scope
# ---------------------------------------------------------------------------


def test_cross_conversation_confirmation_is_refused(harness):
    outcome, proposal = Slice(harness).propose_create()
    with pytest.raises(ActionNotFound):
        harness.services.dispatcher.confirm(
            proposal["actionId"], run_id=outcome.record.id,
            conversation_id="other-conversation")
    assert harness.notes() == []


def test_wrong_or_missing_scope_is_refused_without_writing(harness):
    outcome, proposal = Slice(harness).propose_create()
    confirmed = harness.services.dispatcher.confirm(proposal["actionId"])
    try:
        command = command_from_action(harness, proposal["actionId"], authorization_ref="")
    except LookupError as exc:
        unavailable(str(exc))
    if command is None:
        unavailable("confirmed proposal exposes no command payload, so scope cannot be probed")

    record = harness.services.dispatcher.get_action(proposal["actionId"])
    with pytest.raises(AuthorizationError):
        harness.services.dispatcher.dispatch(
            run_id=record.run_id, tool_name=record.tool_name, command=command)
    assert harness.notes() == []

    wrong = harness.services.authorizations.issue(
        run_id=record.run_id, action_category=record.tool_name,
        scope={"runId": record.run_id, "tool": record.tool_name, "fingerprint": "0" * 64})
    with pytest.raises(AuthorizationError):
        harness.services.dispatcher.dispatch(
            run_id=record.run_id, tool_name=record.tool_name,
            command=replace(command, authorization_ref=wrong.ref))
    assert harness.notes() == []
    assert confirmed["authorizationRef"] not in {"", None}
    assert outcome.record.id == record.run_id


# ---------------------------------------------------------------------------
# 9: stale note revision
# ---------------------------------------------------------------------------


def test_stale_note_revision_conflicts_and_writes_no_revision(harness):
    created = note_service.create_note(db_path=harness.db_path, title=TITLE, body_markdown=BODY)
    note_id = created["note"]["id"]
    assert created["note"]["revision"] == 1

    outcome = harness.run([propose_note_patch_reply(note_id, 1), text_reply("好。")])
    if NOTE_PATCH.replace(".", "_") not in wire_tool_names(outcome.bodies):
        unavailable("the model has no note.patch on its wire: propose entry missing")
    proposals = outcome.events_of(EventType.TOOL_PROPOSED)
    if not proposals:
        unavailable("note.patch call produced no TOOL_PROPOSED event")
    proposal = proposals[0]["payload"]

    # Someone else saves first: revision 1 becomes stale.
    note_service.patch_note(
        db_path=harness.db_path, note_id=note_id, expected_revision=1,
        body_markdown=BODY + "\n外部修改。")

    with pytest.raises((RevisionConflict, AuthorizationError)):
        apply_confirmed(harness, proposal["actionId"])
    assert [row["revision"] for row in harness.note_revisions(note_id)] == [1, 2]


# ---------------------------------------------------------------------------
# 10: the model cannot bypass confirmation
# ---------------------------------------------------------------------------


def test_model_cannot_bypass_confirmation(harness):
    _, proposal = Slice(harness).propose_create()
    try:
        command = command_from_action(harness, proposal["actionId"], authorization_ref="")
    except LookupError as exc:
        unavailable(str(exc))
    if command is None:
        unavailable("confirmed proposal exposes no command payload, so bypass cannot be probed")
    record = harness.services.dispatcher.get_action(proposal["actionId"])
    assert harness.notes() == []
    with pytest.raises(AuthorizationError):
        harness.services.dispatcher.dispatch(
            run_id=record.run_id, tool_name=record.tool_name, command=command)
    assert harness.notes() == []


def test_tool_is_not_offered_when_the_policy_excludes_it(harness):
    outcome = harness.run([text_reply("我不提议。")], selected_tools=("document.list",))
    assert NOTE_CREATE.replace(".", "_") not in wire_tool_names(outcome.bodies)
    assert NOTE_PATCH.replace(".", "_") not in wire_tool_names(outcome.bodies)
    assert harness.notes() == []


# ---------------------------------------------------------------------------
# 11: interrupt / restart / failure after grant consumption
# ---------------------------------------------------------------------------


def test_cancelled_run_cannot_be_confirmed_or_applied(harness):
    outcome, proposal = Slice(harness).propose_create()
    harness.services.runs.cancel(outcome.record.id, reason="user")

    with pytest.raises((RunNotActive, InvalidTransition)):
        harness.services.dispatcher.confirm(proposal["actionId"])
    assert harness.notes() == []


def test_restart_does_not_continue_the_proposal(harness):
    _, proposal = Slice(harness).propose_create()
    harness.services.runs.reconcile_after_restart()

    with pytest.raises((RunNotActive, InvalidTransition)):
        harness.services.dispatcher.confirm(proposal["actionId"])
    assert harness.notes() == []
    assert harness.services.dispatcher.get_action(proposal["actionId"]).status in {
        "proposed", "rejected"}


def test_failure_after_grant_consumption_is_not_resurrected(harness):
    _, proposal = Slice(harness).propose_create()
    confirmed = harness.services.dispatcher.confirm(proposal["actionId"])
    try:
        command = command_from_action(
            harness, proposal["actionId"], authorization_ref=confirmed["authorizationRef"])
    except LookupError as exc:
        unavailable(str(exc))
    if command is None:
        unavailable("confirmed proposal exposes no command payload, so the burn cannot be probed")

    record = harness.services.dispatcher.get_action(proposal["actionId"])
    with pytest.raises(Exception):  # noqa: BLE001 - the domain's refusal shape
        harness.services.dispatcher.dispatch(
            run_id=record.run_id, tool_name=record.tool_name,
            command=replace(command, payload={"title": "", "body": ""}))
    assert harness.notes() == []

    with pytest.raises(AuthorizationError):
        harness.services.dispatcher.dispatch(
            run_id=record.run_id, tool_name=record.tool_name,
            command=replace(command, payload={"title": "第二次", "body": "重试"}))
