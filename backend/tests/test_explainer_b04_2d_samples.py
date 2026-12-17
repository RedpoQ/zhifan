"""B04 2D small-sample verification for the restricted explainer templates (#911)."""
from __future__ import annotations

import copy
import json
import re
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import artifacts as artifacts_api
from app.services import (
    artifact_service,
    interactive_explainer_service as explainer,
    model_access,
)
from app.services.explainer_demo_contract import DEMO_CAPABILITY_VERSION
from app.services.explainer_generic_templates import (
    build_generic_document,
    render_generic_html,
)
from app.storage import database, init_database
from tests.explainer_b04_2d_samples import B04_SAMPLE_BY_ID, B04_SAMPLES
from tests.test_explainer_generic_render import _run_runtime

DOC_ID = "doc-b04"
UNIT_ID = "doc-b04-rev1-lu-0001"


def _seed_unit(path: Path) -> None:
    init_database(path)
    with database.connection(path) as conn:
        conn.execute(
            "INSERT INTO documents (id, title, file_name, file_path, page_count,"
            " status, created_at, updated_at, current_content_revision_id)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (DOC_ID, "二维图解资料", "二维图解资料.md", "/tmp/二维图解资料.md", 3, "ready", "t", "t", "rev1"),
        )
        conn.execute(
            "INSERT INTO learning_units (id, document_id, title, summary,"
            " key_points_json, difficulties_json, source_refs_json,"
            " content_revision_id, status, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                UNIT_ID,
                DOC_ID,
                "二维图解样例",
                "二维图解样例摘要。",
                "[]",
                "[]",
                "[]",
                "rev1",
                "active",
                "t",
                "t",
            ),
        )


class FakeModel:
    def __init__(self, responses: list[str]) -> None:
        self.responses = list(responses)

    def answer_with_context(self, **_kwargs: Any) -> str:
        return self.responses.pop(0) if len(self.responses) > 1 else self.responses[0]


def _stub_model(monkeypatch: pytest.MonkeyPatch, responses: list[str]) -> None:
    model = FakeModel(responses)
    monkeypatch.setattr(model_access, "require_client", lambda **_kwargs: (model, "fake"))
    monkeypatch.setattr(
        model_access,
        "resolve",
        lambda: model_access.ModelAccess(ready=True, client=model, provenance="fake"),
    )


def _sample_payload(sample_id: str) -> str:
    sample = B04_SAMPLE_BY_ID[sample_id]
    return json.dumps(
        {
            "title": sample["title"],
            "summaryMarkdown": sample["summary_markdown"],
            "scene": sample["scene"],
        },
        ensure_ascii=False,
    )


def _html(sample_id: str) -> str:
    sample = B04_SAMPLE_BY_ID[sample_id]
    document = build_generic_document(
        title=sample["title"],
        summary=sample["summary_markdown"],
        summary_markdown=sample["summary_markdown"],
        scene=sample["scene"],
    )
    return document["html"]


def _snapshot_summaries(page: dict) -> list[str]:
    return [
        entry["message"].get("summary", "")
        for entry in page["messages"]
        if isinstance(entry.get("message"), dict)
        and entry["message"].get("type") == "zhifan:explainer:snapshot"
    ]


def _path_coords(path: str) -> list[tuple[float, float]]:
    return [
        tuple(float(value) for value in token.split(","))
        for token in re.findall(r"-?\d+(?:\.\d+)?,-?\d+(?:\.\d+)?", path)
    ]


@pytest.mark.parametrize("sample", B04_SAMPLES, ids=[sample["id"] for sample in B04_SAMPLES])
def test_b04_2d_sample_contract_renders_and_is_deterministic(sample: dict) -> None:
    payload = build_generic_document(
        title=sample["title"],
        summary_markdown=sample["summary_markdown"],
        summary=sample["summary_markdown"],
        scene=sample["scene"],
    )
    explainer.validate_explainer_document(payload)
    explainer.validate_interactive_html(payload["html"])
    assert payload["html"] == render_generic_html(
        title=sample["title"],
        summary=sample["summary_markdown"],
        scene=sample["scene"],
    )
    html = payload["html"]
    for token in sample["html_contains"]:
        assert token in html, (sample["id"], token)
    for token in sample["html_excludes"]:
        assert token not in html, (sample["id"], token)
    assert payload.get("demoShape") is None


