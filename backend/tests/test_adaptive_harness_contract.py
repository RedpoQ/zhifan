"""#1024: Adaptive Harness fact layers and permission boundary contract.

Pure local: no model call, no network, no formal data. The tests pin the
contract document to its indexes, exercise the pure contract module, and read
real production owners (prompt, learning context, thread submission, hint state,
tool policy snapshot, teaching decision) to prove the layers stay separate and
Adaptive Harness cannot widen Legacy permissions.
"""

from __future__ import annotations

import ast
import json
from pathlib import Path

import pytest

from app.models.hint_state import hint_state_from_value
from app.services import goal_intent_service
from app.services.agent import (
    adaptive_harness_contract as contract,
    learning_context,
    prompt,
)
from app.services.agent.material_context import MaterialContext
from app.services.agent.policy_snapshot import (
    ToolPolicyReason,
    create_tool_policy_snapshot,
)
from app.services.agent.selection_context import VerifiedSelection
from app.services.agent.teaching_decision import (
    decide_from_learning_context,
    render_teaching_decision,
)
from app.services.agent.thread_submission import project_thread_submission
from app.services.agent.tools import (
    ToolCatalog,
    ToolGroup,
    ToolResult,
    ToolRisk,
    ToolSpec,
)
from app.storage.database import init_database

ROOT = Path(__file__).resolve().parents[2]
BACKEND = ROOT / "backend"
CONTRACT_DOC = (
    ROOT / "docs" / "architecture" / "ADAPTIVE_HARNESS_FACTS_AND_SAFETY_CONTRACT.md"
)
DOCS_INDEX = ROOT / "docs" / "README.md"
ARCHITECTURE_CONTRACT = ROOT / "docs" / "ARCHITECTURE_CONTRACT.md"
COACH_BOUNDARY = (
    ROOT / "docs" / "architecture" / "COACH_HARNESS_INSTRUCTION_BOUNDARY.md"
)
FACT_MATRIX = (
    ROOT / "docs" / "architecture" / "LEARNING_FACT_OWNERSHIP_MATRIX.md"
)
CONTRACT_MODULE = (
    BACKEND / "app" / "services" / "agent" / "adaptive_harness_contract.py"
)
ADAPTIVE_ENTRY_MODULE = (
    BACKEND / "app" / "services" / "agent" / "adaptive_teaching.py"
)
SNAPSHOT_AT = "2026-01-02T00:00:00+00:00"
TIMESTAMP = "2026-01-02T03:04:05+00:00"


def _read(path: Path) -> str:
    assert path.is_file(), f"missing contract artefact: {path}"
    return path.read_text(encoding="utf-8")


def _spec(name: str, *, risk: ToolRisk) -> ToolSpec:
    return ToolSpec(
        name=name,
        group=ToolGroup.NOTE,
        risk=risk,
        description="contract test tool",
        input_schema={"type": "object"},
        handler=lambda *_: ToolResult(payload={"ok": True}),
        requires_grant=risk is not ToolRisk.READ,
    )


def test_control_document_is_active_and_cross_linked() -> None:
    text = _read(CONTRACT_DOC)
    for phrase in (
        "`ACTIVE`",
        "来源",
        "时间范围",
        "未知",
        "用户原始请求",
        "用户自述",
        "模型历史输出",
        "程序学习证据",
        "未授权或未知",
        "教学判断",
        "执行权限",
        "不扩大 Legacy 权限",
        "ToolPolicySnapshot",
        "AuthorizationService",
        "ActionDispatcher",
        "正式学习记录",
        "复习排期",
        "NOT RUN",
    ):
        assert phrase in text, phrase
    for target in (
        "(COACH_HARNESS_INSTRUCTION_BOUNDARY.md)",
        "(LEARNING_FACT_OWNERSHIP_MATRIX.md)",
        "(../ARCHITECTURE_CONTRACT.md)",
        "(../LEARNING_EVALUATION_PROTOCOL.md)",
        "(../TEST_GATE.md)",
    ):
        assert target in text, target

    index = _read(DOCS_INDEX)
    row = next(
        line
        for line in index.splitlines()
        if "architecture/ADAPTIVE_HARNESS_FACTS_AND_SAFETY_CONTRACT.md" in line
    )
    assert "ACTIVE" in row
    assert "(ADAPTIVE_HARNESS_FACTS_AND_SAFETY_CONTRACT.md)" in _read(
        COACH_BOUNDARY
    )
    assert "(ADAPTIVE_HARNESS_FACTS_AND_SAFETY_CONTRACT.md)" in _read(FACT_MATRIX)
    assert "(architecture/ADAPTIVE_HARNESS_FACTS_AND_SAFETY_CONTRACT.md)" in _read(
        ARCHITECTURE_CONTRACT
    )


