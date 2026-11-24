"""FUSION-02-NOTE-QA · L2：Native ``note.create`` / ``note.patch`` 仅提议切片。

用户已批准的切片：模型只能**提议**笔记写入；用户确认后由 dispatcher 消耗一次性授权、
在一个 SQLite 事务里落库；拒绝不留任何行。真值一律从数据库与事件流读取，不看返回值。

覆盖（本文件负责"跨层"部分，纯 dispatcher 机制由 backend 既有
``test_agent_action_dispatcher.py`` / ``test_agent_note_activity_tools.py`` 覆盖，不重复）：

1. 模型调用只产生提议：事件含 actionId、``notes`` 行数不变、action 状态 proposal；
2. 确认后才落库：notes + note_revisions 真实行，结果带真实 noteId/revision；
3. 原 Run 的下一回合拿到真实结果（事件 + 工具消息），而不是模型自己的参数；
4. 拒绝：零副作用，模型被告知被拒；
5. 重复确认竞争：只有一个生效，第二次拒绝，库里只有一行；
6. 丢响应重放：同一 idempotency key 返回 ``already_applied`` 与同一个 noteId；
7. 跨会话确认：``ActionNotFound``，不写；
8. 错/缺 scope：授权拒绝，不写；
9. stale 笔记版本：``REVISION_CONFLICT``，不写、不出新 revision；
10. 模型不能绕过：无授权的直接写入被拒；工具不在本次 policy 里时模型调用拿不到提议；
11. Runtime 中断/重启：取消或重启后确认被拒、不续写、不自动落库；
    授权消费后失败不复活（需要重新确认）。

边界：真实模型 **NOT RUN**（未授权，零费用）。模型是 loopback 假端点
（OS 随机端口，不占 8010/5173/3199）。本文件不伪造任何"DB resume"。

切片未落地时（本基线 cdd721c4 的 note 工具还不是 proposal-only），除"夹具自证"外的
用例外全部 skip 并写明原因；这些断言会在 backend 切片合入后真正执行。
"""

from __future__ import annotations

import pytest

from app.services import note_service
from app.services.agent.action_dispatcher import WriteCommand, fingerprint_of
from app.services.agent.authorization import AuthorizationError
from app.services.agent.run_service import InvalidTransition, RunNotActive
from app.services.agent.runtime_adapter import EventType
from app.services.agent.tools import build_default_catalog
from tests.support.note_proposal_fixture import (
    BODY,
    NOTE_CREATE,
    NOTE_PATCH,
    TITLE,
    NoteProposalHarness,
    note_slice_reason,
    propose_note_create_reply,
    propose_note_patch_reply,
    text_reply,
    wire_tool_names,
)

SLICE_REASON = note_slice_reason(build_default_catalog())
requires_slice = pytest.mark.skipif(
    bool(SLICE_REASON),
    reason=f"note proposal slice 未落地：{SLICE_REASON}",
)


class PendingInterface(RuntimeError):
    """The slice exists but the confirm→apply seam is not exposed to this test yet."""


@pytest.fixture()
def harness(tmp_path):
    harness = NoteProposalHarness(tmp_path)
    yield harness
    harness.close()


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


@requires_slice
def test_model_call_only_proposes_and_writes_nothing(harness):
    outcome = harness.run([propose_note_create_reply(), text_reply("我先记下这条提议。")])

    assert NOTE_CREATE.replace(".", "_") in wire_tool_names(outcome.bodies), \
        "proposal slice must advertise the tool to the model"
    proposals = outcome.events_of(EventType.TOOL_PROPOSED)
    assert len(proposals) == 1, outcome.events
    proposal = proposals[0]["payload"]
    assert proposal["tool"] == NOTE_CREATE
    assert proposal["actionId"]

    # No row, no revision: a proposal is not a write.
    assert harness.notes() == []
    record = harness.services.dispatcher.get_action(proposal["actionId"])
    assert record.status == "proposed"
    assert record.resource_ids == ()

    # The model is told it is a proposal, and is not handed a note id.
    tool_messages = outcome.tool_messages()
    assert tool_messages, outcome.bodies
    content = tool_messages[-1]["content"]
    assert proposal["actionId"] in content
    assert not any(row["id"] in content for row in harness.notes())


