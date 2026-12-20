"""Declarative hierarchy tree scene, deterministic layout and trusted SVG renderer."""

from __future__ import annotations

import html
import re
from collections.abc import Mapping
from typing import Any

from app.services.explainer_generic_contract_base import (
    GENERIC_KIND_TREE,
    GenericContractError,
    check_keys as _check_keys,
    mapping as _mapping,
    optional_text as _optional_text,
    text as _text,
)
from app.services.explainer_svg_visualization import render_svg_visualization_html

TREE_LAYOUTS = ("tree", "flow")
MIN_TREE_NODES = 2
MAX_TREE_NODES = 12
MAX_TREE_EDGES = 24
TREE_NODE_ID_LENGTH = 16
TREE_NODE_LABEL_LENGTH = 32
TREE_NODE_GROUP_LENGTH = 24
TREE_EDGE_LABEL_LENGTH = 24

_ACCENT = "#1d4ed8"
_INK = "#18181b"
_MUTED = "#71717a"

TREE_WIDTH = 720
TREE_PADDING = 24
TREE_NODE_HEIGHT = 44
TREE_ROW_GAP = 84
TREE_MIN_NODE_WIDTH = 44
TREE_MAX_NODE_WIDTH = 180

_NODE_ID_RE = re.compile(rf"^[A-Za-z0-9_-]{{1,{TREE_NODE_ID_LENGTH}}}$")


def _round(value: float) -> float:
    return round(value * 10) / 10


def _parse_nodes(raw: Any) -> list[dict[str, str]]:
    if not isinstance(raw, list) or not (MIN_TREE_NODES <= len(raw) <= MAX_TREE_NODES):
        raise GenericContractError("tree:nodes")
    nodes: list[dict[str, str]] = []
    seen: set[str] = set()
    for item in raw:
        item = _mapping(item, "tree:nodes")
        _check_keys(
            item, frozenset({"id", "label"}), frozenset({"group"}), "tree:nodes"
        )
        node_id = item.get("id")
        if not isinstance(node_id, str) or not _NODE_ID_RE.match(node_id):
            raise GenericContractError("tree:nodes")
        if node_id in seen:
            raise GenericContractError("tree:nodes")
        seen.add(node_id)
        entry: dict[str, str] = {
            "id": node_id,
            "label": _text(item.get("label"), TREE_NODE_LABEL_LENGTH, "tree:nodes"),
        }
        group = _optional_text(item.get("group"), TREE_NODE_GROUP_LENGTH, "tree:nodes")
        if group is not None:
            entry["group"] = group
        nodes.append(entry)
    return nodes


def _parse_edges(raw: Any, node_ids: set[str]) -> list[dict[str, str]]:
    if raw is None:
        return []
    if not isinstance(raw, list) or len(raw) > MAX_TREE_EDGES:
        raise GenericContractError("tree:edges")
    edges: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for item in raw:
        item = _mapping(item, "tree:edges")
        _check_keys(item, frozenset({"from", "to"}), frozenset({"label"}), "tree:edges")
        sender = item.get("from")
        recipient = item.get("to")
        if (
            not isinstance(sender, str)
            or not isinstance(recipient, str)
            or sender not in node_ids
            or recipient not in node_ids
            or sender == recipient
            or (sender, recipient) in seen
        ):
            raise GenericContractError("tree:edges")
        seen.add((sender, recipient))
        entry: dict[str, str] = {"from": sender, "to": recipient}
        label = _optional_text(item.get("label"), TREE_EDGE_LABEL_LENGTH, "tree:edges")
        if label is not None:
            entry["label"] = label
        edges.append(entry)
    return edges


def parse_tree_scene(scene: Mapping[str, Any]) -> dict[str, Any]:
    scene = _mapping(scene, "tree:scene")
    _check_keys(
        scene,
        frozenset({"nodes"}),
        frozenset({"layout", "edges", "kind"}),
        "tree:scene",
    )
    if "kind" in scene and scene.get("kind") != GENERIC_KIND_TREE:
        raise GenericContractError("tree:scene")
    layout = scene.get("layout")
    if layout is None:
        layout = "tree"
    if layout not in TREE_LAYOUTS:
        raise GenericContractError("tree:layout")
    nodes = _parse_nodes(scene.get("nodes"))
    edges = _parse_edges(scene.get("edges"), {node["id"] for node in nodes})
    return {
        "kind": GENERIC_KIND_TREE,
        "layout": layout,
        "nodes": nodes,
        "edges": edges,
    }