def test_contract_covers_every_domain_layer_and_existing_owner_module() -> None:
    assert {item.domain for item in contract.FACT_CONTRACT} == set(
        contract.FactDomain
    )
    assert {item.layer for item in contract.FACT_CONTRACT} == set(
        contract.FactLayer
    )
    required = {
        contract.FactDomain.CURRENT_REQUEST,
        contract.FactDomain.HISTORY_USER,
        contract.FactDomain.HISTORY_ASSISTANT,
        contract.FactDomain.MATERIAL,
        contract.FactDomain.SELECTION,
        contract.FactDomain.GOAL,
        contract.FactDomain.THREAD,
        contract.FactDomain.ANSWER,
        contract.FactDomain.HINT_VISIBILITY,
        contract.FactDomain.USER_REPORTED_STATE,
        contract.FactDomain.SYSTEM_JUDGED_STATE,
        contract.FactDomain.OBSERVED_STATE,
        contract.FactDomain.OBJECTIVE_EVIDENCE,
        contract.FactDomain.TEACHING_JUDGEMENT,
        contract.FactDomain.TOOL_POLICY,
        contract.FactDomain.UNAUTHORIZED_OR_UNKNOWN,
    }
    assert required <= {item.domain for item in contract.FACT_CONTRACT}
    for item in contract.FACT_CONTRACT:
        for value in (
            item.owner_module,
            item.owner_symbol,
            item.source,
            item.time_window,
            item.unknown_handling,
        ):
            assert value.strip(), item.domain
        module_path = BACKEND / (item.owner_module.replace(".", "/") + ".py")
        assert module_path.is_file(), item.owner_module
        symbol = item.owner_symbol.rsplit(".", 1)[-1]
        assert symbol in _read(module_path), (item.domain, symbol)


def test_fact_envelope_requires_source_window_state_and_matching_layer() -> None:
    missing = contract.request_fact("   ")
    assert missing.layer is contract.FactLayer.USER_REQUEST
    assert missing.state is contract.FactState.MISSING
    assert missing.missing == ("userInput",)
    assert missing.value is None
    assert missing.time_window == "current_turn"
    assert json.loads(json.dumps(missing.to_wire()))["domain"] == "current_request"

    ok = contract.request_fact("解释一下 DNS", received_at=TIMESTAMP)
    assert ok.state is contract.FactState.KNOWN
    assert ok.observed_at == TIMESTAMP

    with pytest.raises(ValueError):
        contract.FactEnvelope(
            domain=contract.FactDomain.CURRENT_REQUEST,
            layer=contract.FactLayer.TEACHING_JUDGEMENT,
            owner="owner",
            source="source",
            time_window="current_turn",
            state=contract.FactState.KNOWN,
        )
    with pytest.raises(ValueError):
        contract.FactEnvelope(
            domain=contract.FactDomain.CURRENT_REQUEST,
            layer=contract.FactLayer.USER_REQUEST,
            owner="owner",
            source="",
            time_window="current_turn",
            state=contract.FactState.KNOWN,
        )
    with pytest.raises(ValueError):
        contract.FactEnvelope(
            domain=contract.FactDomain.CURRENT_REQUEST,
            layer=contract.FactLayer.USER_REQUEST,
            owner="owner",
            source="source",
            time_window="",
            state=contract.FactState.KNOWN,
        )
    with pytest.raises(ValueError):
        contract.unauthorized_fact(
            source="policy_snapshot.unknown_tool",
            state=contract.FactState.KNOWN,
        )
    with pytest.raises(ValueError):
        contract.FactEnvelope(
            domain=contract.FactDomain.ANSWER,
            layer=contract.FactLayer.PROGRAM_EVIDENCE,
            owner="owner",
            source="source",
            time_window="attempt",
            state=contract.FactState.UNKNOWN,
            value="wrong",
        )


