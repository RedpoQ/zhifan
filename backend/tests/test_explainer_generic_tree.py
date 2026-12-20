"""Tree/hierarchy generic explainer contract, layout and trusted render tests."""

from __future__ import annotations

import copy
import json

import pytest

from app.services import (
    explainer_document,
    explainer_generic_templates,
    interactive_explainer_service as explainer,
)
from app.services.explainer_generic_contract import (
    GENERIC_CONTRACT_PROMPT,
    GENERIC_KIND_TREE,
    GenericContractError,
    parse_generic_scene,
)
from app.services.explainer_generic_generation import parse_generic_response
from app.services.explainer_generic_tree import (
    render_tree_svg,
    tree_fallback_points,
    tree_layout,
)

PLAN = {
    "needed": True,
    "type": "declarative_scene",
    "medium": "declarative_scene",
    "genre": "结构/层级",
    "rationale": "B+ 树的父子层级用节点连线更清楚。",
    "learningIntent": "看懂根结点、内部结点与叶结点之间的层级关系。",
}

TREE_SCENE = {
    "kind": "tree",
    "layout": "tree",
    "nodes": [
        {"id": "root", "label": "根结点 [17|35]"},
        {"id": "left", "label": "内部结点 [5|11]", "group": "左子树"},
        {"id": "leaf", "label": "叶结点 1|3"},
    ],
    "edges": [
        {"from": "root", "to": "left", "label": "≤17"},
        {"from": "left", "to": "leaf", "label": "≤5"},
    ],
}


def _response(scene: dict | None = None) -> dict:
    return {
        "title": "B+ 树索引查找",
        "summaryMarkdown": "## B+ 树索引\n\n根结点分到内部结点，再定位到有序叶结点。",
        "textAlternative": "B+ 树根结点分到内部结点，再定位到叶结点，父子层级清楚。",
        "complexity": "interactive",
        "steps": [],
        "scene": copy.deepcopy(scene or TREE_SCENE),
        "visualization": PLAN,
    }


def test_tree_scene_parses_round_trips_and_prompt_example_is_valid() -> None:
    parsed = parse_generic_scene(GENERIC_KIND_TREE, TREE_SCENE)
    assert parsed["kind"] == GENERIC_KIND_TREE
    assert parsed["layout"] == "tree"
    assert parse_generic_scene(GENERIC_KIND_TREE, parsed) == parsed
    assert "tree" in GENERIC_CONTRACT_PROMPT
    assert "层级" in GENERIC_CONTRACT_PROMPT
    assert "tree 边界" in GENERIC_CONTRACT_PROMPT


@pytest.mark.parametrize(
    ("mutate", "code"),
    [
        (lambda scene: scene.update(nodes=[{"id": "only", "label": "单点"}]), "tree:nodes"),
        (
            lambda scene: scene["nodes"].append({"id": "root", "label": "重复"}),
            "tree:nodes",
        ),
        (
            lambda scene: scene["nodes"].append({"id": "bad id", "label": "坏 id"}),
            "tree:nodes",
        ),
        (
            lambda scene: scene["edges"].append({"from": "root", "to": "ghost"}),
            "tree:edges",
        ),
        (
            lambda scene: scene["edges"].append({"from": "root", "to": "root"}),
            "tree:edges",
        ),
        (
            lambda scene: scene["edges"].append({"from": "root", "to": "left"}),
            "tree:edges",
        ),
        (lambda scene: scene.update(layout="radial"), "tree:layout"),
        (lambda scene: scene.update(extra=True), "tree:scene"),
    ],
)
def test_tree_contract_rejects_invalid_shapes(mutate, code: str) -> None:
    scene = copy.deepcopy(TREE_SCENE)
    mutate(scene)
    with pytest.raises(GenericContractError) as caught:
        parse_generic_scene(GENERIC_KIND_TREE, scene)
    assert caught.value.code == code


def test_tree_layout_is_deterministic_and_layers_parent_before_child() -> None:
    scene = parse_generic_scene(GENERIC_KIND_TREE, TREE_SCENE)
    first = tree_layout(scene)
    second = tree_layout(scene)
    assert first == second
    by_id = {box["id"]: box for box in first["boxes"]}
    assert by_id["root"]["y"] < by_id["left"]["y"] < by_id["leaf"]["y"]
    assert all(0 <= box["x"] and box["x"] + box["width"] <= first["width"] for box in first["boxes"])
    assert all(edge["path"].startswith("M ") for edge in first["edges"])
    assert render_tree_svg(scene) == render_tree_svg(scene)


def test_tree_renders_as_trusted_svg_and_validates_as_document() -> None:
    payload = parse_generic_response(json.dumps(_response(), ensure_ascii=False))
    assert payload["kind"] == GENERIC_KIND_TREE
    html = explainer_generic_templates.render_generic_html(
        title=payload["title"],
        summary=payload["summaryMarkdown"],
        scene=payload["scene"],
    )
    assert 'id="tree-node-root"' in html
    assert "根结点 [17|35]" in html
    assert "≤17" in html
    assert 'aria-label="B+ 树索引查找"' in html
    assert explainer_generic_templates.render_generic_html(
        title=payload["title"],
        summary=payload["summaryMarkdown"],
        scene=payload["scene"],
    ) == html
    document = explainer_generic_templates.build_generic_document(
        title=payload["title"],
        summary=payload["summaryMarkdown"],
        summary_markdown=payload["summaryMarkdown"],
        scene=payload["scene"],
    )
    document["demoShape"] = "tree"
    document["visualization"] = payload["visualization"]
    explainer_document.validate_explainer_document(document)
    explainer_document.validate_interactive_html(document["html"])
    assert tree_fallback_points(payload["scene"]) == [
        "根结点 [17|35]",
        "内部结点 [5|11]",
        "叶结点 1|3",
        "≤17",
        "≤5",
    ]


def test_invalid_tree_scene_degrades_to_text_with_stable_reason() -> None:
    response = _response()
    response["scene"]["edges"].append({"from": "root", "to": "ghost"})
    response["complexity"] = "static_card"
    response["steps"] = [{"label": "要点", "text": "根结点分到内部结点与叶结点。", "page": None}]
    parsed = explainer._parse_model_response(json.dumps(response, ensure_ascii=False))
    assert parsed["demoShape"] == "steps"
    assert parsed["demoFallbackReason"] == "scene:tree:edges"
    assert "visualization" not in parsed


def test_valid_tree_answer_records_tree_shape_without_degradation() -> None:
    parsed = explainer._parse_model_response(
        json.dumps(_response(), ensure_ascii=False)
    )
    assert parsed["demoShape"] == GENERIC_KIND_TREE
    assert parsed["demoFallbackReason"] is None
    assert parsed["generic"]["kind"] == GENERIC_KIND_TREE

def test_tree_layout_caps_cycles_and_keeps_wide_rows_from_overlapping() -> None:
    nodes = [{"id": f"n{index}", "label": f"结点 {index}"} for index in range(12)]
    edges = [{"from": f"n{index}", "to": f"n{(index + 1) % 12}"} for index in range(12)]
    scene = parse_generic_scene(
        GENERIC_KIND_TREE, {"kind": GENERIC_KIND_TREE, "nodes": nodes, "edges": edges}
    )
    layout = tree_layout(scene)
    assert layout["height"] <= 4000
    row = sorted(layout["boxes"], key=lambda box: box["x"])
    for left, right in zip(row, row[1:]):
        assert left["x"] + left["width"] <= right["x"]
    assert render_tree_svg(scene).startswith("<svg")

