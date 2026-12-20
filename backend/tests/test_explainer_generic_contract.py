"""Contract and formula tests for the generic interactive explainer (#132)."""
from __future__ import annotations

import copy
import json
import re
import shutil
import subprocess

import pytest

from app.services.explainer_demo_contract import MechanismInvalid, parse_mechanism_demo
from app.services.explainer_generic_contract import (
    GENERIC_CONTRACT_PROMPT,
    GENERIC_KIND_PROCESS,
    GENERIC_KIND_RELATION,
    GENERIC_KIND_TRACE,
    GENERIC_KIND_TREE,
    GENERIC_KIND_VECTOR,
    GENERIC_RUNTIME_MARKER,
    GENERIC_RUNTIME_VERSION,
    GenericContractError,
    parse_generic_scene,
    trace_step_arrays,
    validate_generic_data,
)
from app.services.explainer_generic_formula import (
    FormulaError,
    format_coordinate,
    format_formula_number,
    parse_formula,
    relation_axis_ticks,
    relation_curve_path,
    relation_intersections,
    vector_readings,
)
from app.services.explainer_generic_script import GENERIC_EXECUTABLE_SCRIPT
from tests.explainer_generic_samples import (
    BINARY_SEARCH_MODEL_RESPONSE,
    DNS_MODEL_RESPONSE,
    EXTENDED_MODEL_RESPONSES,
    PROCESS_MODES_MODEL_RESPONSE,
    RELATION_MODEL_RESPONSE,
    SUPPLY_DEMAND_MODEL_RESPONSE,
    TRACE_ARRAY_MODEL_RESPONSE,
    VECTOR_MODEL_RESPONSE,
)


def _scene_of(raw: str) -> dict:
    return json.loads(raw)["scene"]


def _expect(code: str, monkeypatch_scene, kind: str) -> None:
    with pytest.raises(GenericContractError) as caught:
        parse_generic_scene(kind, monkeypatch_scene)
    assert caught.value.code == code


def test_generic_selection_prompt_covers_the_three_visual_forms() -> None:
    for token in ("process", "trace", "relation", "tree", "协议", "算法", "函数", "层级"):
        assert token in GENERIC_CONTRACT_PROMPT
    assert "DNS" in GENERIC_CONTRACT_PROMPT
    assert "二分查找" in GENERIC_CONTRACT_PROMPT
    assert "派生数值" in GENERIC_CONTRACT_PROMPT


def _prompt_examples() -> list[dict]:
    decoder = json.JSONDecoder()
    examples: list[dict] = []
    index = 0
    while True:
        start = GENERIC_CONTRACT_PROMPT.find('{"kind":', index)
        if start == -1:
            return examples
        example, index = decoder.raw_decode(GENERIC_CONTRACT_PROMPT, start)
        examples.append(example)


def test_prompt_json_examples_are_valid_scenes() -> None:
    examples = _prompt_examples()
    assert {example["kind"] for example in examples} == {
        GENERIC_KIND_PROCESS,
        GENERIC_KIND_TRACE,
        GENERIC_KIND_RELATION,
        GENERIC_KIND_VECTOR,
        GENERIC_KIND_TREE,
    }
    for example in examples:
        parsed = parse_generic_scene(example["kind"], example)
        assert parsed["kind"] == example["kind"]
        assert parse_generic_scene(example["kind"], parsed) == parsed


def test_prompt_examples_cover_minimum_steps_and_relation_constraints() -> None:
    examples = {
        example["kind"]: example for example in _prompt_examples()
    }
    assert len(examples[GENERIC_KIND_PROCESS]["steps"]) >= 2
    assert len(examples[GENERIC_KIND_TRACE]["steps"]) >= 2
    relation = examples[GENERIC_KIND_RELATION]
    assert relation["plot"]["id"][0].islower()
    assert len(relation["plot"]["id"]) <= 8
    for series in relation["series"]:
        assert series["id"][0].islower()
        assert len(series["id"]) <= 8
        assert relation["plot"]["xVariable"] in series["expression"]
    for keypoint in relation["keypoints"]:
        assert keypoint["id"][0].islower()
        assert len(keypoint["id"]) <= 8
    for readout in relation["readouts"]:
        assert readout["id"][0].islower()
        assert len(readout["id"]) <= 8
    assert "外扩" in GENERIC_CONTRACT_PROMPT


def test_process_scene_accepts_five_entities_and_legacy_keeps_its_five_cap() -> None:
    scene = parse_generic_scene(GENERIC_KIND_PROCESS, _scene_of(DNS_MODEL_RESPONSE))
    assert scene["kind"] == GENERIC_KIND_PROCESS
    assert len(scene["entities"]) == 5
    assert len(scene["steps"]) == 8
    assert scene["states"][0]["after"] == 1
    legacy = {
        "participants": [
            {"id": entry["id"], "name": entry["name"]} for entry in scene["entities"]
        ],
        "messages": [
            {"from": step["from"], "to": step["to"], "label": step["label"]}
            for step in scene["steps"][:2]
        ],
        "states": [{"after": 1, "values": {"client": "等待应答"}}],
    }
    assert len(parse_mechanism_demo(legacy)["participants"]) == 5
    too_many = {
        **legacy,
        "participants": legacy["participants"] + [{"id": "relay", "name": "中继"}],
    }
    with pytest.raises(MechanismInvalid):
        parse_mechanism_demo(too_many)


def test_trace_scene_round_trips_through_the_contract() -> None:
    raw = _scene_of(BINARY_SEARCH_MODEL_RESPONSE)
    first = parse_generic_scene(GENERIC_KIND_TRACE, raw)
    second = parse_generic_scene(GENERIC_KIND_TRACE, first)
    assert first == second
    assert first["kind"] == GENERIC_KIND_TRACE
    assert len(first["elements"]) == 7
    assert first["steps"][0]["pointers"] == {"low": 0, "high": 6, "mid": 3}
    assert first["steps"][0]["interval"] == [0, 6]
    assert first["steps"][0]["highlight"] == [3]


