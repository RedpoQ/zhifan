"""Fixed 2D explainer samples for the B04 restricted-template verification (#911).

Each sample pins the scene input fields and the static facts a reader can check
on first paint. Runtime interaction expectations live next to the test that
exercises the frozen script through the existing Node harness.
"""
from __future__ import annotations

B04_SAMPLES = (
    {
        "id": "relation_quadratic_clip",
        "shape": "relation",
        "title": "二次函数越界裁剪",
        "summary_markdown": "## 二次函数\n\n拖动系数 a，抛物线随参数缩放，越界部分被裁剪。",
        "scene": {
            "kind": "relation",
            "variables": [
                {
                    "id": "a",
                    "label": "系数",
                    "min": 1,
                    "max": 3,
                    "step": 0.5,
                    "value": 1,
                    "unit": "m",
                }
            ],
            "plot": {
                "xVariable": "x",
                "xLabel": "x",
                "yLabel": "y",
                "expression": "a * x^2",
                "label": "抛物线",
            },
            "readouts": [
                {"id": "coef", "label": "当前系数", "expression": "a", "unit": "m"}
            ],
            "domain": {"xMin": -8, "xMax": 8, "yMin": -8, "yMax": 8},
        },
        "html_contains": (
            'id="relation-curve"',
            'id="var-a"',
            'id="readout-coef">1 m<',
            'stroke="#94a3b8"',
        ),
        "html_excludes": ("-0.04",),
    },
    {
        "id": "relation_phase_slider",
        "shape": "relation",
        "title": "正弦相位滑块对齐",
        "summary_markdown": "## 正弦相位\n\n拖动初相 p，曲线沿横轴平移。",
        "scene": {
            "kind": "relation",
            "variables": [
                {
                    "id": "p",
                    "label": "初相",
                    "min": -3.14,
                    "max": 3.14,
                    "step": 0.1,
                    "value": 0,
                    "unit": "rad",
                }
            ],
            "plot": {
                "xVariable": "t",
                "xLabel": "时间 t",
                "yLabel": "位移 y",
                "expression": "sin(t + p)",
            },
            "readouts": [
                {
                    "id": "phase",
                    "label": "初相",
                    "expression": "p",
                    "unit": "rad",
                }
            ],
            "domain": {"xMin": -6, "xMax": 6, "yMin": -2, "yMax": 2},
        },
        "html_contains": (
            'id="var-p"',
            'min="-3.1"',
            'max="3.1"',
            'step="0.1"',
            'value="0"',
            'id="readout-phase">0 rad<',
        ),
        "html_excludes": ("-0.04", "范围 [-3.14 .. 3.14]"),
    },
    {
        "id": "relation_supply_demand",
        "shape": "relation",
        "title": "供需均衡（多曲线与交点）",
        "summary_markdown": "## 供需均衡\n\n拖动需求强度与供给成本，观察两条曲线与均衡点移动。",
        "scene": {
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
            "keypoints": [
                {"id": "eq", "label": "均衡点", "curves": ["main", "supply"]}
            ],
            "readouts": [
                {"id": "demand0", "label": "需求截距", "expression": "a"}
            ],
            "domain": {"xMin": 0, "xMax": 14, "yMin": 0, "yMax": 14},
        },
        "html_contains": (
            'id="relation-legend"',
            ">需求<",
            ">供给<",
            'id="relation-curve-supply"',
            'id="relation-keypoint-value-eq">x = 4, y = 6<',
            'id="relation-keypoint-eq-0" visibility="visible"',
        ),
        "html_excludes": ('id="relation-keypoint-eq-1" visibility="visible"',),
    },
    {
        "id": "relation_two_keypoints",
        "shape": "relation",
        "title": "多曲线双交点与自定义主曲线 id",
        "summary_markdown": "## 抛物线与两条直线\n\n观察抛物线、水平线与斜线的交点。",
        "scene": {
            "kind": "relation",
            "variables": [
                {
                    "id": "a",
                    "label": "水平高度",
                    "min": 0.5,
                    "max": 3,
                    "step": 0.5,
                    "value": 1,
                }
            ],
            "plot": {
                "xVariable": "x",
                "xLabel": "x",
                "yLabel": "y",
                "expression": "x^2",
                "id": "para",
                "label": "抛物线",
            },
            "series": [
                {"id": "s1", "label": "水平", "expression": "0*x + a"},
                {"id": "s2", "label": "斜线", "expression": "2*x"},
            ],
            "keypoints": [
                {"id": "eq1", "label": "交点", "curves": ["para", "s1"]},
                {"id": "eq2", "label": "交叉", "curves": ["s1", "s2"]},
            ],
            "readouts": [
                {"id": "height", "label": "水平高度", "expression": "a"}
            ],
            "domain": {"xMin": -3, "xMax": 3, "yMin": -2, "yMax": 10},
        },
        "html_contains": (
            ">抛物线<",
            ">水平<",
            ">斜线<",
            'id="relation-curve"',
            'id="relation-curve-s1"',
            'id="relation-curve-s2"',
            'id="relation-keypoint-value-eq1">x = -1, y = 1；x = 1, y = 1<',
            'id="relation-keypoint-value-eq2">x = 0.5, y = 1<',
            'id="relation-keypoint-eq1-0" visibility="visible"',
            'id="relation-keypoint-eq1-1" visibility="visible"',
            'id="relation-keypoint-eq1-2" visibility="hidden"',
            'id="relation-keypoint-eq2-0" visibility="visible"',
        ),
        "html_excludes": ('id="relation-keypoint-eq1-3" visibility="visible"',),
    },
    {
        "id": "vector_deg_negative",
        "shape": "vector",
        "title": "负分量平面向量（角度制）",
        "summary_markdown": "## 平面向量\n\n拖动两个分量滑块，观察箭头方向、模长与夹角。",
        "scene": {
            "kind": "vector",
            "variables": [
                {
                    "id": "vx",
                    "label": "x 分量",
                    "min": -5,
                    "max": 5,
                    "step": 0.5,
                    "value": -3,
                },
                {
                    "id": "vy",
                    "label": "y 分量",
                    "min": -5,
                    "max": 5,
                    "step": 0.5,
                    "value": -4,
                },
            ],
            "vector": {"xVariable": "vx", "yVariable": "vy", "angleUnit": "deg"},
            "domain": {"xMin": -6, "xMax": 6, "yMin": -6, "yMax": 6},
        },
        "html_contains": (
            'id="vector-magnitude">5<',
            'id="vector-angle">-126.87°<',
            'id="vector-comp-x"',
            'id="vector-comp-y"',
            'id="vector-arrow-line"',
            'id="vector-arrow-head"',
        ),
        "html_excludes": (),
    },
    {
        "id": "vector_rad_zero",
        "shape": "vector",
        "title": "零向量与弧度角",
        "summary_markdown": "## 弧度向量\n\n角度以弧度显示；把两个分量都拖到 0 得到零向量。",
        "scene": {
            "kind": "vector",
            "variables": [
                {
                    "id": "vx",
                    "label": "x 分量",
                    "min": -2,
                    "max": 2,
                    "step": 0.5,
                    "value": 0,
                },
                {
                    "id": "vy",
                    "label": "y 分量",
                    "min": -2,
                    "max": 2,
                    "step": 0.5,
                    "value": -2,
                },
            ],
            "vector": {"xVariable": "vx", "yVariable": "vy", "angleUnit": "rad"},
            "domain": {"xMin": -3, "xMax": 3, "yMin": -3, "yMax": 3},
        },
        "html_contains": (
            'id="vector-magnitude">2<',
            'id="vector-angle">-1.57 rad<',
            'id="reset-vars"',
        ),
        "html_excludes": (),
    },
    {
        "id": "process_legacy_cache",
        "shape": "process",
        "title": "缓存读写时序（旧 steps 形态）",
        "summary_markdown": "## 缓存读写\n\n应用先查缓存，命中返回旧值并异步写回新值。",
        "scene": {
            "kind": "process",
            "entities": [
                {"id": "app", "name": "应用服务"},
                {"id": "cache", "name": "缓存"},
                {"id": "db", "name": "数据库"},
            ],
            "steps": [
                {
                    "from": "app",
                    "to": "cache",
                    "label": "查询键 k",
                    "note": "先查本地缓存",
                },
                {
                    "from": "cache",
                    "to": "app",
                    "label": "返回旧值",
                    "note": "命中，TTL 未过期",
                },
                {
                    "from": "app",
                    "to": "db",
                    "label": "写回新值",
                    "note": "异步刷新缓存",
                },
            ],
            "states": [
                {"after": 1, "values": {"cache": "检查 TTL"}},
                {"after": 2, "values": {"app": "拿到旧值", "cache": "返回命中"}},
                {"after": 3, "values": {"db": "写入新值"}},
            ],
        },
        "html_contains": (
            'id="msg-1"',
            'id="msg-2"',
            'id="msg-3"',
            'id="state-app"',
            'id="step-prev"',
            'aria-label="步骤进度"',
        ),
        "html_excludes": ('id="mode-controls"',),
    },
    {
        "id": "process_modes_join",
        "shape": "process",
        "title": "SQL JOIN 模式与不同步数预设",
        "summary_markdown": "## SQL JOIN\n\n切换 INNER/LEFT/RIGHT 模式查看保留行差异。",
        "scene": {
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
                            "label": "扫描左表",
                            "note": "从左表每一行出发",
                        },
                        {
                            "from": "left",
                            "to": "out",
                            "label": "保留左表行",
                            "note": "没有订单也保留",
                        },
                        {
                            "from": "right",
                            "to": "out",
                            "label": "补 NULL",
                            "note": "Carol 没有订单",
                        },
                        {
                            "from": "left",
                            "to": "out",
                            "label": "合并结果",
                            "note": "左表三行全部输出",
                        },
                    ],
                    "states": [
                        {"after": 1, "values": {"left": "保留 3 行"}},
                        {"after": 4, "values": {"out": "3 行"}},
                    ],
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
        },
        "html_contains": (
            'id="mode-controls"',
            'id="mode-0" aria-pressed="true"',
            'id="mode-1" aria-pressed="false"',
            'id="mode-2" aria-pressed="false"',
            'id="mode-1-msg-4"',
            'id="mode-2-msg-2"',
            'id="step" min="0" max="2"',
        ),
        "html_excludes": (),
    },
    {
        "id": "trace_binary_search_legacy",
        "shape": "trace",
        "title": "二分查找（指针/区间/高亮）",
        "summary_markdown": "## 二分查找\n\n每轮比较中点并缩小一半区间。",
        "scene": {
            "kind": "trace",
            "elements": [
                {"label": "1"},
                {"label": "3"},
                {"label": "5"},
                {"label": "7"},
                {"label": "9"},
            ],
            "pointers": [
                {"id": "low", "label": "low"},
                {"id": "high", "label": "high"},
                {"id": "mid", "label": "mid"},
            ],
            "steps": [
                {
                    "label": "取中点",
                    "note": "mid=2，a[2]=5 < 7，搜索右半段",
                    "pointers": {"low": 0, "high": 4, "mid": 2},
                    "interval": [0, 4],
                    "highlight": [2],
                },
                {
                    "label": "锁定右半",
                    "note": "mid=3，a[3]=7 命中目标",
                    "pointers": {"low": 3, "high": 4, "mid": 3},
                    "interval": [3, 4],
                    "highlight": [3],
                },
            ],
        },
        "html_contains": (
            'id="trace-cell-0"',
            'id="trace-value-0"',
            'text-anchor="middle">1</text>',
            'id="trace-pointer-mid"',
            'id="trace-badge-mid" data-active="true">mid = 2（5）<',
            'id="trace-interval"',
        ),
        "html_excludes": ("trace-badge-ghost",),
    },
    {
        "id": "trace_swap_only",
        "shape": "trace",
        "title": "交换步骤驱动的可变数组",
        "summary_markdown": "## 快速排序分区\n\n每一步通过 swap 真实交换数组元素。",
        "scene": {
            "kind": "trace",
            "elements": [
                {"label": "4"},
                {"label": "2"},
                {"label": "7"},
                {"label": "1"},
            ],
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
                },
                {
                    "label": "交换首尾",
                    "note": "1 < 4，交换 i 与 j",
                    "pointers": {"i": 0, "j": 3},
                    "interval": [0, 3],
                    "highlight": [3],
                    "swap": [0, 3],
                },
                {
                    "label": "交换中段",
                    "note": "继续交换 2 与 7",
                    "pointers": {"i": 1, "j": 2},
                    "interval": [1, 3],
                    "highlight": [1, 2],
                    "swap": [1, 2],
                },
            ],
        },
        "html_contains": (
            'id="trace-value-0"',
            'text-anchor="middle">4</text>',
            'text-anchor="middle">1</text>',
            'id="trace-badge-i" data-active="true">i = 0（4）<',
            'id="trace-badge-j" data-active="true">j = 3（1）<',
        ),
        "html_excludes": (),
    },
    {
        "id": "trace_array_first",
        "shape": "trace",
        "title": "首步显式数组与后续重写",
        "summary_markdown": "## 数组轨迹\n\n首步用 array 直接声明初始数组，后续步骤继续更新。",
        "scene": {
            "kind": "trace",
            "elements": [
                {"label": "x"},
                {"label": "y"},
                {"label": "z"},
            ],
            "pointers": [{"id": "p", "label": "p"}],
            "steps": [
                {
                    "label": "初始数组",
                    "note": "数组为 9,8,7",
                    "pointers": {"p": 0},
                    "interval": [0, 2],
                    "highlight": [0],
                    "array": ["9", "8", "7"],
                },
                {
                    "label": "交换末尾",
                    "note": "交换下标 1 与 2",
                    "pointers": {"p": 1},
                    "interval": [1, 2],
                    "highlight": [1],
                    "swap": [1, 2],
                },
                {
                    "label": "重写数组",
                    "note": "数组变为 5,5,6",
                    "pointers": {"p": 2},
                    "interval": [0, 2],
                    "highlight": [2],
                    "array": ["5", "5", "6"],
                },
            ],
        },
        "html_contains": (
            'id="trace-value-0"',
            'text-anchor="middle">9</text>',
            'text-anchor="middle">8</text>',
            'text-anchor="middle">7</text>',
            'id="trace-badge-p" data-active="true">p = 0（9）<',
        ),
        "html_excludes": ('text-anchor="middle">x</text>',),
    },
)

B04_SAMPLE_BY_ID = {sample["id"]: sample for sample in B04_SAMPLES}