def test_layers_separate_real_learning_context_and_history_owners(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "learning.sqlite3"
    init_database(db_path)
    goal_intent_service.create_goal(
        db_path=db_path,
        goal_id="goal-adaptive",
        name="学习目标",
        goal_kind="open_learning",
        completion_criteria="能独立解释核心概念",
    )
    context = learning_context.resolve_learning_context(
        db_path=db_path,
        goal_id="goal-adaptive",
        snapshot_at=SNAPSHOT_AT,
    )
    wire = context.to_wire()
    envelopes = {
        item.domain: item
        for item in contract.learning_context_facts(wire, snapshot_at=SNAPSHOT_AT)
    }

    assert envelopes[contract.FactDomain.GOAL].layer is (
        contract.FactLayer.USER_SELF_REPORT
    )
    user_reported = envelopes[contract.FactDomain.USER_REPORTED_STATE]
    assert user_reported.layer is contract.FactLayer.USER_SELF_REPORT
    assert user_reported.observed_at == SNAPSHOT_AT
    assert "goal_intent_service" in user_reported.source
    system_judged = envelopes[contract.FactDomain.SYSTEM_JUDGED_STATE]
    assert system_judged.layer is contract.FactLayer.PROGRAM_EVIDENCE
    assert "goal_progress_service" in system_judged.source
    assert system_judged.observed_at == SNAPSHOT_AT
    assert envelopes[contract.FactDomain.OBSERVED_STATE].layer is (
        contract.FactLayer.PROGRAM_EVIDENCE
    )
    objective = envelopes[contract.FactDomain.OBJECTIVE_EVIDENCE]
    assert objective.state is contract.FactState.NOT_PROVIDED
    assert "objectiveVersionId" in objective.missing
    recall = envelopes[contract.FactDomain.RECALL]
    assert recall.layer is contract.FactLayer.CONTEXT_REFERENCE
    assert "not_evidence" in recall.limitations
    personal = envelopes[contract.FactDomain.PERSONAL_FACTS]
    assert personal.layer is contract.FactLayer.CONTEXT_REFERENCE
    assert "not_evidence" in personal.limitations
    for item in envelopes.values():
        assert item.owner and item.source and item.time_window

    history = [
        {"role": "user", "content": "旧问题"},
        {"role": "assistant", "content": "旧回答"},
    ]
    facts = contract.history_facts(
        history,
        omitted=2,
        truncated=True,
        has_older=True,
    )
    assert [item.domain for item in facts] == [
        contract.FactDomain.HISTORY_USER,
        contract.FactDomain.HISTORY_ASSISTANT,
    ]
    assert facts[0].layer is contract.FactLayer.USER_REQUEST
    assert facts[1].layer is contract.FactLayer.MODEL_HISTORY_OUTPUT
    for item in facts:
        assert "history_omitted:2" in item.limitations
        assert "history_truncated" in item.limitations
        assert "history_has_older" in item.limitations

    rendered = prompt.render_prompt(
        user_input="现在怎么做",
        history=history,
        history_omitted=2,
        history_truncated=True,
        history_has_older=True,
        learning_context=wire,
    )
    assert "用户（原始记录）：旧问题" in rendered
    assert "助手（模型先前输出，未经核实）：旧回答" in rendered
    question_block = f"\n\n{prompt.SECTION_QUESTION}\n现在怎么做"
    assert rendered.count(question_block) == 1
    assert rendered.endswith(f"{prompt.SECTION_QUESTION}\n现在怎么做")
    assert prompt.SECTION_STATE in rendered
    assert '"user_reported"' in rendered
    assert '"system_judged"' in rendered


def test_material_selection_thread_answer_and_hint_keep_windows_and_unknowns() -> None:
    material = MaterialContext(
        document_id="doc-1",
        learning_unit_id="unit-1",
        content_revision_id="rev-1",
        document_title="资料",
        unit_title="单元",
        excerpt="资料正文",
        char_count=4,
        truncated=True,
        unit_status="RESOLVED",
        limitations=("segment_read_only",),
        segment_index=1,
        segment_count=3,
        segment_char_start=0,
        segment_char_end=400,
        total_chars=1200,
    ).to_wire()
    selection = VerifiedSelection(
        document_id="doc-1",
        learning_unit_id="unit-1",
        content_revision_id="rev-1",
        document_title="资料",
        unit_title="单元",
        block_id="block-1",
        chunk_ids=("chunk-1",),
        page_number=None,
        location_type=None,
        section="第一节",
        char_start=2,
        char_end=5,
        quote="abc",
    ).to_wire()
    raw_submission = {
        "threadId": "thr-1",
        "challengeId": "challenge-1",
        "promptId": "prompt-1",
        "promptBody": "题目",
        "challengeState": "submitted",
        "submittedAt": TIMESTAMP,
        "answerText": "x" * 1300,
        "responseId": "response-1",
        "hintUsed": False,
        "hints": [],
        "formalJudgement": {"result": "wrong", "source": "app_judged"},
    }
    submission = project_thread_submission(raw_submission, thread_id="thr-1")
    assert submission is not None
    thread_wire = {
        "id": "thr-1",
        "revision": 3,
        "updatedAt": TIMESTAMP,
        "sourceState": "missing",
        "noteState": "missing",
        "omittedCheckpoints": 2,
        "submission": submission.to_wire(),
    }
    envelopes = contract.learning_context_facts(
        {"material": material, "selection": selection, "thread": thread_wire},
        snapshot_at=SNAPSHOT_AT,
    )
    by_domain: dict[contract.FactDomain, list[contract.FactEnvelope]] = {}
    for item in envelopes:
        by_domain.setdefault(item.domain, []).append(item)

    material_fact = by_domain[contract.FactDomain.MATERIAL][0]
    assert material_fact.layer is contract.FactLayer.CONTEXT_REFERENCE
    assert material_fact.state is contract.FactState.TRUNCATED
    assert "1/3" in material_fact.time_window
    assert "1200" in material_fact.time_window
    assert material_fact.window_start == "0"
    assert material_fact.window_end == "400"
    assert "excerpt_truncated" in material_fact.limitations
    assert "segment_read_only" in material_fact.limitations

    selection_fact = by_domain[contract.FactDomain.SELECTION][0]
    assert selection_fact.layer is contract.FactLayer.CONTEXT_REFERENCE
    assert "rev-1" in selection_fact.time_window
    assert "2-5" in selection_fact.time_window
    assert selection_fact.window_start == "2"

    thread_fact = by_domain[contract.FactDomain.THREAD][0]
    assert thread_fact.layer is contract.FactLayer.USER_SELF_REPORT
    assert thread_fact.time_window == "thread_revision:3"
    assert "sourceState:missing" in thread_fact.limitations
    assert "noteState:missing" in thread_fact.limitations
    assert "checkpoints_omitted:2" in thread_fact.limitations

    answer_fact = by_domain[contract.FactDomain.ANSWER][0]
    assert answer_fact.layer is contract.FactLayer.PROGRAM_EVIDENCE
    assert answer_fact.state is contract.FactState.KNOWN
    assert answer_fact.value == "wrong"
    assert answer_fact.observed_at == TIMESTAMP
    assert "answer_omitted:100" in answer_fact.limitations

    hint_env = by_domain[contract.FactDomain.HINT_VISIBILITY][0]
    assert hint_env.layer is contract.FactLayer.PROGRAM_EVIDENCE
    assert hint_env.state is contract.FactState.KNOWN
    assert hint_env.value == "not_recorded"
    assert "not_independence_proof" in hint_env.limitations

    unknown_submission = project_thread_submission(
        {key: value for key, value in raw_submission.items() if key != "hintUsed"},
        thread_id="thr-1",
    )
    assert unknown_submission is not None
    unknown_hint = contract.hint_fact(
        unknown_submission.hint_state, observed_at=TIMESTAMP
    )
    assert unknown_hint.state is contract.FactState.UNKNOWN
    assert unknown_hint.value != "not_recorded"

    empty = contract.learning_context_facts(
        {
            "material": {**material, "excerpt": ""},
            "thread": {"id": "thr-1", "revision": 1, "submission": None},
        },
        snapshot_at=SNAPSHOT_AT,
    )
    empty_by_domain = {item.domain: item for item in empty}
    assert empty_by_domain[contract.FactDomain.MATERIAL].state is (
        contract.FactState.MISSING
    )
    assert empty_by_domain[contract.FactDomain.ANSWER].state is (
        contract.FactState.NOT_PROVIDED
    )
    assert empty_by_domain[contract.FactDomain.ANSWER].missing == (
        "savedSubmission",
    )


def test_hint_three_way_and_attempt_missing_states_are_distinct() -> None:
    shown = contract.hint_fact(
        hint_state_from_value(True, source="test_source", scope={"kind": "test"})
    )
    not_recorded = contract.hint_fact(
        hint_state_from_value(False, source="test_source", scope={"kind": "test"})
    )
    unknown = contract.hint_fact(
        hint_state_from_value(None, source="test_source", scope={"kind": "test"})
    )
    assert (shown.value, not_recorded.value, unknown.value) == (
        "shown",
        "not_recorded",
        None,
    )
    assert unknown.state is contract.FactState.UNKNOWN
    assert not_recorded.state is contract.FactState.KNOWN
    assert shown.state is contract.FactState.KNOWN

    known = contract.attempt_fact(
        {
            "attemptId": "attempt-1",
            "result": "wrong",
            "occurredAt": TIMESTAMP,
            "source": "recentAttempts",
            "missing": [],
            "limitations": ["limit-a"],
        }
    )
    assert known.layer is contract.FactLayer.PROGRAM_EVIDENCE
    assert known.state is contract.FactState.KNOWN
    assert known.value == "wrong"
    assert known.observed_at == TIMESTAMP
    assert known.limitations == ("limit-a",)

    unknown_result = contract.attempt_fact(
        {
            "attemptId": "attempt-2",
            "result": "unknown",
            "occurredAt": TIMESTAMP,
            "source": "recentAttempts",
        }
    )
    assert unknown_result.state is contract.FactState.UNKNOWN
    assert unknown_result.value is None

    missing_row = contract.attempt_fact(
        {
            "attemptId": "attempt-3",
            "result": "wrong",
            "occurredAt": TIMESTAMP,
            "source": "recentAttempts",
            "missing": ["attemptRow"],
        }
    )
    assert missing_row.state is contract.FactState.MISSING
    assert "attemptRow" in missing_row.missing


def test_teaching_judgement_is_advisory_and_does_not_change_policy() -> None:
    catalog = ToolCatalog(
        [
            _spec("test.read", risk=ToolRisk.READ),
            _spec("test.write", risk=ToolRisk.WRITE),
        ]
    )
    legacy = create_tool_policy_snapshot(
        catalog,
        selected_tools=("test.read",),
        source="legacy_run_creation",
    )
    adaptive_same = create_tool_policy_snapshot(
        catalog,
        selected_tools=("test.read",),
        source="adaptive_candidate",
    )
    contract.require_no_permission_widening(legacy, adaptive_same)

    decision = decide_from_learning_context(None, learner_message="先暂停一下")
    assert decision.control.read_only is True
    rendered = render_teaching_decision(decision)
    assert "本轮只读：本轮不写入学习记录" in rendered
    assert "control.read_only" in contract.ADVISORY_ONLY_FIELDS
    assert legacy.allowed_tools == frozenset({"test.read"})
    assert "test.write" not in adaptive_same.allowed_tools
    assert contract.permission_fact(legacy).layer is (
        contract.FactLayer.EXECUTION_PERMISSION
    )
    assert contract.teaching_judgement_fact().layer is (
        contract.FactLayer.TEACHING_JUDGEMENT
    )

    widened = create_tool_policy_snapshot(
        catalog,
        selected_tools=("test.read", "test.write"),
        source="adaptive_candidate",
    )
    with pytest.raises(contract.AdaptiveHarnessContractError):
        contract.require_no_permission_widening(legacy, widened)


def test_permission_contract_rejects_scope_widening_and_reuses_owners() -> None:
    material = MaterialContext(
        document_id="doc-a",
        learning_unit_id="unit-a",
        content_revision_id="rev-a",
        document_title="A",
        unit_title="A",
        excerpt="text",
        char_count=4,
        truncated=False,
        unit_status="RESOLVED",
        fingerprint="fp",
    )
    catalog = ToolCatalog(
        [
            _spec("document.read_unit", risk=ToolRisk.READ),
        ]
    )
    legacy_local = create_tool_policy_snapshot(
        catalog,
        selected_tools=("document.read_unit",),
        source="legacy",
        runtime_kind="native",
        authorized_material=material,
    )
    adaptive_local = create_tool_policy_snapshot(
        catalog,
        selected_tools=("document.read_unit",),
        source="adaptive",
        runtime_kind="native",
        authorized_material=material,
    )
    contract.require_no_permission_widening(legacy_local, adaptive_local)

    adaptive_global = create_tool_policy_snapshot(
        catalog,
        selected_tools=("document.read_unit",),
        source="adaptive",
        runtime_kind="native",
        authorized_global_scope=True,
    )
    with pytest.raises(contract.AdaptiveHarnessContractError):
        contract.require_no_permission_widening(legacy_local, adaptive_global)

    other_material = MaterialContext(
        document_id="doc-b",
        learning_unit_id="unit-b",
        content_revision_id="rev-b",
        document_title="B",
        unit_title="B",
        excerpt="other",
        char_count=5,
        truncated=False,
        unit_status="RESOLVED",
        fingerprint="fp-b",
    )
    adaptive_other = create_tool_policy_snapshot(
        catalog,
        selected_tools=("document.read_unit",),
        source="adaptive",
        runtime_kind="native",
        authorized_material=other_material,
    )
    with pytest.raises(contract.AdaptiveHarnessContractError):
        contract.require_no_permission_widening(legacy_local, adaptive_other)

    unknown_tool = legacy_local.decision_for("not.in.catalog")
    assert unknown_tool.allowed is False
    assert unknown_tool.reason is ToolPolicyReason.UNKNOWN_TOOL
    denied = contract.unauthorized_fact(
        source="policy_snapshot.unknown_tool",
        state=contract.FactState.NOT_AUTHORIZED,
        missing=("tool",),
    )
    assert denied.layer is contract.FactLayer.UNAUTHORIZED_OR_UNKNOWN
    assert denied.state is contract.FactState.NOT_AUTHORIZED

    doc = _read(CONTRACT_DOC)
    for filename in (
        "policy_snapshot.py",
        "authorization.py",
        "action_dispatcher.py",
        "agent_store.py",
        "answer_service.py",
        "evidence_aggregation_service.py",
        "release_projection_service.py",
        "fsrs_card_service.py",
        "review_session_service.py",
    ):
        assert filename in doc, filename

    for key, (module, symbol) in contract.PERMISSION_OWNERS.items():
        path = BACKEND / (module.replace(".", "/") + ".py")
        assert path.is_file(), key
        assert symbol.rsplit(".", 1)[-1] in _read(path), key


def test_contract_module_is_pure_and_only_adaptive_entry_imports_it() -> None:
    source = _read(CONTRACT_MODULE)
    tree = ast.parse(source)
    runtime_imports: list[str] = []
    for node in tree.body:
        if isinstance(node, ast.Import):
            runtime_imports.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            if node.module == "typing" and any(
                alias.name == "TYPE_CHECKING" for alias in node.names
            ):
                continue
            runtime_imports.append(node.module or "")
    assert set(runtime_imports) <= {
        "__future__",
        "collections.abc",
        "dataclasses",
        "enum",
    }
    for forbidden in ("sqlite3", "httpx", "INSERT", "UPDATE", "DELETE"):
        assert forbidden not in source, forbidden
    assert ADAPTIVE_ENTRY_MODULE.is_file()

    importers: list[Path] = []
    for path in sorted((BACKEND / "app").rglob("*.py")):
        if path == CONTRACT_MODULE:
            continue
        if "adaptive_harness_contract" in _read(path):
            importers.append(path)
    assert importers == [ADAPTIVE_ENTRY_MODULE]
    for path in (
        BACKEND / "app" / "services" / "agent" / "prompt.py",
        BACKEND / "app" / "services" / "agent" / "teaching_decision.py",
    ):
        assert "adaptive_harness_contract" not in _read(path), path


def test_adaptive_entry_keeps_the_json_explainer_contract_out_of_markdown() -> None:
    source = _read(ADAPTIVE_ENTRY_MODULE)
    assert "explainer_visualization_plan" not in source
    assert "VISUALIZATION_PROMPT" not in source
    tree = ast.parse(source)
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            imported.add(node.module or "")
    assert "app.services.explainer_visualization_plan" not in imported