@requires_slice
def test_next_turn_carries_the_real_stored_result_not_the_arguments(harness):
    """确认后：同一 Run 的下一回合拿到真实 noteId/revision（事件 + 工具消息）。"""

    outcome = harness.run([propose_note_create_reply(), text_reply("好的。")])
    proposal = outcome.events_of(EventType.TOOL_PROPOSED)[0]["payload"]
    applied = _confirm_and_apply(harness, proposal)

    notes = harness.notes()
    assert len(notes) == 1
    note = notes[0]
    assert note["title"] == TITLE
    assert applied["resourceIds"] == [note["id"]]
    assert applied["revisions"] == {note["id"]: 1}

    # The applied result is the real one, and the arguments alone never produced it.
    assert note["id"] != proposal["actionId"]
    result_events = [event for event in outcome.events_of(EventType.TOOL_RESULT)
                     if event["payload"].get("status") == "applied"]
    assert result_events, outcome.events
    payload = result_events[-1]["payload"]
    assert payload["resourceIds"] == [note["id"]]
    assert payload["revisions"] == {note["id"]: 1}


# ---------------------------------------------------------------------------
# 4/5/6: rejection, duplicate confirmation, lost response
# ---------------------------------------------------------------------------


@requires_slice
def test_rejection_writes_nothing_and_is_reported(harness):
    outcome = harness.run([propose_note_create_reply(), text_reply("等你确认。")])
    proposal = outcome.events_of(EventType.TOOL_PROPOSED)[0]["payload"]

    harness.services.dispatcher.reject(proposal["actionId"], reason="user")
    assert harness.notes() == []
    assert harness.services.dispatcher.get_action(proposal["actionId"]).status == "rejected"
    rejected = [event for event in outcome.events_of(EventType.TOOL_RESULT)
                if event["payload"].get("status") == "rejected"]
    assert rejected, outcome.events


@requires_slice
def test_duplicate_confirmation_applies_once(harness):
    outcome = harness.run([propose_note_create_reply(), text_reply("好。")])
    proposal = outcome.events_of(EventType.TOOL_PROPOSED)[0]["payload"]

    first = harness.services.dispatcher.confirm(proposal["actionId"])
    assert first["authorizationRef"]
    with pytest.raises(InvalidTransition):
        harness.services.dispatcher.confirm(proposal["actionId"])

    _apply_with_grant(harness, proposal, first["authorizationRef"])
    assert len(harness.notes()) == 1
    # A second dispatch with the same key replays, never writes again.
    replayed = _apply_with_grant(harness, proposal, first["authorizationRef"], expect_replay=True)
    assert replayed["status"] in {"already_applied", "applied"}
    assert len(harness.notes()) == 1


@requires_slice
def test_lost_response_replays_to_the_same_note(harness):
    outcome = harness.run([propose_note_create_reply(), text_reply("好。")])
    proposal = outcome.events_of(EventType.TOOL_PROPOSED)[0]["payload"]
    confirmed = harness.services.dispatcher.confirm(proposal["actionId"])

    first = _apply_with_grant(harness, proposal, confirmed["authorizationRef"])
    replay = _apply_with_grant(harness, proposal, confirmed["authorizationRef"], expect_replay=True)
    assert replay["status"] == "already_applied"
    assert replay["resourceIds"] == first["resourceIds"]
    assert len(harness.notes()) == 1


# ---------------------------------------------------------------------------
# 7/8: who may confirm, with which scope
# ---------------------------------------------------------------------------


