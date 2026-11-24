"""FUSION-02-NOTE-QA · Native wire 不变量（QA 独立覆盖文件）。

为什么单独一个文件：`test_qa_l2_runtime_wiring.py` 在组合时由 Backend 适配（新增两条
已批准的 proposal-only 条目）。QA 不再改同一个文件，避免两边重复改；这里用**独立**
断言钉住组合时唯一允许的 wire 变化，作为核对依据。

不变量（与版本无关，也不读 `ToolSpec.risk` 枚举）：

1. 模型 wire 边界只能来自该 Run 冻结的 policy（`activate_skill` 是唯一的 run-local
   例外，由 adapter 直接提供）；
2. wire 相对"该构建的基线表"只允许**增加两条**已批准条目：
   `note_create` / `note_patch`（大小写与分隔符按 adapter 的 wire 命名）；
3. 普通读工具断言不变：没有服务端确认的材料时**一个读工具都不上线**；
   有单元素材时只开 `document.read_unit`，list/search/chunk_sources/review.* 仍关闭；
4. 其余写工具（goal/plan/review.record_attempt/note.link/activity/note.create 之外的）
   永不上线。

"基线表"按版本探测：带 per-run 读授权的构建基线是 `{artifact_create}`，
更早的构建基线是 `_tool_definitions` 那个 7 项只读集合。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from app.services.agent.native_runtime import NativeOpenAIRuntime
from app.services.agent.runtime_adapter import RuntimeConfigSnapshot
from app.services.agent.tools import ToolContext, build_default_catalog
from app.storage import init_database
from tests.support import runtime_fixtures as fx
from tests.support.fake_openai_provider import FakeOpenAIProvider

APPROVED_PROPOSAL_WIRE = {"note_create", "note_patch"}
#: The read tools, declared here rather than derived from a shared constant: the
#: shared one legitimately grows with the approved proposal entries, and this
#: list must not.
READ_TOOL_WIRE = {
    "document_chunk_sources", "document_list", "document_read_unit",
    "document_search", "review_queue", "review_task",
}
#: Older builds (no per-run read authorization) exposed every read tool.
LEGACY_READ_WIRE = READ_TOOL_WIRE
FORBIDDEN_WRITE_WIRE = {
    "goal_create", "goal_apply", "plan_propose", "plan_apply",
    "review_record_attempt", "note_link", "activity_record_external",
}


def _run_agent(tmp_path: Path, *, material=None):
    db_path = tmp_path / "index" / "zhifan.sqlite3"
    init_database(db_path)
    catalog = build_default_catalog()
    provider = FakeOpenAIProvider()
    with provider:
        config = fx.snapshot(provider.base_url)
        runtime = NativeOpenAIRuntime(
            providers=fx.FakeCredentials(), catalog=catalog,
            context=ToolContext(db_path=db_path))
        _, _, settled = fx.start_run(
            runtime, db_path=db_path, config=config, catalog=catalog,
            authorized_material=material)
        assert settled.state == "completed", settled
        body = provider.capture.last_chat_body()
    assert isinstance(config, RuntimeConfigSnapshot)
    return settled, body


def _wire(body) -> set[str]:
    return {item["function"]["name"] for item in body.get("tools", [])}


def _policy(settled) -> tuple[set[str], dict[str, str]]:
    decisions = settled.config["toolPolicy"]["decisions"]
    allowed = {d["tool"] for d in decisions if d["allowed"]}
    reasons = {d["tool"]: d["reason"] for d in decisions}
    return allowed, reasons


def test_wire_grows_only_by_the_two_approved_proposal_entries(tmp_path: Path):
    settled, body = _run_agent(tmp_path)
    sent = _wire(body)
    allowed, _reasons = _policy(settled)
    allowed_wire = {name.replace(".", "_") for name in allowed}

    # 1. never outside the frozen policy (activate_skill is the declared exception).
    assert sent <= allowed_wire | {"activate_skill"}, sent - allowed_wire

    # 2. exactly the two approved additions on top of this build's baseline.
    base = {"artifact_create"} if fx.SUPPORTS_AUTHORIZED_MATERIAL else (
        {"artifact_create"} | LEGACY_READ_WIRE)
    assert sent - APPROVED_PROPOSAL_WIRE == base, (sorted(sent), sorted(base))

    # 3. ordinary read scope is unchanged.
    if fx.SUPPORTS_AUTHORIZED_MATERIAL:
        assert sent & LEGACY_READ_WIRE == set()
    else:
        assert sent & LEGACY_READ_WIRE == LEGACY_READ_WIRE

    # 4. no other write tool reaches the model.
    assert sent & FORBIDDEN_WRITE_WIRE == set()

    # 5. the proposal entries, if present, are schema-bearing tools (proposal needs
    #    a validateable argument set, not a bare name).
    for name in sorted(sent & APPROVED_PROPOSAL_WIRE):
        tool = next(item for item in body["tools"] if item["function"]["name"] == name)
        schema = tool["function"]["parameters"]
        assert schema["type"] == "object"
        assert tool["function"]["description"]


@pytest.mark.skipif(not fx.SUPPORTS_AUTHORIZED_MATERIAL,
                    reason="此版本没有 per-run 读授权")
def test_material_stamp_opens_only_one_read_and_no_extra_write(tmp_path: Path):
    settled, body = _run_agent(tmp_path, material=fx.material_context())
    sent = _wire(body)
    _allowed, reasons = _policy(settled)

    assert sent & LEGACY_READ_WIRE == {"document_read_unit"}
    for closed in ("document.list", "document.search", "document.chunk_sources",
                   "review.queue", "review.task"):
        assert reasons[closed] == "outside_read_scope", closed
    assert sent - APPROVED_PROPOSAL_WIRE == {"artifact_create", "document_read_unit"}
    assert sent & FORBIDDEN_WRITE_WIRE == set()
