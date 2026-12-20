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
        "textAlternative": "DNS 递归解析：客户端向本地解析器查询，解析器依次询问根服务器、.com 服务器和权威服务器，返回 A 记录。",
        "scene": _DNS_SCENE,
    },
    ensure_ascii=False,
)

BINARY_SEARCH_MODEL_RESPONSE = json.dumps(
    {
        "title": "二分查找",
        "summaryMarkdown": "## 二分查找\n\n每轮比较中点并缩小一半区间。",
        "textAlternative": "二分查找每轮比较中点，目标 11 先排除左半段，再命中数组下标 5，最后区间收敛。",
        "scene": _BINARY_SEARCH_SCENE,
    },
    ensure_ascii=False,
)

RELATION_MODEL_RESPONSE = json.dumps(
    {
        "title": "振幅与频率对函数的影响",
        "summaryMarkdown": "## 振幅与频率\n\n拖动 a 和 b 观察曲线与读数变化。",
        "textAlternative": "拖动振幅 a 与频率 b，函数曲线、合成幅度和两者之和会一起变化。",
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

_SUPPLY_DEMAND_SCENE = {
    "kind": "relation",
    "variables": [
        {
            "id": "a",
            "label": "需求强度",
            "min": 6,
            "max": 14,
            "step": 0.5,
            "value": 10,
        },
        {
            "id": "c",
            "label": "供给成本",
            "min": 0,
            "max": 6,
            "step": 0.5,
            "value": 2,
        },
    ],
    "plot": {
        "xVariable": "p",
        "xLabel": "价格 P",
        "yLabel": "数量 Q",
        "expression": "a - p",
        "id": "main",
        "label": "需求",
    },
    "series": [{"id": "supply", "label": "供给", "expression": "c + p"}],
    "keypoints": [{"id": "eq", "label": "均衡点", "curves": ["main", "supply"]}],
    "readouts": [
        {"id": "demand0", "label": "需求截距", "expression": "a"},
    ],
    "domain": {"xMin": 0, "xMax": 14, "yMin": 0, "yMax": 14},
}

_VECTOR_SCENE = {
    "kind": "vector",
    "variables": [
        {
            "id": "vx",
            "label": "x 分量",
            "min": -5,
            "max": 5,
            "step": 0.5,
            "value": 3,
        },
        {
            "id": "vy",
            "label": "y 分量",
            "min": -5,
            "max": 5,
            "step": 0.5,
            "value": 4,
        },
    ],
    "vector": {"xVariable": "vx", "yVariable": "vy", "angleUnit": "deg"},
    "domain": {"xMin": -6, "xMax": 6, "yMin": -6, "yMax": 6},
}

_PROCESS_MODES_SCENE = {
    "kind": "process",
    "entities": [
        {"id": "left", "name": "users 左表"},
        {"id": "right", "name": "orders 右表"},
        {"id": "out", "name": "结果集"},
    ],
    "modes": [
        {
            "label": "INNER JOIN",
            "steps": [
                {
                    "from": "left",
                    "to": "right",
                    "label": "按 user_id 匹配",
                    "note": "只保留匹配上的行",
                },
                {
                    "from": "right",
                    "to": "out",
                    "label": "输出匹配行",
                    "note": "Alice 与 Bob 各匹配一单",
                },
            ],
            "states": [{"after": 2, "values": {"out": "2 行"}}],
        },
        {
            "label": "LEFT JOIN",
            "steps": [
                {
                    "from": "left",
                    "to": "right",
                    "label": "按 user_id 匹配",
                    "note": "保留左表全部行",
                },
                {
                    "from": "right",
                    "to": "out",
                    "label": "补 NULL 输出",
                    "note": "Carol 没有订单",
                },
            ],
            "states": [{"after": 1, "values": {"left": "保留 3 行"}}],
        },
        {
            "label": "RIGHT JOIN",
            "steps": [
                {
                    "from": "right",
                    "to": "left",
                    "label": "按 user_id 匹配",
                    "note": "保留右表全部行",
                },
                {
                    "from": "left",
                    "to": "out",
                    "label": "补 NULL 输出",
                    "note": "孤立订单也保留",
                },
            ],
            "states": [{"after": 2, "values": {"out": "3 行"}}],
        },
    ],
}

_QUICKSORT_TRACE_SCENE = {
    "kind": "trace",
    "elements": [{"label": str(value)} for value in (4, 2, 7, 1)],
    "pointers": [
        {"id": "i", "label": "i"},
        {"id": "j", "label": "j"},
    ],
    "steps": [
        {
            "label": "初始化",
            "note": "基准 4，i=0，j=3",
            "pointers": {"i": 0, "j": 3},
            "interval": [0, 3],
            "highlight": [0],
            "array": ["4", "2", "7", "1"],
        },
        {
            "label": "右指针找到 1",
            "note": "1 < 4，交换 i 与 j",
            "pointers": {"i": 0, "j": 3},
            "interval": [0, 3],
            "highlight": [3],
            "swap": [0, 3],
        },
        {
            "label": "交换完成",
            "note": "数组变为 1,2,7,4，i 右移",
            "pointers": {"i": 1, "j": 3},
            "interval": [1, 3],
            "highlight": [1],
            "array": ["1", "2", "7", "4"],
        },
        {
            "label": "基准归位",
            "note": "数组变为 1,2,4,7",
            "pointers": {"i": 2, "j": 2},
            "interval": [2, 3],
            "highlight": [2],
            "swap": [2, 3],
        },
    ],
}

SUPPLY_DEMAND_MODEL_RESPONSE = json.dumps(
    {
        "title": "供需均衡",
        "summaryMarkdown": "## 供需均衡\n\n拖动需求强度，观察需求曲线与均衡点移动。",
        "textAlternative": "拖动需求强度 a 与供给成本 c，需求曲线和供给曲线的均衡点 $x = 4, y = 6$ 会移动。",
        "scene": _SUPPLY_DEMAND_SCENE,
    },
    ensure_ascii=False,
)

VECTOR_MODEL_RESPONSE = json.dumps(
    {
        "title": "平面向量",
        "summaryMarkdown": "## 平面向量\n\n拖动两个分量滑块，观察箭头、模长与夹角。",
        "textAlternative": "平面向量由 x 分量与 y 分量决定，当前模长为 5，箭头方向与夹角随滑块变化。",
        "scene": _VECTOR_SCENE,
    },
    ensure_ascii=False,
)

PROCESS_MODES_MODEL_RESPONSE = json.dumps(
    {
        "title": "SQL JOIN 模式",
        "summaryMarkdown": "## SQL JOIN\n\n切换 INNER/LEFT/RIGHT JOIN 查看保留行的差异。",
        "textAlternative": "SQL INNER JOIN 只保留匹配行，LEFT JOIN 保留左表全部行，RIGHT JOIN 保留右表全部行。",
        "scene": _PROCESS_MODES_SCENE,
    },
    ensure_ascii=False,
)

TRACE_ARRAY_MODEL_RESPONSE = json.dumps(
    {
        "title": "快速排序分区",
        "summaryMarkdown": "## 快速排序\n\n每一步真实交换数组元素并移动指针。",
        "textAlternative": "快速排序以 4 为基准，数组经过交换变为 1,2,4,7，指针 i 与 j 逐步靠拢。",
        "scene": _QUICKSORT_TRACE_SCENE,
    },
    ensure_ascii=False,
)

EXTENDED_MODEL_RESPONSES = (
    SUPPLY_DEMAND_MODEL_RESPONSE,
    VECTOR_MODEL_RESPONSE,
    PROCESS_MODES_MODEL_RESPONSE,
    TRACE_ARRAY_MODEL_RESPONSE,
)

EXTENDED_SAMPLE_SCENES = (
    _SUPPLY_DEMAND_SCENE,
    _VECTOR_SCENE,
    _PROCESS_MODES_SCENE,
    _QUICKSORT_TRACE_SCENE,
)
