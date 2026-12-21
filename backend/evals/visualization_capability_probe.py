"""One-off deterministic probe for visualization capability tiers, degradation, and eval prototypes.

This module is a probe, not product code. It calls the real explainer parsers,
renderers, persistence validator, SVG allowlist, demo contract, and the real
OpenUI TypeScript validator through Node. It makes zero provider/network calls.
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import math
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_ROOT = REPO_ROOT / "backend"
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.services import (
    explainer_demo_contract as demo_contract,  # noqa: E402
    explainer_demo_templates as demo_templates,  # noqa: E402
    explainer_document,  # noqa: E402
    explainer_fallback,  # noqa: E402
    explainer_generic_formula as generic_formula,  # noqa: E402
    explainer_generic_templates,  # noqa: E402
    explainer_svg_visualization as svg_viz,  # noqa: E402
    interactive_explainer_service as explainer,  # noqa: E402
)
from tests.explainer_b04_2d_samples import B04_SAMPLE_BY_ID  # noqa: E402
from tests.explainer_b04_100_fixtures import B04_100_FIXTURE_BY_ID  # noqa: E402

SAMPLE_PATH = REPO_ROOT / "experiments" / "visualization-capability" / "frozen_sample.json"
OUT_DIR = REPO_ROOT / "backend" / "evals" / "out" / "visualization-capability"
ALL_FIXTURES = {**B04_SAMPLE_BY_ID, **B04_100_FIXTURE_BY_ID}

LAYER_LABELS = {
    "flow_mechanism": "流程/机制",
    "structure_hierarchy": "结构/层级",
    "parameter_relation": "参数关系",
    "algorithm_trace": "算法追踪",
    "pure_definition": "纯定义",
    "geometry_vector": "几何/向量",
}

SVG_BPLUS = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 720 420">
  <g id="bplus-root">
    <rect x="250" y="20" width="220" height="44" rx="8" fill="#eff6ff" stroke="#1d4ed8"></rect>
    <text x="360" y="48" font-size="14" text-anchor="middle" fill="#18181b">根结点 [17 | 35]</text>
  </g>
  <line x1="330" y1="64" x2="180" y2="140" stroke="#1d4ed8" stroke-width="1.5"></line>
  <line x1="390" y1="64" x2="540" y2="140" stroke="#1d4ed8" stroke-width="1.5"></line>
  <g id="bplus-left">
    <rect x="70" y="140" width="220" height="44" rx="8" fill="#eff6ff" stroke="#93c5fd"></rect>
    <text x="180" y="168" font-size="14" text-anchor="middle" fill="#18181b">内部结点 [5 | 11]</text>
  </g>
  <g id="bplus-right">
    <rect x="430" y="140" width="220" height="44" rx="8" fill="#eff6ff" stroke="#93c5fd"></rect>
    <text x="540" y="168" font-size="14" text-anchor="middle" fill="#18181b">内部结点 [23 | 29]</text>
  </g>
  <line x1="140" y1="184" x2="100" y2="260" stroke="#1d4ed8" stroke-width="1.5"></line>
  <line x1="220" y1="184" x2="260" y2="260" stroke="#1d4ed8" stroke-width="1.5"></line>
  <line x1="500" y1="184" x2="460" y2="260" stroke="#1d4ed8" stroke-width="1.5"></line>
  <line x1="580" y1="184" x2="620" y2="260" stroke="#1d4ed8" stroke-width="1.5"></line>
  <g id="bplus-leaf-a">
    <rect x="30" y="260" width="140" height="40" rx="8" fill="#f8fafc" stroke="#93c5fd"></rect>
    <text x="100" y="286" font-size="13" text-anchor="middle" fill="#18181b">叶结点 1 | 3</text>
  </g>
  <g id="bplus-leaf-b">
    <rect x="190" y="260" width="140" height="40" rx="8" fill="#f8fafc" stroke="#93c5fd"></rect>
    <text x="260" y="286" font-size="13" text-anchor="middle" fill="#18181b">叶结点 5 | 7</text>
  </g>
  <g id="bplus-leaf-c">
    <rect x="390" y="260" width="140" height="40" rx="8" fill="#f8fafc" stroke="#93c5fd"></rect>
    <text x="460" y="286" font-size="13" text-anchor="middle" fill="#18181b">叶结点 19 | 23</text>
  </g>
  <g id="bplus-leaf-d">
    <rect x="550" y="260" width="140" height="40" rx="8" fill="#f8fafc" stroke="#93c5fd"></rect>
    <text x="620" y="286" font-size="13" text-anchor="middle" fill="#18181b">叶结点 29 | 35</text>
  </g>
  <line x1="170" y1="280" x2="190" y2="280" stroke="#1d4ed8" stroke-width="1.5" stroke-dasharray="4 3"></line>
  <line x1="330" y1="280" x2="390" y2="280" stroke="#1d4ed8" stroke-width="1.5" stroke-dasharray="4 3"></line>
  <line x1="530" y1="280" x2="550" y2="280" stroke="#1d4ed8" stroke-width="1.5" stroke-dasharray="4 3"></line>
</svg>"""

SVG_MORPHEME = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 720 320">
  <g id="morph-word">
    <rect x="250" y="20" width="220" height="44" rx="8" fill="#eff6ff" stroke="#1d4ed8"></rect>
    <text x="360" y="48" font-size="14" text-anchor="middle" fill="#18181b">unhappiness</text>
  </g>
  <line x1="300" y1="64" x2="150" y2="150" stroke="#1d4ed8" stroke-width="1.5"></line>
  <line x1="360" y1="64" x2="360" y2="150" stroke="#1d4ed8" stroke-width="1.5"></line>
  <line x1="420" y1="64" x2="570" y2="150" stroke="#1d4ed8" stroke-width="1.5"></line>
  <g id="morph-prefix">
    <rect x="70" y="150" width="160" height="44" rx="8" fill="#f8fafc" stroke="#93c5fd"></rect>
    <text x="150" y="178" font-size="14" text-anchor="middle" fill="#18181b">前缀 un-</text>
  </g>
  <g id="morph-root">
    <rect x="280" y="150" width="160" height="44" rx="8" fill="#f8fafc" stroke="#93c5fd"></rect>
    <text x="360" y="178" font-size="14" text-anchor="middle" fill="#18181b">词根 happy</text>
  </g>
  <g id="morph-suffix">
    <rect x="490" y="150" width="160" height="44" rx="8" fill="#f8fafc" stroke="#93c5fd"></rect>
    <text x="570" y="178" font-size="14" text-anchor="middle" fill="#18181b">后缀 -ness</text>
  </g>
</svg>"""

TEXT_ALT_OVERRIDES = {
    "net_tcp_handshake": "TCP 三次握手：客户端发 SYN，服务端回 SYN+ACK，客户端回 ACK；往返顺序完成，双方进入 ESTABLISHED。",
    "net_dns_recursive": "DNS 递归解析：客户端向本地解析器发起递归查询，解析器依次询问根服务器、.com 服务器与权威服务器，最后返回 A 记录。",
    "db_commit_rollback": "事务提交：BEGIN 后先写 WAL 日志，日志落盘后写数据页，最后 COMMIT 提交成功；回滚则撤销未提交写入。",
    "tcp_handshake_demo_contract": "TCP 三次握手：客户端发 SYN，服务端回 SYN+ACK，客户端回 ACK；双向确认后双方进入 ESTABLISHED。",
    "quadratic_param_demo": "二次函数 y=a(x−h)²+k：a 决定开口，h 决定对称轴，k 决定顶点纵坐标；判别式与根随参数变化。",
    "trace_binary_search_legacy": "二分查找：每轮取中点比较，根据结果缩小搜索区间，并移动 low/high/mid 指针直到命中。",
}

SEMANTIC_CONCEPTS = {
    "net_tcp_handshake": ["SYN", "SYN+ACK", "ACK", "ESTABLISHED", "往返"],
    "net_dns_recursive": ["递归", "根服务器", ".com", "权威服务器", "A 记录"],
    "db_commit_rollback": ["WAL", "日志", "数据页", "COMMIT"],
    "tcp_handshake_demo_contract": ["SYN", "SYN+ACK", "ACK", "ESTABLISHED", "双向"],
    "db_bplus_index": ["根结点", "内部结点", "叶结点", "链表"],
    "lang_morpheme_split": ["un-", "happy", "-ness", "词根"],
    "algo_bfs": ["队列", "A", "B", "C", "D", "E"],
    "math_exp_vs_quadratic": ["指数", "二次", "坐标系", "增长"],
    "relation_quadratic_clip": ["抛物线", "系数", "裁剪", "缩放"],
    "physics_projectile": ["初速度", "轨迹", "峰值"],
    "quadratic_param_demo": ["a", "h", "k", "顶点", "对称轴", "判别式", "根"],
    "trace_binary_search_legacy": ["区间", "指针", "命中", "中点"],
    "algo_bubble_pass": ["冒泡", "交换", "相邻", "比较"],
    "trace_swap_only": ["交换", "数组", "指针"],
    "pure_definition_bst": ["左子树", "右子树", "根结点", "二叉搜索树"],
    "human_civilization_compare": ["文字", "城市", "礼制"],
    "eval_deep_05_base_rate": ["基础概率", "真阳性", "假阳性"],
    "math_complex_vector": ["实部", "虚部", "模长", "夹角"],
    "geo_quadrant_vector": ["象限", "夹角"],
    "vector_deg_negative": ["负分量", "角度", "模长"],
}

SVG_BFS = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 720 360">
  <g id="bfs-a"><circle cx="360" cy="60" r="26" fill="#eff6ff" stroke="#1d4ed8"></circle><text x="360" y="66" font-size="14" text-anchor="middle" fill="#18181b">A</text></g>
  <line x1="336" y1="78" x2="204" y2="156" stroke="#1d4ed8" stroke-width="1.5"></line>
  <line x1="384" y1="78" x2="516" y2="156" stroke="#1d4ed8" stroke-width="1.5"></line>
  <g id="bfs-b"><circle cx="180" cy="180" r="26" fill="#f8fafc" stroke="#93c5fd"></circle><text x="180" y="186" font-size="14" text-anchor="middle" fill="#18181b">B</text></g>
  <g id="bfs-c"><circle cx="540" cy="180" r="26" fill="#f8fafc" stroke="#93c5fd"></circle><text x="540" y="186" font-size="14" text-anchor="middle" fill="#18181b">C</text></g>
  <line x1="156" y1="198" x2="104" y2="276" stroke="#1d4ed8" stroke-width="1.5"></line>
  <line x1="204" y1="198" x2="256" y2="276" stroke="#1d4ed8" stroke-width="1.5"></line>
  <g id="bfs-d"><circle cx="80" cy="300" r="26" fill="#f8fafc" stroke="#93c5fd"></circle><text x="80" y="306" font-size="14" text-anchor="middle" fill="#18181b">D</text></g>
  <g id="bfs-e"><circle cx="280" cy="300" r="26" fill="#f8fafc" stroke="#93c5fd"></circle><text x="280" y="306" font-size="14" text-anchor="middle" fill="#18181b">E</text></g>
  <text x="360" y="330" font-size="13" text-anchor="middle" fill="#71717a">队列：A → B → C → D → E</text>
</svg>"""


def plan(needed: bool, kind: str, genre: str, rationale: str, intent: str) -> dict[str, Any]:
    return {
        "needed": needed,
        "type": kind,
        "medium": kind,
        "genre": genre,
        "rationale": rationale,
        "learningIntent": intent,
    }


def fixture_response(fixture_id: str, genre: str, rationale: str, intent: str) -> dict[str, Any]:
    fixture = ALL_FIXTURES[fixture_id]
    return {
        "title": fixture["title"],
        "summaryMarkdown": fixture["summary_markdown"],
        "complexity": "interactive",
        "steps": [],
        "scene": copy.deepcopy(fixture["scene"]),
        "visualization": plan(True, "declarative_scene", genre, rationale, intent),
    }


def svg_response(title: str, summary: str, svg: str, genre: str, rationale: str, intent: str) -> dict[str, Any]:
    return {
        "title": title,
        "summaryMarkdown": summary,
        "complexity": "interactive",
        "steps": [],
        "svg": svg,
        "visualization": plan(True, "inline_svg", genre, rationale, intent),
    }


