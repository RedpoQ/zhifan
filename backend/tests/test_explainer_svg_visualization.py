"""Model-explicit visualization plan and static inline SVG explainer (#1017/#1026)."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from app.services import (
    explainer_document,
    explainer_projection,
    explainer_svg_visualization as svg_viz,
    explainer_visualization_plan as plan_contract,
    interactive_explainer_service as explainer,
    model_access,
)
from app.services.explainer_demo_contract import DEMO_CAPABILITY_VERSION
from app.services.explainer_generic_script import GENERIC_EXECUTABLE_SCRIPT
from app.storage import database, init_database
from tests.explainer_generic_samples import DNS_MODEL_RESPONSE

DOC_ID = "doc-svg"
UNIT_ID = "doc-svg-rev1-lu-0001"

TREE_SVG = """
<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 720 420">
  <g id="tree-root">
    <rect x="290" y="20" width="140" height="44" rx="8" fill="#eff6ff" stroke="#1d4ed8"></rect>
    <text x="360" y="48" font-size="14" text-anchor="middle" fill="#18181b">根结点 8</text>
  </g>
  <line x1="360" y1="64" x2="220" y2="140" stroke="#1d4ed8" stroke-width="1.5"></line>
  <line x1="360" y1="64" x2="500" y2="140" stroke="#1d4ed8" stroke-width="1.5"></line>
  <g id="tree-left">
    <rect x="150" y="140" width="140" height="44" rx="8" fill="#eff6ff" stroke="#93c5fd"></rect>
    <text x="220" y="168" font-size="14" text-anchor="middle" fill="#18181b">左子树 3</text>
  </g>
  <g id="tree-right">
    <rect x="430" y="140" width="140" height="44" rx="8" fill="#eff6ff" stroke="#93c5fd"></rect>
    <text x="500" y="168" font-size="14" text-anchor="middle" fill="#18181b">右子树 10</text>
  </g>
