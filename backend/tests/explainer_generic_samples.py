"""Fixture model outputs for the generic interactive explainer acceptance samples."""
from __future__ import annotations

import json

_DNS_SCENE = {
    "kind": "process",
    "entities": [
        {"id": "client", "name": "客户端", "sub": "发起查询"},
        {"id": "resolver", "name": "本地解析器", "sub": "递归查询"},
        {"id": "root", "name": "根服务器", "sub": "."},
        {"id": "tld", "name": ".com 服务器", "sub": "顶级域"},
        {"id": "auth", "name": "权威服务器", "sub": "example.com"},
    ],
    "steps": [
        {
            "from": "client",
            "to": "resolver",
            "label": "查询 example.com",
            "note": "递归查询开始",
        },
        {
            "from": "resolver",
            "to": "root",
            "label": "询问 .com 的服务器",
            "note": "根区返回转介",
        },
        {
            "from": "root",
            "to": "resolver",
            "label": "转介到 .com",
            "note": "返回 TLD 地址",
        },
        {
            "from": "resolver",
            "to": "tld",
            "label": "询问 example.com",
            "note": "TLD 继续转介",
        },
        {
            "from": "tld",
            "to": "resolver",
            "label": "转介到权威服务器",
            "note": "返回 NS 记录",
        },
        {
            "from": "resolver",
            "to": "auth",
            "label": "查询 A 记录",
            "note": "权威回答",
        },
        {
            "from": "auth",
            "to": "resolver",
            "label": "返回 93.184.216.34",
            "note": "最终答案",
        },
        {
            "from": "resolver",
            "to": "client",
            "label": "返回 IP 地址",
            "note": "并缓存结果",
        },
    ],
    "states": [
        {"after": 1, "values": {"client": "等待应答", "resolver": "递归查询中"}},
        {"after": 8, "values": {"client": "拿到 IP", "resolver": "已缓存"}},
    ],
}

_BINARY_SEARCH_SCENE = {
    "kind": "trace",
    "elements": [{"label": str(value)} for value in (1, 3, 5, 7, 9, 11, 13)],
    "pointers": [
        {"id": "low", "label": "low"},
        {"id": "high", "label": "high"},
        {"id": "mid", "label": "mid"},
    ],
    "steps": [
        {
            "label": "取中点",
            "note": "mid=3，a[3]=7 < 11，搜索右半段",
            "pointers": {"low": 0, "high": 6, "mid": 3},
            "interval": [0, 6],
            "highlight": [3],
        },
        {
            "label": "命中目标",
            "note": "mid=5，a[5]=11 等于目标",
            "pointers": {"low": 4, "high": 6, "mid": 5},
            "interval": [4, 6],
            "highlight": [5],
        },
        {
            "label": "区间收敛",
            "note": "low=high=mid=5，查找结束",
            "pointers": {"low": 5, "high": 5, "mid": 5},
            "interval": [5, 5],
            "highlight": [5],
        },
    ],
}

_RELATION_SCENE = {
    "kind": "relation",
    "variables": [
        {
            "id": "a",
            "label": "振幅",
            "min": -3,
            "max": 3,
            "step": 0.1,
            "value": 1.5,
        },
        {
            "id": "b",
            "label": "频率",
            "min": 0.2,
            "max": 3,
            "step": 0.1,
            "value": 1.2,
        },
    ],
    "plot": {"xVariable": "x", "expression": "a * sin(b * x) + x^2 / 8"},
    "readouts": [
        {"id": "amp", "label": "振幅", "expression": "a"},
        {"id": "freq", "label": "频率", "expression": "b"},
        {"id": "peak", "label": "合成幅度", "expression": "sqrt(a^2 + b^2)"},
        {"id": "sum", "label": "两者之和", "expression": "a + b"},
    ],
    "domain": {"xMin": -6, "xMax": 6, "yMin": -4, "yMax": 8},
}

DNS_MODEL_RESPONSE = json.dumps(
    {
        "title": "DNS 解析过程",
        "summaryMarkdown": "## DNS 解析过程\n\n本地解析器逐级询问根、顶级域和权威服务器。",
        "scene": _DNS_SCENE,
    },
    ensure_ascii=False,
)

BINARY_SEARCH_MODEL_RESPONSE = json.dumps(
    {
        "title": "二分查找",
        "summaryMarkdown": "## 二分查找\n\n每轮比较中点并缩小一半区间。",
        "scene": _BINARY_SEARCH_SCENE,
    },
    ensure_ascii=False,
)

RELATION_MODEL_RESPONSE = json.dumps(
    {
        "title": "振幅与频率对函数的影响",
        "summaryMarkdown": "## 振幅与频率\n\n拖动 a 和 b 观察曲线与读数变化。",
        "scene": _RELATION_SCENE,
    },
    ensure_ascii=False,
)

MODEL_RESPONSES = (
    DNS_MODEL_RESPONSE,
    BINARY_SEARCH_MODEL_RESPONSE,
    RELATION_MODEL_RESPONSE,
)

SAMPLE_SCENES = (_DNS_SCENE, _BINARY_SEARCH_SCENE, _RELATION_SCENE)
