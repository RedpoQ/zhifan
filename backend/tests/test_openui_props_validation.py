"""Backend OpenUI props schema validation at edit and submission boundaries."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import artifacts as artifacts_api
from app.services import artifact_service
from app.services.agent.openui_catalog import (
    OPENUI_CATALOG_V2_SPEC,
    OPENUI_MAX_COMPONENTS,
    validate_openui_component_props,
)
from app.services.artifact_revision_validation import (
    submission_component_issue,
    validate_revision_document,
)
from app.storage import init_database


def _valid_props(component: str) -> dict[str, object]:
    samples: dict[str, dict[str, object]] = {
        "markdown": {"text": "正文"},
        "steps": {"title": "要点", "steps": ["第一步", "第二步"]},
        "comparison": {
            "leftLabel": "左",
            "rightLabel": "右",
            "rows": [{"label": "行一", "left": "甲", "right": "乙"}],
        },
        "slider": {
            "label": "参数",
            "min": 0,
            "max": 10,
            "step": 1,
            "value": 5,
            "unit": "%",
            "examples": [{"label": "中点", "value": 5}],
        },
        "hint": {"summary": "提示", "body": "详细提示"},
        "shortAnswer": {"prompt": "说明理由", "maxLength": 200},
        "choice": {"prompt": "选一个", "options": ["甲", "乙"]},
        "result": {"status": "correct", "title": "结果", "detail": "对"},
        "diagram": {
            "title": "结构",
            "layout": "flow",
            "nodes": [
                {"id": "a", "label": "甲"},
                {"id": "b", "label": "乙", "group": "组"},
            ],
            "edges": [{"from": "a", "to": "b", "label": "指向"}],
        },
        "codeTrace": {
            "title": "轨迹",
            "language": "python",
            "code": "x = 1\ny = 2\nprint(x + y)",
            "steps": [
                {"line": 1, "note": "赋值"},
                {"line": 3, "note": "输出"},
            ],
        },
        "plot": {
            "title": "曲线",
            "xLabel": "x",
            "yLabel": "y",
            "xMin": 0,
            "xMax": 10,
            "yMin": -5,
            "yMax": 5,
            "seriesLabel": "主序列",
            "points": [{"x": 0, "y": 0}, {"x": 10, "y": 5}],
        },
    }
    return samples[component]


def _document_with(component_id: str, component: str, props: object) -> list[dict]:
    return [{"id": component_id, "component": component, "props": props}]


def test_every_catalog_component_passes_with_valid_props() -> None:
    assert list(OPENUI_CATALOG_V2_SPEC) == [
        "markdown",
        "steps",
        "comparison",
        "slider",
        "hint",
        "shortAnswer",
        "choice",
        "result",
        "diagram",
        "codeTrace",
        "plot",
    ]
    for component in OPENUI_CATALOG_V2_SPEC:
        validate_openui_component_props(
            component, _valid_props(component), component_id="ok"
        )


def test_legacy_valid_envelopes_and_flattened_props_stay_accepted() -> None:
    blocks = [
        {"id": "m1", "component": "markdown", "props": {"text": "正文"}},
        {"id": "s1", "component": "steps", "props": {"steps": ["一", "二"]}},
        {"id": "q1", "component": "shortAnswer", "props": {"prompt": "问题"}},
    ]
    validate_revision_document("openui", blocks)
    validate_revision_document("openui", {"components": blocks})
    validate_revision_document("openui", {"root": {"components": blocks}})
    validate_revision_document(
        "openui",
        [
            {"id": "m1", "component": "markdown", "text": "扁平旧结构"},
            {"id": "q1", "component": "shortAnswer", "props": {"prompt": "问题"}},
        ],
    )


@pytest.mark.parametrize(
    ("component", "props", "fragment"),
    [
        (
            "markdown",
            {"text": "正文", "extra": "未知"},
            "不认识属性「extra」",
        ),
        ("markdown", {}, "缺少必填属性「text」"),
        ("markdown", {"text": 42}, "必须是文本"),
        ("markdown", {"text": "x" * 4001}, "超过长度上限 4000"),
        ("markdown", {"text": "   "}, "不能为空"),
        ("steps", {"steps": []}, "条目数量必须在 1 与 12 之间"),
        ("steps", {"steps": ["一"] * 13}, "条目数量必须在 1 与 12 之间"),
        ("steps", {"steps": ["x" * 801]}, "单项超过长度上限 800"),
        ("comparison", {"leftLabel": "左", "rightLabel": "右", "rows": []}, "行数量"),
        (
            "comparison",
            {
                "leftLabel": "左",
                "rightLabel": "右",
                "rows": [{"left": "甲", "right": "乙", "label": "x" * 301}],
            },
            "单元格超过长度上限 300",
        ),
        (
            "slider",
            {"label": "参数", "min": 0, "max": 10, "step": 0},
            "必须在 0.001 与 1000000 之间",
        ),
        (
            "slider",
            {"label": "参数", "min": 10, "max": 0, "step": 1},
            "max 必须大于 min",
        ),
        (
            "slider",
            {"label": "参数", "min": 0, "max": 10, "step": 1, "value": 11},
            "value 必须在 min 与 max 之间",
        ),
        (
            "slider",
            {
                "label": "参数",
                "min": 0,
                "max": 10,
                "step": 1,
                "examples": [{"label": "越界", "value": 12}],
            },
            "示例 value 必须在 min 与 max 之间",
        ),
        (
            "slider",
            {"label": "参数", "min": 0, "max": 10, "step": 1, "examples": [{"label": "x" * 61, "value": 1}]},
            "示例 label 过长",
        ),
        (
            "slider",
            {"label": "参数", "min": True, "max": 10, "step": 1},
            "必须是有限数字",
        ),
        ("shortAnswer", {"prompt": "问", "maxLength": 0}, "必须在 1 与 4000 之间"),
        ("shortAnswer", {"prompt": "问", "maxLength": 1.5}, "必须是整数"),
        ("choice", {"prompt": "选", "options": ["甲"]}, "条目数量必须在 2 与 8 之间"),
        ("choice", {"prompt": "选", "options": ["甲", "甲"]}, "选项不能重复"),
        ("result", {"status": "done", "title": "结果"}, "必须是 correct / partial / wrong / unknown 之一"),
        ("result", {"status": "correct"}, "缺少必填属性「title」"),
        (
            "diagram",
            {"nodes": [{"id": "a", "label": "甲"}]},
            "记录数量必须在 2 与 12 之间",
        ),
        (
            "diagram",
            {"nodes": [{"id": "a", "label": "甲"}, {"id": "a", "label": "乙"}]},
            "节点 id 不能重复",
        ),
        (
            "diagram",
            {
                "nodes": [{"id": "a", "label": "甲"}, {"id": "b", "label": "乙"}],
                "edges": [{"from": "a", "to": "missing"}],
            },
            "引用了不存在的节点：missing",
        ),
        (
            "diagram",
            {
                "nodes": [{"id": "a", "label": "甲"}, {"id": "b", "label": "乙"}],
                "layout": "radial",
            },
            "必须是 flow / tree 之一",
        ),
        (
            "codeTrace",
            {"code": "x = 1\ny = 2", "steps": [{"line": 3, "note": "越界"}]},
            "不能超过代码的 2 行",
        ),
        (
            "plot",
            {
                "xMin": 0,
                "xMax": 10,
                "yMin": 0,
                "yMax": 10,
                "points": [{"x": 1, "y": 1}],
            }
            | {"xMax": 0},
            "xMax 必须大于 xMin",
        ),
        (
            "plot",
            {
                "xMin": 0,
                "xMax": 10,
                "yMin": 0,
                "yMax": 10,
                "points": [{"x": 11, "y": 1}],
            },
            "第 1 条记录的 x 必须在 0 与 10 之间",
        ),
        (
            "plot",
            {
                "xMin": 0,
                "xMax": 10,
                "yMin": 0,
                "yMax": 10,
                "points": [{"x": 1, "y": 1}, {"x": 2}],
            },
            "需要「y」",
        ),
    ],
)
def test_invalid_props_are_rejected_with_readable_field_diagnostics(
    component: str, props: object, fragment: str
) -> None:
    with pytest.raises(ValueError) as excinfo:
        validate_openui_component_props(component, props, component_id="c1")
    message = str(excinfo.value)
    assert "c1" in message
    assert component in message
    assert fragment in message


def test_slider_binding_must_reference_a_slider_in_the_same_card() -> None:
    document = [
        {"id": "s1", "component": "slider", "props": _valid_props("slider")},
        {
            "id": "p1",
            "component": "plot",
            "props": _valid_props("plot") | {"bindSliderId": "s1"},
        },
        {
            "id": "t1",
            "component": "codeTrace",
            "props": _valid_props("codeTrace") | {"bindSliderId": "ghost"},
        },
    ]
    with pytest.raises(ValueError) as excinfo:
        validate_revision_document("openui", document)
    assert "t1" in str(excinfo.value)
    assert "bindSliderId" in str(excinfo.value)
    assert "ghost" in str(excinfo.value)

    non_slider_target = [
        {"id": "m1", "component": "markdown", "props": {"text": "正文"}},
        {
            "id": "p1",
            "component": "plot",
            "props": _valid_props("plot") | {"bindSliderId": "m1"},
        },
    ]
    with pytest.raises(ValueError) as excinfo:
        validate_revision_document("openui", non_slider_target)
    assert "不是同一张卡片里的 slider" in str(excinfo.value)


def test_component_count_over_limit_is_rejected() -> None:
    document = [
        {"id": f"m{index}", "component": "markdown", "props": {"text": "正文"}}
        for index in range(OPENUI_MAX_COMPONENTS + 1)
    ]
    with pytest.raises(ValueError) as excinfo:
        validate_revision_document("openui", document)
    assert f"超过上限 {OPENUI_MAX_COMPONENTS}" in str(excinfo.value)


def test_submission_boundary_rejects_invalid_props_and_invalid_slider_binding() -> None:
    invalid_choice = [
        {
            "id": "q1",
            "component": "choice",
            "props": {"prompt": "选一个", "options": ["甲", "乙"], "title": "未知"},
        }
    ]
    issue = submission_component_issue(
        kind="openui",
        document=invalid_choice,
        component_id="q1",
        answer_kind="choice",
    )
    assert issue is not None
    assert "不认识属性「title」" in issue

    invalid_binding = [
        {"id": "q1", "component": "shortAnswer", "props": {"prompt": "为什么"}},
        {
            "id": "p1",
            "component": "plot",
            "props": _valid_props("plot") | {"bindSliderId": "ghost"},
        },
    ]
    issue = submission_component_issue(
        kind="openui",
        document=invalid_binding,
        component_id="q1",
        answer_kind="short-answer",
    )
    assert issue is not None
    assert "bindSliderId" in issue

    valid = [
        {"id": "q1", "component": "shortAnswer", "props": {"prompt": "为什么"}},
    ]
    assert (
        submission_component_issue(
            kind="openui",
            document=valid,
            component_id="q1",
            answer_kind="short-answer",
        )
        is None
    )


@pytest.fixture()
def api(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_path = tmp_path / "data" / "index" / "zhifan.sqlite3"
    init_database(db_path)
    monkeypatch.setattr(artifact_service, "default_db_path", lambda: db_path)
    app = FastAPI()
    app.include_router(artifacts_api.router, prefix="/api")
    return TestClient(app), db_path


def _create(db_path: Path, document: list[dict]) -> str:
    return artifact_service.create_artifact(
        kind="openui",
        title="属性校验卡",
        document=document,
        raw="[]",
        sources=[],
        catalog_version=2,
        schema_version=1,
        db_path=db_path,
    )["artifactId"]


def test_edit_revision_rejects_invalid_props_without_writing(api) -> None:
    client, db_path = api
    artifact_id = _create(db_path, _document_with("q1", "choice", _valid_props("choice")))
    response = client.post(
        f"/api/artifacts/{artifact_id}/revisions",
        json={
            "expectedRevision": 1,
            "document": _document_with(
                "q1", "choice", {"prompt": "选一个", "options": ["甲", "乙"], "title": "旧属性"}
            ),
        },
    )
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "INVALID_OBSERVATION"
    assert "title" in response.json()["detail"]["message"]
    assert client.get(f"/api/artifacts/{artifact_id}").json()["revision"] == 1


def test_restore_and_read_keep_legacy_documents_readable(api) -> None:
    client, db_path = api
    legacy_document = [
        {
            "id": "q1",
            "component": "choice",
            "props": {"prompt": "旧卡", "options": [], "legacyExtra": 1},
        }
    ]
    artifact_id = _create(db_path, legacy_document)
    read = client.get(f"/api/artifacts/{artifact_id}")
    assert read.status_code == 200
    assert read.json()["document"] == legacy_document

    restored = client.post(
        f"/api/artifacts/{artifact_id}/revisions/1/restore",
        json={"expectedRevision": 1},
    )
    assert restored.status_code == 422
    assert restored.json()["detail"]["code"] == "INVALID_OBSERVATION"
    assert "legacyExtra" in restored.json()["detail"]["message"]


def test_submission_rejects_invalid_stored_props_without_writing(api) -> None:
    client, db_path = api
    invalid_artifact = _create(
        db_path,
        _document_with("q1", "shortAnswer", {"prompt": 42}),
    )
    refused = client.post(
        f"/api/artifacts/{invalid_artifact}/submissions",
        json={
            "revision": 1,
            "componentId": "q1",
            "answer": {"kind": "short-answer", "text": "我的回答"},
        },
    )
    assert refused.status_code == 422
    assert refused.json()["detail"]["code"] == "INVALID_OBSERVATION"
    assert "prompt" in refused.json()["detail"]["message"]

    valid_artifact = _create(
        db_path,
        _document_with("q1", "shortAnswer", {"prompt": "为什么"}),
    )
    accepted = client.post(
        f"/api/artifacts/{valid_artifact}/submissions",
        json={
            "revision": 1,
            "componentId": "q1",
            "answer": {"kind": "short-answer", "text": "我的回答"},
        },
    )
    assert accepted.status_code == 200, accepted.text
