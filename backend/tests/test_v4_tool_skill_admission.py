"""V4·1a A03-1 (#829): coach tool and skill admission across learning scopes.

The observable contract:

* freezing the full catalog for a DSH run allows exactly the tools of that
  learning scope (baseline 3 / 5 / 6 / 7 for none / global / thread /
  thread+material), keeps every unwired tool visible with its dependency reason,
  and refuses reads outside the frozen scope;
* the formal startup path publishes the routed skill candidates and hands the
  model only `skill` plus the MCP names of the allowed tools; the restricted
  review read tools are absent and refused, and a live note proposal can be
  confirmed, rejected, or cancelled without writing a note;
* the four packaged skills declare no required context facts, while a controlled
  sample proves candidate filtering reacts to a required fact and keeps the
  in-run model selection.

Counts are current observations, not a permanent policy: the identity and scope
semantics are what these tests pin.
"""

from __future__ import annotations

import io
import json
import queue
import threading
import time
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from app.services import note_service, study_thread_service
from app.services.agent import learning_context
from app.services.agent.skills import catalog as catalog_module
from app.services.agent.action_dispatcher import ActionDispatcher
from app.services.agent.authorization import AuthorizationService
from app.services.agent.dsh_launch import (
    DshRuntimeConfig,
    PatchInventory,
    RunResources,
    prepare_launch,
)
from app.services.agent.fake_runtime import FakeRuntime
from app.services.agent.prompt import build_prompt
from app.services.agent.learning_context import MaterialContext
from app.services.agent.learning_profile import (
    MCP_CONFIG_FILENAME,
    MODEL_TOOL_NAMES,
    McpRunConfig,
    materialize_learning_profile,
    mcp_public_tool_name,
)
from app.services.agent.mcp_stdio import McpStdioServer, exposed_name
from app.services.agent.policy_snapshot import (
    ATTEMPT_DETAIL_TOOL,
    ATTEMPT_SEARCH_TOOL,
    GRANT_FREE_WRITE_TOOL,
    THREAD_PRACTICE_TOOL,
    UNIT_READ_TOOL,
    LearningScopeKind,
    ToolPolicyReason,
    ToolPolicySnapshot,
    create_tool_policy_snapshot,
)
from app.services.agent.run_command import start_conversation_run
from app.services.agent.run_service import RunService
from app.services.agent.runtime_adapter import EventType
from app.services.agent.skills.catalog import CATALOG, spec_for
from app.services.agent.skills.loader import skill_body
from app.services.agent.skills.routing import (
    AGENT_SEMANTIC_SELECTION,
    IN_RUN_SELECTION,
    route_skill,
)
from app.services.agent.teaching import COMPATIBLE_SKILLS, TeachingMode
from app.services.agent.tools import (
    ToolContext,
    ToolRisk,
    build_default_catalog,
)
from app.services.agent_store_sqlite import build_store
from app.storage import database
from app.storage.database import init_database
from tests.agent_support import default_profile, make_services

TITLE = "循环不变量"
BODY = "保持 [lo, hi) 不变，退出时看 lo。"
DOCUMENT_ID = "doc-829"
REVISION = "rev-829"
UNIT_ID = f"{DOCUMENT_ID}-{REVISION}-lu-0001"
CHUNK_ID = "chunk-829"
TIMESTAMP = "2026-01-01T00:00:00+00:00"

BASE_TOOLS = frozenset({GRANT_FREE_WRITE_TOOL, "note.create", "note.patch"})
ATTEMPT_TOOLS = frozenset({ATTEMPT_SEARCH_TOOL, ATTEMPT_DETAIL_TOOL})
UNWIRED = {
    "note.link": "W4-04",
    "review.record_attempt": "W6-02",
}
#: Wired writes the DSH read-only boundary still excludes (A03 · #829).
DSH_EXCLUDED_WRITES = (
    "activity.record_external",
    "goal.create",
    "plan.propose",
    "plan.apply",
)
SCOPE_SPECS: dict[str, tuple[frozenset[str], LearningScopeKind, frozenset[str]]] = {
    "none": (BASE_TOOLS, LearningScopeKind.NONE, frozenset()),
    "global": (
        BASE_TOOLS | ATTEMPT_TOOLS,
        LearningScopeKind.GLOBAL,
        ATTEMPT_TOOLS,
    ),
    "thread": (
        BASE_TOOLS | ATTEMPT_TOOLS | {THREAD_PRACTICE_TOOL},
        LearningScopeKind.LOCAL,
        ATTEMPT_TOOLS | {THREAD_PRACTICE_TOOL},
    ),
    "thread+material": (
        BASE_TOOLS | ATTEMPT_TOOLS | {THREAD_PRACTICE_TOOL, UNIT_READ_TOOL},
        LearningScopeKind.LOCAL,
        ATTEMPT_TOOLS | {THREAD_PRACTICE_TOOL, UNIT_READ_TOOL},
    ),
}


