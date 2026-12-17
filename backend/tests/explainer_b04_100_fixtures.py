"""Fixed 2D fixtures for the B04 first-batch 100-scenario catalog (#933).

Every scene here pins the declarative fields and the deterministic facts a
reader can check on first paint, matching the architecture of
:mod:`tests.explainer_b04_2d_samples` (#911): the same dict shape plus a
``runtime`` block that names the frozen-script interactions and the values
before/after them. No provider call, no animation, no 3D.
"""
from __future__ import annotations

B04_100_FIXTURES = (
    {
        "id": "math_exp_vs_quadratic",
        "shape": "relation",
        "title": "指数与二次增长对比",
        "summary_markdown": (
            "## 指数与二次增长\n\n拖动强度 a，观察指数曲线与二次曲线的增长差异。"
        ),
        "scene": {
            "kind": "relation",
            "variables": [
                {
                    "id": "a",
                    "label": "强度",
                    "min": 1,
                    "max": 3,
                    "step": 0.5,
                    "value": 1,
                }
            ],
            "plot": {
                "xVariable": "x",
                "xLabel": "x",
                "yLabel": "y",
                "expression": "a * 2^x",
                "id": "main",
                "label": "指数",
            },
            "series": [
                {"id": "quad", "label": "二次", "expression": "a * x^2 / 4"}
            ],
            "readouts": [
                {"id": "coef", "label": "强度", "expression": "a"}
            ],
            "domain": {"xMin": 0, "xMax": 5, "yMin": 0, "yMax": 40},
        },
        "html_contains": (
            'id="relation-legend"',
            ">指数<",
            ">二次<",
            'id="relation-curve"',
            'id="relation-curve-quad"',
            'id="readout-coef">1<',
            'id="var-a"',
        ),
        "html_excludes": (),
        "runtime": {
            "capture": [
                "readout-coef",
                "var-value-a",
                "relation-curve",
                "relation-curve-quad",
            ],
            "interactions": [{"id": "var-a", "value": "2", "event": "input"}],
            "before": {
                "readout-coef": {"text": "1"},
                "var-value-a": {"text": "1"},
            },
            "after": {
                "readout-coef": {"text": "2"},
                "var-value-a": {"text": "2"},
            },
            "changed": ["relation-curve", "relation-curve-quad"],
        },
    },
    {
        "id": "math_linear_system",
        "shape": "relation",
        "title": "二元一次方程组与交点",
        "summary_markdown": "## 二元一次方程组\n\n拖动斜率 a，两条直线的交点随之移动。",
        "scene": {
            "kind": "relation",
            "variables": [
                {
                    "id": "a",
                    "label": "斜率",
                    "min": 1,
                    "max": 4,
                    "step": 0.5,
                    "value": 2,
                }
            ],
            "plot": {
                "xVariable": "x",
                "xLabel": "x",
                "yLabel": "y",
                "expression": "a * x - 3",
                "id": "l1",
                "label": "直线1",
            },
            "series": [{"id": "l2", "label": "直线2", "expression": "-x + 6"}],
            "keypoints": [
                {"id": "cross", "label": "交点", "curves": ["l1", "l2"]}
            ],
            "domain": {"xMin": -2, "xMax": 6, "yMin": -4, "yMax": 8},
        },
        "html_contains": (
            ">直线1<",
            ">直线2<",
            'id="relation-curve"',
            'id="relation-curve-l2"',
            'id="relation-keypoint-value-cross">x = 3, y = 3<',
            'id="relation-keypoint-cross-0" visibility="visible"',
        ),
        "html_excludes": ('id="relation-keypoint-cross-1" visibility="visible"',),
        "runtime": {
            "capture": [
                "relation-keypoint-value-cross",
                "relation-keypoint-cross-0",
                "relation-keypoint-dot-cross-0",
                "relation-curve",
                "relation-curve-l2",
            ],
            "interactions": [{"id": "var-a", "value": "3", "event": "input"}],
            "before": {
                "relation-keypoint-value-cross": {"text": "x = 3, y = 3"},
                "relation-keypoint-cross-0": {"attributes": {"visibility": "visible"}},
            },
            "after": {
                "relation-keypoint-value-cross": {
                    "text": "x = 2.25, y = 3.75"
                },
            },
            "changed": [
                "relation-keypoint-value-cross",
                "relation-keypoint-dot-cross-0",
                "relation-curve",
            ],
            "unchanged": ["relation-curve-l2"],
        },
    },
    {
        "id": "math_complex_vector",
        "shape": "vector",
        "title": "复数平面与模长夹角",
        "summary_markdown": "## 复数平面\n\n把实部与虚部当作二维分量，拖动观察模长与夹角。",
        "scene": {
            "kind": "vector",
            "variables": [
                {
                    "id": "vx",
                    "label": "实部",
                    "min": -5,
                    "max": 5,
                    "step": 0.5,
                    "value": 3,
                },
                {
                    "id": "vy",
                    "label": "虚部",
                    "min": -5,
                    "max": 5,
                    "step": 0.5,
                    "value": 4,
                },
            ],
            "vector": {"xVariable": "vx", "yVariable": "vy", "angleUnit": "deg"},
            "domain": {"xMin": -6, "xMax": 6, "yMin": -6, "yMax": 6},
        },
        "html_contains": (
            'id="vector-magnitude">5<',
            'id="vector-angle">53.13°<',
            'id="vector-arrow-line"',
            'id="vector-arrow-head"',
            'id="vector-comp-x"',
            'id="vector-comp-y"',
        ),
        "html_excludes": (),
        "runtime": {
            "capture": [
                "vector-magnitude",
                "vector-angle",
                "vector-arrow-line",
                "vector-arrow-head",
            ],
            "interactions": [{"id": "var-vy", "value": "0", "event": "input"}],
            "before": {
                "vector-magnitude": {"text": "5"},
                "vector-angle": {"text": "53.13°"},
            },
            "after": {
                "vector-magnitude": {"text": "3"},
                "vector-angle": {"text": "0°"},
            },
            "changed": ["vector-arrow-line", "vector-arrow-head"],
        },
    },
    {
        "id": "geo_quadrant_vector",
        "shape": "vector",
        "title": "向量象限与夹角",
        "summary_markdown": "## 向量象限\n\n拖动 x 分量，观察向量在象限之间变化时夹角如何变化。",
        "scene": {
            "kind": "vector",
            "variables": [
                {
                    "id": "vx",
                    "label": "x 分量",
                    "min": -4,
                    "max": 4,
                    "step": 0.5,
                    "value": -2,
                },
                {
                    "id": "vy",
                    "label": "y 分量",
                    "min": -4,
                    "max": 4,
                    "step": 0.5,
                    "value": 3,
                },
            ],
            "vector": {"xVariable": "vx", "yVariable": "vy", "angleUnit": "deg"},
            "domain": {"xMin": -5, "xMax": 5, "yMin": -5, "yMax": 5},
        },
        "html_contains": (
            'id="vector-magnitude">3.61<',
            'id="vector-angle">123.69°<',
            'id="vector-arrow-line"',
        ),
        "html_excludes": (),
        "runtime": {
            "capture": [
                "vector-magnitude",
                "vector-angle",
                "vector-arrow-line",
                "vector-comp-x",
            ],
            "interactions": [{"id": "var-vx", "value": "2", "event": "input"}],
            "before": {
                "vector-magnitude": {"text": "3.61"},
                "vector-angle": {"text": "123.69°"},
            },
            "after": {
                "vector-magnitude": {"text": "3.61"},
                "vector-angle": {"text": "56.31°"},
            },
            "changed": ["vector-arrow-line", "vector-comp-x"],
        },
    },
    {
        "id": "physics_projectile",
        "shape": "relation",
        "title": "抛体运动轨迹",
        "summary_markdown": "## 抛体运动\n\n拖动初速度参数 v，观察轨迹与最大高度读数。",
        "scene": {
            "kind": "relation",
            "variables": [
                {
                    "id": "v",
                    "label": "初速度",
                    "min": 1,
                    "max": 3,
                    "step": 0.5,
                    "value": 2,
                }
            ],
            "plot": {
                "xVariable": "x",
                "xLabel": "水平距离",
                "yLabel": "高度",
                "expression": "v * x - x^2 / 4",
                "id": "main",
                "label": "轨迹",
            },
            "readouts": [
                {"id": "peak", "label": "最大高度", "expression": "v^2"}
            ],
            "domain": {"xMin": 0, "xMax": 6, "yMin": 0, "yMax": 12},
        },
        "html_contains": (
            'id="relation-curve"',
            'id="readout-peak">4<',
            'id="var-v"',
        ),
        "html_excludes": (),
        "runtime": {
            "capture": ["readout-peak", "relation-curve", "var-value-v"],
            "interactions": [{"id": "var-v", "value": "3", "event": "input"}],
            "before": {"readout-peak": {"text": "4"}, "var-value-v": {"text": "2"}},
            "after": {"readout-peak": {"text": "9"}, "var-value-v": {"text": "3"}},
            "changed": ["relation-curve"],
        },
    },
    {
        "id": "physics_constant_velocity",
        "shape": "relation",
        "title": "匀速直线运动",
        "summary_markdown": "## 匀速直线运动\n\n拖动速度 v，观察 s = v·t 曲线与速度读数。",
        "scene": {
            "kind": "relation",
            "variables": [
                {
                    "id": "v",
                    "label": "速度",
                    "min": 1,
                    "max": 5,
                    "step": 0.5,
                    "value": 2,
                }
            ],
            "plot": {
                "xVariable": "t",
                "xLabel": "时间 t",
                "yLabel": "位移 s",
                "expression": "v * t",
                "id": "main",
                "label": "位移",
            },
            "readouts": [
                {"id": "speed", "label": "当前速度", "expression": "v", "unit": "m/s"}
            ],
            "domain": {"xMin": 0, "xMax": 6, "yMin": 0, "yMax": 30},
        },
        "html_contains": (
            'id="relation-curve"',
            'id="readout-speed">2 m/s<',
            'id="var-v"',
        ),
        "html_excludes": (),
        "runtime": {
            "capture": ["readout-speed", "relation-curve", "var-value-v"],
            "interactions": [{"id": "var-v", "value": "4", "event": "input"}],
            "before": {
                "readout-speed": {"text": "2 m/s"},
                "var-value-v": {"text": "2"},
            },
            "after": {
                "readout-speed": {"text": "4 m/s"},
                "var-value-v": {"text": "4"},
            },
            "changed": ["relation-curve"],
        },
    },
    {
        "id": "physics_pendulum_static",
        "shape": "relation",
        "title": "单摆周期静态曲线",
        "summary_markdown": (
            "## 单摆周期\n\n只画静态 T(L) 曲线与周期读数；没有连续摆动动画或拖拽。"
        ),
        "scene": {
            "kind": "relation",
            "variables": [
                {
                    "id": "g",
                    "label": "重力",
                    "min": 8,
                    "max": 12,
                    "step": 0.2,
                    "value": 9.8,
                }
            ],
            "plot": {
                "xVariable": "x",
                "xLabel": "摆长 L",
                "yLabel": "周期 T",
                "expression": "6.28 * sqrt(x / g)",
                "id": "main",
                "label": "周期曲线",
            },
            "readouts": [
                {
                    "id": "period",
                    "label": "周期 L=1",
                    "expression": "6.28 * sqrt(1 / g)",
                    "unit": "s",
                }
            ],
            "domain": {"xMin": 0, "xMax": 2.5, "yMin": 0, "yMax": 4},
        },
        "html_contains": (
            'id="relation-curve"',
            'id="readout-period">2.01 s<',
            'id="var-g"',
        ),
        "html_excludes": ('id="play"', 'id="drag"'),
        "runtime": {
            "capture": ["readout-period", "relation-curve", "var-value-g"],
            "interactions": [{"id": "var-g", "value": "12", "event": "input"}],
            "before": {
                "readout-period": {"text": "2.01 s"},
                "var-value-g": {"text": "9.8"},
            },
            "after": {
                "readout-period": {"text": "1.81 s"},
                "var-value-g": {"text": "12"},
            },
            "changed": ["relation-curve"],
        },
    },
    {
        "id": "bio_enzyme_michaelis",
        "shape": "relation",
        "title": "酶促反应米氏方程",
        "summary_markdown": "## 酶促反应速率\n\n拖动最大速率与半饱和常数，观察米氏方程曲线。",
        "scene": {
            "kind": "relation",
            "variables": [
                {
                    "id": "vmax",
                    "label": "最大速率",
                    "min": 4,
                    "max": 10,
                    "step": 1,
                    "value": 6,
                },
                {
                    "id": "km",
                    "label": "半饱和",
                    "min": 1,
                    "max": 4,
                    "step": 0.5,
                    "value": 2,
                },
            ],
            "plot": {
                "xVariable": "s",
                "xLabel": "底物 s",
                "yLabel": "速率 v",
                "expression": "vmax * s / (km + s)",
                "id": "main",
                "label": "米氏方程",
            },
            "readouts": [
                {"id": "rate", "label": "低浓度近似", "expression": "vmax / km"}
            ],
            "domain": {"xMin": 0, "xMax": 10, "yMin": 0, "yMax": 10},
        },
        "html_contains": (
            'id="relation-curve"',
            'id="readout-rate">3<',
            'id="var-vmax"',
            'id="var-km"',
        ),
        "html_excludes": (),
        "runtime": {
            "capture": ["readout-rate", "relation-curve", "var-value-vmax"],
            "interactions": [{"id": "var-vmax", "value": "10", "event": "input"}],
            "before": {"readout-rate": {"text": "3"}, "var-value-vmax": {"text": "6"}},
            "after": {"readout-rate": {"text": "5"}, "var-value-vmax": {"text": "10"}},
            "changed": ["relation-curve"],
        },
    },
    {
        "id": "bio_ph_activity",
        "shape": "relation",
        "title": "酶活性与 pH",
        "summary_markdown": "## 酶活性与 pH\n\n拖动最适 pH，观察活性曲线的峰值位置变化。",
        "scene": {
            "kind": "relation",
            "variables": [
                {
                    "id": "p",
                    "label": "最适pH",
                    "min": 4,
                    "max": 10,
                    "step": 0.5,
                    "value": 7,
                }
            ],
            "plot": {
                "xVariable": "x",
                "xLabel": "pH",
                "yLabel": "活性",
                "expression": "1.5 / (1 + (x - p)^2)",
                "id": "main",
                "label": "酶活性",
            },
            "readouts": [
                {"id": "opt", "label": "最适 pH", "expression": "p"}
            ],
            "domain": {"xMin": 0, "xMax": 14, "yMin": 0, "yMax": 2},
        },
        "html_contains": (
            'id="relation-curve"',
            'id="readout-opt">7<',
            'id="var-p"',
        ),
        "html_excludes": (),
        "runtime": {
            "capture": ["readout-opt", "relation-curve", "var-value-p"],
            "interactions": [{"id": "var-p", "value": "8", "event": "input"}],
            "before": {"readout-opt": {"text": "7"}, "var-value-p": {"text": "7"}},
            "after": {"readout-opt": {"text": "8"}, "var-value-p": {"text": "8"}},
            "changed": ["relation-curve"],
        },
    },
    {
        "id": "econ_demand_curve",
        "shape": "relation",
        "title": "需求价格曲线",
        "summary_markdown": "## 需求价格曲线\n\n拖动需求强度 a，观察 Q = a/P 曲线。",
        "scene": {
            "kind": "relation",
            "variables": [
                {
                    "id": "a",
                    "label": "需求强度",
                    "min": 4,
                    "max": 10,
                    "step": 1,
                    "value": 6,
                }
            ],
            "plot": {
                "xVariable": "p",
                "xLabel": "价格 P",
                "yLabel": "需求量 Q",
                "expression": "a / p",
                "id": "main",
                "label": "需求",
            },
            "readouts": [
                {"id": "at1", "label": "价格为1时", "expression": "a"}
            ],
            "domain": {"xMin": 1, "xMax": 10, "yMin": 0, "yMax": 10},
        },
        "html_contains": (
            'id="relation-curve"',
            'id="readout-at1">6<',
            'id="var-a"',
        ),
        "html_excludes": (),
        "runtime": {
            "capture": ["readout-at1", "relation-curve", "var-value-a"],
            "interactions": [{"id": "var-a", "value": "10", "event": "input"}],
            "before": {"readout-at1": {"text": "6"}, "var-value-a": {"text": "6"}},
            "after": {"readout-at1": {"text": "10"}, "var-value-a": {"text": "10"}},
            "changed": ["relation-curve"],
        },
    },
    {
        "id": "econ_compound_interest",
        "shape": "relation",
        "title": "复利增长",
        "summary_markdown": "## 复利增长\n\n拖动年利率与本金，观察本息和曲线与十年后读数。",
        "scene": {
            "kind": "relation",
            "variables": [
                {
                    "id": "r",
                    "label": "年利率",
                    "min": 0.05,
                    "max": 0.2,
                    "step": 0.05,
                    "value": 0.1,
                },
                {
                    "id": "p",
                    "label": "本金",
                    "min": 1,
                    "max": 2,
                    "step": 0.5,
                    "value": 1,
                },
            ],
            "plot": {
                "xVariable": "t",
                "xLabel": "年数 t",
                "yLabel": "本息和",
                "expression": "p * (1 + r)^t",
                "id": "main",
                "label": "复利",
            },
            "readouts": [
                {
                    "id": "total10",
                    "label": "10 年后",
                    "expression": "p * (1 + r)^10",
                }
            ],
            "domain": {"xMin": 0, "xMax": 10, "yMin": 0, "yMax": 12},
        },
        "html_contains": (
            'id="relation-curve"',
            'id="readout-total10">2.59<',
            'id="var-r"',
            'id="var-p"',
        ),
        "html_excludes": (),
        "runtime": {
            "capture": ["readout-total10", "relation-curve", "var-value-r"],
            "interactions": [{"id": "var-r", "value": "0.2", "event": "input"}],
            "before": {
                "readout-total10": {"text": "2.59"},
                "var-value-r": {"text": "0.1"},
            },
            "after": {
                "readout-total10": {"text": "6.19"},
                "var-value-r": {"text": "0.2"},
            },
            "changed": ["relation-curve"],
        },
    },
    {
        "id": "net_tcp_handshake",
        "shape": "process",
        "title": "TCP 三次握手",
        "summary_markdown": "## TCP 三次握手\n\n按步骤查看 SYN、SYN+ACK 与 ACK 的状态迁移。",
        "scene": {
            "kind": "process",
            "entities": [
                {"id": "client", "name": "客户端", "sub": "发起连接"},
                {"id": "server", "name": "服务端", "sub": "监听端口"},
            ],
            "steps": [
                {
                    "from": "client",
                    "to": "server",
                    "label": "SYN",
                    "note": "客户端请求建立连接，携带初始序列号",
                },
                {
                    "from": "server",
                    "to": "client",
                    "label": "SYN + ACK",
                    "note": "服务端确认并同步自己的序列号",
                },
                {
                    "from": "client",
                    "to": "server",
                    "label": "ACK",
                    "note": "客户端确认，连接进入 ESTABLISHED",
                },
            ],
            "states": [
                {"after": 1, "values": {"client": "SYN-SENT"}},
                {"after": 2, "values": {"server": "SYN-RECEIVED"}},
                {
                    "after": 3,
                    "values": {"client": "ESTABLISHED", "server": "ESTABLISHED"},
                },
            ],
        },
        "html_contains": (
            'id="msg-1"',
            'id="msg-2"',
            'id="msg-3"',
            'id="state-client"',
            'id="state-server"',
            'id="step-next"',
            'id="step-prev"',
            'id="step-reset"',
        ),
        "html_excludes": ('id="mode-controls"',),
        "runtime": {
            "capture": [
                "panel-title",
                "step-label",
                "msg-1",
                "msg-3",
                "state-client",
                "state-server",
            ],
            "interactions": [{"id": "step", "value": "3", "event": "input"}],
            "before": {
                "step-label": {"text": "0 / 3"},
                "panel-title": {"text": "起点"},
                "msg-1": {"attributes": {"visibility": "hidden"}},
                "state-client": {"text": "—"},
            },
            "after": {
                "step-label": {"text": "3 / 3"},
                "panel-title": {"text": "ACK"},
                "msg-1": {"attributes": {"visibility": "visible"}},
                "state-client": {"text": "ESTABLISHED"},
                "state-server": {"text": "ESTABLISHED"},
            },
            "snapshot_contains": ["TCP 三次握手", "ACK", "客户端=ESTABLISHED"],
        },
    },
    {
        "id": "net_dns_recursive",
        "shape": "process",
        "title": "DNS 递归解析",
        "summary_markdown": "## DNS 递归解析\n\n查看客户端、本地解析器与根/顶级/权威服务器的交互。",
        "scene": {
            "kind": "process",
            "entities": [
                {"id": "client", "name": "客户端", "sub": "发起查询"},
                {"id": "resolver", "name": "本地解析器"},
                {"id": "root", "name": "根服务器"},
                {"id": "tld", "name": ".com 服务器"},
                {"id": "auth", "name": "权威服务器"},
            ],
            "steps": [
                {
                    "from": "client",
                    "to": "resolver",
                    "label": "查询 www.example.com",
                    "note": "客户端向本地解析器发起递归查询",
                },
                {
                    "from": "resolver",
                    "to": "root",
                    "label": "询问根服务器",
                    "note": "根服务器返回 .com 顶级域",
                },
                {
                    "from": "resolver",
                    "to": "tld",
                    "label": "询问 .com 服务器",
                    "note": ".com 返回权威服务器地址",
                },
                {
                    "from": "resolver",
                    "to": "auth",
                    "label": "询问权威服务器",
                    "note": "权威服务器返回 A 记录 93.184.216.34",
                },
            ],
            "states": [
                {"after": 1, "values": {"client": "等待应答"}},
                {
                    "after": 4,
                    "values": {"client": "拿到 A 记录", "resolver": "缓存结果"},
                },
            ],
        },
        "html_contains": (
            'id="msg-1"',
            'id="msg-4"',
            'id="state-resolver"',
            'id="state-auth"',
        ),
        "html_excludes": ('id="mode-controls"',),
        "runtime": {
            "capture": [
                "panel-title",
                "step-label",
                "msg-4",
                "state-client",
                "state-resolver",
            ],
            "interactions": [{"id": "step", "value": "4", "event": "input"}],
            "before": {
                "step-label": {"text": "0 / 4"},
                "state-client": {"text": "—"},
                "msg-4": {"attributes": {"visibility": "hidden"}},
            },
            "after": {
                "step-label": {"text": "4 / 4"},
                "panel-title": {"text": "询问权威服务器"},
                "state-client": {"text": "拿到 A 记录"},
                "state-resolver": {"text": "缓存结果"},
                "msg-4": {"attributes": {"visibility": "visible"}},
            },
        },
    },
    {
        "id": "db_isolation_modes",
        "shape": "process",
        "title": "事务隔离级别模式",
        "summary_markdown": "## 事务隔离级别\n\n切换读未提交、读已提交、可重复读三种模式查看差异。",
        "scene": {
            "kind": "process",
            "entities": [
                {"id": "txA", "name": "事务 A"},
                {"id": "txB", "name": "事务 B"},
                {"id": "db", "name": "数据库"},
            ],
            "modes": [
                {
                    "label": "读未提交",
                    "steps": [
                        {
                            "from": "txA",
                            "to": "db",
                            "label": "写入未提交数据",
                            "note": "事务 A 修改余额但未提交",
                        },
                        {
                            "from": "txB",
                            "to": "db",
                            "label": "读到未提交值",
                            "note": "脏读：事务 B 读到未提交的余额",
                        },
                    ],
                    "states": [{"after": 2, "values": {"txB": "读到 90"}}],
                },
                {
                    "label": "读已提交",
                    "steps": [
                        {
                            "from": "txA",
                            "to": "db",
                            "label": "写入未提交数据",
                            "note": "事务 A 修改余额但未提交",
                        },
                        {
                            "from": "txB",
                            "to": "db",
                            "label": "读到旧值",
                            "note": "不会脏读，只读到已提交的 100",
                        },
                        {
                            "from": "txA",
                            "to": "db",
                            "label": "提交事务",
                            "note": "事务 A 提交后其他事务才可见",
                        },
                    ],
                    "states": [
                        {"after": 2, "values": {"txB": "读到 100"}},
                        {"after": 3, "values": {"db": "已提交"}},
                    ],
                },
                {
                    "label": "可重复读",
                    "steps": [
                        {
                            "from": "txA",
                            "to": "db",
                            "label": "第一次读取",
                            "note": "事务 A 读取余额 100",
                        },
                        {
                            "from": "txB",
                            "to": "db",
                            "label": "修改并提交",
                            "note": "事务 B 提交修改",
                        },
                        {
                            "from": "txA",
                            "to": "db",
                            "label": "第二次读取",
                            "note": "事务 A 再读一次",
                        },
                        {
                            "from": "txA",
                            "to": "db",
                            "label": "仍读到同一值",
                            "note": "快照读保证两次结果一致",
                        },
                    ],
                    "states": [{"after": 4, "values": {"txA": "两次均为 100"}}],
                },
            ],
        },
        "html_contains": (
            'id="mode-controls"',
            'id="mode-0" aria-pressed="true"',
            'id="mode-1" aria-pressed="false"',
            'id="mode-2" aria-pressed="false"',
            'id="mode-2-msg-4"',
            'id="step" min="0" max="2"',
        ),
        "html_excludes": (),
        "runtime": {
            "capture": [
                "step",
                "step-label",
                "panel-title",
                "mode-0",
                "mode-2",
                "mode-2-msg-4",
                "state-txA",
            ],
            "interactions": [
                {"id": "mode-2", "event": "click"},
                {"id": "step", "value": "4", "event": "input"},
            ],
            "before": {
                "step-label": {"text": "0 / 2"},
                "panel-title": {"text": "读未提交 · 起点"},
            },
            "after": {
                "step": {"attributes": {"max": "4"}},
                "step-label": {"text": "4 / 4"},
                "panel-title": {"text": "可重复读 · 仍读到同一值"},
                "mode-0": {"attributes": {"aria-pressed": "false"}},
                "mode-2": {"attributes": {"aria-pressed": "true"}},
                "mode-2-msg-4": {"attributes": {"visibility": "visible"}},
                "state-txA": {"text": "两次均为 100"},
            },
            "changed": ["mode-2-msg-4", "state-txA"],
        },
    },
    {
        "id": "db_commit_rollback",
        "shape": "process",
        "title": "事务提交与回滚",
        "summary_markdown": "## 事务提交与回滚\n\n查看 BEGIN、WAL 日志与 COMMIT 的先后顺序。",
        "scene": {
            "kind": "process",
            "entities": [
                {"id": "app", "name": "应用"},
                {"id": "db", "name": "数据库"},
                {"id": "wal", "name": "日志"},
            ],
            "steps": [
                {
                    "from": "app",
                    "to": "db",
                    "label": "BEGIN",
                    "note": "开启事务",
                },
                {
                    "from": "app",
                    "to": "wal",
                    "label": "写日志",
                    "note": "先写 WAL 日志",
                },
                {
                    "from": "wal",
                    "to": "db",
                    "label": "写入数据页",
                    "note": "日志落盘后写数据",
                },
                {
                    "from": "db",
                    "to": "app",
                    "label": "COMMIT",
                    "note": "提交成功，返回应用",
                },
            ],
            "states": [
                {"after": 1, "values": {"app": "事务开始"}},
                {"after": 3, "values": {"db": "已写入"}},
                {
                    "after": 4,
                    "values": {
                        "app": "提交成功",
                        "db": "已提交",
                        "wal": "已落盘",
                    },
                },
            ],
        },
        "html_contains": (
            'id="msg-1"',
            'id="msg-4"',
            'id="state-wal"',
            'id="state-db"',
        ),
        "html_excludes": ('id="mode-controls"',),
        "runtime": {
            "capture": [
                "panel-title",
                "step-label",
                "state-app",
                "state-db",
                "state-wal",
            ],
            "interactions": [{"id": "step", "value": "4", "event": "input"}],
            "before": {
                "step-label": {"text": "0 / 4"},
                "state-app": {"text": "—"},
                "state-wal": {"text": "—"},
            },
            "after": {
                "step-label": {"text": "4 / 4"},
                "panel-title": {"text": "COMMIT"},
                "state-app": {"text": "提交成功"},
                "state-db": {"text": "已提交"},
                "state-wal": {"text": "已落盘"},
            },
        },
    },
    {
        "id": "bio_central_dogma",
        "shape": "process",
        "title": "中心法则转录翻译",
        "summary_markdown": "## 中心法则\n\n按步骤查看转录、加工与翻译。",
        "scene": {
            "kind": "process",
            "entities": [
                {"id": "dna", "name": "DNA"},
                {"id": "rna", "name": "RNA"},
                {"id": "protein", "name": "蛋白质"},
            ],
            "steps": [
                {
                    "from": "dna",
                    "to": "rna",
                    "label": "转录",
                    "note": "以 DNA 为模板合成 mRNA",
                },
                {
                    "from": "rna",
                    "to": "rna",
                    "label": "加工",
                    "note": "mRNA 剪接与加帽",
                },
                {
                    "from": "rna",
                    "to": "protein",
                    "label": "翻译",
                    "note": "核糖体读取密码子合成蛋白质",
                },
            ],
            "states": [
                {"after": 1, "values": {"rna": "mRNA 前体"}},
                {"after": 2, "values": {"rna": "成熟 mRNA"}},
                {"after": 3, "values": {"protein": "多肽链"}},
            ],
        },
        "html_contains": (
            'id="msg-1"',
            'id="msg-2"',
            'id="msg-3"',
            'id="state-protein"',
        ),
        "html_excludes": ('id="mode-controls"',),
        "runtime": {
            "capture": ["panel-title", "step-label", "state-rna", "state-protein"],
            "interactions": [{"id": "step", "value": "3", "event": "input"}],
            "before": {
                "step-label": {"text": "0 / 3"},
                "state-rna": {"text": "—"},
                "state-protein": {"text": "—"},
            },
            "after": {
                "step-label": {"text": "3 / 3"},
                "panel-title": {"text": "翻译"},
                "state-rna": {"text": "成熟 mRNA"},
                "state-protein": {"text": "多肽链"},
            },
        },
    },
    {
        "id": "lang_dialogue_turns",
        "shape": "process",
        "title": "对话轮次结构",
        "summary_markdown": "## 对话轮次\n\n查看提问、回答、追问、澄清四个轮次。",
        "scene": {
            "kind": "process",
            "entities": [
                {"id": "a", "name": "说话人 A"},
                {"id": "b", "name": "说话人 B"},
            ],
            "steps": [
                {
                    "from": "a",
                    "to": "b",
                    "label": "提问",
                    "note": "A 提出一个开放问题",
                },
                {
                    "from": "b",
                    "to": "a",
                    "label": "回答",
                    "note": "B 给出初步回答",
                },
                {
                    "from": "a",
                    "to": "b",
                    "label": "追问",
                    "note": "A 追问理由",
                },
                {
                    "from": "b",
                    "to": "a",
                    "label": "澄清",
                    "note": "B 补充条件与例子",
                },
            ],
            "states": [
                {"after": 2, "values": {"a": "听完回答"}},
                {
                    "after": 4,
                    "values": {"a": "理解澄清", "b": "完成澄清"},
                },
            ],
        },
        "html_contains": (
            'id="msg-1"',
            'id="msg-4"',
            'id="state-a"',
            'id="state-b"',
        ),
        "html_excludes": (),
        "runtime": {
            "capture": ["panel-title", "step-label", "state-a", "state-b"],
            "interactions": [{"id": "step", "value": "4", "event": "input"}],
            "before": {
                "step-label": {"text": "0 / 4"},
                "state-a": {"text": "—"},
                "state-b": {"text": "—"},
            },
            "after": {
                "step-label": {"text": "4 / 4"},
                "panel-title": {"text": "澄清"},
                "state-a": {"text": "理解澄清"},
                "state-b": {"text": "完成澄清"},
            },
        },
    },
    {
        "id": "human_causal_chain",
        "shape": "process",
        "title": "历史事件因果链",
        "summary_markdown": "## 历史事件因果链\n\n查看导火索、核心事件与长期结果的因果推进。",
        "scene": {
            "kind": "process",
            "entities": [
                {"id": "cause", "name": "导火索"},
                {"id": "event", "name": "核心事件"},
                {"id": "result", "name": "长期结果"},
            ],
            "steps": [
                {
                    "from": "cause",
                    "to": "event",
                    "label": "触发",
                    "note": "直接原因引出核心事件",
                },
                {
                    "from": "event",
                    "to": "result",
                    "label": "引发",
                    "note": "核心事件带来长期变化",
                },
                {
                    "from": "result",
                    "to": "event",
                    "label": "反馈",
                    "note": "长期变化反过来影响事件评价",
                },
            ],
            "states": [
                {"after": 1, "values": {"event": "被触发"}},
                {"after": 3, "values": {"result": "持续影响"}},
            ],
        },
        "html_contains": (
            'id="msg-1"',
            'id="msg-3"',
            'id="state-event"',
            'id="state-result"',
        ),
        "html_excludes": (),
        "runtime": {
            "capture": ["panel-title", "step-label", "state-event", "state-result"],
            "interactions": [{"id": "step", "value": "3", "event": "input"}],
            "before": {
                "step-label": {"text": "0 / 3"},
                "state-event": {"text": "—"},
                "state-result": {"text": "—"},
            },
            "after": {
                "step-label": {"text": "3 / 3"},
                "panel-title": {"text": "反馈"},
                "state-event": {"text": "被触发"},
                "state-result": {"text": "持续影响"},
            },
        },
    },
    {
        "id": "algo_bubble_pass",
        "shape": "trace",
        "title": "冒泡排序单趟交换",
        "summary_markdown": "## 冒泡排序单趟\n\n通过 swap 让相邻逆序元素真实交换。",
        "scene": {
            "kind": "trace",
            "elements": [
                {"label": "5"},
                {"label": "3"},
                {"label": "8"},
                {"label": "1"},
            ],
            "pointers": [
                {"id": "i", "label": "i"},
                {"id": "j", "label": "j"},
            ],
            "steps": [
                {
                    "label": "比较 5 与 3",
                    "note": "逆序，准备交换",
                    "pointers": {"i": 0, "j": 1},
                    "interval": [0, 1],
                    "highlight": [0, 1],
                },
                {
                    "label": "交换 5 与 3",
                    "note": "交换后 3 在前",
                    "pointers": {"i": 0, "j": 1},
                    "interval": [0, 3],
                    "highlight": [0],
                    "swap": [0, 1],
                },
                {
                    "label": "交换 8 与 1",
                    "note": "末尾逆序对交换",
                    "pointers": {"i": 2, "j": 3},
                    "interval": [2, 3],
                    "highlight": [2, 3],
                    "swap": [2, 3],
                },
            ],
        },
        "html_contains": (
            'id="trace-value-0"',
            'text-anchor="middle">5</text>',
            'id="trace-badge-i" data-active="true">i = 0（5）<',
            'id="trace-badge-j" data-active="true">j = 1（3）<',
        ),
        "html_excludes": (),
        "runtime": {
            "capture": [
                "trace-value-0",
                "trace-value-1",
                "trace-value-2",
                "trace-value-3",
                "trace-badge-i",
                "trace-badge-j",
            ],
            "interactions": [{"id": "step", "value": "3", "event": "input"}],
            "before": {
                "trace-value-0": {"text": "5"},
                "trace-value-1": {"text": "3"},
                "trace-badge-i": {"text": "i = 0（5）"},
            },
            "after": {
                "trace-value-0": {"text": "3"},
                "trace-value-1": {"text": "5"},
                "trace-value-2": {"text": "1"},
                "trace-value-3": {"text": "8"},
                "trace-badge-i": {"text": "i = 2（1）"},
                "trace-badge-j": {"text": "j = 3（8）"},
            },
            "snapshot_contains": ["数组 [3, 5, 1, 8]"],
        },
    },
    {
        "id": "algo_selection_sort",
        "shape": "trace",
        "title": "选择排序",
        "summary_markdown": "## 选择排序\n\n跟踪最小下标并在最后交换。",
        "scene": {
            "kind": "trace",
            "elements": [{"label": "4"}, {"label": "1"}, {"label": "3"}],
            "pointers": [
                {"id": "i", "label": "i"},
                {"id": "m", "label": "min"},
            ],
            "steps": [
                {
                    "label": "初始化最小下标",
                    "note": "min=0，i=0",
                    "pointers": {"i": 0, "m": 0},
                    "interval": [0, 2],
                    "highlight": [0],
                },
                {
                    "label": "找到更小值",
                    "note": "发现 1 更小，min=1",
                    "pointers": {"i": 0, "m": 1},
                    "interval": [0, 2],
                    "highlight": [1],
                },
                {
                    "label": "交换 i 与 min",
                    "note": "交换 4 与 1",
                    "pointers": {"i": 0, "m": 1},
                    "interval": [0, 2],
                    "highlight": [0],
                    "swap": [0, 1],
                },
            ],
        },
        "html_contains": (
            'id="trace-value-0"',
            'text-anchor="middle">4</text>',
            'id="trace-badge-m" data-active="true">min = 0（4）<',
        ),
        "html_excludes": (),
        "runtime": {
            "capture": [
                "trace-value-0",
                "trace-value-1",
                "trace-value-2",
                "trace-badge-i",
                "trace-badge-m",
            ],
            "interactions": [{"id": "step", "value": "3", "event": "input"}],
            "before": {
                "trace-value-0": {"text": "4"},
                "trace-value-1": {"text": "1"},
                "trace-badge-m": {"text": "min = 0（4）"},
            },
            "after": {
                "trace-value-0": {"text": "1"},
                "trace-value-1": {"text": "4"},
                "trace-value-2": {"text": "3"},
                "trace-badge-i": {"text": "i = 0（1）"},
                "trace-badge-m": {"text": "min = 1（4）"},
            },
            "snapshot_contains": ["数组 [1, 4, 3]"],
        },
    },
    {
        "id": "algo_dp_stairs",
        "shape": "trace",
        "title": "动态规划爬楼梯数组",
        "summary_markdown": "## 动态规划爬楼梯\n\n每步用 array 重写 dp 数组。",
        "scene": {
            "kind": "trace",
            "elements": [
                {"label": "0"},
                {"label": "0"},
                {"label": "0"},
                {"label": "0"},
                {"label": "0"},
            ],
            "pointers": [{"id": "k", "label": "k"}],
            "steps": [
                {
                    "label": "初始",
                    "note": "dp[0]=1, dp[1]=1",
                    "pointers": {"k": 1},
                    "interval": [0, 4],
                    "highlight": [0, 1],
                    "array": ["1", "1", "0", "0", "0"],
                },
                {
                    "label": "dp[2]",
                    "note": "dp[2]=2",
                    "pointers": {"k": 2},
                    "interval": [0, 4],
                    "highlight": [2],
                    "array": ["1", "1", "2", "0", "0"],
                },
                {
                    "label": "dp[3]",
                    "note": "dp[3]=3",
                    "pointers": {"k": 3},
                    "interval": [0, 4],
                    "highlight": [3],
                    "array": ["1", "1", "2", "3", "0"],
                },
                {
                    "label": "dp[4]",
                    "note": "dp[4]=5",
                    "pointers": {"k": 4},
                    "interval": [0, 4],
                    "highlight": [4],
                    "array": ["1", "1", "2", "3", "5"],
                },
            ],
        },
        "html_contains": (
            'id="trace-value-0"',
            'id="trace-value-4"',
            'text-anchor="middle">1</text>',
        ),
        "html_excludes": (),
        "runtime": {
            "capture": [
                "trace-value-0",
                "trace-value-1",
                "trace-value-2",
                "trace-value-3",
                "trace-value-4",
                "trace-badge-k",
            ],
            "interactions": [{"id": "step", "value": "4", "event": "input"}],
            "before": {
                "trace-value-0": {"text": "1"},
                "trace-value-1": {"text": "1"},
                "trace-value-2": {"text": "0"},
                "trace-badge-k": {"text": "k = 1（1）"},
            },
            "after": {
                "trace-value-0": {"text": "1"},
                "trace-value-1": {"text": "1"},
                "trace-value-2": {"text": "2"},
                "trace-value-3": {"text": "3"},
                "trace-value-4": {"text": "5"},
                "trace-badge-k": {"text": "k = 4（5）"},
            },
            "snapshot_contains": ["数组 [1, 1, 2, 3, 5]"],
        },
    },
    {
        "id": "lang_sentence_structure",
        "shape": "trace",
        "title": "英语句子主谓宾",
        "summary_markdown": "## 英语句子结构\n\n用指针标出主语、谓语与宾语。",
        "scene": {
            "kind": "trace",
            "elements": [
                {"label": "She"},
                {"label": "reads"},
                {"label": "books"},
            ],
            "pointers": [
                {"id": "sub", "label": "主语"},
                {"id": "verb", "label": "谓语"},
                {"id": "obj", "label": "宾语"},
            ],
            "steps": [
                {
                    "label": "找主语",
                    "note": "She 是主语",
                    "pointers": {"sub": 0},
                    "interval": [0, 2],
                    "highlight": [0],
                },
                {
                    "label": "找谓语与宾语",
                    "note": "reads 是谓语，books 是宾语",
                    "pointers": {"verb": 1, "obj": 2},
                    "interval": [1, 2],
                    "highlight": [1, 2],
                },
            ],
        },
        "html_contains": (
            'id="trace-value-0"',
            'text-anchor="middle">She</text>',
            'id="trace-badge-sub" data-active="true">主语 = 0（She）<',
            'id="trace-badge-verb" data-active="false">谓语 = —<',
        ),
        "html_excludes": (),
        "runtime": {
            "capture": [
                "trace-cell-0",
                "trace-cell-1",
                "trace-cell-2",
                "trace-badge-sub",
                "trace-badge-verb",
                "trace-badge-obj",
            ],
            "interactions": [{"id": "step", "value": "2", "event": "input"}],
            "before": {
                "trace-cell-0": {"attributes": {"fill": "#1d4ed8"}},
                "trace-badge-sub": {"text": "主语 = 0（She）"},
                "trace-badge-verb": {"text": "谓语 = —"},
            },
            "after": {
                "trace-cell-0": {"attributes": {"fill": "#eff6ff"}},
                "trace-cell-1": {"attributes": {"fill": "#1d4ed8"}},
                "trace-cell-2": {"attributes": {"fill": "#1d4ed8"}},
                "trace-badge-sub": {"text": "主语 = —"},
                "trace-badge-verb": {"text": "谓语 = 1（reads）"},
                "trace-badge-obj": {"text": "宾语 = 2（books）"},
            },
        },
    },
    {
        "id": "lang_word_order_swap",
        "shape": "trace",
        "title": "疑问句语序调整",
        "summary_markdown": "## 疑问句语序\n\n通过 swap 将 be 动词移到主语前。",
        "scene": {
            "kind": "trace",
            "elements": [
                {"label": "you"},
                {"label": "are"},
                {"label": "ready"},
            ],
            "pointers": [{"id": "p", "label": "p"}],
            "steps": [
                {
                    "label": "陈述语序",
                    "note": "主语 you 在句首",
                    "pointers": {"p": 0},
                    "interval": [0, 2],
                    "highlight": [0],
                },
                {
                    "label": "疑问倒装",
                    "note": "are 移到 you 前",
                    "pointers": {"p": 0},
                    "interval": [0, 2],
                    "highlight": [0, 1],
                    "swap": [0, 1],
                },
                {
                    "label": "保持其余顺序",
                    "note": "ready 仍在句末",
                    "pointers": {"p": 2},
                    "interval": [2, 2],
                    "highlight": [2],
                },
            ],
        },
        "html_contains": (
            'id="trace-value-0"',
            'text-anchor="middle">you</text>',
            'id="trace-badge-p" data-active="true">p = 0（you）<',
        ),
        "html_excludes": (),
        "runtime": {
            "capture": [
                "trace-value-0",
                "trace-value-1",
                "trace-value-2",
                "trace-badge-p",
            ],
            "interactions": [{"id": "step", "value": "2", "event": "input"}],
            "before": {
                "trace-value-0": {"text": "you"},
                "trace-value-1": {"text": "are"},
                "trace-badge-p": {"text": "p = 0（you）"},
            },
            "after": {
                "trace-value-0": {"text": "are"},
                "trace-value-1": {"text": "you"},
                "trace-value-2": {"text": "ready"},
                "trace-badge-p": {"text": "p = 0（are）"},
            },
            "snapshot_contains": ["数组 [are, you, ready]"],
        },
    },
)

B04_100_FIXTURE_BY_ID = {
    fixture["id"]: fixture for fixture in B04_100_FIXTURES
}