def steps_response(title: str, summary: str, steps: list[str], rationale: str, intent: str) -> dict[str, Any]:
    return {
        "title": title,
        "summaryMarkdown": summary,
        "complexity": "static_card",
        "steps": [{"label": "定义", "text": text, "page": None} for text in steps],
        "visualization": plan(False, "none", "纯定义", rationale, intent),
    }


def demo_mechanism_response() -> dict[str, Any]:
    return {
        "title": "TCP 三次握手（demo 契约）",
        "summaryMarkdown": "## TCP 三次握手\n\nSYN、SYN+ACK、ACK 三步完成双向序列号同步。",
        "complexity": "interactive",
        "steps": [],
        "demo": {
            "shape": "mechanism",
            "participants": [
                {"id": "client", "name": "客户端", "sub": "发起连接"},
                {"id": "server", "name": "服务端", "sub": "被动打开"},
            ],
            "messages": [
                {"from": "client", "to": "server", "label": "SYN seq=x", "note": "客户端选初始序列号"},
                {"from": "server", "to": "client", "label": "SYN+ACK seq=y ack=x+1", "note": "服务端确认并同步序列号"},
                {"from": "client", "to": "server", "label": "ACK ack=y+1", "note": "客户端确认"},
            ],
            "states": [
                {"after": 1, "values": {"client": "SYN_SENT", "server": "SYN_RCVD"}},
                {"after": 3, "values": {"client": "ESTABLISHED", "server": "ESTABLISHED"}},
            ],
            "verdicts": [
                {"after": 0, "text": "握手要同步初始序列号并确认双向可收发", "tone": "ok"},
                {"after": 3, "text": "三步完成，双向通道才可用", "tone": "warn"},
            ],
        },
        "visualization": plan(True, "mechanism", "流程/机制", "角色往返与状态迁移用 lifeline 更清楚。", "看懂三次握手的消息顺序与状态变化。"),
    }


def demo_param_response() -> dict[str, Any]:
    return {
        "title": "二次函数顶点式（demo 契约）",
        "summaryMarkdown": "## 二次函数顶点式\n\n拖动 a、h、k，观察抛物线、顶点、对称轴、判别式与根一起变化。",
        "complexity": "interactive",
        "steps": [],
        "demo": {
            "shape": "param",
            "family": "quadratic",
            "params": [
                {"id": "a", "label": "a", "min": -3, "max": 3, "step": 0.1, "value": 1},
                {"id": "h", "label": "h", "min": -5, "max": 5, "step": 0.1, "value": 0},
                {"id": "k", "label": "k", "min": -5, "max": 5, "step": 0.1, "value": 0},
            ],
            "readouts": ["vertex", "axis", "discriminant", "roots", "yIntercept"],
            "domain": {"xMin": -8, "xMax": 8, "yMin": -8, "yMax": 8},
        },
        "visualization": plan(True, "param", "参数关系", "系数与图像/派生量联动，滑杆比静态文字更直接。", "看懂 a、h、k 如何改变抛物线。"),
    }


def build_frozen_sample() -> dict[str, Any]:
    samples: list[dict[str, Any]] = []

    def add(
        sample_id: str,
        layer: str,
        source: str,
        source_kind: str,
        title: str,
        intent: str,
        response: dict[str, Any],
        assertions: dict[str, Any],
        text_alternative: str,
        provenance: str,
        openui_graphic: dict[str, Any] | None = None,
    ) -> None:
        text_alternative = TEXT_ALT_OVERRIDES.get(sample_id, text_alternative)
        entry: dict[str, Any] = {
            "id": sample_id,
            "layer": layer,
            "source": source,
            "sourceKind": source_kind,
            "title": title,
            "expectedLearningIntent": intent,
            "provenance": provenance,
            "candidateResponse": response,
            "assertions": assertions,
            "semanticConcepts": SEMANTIC_CONCEPTS.get(sample_id, []),
            "textAlternative": text_alternative,
        }
        if openui_graphic is not None:
            entry["openuiGraphic"] = openui_graphic
        samples.append(entry)

    for fid, intent, rationale in (
        ("net_tcp_handshake", "看懂 SYN、SYN+ACK、ACK 的往返顺序与双方状态迁移。", "多角色往返时序用消息箭头比文字更清楚。"),
        ("net_dns_recursive", "看懂客户端、本地解析器与各级服务器之间的递归查询顺序。", "递归解析是多角色往返时序。"),
        ("db_commit_rollback", "看懂事务提交/回滚时日志与数据库的写入顺序。", "提交与回滚是带状态的消息时序。"),
    ):
        fixture = ALL_FIXTURES[fid]
        add(
            fid,
            "flow_mechanism",
            f"backend/tests/explainer_b04_100_fixtures.py#{fid}",
            "existing_fixture",
            fixture["title"],
            intent,
            fixture_response(fid, "流程/时序", rationale, intent),
            {"htmlContains": list(fixture.get("html_contains", [])), "htmlExcludes": list(fixture.get("html_excludes", []))},
            f"{fixture['title']}：{intent}",
            "existing B04 fixture scene wrapped with an explicit visualization plan",
        )

    add(
        "tcp_handshake_demo_contract",
        "flow_mechanism",
        "backend/app/services/explainer_demo_contract.py#DEMO_CONTRACT_PROMPT",
        "contract_example",
        "TCP 三次握手（demo 契约）",
        "看懂三次握手的消息顺序、状态与判定。",
        demo_mechanism_response(),
        {"htmlContains": ['id="msg-1"', 'id="msg-3"', 'id="state-client"', 'id="state-server"', 'SYN+ACK'], "htmlExcludes": []},
        "TCP 三次握手：客户端发 SYN，服务端回 SYN+ACK，客户端回 ACK；双方从初始状态进入 ESTABLISHED。",
        "demo mechanism contract example from DEMO_CONTRACT_PROMPT",
    )

    add(
        "db_bplus_index",
        "structure_hierarchy",
        "backend/tests/explainer_b04_100_scenarios.py#db_bplus_index",
        "scenario_catalog",
        "B+ 树索引查找",
        "看懂根结点、内部结点与叶结点之间的层级与叶链表。",
        svg_response(
            "B+ 树索引查找",
            "## B+ 树索引\n\n根结点分流到内部结点，内部结点再定位到有序叶结点，叶结点之间用链表相连。",
            SVG_BPLUS,
            "结构/层级关系图",
            "B+ 树的父子层级与叶链表用节点连线更清楚。",
            "看懂根结点、内部结点与叶结点之间的层级与叶链表。",
        ),
        {"htmlContains": ["根结点", "内部结点", "叶结点", 'viewBox="0 0 720 420"'], "htmlExcludes": []},
        "B+ 树：根结点 [17|35] 分到两个内部结点，再分到四个有序叶结点；叶结点之间有链表。",
        "B04 scenario db_bplus_index (no fixture) + probe-authored minimal static SVG",
        {
            "layout": "tree",
            "nodes": [
                {"id": "root", "label": "根结点 [17|35]"},
                {"id": "il", "label": "内部结点 [5|11]"},
                {"id": "ir", "label": "内部结点 [23|29]"},
                {"id": "la", "label": "叶结点 1|3"},
                {"id": "lb", "label": "叶结点 5|7"},
                {"id": "lc", "label": "叶结点 19|23"},
                {"id": "ld", "label": "叶结点 29|35"},
            ],
            "edges": [
                {"from": "root", "to": "il"}, {"from": "root", "to": "ir"},
                {"from": "il", "to": "la"}, {"from": "il", "to": "lb"},
                {"from": "ir", "to": "lc"}, {"from": "ir", "to": "ld"},
                {"from": "la", "to": "lb"}, {"from": "lb", "to": "lc"}, {"from": "lc", "to": "ld"},
            ],
        },
    )

    add(
        "lang_morpheme_split",
        "structure_hierarchy",
        "backend/tests/explainer_b04_100_scenarios.py#lang_morpheme_split",
        "scenario_catalog",
        "词根词缀拆解",
        "看懂前缀、词根、后缀如何组成单词并改变词义。",
        svg_response(
            "词根词缀拆解",
            "## 词根词缀\n\nunhappiness 由前缀 un-、词根 happy、后缀 -ness 组成。",
            SVG_MORPHEME,
            "结构/层级关系图",
            "词素层级用节点连线比线性文字更清楚。",
            "看懂前缀、词根、后缀如何组成单词并改变词义。",
        ),
        {"htmlContains": ["unhappiness", "前缀 un-", "词根 happy", "后缀 -ness", 'viewBox="0 0 720 320"'], "htmlExcludes": []},
        "unhappiness = un-（否定）+ happy（词根）+ -ness（名词后缀）。",
        "B04 scenario lang_morpheme_split (no fixture) + probe-authored minimal static SVG",
        {
            "layout": "tree",
            "nodes": [
                {"id": "word", "label": "unhappiness"},
                {"id": "prefix", "label": "前缀 un-"},
                {"id": "root", "label": "词根 happy"},
                {"id": "suffix", "label": "后缀 -ness"},
            ],
            "edges": [
                {"from": "word", "to": "prefix"},
                {"from": "word", "to": "root"},
                {"from": "word", "to": "suffix"},
            ],
        },
    )

    add(
        "algo_bfs",
        "structure_hierarchy",
        "backend/tests/explainer_b04_100_scenarios.py#algo_bfs",
        "scenario_catalog",
        "广度优先搜索",
        "看懂 BFS 按层扩展与队列顺序的图拓扑。",
        svg_response(
            "广度优先搜索",
            "## 广度优先搜索\n\n从 A 出发，按队列顺序访问 B、C，再访问下一层 D、E。",
            SVG_BFS,
            "图拓扑/层级关系图",
            "图的节点与边用图拓扑比文字更清楚。",
            "看懂 BFS 按层扩展与队列顺序的图拓扑。",
        ),
        {"htmlContains": ["队列：A → B → C → D → E", 'id="bfs-a"', 'id="bfs-e"', 'viewBox="0 0 720 360"'], "htmlExcludes": []},
        "BFS 从 A 出发：队列 A → B → C → D → E，先访问同层再进入下一层。",
        "B04 scenario algo_bfs (no fixture) + probe-authored minimal static SVG",
        {
            "layout": "flow",
            "nodes": [
                {"id": "a", "label": "A"}, {"id": "b", "label": "B"}, {"id": "c", "label": "C"},
                {"id": "d", "label": "D"}, {"id": "e", "label": "E"},
            ],
            "edges": [
                {"from": "a", "to": "b"}, {"from": "a", "to": "c"},
                {"from": "b", "to": "d"}, {"from": "b", "to": "e"},
            ],
        },
    )

    for fid, intent, rationale in (
        ("math_exp_vs_quadratic", "看懂指数与二次增长在同一坐标系中的差异。", "多曲线对比用函数图像更清楚。"),
        ("relation_quadratic_clip", "看懂系数 a 缩放抛物线以及越界裁剪。", "参数与曲线联动用函数图像更清楚。"),
        ("physics_projectile", "看懂初速度与抛体轨迹峰值的关系。", "参数与轨迹联动用函数图像更清楚。"),
    ):
        fixture = ALL_FIXTURES[fid]
        add(
            fid,
            "parameter_relation",
            f"backend/tests/explainer_b04_100_fixtures.py#{fid}",
            "existing_fixture",
            fixture["title"],
            intent,
            fixture_response(fid, "函数曲线/参数关系", rationale, intent),
            {"htmlContains": list(fixture.get("html_contains", [])), "htmlExcludes": list(fixture.get("html_excludes", []))},
            f"{fixture['title']}：{intent}",
            "existing B04 fixture relation scene wrapped with an explicit visualization plan",
        )

    add(
        "quadratic_param_demo",
        "parameter_relation",
        "backend/app/services/explainer_demo_contract.py#DEMO_CONTRACT_PROMPT",
        "contract_example",
        "二次函数顶点式（demo 契约）",
        "看懂 a、h、k 如何改变抛物线、顶点、对称轴、判别式与根。",
        demo_param_response(),
        {"htmlContains": ['id="param-a"', 'id="param-h"', 'id="param-k"', 'id="readout-vertex"', 'id="readout-roots"'], "htmlExcludes": []},
        "二次函数 y=a(x−h)²+k：a 决定开口，h 决定对称轴，k 决定顶点纵坐标。",
        "demo param contract example from DEMO_CONTRACT_PROMPT",
    )

    for fid, intent, rationale in (
        ("trace_binary_search_legacy", "看懂二分查找每步的区间、指针与命中位置。", "数组区间与指针随步骤变化，用轨迹图更清楚。"),
        ("algo_bubble_pass", "看懂冒泡排序单趟交换中相邻元素的比较与交换。", "数组元素交换与指针变化用轨迹图更清楚。"),
        ("trace_swap_only", "看懂交换步骤如何改变数组与指针位置。", "可变数组与交换步骤用轨迹图更清楚。"),
    ):
        fixture = ALL_FIXTURES[fid]
        add(
            fid,
            "algorithm_trace",
            f"backend/tests/explainer_b04_100_fixtures.py#{fid}",
            "existing_fixture",
            fixture["title"],
            intent,
            fixture_response(fid, "算法追踪", rationale, intent),
            {"htmlContains": list(fixture.get("html_contains", [])), "htmlExcludes": list(fixture.get("html_excludes", []))},
            f"{fixture['title']}：{intent}",
            "existing B04 fixture trace scene wrapped with an explicit visualization plan",
        )

    add(
        "pure_definition_bst",
        "pure_definition",
        "backend/tests/test_explainer_svg_visualization.py#needed_false_definition",
        "test_fixture",
        "什么是二叉搜索树",
        "记住左子树、右子树与根结点的大小关系，文字已足够。",
        steps_response(
            "什么是二叉搜索树",
            "## 二叉搜索树\n\n左子树结点都小于根结点，右子树结点都大于根结点。",
            ["左小右大，且左右子树也都是二叉搜索树。"],
            "这是一条定义，文字已经足够说明，不需要额外画图。",
            "记住左右子树与根结点的大小关系。",
        ),
        {"htmlContains": ["左子树", "右子树", "根结点"], "htmlExcludes": []},
        "二叉搜索树：左子树结点都小于根结点，右子树结点都大于根结点，左右子树也分别是二叉搜索树。",
        "existing needed=false pure-definition test fixture",
    )

    add(
        "human_civilization_compare",
        "pure_definition",
        "backend/tests/explainer_b04_100_scenarios.py#human_civilization_compare",
        "scenario_catalog",
        "文明维度对比",
        "用文字对照说清文字、城市、礼制三个定义维度，不硬造图形。",
        steps_response(
            "文明维度对比",
            "## 文明维度对比\n\n从文字、城市与礼制三个维度比较早期文明。",
            ["文字：记录与传递制度信息。", "城市：人口与分工聚集的空间。", "礼制：等级与秩序的规范。"],
            "概念对照用分步文字已经足够，不需要图形。",
            "说清三个定义维度及其区别。",
        ),
        {"htmlContains": ["文字", "城市", "礼制"], "htmlExcludes": []},
        "文明三维度：文字用于记录与传递制度信息，城市是人口与分工聚集空间，礼制是等级与秩序规范。",
        "B04 scenario human_civilization_compare (no fixture) + probe-authored static steps",
    )

    add(
        "eval_deep_05_base_rate",
        "pure_definition",
        "backend/evals/coach_case_review_cases.json#deep-05",
        "eval_case",
        "检测准确率与基础概率",
        "说清基础概率、假阳性、真阳性三个定义，文字已足够。",
        steps_response(
            "检测准确率与基础概率",
            "## 基础概率\n\n检测准确率 90% 不等于阳性后患病概率 90%。",
            ["基础概率：人群中真正患病的比例。", "真阳性：有病且检测为阳性。", "假阳性：无病但检测为阳性。"],
            "这是概率概念定义，文字和分步说明已经足够。",
            "区分基础概率、真阳性与假阳性。",
        ),
        {"htmlContains": ["基础概率", "真阳性", "假阳性"], "htmlExcludes": []},
        "检测准确率 90% 同时包含真阳性与假阳性；基础概率低时，阳性中假阳性可能更多。",
        "eval case deep-05 topic + probe-authored static steps",
    )

    for fid, intent, rationale in (
        ("math_complex_vector", "看懂复数平面向量的实部、虚部、模长与夹角。", "向量分量、模长与夹角用几何图更清楚。"),
        ("geo_quadrant_vector", "看懂向量所在象限与夹角方向。", "向量象限与夹角用几何图更清楚。"),
        ("vector_deg_negative", "看懂负分量向量的角度与模长。", "负分量向量的方向用几何图更清楚。"),
    ):
        fixture = ALL_FIXTURES[fid]
        add(
            fid,
            "geometry_vector",
            f"backend/tests/explainer_b04_100_fixtures.py#{fid}",
            "existing_fixture",
            fixture["title"],
            intent,
            fixture_response(fid, "几何/向量", rationale, intent),
            {"htmlContains": list(fixture.get("html_contains", [])), "htmlExcludes": list(fixture.get("html_excludes", []))},
            f"{fixture['title']}：{intent}",
            "existing B04 fixture vector scene wrapped with an explicit visualization plan",
        )

    payload = {
        "schema": "visualization-capability-frozen-sample/v1",
        "frozenAt": "2026-12-21",
        "sourceNote": (
            "Stratified frozen sample drawn from existing B04 fixtures/scenarios, the demo contract, "
            "the SVG pure-definition test fixture, and backend/evals/coach_case_review_cases.json. "
            "No provider calls; candidate responses are deterministic fixtures."
        ),
        "layers": LAYER_LABELS,
        "samples": samples,
    }
    payload["sha256"] = hashlib.sha256(
        json.dumps(payload["samples"], ensure_ascii=False, sort_keys=True).encode("utf-8")
    ).hexdigest()
    return payload