@requires_slice
def test_cross_conversation_confirmation_is_refused(harness):
    outcome = harness.run([propose_note_create_reply(), text_reply("好。")])
    proposal = outcome.events_of(EventType.TOOL_PROPOSED)[0]["payload"]

    from app.services.agent.action_dispatcher import ActionNotFound

    with pytest.raises(ActionNotFound):
        harness.services.dispatcher.confirm(
            proposal["actionId"], run_id=outcome.record.id, conversation_id="other-conversation")
    assert harness.notes() == []


@requires_slice
def test_wrong_or_missing_scope_is_refused_without_writing(harness):
    outcome = harness.run([propose_note_create_reply(), text_reply("好。")])
    proposal = outcome.events_of(EventType.TOOL_PROPOSED)[0]["payload"]
    confirmed = harness.services.dispatcher.confirm(proposal["actionId"])

    command = _command_for(proposal, authorization_ref="")
    from dataclasses import replace

    with pytest.raises(AuthorizationError):
        harness.services.dispatcher.dispatch(
            run_id=outcome.record.id, tool_name=NOTE_CREATE, command=command)
    assert harness.notes() == []

    # A scope bound to a different fingerprint is refused too.
    wrong = harness.services.authorizations.issue(
        run_id=outcome.record.id,
        action_category=NOTE_CREATE,
        scope={"runId": outcome.record.id, "tool": NOTE_CREATE, "fingerprint": "0" * 64},
    )
    with pytest.raises(AuthorizationError):
        harness.services.dispatcher.dispatch(
            run_id=outcome.record.id, tool_name=NOTE_CREATE,
            command=replace(command, authorization_ref=wrong.ref))
    assert harness.notes() == []
    assert confirmed["authorizationRef"] not in {"", None}


# ---------------------------------------------------------------------------
# 9: stale note revision
# ---------------------------------------------------------------------------


@requires_slice
def test_stale_note_revision_conflicts_and_writes_no_revision(harness):
    created = note_service.create_note(db_path=harness.db_path, title=TITLE, body_markdown=BODY)
    note_id = created["note"]["id"]
    assert created["note"]["revision"] == 1

    outcome = harness.run([propose_note_patch_reply(note_id, 1), text_reply("好。")])
    proposals = outcome.events_of(EventType.TOOL_PROPOSED)
    assert proposals and proposals[0]["payload"]["actionId"]
    proposal = proposals[0]["payload"]

    # Someone else saves first: revision 1 is now stale.
    note_service.patch_note(
        db_path=harness.db_path, note_id=note_id, expected_revision=1,
        body_markdown=BODY + "\n外部修改。")

    from app.services.agent.action_dispatcher import RevisionConflict

    with pytest.raises((RevisionConflict, AuthorizationError)):
        _confirm_and_apply(harness, proposal)
    revisions = harness.note_revisions(note_id)
    assert [row["revision"] for row in revisions] == [1, 2]


# ---------------------------------------------------------------------------
# 10: the model cannot bypass confirmation
# ---------------------------------------------------------------------------


@requires_slice
def test_model_cannot_bypass_confirmation(harness):
    outcome = harness.run([propose_note_create_reply(), text_reply("好。")])
    proposal = outcome.events_of(EventType.TOOL_PROPOSED)[0]["payload"]

    from dataclasses import replace

    command = _command_for(proposal, authorization_ref="")
    assert harness.notes() == []
    with pytest.raises(AuthorizationError):
        harness.services.dispatcher.dispatch(
            run_id=outcome.record.id, tool_name=NOTE_CREATE, command=replace(command))
    assert harness.notes() == []


@requires_slice
def test_tool_is_not_offered_when_the_policy_excludes_it(harness):
    outcome = harness.run(
        [text_reply("我不提议。")],
        selected_tools=("document.list",),
    )
    assert NOTE_CREATE.replace(".", "_") not in wire_tool_names(outcome.bodies)
    assert harness.notes() == []


# ---------------------------------------------------------------------------
# 11: interrupt / restart / failure after grant consumption
# ---------------------------------------------------------------------------