def tree_layout(scene: Mapping[str, Any]) -> dict[str, Any]:
    nodes = scene["nodes"]
    edges = scene["edges"]
    layer_of = {node["id"]: 0 for node in nodes}
    for _ in range(len(nodes)):
        changed = False
        for edge in edges:
            sender = layer_of.get(edge["from"])
            recipient = layer_of.get(edge["to"])
            if sender is None or recipient is None:
                continue
            candidate = min(sender + 1, len(nodes) - 1)
            if recipient < candidate:
                layer_of[edge["to"]] = candidate
                changed = True
        if not changed:
            break
    rows: list[list[dict[str, str]]] = []
    for node in nodes:
        layer = layer_of.get(node["id"], 0)
        while len(rows) <= layer:
            rows.append([])
        rows[layer].append(node)
    row_count = max(len(rows), 1)
    slot_count = max((len(row) for row in rows), default=1)
    inner_width = TREE_WIDTH - TREE_PADDING * 2
    box_width = max(
        TREE_MIN_NODE_WIDTH,
        min(TREE_MAX_NODE_WIDTH, int(inner_width / slot_count) - 12),
    )
    slot_width = inner_width / slot_count
    boxes: list[dict[str, Any]] = []
    for row_index, row in enumerate(rows):
        for column_index, node in enumerate(row):
            boxes.append(
                {
                    "id": node["id"],
                    "label": node["label"],
                    **({"group": node["group"]} if "group" in node else {}),
                    "x": _round(
                        TREE_PADDING + slot_width * (column_index + 0.5) - box_width / 2
                    ),
                    "y": _round(TREE_PADDING + row_index * TREE_ROW_GAP),
                    "width": box_width,
                    "height": TREE_NODE_HEIGHT,
                }
            )
    by_id = {box["id"]: box for box in boxes}
    paths: list[dict[str, Any]] = []
    for edge in edges:
        sender = by_id.get(edge["from"])
        recipient = by_id.get(edge["to"])
        if sender is None or recipient is None:
            continue
        paths.append(
            {
                **edge,
                "path": _edge_path(sender, recipient),
                "labelAt": _edge_midpoint(sender, recipient),
            }
        )
    return {
        "width": TREE_WIDTH,
        "height": TREE_PADDING * 2
        + TREE_NODE_HEIGHT
        + max(row_count - 1, 0) * TREE_ROW_GAP,
        "boxes": boxes,
        "edges": paths,
    }


def _edge_midpoint(
    sender: Mapping[str, Any], recipient: Mapping[str, Any]
) -> dict[str, float]:
    if recipient["y"] > sender["y"]:
        return {
            "x": _round(
                (
                    sender["x"]
                    + sender["width"] / 2
                    + recipient["x"]
                    + recipient["width"] / 2
                )
                / 2
            ),
            "y": _round((sender["y"] + sender["height"] + recipient["y"]) / 2),
        }
    return {
        "x": _round(
            (sender["x"] + sender["width"] + recipient["x"] + recipient["width"]) / 2
        ),
        "y": _round(
            (
                sender["y"]
                + sender["height"] / 2
                + recipient["y"]
                + recipient["height"] / 2
            )
            / 2
        ),
    }


def _edge_path(sender: Mapping[str, Any], recipient: Mapping[str, Any]) -> str:
    if recipient["y"] > sender["y"]:
        x1 = _round(sender["x"] + sender["width"] / 2)
        y1 = _round(sender["y"] + sender["height"])
        x2 = _round(recipient["x"] + recipient["width"] / 2)
        y2 = _round(recipient["y"])
        bend = _round(max((y2 - y1) / 2, 10))
        return (
            f"M {x1} {y1} C {x1} {_round(y1 + bend)}, "
            f"{x2} {_round(y2 - bend)}, {x2} {y2}"
        )
    x1 = _round(sender["x"] + sender["width"])
    y1 = _round(sender["y"] + sender["height"] / 2)
    x2 = _round(recipient["x"] + recipient["width"])
    y2 = _round(recipient["y"] + recipient["height"] / 2)
    offset = _round(min(x1, x2) + 28)
    return f"M {x1} {y1} C {offset} {y1}, {offset} {y2}, {x2} {y2}"


def _escape(value: Any) -> str:
    return html.escape(str(value), quote=False)


def render_tree_svg(scene: Mapping[str, Any]) -> str:
    layout = tree_layout(scene)
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" '
        f'viewBox="0 0 {layout["width"]} {layout["height"]}">'
    ]
    for edge in layout["edges"]:
        parts.append(
            f'<path d="{edge["path"]}" fill="none" '
            f'stroke="{_ACCENT}" stroke-width="1.5"></path>'
        )
        if edge.get("label"):
            parts.append(
                f'<text x="{edge["labelAt"]["x"]}" '
                f'y="{_round(edge["labelAt"]["y"] - 6)}" '
                f'font-size="11" text-anchor="middle" fill="{_MUTED}">'
                f'{_escape(edge["label"])}</text>'
            )
    for box in layout["boxes"]:
        center_x = _round(box["x"] + box["width"] / 2)
        label_y = _round(box["y"] + (22 if box.get("group") else 28))
        parts.append(f'<g id="tree-node-{_escape(box["id"])}">')
        parts.append(
            f'<rect x="{box["x"]}" y="{box["y"]}" width="{box["width"]}" '
            f'height="{box["height"]}" rx="8" fill="#eff6ff" stroke="{_ACCENT}"></rect>'
        )
        parts.append(
            f'<text x="{center_x}" y="{label_y}" font-size="13" text-anchor="middle" '
            f'fill="{_INK}">{_escape(box["label"])}</text>'
        )
        if box.get("group"):
            parts.append(
                f'<text x="{center_x}" y="{_round(box["y"] + 37)}" font-size="10" '
                f'text-anchor="middle" fill="{_MUTED}">{_escape(box["group"])}</text>'
            )
        parts.append("</g>")
    parts.append("</svg>")
    return "".join(parts)


def tree_fallback_points(scene: Mapping[str, Any]) -> list[str]:
    points = [node["label"] for node in scene.get("nodes", [])]
    for edge in scene.get("edges", []):
        label = edge.get("label")
        points.append(label or f"{edge['from']} → {edge['to']}")
    return points


def render_tree_html(
    *,
    title: str,
    summary: str,
    scene: Mapping[str, Any],
    snapshot_template: str,
) -> str:
    parsed = parse_tree_scene(scene)
    return render_svg_visualization_html(
        title=title,
        summary=summary,
        svg=render_tree_svg(parsed),
        snapshot_template=snapshot_template,
    )