def load_sample(freeze: bool) -> dict[str, Any]:
    if freeze or not SAMPLE_PATH.exists():
        payload = build_frozen_sample()
        SAMPLE_PATH.parent.mkdir(parents=True, exist_ok=True)
        SAMPLE_PATH.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    payload = json.loads(SAMPLE_PATH.read_text(encoding="utf-8"))
    digest = hashlib.sha256(
        json.dumps(payload["samples"], ensure_ascii=False, sort_keys=True).encode("utf-8")
    ).hexdigest()
    if payload.get("sha256") != digest:
        raise SystemExit("frozen sample sha256 mismatch; re-freeze deliberately with --freeze")
    return payload


NODE_LOADER = """export async function resolve(specifier, context, nextResolve) {
  try { return await nextResolve(specifier, context) } catch (err) {
    if (err && err.code === 'ERR_MODULE_NOT_FOUND' && !specifier.endsWith('.ts') &&
        (specifier.startsWith('.') || specifier.startsWith('/'))) {
      return await nextResolve(specifier + '.ts', context)
    }
    throw err
  }
}
"""

NODE_HARNESS = """import { register } from 'node:module'
import { pathToFileURL } from 'node:url'
import fs from 'node:fs'

register(new URL('./loader.mjs', import.meta.url).href)
const root = process.argv[2]
const request = JSON.parse(fs.readFileSync(process.argv[3], 'utf8'))
const { validateOpenUIDocument } = await import(pathToFileURL(root + '/frontend/src/lib/workspace/openui/validate.ts').href)
const { layoutDiagram, plotGeometry } = await import(pathToFileURL(root + '/frontend/src/lib/workspace/openui/visuals.ts').href)

const validations = request.validations.map((item) => {
  const result = validateOpenUIDocument(item.input)
  if (!result.ok) {
    return { id: item.id, ok: false, reason: result.reason, message: result.message,
             diagnostics: result.diagnostics, nodeCount: 0, degradedCount: 0, components: [] }
  }
  const nodes = result.document.nodes
  return {
    id: item.id,
    ok: true,
    diagnostics: result.diagnostics,
    nodeCount: nodes.length,
    degradedCount: nodes.filter((node) => node.component === 'unsupported').length,
    components: nodes.map((node) => node.component),
  }
})

const graphics = request.graphics.map((item) => {
  let result
  if (item.kind === 'diagram') result = layoutDiagram(item.nodes || [], item.edges || [])
  else if (item.kind === 'plot') result = plotGeometry(item)
  else result = null
  const second = item.kind === 'diagram'
    ? layoutDiagram(item.nodes || [], item.edges || [])
    : item.kind === 'plot' ? plotGeometry(item) : null
  return { id: item.id, result, deterministic: JSON.stringify(result) === JSON.stringify(second) }
})

fs.writeFileSync(process.argv[4], JSON.stringify({ validations, graphics }, null, 2))
"""


def run_openui_batch(validations: list[dict[str, Any]], graphics: list[dict[str, Any]]) -> dict[str, Any]:
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        (tmp_path / "loader.mjs").write_text(NODE_LOADER, encoding="utf-8")
        (tmp_path / "harness.mjs").write_text(NODE_HARNESS, encoding="utf-8")
        request_path = tmp_path / "request.json"
        output_path = tmp_path / "output.json"
        request_path.write_text(json.dumps({"validations": validations, "graphics": graphics}, ensure_ascii=False), encoding="utf-8")
        proc = subprocess.run(
            [
                "node",
                "--experimental-strip-types",
                str(tmp_path / "harness.mjs"),
                str(REPO_ROOT),
                str(request_path),
                str(output_path),
            ],
            capture_output=True,
            text=True,
            timeout=120,
        )
        if proc.returncode != 0:
            raise RuntimeError(f"OpenUI Node harness failed: {proc.stderr}\n{proc.stdout}")
        return json.loads(output_path.read_text(encoding="utf-8"))


def extract_svg(html: str) -> str:
    match = re.search(r"<svg\b.*?</svg>", html, flags=re.S)
    return match.group(0) if match else ""


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def render_from_parsed(parsed: dict[str, Any]) -> tuple[str, list[dict[str, Any]], dict[str, Any]]:
    title = parsed["title"]
    summary = parsed["summaryMarkdown"]
    steps = parsed["steps"]
    demo = parsed["demo"]
    generic = parsed.get("generic")
    svg = parsed.get("svg")
    shape = parsed["demoShape"]
    complexity = parsed["complexity"]
    fallback_points = [step["text"] for step in steps] or (
        explainer_generic_templates.generic_fallback_points(generic)
    ) or [
        "：".join(part for part in (message["label"], message.get("note")) if part)
        for message in (demo or {}).get("messages", [])
    ]
    fallback_blocks = explainer_fallback.build_fallback_blocks(summary, fallback_points)
    if complexity != "interactive":
        html = ""
    elif shape == "mechanism" and demo is not None:
        html = demo_templates.render_mechanism_html(
            title=title, summary=summary, demo=demo, snapshot_template=demo_templates.SNAPSHOT_TEMPLATE
        )
    elif shape == "param" and demo is not None:
        html = demo_templates.render_param_html(
            title=title, summary=summary, demo=demo, snapshot_template=demo_templates.SNAPSHOT_TEMPLATE
        )
    elif generic is not None:
        html = explainer_generic_templates.render_generic_html(
            title=title, summary=summary, scene=generic, snapshot_template=demo_templates.SNAPSHOT_TEMPLATE
        )
    elif svg is not None:
        html = svg_viz.render_svg_visualization_html(
            title=title, summary=summary, svg=svg, snapshot_template=demo_templates.SNAPSHOT_TEMPLATE
        )
    else:
        html = demo_templates.render_steps_html(
            title=title, summary=summary, steps=steps, snapshot_template=demo_templates.SNAPSHOT_TEMPLATE
        )
    document: dict[str, Any] = {
        "complexity": complexity,
        "summaryMarkdown": summary,
        "html": html,
        "fallbackBlocks": fallback_blocks,
        "stateSnapshotTemplate": demo_templates.SNAPSHOT_TEMPLATE,
    }
    if parsed.get("demoShape") is not None:
        document["demoShape"] = shape
        document["demoShapeVersion"] = demo_contract.DEMO_CAPABILITY_VERSION
        if demo is not None and demo.get("family") is not None:
            document["demoFamily"] = demo["family"]
    if parsed.get("demoFallbackReason") is not None:
        document["demoFallbackReason"] = parsed["demoFallbackReason"]
    if parsed.get("visualization") is not None:
        document["visualization"] = parsed["visualization"]
    explainer_document.validate_explainer_document(document)
    return html, fallback_blocks, document