def test_relation_scene_round_trips_through_the_contract() -> None:
    raw = _scene_of(RELATION_MODEL_RESPONSE)
    first = parse_generic_scene(GENERIC_KIND_RELATION, raw)
    second = parse_generic_scene(GENERIC_KIND_RELATION, first)
    assert first == second
    assert first["kind"] == GENERIC_KIND_RELATION
    assert first["plot"] == {
        "xVariable": "x",
        "expression": "a * sin(b * x) + x^2 / 8",
    }
    assert [entry["id"] for entry in first["readouts"]] == [
        "amp",
        "freq",
        "peak",
        "sum",
    ]


def test_unknown_kind_is_refused() -> None:
    _expect("kind", _scene_of(DNS_MODEL_RESPONSE), "chart")


def test_scene_with_a_mismatched_kind_field_is_refused() -> None:
    scene = copy.deepcopy(_scene_of(DNS_MODEL_RESPONSE))
    scene["kind"] = "trace"
    _expect("kind", scene, GENERIC_KIND_PROCESS)


@pytest.mark.parametrize(
    ("mutate", "code"),
    [
        (lambda scene: scene.update({"entities": scene["entities"][:1]}), "process:entities"),
        (
            lambda scene: scene["entities"].extend(
                [{"id": f"extra{i}", "name": "额外"} for i in range(4)]
            ),
            "process:entities",
        ),
        (lambda scene: scene["entities"].append({"id": "client", "name": "重复"}), "process:entities"),
        (lambda scene: scene["entities"][0].update({"name": "长" * 25}), "process:entities"),
        (lambda scene: scene["entities"][0].update({"unknown": "x"}), "process:entities"),
        (lambda scene: scene["steps"][0].update({"to": "ghost"}), "process:steps"),
        (lambda scene: scene.update({"steps": scene["steps"][:1]}), "process:steps"),
        (lambda scene: scene["steps"][0].update({"label": "长" * 61}), "process:steps"),
        (lambda scene: scene["steps"][0].update({"note": "长" * 161}), "process:steps"),
        (lambda scene: scene["states"][0].update({"after": 9}), "process:states"),
        (lambda scene: scene["states"][0].update({"after": 0}), "process:states"),
        (
            lambda scene: scene["states"][0].update({"values": {"ghost": "x"}}),
            "process:states",
        ),
        (
            lambda scene: scene["states"][0]["values"].update({"client": "长" * 21}),
            "process:states",
        ),
        (lambda scene: scene.update({"derived": [1, 2]}), "process:scene"),
        (lambda scene: scene.update({"states": [{"after": 1, "values": {}}]}), "process:states"),
    ],
)
def test_process_scene_rejects_out_of_contract_shapes(mutate, code: str) -> None:
    scene = copy.deepcopy(_scene_of(DNS_MODEL_RESPONSE))
    mutate(scene)
    _expect(code, scene, GENERIC_KIND_PROCESS)


@pytest.mark.parametrize(
    ("mutate", "code"),
    [
        (lambda scene: scene.update({"elements": [{"label": "1"}]}), "trace:elements"),
        (
            lambda scene: scene.update(
                {"elements": [{"label": str(i)} for i in range(25)]}
            ),
            "trace:elements",
        ),
        (lambda scene: scene["elements"][0].update({"value": "1"}), "trace:elements"),
        (
            lambda scene: scene["pointers"].append({"id": "low", "label": "重复"}),
            "trace:pointers",
        ),
        (
            lambda scene: scene["pointers"].extend(
                [{"id": f"p{i}", "label": "x"} for i in range(3)]
            ),
            "trace:pointers",
        ),
        (lambda scene: scene["steps"][0]["pointers"].update({"ghost": 1}), "trace:steps"),
        (lambda scene: scene["steps"][0]["pointers"].update({"mid": 7}), "trace:steps"),
        (lambda scene: scene["steps"][0]["pointers"].update({"mid": -1}), "trace:steps"),
        (lambda scene: scene["steps"][0].update({"interval": [5, 2]}), "trace:steps"),
        (lambda scene: scene["steps"][0].update({"interval": [0, 7]}), "trace:steps"),
        (lambda scene: scene["steps"][0].update({"highlight": [3, 3]}), "trace:steps"),
        (lambda scene: scene["steps"][0].update({"highlight": [9]}), "trace:steps"),
        (lambda scene: scene["steps"][0].update({"derived": "mid=3"}), "trace:steps"),
        (lambda scene: scene.update({"computed": {"answer": 11}}), "trace:scene"),
        (lambda scene: scene.update({"steps": scene["steps"][:1]}), "trace:steps"),
    ],
)
def test_trace_scene_rejects_out_of_contract_shapes(mutate, code: str) -> None:
    scene = copy.deepcopy(_scene_of(BINARY_SEARCH_MODEL_RESPONSE))
    mutate(scene)
    _expect(code, scene, GENERIC_KIND_TRACE)