@pytest.fixture(autouse=True)
def _patch_material_reader(monkeypatch: pytest.MonkeyPatch) -> None:
    """The material owner needs a parsed document; the policy path only needs a reading."""

    def fake_reading(document_id: str, unit_id: str, *, db_path: object) -> dict[str, object]:
        _ = db_path
        return {
            "documentId": document_id,
            "learningUnitId": unit_id,
            "contentRevisionId": "rev-1",
            "documentTitle": "排序笔记",
            "unitTitle": "二分查找",
            "status": "RESOLVED",
            "blocks": [{"id": "b1", "text": "二分查找每次把区间折半。", "sources": []}],
            "limitations": [],
        }

    monkeypatch.setattr(
        learning_context.document_reading, "read_learning_unit", fake_reading
    )


def _material() -> MaterialContext:
    return MaterialContext(
        document_id=DOCUMENT_ID,
        learning_unit_id=UNIT_ID,
        content_revision_id=REVISION,
        document_title="排序笔记",
        unit_title="二分查找",
        excerpt="二分查找每次把区间折半。",
        char_count=13,
        truncated=False,
        unit_status="active",
        fingerprint="f" * 64,
    )


def _scope_kwargs(scope: str) -> dict[str, object]:
    if scope == "none":
        return {}
    if scope == "global":
        return {"authorized_global_scope": True}
    if scope == "thread":
        return {"authorized_thread_id": "thread-829", "authorized_thread_revision": 2}
    if scope == "thread+material":
        return {
            "authorized_thread_id": "thread-829",
            "authorized_thread_revision": 2,
            "authorized_material": _material(),
        }
    raise AssertionError(scope)


def _scope_snapshot(scope: str) -> ToolPolicySnapshot:
    catalog = build_default_catalog()
    return create_tool_policy_snapshot(
        catalog,
        selected_tools=catalog.names(),
        source="full_catalog",
        runtime_kind="dsh",
        **_scope_kwargs(scope),
    )


# ---------------------------------------------------------------------------
# L1: baseline identity, scope refusal and unwired reasons
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("scope", tuple(SCOPE_SPECS))
def test_full_catalog_dsh_baseline_identity_and_reasons(scope: str) -> None:
    expected, kind, scoped_reads = SCOPE_SPECS[scope]
    snapshot = _scope_snapshot(scope)
    decisions = {decision.tool_name: decision for decision in snapshot.decisions}

    assert snapshot.authorized_learning_scope is kind
    assert snapshot.allowed_tools == expected
    assert len(snapshot.allowed_tools) == {
        "none": 3, "global": 5, "thread": 6, "thread+material": 7,
    }[scope]
    assert ToolPolicySnapshot.from_wire(snapshot.to_wire()).to_wire() == snapshot.to_wire()

    for name, depends_on in UNWIRED.items():
        decision = decisions[name]
        assert decision.allowed is False
        assert decision.reason is ToolPolicyReason.UNAVAILABLE
        assert decision.depends_on == depends_on

    for name in DSH_EXCLUDED_WRITES:
        decision = decisions[name]
        assert decision.allowed is False
        assert decision.reason is ToolPolicyReason.NOT_SELECTED
        assert decision.depends_on is None

    for read_tool in ("document.list", "document.chunk_sources", "document.search",
                      "review.queue", "review.task", UNIT_READ_TOOL, THREAD_PRACTICE_TOOL,
                      ATTEMPT_SEARCH_TOOL, ATTEMPT_DETAIL_TOOL):
        decision = decisions[read_tool]
        if read_tool in scoped_reads:
            assert decision.allowed is True
            assert decision.reason is ToolPolicyReason.ALLOWED
        else:
            assert decision.allowed is False
            assert decision.reason is ToolPolicyReason.OUTSIDE_READ_SCOPE

    for read_tool in ("document.list", "document.chunk_sources", "document.search",
                      "review.queue", "review.task"):
        assert decisions[read_tool].reason is ToolPolicyReason.OUTSIDE_READ_SCOPE