def pipeline_once(response: dict[str, Any]) -> dict[str, Any]:
    raw = json.dumps(response, ensure_ascii=False)
    started = time.perf_counter_ns()
    plan_valid = True
    plan_error = None
    try:
        if "visualization" in response:
            parsed_plan = explainer_visualization_plan_parse(response["visualization"])
            explainer_visualization_plan_consistency(response, parsed_plan)
    except ValueError as exc:
        plan_valid = False
        plan_error = str(exc)
    try:
        parsed = explainer._parse_model_response(raw)
    except explainer.ExplainerError as exc:
        elapsed = (time.perf_counter_ns() - started) / 1_000_000
        return {
            "ok": False,
            "planValid": plan_valid,
            "planError": plan_error,
            "protocolError": exc.code,
            "error": str(exc),
            "parsed": None,
            "html": "",
            "fallbackBlocks": [],
            "document": None,
            "degraded": False,
            "degradeReason": None,
            "shapeChosen": "INVALID_MODEL_RESPONSE",
            "latencyMs": elapsed,
        }
    shape = parsed["demoShape"]
    reason = parsed.get("demoFallbackReason")
    degraded = bool(reason) or (shape == "steps" and bool(parsed.get("demoFallbackReason")))
    try:
        html, fallback_blocks, document = render_from_parsed(parsed)
        render_error = None
    except Exception as exc:  # noqa: BLE001 - probe records render failures as data
        html, fallback_blocks, document = "", [], None
        render_error = str(exc)
    elapsed = (time.perf_counter_ns() - started) / 1_000_000
    return {
        "ok": render_error is None,
        "planValid": plan_valid,
        "planError": plan_error,
        "protocolError": None,
        "error": render_error,
        "parsed": parsed,
        "html": html,
        "fallbackBlocks": fallback_blocks,
        "document": document,
        "degraded": degraded,
        "degradeReason": reason,
        "shapeChosen": shape,
        "latencyMs": elapsed,
    }


def explainer_visualization_plan_parse(raw: Any) -> dict[str, Any]:
    from app.services import explainer_visualization_plan

    return explainer_visualization_plan.parse_visualization_plan(raw)


def explainer_visualization_plan_consistency(data: dict[str, Any], plan_value: dict[str, Any]) -> None:
    from app.services import explainer_visualization_plan

    explainer_visualization_plan.validate_plan_consistency(data, plan_value)


def geometry_checks(sample: dict[str, Any], parsed: dict[str, Any] | None, html: str, fallback_blocks: list[dict[str, Any]]) -> tuple[bool, list[dict[str, Any]], str, str]:
    checks: list[dict[str, Any]] = []
    if parsed is None:
        return False, [{"name": "parse", "ok": False}], "", ""
    shape = parsed["demoShape"]
    svg_part = extract_svg(html)
    if shape == "svg" and parsed.get("svg"):
        canonical = parsed["svg"]
        checks.append({"name": "viewBox_present", "ok": "viewBox=" in canonical})
        checks.append({"name": "rect_or_line_or_path", "ok": any(tag in canonical for tag in ("<rect", "<line", "<path", "<circle"))})
        checks.append({"name": "expected_labels", "ok": all(token in html for token in sample["assertions"].get("htmlContains", []) if not token.startswith("viewBox"))})
        geom_text = canonical
        return all(check["ok"] for check in checks), checks, sha256_text(geom_text), svg_part
    if shape == "process" and parsed.get("generic"):
        steps = parsed["generic"].get("steps", [])
        checks.append({"name": "message_ids_match_steps", "ok": all(f'id="msg-{i}"' in html for i in range(1, len(steps) + 1))})
        checks.append({"name": "entities_rendered", "ok": all(entity["name"] in html for entity in parsed["generic"]["entities"])})
        geom_text = svg_part
        return all(check["ok"] for check in checks), checks, sha256_text(geom_text), geom_text
    if shape == "trace" and parsed.get("generic"):
        elements = parsed["generic"].get("elements", [])
        checks.append({"name": "cells_match_elements", "ok": all(f'id="trace-cell-{i}"' in html for i in range(len(elements)))})
        checks.append({"name": "pointer_badges", "ok": all(f'id="trace-badge-{pointer["id"]}"' in html for pointer in parsed["generic"].get("pointers", []))})
        geom_text = svg_part
        return all(check["ok"] for check in checks), checks, sha256_text(geom_text), geom_text
    if shape == "relation" and parsed.get("generic"):
        checks.append({"name": "curve_path_present", "ok": 'id="relation-curve"' in html and "<path" in svg_part})
        checks.append({"name": "readouts_present", "ok": all(f'id="readout-{readout["id"]}"' in html for readout in parsed["generic"].get("readouts", []))})
        geom_text = svg_part
        return all(check["ok"] for check in checks), checks, sha256_text(geom_text), geom_text
    if shape == "vector" and parsed.get("generic"):
        checks.append({"name": "arrow_line_and_head", "ok": 'id="vector-arrow-line"' in html and 'id="vector-arrow-head"' in html})
        checks.append({"name": "readouts_present", "ok": 'id="vector-magnitude"' in html and 'id="vector-angle"' in html})
        geom_text = svg_part
        return all(check["ok"] for check in checks), checks, sha256_text(geom_text), geom_text
    if shape == "mechanism" and parsed.get("demo"):
        messages = parsed["demo"].get("messages", [])
        checks.append({"name": "message_ids_match_messages", "ok": all(f'id="msg-{i}"' in html for i in range(1, len(messages) + 1))})
        checks.append({"name": "state_rows", "ok": all(f'id="state-{participant["id"]}"' in html for participant in parsed["demo"].get("participants", []))})
        geom_text = svg_part
        return all(check["ok"] for check in checks), checks, sha256_text(geom_text), geom_text
    if shape == "param" and parsed.get("demo"):
        checks.append({"name": "param_sliders", "ok": all(f'id="param-{param["id"]}"' in html for param in parsed["demo"].get("params", []))})
        checks.append({"name": "readout_rows", "ok": all(f'id="readout-{key}"' in html for key in parsed["demo"].get("readouts", []))})
        geom_text = svg_part
        return all(check["ok"] for check in checks), checks, sha256_text(geom_text), geom_text
    if shape == "steps":
        texts = [step["text"] for step in parsed.get("steps", [])]
        block_text = json.dumps(fallback_blocks, ensure_ascii=False)
        checks.append({"name": "fallback_blocks_present", "ok": bool(fallback_blocks)})
        checks.append({"name": "steps_in_fallback_or_html", "ok": all(text in block_text or text in html for text in texts)})
        geom_text = json.dumps(fallback_blocks, ensure_ascii=False, sort_keys=True)
        return all(check["ok"] for check in checks), checks, sha256_text(geom_text), geom_text
    return False, [{"name": "unknown_shape", "ok": False}], "", svg_part


def openui_fallback_input(fallback_blocks: list[dict[str, Any]], summary: str) -> list[dict[str, Any]]:
    blocks = copy.deepcopy(fallback_blocks)
    if not blocks:
        blocks = [{"id": "el_summary", "component": "markdown", "props": {"text": summary}}]
    return blocks


def openui_graphic_for_sample(sample: dict[str, Any]) -> dict[str, Any]:
    resp = sample["candidateResponse"]
    if "openuiGraphic" in sample:
        return {
            "component": "diagram",
            "props": {
                "title": sample["title"],
                "layout": sample["openuiGraphic"].get("layout", "tree"),
                "nodes": sample["openuiGraphic"]["nodes"],
                "edges": sample["openuiGraphic"].get("edges", []),
            },
        }
    if "scene" in resp:
        scene = resp["scene"]
        kind = scene["kind"]
        if kind == "process":
            nodes = [
                {"id": entity["id"], "label": entity["name"], **({"group": entity["sub"]} if entity.get("sub") else {})}
                for entity in scene["entities"]
            ]
            edges = [
                {"from": step["from"], "to": step["to"], **({"label": step["label"]} if step.get("label") else {})}
                for step in scene.get("steps", [])
            ]
            return {"component": "diagram", "props": {"title": sample["title"], "layout": "flow", "nodes": nodes, "edges": edges}}
        if kind == "trace":
            steps = scene.get("steps", [])
            code_lines = [step.get("note") or step.get("label") or f"step {index + 1}" for index, step in enumerate(steps)]
            return {
                "component": "codeTrace",
                "props": {
                    "title": sample["title"],
                    "language": "text",
                    "code": "\n".join(code_lines),
                    "steps": [{"line": index + 1, "note": line} for index, line in enumerate(code_lines)],
                },
            }
        if kind == "relation":
            domain = scene["domain"]
            values = {variable["id"]: float(variable["value"]) for variable in scene["variables"]}
            x_name = scene["plot"].get("xVariable", "x")
            expression = scene["plot"]["expression"]
            points = sample_points(expression, x_name, values, domain)
            return {
                "component": "plot",
                "props": {
                    "title": sample["title"],
                    "xLabel": scene["plot"].get("xLabel", x_name),
                    "yLabel": scene["plot"].get("yLabel", "y"),
                    "xMin": domain["xMin"], "xMax": domain["xMax"],
                    "yMin": domain["yMin"], "yMax": domain["yMax"],
                    "seriesLabel": scene["plot"].get("label", "曲线"),
                    "points": points,
                },
            }
        if kind == "vector":
            domain = scene["domain"]
            values = {variable["id"]: float(variable["value"]) for variable in scene["variables"]}
            vector = scene["vector"]
            vx = values[vector["xVariable"]]
            vy = values[vector["yVariable"]]
            magnitude = round(math.hypot(vx, vy), 2)
            angle = round(math.degrees(math.atan2(vy, vx)), 2)
            return {
                "component": "plot",
                "props": {
                    "title": sample["title"],
                    "xLabel": "x", "yLabel": "y",
                    "xMin": domain["xMin"], "xMax": domain["xMax"],
                    "yMin": domain["yMin"], "yMax": domain["yMax"],
                    "seriesLabel": "向量端点",
                    "points": [{"x": 0, "y": 0}, {"x": vx, "y": vy}],
                },
                "extraMarkdown": f"模长 {magnitude}，夹角 {angle}°（OpenUI plot 无箭头/夹角图元）",
                "missingPrimitive": "catalog:no-vector-primitive",
            }
    if "demo" in resp:
        demo = resp["demo"]
        if demo.get("shape") == "mechanism":
            nodes = [{"id": p["id"], "label": p["name"], **({"group": p["sub"]} if p.get("sub") else {})} for p in demo["participants"]]
            edges = [{"from": m["from"], "to": m["to"], "label": m["label"]} for m in demo["messages"]]
            return {"component": "diagram", "props": {"title": sample["title"], "layout": "flow", "nodes": nodes, "edges": edges}}
        if demo.get("shape") == "param":
            domain = demo["domain"]
            values = {p["id"]: float(p["value"]) for p in demo["params"]}
            expression = "a * (x - h)^2 + k"
            points = sample_points(expression, "x", values, domain)
            return {
                "component": "plot",
                "props": {
                    "title": sample["title"],
                    "xLabel": "x", "yLabel": "y",
                    "xMin": domain["xMin"], "xMax": domain["xMax"],
                    "yMin": domain["yMin"], "yMax": domain["yMax"],
                    "seriesLabel": "抛物线",
                    "points": points,
                },
            }
    if "steps" in resp and resp.get("visualization", {}).get("needed") is False:
        texts = [step["text"] for step in resp.get("steps", [])] or ["（无步骤）"]
        return {"component": "steps", "props": {"title": "要点", "steps": texts[:12]}}
    return {"component": "markdown", "props": {"text": resp.get("summaryMarkdown", "")}}