@pytest.mark.parametrize(
    ("mutate", "code"),
    [
        (lambda scene: scene.update({"variables": []}), "relation:variables"),
        (
            lambda scene: scene["variables"].extend(
                [{"id": f"c{i}", "label": "p", "min": 0, "max": 1, "step": 0.1, "value": 0} for i in range(3)]
            ),
            "relation:variables",
        ),
        (lambda scene: scene["variables"][0].update({"id": "A"}), "relation:variables"),
        (lambda scene: scene["variables"][0].update({"min": 3, "max": -3}), "relation:variables"),
        (lambda scene: scene["variables"][0].update({"step": 0.001}), "relation:variables"),
        (lambda scene: scene["variables"][0].update({"step": 50}), "relation:variables"),
        (lambda scene: scene["variables"][0].update({"value": 99}), "relation:variables"),
        (lambda scene: scene["variables"][0].update({"value": 1, "derived": 1}), "relation:variables"),
        (lambda scene: scene["plot"].update({"xVariable": "a"}), "relation:plot"),
        (lambda scene: scene["plot"].update({"expression": "a * tan(x)"}), "relation:plot"),
        (lambda scene: scene["plot"].update({"expression": "a * y"}), "relation:plot"),
        (lambda scene: scene["plot"].update({"expression": "a"}), "relation:plot"),
        (lambda scene: scene["plot"].update({"expression": "a * x +"}), "relation:plot"),
        (lambda scene: scene["plot"].update({"expression": "a * x / 0"}), "relation:plot"),
        (lambda scene: scene["plot"].update({"tangent": "a"}), "relation:plot"),
        (lambda scene: scene["readouts"][0].update({"expression": "a * ghost"}), "relation:readouts"),
        (lambda scene: scene["readouts"][0].update({"value": 1.5}), "relation:readouts"),
        (lambda scene: scene["readouts"][0].update({"expression": "a / (b - 1.2)"}), "relation:readouts"),
        (
            lambda scene: scene["readouts"].extend(
                [
                    {"id": f"extra{i}", "label": "额外", "expression": "a"}
                    for i in range(2)
                ]
            ),
            "relation:readouts",
        ),
        (lambda scene: scene.update({"domain": {"xMin": 6, "xMax": -6, "yMin": -4, "yMax": 8}}), "relation:domain"),
        (lambda scene: scene.update({"domain": {"xMin": -6, "xMax": 6, "yMin": -4, "yMax": 5000}}), "relation:domain"),
        (lambda scene: scene.update({"curve": [1, 2, 3]}), "relation:scene"),
    ],
)
def test_relation_scene_rejects_out_of_contract_shapes(mutate, code: str) -> None:
    scene = copy.deepcopy(_scene_of(RELATION_MODEL_RESPONSE))
    mutate(scene)
    _expect(code, scene, GENERIC_KIND_RELATION)


def test_relation_scene_rejects_sqrt_domain_failure_across_samples() -> None:
    scene = copy.deepcopy(_scene_of(RELATION_MODEL_RESPONSE))
    scene["plot"]["expression"] = "sqrt(x)"
    _expect("relation:plot", scene, GENERIC_KIND_RELATION)


def test_relation_scene_requires_plot_expression_to_reference_x_variable() -> None:
    scene = copy.deepcopy(_scene_of(RELATION_MODEL_RESPONSE))
    scene["variables"] = [
        {"id": "a", "label": "振幅", "min": -3, "max": 3, "step": 0.1, "value": 1}
    ]
    scene["plot"]["expression"] = "a + 1"
    scene["readouts"] = []
    _expect("relation:plot", scene, GENERIC_KIND_RELATION)


def test_validate_generic_data_accepts_the_canonical_node() -> None:
    scene = parse_generic_scene(
        GENERIC_KIND_PROCESS, _scene_of(DNS_MODEL_RESPONSE)
    )
    data = {
        "runtime": GENERIC_RUNTIME_MARKER,
        "runtimeVersion": GENERIC_RUNTIME_VERSION,
        "kind": GENERIC_KIND_PROCESS,
        "title": "DNS 解析过程",
        "summary": "摘要",
        "snapshotTemplate": "## {title}\n\n- {label}",
        "scene": scene,
    }
    assert validate_generic_data(data)["kind"] == GENERIC_KIND_PROCESS


@pytest.mark.parametrize(
    "mutate",
    [
        lambda data: data.update({"runtime": "other"}),
        lambda data: data.update({"runtimeVersion": 2}),
        lambda data: data.update({"runtimeVersion": True}),
        lambda data: data.update({"kind": "chart"}),
        lambda data: data.update({"title": ""}),
        lambda data: data.update({"summary": ""}),
        lambda data: data.update({"snapshotTemplate": ""}),
        lambda data: data.update({"derived": {"answer": 1}}),
        lambda data: data.pop("scene"),
        lambda data: data["scene"].pop("steps"),
    ],
)
def test_validate_generic_data_rejects_tampered_nodes(mutate) -> None:
    scene = parse_generic_scene(
        GENERIC_KIND_PROCESS, _scene_of(DNS_MODEL_RESPONSE)
    )
    data = {
        "runtime": GENERIC_RUNTIME_MARKER,
        "runtimeVersion": GENERIC_RUNTIME_VERSION,
        "kind": GENERIC_KIND_PROCESS,
        "title": "DNS 解析过程",
        "summary": "摘要",
        "snapshotTemplate": "## {title}",
        "scene": scene,
    }
    mutate(data)
    with pytest.raises(GenericContractError):
        validate_generic_data(data)


def test_formula_grammar_precedence_and_functions() -> None:
    cases = [
        ("2 + 3 * 4", {}, 14.0),
        ("(2 + 3) * 4", {}, 20.0),
        ("-x^2", {"x": 3}, -9.0),
        ("(-x)^2", {"x": 3}, 9.0),
        ("2^3^2", {}, 512.0),
        ("2^-1", {}, 0.5),
        ("sin(0) + cos(0) + sqrt(9) + abs(-2)", {}, 6.0),
        ("a * x + b", {"a": 2, "b": 1, "x": 4}, 9.0),
    ]
    for expression, values, expected in cases:
        formula = parse_formula(expression, set(values))
        assert formula.evaluate(values) == pytest.approx(expected)