</svg>
"""

PLAN = {
    "needed": True,
    "type": "inline_svg",
    "medium": "inline_svg",
    "genre": "树/层级关系图",
    "rationale": "二叉搜索树的父子结点关系用节点连线比纯文字更清楚。",
    "learningIntent": "看懂根结点、左子树与右子树之间的层级关系。",
}

SVG_RESPONSE = {
    "title": "二叉搜索树的结构",
    "summaryMarkdown": "## 二叉搜索树的结构\n\n图中根结点 8 分出左子树 3 与右子树 10。",
    "textAlternative": "二叉搜索树根结点 8 分出左子树 3 与右子树 10，体现层级关系。",
    "complexity": "interactive",
    "steps": [],
    "svg": TREE_SVG,
    "visualization": PLAN,
}

L3_GROUP_ATTRIBUTES_RESPONSE = {
    **SVG_RESPONSE,
    "svg": TREE_SVG.replace(
        '<g id="tree-root">',
        '<g id="tree-root" font-size="14" text-anchor="middle">',
    ),
}


@pytest.fixture()
def db_path(tmp_path: Path) -> Path:
    path = tmp_path / "data" / "index" / "zhifan.sqlite3"
    init_database(path)
    with database.connection(path) as conn:
        conn.execute(
            "INSERT INTO documents (id, title, file_name, file_path, page_count,"
            " status, created_at, updated_at, current_content_revision_id)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (DOC_ID, "资料", "资料.md", "/tmp/资料.md", 5, "ready", "t", "t", "rev1"),
        )
        conn.execute(
            "INSERT INTO learning_units (id, document_id, title, summary,"
            " key_points_json, difficulties_json, source_refs_json,"
            " content_revision_id, status, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                UNIT_ID,
                DOC_ID,
                "二叉搜索树",
                "根结点与左右子树构成层级结构。",
                "[]",
                "[]",
                "[]",
                "rev1",
                "active",
                "t",
                "t",
            ),
        )
    return path


class FakeModel:
    def __init__(self, responses: list[object]) -> None:
        self.responses = list(responses)
        self.calls: list[tuple[str, str]] = []
        self.last: object = None

    def answer_with_context(self, *, question: str, context: str, **kwargs: Any) -> str:
        self.calls.append((question, context))
        response = self.responses.pop(0) if self.responses else self.last
        self.last = response
        if isinstance(response, BaseException):
            raise response
        if isinstance(response, str):
            return response
        return json.dumps(response, ensure_ascii=False)


def _stub_model(monkeypatch: pytest.MonkeyPatch, responses: list[object]) -> FakeModel:
    model = FakeModel(responses)
    monkeypatch.setattr(model_access, "require_client", lambda **_kwargs: (model, "fake"))
    monkeypatch.setattr(
        model_access,
        "resolve",
        lambda: model_access.ModelAccess(ready=True, client=model, provenance="fake"),
    )
    return model


def _row_count(path: Path) -> int:
    with database.readonly_connection(path) as conn:
        return conn.execute(
            "SELECT COUNT(*) FROM artifacts WHERE renderer_kind = 'interactive_html'"
        ).fetchone()[0]


def _parse(response: dict[str, Any]) -> dict[str, Any]:
    return explainer._parse_model_response(json.dumps(response, ensure_ascii=False))


def test_every_explainer_prompt_requires_an_explicit_visualization_choice() -> None:
    from app.services import explainer_generic_generation

    prompts = (
        explainer._MODEL_PROMPT,
        explainer._NO_MATERIAL_MODEL_PROMPT,
        explainer._SHORT_MODEL_PROMPT,
        explainer._SHORT_NO_MATERIAL_MODEL_PROMPT,
        explainer._STEPS_ONLY_PROMPT,
        explainer._STEPS_ONLY_NO_MATERIAL_PROMPT,
        explainer_generic_generation.GENERIC_GENERATION_PROMPT,
    )
    for prompt in prompts:
        for token in (
            "visualization",
            '"visualization":',
            '"svg":',
            "viewBox",
            "needed=true",
            "needed=false",
            "自主决定是否画图",
            "不按主题关键词",
            "静态自包含内联 SVG 是唯一允许的例外",
        ):
            assert token in prompt
        for forbidden in (
            "主题涉及结构、树、层级、关系、流程、过程",
            "不得退回 steps 文字卡",
            "只有纯定义、一句话结论且不需要图形时",
        ):
            assert forbidden not in prompt
        assert "不要写 HTML/CSS/JS，不要解释" not in prompt
        assert "回答只给声明式 JSON，不要写 HTML/CSS/JS" not in prompt


def test_needed_true_with_only_steps_is_rejected() -> None:
    steps_only = {
        "title": "二叉搜索树",
        "summaryMarkdown": "## 二叉搜索树\n\n根结点 8 分出左右子树。",
        "complexity": "static_card",
        "steps": [{"label": "根", "text": "根结点 8 有左右子树。", "page": None}],
        "visualization": PLAN,
    }
    for response in (steps_only, {**steps_only, "demo": {"shape": "steps"}}):
        with pytest.raises(explainer.ExplainerError) as failed:
            _parse(response)
        assert failed.value.code == "INVALID_MODEL_RESPONSE"
        assert "visualization 计划无效" in str(failed.value)


def test_malformed_demo_degrades_to_text_when_plan_needs_visualization(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    malformed_demo = {
        "shape": "mechanism",
        "participants": [],
        "messages": [],
    }
    needed = {
        "title": "二叉搜索树",
        "summaryMarkdown": "## 二叉搜索树\n\n根结点 8 分出左右子树。",
        "complexity": "interactive",
        "steps": [{"label": "根", "text": "根结点 8 有左右子树。", "page": None}],
        "demo": malformed_demo,
        "visualization": PLAN,
    }
    parsed = _parse(needed)
    assert parsed["demoShape"] == "steps"
    assert parsed["demoFallbackReason"] == "mechanism:participants"
    assert parsed["steps"][0]["text"] == "根结点 8 有左右子树。"
    assert parsed["visualization"] is None
    _stub_model(monkeypatch, [needed])
    result = explainer.get_or_generate_unit_explanation(
        learning_unit_id=UNIT_ID, db_path=db_path
    )
    assert result["status"] == "generated"
    assert result["demoShape"] == "steps"
    assert result["demoFallbackReason"] == "mechanism:participants"
    document = result["artifact"]["document"]
    assert "根结点 8 有左右子树。" in json.dumps(
        document["fallbackBlocks"], ensure_ascii=False
    )
    assert document["visualization"] is None

    not_needed = {
        **needed,
        "visualization": {
            **PLAN,
            "needed": False,
            "type": "none",
            "medium": "none",
        },
    }
    parsed_not_needed = _parse(not_needed)
    assert parsed_not_needed["demoShape"] == "steps"
    assert parsed_not_needed["demoFallbackReason"] == "mechanism:participants"


def test_malformed_demo_without_steps_degrades_to_summary_card() -> None:
    response = {
        "title": "二叉搜索树",
        "summaryMarkdown": "## 二叉搜索树\n\n根结点 8 分出左右子树。",
        "complexity": "static_card",
        "steps": [],
        "demo": {"shape": "mechanism", "participants": [], "messages": []},
        "visualization": PLAN,
    }
    parsed = _parse(response)
    assert parsed["demoShape"] == "steps"
    assert parsed["demoFallbackReason"] == "mechanism:participants"
    assert parsed["steps"] == []
    assert parsed["visualization"] is None
    assert parsed["summaryMarkdown"] == "## 二叉搜索树\n\n根结点 8 分出左右子树。"


@pytest.mark.parametrize(
    ("mutate", "reason"),
    [
        (
            lambda demo: demo.pop("family"),
            "param:family",
        ),
        (
            lambda demo: demo.update(params=[]),
            "param:params",
        ),
        (
            lambda demo: [
                param.update(value=0)
                for param in demo["params"]
                if param["id"] == "a"
            ],
            "param:params",
        ),
        (
            lambda demo: demo.update(
                domain={"xMin": 8, "xMax": -8, "yMin": -8, "yMax": 8}
            ),
            "param:domain",
        ),
    ],
)
def test_malformed_param_demo_degrades_with_stable_reason(
    mutate, reason: str
) -> None:
    demo = {
        "shape": "param",
        "family": "quadratic",
        "params": [
            {"id": "a", "label": "a", "min": -3, "max": 3, "step": 0.1, "value": 1},
            {"id": "h", "label": "h", "min": -5, "max": 5, "step": 0.1, "value": 0},
            {"id": "k", "label": "k", "min": -5, "max": 5, "step": 0.1, "value": 0},
        ],
        "readouts": ["vertex"],
        "domain": {"xMin": -8, "xMax": 8, "yMin": -8, "yMax": 8},
    }
    mutate(demo)
    response = {
        "title": "二次函数",
        "summaryMarkdown": "## 二次函数\n\n抛物线 y=a(x−h)²+k。",
        "complexity": "static_card",
        "steps": [{"label": "定义", "text": "a 决定开口方向。", "page": None}],
        "demo": demo,
        "visualization": PLAN,
    }
    parsed = _parse(response)
    assert parsed["demoShape"] == "steps"
    assert parsed["demoFallbackReason"] == reason
    assert parsed["steps"][0]["text"] == "a 决定开口方向。"


def test_needed_false_with_scene_is_rejected_in_both_parsers() -> None:
    from app.services import explainer_generic_generation

    scene_answer = json.loads(DNS_MODEL_RESPONSE)
    scene_answer["visualization"] = {
        **PLAN,
        "needed": False,
        "type": "none",
        "medium": "none",
        "genre": "纯定义",
    }
    with pytest.raises(explainer.ExplainerError) as failed:
        _parse(scene_answer)
    assert failed.value.code == "INVALID_MODEL_RESPONSE"
    assert "visualization 计划无效" in str(failed.value)
    with pytest.raises(ValueError, match="needed=false"):
        explainer_generic_generation.parse_generic_response(
            json.dumps(scene_answer, ensure_ascii=False)
        )


def test_visualization_plan_round_trips_and_accepts_type_or_medium_alias() -> None:
    parsed = plan_contract.parse_visualization_plan(PLAN)
    assert parsed == PLAN

    medium_only = {key: value for key, value in PLAN.items() if key != "type"}
    parsed_medium = plan_contract.parse_visualization_plan(medium_only)
    assert parsed_medium["type"] == "inline_svg"
    assert parsed_medium["medium"] == "inline_svg"

    type_only = {key: value for key, value in PLAN.items() if key != "medium"}
    parsed_type = plan_contract.parse_visualization_plan(type_only)
    assert parsed_type["type"] == "inline_svg"
    assert parsed_type["medium"] == "inline_svg"

    no_visual = {
        "needed": False,
        "type": "none",
        "medium": "none",
        "genre": "纯定义",
        "rationale": "只有一条定义，不需要图。",
        "learningIntent": "记住定义本身。",
    }
    assert plan_contract.parse_visualization_plan(no_visual)["needed"] is False


@pytest.mark.parametrize(
    "plan",
    [
        None,
        [],
        {},
        {"needed": "true", "type": "svg", "genre": "树", "rationale": "r", "learningIntent": "i"},
        {"needed": True, "genre": "树", "rationale": "r", "learningIntent": "i"},
        {"needed": True, "type": "svg", "genre": "", "rationale": "r", "learningIntent": "i"},
        {"needed": True, "type": "svg", "genre": "树", "rationale": " ", "learningIntent": "i"},
        {"needed": True, "type": "svg", "genre": "树", "rationale": "r", "learningIntent": ""},
        {"needed": True, "type": "svg", "genre": "树", "rationale": "r", "learningIntent": "i", "extra": 1},
        {"needed": True, "type": "x" * 81, "genre": "树", "rationale": "r", "learningIntent": "i"},
        {"needed": True, "type": "svg", "genre": "树", "rationale": "r" * 401, "learningIntent": "i"},
    ],
)
def test_visualization_plan_rejects_abnormal_shapes(plan: object) -> None:
    with pytest.raises(plan_contract.VisualizationPlanError):
        plan_contract.parse_visualization_plan(plan)


def test_visualization_plan_tolerant_read_keeps_legacy_rows_readable() -> None:
    assert plan_contract.read_visualization_plan({}) is None
    assert plan_contract.read_visualization_plan({"visualization": {"needed": "bad"}}) is None
    assert plan_contract.read_visualization_plan({"visualization": PLAN}) == PLAN
    assert plan_contract.read_visualization_plan({"document": {"visualization": PLAN}}) is None


def test_inline_svg_accepts_a_static_tree_and_normalizes_the_root() -> None:
    canonical = svg_viz.validate_inline_svg(TREE_SVG)
    assert canonical.startswith("<svg ")
    assert 'viewBox="0 0 720 420"' in canonical
    assert 'width="100%"' in canonical
    assert 'class="flow"' in canonical
    assert "<script" not in canonical
    assert "xmlns" not in canonical
    assert "左子树 3" in canonical
    assert svg_viz.validate_inline_svg(canonical) == canonical


def test_inline_svg_accepts_aria_labelledby_and_describedby() -> None:
    payload = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10" role="img"'
        ' aria-labelledby="chart-title chart-subtitle" aria-describedby="chart-desc">'
        '<title id="chart-title">标题</title>'
        '<desc id="chart-desc">说明</desc>'
        '<g id="chart-subtitle"><rect width="1" height="1"/></g></svg>'
    )
    canonical = svg_viz.validate_inline_svg(payload)
    assert 'aria-labelledby="chart-title chart-subtitle"' in canonical
    assert 'aria-describedby="chart-desc"' in canonical
    assert 'id="chart-title"' in canonical
    assert svg_viz.validate_inline_svg(canonical) == canonical


@pytest.mark.parametrize(
    ("payload", "match"),
    [
        ('<svg viewBox="0 0 10 10"><script>alert(1)</script></svg>', "script"),
        ('<svg viewBox="0 0 10 10"><foreignObject><div>x</div></foreignObject></svg>', "foreignObject"),
        ('<svg viewBox="0 0 10 10"><rect width="1" height="1" onload="alert(1)"/></svg>', "事件属性"),
        ('<svg viewBox="0 0 10 10"><rect width="1" height="1" onclick="alert(1)"/></svg>', "事件属性"),
        ('<svg viewBox="0 0 10 10"><rect width="1" height="1" style="fill:red"/></svg>', "style"),
        ('<svg viewBox="0 0 10 10"><rect width="1" height="1" fill="url(#x)"/></svg>', "禁用内容"),
        ('<svg viewBox="0 0 10 10"><rect width="1" height="1" fill="https://evil.example/x"/></svg>', "https://"),
        ('<svg viewBox="0 0 10 10"><rect width="1" height="1" fill="javascript:alert(1)"/></svg>', "javascript:"),
        ('<svg viewBox="0 0 10 10"><use href="#x"/></svg>', "use"),
        ('<svg viewBox="0 0 10 10"><image href="https://evil.example/x.png"/></svg>', "image"),
        ('<svg viewBox="0 0 10 10"><a href="https://evil.example">x</a></svg>', "a"),
        ('<svg viewBox="0 0 10 10"><!-- comment --><rect width="1" height="1"/></svg>', "注释"),
        ('<?xml version="1.0"?><svg viewBox="0 0 10 10"><rect width="1" height="1"/></svg>', "XML 声明"),
        ('<!DOCTYPE svg><svg viewBox="0 0 10 10"><rect width="1" height="1"/></svg>', "DOCTYPE"),
        ('<svg viewBox="0 0 10 10"><rect width="1" height="1" data-x="1"/></svg>', "不允许的 SVG 属性"),
        ('<svg viewBox="0 0 10 10"><rect width="1" height="1"/></svg><svg viewBox="0 0 10 10"/>', "XML"),
        ('<svg><rect width="1" height="1"/></svg>', "viewBox"),
        ('<svg xmlns="https://evil.example/ns" viewBox="0 0 10 10"/>', "命名空间"),
        ('<svg viewBox="0 0 10 10"><rect id="bad id" width="1" height="1"/></svg>', "id"),
        ('<svg viewBox="0 0 10 10" aria-labelledby="bad!"><rect width="1" height="1"/></svg>', "aria-labelledby"),
        ('<svg viewBox="0 0 10 10" aria-describedby="javascript:alert(1)"><rect width="1" height="1"/></svg>', "禁用内容"),
    ],
)
def test_inline_svg_rejects_dangerous_or_external_markup(payload: str, match: str) -> None:
    with pytest.raises(ValueError, match=match):
        svg_viz.validate_inline_svg(payload)


@pytest.mark.parametrize("legacy_shell_id", ("title", "summary", "snapshot", "explainer-data"))
def test_inline_svg_accepts_ids_that_used_to_shadow_shell_nodes(legacy_shell_id: str) -> None:
    payload = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10" role="img"'
        f' aria-labelledby="{legacy_shell_id}">'
        f'<g id="{legacy_shell_id}"><rect width="1" height="1"/></g></svg>'
    )
    canonical = svg_viz.validate_inline_svg(payload)
    assert f'id="{legacy_shell_id}"' in canonical
    assert f'aria-labelledby="{legacy_shell_id}"' in canonical
    html = svg_viz.render_svg_visualization_html(
        title="标题", summary="摘要。", svg=payload
    )
    shell_id = f"zhifan-shell:{legacy_shell_id}"
    assert f'id="{shell_id}"' in html
    assert f'getElementById("{shell_id}")' in html
    assert html.count(f'id="{legacy_shell_id}"') == 1
    assert f'id="{shell_id}"' not in canonical
    explainer_document.validate_interactive_html(html)


def test_svg_shell_carries_fixed_csp_style_script_and_snapshot_bridge() -> None:
    html = svg_viz.render_svg_visualization_html(
        title="二叉搜索树的结构",
        summary="根结点与左右子树。",
        svg=TREE_SVG,
    )
    explainer_document.validate_interactive_html(html)
    assert html.count(explainer_document.CONTENT_SECURITY_POLICY) == 1
    assert f"<style>{explainer_document.trusted_style()}</style>" in html
    assert svg_viz.SVG_VISUALIZATION_SCRIPT in html
    assert "zhifan:explainer-height" in html
    assert "zhifan:explainer:request-snapshot" in html
    assert html.count('type: "zhifan:explainer:snapshot"') == 2
    assert "event.source !== window.parent" in html
    assert "<script>alert" not in html
    document = {
        "complexity": "interactive",
        "summaryMarkdown": "根结点与左右子树。",
        "html": html,
        "fallbackBlocks": [],
        "stateSnapshotTemplate": explainer.SNAPSHOT_TEMPLATE,
        "demoShape": "svg",
        "visualization": PLAN,
    }
    explainer_document.validate_explainer_document(document)


def test_group_presentation_attributes_survive_html_validation_and_persistence(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    model = _stub_model(monkeypatch, [L3_GROUP_ATTRIBUTES_RESPONSE])
    result = explainer.get_or_generate_unit_explanation(
        learning_unit_id=UNIT_ID, db_path=db_path
    )
    assert result["status"] == "generated"
    assert len(model.calls) == 1
    document = result["artifact"]["document"]
    assert '<g font-size="14" id="tree-root" text-anchor="middle">' in document["html"]
    assert document["visualization"] == PLAN
    explainer_document.validate_interactive_html(document["html"])
    explainer_document.validate_explainer_document(document)
    assert _row_count(db_path) == 1
    cached = explainer.get_unit_explanation(learning_unit_id=UNIT_ID, db_path=db_path)
    assert cached["status"] == "cache_hit"
    assert cached["artifact"]["document"]["visualization"] == PLAN


def test_svg_shell_validation_rejects_tampering_and_parent_overreach() -> None:
    html = svg_viz.render_svg_visualization_html(
        title="二叉搜索树",
        summary="根结点与左右子树。",
        svg=TREE_SVG,
    )
    tampered_script = html.replace(
        svg_viz.SVG_VISUALIZATION_SCRIPT,
        "window.top.postMessage({type:'zhifan:explainer-height',height:1},'*');",
        1,
    )
    with pytest.raises(ValueError, match="固定可信脚本"):
        explainer_document.validate_interactive_html(tampered_script)
    tampered_data = html.replace(
        '"shape": "svg_visualization"',
        '"shape": "plain"',
        1,
    )
    with pytest.raises(ValueError, match="svg explainer-data"):
        explainer_document.validate_interactive_html(tampered_data)
    with pytest.raises(ValueError, match="父窗"):
        explainer_document._validate_script_channels(
            "window.top.postMessage({type:'zhifan:explainer-height'}, '*');"
        )
    with pytest.raises(ValueError, match="不支持"):
        explainer_document._validate_script_channels(
            "window.parent.postMessage({type:'zhifan:other'}, '*');"
        )


def test_svg_response_generates_retrieves_and_persists_the_explicit_plan(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    model = _stub_model(monkeypatch, [SVG_RESPONSE])
    result = explainer.get_or_generate_unit_explanation(
        learning_unit_id=UNIT_ID, db_path=db_path
    )
    assert result["status"] == "generated"
    assert result["complexity"] == "interactive"
    assert result["demoShape"] == "svg"
    assert result["demoFallbackReason"] is None
    assert len(model.calls) == 1
    document = result["artifact"]["document"]
    assert document["visualization"] == PLAN
    assert document["demoShape"] == "svg"
    assert document["demoShapeVersion"] == DEMO_CAPABILITY_VERSION
    assert 'viewBox="0 0 720 420"' in document["html"]
    assert svg_viz.SVG_VISUALIZATION_SCRIPT in document["html"]
    assert "根结点 8" in document["html"]
    explainer_document.validate_explainer_document(document)

    cached = explainer.get_unit_explanation(learning_unit_id=UNIT_ID, db_path=db_path)
    assert cached["status"] == "cache_hit"
    assert cached["artifact"]["document"]["visualization"] == PLAN
    assert len(model.calls) == 1

    again = explainer.get_or_generate_unit_explanation(
        learning_unit_id=UNIT_ID, db_path=db_path
    )
    assert again["status"] == "cache_hit"
    assert len(model.calls) == 1


def test_svg_generation_plan_is_queryable_through_the_artifact_api(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from app.api.router import api_router
    from app.storage import database as storage_database

    _stub_model(monkeypatch, [SVG_RESPONSE])
    generated = explainer.get_or_generate_unit_explanation(
        learning_unit_id=UNIT_ID, db_path=db_path
    )
    artifact_id = generated["artifact"]["artifactId"]
    monkeypatch.setattr(
        storage_database, "get_default_data_dir", lambda: db_path.parent.parent
    )
    monkeypatch.setattr(storage_database, "get_default_database_path", lambda: db_path)
    app = FastAPI()
    app.include_router(api_router)
    client = TestClient(app)

    artifact_response = client.get(f"/api/artifacts/{artifact_id}")
    assert artifact_response.status_code == 200
    body = artifact_response.json()
    assert body["document"]["visualization"] == PLAN
    assert body["document"]["demoShape"] == "svg"
    assert 'viewBox="0 0 720 420"' in body["document"]["html"]

    explainer_response = client.get(
        "/api/artifacts/explainers", params={"learningUnitId": UNIT_ID}
    )
    assert explainer_response.status_code == 200
    assert explainer_response.json()["artifact"]["document"]["visualization"] == PLAN


@pytest.mark.parametrize(
    ("response", "match"),
    [
        ({key: value for key, value in SVG_RESPONSE.items() if key != "visualization"}, "visualization 计划"),
        ({**SVG_RESPONSE, "visualization": {**PLAN, "needed": False}}, "visualization 计划"),
        ({**SVG_RESPONSE, "visualization": {**PLAN, "rationale": ""}}, "visualization 计划无效"),
        ({**SVG_RESPONSE, "scene": {"kind": "process"}}, "不能同时包含"),
        ({**SVG_RESPONSE, "svg": None, "demo": {"shape": "mechanism"}, "visualization": {**PLAN, "needed": False}}, "visualization 计划"),
    ],
)
def test_invalid_plan_answers_are_rejected_without_writing(
    db_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    response: dict[str, Any],
    match: str,
) -> None:
    with pytest.raises(explainer.ExplainerError) as direct:
        _parse(response)
    assert direct.value.code == "INVALID_MODEL_RESPONSE"
    assert match in str(direct.value)
    _stub_model(monkeypatch, [response])
    with pytest.raises(explainer.ExplainerError) as excinfo:
        explainer.get_or_generate_unit_explanation(
            learning_unit_id=UNIT_ID, db_path=db_path
        )
    assert excinfo.value.code == "INVALID_MODEL_RESPONSE"
    assert _row_count(db_path) == 0


@pytest.mark.parametrize(
    "bad_svg",
    [
        TREE_SVG.replace("</svg>", "<script>alert(1)</script></svg>"),
        TREE_SVG.replace("</svg>", "<foreignObject><div>x</div></foreignObject></svg>"),
        TREE_SVG.replace('<g id="tree-root">', '<g id="tree-root" onload="alert(1)">'),
        TREE_SVG.replace('fill="#eff6ff"', 'fill="url(#x)"'),
        TREE_SVG.replace('fill="#eff6ff"', 'fill="https://evil.example/x"'),
        '<svg viewBox="0 0 10 10"><rect width="1" height="1" style="fill:red"/></svg>',
        '<svg viewBox="0 0 10 10"><rect width="1" height="1" href="https://evil.example/x"/></svg>',
        '<svg viewBox="0 0 10 10"><!-- comment --><rect width="1" height="1"/></svg>',
        '<?xml version="1.0"?><svg viewBox="0 0 10 10"><rect width="1" height="1"/></svg>',
        '<svg viewBox="0 0 10 10"><rect width="1" height="1"/></svg><svg viewBox="0 0 10 10"/>',
        '<svg viewBox="0 0 10 10" aria-labelledby="bad!"><rect width="1" height="1"/></svg>',
    ],
)
def test_unsafe_or_malformed_svg_degrades_to_text_explanation(
    db_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    bad_svg: str,
) -> None:
    response = {**SVG_RESPONSE, "svg": bad_svg}
    parsed = _parse(response)
    assert parsed["demoShape"] == "steps"
    assert parsed["demoFallbackReason"] == "svg:rejected"
    assert "svg" not in parsed
    _stub_model(monkeypatch, [response])
    result = explainer.get_or_generate_unit_explanation(
        learning_unit_id=UNIT_ID, db_path=db_path
    )
    assert result["status"] == "generated"
    assert result["complexity"] == "static_card"
    assert result["demoShape"] == "steps"
    assert result["demoFallbackReason"] == "svg:rejected"
    document = result["artifact"]["document"]
    assert document["html"] == ""
    assert document["visualization"] is None
    assert "根结点 8" in document["summaryMarkdown"]
    assert _row_count(db_path) == 1


def test_model_can_choose_no_visualization_and_store_its_reason(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    response = {
        "title": "什么是二叉搜索树",
        "summaryMarkdown": "## 二叉搜索树\n\n左子树结点都小于根结点，右子树结点都大于根结点。",
        "complexity": "static_card",
        "steps": [
            {"label": "定义", "text": "左小右大，且左右子树也都是二叉搜索树。", "page": None}
        ],
        "visualization": {
            "needed": False,
            "type": "none",
            "medium": "none",
            "genre": "纯文字定义",
            "rationale": "这是一条定义，文字已经足够说明，不需要额外画图。",
            "learningIntent": "记住左右子树与根结点的大小关系。",
        },
    }
    _stub_model(monkeypatch, [response])
    result = explainer.get_or_generate_unit_explanation(
        learning_unit_id=UNIT_ID, db_path=db_path
    )
    assert result["status"] == "generated"
    assert result["complexity"] == "static_card"
    assert result["demoShape"] == "steps"
    assert result["demoFallbackReason"] is None
    document = result["artifact"]["document"]
    assert document["html"] == ""
    assert document["visualization"] == response["visualization"]
    assert _row_count(db_path) == 1
    cached = explainer.get_unit_explanation(learning_unit_id=UNIT_ID, db_path=db_path)
    assert cached["status"] == "cache_hit"
    assert cached["artifact"]["document"]["visualization"] == response["visualization"]


def test_scene_and_legacy_answers_keep_compatibility_with_and_without_a_plan(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    scene_answer = json.loads(DNS_MODEL_RESPONSE)
    scene_answer["visualization"] = {
        **PLAN,
        "type": "declarative_scene",
        "medium": "declarative_scene",
        "genre": "流程时序",
        "rationale": "DNS 解析是多角色往返时序。",
        "learningIntent": "看懂客户端、本地解析器与各级服务器之间的请求顺序。",
    }
    _stub_model(monkeypatch, [scene_answer])
    scene_result = explainer.get_or_generate_unit_explanation(
        learning_unit_id=UNIT_ID, db_path=db_path
    )
    assert scene_result["demoShape"] == "process"
    assert scene_result["artifact"]["document"]["visualization"] == scene_answer["visualization"]
    assert GENERIC_EXECUTABLE_SCRIPT in scene_result["artifact"]["document"]["html"]

    legacy = {
        "title": "纯定义",
        "summaryMarkdown": "## 纯定义\n\n这是一个概念。",
        "complexity": "static_card",
        "steps": [{"label": "定义", "text": "概念的含义。", "page": None}],
    }
    _stub_model(monkeypatch, [legacy])
    legacy_result = explainer.get_or_generate_unit_explanation(
        learning_unit_id=UNIT_ID, regenerate=True, db_path=db_path
    )
    legacy_document = legacy_result["artifact"]["document"]
    assert legacy_document["visualization"] is None
    assert legacy_document["demoShape"] == "steps"
    assert legacy_result["complexity"] == "static_card"


def test_projection_keeps_svg_html_and_plan_and_degrades_unknown_scripts() -> None:
    html = svg_viz.render_svg_visualization_html(
        title="二叉搜索树",
        summary="根结点与左右子树。",
        svg=TREE_SVG,
    )
    view = {
        "title": "二叉搜索树的结构",
        "document": {
            "complexity": "interactive",
            "summaryMarkdown": "根结点与左右子树。",
            "html": html,
            "fallbackBlocks": [],
            "stateSnapshotTemplate": explainer.SNAPSHOT_TEMPLATE,
            "demoShape": "svg",
            "demoShapeVersion": DEMO_CAPABILITY_VERSION,
            "visualization": PLAN,
            "provenance": "model",
        },
    }
    wired = explainer_projection.wire_document(view)
    assert wired["demoShape"] == "svg"
    assert wired["complexity"] == "interactive"
    assert wired["visualization"] == PLAN
    assert svg_viz.SVG_VISUALIZATION_SCRIPT in wired["html"]
    assert explainer_projection.is_usable_interactive(view)

    forged = {
        "title": "被篡改",
        "document": {
            **view["document"],
            "html": html.replace(svg_viz.SVG_VISUALIZATION_SCRIPT, "void 0;", 1),
        },
    }
    degraded = explainer_projection.wire_document(forged)
    assert degraded["html"] == ""
    assert degraded["complexity"] == "static_card"
    assert degraded["demoFallbackReason"] == "html:untrusted"


def test_parse_svg_answer_preserves_title_and_summary_bounds() -> None:
    parsed = svg_viz.parse_svg_answer(SVG_RESPONSE)
    assert parsed["title"] == SVG_RESPONSE["title"]
    assert parsed["summaryMarkdown"] == SVG_RESPONSE["summaryMarkdown"]
    assert parsed["visualization"] == PLAN
    with pytest.raises(ValueError):
        svg_viz.parse_svg_answer({**SVG_RESPONSE, "title": "x" * 201})
    with pytest.raises(ValueError):
        svg_viz.parse_svg_answer({**SVG_RESPONSE, "summaryMarkdown": " "})


def test_text_alternative_is_persisted_and_projected_into_readable_fallback(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    text_alternative = "二叉搜索树根结点 8 分出左子树 3 与右子树 10，体现层级关系。"
    response = {**SVG_RESPONSE, "textAlternative": text_alternative}
    _stub_model(monkeypatch, [response])
    result = explainer.get_or_generate_unit_explanation(
        learning_unit_id=UNIT_ID, db_path=db_path
    )
    document = result["artifact"]["document"]
    assert document["textAlternative"] == text_alternative
    assert result["complexity"] == "interactive"
    text_blocks = [
        block["text"]
        for block in document["fallbackBlocks"]
        if block.get("kind") == "markdown"
    ]
    assert text_alternative in text_blocks
    assert "根结点 8" in json.dumps(document["fallbackBlocks"], ensure_ascii=False)
    cached = explainer.get_unit_explanation(learning_unit_id=UNIT_ID, db_path=db_path)
    assert cached["artifact"]["document"]["textAlternative"] == text_alternative


def test_legacy_document_without_text_alternative_stays_readable_and_validates() -> None:
    document = {
        "complexity": "static_card",
        "summaryMarkdown": "旧讲解摘要。",
        "html": "",
        "fallbackBlocks": [{"id": "el_steps", "component": "steps", "props": {"steps": ["旧要点"]}}],
        "stateSnapshotTemplate": explainer.SNAPSHOT_TEMPLATE,
        "provenance": "model",
        "demoShape": "steps",
    }
    explainer_document.validate_explainer_document(document)
    wired = explainer_projection.wire_document({"title": "旧讲解", "document": document})
    assert wired["fallbackBlocks"][0]["kind"] == "steps"
    assert wired["fallbackBlocks"][0]["text"] == "旧要点"


def test_safe_svg_rejection_never_retries_even_without_text_alternative(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    response = {
        **SVG_RESPONSE,
        "svg": TREE_SVG.replace("</svg>", "<script>alert(1)</script></svg>"),
    }
    response.pop("textAlternative", None)
    model = _stub_model(monkeypatch, [response])
    result = explainer.get_or_generate_unit_explanation(
        learning_unit_id=UNIT_ID, db_path=db_path
    )
    assert len(model.calls) == 1
    assert result["demoShape"] == "steps"
    assert result["demoFallbackReason"] == "svg:rejected"
    assert _row_count(db_path) == 1


def test_complete_svg_degradation_is_accepted_without_a_retry(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    response = {
        **SVG_RESPONSE,
        "svg": TREE_SVG.replace("</svg>", "<script>alert(1)</script></svg>"),
    }
    model = _stub_model(monkeypatch, [response])
    result = explainer.get_or_generate_unit_explanation(
        learning_unit_id=UNIT_ID, db_path=db_path
    )
    assert len(model.calls) == 1
    document = result["artifact"]["document"]
    assert result["demoFallbackReason"] == "svg:rejected"
    assert document["textAlternative"] == SVG_RESPONSE["textAlternative"]
    assert SVG_RESPONSE["textAlternative"] in json.dumps(
        document["fallbackBlocks"], ensure_ascii=False
    )
    assert _row_count(db_path) == 1


def test_complete_scene_degradation_is_accepted_without_a_retry(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    response = json.loads(DNS_MODEL_RESPONSE)
    response["scene"]["entities"] = [{"id": "only", "name": "只有一个实体"}]
    response["steps"] = [{"label": "要点", "text": "客户端先问本地解析器。", "page": None}]
    model = _stub_model(monkeypatch, [response])
    result = explainer.get_or_generate_unit_explanation(
        learning_unit_id=UNIT_ID, db_path=db_path
    )
    assert len(model.calls) == 1
    document = result["artifact"]["document"]
    assert result["demoFallbackReason"] == "scene:process:entities"
    assert document["textAlternative"] == response["textAlternative"]
    assert response["textAlternative"] in json.dumps(
        document["fallbackBlocks"], ensure_ascii=False
    )
    assert _row_count(db_path) == 1


def test_missing_text_alternative_on_healthy_visual_retries_once(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = {k: v for k, v in SVG_RESPONSE.items() if k != "textAlternative"}
    model = _stub_model(monkeypatch, [first, SVG_RESPONSE])
    result = explainer.get_or_generate_unit_explanation(
        learning_unit_id=UNIT_ID, db_path=db_path
    )
    assert len(model.calls) == 2
    assert "<=300 字" in model.calls[1][0]
    assert result["demoShape"] == "svg"
    document = result["artifact"]["document"]
    assert document["textAlternative"] == SVG_RESPONSE["textAlternative"]
    assert document["fallbackRetryReason"] == "text_alternative:missing"
    assert _row_count(db_path) == 1


def test_missing_text_alternative_twice_stops_after_one_retry_and_keeps_reason(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = {k: v for k, v in SVG_RESPONSE.items() if k != "textAlternative"}
    second = {**first, "summaryMarkdown": "## 二叉搜索树的结构\n\n根结点 8 分出左右子树。"}
    model = _stub_model(monkeypatch, [first, second])
    result = explainer.get_or_generate_unit_explanation(
        learning_unit_id=UNIT_ID, db_path=db_path
    )
    assert len(model.calls) == 2
    assert result["demoShape"] == "svg"
    document = result["artifact"]["document"]
    assert document.get("textAlternative") is None
    assert document["fallbackRetryReason"] == "text_alternative:missing"
    assert document["fallbackBlocks"]
    assert _row_count(db_path) == 1


def test_text_alternative_retry_degradation_records_reason(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = {k: v for k, v in SVG_RESPONSE.items() if k != "textAlternative"}
    degraded = {
        "title": "二叉搜索树",
        "summaryMarkdown": "## 二叉搜索树\n\n根结点 8 分出左右子树。",
        "complexity": "static_card",
        "steps": [{"label": "要点", "text": "根结点 8 分出左右子树。", "page": None}],
    }
    model = _stub_model(monkeypatch, [first, degraded])
    result = explainer.get_or_generate_unit_explanation(
        learning_unit_id=UNIT_ID, db_path=db_path
    )
    assert len(model.calls) == 2
    assert result["demoShape"] == "steps"
    assert result["demoFallbackReason"] == "retry:text_alternative:missing"
    assert result["artifact"]["document"]["demoFallbackReason"] == (
        "retry:text_alternative:missing"
    )
    assert _row_count(db_path) == 1

def test_protocol_retry_does_not_chain_a_second_text_alternative_retry(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    without_alt = {k: v for k, v in SVG_RESPONSE.items() if k != "textAlternative"}
    model = _stub_model(monkeypatch, ["not json", without_alt])
    result = explainer.get_or_generate_unit_explanation(
        learning_unit_id=UNIT_ID, db_path=db_path
    )
    assert len(model.calls) == 2
    assert result["demoShape"] == "svg"
    document = result["artifact"]["document"]
    assert document["fallbackRetryReason"] == "invalid_model_response"
    assert document.get("demoFallbackReason") is None
    assert _row_count(db_path) == 1


def test_protocol_retry_returning_valid_param_demo_is_not_marked_degraded(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    param_demo = {
        "shape": "param",
        "family": "quadratic",
        "params": [
            {"id": "a", "label": "a", "min": -3, "max": 3, "step": 0.1, "value": 1},
            {"id": "h", "label": "h", "min": -5, "max": 5, "step": 0.1, "value": 0},
            {"id": "k", "label": "k", "min": -5, "max": 5, "step": 0.1, "value": 0},
        ],
        "readouts": ["vertex", "axis", "roots", "discriminant", "yIntercept"],
        "domain": {"xMin": -8, "xMax": 8, "yMin": -8, "yMax": 8},
    }
    param_response = {
        "title": "二次函数顶点式",
        "summaryMarkdown": "## 二次函数\n\n拖动参数观察图像变化。",
        "textAlternative": "二次函数参数变化会改变图像。",
        "complexity": "interactive",
        "steps": [{"label": "要点", "text": "拖动参数观察图像变化。", "page": None}],
        "demo": param_demo,
    }
    model = _stub_model(monkeypatch, ["not json", param_response])
    result = explainer.get_or_generate_unit_explanation(
        learning_unit_id=UNIT_ID, db_path=db_path
    )
    assert len(model.calls) == 2
    assert result["demoShape"] == "param"
    document = result["artifact"]["document"]
    assert document["fallbackRetryReason"] == "invalid_model_response"
    assert document.get("demoFallbackReason") is None
    assert _row_count(db_path) == 1