def sample_points(expression: str, x_name: str, values: dict[str, float], domain: dict[str, float], count: int = 21) -> list[dict[str, float]]:
    formula = generic_formula.parse_formula(expression, set(values) | {x_name})
    points: list[dict[str, float]] = []
    x_min, x_max = float(domain["xMin"]), float(domain["xMax"])
    y_min, y_max = float(domain["yMin"]), float(domain["yMax"])
    for index in range(count):
        x = x_min + (x_max - x_min) * index / (count - 1)
        try:
            y = formula.evaluate({**values, x_name: x})
        except generic_formula.FormulaError:
            continue
        if y_min <= y <= y_max:
            points.append({"x": round(x, 4), "y": round(y, 4)})
    if not points:
        points = [{"x": x_min, "y": y_min}]
    return points


def openui_geometry_check(component: str, props: dict[str, Any], layout: dict[str, Any] | None) -> tuple[bool, list[dict[str, Any]]]:
    checks: list[dict[str, Any]] = []
    if component == "diagram":
        checks.append({"name": "layout_present", "ok": bool(layout)})
        if layout:
            boxes = layout.get("boxes", [])
            checks.append({"name": "boxes_within_width", "ok": all(0 <= box["x"] and box["x"] + box["width"] <= layout["width"] for box in boxes)})
            checks.append({"name": "boxes_within_height", "ok": all(0 <= box["y"] and box["y"] + box["height"] <= layout["height"] for box in boxes)})
            node_ids = {node["id"] for node in props.get("nodes", [])}
            checks.append({"name": "edges_reference_known_nodes", "ok": all(edge["from"] in node_ids and edge["to"] in node_ids for edge in layout.get("edges", []))})
            checks.append({"name": "edge_paths_present", "ok": all(str(edge["path"]).startswith("M ") for edge in layout.get("edges", []))})
    elif component == "plot":
        checks.append({"name": "geometry_present", "ok": bool(layout)})
        if layout:
            checks.append({"name": "axes_present", "ok": len(layout.get("axes", [])) == 2})
            marks = layout.get("marks", [])
            checks.append({"name": "marks_within_canvas", "ok": all(0 <= mark["x"] <= layout["width"] and 0 <= mark["y"] <= layout["height"] for mark in marks)})
            checks.append({"name": "path_or_single_mark", "ok": bool(layout.get("path")) or len(marks) <= 1})
    elif component == "codeTrace":
        code_lines = str(props.get("code", "")).splitlines()
        steps = props.get("steps", [])
        checks.append({"name": "steps_within_code_lines", "ok": bool(steps) and all(1 <= step["line"] <= len(code_lines) for step in steps)})
    else:
        checks.append({"name": "no_graphic_geometry_needed", "ok": True})
    return all(check["ok"] for check in checks), checks


def probe(samples: list[dict[str, Any]]) -> dict[str, Any]:
    rows: list[dict[str, Any]] = []
    validations: list[dict[str, Any]] = []
    graphics: list[dict[str, Any]] = []
    openui_inputs: dict[str, dict[str, Any]] = {}
    openui_meta: dict[str, dict[str, Any]] = {}

    for sample in samples:
        response = sample["candidateResponse"]
        raw = json.dumps(response, ensure_ascii=False)
        runs = [pipeline_once(response) for _ in range(3)]
        result = runs[1]
        latency = sorted(run["latencyMs"] for run in runs)[1]
        html = result["html"]
        parsed = result["parsed"]
        geom_ok, geom_checks, geom_hash, svg_part = geometry_checks(sample, parsed, html, result["fallbackBlocks"])
        rerender_ok = result["ok"] and html == runs[0]["html"]
        assertions = sample["assertions"]
        html_contains = [token for token in assertions.get("htmlContains", []) if token not in html and token not in json.dumps(result["fallbackBlocks"], ensure_ascii=False)]
        html_excludes_hit = [token for token in assertions.get("htmlExcludes", []) if token in html]
        render_assertions_ok = result["ok"] and not html_contains and not html_excludes_hit

        fallback_doc = openui_fallback_input(result["fallbackBlocks"], parsed["summaryMarkdown"] if parsed else sample["candidateResponse"].get("summaryMarkdown", ""))
        validations.append({"id": sample["id"], "input": fallback_doc})

        graphic = openui_graphic_for_sample(sample)
        components = [
            {"id": "el_summary", "component": "markdown", "props": {"text": response.get("summaryMarkdown", sample["title"])}},
            {"id": "el_graphic", "component": graphic["component"], "props": graphic["props"]},
        ]
        if graphic.get("extraMarkdown"):
            components.append({"id": "el_note", "component": "markdown", "props": {"text": graphic["extraMarkdown"]}})
        openui_inputs[sample["id"]] = components
        openui_meta[sample["id"]] = graphic
        validations.append({"id": f"openui_graphic:{sample['id']}", "input": components})
        if graphic["component"] in ("diagram", "plot"):
            graphics.append({"id": sample["id"], "kind": graphic["component"], **graphic["props"]})

        row = {
            "id": sample["id"],
            "fallbackText": json.dumps(result["fallbackBlocks"], ensure_ascii=False),
            "layer": sample["layer"],
            "layerLabel": LAYER_LABELS[sample["layer"]],
            "title": sample["title"],
            "source": sample["source"],
            "sourceKind": sample["sourceKind"],
            "expectedLearningIntent": sample["expectedLearningIntent"],
            "provenance": sample["provenance"],
            "evidenceLevels": ["L1", "L2"],
            "shapeChosen": result["shapeChosen"],
            "planValid": result["planValid"],
            "planError": result["planError"],
            "payloadValid": result["ok"] and result["protocolError"] is None,
            "protocolError": result["protocolError"],
            "degraded": result["degraded"],
            "degradeReason": result["degradeReason"],
            "renderPassed": result["ok"],
            "renderError": result["error"],
            "renderAssertionsPassed": render_assertions_ok,
            "renderAssertionsMissing": html_contains,
            "renderAssertionsForbiddenHit": html_excludes_hit,
            "geometryCorrect": geom_ok,
            "geometryChecks": geom_checks,
            "geometryHash": geom_hash,
            "geometryDeterministic": rerender_ok and geom_hash == geometry_checks(sample, runs[2]["parsed"], runs[2]["html"], runs[2]["fallbackBlocks"])[2],
            "responseChars": len(raw),
            "responseTokensEst": math.ceil(len(raw) / 4),
            "localLatencyMs": round(latency, 3),
            "modelLatencyMs": None,
            "modelLatencyStatus": "NOT RUN",
            "evidenceNote": "local deterministic pipeline only; no provider call",
        }
        rows.append(row)

    batch = run_openui_batch(validations, graphics)
    validation_by_id = {item["id"]: item for item in batch["validations"]}
    graphic_by_id = {item["id"]: item for item in batch["graphics"]}
    for row in rows:
        fallback_validation = validation_by_id[row["id"]]
        graphic_validation = validation_by_id[f"openui_graphic:{row['id']}"]
        meta = openui_meta[row["id"]]
        graphic_result = graphic_by_id.get(row["id"], {})
        geom_ok, geom_checks = openui_geometry_check(meta["component"], meta["props"], graphic_result.get("result"))
        row["openuiFallback"] = {
            "ok": fallback_validation["ok"],
            "nodeCount": fallback_validation["nodeCount"],
            "degradedCount": fallback_validation["degradedCount"],
            "diagnostics": fallback_validation["diagnostics"],
        }
        row["openuiGraphic"] = {
            "component": meta["component"],
            "ok": graphic_validation["ok"],
            "nodeCount": graphic_validation["nodeCount"],
            "degradedCount": graphic_validation["degradedCount"],
            "diagnostics": graphic_validation["diagnostics"],
            "geometryCorrect": geom_ok and not meta.get("missingPrimitive"),
            "geometryChecks": geom_checks,
            "geometryDeterministic": graphic_result.get("deterministic", True) if meta["component"] in ("diagram", "plot") else True,
            "geometryHash": sha256_text(json.dumps(graphic_result.get("result"), ensure_ascii=False, sort_keys=True)) if graphic_result else "",
            "missingPrimitive": meta.get("missingPrimitive"),
            "responseTokensEst": math.ceil(len(json.dumps(openui_inputs[row["id"]], ensure_ascii=False)) / 4),
        }
    return {"rows": rows, "openuiBatch": batch}