@pytest.mark.parametrize(
    "expression",
    [
        "",
        ".5",
        "1..2",
        "2**3",
        "x / 0",
        "sqrt(-1)",
        "unknown + 1",
        "tan(1)",
        "sin()",
        "sin(1, 2)",
        "1 +",
        "x" * 201,
        "(" * 30 + "1" + ")" * 30,
    ],
)
def test_formula_refuses_bad_syntax_and_unsafe_input(expression: str) -> None:
    with pytest.raises(FormulaError):
        parse_formula(expression, {"x"}).evaluate({"x": 2})


def test_formula_refuses_unknown_variable_names() -> None:
    with pytest.raises(FormulaError):
        parse_formula("x + y", {"x"})
    with pytest.raises(FormulaError):
        parse_formula("x + 1", {"x"}).evaluate({})


def test_generic_script_contains_no_dynamic_code_execution_or_network_tokens() -> None:
    script = GENERIC_EXECUTABLE_SCRIPT
    for token in (
        "eval(",
        "new Function",
        "fetch(",
        "XMLHttpRequest",
        "WebSocket",
        "document.cookie",
        "localStorage",
        "import(",
    ):
        assert token not in script
    assert "window.parent.postMessage" in script
    for message_type in (
        "zhifan:explainer-snapshot",
        "zhifan:explainer:snapshot",
        "zhifan:explainer:request-snapshot",
        "zhifan:explainer-height",
    ):
        assert message_type in script


def _formula_block() -> str:
    start = GENERIC_EXECUTABLE_SCRIPT.index("// --- generic formula")
    end = GENERIC_EXECUTABLE_SCRIPT.index("// --- end generic formula ---")
    return GENERIC_EXECUTABLE_SCRIPT[start:end]


def test_formula_block_exists_and_has_no_dynamic_execution() -> None:
    block = _formula_block()
    assert "genericFormulaEvaluate" in block
    assert "genericRelationPath" in block
    assert "eval(" not in block
    assert "new Function" not in block


def test_formula_js_twin_matches_the_python_owner() -> None:
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node is required to execute the frozen script's formula twin")
    block = _formula_block()
    cases = [
        {"expr": "x^2 + 2*x + 1", "values": {"x": 3}},
        {"expr": "-x^2", "values": {"x": 3}},
        {"expr": "(-x)^2", "values": {"x": 3}},
        {"expr": "2^3^2", "values": {}},
        {"expr": "2^-1", "values": {}},
        {"expr": "sqrt(abs(-9)) + cos(0)", "values": {}},
        {"expr": "a * sin(b * x) + x^2 / 8", "values": {"a": 1.5, "b": 1.2, "x": 2.5}},
        {"expr": "a / b", "values": {"a": 1, "b": 4}},
    ]
    program = (
        block
        + "\nvar cases = "
        + json.dumps(cases)
        + ";\nconsole.log(JSON.stringify(cases.map(function (item) {"
        + " return genericFormulaEvaluate(item.expr, item.values); })));\n"
    )
    result = subprocess.run(
        [node, "-e", program], capture_output=True, text=True, timeout=60
    )
    assert result.returncode == 0, result.stderr
    for case, js_value in zip(cases, json.loads(result.stdout)):
        formula = parse_formula(case["expr"], set(case["values"]))
        python_value = formula.evaluate(case["values"])
        assert js_value == pytest.approx(python_value, rel=1e-9, abs=1e-9)


def test_formula_error_parity_with_the_js_twin() -> None:
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node is required to execute the frozen script's formula twin")
    block = _formula_block()
    error_cases = [
        "x / 0",
        "sqrt(-1)",
        "unknown + 1",
        ".5",
        "1..2",
        "2**3",
        "sin()",
        "tan(1)",
        "(" * 30 + "x" + ")" * 30,
    ]
    program = (
        block
        + "\nvar cases = "
        + json.dumps(error_cases)
        + ";\nconsole.log(JSON.stringify(cases.map(function (text) {"
        + " return genericFormulaEvaluate(text, {x: 2}); })));\n"
    )
    result = subprocess.run(
        [node, "-e", program], capture_output=True, text=True, timeout=60
    )
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == [None] * len(error_cases)
    for expression in error_cases:
        with pytest.raises(FormulaError):
            parse_formula(expression, {"x"}).evaluate({"x": 2})


def test_formatting_and_path_parity_with_the_js_twin() -> None:
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node is required to execute the frozen script's formula twin")
    block = _formula_block()
    numbers = [0, -0.0, 1.234, -1.2, 3, 123.456, 0.005]
    coords = [0, -0.0, 36, 42.553, -1.25, 720]
    paths = [
        {
            "expression": "a * sin(b * x) + x^2 / 8",
            "xVariable": "x",
            "values": {"a": 1.5, "b": 1.2},
            "domain": {"xMin": -6, "xMax": 6, "yMin": -4, "yMax": 8},
        },
        {
            "expression": "a * x^2",
            "xVariable": "x",
            "values": {"a": -0.5},
            "domain": {"xMin": -3, "xMax": 3, "yMin": -10, "yMax": 10},
        },
        {
            "expression": "1 / x",
            "xVariable": "x",
            "values": {},
            "domain": {"xMin": -2, "xMax": 2, "yMin": -3, "yMax": 3},
        },
        {
            "expression": "x^2",
            "xVariable": "x",
            "values": {},
            "domain": {"xMin": -5, "xMax": 5, "yMin": -2, "yMax": 10},
        },
        {
            "expression": "sin(x)",
            "xVariable": "x",
            "values": {},
            "domain": {"xMin": -6, "xMax": 6, "yMin": -0.5, "yMax": 0.5},
        },
    ]
    program = (
        block
        + "\nvar numbers = "
        + json.dumps(numbers)
        + ";\nvar coords = "
        + json.dumps(coords)
        + ";\nvar paths = "
        + json.dumps(paths)
        + ";\nconsole.log(JSON.stringify({"
        + " numbers: numbers.map(genericFormatNumber),"
        + " coords: coords.map(genericCoord),"
        + " paths: paths.map(function (item) {"
        + " return genericRelationPath(item.expression, item.xVariable,"
        + " item.values, item.domain); })"
        + "}));\n"
    )
    result = subprocess.run(
        [node, "-e", program], capture_output=True, text=True, timeout=60
    )
    assert result.returncode == 0, result.stderr
    page = json.loads(result.stdout)
    assert page["numbers"] == [format_formula_number(value) for value in numbers]
    assert page["coords"] == [format_coordinate(value) for value in coords]
    assert page["paths"] == [
        relation_curve_path(
            item["expression"], item["xVariable"], item["values"], item["domain"]
        )
        for item in paths
    ]