@requires_slice
def test_cancelled_run_cannot_be_confirmed_or_applied(harness):
    outcome = harness.run([propose_note_create_reply(), text_reply("好。")])
    proposal = outcome.events_of(EventType.TOOL_PROPOSED)[0]["payload"]
    harness.services.runs.cancel(outcome.record.id, reason="user")

    with pytest.raises((RunNotActive, InvalidTransition)):
        harness.services.dispatcher.confirm(proposal["actionId"])
    assert harness.notes() == []


@requires_slice
def test_restart_does_not_continue_the_proposal(harness):
    outcome = harness.run([propose_note_create_reply(), text_reply("好。")])
    proposal = outcome.events_of(EventType.TOOL_PROPOSED)[0]["payload"]

    # The product's own restart reconciliation; no DB resume is fabricated here.
    harness.services.runs.reconcile_after_restart()
    with pytest.raises((RunNotActive, InvalidTransition)):
        harness.services.dispatcher.confirm(proposal["actionId"])
    assert harness.notes() == []
    assert harness.services.dispatcher.get_action(proposal["actionId"]).status in {
        "proposed", "rejected"}


@requires_slice
def test_failure_after_grant_consumption_is_not_resurrected(harness):
    """授权一次一用：失败后同一 ref 不能重试，必须重新确认。"""

    outcome = harness.run([propose_note_create_reply(), text_reply("好。")])
    proposal = outcome.events_of(EventType.TOOL_PROPOSED)[0]["payload"]
    confirmed = harness.services.dispatcher.confirm(proposal["actionId"])

    # Burn the grant with a command whose payload fails domain validation.
    from dataclasses import replace

    command = _command_for(proposal, authorization_ref=confirmed["authorizationRef"])
    bad = replace(command, payload={"title": "", "body": ""})
    with pytest.raises(Exception):  # noqa: BLE001 - the domain's refusal shape
        harness.services.dispatcher.dispatch(
            run_id=outcome.record.id, tool_name=NOTE_CREATE, command=bad)
    assert harness.notes() == []
    # The same reference is spent: a correct retry is refused, not silently allowed.
    with pytest.raises(AuthorizationError):
        harness.services.dispatcher.dispatch(
            run_id=outcome.record.id, tool_name=NOTE_CREATE,
            command=replace(command, payload={"title": "第二次", "body": "重试"}))


# ---------------------------------------------------------------------------
# Seams the slice must expose for the two assertions above
# ---------------------------------------------------------------------------


def _command_for(proposal: dict, *, authorization_ref: str) -> WriteCommand:
    """Rebuild the dispatch command from what the proposal recorded.

    The slice records enough to re-dispatch the *same* command (same command id,
    idempotency key and payload); if it does not, the test skips instead of
    inventing a command the product would never issue.
    """

    command = proposal.get("command")
    if not isinstance(command, dict):
        raise PendingInterface(
            "proposal event carries no command (commandId/idempotencyKey/payload); "
            "confirm→dispatch seam not exposed yet")
    return WriteCommand(
        command_id=str(command["commandId"]),
        idempotency_key=str(command["idempotencyKey"]),
        payload=dict(command.get("payload") or {}),
        authorization_ref=authorization_ref,
    )


def _apply_with_grant(harness, proposal: dict, ref: str, *, expect_replay: bool = False) -> dict:
    try:
        command = _command_for(proposal, authorization_ref=ref)
    except PendingInterface as exc:
        pytest.skip(str(exc))
    if expect_replay:
        from dataclasses import replace

        command = replace(command, authorization_ref="")
    write = harness.services.dispatcher.dispatch(
        run_id=proposal.get("runId") or harness.services.dispatcher.get_action(
            proposal["actionId"]).run_id,
        tool_name=proposal.get("tool", NOTE_CREATE),
        command=command,
    )
    return write.to_wire()


def _confirm_and_apply(harness, proposal: dict) -> dict:
    confirmed = harness.services.dispatcher.confirm(proposal["actionId"])
    if confirmed.get("status") == "applied":  # a build where confirm applies directly
        return dict(confirmed)
    return _apply_with_grant(harness, proposal, confirmed["authorizationRef"])