def test_scope_refuses_model_supplied_identity_and_foreign_history_filter() -> None:
    thread_material = _scope_snapshot("thread+material")
    assert thread_material.decision_for(
        UNIT_READ_TOOL,
        arguments={"documentId": DOCUMENT_ID, "unitId": UNIT_ID},
    ).allowed is True
    assert thread_material.decision_for(
        UNIT_READ_TOOL,
        arguments={"documentId": DOCUMENT_ID, "unitId": "other-unit"},
    ).reason is ToolPolicyReason.OUTSIDE_READ_SCOPE
    assert thread_material.decision_for(
        UNIT_READ_TOOL,
        arguments={"documentId": DOCUMENT_ID, "unitId": UNIT_ID, "extra": True},
    ).reason is ToolPolicyReason.OUTSIDE_READ_SCOPE
    assert thread_material.decision_for(
        THREAD_PRACTICE_TOOL, arguments={"threadId": "thread-829"},
    ).reason is ToolPolicyReason.OUTSIDE_READ_SCOPE

    thread_only = _scope_snapshot("thread")
    assert thread_only.decision_for(UNIT_READ_TOOL, arguments={
        "documentId": DOCUMENT_ID, "unitId": UNIT_ID,
    }).reason is ToolPolicyReason.OUTSIDE_READ_SCOPE
    assert thread_only.decision_for(THREAD_PRACTICE_TOOL, arguments={}).allowed is True

    global_scope = _scope_snapshot("global")
    assert global_scope.decision_for(THREAD_PRACTICE_TOOL, arguments={}).reason is (
        ToolPolicyReason.OUTSIDE_READ_SCOPE
    )
    assert global_scope.decision_for(UNIT_READ_TOOL, arguments={
        "documentId": DOCUMENT_ID, "unitId": UNIT_ID,
    }).reason is ToolPolicyReason.OUTSIDE_READ_SCOPE

    catalog = build_default_catalog()
    runtime = FakeRuntime(mode="hang")
    services, _store, _clock = make_services(runtime=runtime, catalog=catalog)
    record = services.runs.create_run(
        conversation_id="conv-829-foreign-filter",
        user_input="看看历史",
        runtime_kind="dsh",
        config=default_profile().snapshot(),
        selected_tools=catalog.names(),
        authorized_thread_id="thread-a",
        authorized_thread_revision=1,
    )
    services.runs.start_run(record.id, adapter=runtime)
    policy = services.runs.tool_policy_for(record.id)
    assert policy is not None
    from app.services.agent.tools import ToolNotAllowed

    with pytest.raises(ToolNotAllowed) as excinfo:
        services.dispatcher.execute_read(
            run_id=record.id,
            tool_name=ATTEMPT_SEARCH_TOOL,
            arguments={"threadId": "thread-b"},
            policy=policy,
        )
    assert excinfo.value.detail["reason"] == ToolPolicyReason.OUTSIDE_READ_SCOPE.value
    assert any(
        decision.tool_name == "review.task"
        and decision.reason is ToolPolicyReason.OUTSIDE_READ_SCOPE
        for decision in policy.decisions
    )


# ---------------------------------------------------------------------------
# L2: formal startup path, published skills, MCP surface, write proposals
# ---------------------------------------------------------------------------


class DshCapture(FakeRuntime):
    kind = "dsh"

    @property
    def supports_native_skills(self) -> bool:
        return True


def _seed_source_rows(db_path: Path) -> None:
    with database.get_connection(db_path) as conn:
        conn.execute(
            "INSERT INTO documents (id, title, file_name, file_path, page_count,"
            " status, created_at, updated_at, current_content_revision_id)"
            " VALUES (?,?,?,?,1,'ready',?,?,?)",
            (DOCUMENT_ID, "排序笔记", "sort.md", "/tmp/sort.md", TIMESTAMP, TIMESTAMP, "rev-1"),
        )
        conn.execute(
            "INSERT INTO learning_units (id, document_id, title, summary,"
            " key_points_json, difficulties_json, source_refs_json,"
            " content_revision_id, status, created_at, updated_at)"
            " VALUES (?,?,?,?,'[]','[]','[]',?, 'active',?,?)",
            (UNIT_ID, DOCUMENT_ID, "二分查找", "折半搜索", "rev-1", TIMESTAMP, TIMESTAMP),
        )
        conn.commit()