def test_generation_prompt_carries_the_selection_contract() -> None:
    from app.services.explainer_generic_generation import (
        GENERIC_GENERATION_PROMPT,
    )

    assert GENERIC_CONTRACT_PROMPT in GENERIC_GENERATION_PROMPT
    for token in ("process", "trace", "relation", "scene", "title"):
        assert token in GENERIC_GENERATION_PROMPT
    assert "诚实边界" in GENERIC_GENERATION_PROMPT
    assert "严禁声称存在未声明的滑块、动画播放、多条曲线" in GENERIC_GENERATION_PROMPT
    assert "报文条数" not in GENERIC_GENERATION_PROMPT
    assert "SQL/事务或缓存状态迁移" in GENERIC_GENERATION_PROMPT


def test_generation_prompt_requires_fenced_code_inside_summary_markdown() -> None:
    from app.services.explainer_generic_generation import GENERIC_GENERATION_PROMPT

    assert "外层 JSON 不使用 Markdown 代码围栏" in GENERIC_GENERATION_PROMPT
    assert "summaryMarkdown 里的代码示例或算法代码必须写成" in GENERIC_GENERATION_PROMPT
    assert "```语言 围栏代码块并闭合围栏" in GENERIC_GENERATION_PROMPT
    assert "不得写成缩进段落或行内文本" in GENERIC_GENERATION_PROMPT


def test_relation_curve_clips_out_of_range_without_flat_top_line() -> None:
    path = relation_curve_path(
        "x^2", "x", {}, {"xMin": -8.0, "xMax": 8.0, "yMin": -8.0, "yMax": 8.0}
    )
    coords = [
        tuple(float(value) for value in token.split(","))
        for token in re.findall(r"-?\d+(?:\.\d+)?,-?\d+(?:\.\d+)?", path)
    ]
    assert coords
    assert all(48.0 <= py <= 312.0 for _px, py in coords)
    top_edge = [point for point in coords if abs(point[1] - 48.0) < 0.05]
    assert len(top_edge) <= 2
    assert len(coords) < 60
    path = relation_curve_path(
        "1 / x", "x", {}, {"xMin": -2.0, "xMax": 2.0, "yMin": -3.0, "yMax": 3.0}
    )
    coords = [
        tuple(float(value) for value in token.split(","))
        for token in re.findall(r"-?\d+(?:\.\d+)?,-?\d+(?:\.\d+)?", path)
    ]
    assert coords
    assert all(48.0 <= py <= 312.0 for _px, py in coords)


def test_relation_axis_ticks_share_the_param_demo_tick_rules() -> None:
    from app.services import explainer_param_demo as param_demo

    for low, high in ((-8.0, 8.0), (0.2, 3.0), (-6.5, 6.5), (0.0, 1.0), (2.0, 20.0)):
        expected = param_demo._ticks(
            low, high, param_demo._nice_step(high - low)
        )
        assert relation_axis_ticks(low, high) == expected