def summarize_probe(rows: list[dict[str, Any]]) -> dict[str, Any]:
    total = len(rows)
    def count(predicate: Any) -> int:
        return sum(1 for row in rows if predicate(row))
    return {
        "evidenceLevels": ["L1", "L2"],
        "denominator": total,
        "shapeChosen": {shape: count(lambda r, s=shape: r["shapeChosen"] == s) for shape in sorted({r["shapeChosen"] for r in rows})},
        "planValid": count(lambda r: r["planValid"]),
        "payloadValid": count(lambda r: r["payloadValid"]),
        "protocolErrors": count(lambda r: r["protocolError"] is not None),
        "degraded": count(lambda r: r["degraded"]),
        "degradeReasons": sorted({r["degradeReason"] for r in rows if r["degradeReason"]}),
        "renderPassed": count(lambda r: r["renderPassed"]),
        "renderAssertionsPassed": count(lambda r: r["renderAssertionsPassed"]),
        "geometryCorrect": count(lambda r: r["geometryCorrect"]),
        "geometryDeterministic": count(lambda r: r["geometryDeterministic"]),
        "openuiFallbackOk": count(lambda r: r["openuiFallback"]["ok"]),
        "openuiGraphicOk": count(lambda r: r["openuiGraphic"]["ok"]),
        "openuiGraphicGeometryCorrect": count(lambda r: r["openuiGraphic"]["geometryCorrect"]),
        "totalResponseTokensEst": sum(r["responseTokensEst"] for r in rows),
        "medianLocalLatencyMs": round(sorted(r["localLatencyMs"] for r in rows)[total // 2], 3) if total else None,
        "missing": 0,
        "unknown": 0,
        "error": count(lambda r: r["protocolError"] is not None or not r["renderPassed"]),
        "notRun": {
            "realModelCalls": "NOT RUN",
            "providerLatency": "NOT RUN",
            "L3TeachingBehavior": "NOT RUN",
            "L4HumanLearningEffect": "NOT RUN",
        },
    }


def prototype_svg_vs_template() -> dict[str, Any]:
    vpn_steps = [
        {"from": "client", "to": "gateway", "label": "发起 IKE 握手", "note": "客户端请求建立 VPN 隧道"},
        {"from": "gateway", "to": "auth", "label": "转发认证请求", "note": "网关向认证服务验证身份"},
        {"from": "auth", "to": "gateway", "label": "认证通过", "note": "返回用户凭证有效"},
        {"from": "gateway", "to": "client", "label": "隧道建立", "note": "下发加密参数并建立隧道"},
    ]
    vpn_template = {
        "title": "VPN 连接建立流程",
        "summaryMarkdown": "## VPN 连接建立流程\n\n客户端、VPN 网关与认证服务依次完成握手、认证与隧道建立。",
        "complexity": "interactive",
        "steps": [],
        "scene": {
            "kind": "process",
            "entities": [
                {"id": "client", "name": "客户端", "sub": "发起连接"},
                {"id": "gateway", "name": "VPN 网关", "sub": "转发与加密"},
                {"id": "auth", "name": "认证服务", "sub": "校验身份"},
            ],
            "steps": vpn_steps,
            "states": [
                {"after": 1, "values": {"client": "握手中", "gateway": "等待认证"}},
                {"after": 4, "values": {"client": "隧道已建立", "gateway": "转发中", "auth": "已认证"}},
            ],
        },
        "visualization": plan(True, "declarative_scene", "流程/时序", "多角色往返流程用声明式时序模板更稳。", "看懂 VPN 建立过程的参与者、消息与状态。"),
    }
    vpn_svg = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 720 360">
  <g id="vpn-client"><rect x="40" y="30" width="150" height="44" rx="8" fill="#eff6ff" stroke="#1d4ed8"></rect><text x="115" y="58" font-size="14" text-anchor="middle" fill="#18181b">客户端</text></g>
  <g id="vpn-gateway"><rect x="285" y="30" width="150" height="44" rx="8" fill="#eff6ff" stroke="#1d4ed8"></rect><text x="360" y="58" font-size="14" text-anchor="middle" fill="#18181b">VPN 网关</text></g>
  <g id="vpn-auth"><rect x="530" y="30" width="150" height="44" rx="8" fill="#eff6ff" stroke="#1d4ed8"></rect><text x="605" y="58" font-size="14" text-anchor="middle" fill="#18181b">认证服务</text></g>
  <line x1="115" y1="74" x2="115" y2="320" stroke="#93c5fd" stroke-dasharray="4 4"></line>
  <line x1="360" y1="74" x2="360" y2="320" stroke="#93c5fd" stroke-dasharray="4 4"></line>
  <line x1="605" y1="74" x2="605" y2="320" stroke="#93c5fd" stroke-dasharray="4 4"></line>
  <line x1="115" y1="120" x2="350" y2="120" stroke="#1d4ed8" stroke-width="1.5"></line><text x="232" y="110" font-size="12" text-anchor="middle" fill="#18181b">发起 IKE 握手</text>
  <line x1="360" y1="175" x2="595" y2="175" stroke="#1d4ed8" stroke-width="1.5"></line><text x="477" y="165" font-size="12" text-anchor="middle" fill="#18181b">转发认证请求</text>
  <line x1="595" y1="230" x2="370" y2="230" stroke="#1d4ed8" stroke-width="1.5"></line><text x="482" y="220" font-size="12" text-anchor="middle" fill="#18181b">认证通过</text>
  <line x1="350" y1="285" x2="125" y2="285" stroke="#1d4ed8" stroke-width="1.5"></line><text x="237" y="275" font-size="12" text-anchor="middle" fill="#18181b">隧道建立</text>
</svg>"""
    vpn_svg_response = {
        "title": "VPN 连接建立流程",
        "summaryMarkdown": "## VPN 连接建立流程\n\n客户端与 VPN 网关、认证服务完成握手、认证与隧道建立。",
        "complexity": "interactive",
        "steps": [],
        "svg": vpn_svg,
        "visualization": plan(True, "inline_svg", "流程/时序", "自由 SVG 可自定义布局。", "看懂 VPN 建立过程。"),
    }
    quad_template = demo_param_response()
    quad_template["title"] = "二次函数关系"
    quad_svg = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 720 380">
  <line x1="60" y1="320" x2="660" y2="320" stroke="#94a3b8" stroke-width="1"></line>
  <line x1="360" y1="40" x2="360" y2="340" stroke="#94a3b8" stroke-width="1"></line>
  <path id="quad-curve" d="M 120 80 Q 360 500 600 80" fill="none" stroke="#1d4ed8" stroke-width="2"></path>
  <circle id="quad-vertex" cx="360" cy="320" r="5" fill="#b45309"></circle>
  <text x="372" y="338" font-size="13" fill="#18181b">顶点 (0, 0)</text>
  <text x="300" y="60" font-size="13" fill="#18181b">二次函数 a=1, h=0, k=0</text>
</svg>"""
    quad_svg_response = {
        "title": "二次函数关系",
        "summaryMarkdown": "## 二次函数关系\n\n抛物线 y=a(x−h)²+k 的顶点、对称轴与根随参数变化。",
        "complexity": "interactive",
        "steps": [],
        "svg": quad_svg,
        "visualization": plan(True, "inline_svg", "函数曲线/参数关系", "自由 SVG 可自定义曲线与标注。", "看懂二次函数参数与图像的关系。"),
    }
    cases: list[dict[str, Any]] = []

    def add_case(topic: str, strategy: str, variant: str, response: dict[str, Any], expected_concepts: list[str], geometry_kind: str) -> None:
        result = pipeline_once(response)
        html = result["html"]
        text_all = html + json.dumps(result["fallbackBlocks"], ensure_ascii=False)
        concepts_ok = all(token in text_all for token in expected_concepts)
        svg_part = extract_svg(html)
        concept_haystack = svg_part if result["shapeChosen"] == "svg" else text_all
        if geometry_kind == "flow":
            geom_ok = result["shapeChosen"] in ("process", "svg") and all(token in concept_haystack for token in expected_concepts) and (
                'id="msg-1"' in html or "<line" in svg_part
            )
        elif geometry_kind == "quadratic":
            has_curve = (
                'id="param-a"' in html and 'id="readout-vertex"' in html and 'id="readout-roots"' in html
            ) or (
                "quad-curve" in html and "<path" in svg_part and ("Q " in svg_part or "C " in svg_part)
            )
            geom_ok = result["shapeChosen"] in ("param", "svg") and all(token in concept_haystack for token in expected_concepts) and has_curve
        else:
            geom_ok = False
        cases.append({
            "topic": topic,
            "strategy": strategy,
            "variant": variant,
            "shapeChosen": result["shapeChosen"],
            "protocolError": result["protocolError"],
            "degraded": result["degraded"],
            "degradeReason": result["degradeReason"],
            "renderPassed": result["ok"],
            "geometryCorrect": bool(geom_ok),
            "conceptsOk": concepts_ok,
            "responseTokensEst": math.ceil(len(json.dumps(response, ensure_ascii=False)) / 4),
            "localLatencyMs": round(result["latencyMs"], 3),
            "fullPass": result["ok"] and not result["protocolError"] and not result["degraded"] and bool(geom_ok),
        })

    vpn_concepts = ["客户端", "VPN 网关", "认证服务", "IKE", "隧道"]
    add_case("vpn_flow", "free_inline_svg", "canonical", vpn_svg_response, vpn_concepts, "flow")
    add_case("vpn_flow", "constrained_template", "canonical", vpn_template, vpn_concepts, "flow")

    missing_vpn = copy.deepcopy(vpn_svg_response)
    missing_vpn["svg"] = missing_vpn["svg"].replace("认证服务", "服务")
    add_case("vpn_flow", "free_inline_svg", "missing_required_label", missing_vpn, vpn_concepts, "flow")
    missing_tpl = copy.deepcopy(vpn_template)
    missing_tpl["scene"]["steps"] = [dict(step, to="ghost") if index == 1 else step for index, step in enumerate(missing_tpl["scene"]["steps"])]
    add_case("vpn_flow", "constrained_template", "unknown_participant", missing_tpl, vpn_concepts, "flow")

    unsafe_vpn = copy.deepcopy(vpn_svg_response)
    unsafe_vpn["svg"] = unsafe_vpn["svg"].replace("<text", '<script>alert(1)</script><text', 1)
    add_case("vpn_flow", "free_inline_svg", "unsafe_script_tag", unsafe_vpn, vpn_concepts, "flow")
    bad_state_tpl = copy.deepcopy(vpn_template)
    bad_state_tpl["scene"]["states"][0]["after"] = 99
    add_case("vpn_flow", "constrained_template", "state_after_out_of_range", bad_state_tpl, vpn_concepts, "flow")

    bad_geom_vpn = copy.deepcopy(vpn_svg_response)
    bad_geom_vpn["svg"] = bad_geom_vpn["svg"].replace('viewBox="0 0 720 360"', 'viewBox="0 0 0 0"')
    add_case("vpn_flow", "free_inline_svg", "invalid_viewbox", bad_geom_vpn, vpn_concepts, "flow")
    missing_gateway = copy.deepcopy(vpn_template)
    missing_gateway["scene"]["entities"] = missing_gateway["scene"]["entities"][:1]
    add_case("vpn_flow", "constrained_template", "too_few_entities", missing_gateway, vpn_concepts, "flow")

    quad_concepts = ["二次函数", "顶点", "a", "h", "k"]
    add_case("quadratic_relation", "free_inline_svg", "canonical", quad_svg_response, quad_concepts, "quadratic")
    add_case("quadratic_relation", "constrained_template", "canonical", quad_template, quad_concepts, "quadratic")

    missing_quad = copy.deepcopy(quad_svg_response)
    missing_quad["svg"] = missing_quad["svg"].replace("顶点 (0, 0)", "点")
    add_case("quadratic_relation", "free_inline_svg", "missing_vertex_label", missing_quad, quad_concepts, "quadratic")
    missing_param = copy.deepcopy(quad_template)
    missing_param["demo"]["params"] = [p for p in missing_param["demo"]["params"] if p["id"] != "k"]
    add_case("quadratic_relation", "constrained_template", "missing_param_k", missing_param, quad_concepts, "quadratic")

    unsafe_quad = copy.deepcopy(quad_svg_response)
    unsafe_quad["svg"] = unsafe_quad["svg"].replace("<path", '<path onclick="evil()"', 1)
    add_case("quadratic_relation", "free_inline_svg", "event_handler_attr", unsafe_quad, quad_concepts, "quadratic")
    degenerate_param = copy.deepcopy(quad_template)
    for param in degenerate_param["demo"]["params"]:
        if param["id"] == "a":
            param["value"] = 0
    add_case("quadratic_relation", "constrained_template", "degenerate_a_zero_start", degenerate_param, quad_concepts, "quadratic")

    bad_formula_quad = copy.deepcopy(quad_svg_response)
    bad_formula_quad["svg"] = bad_formula_quad["svg"].replace("M 120 80 Q 360 500 600 80", "M 120 80 L 600 80")
    add_case("quadratic_relation", "free_inline_svg", "straight_line_not_parabola", bad_formula_quad, quad_concepts, "quadratic")
    bad_domain_param = copy.deepcopy(quad_template)
    bad_domain_param["demo"]["domain"] = {"xMin": 8, "xMax": -8, "yMin": -8, "yMax": 8}
    add_case("quadratic_relation", "constrained_template", "reversed_domain", bad_domain_param, quad_concepts, "quadratic")

    return {"cases": cases, "summary": summarize_cases(cases)}


def summarize_cases(cases: list[dict[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for strategy in sorted({case["strategy"] for case in cases}):
        subset = [case for case in cases if case["strategy"] == strategy]
        canonical = [case for case in subset if case["variant"] == "canonical"]
        adversarial = [case for case in subset if case["variant"] != "canonical"]
        result[strategy] = {
            "denominator": len(subset),
            "fullPass": sum(1 for case in subset if case["fullPass"]),
            "canonicalDenominator": len(canonical),
            "canonicalFullPass": sum(1 for case in canonical if case["fullPass"]),
            "adversarialDenominator": len(adversarial),
            "adversarialFullPass": sum(1 for case in adversarial if case["fullPass"]),
            "adversarialDegraded": sum(1 for case in adversarial if case["degraded"]),
            "adversarialProtocolError": sum(1 for case in adversarial if case["protocolError"]),
            "renderPassed": sum(1 for case in subset if case["renderPassed"]),
            "geometryCorrect": sum(1 for case in subset if case["geometryCorrect"]),
            "degraded": sum(1 for case in subset if case["degraded"]),
            "protocolError": sum(1 for case in subset if case["protocolError"]),
            "degradeReasons": sorted({case["degradeReason"] for case in subset if case["degradeReason"]}),
            "totalResponseTokensEst": sum(case["responseTokensEst"] for case in subset),
            "medianLocalLatencyMs": round(sorted(case["localLatencyMs"] for case in subset)[len(subset) // 2], 3),
        }
    return result


def prototype_text_alternative(probe_result: dict[str, Any], samples: list[dict[str, Any]]) -> dict[str, Any]:
    rows = {row["id"]: row for row in probe_result["rows"]}
    visual_samples = [sample for sample in samples if sample["layer"] != "pure_definition"]
    all_rows: list[dict[str, Any]] = []
    for sample in samples:
        sample_id = sample["id"]
        row = rows[sample_id]
        alt = sample["textAlternative"]
        concepts = sample["semanticConcepts"]
        alt_recall = sum(1 for token in concepts if token in alt) / len(concepts) if concepts else 1.0
        degraded_forced = sample["layer"] != "pure_definition"
        fallback_text = sample["candidateResponse"].get("summaryMarkdown", "") + "\n" + row["fallbackText"]
        fallback_recall = sum(1 for token in concepts if token in fallback_text) / len(concepts) if concepts else 1.0
        alt_tokens = math.ceil(len(alt) / 4)
        all_rows.append({
            "id": sample_id,
            "layer": sample["layer"],
            "concepts": concepts,
            "alwaysRequired": {
                "coverage": 1.0,
                "extraTokensEst": alt_tokens,
                "completenessRecall": round(alt_recall, 4),
                "missingConcepts": [token for token in concepts if token not in alt],
            },
            "onDegradeExtracted": {
                "coverage": 1.0 if degraded_forced else 0.0,
                "extraTokensEst": 0,
                "completenessRecall": round(fallback_recall, 4) if degraded_forced else None,
                "missingConcepts": [token for token in concepts if token not in fallback_text] if degraded_forced else concepts,
            },
            "onDegradeSecondCall": {
                "coverage": 1.0 if degraded_forced else 0.0,
                "extraTokensEst": alt_tokens if degraded_forced else 0,
                "completenessRecall": round(alt_recall, 4) if degraded_forced else None,
                "missingConcepts": [token for token in concepts if token not in alt] if degraded_forced else concepts,
                "extraCalls": 1 if degraded_forced else 0,
            },
            "forcedDegrade": degraded_forced,
        })

    def summarize(policy: str) -> dict[str, Any]:
        if policy in ("onDegradeExtracted", "onDegradeSecondCall"):
            relevant_rows = [row for row in all_rows if row["forcedDegrade"]]
        else:
            relevant_rows = all_rows
        values = [row[policy] for row in relevant_rows]
        coverage_forced = sum(value["coverage"] for value in values) / len(values) if values else None
        coverage_all_forced = sum(row[policy]["coverage"] for row in all_rows) / len(all_rows) if all_rows else None
        coverage_no_forced = 1.0 if policy == "alwaysRequired" else 0.0
        recalls = [value["completenessRecall"] for value in values if value["completenessRecall"] is not None]
        return {
            "denominatorAll": len(all_rows),
            "denominatorVisual": len(visual_samples),
            "denominatorForcedDegrade": len([row for row in all_rows if row["forcedDegrade"]]),
            "coverageOnForcedDegrade": round(coverage_forced, 4) if coverage_forced is not None else None,
            "coverageAllSamplesOnForcedDegrade": round(coverage_all_forced, 4) if coverage_all_forced is not None else None,
            "coverageAllSamplesNoForcedDegrade": coverage_no_forced,
            "extraTokensEstTotal": sum(value["extraTokensEst"] for value in values),
            "extraCallsTotal": sum(value.get("extraCalls", 0) for value in values),
            "meanCompletenessRecall": round(sum(recalls) / len(recalls), 4) if recalls else None,
            "unknownCompleteness": len(values) - len(recalls),
        }

    return {
        "evidenceLevels": ["L1", "L2"],
        "denominator": len(all_rows),
        "forcedDegradeDenominator": len(visual_samples),
        "policies": {
            "always_required": summarize("alwaysRequired"),
            "on_degrade_extracted": summarize("onDegradeExtracted"),
            "on_degrade_second_call": summarize("onDegradeSecondCall"),
        },
        "rows": all_rows,
        "notes": [
            "Completeness is concept recall against each sample's frozen semanticConcepts, not a learning outcome.",
            "on_degrade_extracted uses existing summary/steps fallback with zero extra model tokens.",
            "on_degrade_second_call assumes a second model call only for degraded samples; real model cost is NOT RUN.",
            "forced-degrade denominator is the 17 visual samples; 3 pure-definition samples have no visual payload to degrade.",
        ],
    }

def prototype_openui_vs_svg(probe_result: dict[str, Any], samples: list[dict[str, Any]]) -> dict[str, Any]:
    rows = {row["id"]: row for row in probe_result["rows"]}
    cases: list[dict[str, Any]] = []
    for sample in samples:
        row = rows[sample["id"]]
        openui = row["openuiGraphic"]
        svg_channel_ok = row["payloadValid"] and row["renderPassed"] and row["renderAssertionsPassed"]
        svg_geometry_ok = row["geometryCorrect"]
        openui_ok = openui["ok"]
        openui_geometry_ok = openui["geometryCorrect"]
        cases.append({
            "id": sample["id"],
            "layer": sample["layer"],
            "svgChannel": {
                "shapeChosen": row["shapeChosen"],
                "validationPassed": svg_channel_ok,
                "geometryCorrect": svg_geometry_ok,
                "degraded": row["degraded"],
                "degradeReason": row["degradeReason"],
                "responseTokensEst": row["responseTokensEst"],
            },
            "openuiGraphic": {
                "component": openui["component"],
                "validationPassed": openui_ok,
                "geometryCorrect": openui_geometry_ok,
                "degradedNodes": openui["degradedCount"],
                "missingPrimitive": openui["missingPrimitive"],
                "geometryDeterministic": openui["geometryDeterministic"],
                "responseTokensEst": openui["responseTokensEst"],
            },
        })

    def summarize(channel: str) -> dict[str, Any]:
        subset = [case[channel] for case in cases]
        return {
            "denominator": len(subset),
            "validationPassed": sum(1 for item in subset if item["validationPassed"]),
            "geometryCorrect": sum(1 for item in subset if item["geometryCorrect"]),
            "degraded": sum(1 for item in subset if item.get("degraded") or item.get("degradedNodes", 0) > 0),
            "missingPrimitive": sum(1 for item in subset if item.get("missingPrimitive")),
            "totalResponseTokensEst": sum(item.get("responseTokensEst", 0) for item in subset),
        }

    return {
        "evidenceLevels": ["L1", "L2"],
        "denominator": len(cases),
        "summary": {"svg_channel": summarize("svgChannel"), "openui_graphic": summarize("openuiGraphic")},
        "maintenanceSurface": {
            "svgAllowlistTags": len(svg_viz.SVG_ALLOWED_TAGS),
            "svgAllowlistAttrs": len(svg_viz.SVG_ALLOWED_ATTRS),
            "svgValidatorLines": len((BACKEND_ROOT / "app/services/explainer_svg_visualization.py").read_text(encoding="utf-8").splitlines()),
            "openuiCatalogComponents": 11,
            "openuiGraphicComponents": ["diagram", "codeTrace", "plot"],
            "frontendFilesToTouchForNewGraphic": [
                "frontend/src/lib/workspace/openui/catalog.ts",
                "frontend/src/lib/workspace/openui/validate.ts",
                "frontend/src/lib/workspace/openui/visuals.ts",
                "frontend/src/components (renderer)",
                "backend prompt component table + test_openui_catalog_consistency.py",
            ],
            "note": "Counts are static repo facts (L1), not a cost estimate.",
        },
        "cases": cases,
    }


def negative_gap_cases() -> list[dict[str, Any]]:
    cases: list[dict[str, Any]] = []
    base_steps = {
        "title": "负向测试",
        "summaryMarkdown": "## 负向测试\n\n纯文字降级目标。",
        "complexity": "static_card",
        "steps": [{"label": "要点", "text": "降级后仍要保留这段文字。", "page": None}],
    }
    base_svg = {
        **base_steps,
        "svg": '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100"><rect x="1" y="1" width="10" height="10"></rect></svg>',
        "visualization": plan(True, "inline_svg", "结构", "r", "i"),
    }
    variants = {
        "svg_script_tag": base_svg["svg"].replace("<rect", "<script>alert(1)</script><rect", 1),
        "svg_event_attr": base_svg["svg"].replace("<rect", '<rect onclick="evil()"', 1),
        "svg_style_attr": base_svg["svg"].replace("<rect", '<rect style="fill:red"', 1),
        "svg_href_attr": base_svg["svg"].replace("<rect", '<rect href="https://evil.example"', 1),
        "svg_url_token": base_svg["svg"].replace('x="1"', 'fill="url(#evil)"', 1),
        "svg_comment": base_svg["svg"].replace("<rect", "<!-- note --><rect", 1),
        "svg_missing_viewbox": base_svg["svg"].replace(' viewBox="0 0 100 100"', ""),
        "svg_foreign_object": base_svg["svg"].replace("<rect", "<foreignObject></foreignObject><rect", 1),
    }
    for name, svg in variants.items():
        response = {**base_svg, "svg": svg}
        result = pipeline_once(response)
        cases.append({
            "case": name,
            "expected": "svg:rejected degrade to text",
            "observedShape": result["shapeChosen"],
            "degraded": result["degraded"],
            "degradeReason": result["degradeReason"],
            "protocolError": result["protocolError"],
            "passed": result["degraded"] and result["degradeReason"] == "svg:rejected" and result["ok"],
        })
    protocol_cases = {
        "plan_missing_genre": {
            **base_svg,
            "visualization": {k: v for k, v in base_svg["visualization"].items() if k != "genre"},
        },
        "plan_needed_true_only_steps": {
            **base_steps,
            "visualization": plan(True, "inline_svg", "结构", "r", "i"),
        },
        "plan_needed_false_with_svg": {
            **base_svg,
            "visualization": plan(False, "none", "纯定义", "r", "i"),
        },
        "plan_unknown_field": {
            **base_svg,
            "visualization": {**base_svg["visualization"], "extra": "nope"},
        },
        "svg_and_scene_both": {
            **base_svg,
            "scene": ALL_FIXTURES["net_tcp_handshake"]["scene"],
        },
    }
    for name, response in protocol_cases.items():
        result = pipeline_once(response)
        cases.append({
            "case": name,
            "expected": "INVALID_MODEL_RESPONSE (no write, no degrade)",
            "observedShape": result["shapeChosen"],
            "degraded": result["degraded"],
            "degradeReason": result["degradeReason"],
            "protocolError": result["protocolError"],
            "passed": result["protocolError"] == "INVALID_MODEL_RESPONSE",
        })
    demo_cases = {
        "mechanism_too_few_participants": {
            "title": "负向 mechanism",
            "summaryMarkdown": "## 负向\n\n降级。",
            "complexity": "static_card",
            "steps": [{"label": "要点", "text": "保留文字。", "page": None}],
            "demo": {"shape": "mechanism", "participants": [{"id": "a", "name": "A"}], "messages": [], "states": []},
            "visualization": plan(False, "none", "纯定义", "r", "i"),
        },
        "param_missing_family": {
            "title": "负向 param",
            "summaryMarkdown": "## 负向\n\n降级。",
            "complexity": "static_card",
            "steps": [{"label": "要点", "text": "保留文字。", "page": None}],
            "demo": {"shape": "param", "params": [], "readouts": ["vertex"], "domain": {"xMin": -1, "xMax": 1, "yMin": -1, "yMax": 1}},
            "visualization": plan(False, "none", "纯定义", "r", "i"),
        },
    }
    for name, response in demo_cases.items():
        result = pipeline_once(response)
        expected_prefix = "mechanism:" if "mechanism" in name else "param:"
        cases.append({
            "case": name,
            "expected": f"{expected_prefix}<code> degrade to steps",
            "observedShape": result["shapeChosen"],
            "degraded": result["degraded"],
            "degradeReason": result["degradeReason"],
            "protocolError": result["protocolError"],
            "passed": result["degraded"] and str(result["degradeReason"]).startswith(expected_prefix) and result["ok"],
        })
    return cases


def negative_openui_cases() -> list[dict[str, Any]]:
    validations = [
        {
            "id": "openui_unknown_component",
            "input": [
                {"id": "summary", "component": "markdown", "props": {"text": "保留"}},
                {"id": "bad", "component": "spreadsheet", "props": {}},
            ],
        },
        {
            "id": "openui_dangling_edge",
            "input": [
                {"id": "summary", "component": "markdown", "props": {"text": "保留"}},
                {"id": "g", "component": "diagram", "props": {
                    "nodes": [{"id": "a", "label": "A"}, {"id": "b", "label": "B"}],
                    "edges": [{"from": "a", "to": "ghost"}],
                }},
            ],
        },
        {
            "id": "openui_plot_out_of_domain",
            "input": [
                {"id": "summary", "component": "markdown", "props": {"text": "保留"}},
                {"id": "p", "component": "plot", "props": {
                    "xMin": 0, "xMax": 10, "yMin": 0, "yMax": 10,
                    "points": [{"x": 99, "y": 99}, {"x": 5, "y": 5}],
                }},
            ],
        },
        {
            "id": "openui_duplicate_diagram_node",
            "input": [
                {"id": "summary", "component": "markdown", "props": {"text": "保留"}},
                {"id": "g", "component": "diagram", "props": {
                    "nodes": [{"id": "a", "label": "A"}, {"id": "a", "label": "B"}],
                    "edges": [],
                }},
            ],
        },
        {"id": "openui_empty_document", "input": []},
    ]
    batch = run_openui_batch(validations, [])
    expected = {
        "openui_unknown_component": {"ok": True, "degradedCount": 1, "diagnostic": "unknown-component", "expected": "unknown component -> degraded placeholder, rest kept"},
        "openui_dangling_edge": {"ok": True, "diagnostic": "invalid-prop", "expected": "dangling edge dropped with warning"},
        "openui_plot_out_of_domain": {"ok": True, "diagnostic": "invalid-prop", "expected": "out-of-domain plot point dropped with warning"},
        "openui_duplicate_diagram_node": {"ok": True, "diagnostic": "invalid-prop", "expected": "duplicate node id drops diagram component"},
        "openui_empty_document": {"ok": False, "diagnostic": "invalid-document", "expected": "empty document rejected"},
    }
    cases: list[dict[str, Any]] = []
    for item in batch["validations"]:
        want = expected[item["id"]]
        codes = [diagnostic["code"] for diagnostic in item.get("diagnostics", [])]
        cases.append({
            "case": item["id"],
            "expected": want["expected"],
            "ok": item["ok"],
            "degradedCount": item.get("degradedCount", 0),
            "diagnosticCodes": codes,
            "passed": item["ok"] == want["ok"] and want["diagnostic"] in codes and (
                "degradedCount" not in want or item.get("degradedCount") == want["degradedCount"]
            ),
        })
    return cases


def call_plan(samples: list[dict[str, Any]], probe_result: dict[str, Any]) -> dict[str, Any]:
    per_call_output_tokens = sum(row["responseTokensEst"] for row in probe_result["rows"]) // max(len(samples), 1)
    recommended_arms = [
        {"id": "free_inline_svg", "callsPerSample": 1, "samples": len(samples)},
        {"id": "constrained_template", "callsPerSample": 1, "samples": len(samples)},
    ]
    full_arms = [*recommended_arms, {"id": "openui_graphic", "callsPerSample": 1, "samples": len(samples)}]
    planned_calls = sum(arm["callsPerSample"] * arm["samples"] for arm in recommended_arms)
    retry_reserve = math.ceil(planned_calls * 0.2)
    estimated_input_tokens = planned_calls * 1800
    estimated_output_tokens = planned_calls * max(per_call_output_tokens, 300)
    full_calls = sum(arm["callsPerSample"] * arm["samples"] for arm in full_arms)
    return {
        "status": "NOT RUN",
        "evidenceLevel": "L3",
        "authorizationRequired": True,
        "decision": "user accepted recommendation: first batch is the 2-arm comparison; OpenUI arm only if needed later",
        "samples": len(samples),
        "arms": recommended_arms,
        "plannedCalls": planned_calls,
        "maxCalls": planned_calls + retry_reserve,
        "estimatedInputTokens": estimated_input_tokens,
        "estimatedOutputTokens": estimated_output_tokens,
        "fullPlan": {
            "arms": full_arms,
            "plannedCalls": full_calls,
            "maxCalls": full_calls + math.ceil(full_calls * 0.2),
        },
        "budgetUsd": None,
        "budgetStatus": "NOT SET — requires explicit user authorization",
        "provider": None,
        "commandStyle": "scripts/run_coach_evals.py --plan (same plan fields); a future live sender must be supplied explicitly",
        "requiredAuthorizationFlags": [
            "--allow-real-model-cost",
            "--provider-profile <id>",
            "--max-calls <n>",
            "--budget-usd <n>",
            "--statement '<who authorized this spend>'",
            "--sender <module:attr>",
        ],
        "notes": [
            "No real provider was called by this probe.",
            "Token estimates are local character/4 estimates, not provider tokenizer counts.",
            "L3 real-model teaching behavior and L4 human learning effect remain NOT RUN.",
        ],
    }


def write_markdown(payload: dict[str, Any]) -> None:
    rows = payload["probe"]["rows"]
    lines = [
        "# Visualization capability probe — raw summary",
        "",
        "Evidence levels: L1/L2 only (deterministic local checks and synthetic fixtures). "
        "L3 real model calls and L4 human learning effects: NOT RUN.",
        "",
        f"- Frozen sample: {payload['sampleMeta']['sampleCount']} items, sha256 `{payload['sampleMeta']['sha256']}`",
        f"- Probe denominator: {payload['probeSummary']['denominator']}",
        f"- Plan valid: {payload['probeSummary']['planValid']}/{payload['probeSummary']['denominator']}",
        f"- Payload valid: {payload['probeSummary']['payloadValid']}/{payload['probeSummary']['denominator']}",
        f"- Degraded: {payload['probeSummary']['degraded']}/{payload['probeSummary']['denominator']}",
        f"- Render passed: {payload['probeSummary']['renderPassed']}/{payload['probeSummary']['denominator']}",
        f"- Geometry correct: {payload['probeSummary']['geometryCorrect']}/{payload['probeSummary']['denominator']}",
        f"- OpenUI fallback ok: {payload['probeSummary']['openuiFallbackOk']}/{payload['probeSummary']['denominator']}",
        f"- OpenUI graphic ok: {payload['probeSummary']['openuiGraphicOk']}/{payload['probeSummary']['denominator']}",
        f"- OpenUI graphic geometry correct: {payload['probeSummary']['openuiGraphicGeometryCorrect']}/{payload['probeSummary']['denominator']}",
        f"- Total response tokens est: {payload['probeSummary']['totalResponseTokensEst']}",
        f"- Median local pipeline latency ms: {payload['probeSummary']['medianLocalLatencyMs']}",
        "",
        "## Probe rows",
        "",
        "| id | layer | shape | plan | payload | degrade | reason | render | geom | tokens est | local ms |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for row in rows:
        lines.append(
            f"| {row['id']} | {row['layerLabel']} | {row['shapeChosen']} | "
            f"{'PASS' if row['planValid'] else 'FAIL'} | {'PASS' if row['payloadValid'] else 'FAIL'} | "
            f"{'yes' if row['degraded'] else 'no'} | {row['degradeReason'] or '-'} | "
            f"{'PASS' if row['renderPassed'] and row['renderAssertionsPassed'] else 'FAIL'} | "
            f"{'PASS' if row['geometryCorrect'] else 'FAIL'} | {row['responseTokensEst']} | {row['localLatencyMs']} |"
        )
    lines += [
        "",
        "## Prototype 1 — free inline SVG vs constrained template",
        "",
        "| strategy | denom | full pass | canonical | adversarial pass | adversarial degraded | adversarial protocol err | render | geometry | degraded | protocol error | tokens est | median local ms |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for strategy, summary in payload["prototype1"]["summary"].items():
        lines.append(
            f"| {strategy} | {summary['denominator']} | {summary['fullPass']} | "
            f"{summary['canonicalFullPass']}/{summary['canonicalDenominator']} | "
            f"{summary['adversarialFullPass']}/{summary['adversarialDenominator']} | "
            f"{summary['adversarialDegraded']} | {summary['adversarialProtocolError']} | "
            f"{summary['renderPassed']} | {summary['geometryCorrect']} | {summary['degraded']} | "
            f"{summary['protocolError']} | {summary['totalResponseTokensEst']} | {summary['medianLocalLatencyMs']} |"
        )
    lines += [
        "",
        "## Prototype 2 — text alternative policies (forced-degrade scenario)",
        "",
        "| policy | all denom | visual/forced denom | coverage all samples (forced degrade) | coverage all samples (no degrade) | coverage on forced degrade | extra calls | extra tokens est | mean completeness recall | unknown completeness |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for policy, summary in payload["prototype2"]["policies"].items():
        lines.append(
            f"| {policy} | {summary['denominatorAll']} | {summary['denominatorForcedDegrade']} | "
            f"{summary['coverageAllSamplesOnForcedDegrade']} | {summary['coverageAllSamplesNoForcedDegrade']} | "
            f"{summary['coverageOnForcedDegrade']} | {summary['extraCallsTotal']} | {summary['extraTokensEstTotal']} | "
            f"{summary['meanCompletenessRecall']} | {summary['unknownCompleteness']} |"
        )
    lines += [
        "",
        "## Prototype 3 — OpenUI graphic channel vs SVG channel",
        "",
        "| channel | denom | validation pass | geometry correct | degraded | missing primitive | tokens est |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for channel, summary in payload["prototype3"]["summary"].items():
        lines.append(
            f"| {channel} | {summary['denominator']} | {summary['validationPassed']} | {summary['geometryCorrect']} | "
            f"{summary['degraded']} | {summary['missingPrimitive']} | {summary['totalResponseTokensEst']} |"
        )
    lines += [
        "",
        "## Negative gap cases",
        "",
        "| case | expected | observed | degraded | reason / protocol | passed |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for case in payload["negativeGapCases"] + payload["negativeOpenuiCases"]:
        observed = case.get("observedShape") or ("ok" if case.get("ok") else "fail")
        reason = case.get("degradeReason") or case.get("protocolError") or ",".join(case.get("diagnosticCodes", []))
        lines.append(
            f"| {case['case']} | {case['expected']} | {observed} | {case.get('degraded')} | {reason} | "
            f"{'PASS' if case['passed'] else 'FAIL'} |"
        )
    lines += [
        "",
        "## Real model call plan (NOT RUN)",
        "",
        "```json",
        json.dumps(payload["callPlan"], ensure_ascii=False, indent=2),
        "```",
    ]
    (OUT_DIR / "probe_summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    global OUT_DIR
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--freeze", action="store_true", help="regenerate the frozen sample file")
    parser.add_argument("--out-dir", default=str(OUT_DIR))
    args = parser.parse_args(argv)
    OUT_DIR = Path(args.out_dir)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    payload = load_sample(args.freeze)
    samples = payload["samples"]
    probe_result = probe(samples)
    probe_summary = summarize_probe(probe_result["rows"])
    prototype1 = prototype_svg_vs_template()
    prototype2 = prototype_text_alternative(probe_result, samples)
    prototype3 = prototype_openui_vs_svg(probe_result, samples)
    negatives = negative_gap_cases()
    negative_openui = negative_openui_cases()
    plan_payload = call_plan(samples, probe_result)
    output = {
        "sampleMeta": {
            "path": str(SAMPLE_PATH.relative_to(REPO_ROOT)),
            "sha256": payload["sha256"],
            "sampleCount": len(samples),
            "layers": {
                layer: sum(1 for sample in samples if sample["layer"] == layer)
                for layer in LAYER_LABELS
            },
        },
        "probe": probe_result,
        "probeSummary": probe_summary,
        "prototype1": prototype1,
        "prototype2": prototype2,
        "prototype3": prototype3,
        "negativeGapCases": negatives,
        "negativeOpenuiCases": negative_openui,
        "callPlan": plan_payload,
        "evidenceLevels": ["L1", "L2"],
        "notRun": probe_summary["notRun"],
    }
    (OUT_DIR / "probe_results.json").write_text(json.dumps(output, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (OUT_DIR / "probe_rows.jsonl").write_text(
        "\n".join(json.dumps(row, ensure_ascii=False) for row in probe_result["rows"]) + "\n",
        encoding="utf-8",
    )
    (OUT_DIR / "prototype1_svg_vs_template.json").write_text(json.dumps(prototype1, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (OUT_DIR / "prototype2_text_alternative.json").write_text(json.dumps(prototype2, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (OUT_DIR / "prototype3_openui_vs_svg.json").write_text(json.dumps(prototype3, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (OUT_DIR / "negative_cases.json").write_text(json.dumps({"svgAndProtocol": negatives, "openui": negative_openui}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (OUT_DIR / "call_plan.json").write_text(json.dumps(plan_payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    write_markdown(output)
    print(json.dumps({
        "sampleCount": len(samples),
        "probeSummary": probe_summary,
        "prototype1": prototype1["summary"],
        "prototype2": prototype2["policies"],
        "prototype3": prototype3["summary"],
        "negativeGapPassed": sum(1 for case in negatives if case["passed"]),
        "negativeGapTotal": len(negatives),
        "negativeOpenuiPassed": sum(1 for case in negative_openui if case["passed"]),
        "negativeOpenuiTotal": len(negative_openui),
        "callPlanStatus": plan_payload["status"],
        "outDir": str(OUT_DIR),
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
