"""Capability routing adapter, explainer write-path integration and CSP guard."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import pytest

from app.services import (
    explainer_capability_routing as routing,
    explainer_document,
    interactive_explainer_service as explainer,
    model_access,
)
from app.services.explainer_demo_contract import DEMO_SHAPE_STEPS, DEMO_SHAPES
from app.services.explainer_demo_templates import render_steps_html
from app.services.explainer_visualization_plan import parse_visualization_plan
from app.services.visual_capability_routing import (
    DEFAULT_REGISTRY,
    VisualRequest,
)
from app.storage import database, init_database

DOC_ID = "doc-capability"
UNIT_ID = "doc-capability-rev1-lu-0001"

NEEDED_PLAN = {
    "needed": True,
    "type": "declarative_scene",
    "medium": "declarative_scene",
    "genre": "流程/机制",
    "rationale": "过程需要按步骤展示。",
    "learningIntent": "看懂状态如何变化。",
}

NOT_NEEDED_PLAN = {
    "needed": False,
    "type": "steps",
    "medium": "steps",
    "genre": "定义",
    "rationale": "纯定义用分步文字已足够。",
    "learningIntent": "理解术语含义。",
}

EXPECTED_SHAPE_CAPABILITY = {
    "steps": "explainer.steps",
    "mechanism": "explainer.mechanism",
    "param": "explainer.param_quadratic",
    "process": "explainer.generic_process",
    "trace": "explainer.generic_trace",
    "relation": "explainer.generic_relation",
    "vector": "explainer.generic_vector",
    "tree": "openui.diagram",
    "svg": "explainer.static_svg",
}

MCP_APPS_DEFAULT_CSP = (
    "default-src 'none'; script-src 'self' 'unsafe-inline'; "
    "style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
    "media-src 'self' data:; connect-src 'none';"
)
PINNED_EXPLAINER_CSP = (
    "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; "
    "img-src 'none'; connect-src 'none'; frame-src 'none'; base-uri 'none'; "
    "form-action 'none'"
)

MECHANISM_RESPONSE = {
    "title": "两次握手",
    "summaryMarkdown": "## 两次握手\n\n客户端发出请求，服务端确认。",
    "textAlternative": "客户端发出请求，服务端确认。",
    "complexity": "interactive",
    "visualization": NEEDED_PLAN,
    "steps": [
        {"label": "请求", "text": "客户端发出请求。", "page": None},
        {"label": "确认", "text": "服务端返回确认。", "page": None},
    ],
    "demo": {
        "shape": "mechanism",
        "participants": [
            {"id": "client", "name": "客户端"},
            {"id": "server", "name": "服务端"},
        ],
        "messages": [
            {"from": "client", "to": "server", "label": "请求"},
            {"from": "server", "to": "client", "label": "确认"},
        ],
        "states": [
            {"after": 1, "values": {"client": "等待", "server": "收到"}},
        ],
        "verdicts": [],
    },
}


def _csp_directives(policy: str) -> dict[str, frozenset[str]]:
    directives: dict[str, frozenset[str]] = {}
    for part in policy.split(";"):
        tokens = part.strip().split()
        if tokens:
            directives[tokens[0]] = frozenset(tokens[1:])
    return directives


def _allowed_sources(
    directives: dict[str, frozenset[str]], name: str
) -> frozenset[str]:
    raw = directives.get(name, directives.get("default-src", frozenset()))
    return frozenset() if raw == frozenset({"'none'"}) else raw


@pytest.mark.parametrize("demo_shape", DEMO_SHAPES)
def test_adapter_maps_every_existing_demo_shape_to_its_capability(
    demo_shape: str,
) -> None:
    outcome = routing.negotiate_explainer_visual(
        parse_visualization_plan(NEEDED_PLAN), demo_shape
    )
    assert outcome.applicable is True
    assert outcome.degraded is False
    assert outcome.fallback_reason is None
    assert outcome.decision is not None
    assert outcome.decision.capability_id == EXPECTED_SHAPE_CAPABILITY[demo_shape]
    assert outcome.decision.fallback_used is False
    assert outcome.decision.unmet_requirements == ()


@pytest.mark.parametrize("demo_shape", DEMO_SHAPES)
def test_needed_false_is_applicable_false_even_with_no_available_capability(
    demo_shape: str,
) -> None:
    outcome = routing.negotiate_explainer_visual(
        parse_visualization_plan(NOT_NEEDED_PLAN),
        demo_shape,
        available=frozenset(),
    )
    assert outcome.applicable is False
    assert outcome.degraded is False
    assert outcome.fallback_reason is None


def test_unknown_or_missing_demo_shape_does_not_degrade_legacy_answers() -> None:
    for demo_shape in (None, "unknown-shape"):
        outcome = routing.negotiate_explainer_visual(
            parse_visualization_plan(NEEDED_PLAN), demo_shape
        )
        assert outcome.applicable is False
        assert outcome.degraded is False
        assert outcome.fallback_reason is None


def test_adapter_reports_explicit_fallback_when_preferred_capability_missing() -> None:
    available = frozenset(
        capability.id
        for capability in DEFAULT_REGISTRY
        if capability.id != "explainer.param_quadratic"
    )
    outcome = routing.negotiate_explainer_visual(
        parse_visualization_plan(NEEDED_PLAN), "param", available=available
    )
    assert outcome.degraded is True
    assert outcome.fallback_reason == "capability:capability_unavailable"
    assert outcome.decision is not None
    assert outcome.decision.fallback_used is True
    assert outcome.decision.capability_id == "openui.markdown"
    assert outcome.decision.unmet_requirements == ("capability_unavailable",)


def test_adapter_maps_need_not_in_registry_to_capability_reason() -> None:
    outcome = routing.negotiate_visual_request(
        VisualRequest(need="circuit_dc_simulation", requires_interaction=True)
    )
    assert outcome.degraded is True
    assert outcome.fallback_reason == "capability:need_not_in_registry"
    assert outcome.decision is not None
    assert outcome.decision.unmet_requirements == ("need_not_in_registry",)
    assert outcome.decision.capability_id == "openui.markdown"


def test_adapter_maps_unmet_constraints_to_capability_reason() -> None:
    compute_mismatch = routing.negotiate_explainer_visual(
        parse_visualization_plan(NEEDED_PLAN),
        "mechanism",
        requires_deterministic_compute=True,
    )
    assert compute_mismatch.degraded is True
    assert compute_mismatch.fallback_reason == "capability:requires_deterministic_compute"
    assert compute_mismatch.decision is not None
    assert compute_mismatch.decision.unmet_requirements == (
        "requires_deterministic_compute",
    )

    submission_mismatch = routing.negotiate_explainer_visual(
        parse_visualization_plan(NEEDED_PLAN),
        "tree",
        requires_submission=True,
    )
    assert submission_mismatch.degraded is True
    assert submission_mismatch.fallback_reason == "capability:requires_submission"
    assert submission_mismatch.decision is not None
    assert submission_mismatch.decision.unmet_requirements == ("requires_submission",)


def test_adapter_is_subject_independent() -> None:
    outcomes = [
        routing.negotiate_explainer_visual(
            parse_visualization_plan(NEEDED_PLAN),
            "relation",
            subject_pack=pack,
        )
        for pack in ("math", "history", "electronics", "chemistry", "generic")
    ]
    decisions = [outcome.decision for outcome in outcomes]
    assert all(decision == decisions[0] for decision in decisions)
    assert all(outcome.fallback_reason is None for outcome in outcomes)


def test_apply_write_path_routing_is_pure_and_degrades_to_steps() -> None:
    data = {
        "title": "两次握手",
        "summaryMarkdown": "## 两次握手\n\n客户端发出请求，服务端确认。",
        "complexity": "interactive",
        "steps": MECHANISM_RESPONSE["steps"],
        "demo": MECHANISM_RESPONSE["demo"],
        "demoShape": "mechanism",
        "demoFallbackReason": None,
        "generic": None,
        "svg": None,
        "visualization": parse_visualization_plan(NEEDED_PLAN),
    }
    original = copy.deepcopy(data)
    result = routing.apply_write_path_routing(
        data, available=frozenset({"openui.markdown"})
    )
    assert data == original
    assert result is not data
    assert result["demoShape"] == DEMO_SHAPE_STEPS
    assert result["demo"] is None
    assert result["generic"] is None
    assert result["svg"] is None
    assert result["visualization"] is None
    assert result["demoFallbackReason"] == "capability:capability_unavailable"


def test_apply_write_path_routing_keeps_an_existing_degraded_reason() -> None:
    data = {
        "demoShape": DEMO_SHAPE_STEPS,
        "demoFallbackReason": "scene:process:steps",
        "visualization": None,
    }
    result = routing.apply_write_path_routing(data, available=frozenset())
    assert result == data


def test_explainer_csp_stays_at_least_as_strict_as_mcp_apps_default_baseline() -> None:
    policy = explainer_document.CONTENT_SECURITY_POLICY
    assert policy == PINNED_EXPLAINER_CSP
    ours = _csp_directives(policy)
    baseline = _csp_directives(MCP_APPS_DEFAULT_CSP)
    for directive in baseline:
        assert _allowed_sources(ours, directive) <= _allowed_sources(baseline, directive)
    for directive in ("frame-src", "base-uri", "form-action", "connect-src", "img-src"):
        assert ours[directive] == frozenset({"'none'"})
    html = render_steps_html(
        title="两次握手",
        summary="客户端发出请求，服务端确认。",
        steps=MECHANISM_RESPONSE["steps"],
        snapshot_template=explainer.SNAPSHOT_TEMPLATE,
    )
    meta = (
        '<meta http-equiv="Content-Security-Policy" '
        f'content="{explainer_document.CONTENT_SECURITY_POLICY}">'
    )
    assert html.count(meta) == 1


def _seed_unit(path: Path) -> None:
    init_database(path)
    with database.connection(path) as conn:
        conn.execute(
            "INSERT INTO documents (id, title, file_name, file_path, page_count,"
            " status, created_at, updated_at, current_content_revision_id)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                DOC_ID,
                "能力路由资料",
                "能力路由资料.md",
                "/tmp/能力路由资料.md",
                2,
                "ready",
                "t",
                "t",
                "rev1",
            ),
        )
        conn.execute(
            "INSERT INTO learning_units (id, document_id, title, summary,"
            " key_points_json, difficulties_json, source_refs_json,"
            " content_revision_id, status, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                UNIT_ID,
                DOC_ID,
                "两次握手",
                "客户端发出请求，服务端确认。",
                "[]",
                "[]",
                "[]",
                "rev1",
                "active",
                "t",
                "t",
            ),
        )


class FakeModel:
    def __init__(self, responses: list[dict[str, Any]]) -> None:
        self.responses = list(responses)

    def answer_with_context(self, **_kwargs: Any) -> str:
        response = (
            self.responses.pop(0) if len(self.responses) > 1 else self.responses[0]
        )
        return json.dumps(response, ensure_ascii=False)


def _stub_model(monkeypatch: pytest.MonkeyPatch, responses: list[dict[str, Any]]) -> None:
    model = FakeModel(responses)
    monkeypatch.setattr(
        model_access, "require_client", lambda **_kwargs: (model, "fake")
    )
    monkeypatch.setattr(
        model_access,
        "resolve",
        lambda: model_access.ModelAccess(ready=True, client=model, provenance="fake"),
    )


def _db_path(tmp_path: Path) -> Path:
    path = tmp_path / "data" / "index" / "zhifan.sqlite3"
    _seed_unit(path)
    return path


def test_needed_false_generation_does_not_report_capability_degradation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = _db_path(tmp_path)
    response = {
        "title": "术语定义",
        "summaryMarkdown": "## 术语定义\n\n这是纯定义。",
        "textAlternative": "这是纯定义。",
        "complexity": "static_card",
        "visualization": NOT_NEEDED_PLAN,
        "steps": [{"label": "定义", "text": "术语的含义。", "page": None}],
    }
    _stub_model(monkeypatch, [response])
    monkeypatch.setattr(routing, "WRITE_PATH_AVAILABLE", frozenset())
    result = explainer.get_or_generate_unit_explanation(
        learning_unit_id=UNIT_ID, db_path=db_path
    )
    assert result["status"] == "generated"
    assert result["demoShape"] == DEMO_SHAPE_STEPS
    assert result["demoFallbackReason"] is None
    document = result["artifact"]["document"]
    assert document["demoFallbackReason"] is None
    assert document["visualization"]["needed"] is False
    explainer.validate_explainer_document(document)


def test_legacy_model_answer_without_visualization_plan_still_generates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = _db_path(tmp_path)
    response = {
        "title": "旧格式讲解",
        "summaryMarkdown": "## 旧格式讲解\n\n按步骤阅读。",
        "complexity": "static_card",
        "steps": [{"label": "要点", "text": "按步骤阅读。", "page": None}],
    }
    _stub_model(monkeypatch, [response])
    result = explainer.get_or_generate_unit_explanation(
        learning_unit_id=UNIT_ID, db_path=db_path
    )
    assert result["status"] == "generated"
    assert result["demoShape"] == DEMO_SHAPE_STEPS
    assert result["demoFallbackReason"] is None
    assert result["artifact"]["document"]["visualization"] is None
    stored = explainer.get_unit_explanation(
        learning_unit_id=UNIT_ID, db_path=db_path
    )
    assert stored["status"] == "cache_hit"
    assert stored["demoFallbackReason"] is None


def test_unavailable_capability_writes_capability_reason_and_keeps_cache(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = _db_path(tmp_path)
    _stub_model(monkeypatch, [MECHANISM_RESPONSE])
    available = frozenset(
        capability.id
        for capability in DEFAULT_REGISTRY
        if capability.id not in {"explainer.mechanism", "explainer.generic_process"}
    )
    monkeypatch.setattr(routing, "WRITE_PATH_AVAILABLE", available)
    result = explainer.get_or_generate_unit_explanation(
        learning_unit_id=UNIT_ID, db_path=db_path
    )
    assert result["status"] == "generated"
    assert result["demoShape"] == DEMO_SHAPE_STEPS
    assert result["demoFallbackReason"] == "capability:capability_unavailable"
    document = result["artifact"]["document"]
    assert document["demoShape"] == DEMO_SHAPE_STEPS
    assert document["demoFallbackReason"] == "capability:capability_unavailable"
    assert document["visualization"] is None
    assert document["html"] == render_steps_html(
        title=MECHANISM_RESPONSE["title"],
        summary=MECHANISM_RESPONSE["summaryMarkdown"],
        steps=MECHANISM_RESPONSE["steps"],
        snapshot_template=explainer.SNAPSHOT_TEMPLATE,
    )
    explainer.validate_explainer_document(document)
    stored = explainer.get_unit_explanation(
        learning_unit_id=UNIT_ID, db_path=db_path
    )
    assert stored["status"] == "cache_hit"
    assert stored["demoShape"] == DEMO_SHAPE_STEPS
    assert stored["demoFallbackReason"] == "capability:capability_unavailable"
    assert stored["artifact"]["document"]["demoFallbackReason"] == (
        "capability:capability_unavailable"
    )


def test_old_stored_degraded_document_keeps_its_reason_without_rerouting(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = _db_path(tmp_path)
    binding = explainer._resolve_binding(
        learning_unit_id=UNIT_ID, study_thread_id=None, db_path=db_path
    )
    view, status = explainer._store_explainer(
        binding=binding,
        complexity=explainer.COMPLEXITY_STATIC,
        title="旧讲解",
        summary_markdown="## 旧讲解\n\n旧版降级正文。",
        html="",
        fallback_blocks=[
            {
                "id": "el_summary",
                "component": "markdown",
                "props": {"text": "旧版降级正文。"},
            }
        ],
        snapshot_template=explainer.SNAPSHOT_TEMPLATE,
        provenance=explainer.PROVENANCE_MODEL,
        demo_fallback_reason="mechanism:participants",
        db_path=db_path,
    )
    assert status == "generated"
    assert view["document"]["demoFallbackReason"] == "mechanism:participants"

    def _refuse(**_kwargs: Any) -> None:
        raise model_access.ModelUnavailable("no_profile")

    monkeypatch.setattr(model_access, "require_client", _refuse)
    stored = explainer.get_unit_explanation(
        learning_unit_id=UNIT_ID, db_path=db_path
    )
    assert stored["status"] == "cache_hit"
    assert stored["demoFallbackReason"] == "mechanism:participants"
    assert stored["artifact"]["document"]["visualization"] is None
    assert stored["artifact"]["document"]["demoFallbackReason"] == (
        "mechanism:participants"
    )