def test_relation_slider_bounds_align_to_step_grid_so_initial_value_never_drifts() -> None:
    scene = {
        "variables": [
            {
                "id": "p",
                "label": "相位",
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
            {"id": "phi", "label": "初相", "expression": "p", "unit": "rad"}
        ],
        "domain": {"xMin": -6, "xMax": 6, "yMin": -2, "yMax": 2},
    }
    parsed = parse_generic_scene("relation", scene)
    variable = parsed["variables"][0]
    assert variable["value"] == 0.0
    assert variable["min"] == -3.1
    assert variable["max"] == 3.1
    steps = (variable["value"] - variable["min"]) / variable["step"]
    assert abs(steps - round(steps)) < 1e-9
    assert parse_generic_scene("relation", parsed) == parsed
    assert parsed["plot"]["xLabel"] == "时间 t"
    assert parsed["plot"]["yLabel"] == "位移 y"
    assert variable["unit"] == "rad"
    assert parsed["readouts"][0]["unit"] == "rad"


def test_relation_slider_bounds_align_max_when_value_is_on_the_low_grid() -> None:
    scene = {
        "variables": [
            {"id": "p", "label": "相位", "min": 0, "max": 1, "step": 0.3, "value": 0.6}
        ],
        "plot": {
            "xVariable": "t",
            "expression": "sin(t + p)",
        },
        "readouts": [{"id": "phi", "label": "初相", "expression": "p"}],
        "domain": {"xMin": -6, "xMax": 6, "yMin": -2, "yMax": 2},
    }
    variable = parse_generic_scene("relation", scene)["variables"][0]
    assert variable["min"] == 0
    assert variable["max"] == 0.9
    steps = (variable["max"] - variable["value"]) / variable["step"]
    assert abs(steps - round(steps)) < 1e-9
    assert 0 <= variable["value"] <= variable["max"] <= 1


def test_relation_slider_bounds_expand_outward_when_no_aligned_grid_fits() -> None:
    """step > (high - low) / 2 leaves only one grid point inside [min, max]
    around value; expanding outward keeps the whole requested range and the
    value on the step grid instead of snapping the initial value."""
    scene = {
        "variables": [
            {"id": "p", "label": "相位", "min": 0, "max": 1, "step": 0.6, "value": 0.5}
        ],
        "plot": {
            "xVariable": "t",
            "expression": "sin(t + p)",
        },
        "readouts": [{"id": "phi", "label": "初相", "expression": "p"}],
        "domain": {"xMin": -6, "xMax": 6, "yMin": -2, "yMax": 2},
    }
    variable = parse_generic_scene("relation", scene)["variables"][0]
    assert variable["min"] == pytest.approx(-0.1)
    assert variable["max"] == pytest.approx(1.1)
    steps_from_min = (variable["value"] - variable["min"]) / variable["step"]
    steps_to_max = (variable["max"] - variable["value"]) / variable["step"]
    assert abs(steps_from_min - round(steps_from_min)) < 1e-9
    assert abs(steps_to_max - round(steps_to_max)) < 1e-9
    assert variable["min"] <= 0 and variable["max"] >= 1


def test_relation_optional_labels_and_units_are_validated() -> None:
    scene = copy.deepcopy(_scene_of(RELATION_MODEL_RESPONSE))
    scene["variables"][0].update({"unit": "m"})
    scene["plot"].update({"xLabel": "时间", "yLabel": "位移"})
    scene["readouts"][0].update({"unit": "s"})
    parsed = parse_generic_scene("relation", scene)
    assert parsed["variables"][0]["unit"] == "m"
    assert parsed["plot"]["xLabel"] == "时间"
    assert parsed["readouts"][0]["unit"] == "s"
    invalid = copy.deepcopy(_scene_of(RELATION_MODEL_RESPONSE))
    invalid["variables"][0].update({"unit": 1})
    _expect("relation:variables", invalid, GENERIC_KIND_RELATION)
    invalid = copy.deepcopy(_scene_of(RELATION_MODEL_RESPONSE))
    invalid["plot"].update({"xLabel": "x" * 17})
    _expect("relation:plot", invalid, GENERIC_KIND_RELATION)
    invalid = copy.deepcopy(_scene_of(RELATION_MODEL_RESPONSE))
    invalid["readouts"][0].update({"unit": "m" * 9})
    _expect("relation:readouts", invalid, GENERIC_KIND_RELATION)


def _extended_scene(raw: str) -> dict:
    return json.loads(raw)["scene"]


def test_extended_samples_parse_round_trip_and_keep_kind() -> None:
    expected_kinds = ["relation", "vector", "process", "trace"]
    for raw, kind in zip(EXTENDED_MODEL_RESPONSES, expected_kinds):
        scene = parse_generic_scene(kind, _extended_scene(raw))
        assert scene["kind"] == kind
        assert parse_generic_scene(kind, scene) == scene


def test_relation_series_and_keypoints_are_declared_and_bounded() -> None:
    scene = parse_generic_scene(
        GENERIC_KIND_RELATION, _extended_scene(SUPPLY_DEMAND_MODEL_RESPONSE)
    )
    assert scene["plot"]["id"] == "main"
    assert scene["plot"]["label"] == "需求"
    assert scene["series"] == [
        {"id": "supply", "label": "供给", "expression": "c + p"}
    ]
    assert scene["keypoints"] == [
        {"id": "eq", "label": "均衡点", "curves": ["main", "supply"]}
    ]
    bad = copy.deepcopy(_extended_scene(SUPPLY_DEMAND_MODEL_RESPONSE))
    bad["series"].append({"id": "supply", "label": "重复", "expression": "p"})
    _expect("relation:series", bad, GENERIC_KIND_RELATION)
    bad = copy.deepcopy(_extended_scene(SUPPLY_DEMAND_MODEL_RESPONSE))
    bad["series"][0]["expression"] = "2 + q"
    _expect("relation:series", bad, GENERIC_KIND_RELATION)
    bad = copy.deepcopy(_extended_scene(SUPPLY_DEMAND_MODEL_RESPONSE))
    bad["series"][0]["derived"] = 1
    _expect("relation:series", bad, GENERIC_KIND_RELATION)
    bad = copy.deepcopy(_extended_scene(SUPPLY_DEMAND_MODEL_RESPONSE))
    bad["keypoints"][0]["curves"] = ["main", "ghost"]
    _expect("relation:keypoints", bad, GENERIC_KIND_RELATION)
    bad = copy.deepcopy(_extended_scene(SUPPLY_DEMAND_MODEL_RESPONSE))
    bad["keypoints"][0]["curves"] = ["main", "main"]
    _expect("relation:keypoints", bad, GENERIC_KIND_RELATION)
    bad = copy.deepcopy(_extended_scene(SUPPLY_DEMAND_MODEL_RESPONSE))
    bad["keypoints"][0]["value"] = 6
    _expect("relation:keypoints", bad, GENERIC_KIND_RELATION)
    bad = copy.deepcopy(_extended_scene(SUPPLY_DEMAND_MODEL_RESPONSE))
    bad["series"].extend(
        [
            {"id": f"s{i}", "label": "额外", "expression": "p"}
            for i in range(3)
        ]
    )
    _expect("relation:series", bad, GENERIC_KIND_RELATION)


@pytest.mark.parametrize(
    ("mutate", "code"),
    [
        (lambda scene: scene.update({"extra": 1}), "vector:scene"),
        (lambda scene: scene.update({"variables": scene["variables"][:1]}), "vector:variables"),
        (lambda scene: scene["variables"].append({"id": "vz", "label": "z", "min": 0, "max": 1, "step": 0.5, "value": 0}), "vector:variables"),
        (lambda scene: scene["vector"].update({"xVariable": "vy"}), "vector:vector"),
        (lambda scene: scene["vector"].update({"yVariable": "ghost"}), "vector:vector"),
        (lambda scene: scene["vector"].update({"angleUnit": "turn"}), "vector:vector"),
        (lambda scene: scene["vector"].update({"magnitude": "x"}), "vector:vector"),
        (lambda scene: scene.update({"domain": {"xMin": 1, "xMax": 6, "yMin": -6, "yMax": 6}}), "vector:domain"),
        (lambda scene: scene.update({"domain": {"xMin": -6, "xMax": 6, "yMin": -6, "yMax": -1}}), "vector:domain"),
    ],
)
def test_vector_scene_rejects_out_of_contract_shapes(mutate, code: str) -> None:
    scene = copy.deepcopy(_extended_scene(VECTOR_MODEL_RESPONSE))
    mutate(scene)
    _expect(code, scene, GENERIC_KIND_VECTOR)


def test_vector_accepts_radian_angle_unit() -> None:
    scene = copy.deepcopy(_extended_scene(VECTOR_MODEL_RESPONSE))
    scene["vector"]["angleUnit"] = "rad"
    parsed = parse_generic_scene(GENERIC_KIND_VECTOR, scene)
    assert parsed["vector"]["angleUnit"] == "rad"


def test_process_modes_parse_and_keep_legacy_steps_compatibility() -> None:
    scene = parse_generic_scene(
        GENERIC_KIND_PROCESS, _extended_scene(PROCESS_MODES_MODEL_RESPONSE)
    )
    assert scene["kind"] == GENERIC_KIND_PROCESS
    assert [mode["label"] for mode in scene["modes"]] == [
        "INNER JOIN",
        "LEFT JOIN",
        "RIGHT JOIN",
    ]
    assert len(scene["modes"][0]["steps"]) == 2
    assert scene["modes"][0]["states"][0]["after"] == 2
    legacy = parse_generic_scene(GENERIC_KIND_PROCESS, _scene_of(DNS_MODEL_RESPONSE))
    assert "modes" not in legacy
    assert legacy["steps"]
    bad = copy.deepcopy(_extended_scene(PROCESS_MODES_MODEL_RESPONSE))
    bad["steps"] = bad["modes"][0]["steps"]
    _expect("process:scene", bad, GENERIC_KIND_PROCESS)
    bad = copy.deepcopy(_extended_scene(PROCESS_MODES_MODEL_RESPONSE))
    bad["modes"] = bad["modes"][:1]
    _expect("process:modes", bad, GENERIC_KIND_PROCESS)
    bad = copy.deepcopy(_extended_scene(PROCESS_MODES_MODEL_RESPONSE))
    bad["modes"][1]["label"] = bad["modes"][0]["label"]
    _expect("process:modes", bad, GENERIC_KIND_PROCESS)
    bad = copy.deepcopy(_extended_scene(PROCESS_MODES_MODEL_RESPONSE))
    bad["modes"][0]["steps"] = bad["modes"][0]["steps"][:1]
    _expect("process:steps", bad, GENERIC_KIND_PROCESS)
    bad = copy.deepcopy(_extended_scene(PROCESS_MODES_MODEL_RESPONSE))
    bad["modes"][1]["states"] = [{"after": 9, "values": {"left": "x"}}]
    _expect("process:states", bad, GENERIC_KIND_PROCESS)
    bad = copy.deepcopy(_extended_scene(PROCESS_MODES_MODEL_RESPONSE))
    bad["modes"][0]["extra"] = 1
    _expect("process:modes", bad, GENERIC_KIND_PROCESS)


def test_trace_array_and_swap_parse_and_resolve_step_states() -> None:
    scene = parse_generic_scene(
        GENERIC_KIND_TRACE, _extended_scene(TRACE_ARRAY_MODEL_RESPONSE)
    )
    assert scene["steps"][0]["array"] == ["4", "2", "7", "1"]
    assert scene["steps"][1]["swap"] == [0, 3]
    assert trace_step_arrays(scene) == [
        ["4", "2", "7", "1"],
        ["1", "2", "7", "4"],
        ["1", "2", "7", "4"],
        ["1", "2", "4", "7"],
    ]
    legacy = parse_generic_scene(GENERIC_KIND_TRACE, _scene_of(BINARY_SEARCH_MODEL_RESPONSE))
    assert trace_step_arrays(legacy) == [["1", "3", "5", "7", "9", "11", "13"]] * 3
    bad = copy.deepcopy(_extended_scene(TRACE_ARRAY_MODEL_RESPONSE))
    bad["steps"][1]["array"] = ["1", "2", "7", "4"]
    _expect("trace:steps", bad, GENERIC_KIND_TRACE)
    bad = copy.deepcopy(_extended_scene(TRACE_ARRAY_MODEL_RESPONSE))
    bad["steps"][0].pop("array")
    bad["steps"][1]["array"] = ["1", "2"]
    _expect("trace:steps", bad, GENERIC_KIND_TRACE)
    bad = copy.deepcopy(_extended_scene(TRACE_ARRAY_MODEL_RESPONSE))
    bad["steps"][1]["swap"] = [0, 0]
    _expect("trace:steps", bad, GENERIC_KIND_TRACE)
    bad = copy.deepcopy(_extended_scene(TRACE_ARRAY_MODEL_RESPONSE))
    bad["steps"][1]["swap"] = [0, 9]
    _expect("trace:steps", bad, GENERIC_KIND_TRACE)
    bad = copy.deepcopy(_extended_scene(TRACE_ARRAY_MODEL_RESPONSE))
    bad["steps"][0]["array"] = ["4", "2", "7", "超长" * 7]
    _expect("trace:steps", bad, GENERIC_KIND_TRACE)


def test_generic_selection_prompt_covers_extended_capabilities_and_honesty() -> None:
    for token in (
        "vector",
        "series",
        "keypoints",
        "modes",
        "swap",
        "array",
        "atan2",
        "没有时间动画",
    ):
        assert token in GENERIC_CONTRACT_PROMPT
    assert "仅支持单条曲线" not in GENERIC_CONTRACT_PROMPT
    assert "严禁声称存在未声明的滑块、动画播放、多条曲线" in GENERIC_CONTRACT_PROMPT


def test_relation_series_keypoint_plot_ids_and_readout_finite_are_enforced() -> None:
    scene = json.loads(SUPPLY_DEMAND_MODEL_RESPONSE)["scene"]
    bad = copy.deepcopy(scene)
    bad["plot"]["id"] = "Main"
    _expect("relation:plot", bad, GENERIC_KIND_RELATION)
    bad = copy.deepcopy(scene)
    bad["series"][0]["id"] = "too_long_id"
    _expect("relation:series", bad, GENERIC_KIND_RELATION)
    bad = copy.deepcopy(scene)
    bad["keypoints"][0]["id"] = "Eq"
    _expect("relation:keypoints", bad, GENERIC_KIND_RELATION)
    bad = copy.deepcopy(scene)
    bad["keypoints"][0]["id"] = "too_long_eq"
    _expect("relation:keypoints", bad, GENERIC_KIND_RELATION)
    bad = copy.deepcopy(scene)
    bad["readouts"][0]["expression"] = "a / (a - a)"
    _expect("relation:readouts", bad, GENERIC_KIND_RELATION)
    bad = copy.deepcopy(scene)
    bad["plot"]["expression"] = "a + 1"
    _expect("relation:plot", bad, GENERIC_KIND_RELATION)


def test_relation_intersections_are_computed_not_declared() -> None:
    domain = {"xMin": 0.0, "xMax": 14.0, "yMin": 0.0, "yMax": 14.0}
    points = relation_intersections("a - p", "2 + p", "p", {"a": 10.0}, domain)
    assert len(points) == 1
    assert points[0][0] == pytest.approx(4.0)
    assert points[0][1] == pytest.approx(6.0)
    assert relation_intersections("2 + p", "5 + p", "p", {}, domain) == []
    quadratic_domain = {"xMin": -3.0, "xMax": 3.0, "yMin": -2.0, "yMax": 10.0}
    roots = relation_intersections("x^2", "1", "x", {}, quadratic_domain)
    assert [round(x, 6) for x, _y in roots] == [-1.0, 1.0]
    assert relation_intersections("sin(x)", "cos(x)", "x", {}, {
        "xMin": -6.0, "xMax": 6.0, "yMin": -2.0, "yMax": 2.0,
    })


def test_vector_readings_use_atan2_and_angle_units() -> None:
    magnitude, angle = vector_readings(3.0, 4.0, "deg")
    assert magnitude == pytest.approx(5.0)
    assert angle == pytest.approx(53.13010235415599)
    magnitude, angle = vector_readings(0.0, -2.0, "rad")
    assert magnitude == pytest.approx(2.0)
    assert angle == pytest.approx(-1.5707963267948966)


def test_vector_and_intersection_parity_with_the_js_twin() -> None:
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node is required to execute the frozen script's formula twin")
    block = _formula_block()
    vector_cases = [
        {"x": 3, "y": 4, "unit": "deg"},
        {"x": -3, "y": -4, "unit": "deg"},
        {"x": 0, "y": -2, "unit": "rad"},
    ]
    intersection_cases = [
        {
            "a": "a - p",
            "b": "2 + p",
            "xVariable": "p",
            "values": {"a": 10},
            "domain": {"xMin": 0, "xMax": 14, "yMin": 0, "yMax": 14},
        },
        {
            "a": "x^2",
            "b": "1",
            "xVariable": "x",
            "values": {},
            "domain": {"xMin": -3, "xMax": 3, "yMin": -2, "yMax": 10},
        },
        {
            "a": "2 + p",
            "b": "5 + p",
            "xVariable": "p",
            "values": {},
            "domain": {"xMin": 0, "xMax": 14, "yMin": 0, "yMax": 14},
        },
    ]
    program = (
        block
        + "\nvar vectorCases = "
        + json.dumps(vector_cases)
        + ";\nvar intersectionCases = "
        + json.dumps(intersection_cases)
        + ";\nconsole.log(JSON.stringify({"
        + " vectors: vectorCases.map(function (item) {"
        + " var readings = genericVectorReadings(item.x, item.y, item.unit);"
        + " return [genericFormatNumber(readings[0]), genericFormatNumber(readings[1])]; }),"
        + " intersections: intersectionCases.map(function (item) {"
        + " return genericRelationIntersections(item.a, item.b, item.xVariable,"
        + " item.values, item.domain).map(function (point) {"
        + " return [genericFormatNumber(point[0]), genericFormatNumber(point[1])]; }); })"
        + "}));\n"
    )
    result = subprocess.run(
        [node, "-e", program], capture_output=True, text=True, timeout=60
    )
    assert result.returncode == 0, result.stderr
    page = json.loads(result.stdout)
    expected_vectors = []
    for item in vector_cases:
        magnitude, angle = vector_readings(item["x"], item["y"], item["unit"])
        expected_vectors.append(
            [format_formula_number(magnitude), format_formula_number(angle)]
        )
    assert page["vectors"] == expected_vectors
    expected_intersections = []
    for item in intersection_cases:
        points = relation_intersections(
            item["a"], item["b"], item["xVariable"], item["values"], item["domain"]
        )
        expected_intersections.append(
            [
                [format_formula_number(x), format_formula_number(y)]
                for x, y in points
            ]
        )
    assert page["intersections"] == expected_intersections