def _formal_launch(tmp_path: Path, scope: str):
    db_path = tmp_path / "index" / "zhifan.sqlite3"
    init_database(db_path)
    learning = None
    thread = None
    global_scope = False
    if scope in {"thread", "thread+material"}:
        if scope == "thread+material":
            _seed_source_rows(db_path)
            created = study_thread_service.create_thread(
                problem_statement="掌握二分查找",
                db_path=db_path,
                idempotency_key="thread-829-material",
                source={"documentId": DOCUMENT_ID, "learningUnitId": UNIT_ID},
            )
        else:
            created = study_thread_service.create_thread(
                problem_statement="掌握二分查找",
                db_path=db_path,
                idempotency_key="thread-829-only",
                source=None,
            )
        thread_id = created["bundle"]["thread"]["id"]
        learning = learning_context.resolve_learning_context(
            db_path=db_path, study_thread_id=thread_id
        )
        thread = learning.thread
    elif scope == "global":
        learning = learning_context.resolve_learning_context(
            db_path=db_path, global_scope=True
        )
        global_scope = True

    runtime = DshCapture(mode="hang")
    catalog = build_default_catalog()
    services, store, _clock = make_services(
        store=build_store(db_path),
        db_path=db_path,
        runtime=runtime,
        profile=default_profile(),
        catalog=catalog,
        confirmation_window_seconds=5.0,
    )
    record = start_conversation_run(
        services=services,
        adapter=runtime,
        conversation_id=None,
        user_input="讲讲二分查找",
        teaching_mode=TeachingMode.GUIDED.value,
        profile_id="profile-test",
        learning=learning,
        thread=thread,
        global_scope=global_scope,
    )
    request = runtime.start_requests[0]
    assets = materialize_learning_profile(tmp_path / "profile")
    plan = prepare_launch(
        DshRuntimeConfig(
            home_root=(tmp_path / "homes").resolve(),
            profile_root=assets.root,
            db_path=db_path,
        ),
        request,
        PatchInventory(()),
        (),
        RunResources(preparation=None, keep_home=False),
    )
    return services, store, record, request, plan, db_path


class _BlockingInput:
    def __init__(self) -> None:
        self._queue: queue.Queue[str] = queue.Queue()

    def push(self, text: str) -> None:
        self._queue.put(text)

    def close(self) -> None:
        self._queue.put("")

    def readline(self) -> str:
        return self._queue.get()