@pytest.mark.parametrize("sample", B04_SAMPLES, ids=[sample["id"] for sample in B04_SAMPLES])
def test_b04_2d_sample_generates_through_existing_service(
    sample: dict, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = tmp_path / "data" / "index" / "zhifan.sqlite3"
    _seed_unit(db_path)
    _stub_model(monkeypatch, [_sample_payload(sample["id"])])
    result = explainer.get_or_generate_unit_explanation(
        learning_unit_id=UNIT_ID, db_path=db_path
    )
    assert result["status"] == "generated"
    assert result["complexity"] == "interactive"
    assert result["demoShape"] == sample["shape"]
    assert result["demoFallbackReason"] is None
    document = result["artifact"]["document"]
    assert document["demoShape"] == sample["shape"]
    assert document["demoShapeVersion"] == DEMO_CAPABILITY_VERSION
    explainer.validate_interactive_html(document["html"])
    for token in sample["html_contains"]:
        assert token in document["html"], (sample["id"], token)


def test_b04_relation_quadratic_clips_and_resets() -> None:
    html = _html("relation_quadratic_clip")
    path_match = re.search(r'id="relation-curve" d="([^"]+)"', html)
    assert path_match is not None
    initial_path = path_match.group(1)
    coords = _path_coords(initial_path)
    assert coords
    assert all(48.0 <= point[1] <= 312.0 for point in coords)
    top_edge = [point for point in coords if abs(point[1] - 48.0) < 0.05]
    assert len(top_edge) <= 2
    assert initial_path.count("L ") < 60
    page = _run_runtime(
        html,
        capture=["readout-coef", "var-value-a", "relation-curve"],
        capture_after=["readout-coef", "var-value-a", "relation-curve"],
        interactions=[{"id": "var-a", "value": "3", "event": "input"}],
    )
    assert page["before"]["readout-coef"]["text"] == "1 m"
    assert page["before"]["var-value-a"]["text"] == "1 m"
    assert page["after"]["readout-coef"]["text"] == "3 m"
    assert page["after"]["var-value-a"]["text"] == "3 m"
    assert page["after"]["relation-curve"]["attributes"]["d"] != initial_path
    reset = _run_runtime(
        html,
        capture=["readout-coef", "relation-curve"],
        capture_after=["readout-coef", "relation-curve"],
        interactions=[
            {"id": "var-a", "value": "3", "event": "input"},
            {"id": "reset-vars", "event": "click"},
        ],
    )
    assert reset["after"]["readout-coef"]["text"] == "1 m"
    assert reset["after"]["relation-curve"]["attributes"]["d"] == initial_path


def test_b04_relation_phase_slider_never_drifts() -> None:
    html = _html("relation_phase_slider")
    page = _run_runtime(
        html,
        capture=["readout-phase", "var-value-p", "relation-curve"],
        capture_after=["readout-phase", "var-value-p", "relation-curve"],
        interactions=[{"id": "var-p", "value": "1.5", "event": "input"}],
    )
    assert page["before"]["readout-phase"]["text"] == "0 rad"
    assert page["before"]["var-value-p"]["text"] == "0 rad"
    assert page["after"]["readout-phase"]["text"] == "1.5 rad"
    assert page["after"]["var-value-p"]["text"] == "1.5 rad"
    assert page["before"]["relation-curve"]["attributes"]["d"] != page["after"]["relation-curve"]["attributes"]["d"]
    reset = _run_runtime(
        html,
        capture=["readout-phase", "var-value-p"],
        capture_after=["readout-phase", "var-value-p"],
        interactions=[
            {"id": "var-p", "value": "1.5", "event": "input"},
            {"id": "reset-vars", "event": "click"},
        ],
    )
    assert reset["after"]["readout-phase"]["text"] == "0 rad"
    assert reset["after"]["var-value-p"]["text"] == "0 rad"


def test_b04_relation_supply_demand_recomputes_curves_and_keypoint() -> None:
    html = _html("relation_supply_demand")
    page = _run_runtime(
        html,
        capture=[
            "relation-curve",
            "relation-curve-supply",
            "relation-keypoint-value-eq",
            "relation-keypoint-eq-0",
            "relation-keypoint-dot-eq-0",
            "readout-demand0",
        ],
        capture_after=[
            "relation-curve",
            "relation-curve-supply",
            "relation-keypoint-value-eq",
            "relation-keypoint-eq-0",
            "relation-keypoint-dot-eq-0",
            "readout-demand0",
        ],
        interactions=[{"id": "var-a", "value": "12", "event": "input"}],
    )
    assert page["before"]["relation-keypoint-value-eq"]["text"] == "x = 4, y = 6"
    assert page["before"]["relation-keypoint-eq-0"]["attributes"]["visibility"] == "visible"
    assert page["before"]["readout-demand0"]["text"] == "10"
    assert page["after"]["relation-keypoint-value-eq"]["text"] == "x = 5, y = 7"
    assert page["after"]["readout-demand0"]["text"] == "12"
    assert (
        page["before"]["relation-curve"]["attributes"]["d"]
        != page["after"]["relation-curve"]["attributes"]["d"]
    )
    assert (
        page["before"]["relation-curve-supply"]["attributes"]["d"]
        == page["after"]["relation-curve-supply"]["attributes"]["d"]
    )
    assert (
        page["before"]["relation-keypoint-dot-eq-0"]["attributes"]["points"]
        != page["after"]["relation-keypoint-dot-eq-0"]["attributes"]["points"]
    )
    shifted = _run_runtime(
        html,
        capture=["relation-curve", "relation-curve-supply", "relation-keypoint-value-eq"],
        capture_after=["relation-curve", "relation-curve-supply", "relation-keypoint-value-eq"],
        interactions=[{"id": "var-c", "value": "4", "event": "input"}],
    )
    assert shifted["after"]["relation-keypoint-value-eq"]["text"] == "x = 3, y = 7"
    assert (
        shifted["before"]["relation-curve"]["attributes"]["d"]
        == shifted["after"]["relation-curve"]["attributes"]["d"]
    )
    assert (
        shifted["before"]["relation-curve-supply"]["attributes"]["d"]
        != shifted["after"]["relation-curve-supply"]["attributes"]["d"]
    )


def test_b04_relation_two_keypoints_cover_multiple_intersections() -> None:
    html = _html("relation_two_keypoints")
    page = _run_runtime(
        html,
        capture=[
            "relation-keypoint-value-eq1",
            "relation-keypoint-value-eq2",
            "relation-keypoint-eq1-0",
            "relation-keypoint-eq1-1",
            "relation-keypoint-eq1-2",
            "relation-keypoint-eq2-0",
            "relation-keypoint-dot-eq1-0",
            "relation-keypoint-dot-eq2-0",
            "relation-curve",
            "relation-curve-s1",
            "relation-curve-s2",
        ],
        capture_after=[
            "relation-keypoint-value-eq1",
            "relation-keypoint-value-eq2",
            "relation-keypoint-eq1-0",
            "relation-keypoint-eq1-1",
            "relation-keypoint-eq1-2",
            "relation-keypoint-eq2-0",
            "relation-keypoint-dot-eq1-0",
            "relation-keypoint-dot-eq2-0",
            "relation-curve",
            "relation-curve-s1",
            "relation-curve-s2",
        ],
        interactions=[{"id": "var-a", "value": "2", "event": "input"}],
    )
    assert page["before"]["relation-keypoint-value-eq1"]["text"] == "x = -1, y = 1；x = 1, y = 1"
    assert page["before"]["relation-keypoint-value-eq2"]["text"] == "x = 0.5, y = 1"
    assert page["before"]["relation-keypoint-eq1-0"]["attributes"]["visibility"] == "visible"
    assert page["before"]["relation-keypoint-eq1-1"]["attributes"]["visibility"] == "visible"
    assert page["before"]["relation-keypoint-eq1-2"]["attributes"]["visibility"] == "hidden"
    assert page["before"]["relation-keypoint-eq2-0"]["attributes"]["visibility"] == "visible"
    assert page["after"]["relation-keypoint-value-eq1"]["text"] == "x = -1.41, y = 2；x = 1.41, y = 2"
    assert page["after"]["relation-keypoint-value-eq2"]["text"] == "x = 1, y = 2"
    assert (
        page["before"]["relation-keypoint-dot-eq1-0"]["attributes"]["points"]
        != page["after"]["relation-keypoint-dot-eq1-0"]["attributes"]["points"]
    )
    assert (
        page["before"]["relation-keypoint-dot-eq2-0"]["attributes"]["points"]
        != page["after"]["relation-keypoint-dot-eq2-0"]["attributes"]["points"]
    )
    assert (
        page["before"]["relation-curve"]["attributes"]["d"]
        == page["after"]["relation-curve"]["attributes"]["d"]
    )
    assert (
        page["before"]["relation-curve-s1"]["attributes"]["d"]
        != page["after"]["relation-curve-s1"]["attributes"]["d"]
    )
    assert (
        page["before"]["relation-curve-s2"]["attributes"]["d"]
        == page["after"]["relation-curve-s2"]["attributes"]["d"]
    )


def test_b04_vector_deg_negative_arrow_and_reset() -> None:
    html = _html("vector_deg_negative")
    page = _run_runtime(
        html,
        capture=[
            "vector-magnitude",
            "vector-angle",
            "var-value-vx",
            "vector-arrow-line",
            "vector-comp-x",
            "vector-arrow-head",
        ],
        capture_after=[
            "vector-magnitude",
            "vector-angle",
            "var-value-vx",
            "vector-arrow-line",
            "vector-comp-x",
            "vector-arrow-head",
        ],
        interactions=[{"id": "var-vx", "value": "0", "event": "input"}],
    )
    assert page["before"]["vector-magnitude"]["text"] == "5"
    assert page["before"]["vector-angle"]["text"] == "-126.87°"
    assert page["before"]["var-value-vx"]["text"] == "-3"
    assert page["after"]["vector-magnitude"]["text"] == "4"
    assert page["after"]["vector-angle"]["text"] == "-90°"
    assert page["after"]["var-value-vx"]["text"] == "0"
    assert (
        page["before"]["vector-arrow-line"]["attributes"]["x2"]
        != page["after"]["vector-arrow-line"]["attributes"]["x2"]
    )
    assert (
        page["before"]["vector-comp-x"]["attributes"]["x2"]
        != page["after"]["vector-comp-x"]["attributes"]["x2"]
    )
    assert (
        page["before"]["vector-arrow-head"]["attributes"]["points"]
        != page["after"]["vector-arrow-head"]["attributes"]["points"]
    )
    reset = _run_runtime(
        html,
        capture=["vector-magnitude", "vector-angle", "var-value-vx"],
        capture_after=["vector-magnitude", "vector-angle", "var-value-vx"],
        interactions=[
            {"id": "var-vx", "value": "0", "event": "input"},
            {"id": "reset-vars", "event": "click"},
        ],
    )
    assert reset["after"]["vector-magnitude"]["text"] == "5"
    assert reset["after"]["vector-angle"]["text"] == "-126.87°"
    assert reset["after"]["var-value-vx"]["text"] == "-3"


def test_b04_vector_rad_zero_collapses_arrow() -> None:
    html = _html("vector_rad_zero")
    page = _run_runtime(
        html,
        capture=["vector-magnitude", "vector-angle", "vector-arrow-line"],
        capture_after=["vector-magnitude", "vector-angle", "vector-arrow-line"],
        interactions=[
            {"id": "var-vx", "value": "0", "event": "input"},
            {"id": "var-vy", "value": "0", "event": "input"},
        ],
    )
    assert page["before"]["vector-magnitude"]["text"] == "2"
    assert page["before"]["vector-angle"]["text"] == "-1.57 rad"
    assert page["after"]["vector-magnitude"]["text"] == "0"
    assert page["after"]["vector-angle"]["text"] == "0 rad"
    arrow = page["after"]["vector-arrow-line"]["attributes"]
    assert arrow["x1"] == arrow["x2"]
    assert arrow["y1"] == arrow["y2"]
    reset = _run_runtime(
        html,
        capture=["vector-magnitude", "vector-angle"],
        capture_after=["vector-magnitude", "vector-angle"],
        interactions=[
            {"id": "var-vy", "value": "0", "event": "input"},
            {"id": "reset-vars", "event": "click"},
        ],
    )
    assert reset["after"]["vector-magnitude"]["text"] == "2"
    assert reset["after"]["vector-angle"]["text"] == "-1.57 rad"


def test_b04_process_legacy_steps_states_and_reset() -> None:
    html = _html("process_legacy_cache")
    page = _run_runtime(
        html,
        capture=[
            "panel-title",
            "panel-text",
            "step-label",
            "msg-1",
            "msg-2",
            "msg-3",
            "state-app",
            "state-cache",
            "state-db",
        ],
        capture_after=[
            "panel-title",
            "panel-text",
            "step-label",
            "msg-1",
            "msg-2",
            "msg-3",
            "state-app",
            "state-cache",
            "state-db",
        ],
        interactions=[{"id": "step", "value": "2", "event": "input"}],
    )
    assert page["before"]["panel-title"]["text"] == "起点"
    assert page["before"]["step-label"]["text"] == "0 / 3"
    assert page["before"]["msg-1"]["attributes"]["visibility"] == "hidden"
    assert page["before"]["state-cache"]["text"] == "—"
    assert page["after"]["panel-title"]["text"] == "返回旧值"
    assert page["after"]["panel-text"]["text"] == "命中，TTL 未过期"
    assert page["after"]["step-label"]["text"] == "2 / 3"
    assert page["after"]["msg-1"]["attributes"]["visibility"] == "visible"
    assert page["after"]["msg-2"]["attributes"]["visibility"] == "visible"
    assert page["after"]["msg-3"]["attributes"]["visibility"] == "hidden"
    assert page["after"]["state-app"]["text"] == "拿到旧值"
    assert page["after"]["state-cache"]["text"] == "返回命中"
    assert page["after"]["state-db"]["text"] == "—"
    final = _run_runtime(
        html,
        capture=["step-label", "msg-3", "state-db"],
        capture_after=["step-label", "msg-3", "state-db"],
        interactions=[{"id": "step", "value": "3", "event": "input"}],
    )
    assert final["after"]["step-label"]["text"] == "3 / 3"
    assert final["after"]["msg-3"]["attributes"]["visibility"] == "visible"
    assert final["after"]["state-db"]["text"] == "写入新值"
    reset = _run_runtime(
        html,
        capture=["step-label", "panel-title", "state-app", "state-cache", "state-db"],
        capture_after=["step-label", "panel-title", "state-app", "state-cache", "state-db"],
        interactions=[
            {"id": "step", "value": "3", "event": "input"},
            {"id": "step-reset", "event": "click"},
        ],
    )
    assert reset["after"]["step-label"]["text"] == "0 / 3"
    assert reset["after"]["panel-title"]["text"] == "起点"
    assert reset["after"]["state-app"]["text"] == "—"
    assert reset["after"]["state-cache"]["text"] == "—"
    assert reset["after"]["state-db"]["text"] == "—"


def test_b04_process_modes_support_different_step_counts_and_reset() -> None:
    html = _html("process_modes_join")
    switched = _run_runtime(
        html,
        capture=["step", "step-label", "panel-title", "mode-0", "mode-1", "mode-0-msg-1", "mode-1-msg-1", "state-left"],
        capture_after=["step", "step-label", "panel-title", "mode-0", "mode-1", "mode-0-msg-1", "mode-1-msg-1", "state-left"],
        interactions=[
            {"id": "mode-1", "event": "click"},
            {"id": "step-next", "event": "click"},
        ],
    )
    assert switched["before"]["step-label"]["text"] == "0 / 2"
    assert switched["before"]["panel-title"]["text"] == "INNER JOIN · 起点"
    assert switched["before"]["step-label"]["text"] == "0 / 2"
    assert switched["after"]["step"]["attributes"]["max"] == "4"
    assert switched["after"]["mode-0"]["attributes"]["aria-pressed"] == "false"
    assert switched["after"]["mode-1"]["attributes"]["aria-pressed"] == "true"
    assert switched["after"]["panel-title"]["text"] == "LEFT JOIN · 扫描左表"
    assert switched["after"]["step-label"]["text"] == "1 / 4"
    assert switched["after"]["mode-0-msg-1"]["attributes"]["visibility"] == "hidden"
    assert switched["after"]["mode-1-msg-1"]["attributes"]["visibility"] == "visible"
    assert switched["after"]["state-left"]["text"] == "保留 3 行"
    deep = _run_runtime(
        html,
        capture=["panel-title", "step-label", "mode-1-msg-4", "state-out"],
        capture_after=["panel-title", "step-label", "mode-1-msg-4", "state-out"],
        interactions=[
            {"id": "mode-1", "event": "click"},
            {"id": "step", "value": "4", "event": "input"},
        ],
    )
    assert deep["after"]["panel-title"]["text"] == "LEFT JOIN · 合并结果"
    assert deep["after"]["step-label"]["text"] == "4 / 4"
    assert deep["after"]["mode-1-msg-4"]["attributes"]["visibility"] == "visible"
    assert deep["after"]["state-out"]["text"] == "3 行"
    reset = _run_runtime(
        html,
        capture=["step", "step-label", "panel-title", "mode-1", "mode-2", "mode-1-msg-4", "state-out"],
        capture_after=["step", "step-label", "panel-title", "mode-1", "mode-2", "mode-1-msg-4", "state-out"],
        interactions=[
            {"id": "mode-1", "event": "click"},
            {"id": "step", "value": "4", "event": "input"},
            {"id": "mode-2", "event": "click"},
        ],
    )
    assert reset["after"]["step"]["attributes"]["max"] == "2"
    assert reset["after"]["step-label"]["text"] == "0 / 2"
    assert reset["after"]["panel-title"]["text"] == "RIGHT JOIN · 起点"
    assert reset["after"]["mode-1"]["attributes"]["aria-pressed"] == "false"
    assert reset["after"]["mode-2"]["attributes"]["aria-pressed"] == "true"
    assert reset["after"]["mode-1-msg-4"]["attributes"]["visibility"] == "hidden"
    assert reset["after"]["state-out"]["text"] == "—"


def test_b04_trace_legacy_pointers_interval_and_highlight() -> None:
    html = _html("trace_binary_search_legacy")
    page = _run_runtime(
        html,
        capture=[
            "panel-title",
            "step-label",
            "trace-pointer-mid",
            "trace-cell-2",
            "trace-cell-3",
            "trace-interval",
            "trace-badge-mid",
        ],
        capture_after=[
            "panel-title",
            "step-label",
            "trace-pointer-mid",
            "trace-cell-2",
            "trace-cell-3",
            "trace-interval",
            "trace-badge-mid",
        ],
        interactions=[{"id": "step", "value": "2", "event": "input"}],
    )
    assert page["before"]["panel-title"]["text"] == "取中点"
    assert page["before"]["step-label"]["text"] == "1 / 2"
    assert page["before"]["trace-cell-2"]["attributes"]["fill"] == "#1d4ed8"
    assert page["before"]["trace-cell-3"]["attributes"]["fill"] == "#eff6ff"
    assert page["before"]["trace-badge-mid"]["text"] == "mid = 2（5）"
    assert page["after"]["panel-title"]["text"] == "锁定右半"
    assert page["after"]["step-label"]["text"] == "2 / 2"
    assert page["after"]["trace-cell-2"]["attributes"]["fill"] == "#eff6ff"
    assert page["after"]["trace-cell-3"]["attributes"]["fill"] == "#1d4ed8"
    assert page["after"]["trace-badge-mid"]["text"] == "mid = 3（7）"
    assert (
        page["before"]["trace-pointer-mid"]["attributes"]["transform"]
        != page["after"]["trace-pointer-mid"]["attributes"]["transform"]
    )
    assert (
        page["before"]["trace-interval"]["attributes"]["x"]
        != page["after"]["trace-interval"]["attributes"]["x"]
    )
    summaries = _snapshot_summaries(page)
    assert summaries
    assert all("数组" not in summary for summary in summaries)


def test_b04_trace_swap_only_updates_array_and_badges() -> None:
    html = _html("trace_swap_only")
    initial = _run_runtime(
        html,
        capture=["trace-value-0", "trace-value-1", "trace-value-2", "trace-value-3", "trace-badge-i", "trace-badge-j"],
        capture_after=[],
        interactions=[],
    )
    assert [initial["before"][f"trace-value-{index}"]["text"] for index in range(4)] == [
        "4",
        "2",
        "7",
        "1",
    ]
    assert initial["before"]["trace-badge-i"]["text"] == "i = 0（4）"
    assert initial["before"]["trace-badge-j"]["text"] == "j = 3（1）"
    swapped = _run_runtime(
        html,
        capture=["trace-value-0", "trace-value-1", "trace-value-2", "trace-value-3", "trace-badge-i", "trace-badge-j"],
        capture_after=["trace-value-0", "trace-value-1", "trace-value-2", "trace-value-3", "trace-badge-i", "trace-badge-j"],
        interactions=[{"id": "step", "value": "2", "event": "input"}],
    )
    assert [swapped["after"][f"trace-value-{index}"]["text"] for index in range(4)] == [
        "1",
        "2",
        "7",
        "4",
    ]
    assert swapped["after"]["trace-badge-i"]["text"] == "i = 0（1）"
    assert swapped["after"]["trace-badge-j"]["text"] == "j = 3（4）"
    assert any("数组 [1, 2, 7, 4]" in summary for summary in _snapshot_summaries(swapped))
    second = _run_runtime(
        html,
        capture=["trace-value-0", "trace-value-1", "trace-value-2", "trace-value-3", "trace-badge-i", "trace-badge-j"],
        capture_after=["trace-value-0", "trace-value-1", "trace-value-2", "trace-value-3", "trace-badge-i", "trace-badge-j"],
        interactions=[{"id": "step", "value": "3", "event": "input"}],
    )
    assert [second["after"][f"trace-value-{index}"]["text"] for index in range(4)] == [
        "1",
        "7",
        "2",
        "4",
    ]
    assert second["after"]["trace-badge-i"]["text"] == "i = 1（7）"
    assert second["after"]["trace-badge-j"]["text"] == "j = 2（2）"
    assert any("数组 [1, 7, 2, 4]" in summary for summary in _snapshot_summaries(second))


def test_b04_trace_array_first_paint_and_rewrites() -> None:
    html = _html("trace_array_first")
    initial = _run_runtime(
        html,
        capture=["trace-value-0", "trace-value-1", "trace-value-2", "trace-badge-p"],
        capture_after=[],
        interactions=[],
    )
    assert [initial["before"][f"trace-value-{index}"]["text"] for index in range(3)] == [
        "9",
        "8",
        "7",
    ]
    assert initial["before"]["trace-badge-p"]["text"] == "p = 0（9）"
    swapped = _run_runtime(
        html,
        capture=["trace-value-0", "trace-value-1", "trace-value-2", "trace-badge-p"],
        capture_after=["trace-value-0", "trace-value-1", "trace-value-2", "trace-badge-p"],
        interactions=[{"id": "step", "value": "2", "event": "input"}],
    )
    assert [swapped["after"][f"trace-value-{index}"]["text"] for index in range(3)] == [
        "9",
        "7",
        "8",
    ]
    assert swapped["after"]["trace-badge-p"]["text"] == "p = 1（7）"
    rewritten = _run_runtime(
        html,
        capture=["trace-value-0", "trace-value-1", "trace-value-2", "trace-badge-p"],
        capture_after=["trace-value-0", "trace-value-1", "trace-value-2", "trace-badge-p"],
        interactions=[{"id": "step", "value": "3", "event": "input"}],
    )
    assert [rewritten["after"][f"trace-value-{index}"]["text"] for index in range(3)] == [
        "5",
        "5",
        "6",
    ]
    assert rewritten["after"]["trace-badge-p"]["text"] == "p = 2（6）"
    assert any("数组 [5, 5, 6]" in summary for summary in _snapshot_summaries(rewritten))


@pytest.mark.parametrize(
    ("sample_id", "mutate", "reason"),
    [
        (
            "relation_supply_demand",
            lambda scene: scene["series"][0].update({"expression": "ghost + p"}),
            "scene:relation:series",
        ),
        (
            "vector_deg_negative",
            lambda scene: scene.update({"domain": {"xMin": 1, "xMax": 6, "yMin": -6, "yMax": 6}}),
            "scene:vector:domain",
        ),
        (
            "process_modes_join",
            lambda scene: scene.update({"modes": scene["modes"][:1]}),
            "scene:process:modes",
        ),
        (
            "trace_swap_only",
            lambda scene: scene["steps"][1].update({"array": ["4", "2", "7", "1"]}),
            "scene:trace:steps",
        ),
    ],
    ids=["relation-series", "vector-domain", "process-modes", "trace-array-and-swap"],
)
def test_b04_invalid_2d_scene_degrades_with_reason(
    sample_id: str,
    mutate,
    reason: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sample = B04_SAMPLE_BY_ID[sample_id]
    scene = copy.deepcopy(sample["scene"])
    mutate(scene)
    response = json.dumps(
        {
            "title": sample["title"],
            "summaryMarkdown": sample["summary_markdown"],
            "complexity": "interactive",
            "steps": [
                {"label": "第一步", "text": "按步骤阅读。", "page": None},
                {"label": "第二步", "text": "继续阅读。", "page": None},
            ],
            "scene": scene,
        },
        ensure_ascii=False,
    )
    db_path = tmp_path / "data" / "index" / "zhifan.sqlite3"
    _seed_unit(db_path)
    _stub_model(monkeypatch, [response])
    result = explainer.get_or_generate_unit_explanation(
        learning_unit_id=UNIT_ID, db_path=db_path
    )
    assert result["status"] == "generated"
    assert result["demoShape"] == "steps"
    assert result["demoFallbackReason"] == reason
    document = result["artifact"]["document"]
    assert document["demoShape"] == "steps"
    assert document["demoFallbackReason"] == reason
    explainer.validate_explainer_document(document)
    stored = explainer.get_unit_explanation(learning_unit_id=UNIT_ID, db_path=db_path)
    assert stored["status"] == "cache_hit"
    assert stored["demoShape"] == "steps"
    assert stored["demoFallbackReason"] == reason
    assert stored["artifact"]["document"]["demoFallbackReason"] == reason


def test_b04_generic_explainer_edit_restore_keeps_history(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = tmp_path / "data" / "index" / "zhifan.sqlite3"
    _seed_unit(db_path)
    _stub_model(monkeypatch, [_sample_payload("relation_supply_demand")])
    generated = explainer.get_or_generate_unit_explanation(
        learning_unit_id=UNIT_ID, db_path=db_path
    )
    artifact_id = generated["artifact"]["artifactId"]
    first = generated["artifact"]
    assert first["revision"] == 1
    first_document = first["document"]
    first_html = first_document["html"]

    second_summary = "## 供需均衡（第 2 版）\n\n拖动需求强度与供给成本，观察均衡点移动。"
    sample = B04_SAMPLE_BY_ID["relation_supply_demand"]
    rendered = build_generic_document(
        title="供需均衡（第 2 版）",
        summary=second_summary,
        summary_markdown=second_summary,
        scene=sample["scene"],
    )
    second_document = {
        **first_document,
        "title": "供需均衡（第 2 版）",
        "summaryMarkdown": second_summary,
        "html": rendered["html"],
    }

    monkeypatch.setattr(artifact_service, "default_db_path", lambda: db_path)
    app = FastAPI()
    app.include_router(artifacts_api.router, prefix="/api")
    client = TestClient(app)

    edited = client.post(
        f"/api/artifacts/{artifact_id}/revisions",
        json={
            "expectedRevision": 1,
            "title": "供需均衡（第 2 版）",
            "document": second_document,
            "raw": second_summary,
        },
    )
    assert edited.status_code == 200, edited.text
    second = edited.json()
    assert second["revision"] == 2
    assert second["title"] == "供需均衡（第 2 版）"
    assert second["document"]["summaryMarkdown"] == second_summary
    assert second["document"]["html"] != first_html
    assert second["document"]["demoShape"] == "relation"

    old = client.get(f"/api/artifacts/{artifact_id}", params={"revision": 1})
    assert old.status_code == 200
    assert old.json()["revision"] == 1
    assert old.json()["title"] == first["title"]
    assert old.json()["document"]["summaryMarkdown"] == sample["summary_markdown"]
    assert old.json()["document"]["html"] == first_html
    revisions = client.get(f"/api/artifacts/{artifact_id}/revisions")
    assert revisions.status_code == 200
    assert revisions.json()["currentRevision"] == 2
    assert [row["revision"] for row in revisions.json()["revisions"]] == [1, 2]

    restored = client.post(
        f"/api/artifacts/{artifact_id}/revisions/1/restore",
        json={"expectedRevision": 2},
    )
    assert restored.status_code == 200, restored.text
    third = restored.json()
    assert third["revision"] == 3
    assert third["title"] == first["title"]
    assert third["document"] == first_document
    revisions = client.get(f"/api/artifacts/{artifact_id}/revisions").json()
    assert revisions["currentRevision"] == 3
    assert [row["revision"] for row in revisions["revisions"]] == [1, 2, 3]
    for revision, expected_document in (
        (1, first_document),
        (2, second_document),
        (3, first_document),
    ):
        body = client.get(f"/api/artifacts/{artifact_id}", params={"revision": revision})
        assert body.status_code == 200
        assert body.json()["revision"] == revision
        assert body.json()["document"] == expected_document

    stale = client.post(
        f"/api/artifacts/{artifact_id}/revisions",
        json={"expectedRevision": 2, "document": second_document},
    )
    assert stale.status_code == 409
    assert stale.json()["detail"]["code"] == "REVISION_CONFLICT"

    tampered = copy.deepcopy(first_document)
    tampered["html"] = tampered["html"].replace("</body>", "<img src=x></body>")
    invalid = client.post(
        f"/api/artifacts/{artifact_id}/revisions",
        json={"expectedRevision": 3, "document": tampered},
    )
    assert invalid.status_code == 422
    assert invalid.json()["detail"]["code"] == "INVALID_OBSERVATION"
    revisions = client.get(f"/api/artifacts/{artifact_id}/revisions").json()
    assert revisions["currentRevision"] == 3
    assert [row["revision"] for row in revisions["revisions"]] == [1, 2, 3]