class _McpSession:
    def __init__(self, db_path: Path, home: Path, run_id: str) -> None:
        config = McpRunConfig.from_text(
            (home / MCP_CONFIG_FILENAME).read_text(encoding="utf-8")
        )
        catalog = build_default_catalog()
        store = build_store(db_path)
        runs = RunService(store, tool_catalog=catalog)
        dispatcher = ActionDispatcher(
            store=store,
            runs=runs,
            authorizations=AuthorizationService(store),
            catalog=catalog,
            context=ToolContext(db_path=db_path),
        )
        self.stdin = _BlockingInput()
        self.stdout = io.StringIO()
        self.log = io.StringIO()
        self.server = McpStdioServer(
            dispatcher=dispatcher,
            run_id=run_id,
            policy=config.policy,
            ready_path=None,
            catalog=catalog,
            stdin=self.stdin,  # type: ignore[arg-type]
            stdout=self.stdout,
            log=self.log,
            write_wait_seconds=2.0,
        )
        self._thread = threading.Thread(target=self.server.serve, daemon=True)

    def __enter__(self) -> "_McpSession":
        self._thread.start()
        return self

    def __exit__(self, *_exc: object) -> None:
        self.stdin.close()
        self._thread.join(timeout=5)
        self.server.close()

    def frames(self) -> list[dict[str, Any]]:
        return [
            json.loads(line) for line in self.stdout.getvalue().splitlines()
            if line.strip()
        ]

    def wait_frame(self, request_id: Any, timeout: float = 5.0) -> dict[str, Any]:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            for frame in self.frames():
                if frame.get("id") == request_id:
                    return frame
            time.sleep(0.01)
        raise AssertionError(
            f"no response for {request_id}: {self.frames()} log={self.log.getvalue()}"
        )

    def send(self, message: dict[str, Any]) -> None:
        self.stdin.push(json.dumps(message, ensure_ascii=False) + "\n")

    def call(
        self, request_id: Any, method: str, params: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        message: dict[str, Any] = {
            "jsonrpc": "2.0", "id": request_id, "method": method,
        }
        if params is not None:
            message["params"] = params
        self.send(message)
        return self.wait_frame(request_id)

    def notify(self, method: str, params: dict[str, Any] | None = None) -> None:
        message: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            message["params"] = params
        self.send(message)

    def initialize(self) -> dict[str, Any]:
        frame = self.call(1, "initialize", {"protocolVersion": "2025-06-18", "capabilities": {}})
        self.notify("notifications/initialized")
        return frame


@pytest.mark.parametrize("scope", tuple(SCOPE_SPECS))
def test_formal_launch_exposes_only_scope_tools_and_routed_skills(
    tmp_path: Path, scope: str
) -> None:
    expected_tools, _kind, _scoped = SCOPE_SPECS[scope]
    services, _store, record, request, plan, db_path = _formal_launch(tmp_path, scope)
    try:
        assert request.tool_policy is not None
        assert request.tool_policy.allowed_tools == expected_tools
        assert request.tool_names == tuple(sorted(expected_tools))
        assert plan.allowed_model_tools == frozenset(
            MODEL_TOOL_NAMES | {mcp_public_tool_name(name) for name in expected_tools}
        )
        assert plan.home is not None

        expected_skills = sorted(skill.value for skill in COMPATIBLE_SKILLS[TeachingMode.GUIDED])
        route = record.context["teaching"]["route"]
        assert route["semanticSelection"] == IN_RUN_SELECTION
        assert tuple(route["candidates"]) == tuple(expected_skills)
        expected_files = {f"{skill_id}.md" for skill_id in expected_skills} | {
            "openui-card-catalog.md", "learning-ui-selection.md",
        }
        assert {path.name for path in (plan.home / "skills").iterdir()} == expected_files
        for skill_id in expected_skills:
            published = (plan.home / "skills" / f"{skill_id}.md").read_text(encoding="utf-8")
            assert f"name: {skill_id}\n" in published
            assert skill_body(skill_id) in published
        persona = (plan.home / "zhifan-teaching.yaml").read_text(encoding="utf-8")
        prompt = build_prompt(request, published_skills=plan.published_skills)
        assert "openui-card-catalog" in prompt
        for skill_id in expected_skills:
            assert f"`{skill_id}`" in prompt
        assert "openui-card-catalog" not in persona
        assert "retrieval-practice" not in persona

        with _McpSession(db_path, plan.home, record.id) as mcp:
            mcp.initialize()
            listed = mcp.call(2, "tools/list")
            names = [tool["name"] for tool in listed["result"]["tools"]]
            assert names == sorted(exposed_name(name) for name in expected_tools)
            assert {"review_queue", "review_task"}.isdisjoint(names)

            for request_id, name, arguments in (
                (3, "review_queue", {"documentId": DOCUMENT_ID}),
                (4, "review_task", {"reviewTaskId": "task-829"}),
            ):
                denied = mcp.call(request_id, "tools/call", {
                    "name": name, "arguments": arguments,
                })
                assert denied["result"]["isError"] is True
                assert denied["result"]["structuredContent"]["error"]["reason"] == (
                    ToolPolicyReason.OUTSIDE_READ_SCOPE.value
                )
    finally:
        services.runs.cancel(record.id)


def _wait_for_state(runs: RunService, run_id: str, state: str, timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if str(runs.get_run(run_id).state) == state:
            return
        time.sleep(0.01)
    raise AssertionError(f"run never reached {state}: {runs.get_run(run_id).state}")


@pytest.mark.parametrize("decision", ["confirm", "reject", "cancel"])
def test_formal_launch_live_note_proposal_confirm_reject_cancel(
    tmp_path: Path, decision: str
) -> None:
    services, store, record, _request, plan, db_path = _formal_launch(tmp_path, "none")
    try:
        assert plan.home is not None
        with _McpSession(db_path, plan.home, record.id) as mcp:
            mcp.initialize()
            mcp.send({
                "jsonrpc": "2.0", "id": 11, "method": "tools/call",
                "params": {"name": "note_create", "arguments": {"title": TITLE, "body": BODY}},
            })
            _wait_for_state(services.runs, record.id, "awaiting_confirmation")
            action = store.find_action(
                run_id=record.id, idempotency_key=f"{record.id}:mcp:11"
            )
            assert action is not None and action.status == "proposed"
            assert note_service.list_notes(db_path=db_path)["total"] == 0

            if decision == "confirm":
                services.dispatcher.confirm(
                    action.id,
                    run_id=record.id,
                    conversation_id=record.conversation_id,
                )
                frame = mcp.wait_frame(11)
                assert frame["result"]["isError"] is False
                notes = note_service.list_notes(db_path=db_path)["items"]
                assert [(note["title"], note["bodyMarkdown"]) for note in notes] == [
                    (TITLE, BODY)
                ]
                assert store.get_action(action.id).status == "applied"
                results = [
                    event for event in store.list_events(record.id, after_seq=0, limit=200)
                    if str(event.type) == EventType.TOOL_RESULT
                ]
                assert results and results[-1].payload["status"] == "applied"
                assert results[-1].payload["actionId"] == action.id
            elif decision == "reject":
                services.dispatcher.reject(
                    action.id,
                    run_id=record.id,
                    conversation_id=record.conversation_id,
                )
                frame = mcp.wait_frame(11)
                assert frame["result"]["isError"] is True
                assert frame["result"]["structuredContent"]["error"]["status"] == "rejected"
                assert note_service.list_notes(db_path=db_path)["total"] == 0
                assert store.get_action(action.id).status == "rejected"
            else:
                mcp.notify("notifications/cancelled", {"requestId": 11, "reason": "user"})
                deadline = time.monotonic() + 5
                while time.monotonic() < deadline:
                    if store.get_action(action.id).status == "proposed" and not any(
                        worker.is_alive() for worker in mcp.server._workers  # noqa: SLF001
                    ):
                        break
                    time.sleep(0.01)
                assert not any(frame.get("id") == 11 for frame in mcp.frames())
                assert note_service.list_notes(db_path=db_path)["total"] == 0
                assert store.get_action(action.id).status == "proposed"
    finally:
        services.runs.cancel(record.id)


# ---------------------------------------------------------------------------
# L3: skill context facts and in-run selection
# ---------------------------------------------------------------------------


def test_existing_skills_declare_no_required_context_facts() -> None:
    for spec in CATALOG.values():
        assert spec.context_requires == (), spec.id


def test_required_context_fact_filters_candidates_and_keeps_in_run_selection(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sample = replace(
        spec_for("guided-explanation"),
        context_requires=("hasReliableEvidence",),
        excludes_when=(),
    )
    original = catalog_module.spec_for
    monkeypatch.setattr(
        "app.services.agent.skills.routing.spec_for",
        lambda skill_id: sample if skill_id == "guided-explanation" else original(skill_id),
    )
    compatible = frozenset({"guided-explanation"})

    absent = route_skill(
        mode=TeachingMode.GUIDED.value,
        learner_request="继续",
        facts={},
        compatible=compatible,
        agent_selects=True,
    )
    assert absent.candidates == ()
    assert absent.selected is None
    assert absent.semanticSelection == IN_RUN_SELECTION
    assert "excluded:guided-explanation:missing_context:hasReliableEvidence" in absent.basis
    assert "no_candidate_survived_filters" in absent.basis

    present = route_skill(
        mode=TeachingMode.GUIDED.value,
        learner_request="继续",
        facts={"hasReliableEvidence": True},
        compatible=compatible,
        agent_selects=True,
    )
    assert present.candidates == ("guided-explanation",)
    assert present.selected is None
    assert present.semanticSelection == IN_RUN_SELECTION
    assert present.versions == {"guided-explanation": CATALOG["guided-explanation"].version}
    assert not any(basis.startswith("excluded:") for basis in present.basis)

    deterministic = route_skill(
        mode=TeachingMode.GUIDED.value,
        learner_request="继续",
        facts={},
        compatible=compatible,
    )
    assert deterministic.semanticSelection == AGENT_SEMANTIC_SELECTION
    assert deterministic.selected is None
    assert deterministic.candidates == ()
