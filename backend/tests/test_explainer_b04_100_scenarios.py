"""B04 first-batch 100-scenario catalog, fixtures, degrade and review tests (#933)."""
from __future__ import annotations

import copy
import json
from collections import Counter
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
from tests.explainer_b04_2d_samples import B04_SAMPLE_BY_ID
from tests.explainer_b04_100_fixtures import (
    B04_100_FIXTURE_BY_ID,
    B04_100_FIXTURES,
)
from tests.explainer_b04_100_scenarios import (
    DEGRADE_REASON_DETAILS,
    SCENARIO_BY_ID,
    SCENARIO_CATEGORY_COUNTS,
    SCENARIO_SHAPES,
    SCENARIOS,
)
from tests.test_explainer_generic_render import _run_runtime

REPO_ROOT = Path(__file__).resolve().parents[2]
REPORT_PATH = (
    REPO_ROOT / "docs" / "reports" / "B04_100_SCENARIOS_BATCH1_2026-12-18.md"
)
ALL_FIXTURES = {**B04_SAMPLE_BY_ID, **B04_100_FIXTURE_BY_ID}
DOC_ID = "doc-b04-100"
UNIT_ID = "doc-b04-100-rev1-lu-0001"
DISTRIBUTION_HEADING = "## 1. 固定 100 场景分布与覆盖数"
DISTRIBUTION_HEADER = [
    "类别",
    "目标数",
    "已有确定性 fixture 覆盖",
    "仅声明 shape（无 fixture）",
    "含降级/限制原因",
    "其中 `steps` 降级",
]
DECLARED_ONLY_HEADING = (
    "### 3.2 仅声明 shape/受限模板子形态、未补固定 fixture 且未验证实际可表达（29 条）"
)
DECLARED_ONLY_CLAIM_LINES = (
    "以下 29 条仅在 `explainer_b04_100_scenarios.py` 中声明了目标 shape（受限模板子形态），"
    "没有固定 fixture，也没有 scene 合同校验，因此**未验证其实际可表达**；"
    "测试只校验 shape 属于已登记形态，不校验场景合同。",
)
FLIPPED_CLAIMS = (
    "已验证实际可表达",
    "已验证可表达",
    "已补固定 fixture",
    "已补齐固定 fixture",
    "已补 scene 合同",
    "已补齐 scene 合同",
)
BOUNDARY_SENTENCES = (
    "真实模型盲评与 95% 对标目标为 `NOT RUN`，本轮不宣称达成 100 场景盲评或 95%",
    "真实模型盲评、真实桌面/WebView2 验收、3D、#04 单摆连续动画/拖拽均为 `NOT RUN`；"
    "95% 对标目标没有实测比例，不宣称达成。",
)
FORBIDDEN_95_CLAIMS = (
    "95% 已达成",
    "95%已达成",
    "已达到 95%",
    "已达到95%",
    "达成率 95%",
    "达成率95%",
)


def _parse_distribution_rows(text: str) -> dict[str, list[int]]:
    lines = text.splitlines()
    assert DISTRIBUTION_HEADING in lines
    start = lines.index(DISTRIBUTION_HEADING)
    table_lines: list[str] = []
    for line in lines[start + 1 :]:
        stripped = line.strip()
        if stripped.startswith("|"):
            table_lines.append(stripped)
        elif table_lines:
            break
    assert table_lines
    cells = [
        [cell.strip() for cell in line.strip("|").split("|")]
        for line in table_lines
    ]
    assert cells[0] == DISTRIBUTION_HEADER
    separator = cells[1]
    assert len(separator) == len(DISTRIBUTION_HEADER)
    assert all(cell and set(cell) <= {"-", ":"} for cell in separator)
    rows: dict[str, list[int]] = {}
    for row in cells[2:]:
        assert len(row) == len(DISTRIBUTION_HEADER), row
        assert row[0] not in rows, row[0]
        rows[row[0]] = [int(value) for value in row[1:]]
    return rows


def _section_lines(text: str, heading: str) -> list[str]:
    lines = text.splitlines()
    assert heading in lines, heading
    start = lines.index(heading) + 1
    body: list[str] = []
    for line in lines[start:]:
        if line.startswith("#"):
            break
        if line.strip():
            body.append(line)
    assert body, heading
    return body


def _expected_distribution() -> dict[str, list[int]]:
    rows: dict[str, list[int]] = {}
    for category in SCENARIO_CATEGORY_COUNTS:
        entries = [s for s in SCENARIOS if s["category"] == category]
        rows[category] = [
            len(entries),
            sum(1 for s in entries if s["fixture"] is not None),
            sum(
                1
                for s in entries
                if s["fixture"] is None and s["degrade_reason"] is None
            ),
            sum(1 for s in entries if s["degrade_reason"] is not None),
            sum(
                1
                for s in entries
                if s["shape"] == "steps"
                and s["degrade_reason"] is not None
            ),
        ]
    rows["合计"] = [
        sum(row[column] for row in rows.values()) for column in range(5)
    ]
    return rows


def _fixture_document(fixture: dict) -> dict:
    return build_generic_document(
        title=fixture["title"],
        summary=fixture["summary_markdown"],
        summary_markdown=fixture["summary_markdown"],
        scene=fixture["scene"],
    )


def _fixture_html(fixture: dict) -> str:
    return render_generic_html(
        title=fixture["title"],
        summary=fixture["summary_markdown"],
        scene=fixture["scene"],
    )


def _fixture_payload(fixture: dict) -> str:
    return json.dumps(
        {
            "title": fixture["title"],
            "summaryMarkdown": fixture["summary_markdown"],
            "scene": fixture["scene"],
        },
        ensure_ascii=False,
    )


def _seed_unit(path: Path) -> None:
    init_database(path)
    with database.connection(path) as conn:
        conn.execute(
            "INSERT INTO documents (id, title, file_name, file_path, page_count,"
            " status, created_at, updated_at, current_content_revision_id)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                DOC_ID,
                "百题图解资料",
                "百题图解资料.md",
                "/tmp/百题图解资料.md",
                3,
                "ready",
                "t",
                "t",
                "rev1",
            ),
        )
        conn.execute(
            "INSERT INTO learning_units (id, document_id, title, summary,"
            " key_points_json, difficulties_json, source_refs_json,"
            " content_revision_id, status, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                UNIT_ID,
                DOC_ID,
                "百题图解样例",
                "百题图解样例摘要。",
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
        return (
            self.responses.pop(0)
            if len(self.responses) > 1
            else self.responses[0]
        )


def _stub_model(monkeypatch: pytest.MonkeyPatch, responses: list[str]) -> None:
    model = FakeModel(responses)
    monkeypatch.setattr(
        model_access, "require_client", lambda **_kwargs: (model, "fake")
    )
    monkeypatch.setattr(
        model_access,
        "resolve",
        lambda: model_access.ModelAccess(
            ready=True, client=model, provenance="fake"
        ),
    )


def _snapshot_summaries(page: dict) -> list[str]:
    return [
        entry["message"].get("summary", "")
        for entry in page["messages"]
        if isinstance(entry.get("message"), dict)
        and entry["message"].get("type") == "zhifan:explainer:snapshot"
    ]


def _revision_client(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> TestClient:
    monkeypatch.setattr(artifact_service, "default_db_path", lambda: db_path)
    app = FastAPI()
    app.include_router(artifacts_api.router, prefix="/api")
    return TestClient(app)


def test_catalog_is_fixed_100_with_benchmark_distribution() -> None:
    assert sum(SCENARIO_CATEGORY_COUNTS.values()) == 100
    assert len(SCENARIOS) == 100
    ids = [scenario["id"] for scenario in SCENARIOS]
    assert len(set(ids)) == 100
    assert Counter(scenario["category"] for scenario in SCENARIOS) == Counter(
        SCENARIO_CATEGORY_COUNTS
    )
    for scenario in SCENARIOS:
        assert scenario["id"]
        assert scenario["title"]
        assert scenario["shape"] in SCENARIO_SHAPES
        assert scenario["category"] in SCENARIO_CATEGORY_COUNTS
        fixture_id = scenario["fixture"]
        reason = scenario["degrade_reason"]
        if fixture_id is not None:
            assert fixture_id in ALL_FIXTURES, fixture_id
            assert ALL_FIXTURES[fixture_id]["shape"] == scenario["shape"]
        if scenario["shape"] == "steps":
            assert fixture_id is None
            assert reason is not None
        if reason is not None:
            assert reason in DEGRADE_REASON_DETAILS
        assert scenario["id"] in SCENARIO_BY_ID


def test_catalog_fixtures_cover_every_restricted_template_2d_shape() -> None:
    declared_only = [
        scenario
        for scenario in SCENARIOS
        if scenario["fixture"] is None
        and scenario["degrade_reason"] is None
    ]
    assert len(declared_only) == 29
    assert {scenario["shape"] for scenario in declared_only} == {
        "relation",
        "process",
        "trace",
    }
    covered_shapes = {
        scenario["shape"] for scenario in SCENARIOS if scenario["fixture"]
    }
    assert covered_shapes == {"relation", "vector", "process", "trace"}
    fixture_ids = {
        scenario["fixture"] for scenario in SCENARIOS if scenario["fixture"]
    }
    assert "math_exp_vs_quadratic" in fixture_ids
    assert "math_linear_system" in fixture_ids
    assert "relation_supply_demand" in fixture_ids
    assert "math_complex_vector" in fixture_ids
    assert "vector_deg_negative" in fixture_ids
    assert "db_isolation_modes" in fixture_ids
    assert "process_modes_join" in fixture_ids
    assert "algo_dp_stairs" in fixture_ids
    assert "algo_bubble_pass" in fixture_ids
    degraded = {
        scenario["degrade_reason"]
        for scenario in SCENARIOS
        if scenario["degrade_reason"]
    }
    assert len(degraded) >= 8
    assert all(
        reason.startswith(("capability:", "template:")) for reason in degraded
    )


def test_report_distribution_table_and_not_run_boundary() -> None:
    assert REPORT_PATH.is_file()
    text = REPORT_PATH.read_text(encoding="utf-8")
    rows = _parse_distribution_rows(text)
    expected = _expected_distribution()
    assert list(rows) == list(expected)
    assert rows == expected
    for reason in DEGRADE_REASON_DETAILS:
        assert reason in text, reason
    for sentence in BOUNDARY_SENTENCES:
        assert sentence in text, sentence
    lines_with_95 = [line for line in text.splitlines() if "95%" in line]
    assert lines_with_95
    for line in lines_with_95:
        assert any(
            marker in line for marker in ("不宣称", "NOT RUN", "未", "没有")
        ), line
    for claim in FORBIDDEN_95_CLAIMS:
        assert claim not in text, claim
    assert "仅验证了受限模板合同可表达" not in text
    assert "仅受限模板合同可表达" not in text


def test_report_declared_only_section_body_states_unverified() -> None:
    text = REPORT_PATH.read_text(encoding="utf-8")
    assert DECLARED_ONLY_HEADING in text.splitlines()
    body = _section_lines(text, DECLARED_ONLY_HEADING)
    for claim_line in DECLARED_ONLY_CLAIM_LINES:
        assert claim_line in body, claim_line
    for line in body:
        for flipped in FLIPPED_CLAIMS:
            assert flipped not in line, (flipped, line)
    bullet_lines = [line for line in body if line.startswith("- ")]
    assert len(bullet_lines) == 10, len(bullet_lines)
    declared_ids = [
        scenario["id"]
        for scenario in SCENARIOS
        if scenario["fixture"] is None and scenario["degrade_reason"] is None
    ]
    assert len(declared_ids) == 29, len(declared_ids)
    joined = "\n".join(bullet_lines)
    for scenario_id in declared_ids:
        assert f"`{scenario_id}`" in joined, scenario_id


@pytest.mark.parametrize(
    "fixture", B04_100_FIXTURES, ids=[entry["id"] for entry in B04_100_FIXTURES]
)
def test_new_fixture_contract_renders_and_is_deterministic(fixture: dict) -> None:
    payload = _fixture_document(fixture)
    explainer.validate_explainer_document(payload)
    explainer.validate_interactive_html(payload["html"])
    assert payload["html"] == _fixture_html(fixture)
    html = payload["html"]
    for token in fixture["html_contains"]:
        assert token in html, (fixture["id"], token)
    for token in fixture["html_excludes"]:
        assert token not in html, (fixture["id"], token)
    assert payload.get("demoShape") is None


@pytest.mark.parametrize(
    "fixture", B04_100_FIXTURES, ids=[entry["id"] for entry in B04_100_FIXTURES]
)
def test_new_fixture_generates_through_existing_service(
    fixture: dict,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db_path = tmp_path / "data" / "index" / "zhifan.sqlite3"
    _seed_unit(db_path)
    _stub_model(monkeypatch, [_fixture_payload(fixture)])
    result = explainer.get_or_generate_unit_explanation(
        learning_unit_id=UNIT_ID, db_path=db_path
    )
    assert result["status"] == "generated"
    assert result["complexity"] == "interactive"
    assert result["demoShape"] == fixture["shape"]
    assert result["demoFallbackReason"] is None
    document = result["artifact"]["document"]
    assert document["demoShape"] == fixture["shape"]
    assert document["demoShapeVersion"] == DEMO_CAPABILITY_VERSION
    explainer.validate_interactive_html(document["html"])
    for token in fixture["html_contains"]:
        assert token in document["html"], (fixture["id"], token)


def test_every_fixture_declares_valid_runtime_contract() -> None:
    assert B04_100_FIXTURES
    for entry in B04_100_FIXTURES:
        runtime = entry.get("runtime")
        assert isinstance(runtime, dict), entry["id"]
        capture = runtime.get("capture")
        assert isinstance(capture, list) and capture, entry["id"]
        assert all(isinstance(node_id, str) and node_id for node_id in capture), (
            entry["id"]
        )
        interactions = runtime.get("interactions")
        assert isinstance(interactions, list) and interactions, entry["id"]
        for interaction in interactions:
            assert isinstance(interaction, dict), entry["id"]
            assert interaction.get("id") and interaction.get("event"), entry["id"]
        for phase in ("before", "after"):
            snapshot = runtime.get(phase)
            assert isinstance(snapshot, dict) and snapshot, (entry["id"], phase)
            for node_id, expected in snapshot.items():
                assert isinstance(expected, dict) and expected, (
                    entry["id"],
                    phase,
                    node_id,
                )
                assert set(expected) & {"text", "attributes"}, (
                    entry["id"],
                    phase,
                    node_id,
                )
        for key in ("changed", "unchanged"):
            if key in runtime:
                assert isinstance(runtime[key], list), (entry["id"], key)
                assert all(isinstance(item, str) and item for item in runtime[key]), (
                    entry["id"],
                    key,
                )


@pytest.mark.parametrize(
    "fixture",
    B04_100_FIXTURES,
    ids=[entry["id"] for entry in B04_100_FIXTURES],
)
def test_new_fixture_runtime_interactions_and_snapshot(fixture: dict) -> None:
    runtime = fixture["runtime"]
    page = _run_runtime(
        _fixture_html(fixture),
        capture=runtime["capture"],
        capture_after=runtime["capture"],
        interactions=runtime["interactions"],
    )
    for node_id, expected in runtime.get("before", {}).items():
        if "text" in expected:
            assert page["before"][node_id]["text"] == expected["text"], (
                fixture["id"],
                node_id,
            )
        if "attributes" in expected:
            for key, value in expected["attributes"].items():
                assert page["before"][node_id]["attributes"].get(key) == value, (
                    fixture["id"],
                    node_id,
                    key,
                )
    for node_id, expected in runtime.get("after", {}).items():
        if "text" in expected:
            assert page["after"][node_id]["text"] == expected["text"], (
                fixture["id"],
                node_id,
            )
        if "attributes" in expected:
            for key, value in expected["attributes"].items():
                assert page["after"][node_id]["attributes"].get(key) == value, (
                    fixture["id"],
                    node_id,
                    key,
                )
    for node_id in runtime.get("changed", []):
        assert page["before"][node_id] != page["after"][node_id], (
            fixture["id"],
            node_id,
        )
    for node_id in runtime.get("unchanged", []):
        assert page["before"][node_id] == page["after"][node_id], (
            fixture["id"],
            node_id,
        )
    summaries = _snapshot_summaries(page)
    assert summaries, fixture["id"]
    assert all("## " in summary for summary in summaries)
    joined = "\n".join(summaries)
    for token in runtime.get("snapshot_contains", []):
        assert token in joined, (fixture["id"], token)


@pytest.mark.parametrize(
    ("fixture_id", "mutate", "reason"),
    [
        (
            "math_exp_vs_quadratic",
            lambda scene: scene["plot"].update(
                {"expression": "a * 2^x + ghost"}
            ),
            "scene:relation:plot",
        ),
        (
            "math_linear_system",
            lambda scene: scene["keypoints"][0].update({"curves": ["l1", "l1"]}),
            "scene:relation:keypoints",
        ),
        (
            "bio_enzyme_michaelis",
            lambda scene: scene["readouts"][0].update({"expression": "ghost"}),
            "scene:relation:readouts",
        ),
        (
            "geo_quadrant_vector",
            lambda scene: scene["vector"].update({"angleUnit": "turn"}),
            "scene:vector:vector",
        ),
        (
            "net_tcp_handshake",
            lambda scene: scene["steps"][0].update({"from": "ghost"}),
            "scene:process:steps",
        ),
        (
            "algo_bubble_pass",
            lambda scene: scene.update({"elements": scene["elements"][:1]}),
            "scene:trace:elements",
        ),
        (
            "lang_word_order_swap",
            lambda scene: scene["steps"][1].update({"swap": [0, 0]}),
            "scene:trace:steps",
        ),
    ],
    ids=[
        "relation-plot",
        "relation-keypoints",
        "relation-readouts",
        "vector-vector",
        "process-steps",
        "trace-elements",
        "trace-swap",
    ],
)
def test_new_invalid_scene_degrades_with_explicit_reason(
    fixture_id: str,
    mutate,
    reason: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fixture = B04_100_FIXTURE_BY_ID[fixture_id]
    scene = copy.deepcopy(fixture["scene"])
    mutate(scene)
    response = json.dumps(
        {
            "title": fixture["title"],
            "summaryMarkdown": fixture["summary_markdown"],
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
    stored = explainer.get_unit_explanation(
        learning_unit_id=UNIT_ID, db_path=db_path
    )
    assert stored["status"] == "cache_hit"
    assert stored["demoShape"] == "steps"
    assert stored["demoFallbackReason"] == reason
    assert stored["artifact"]["document"]["demoFallbackReason"] == reason


MULTI_TURN_SCENARIOS = [
    scenario for scenario in SCENARIOS if scenario["category"] == "多轮"
]
REVIEW_SCENARIOS = [
    scenario for scenario in SCENARIOS if scenario["category"] == "沉淀复习"
]


@pytest.mark.parametrize(
    "scenario",
    MULTI_TURN_SCENARIOS,
    ids=[entry["id"] for entry in MULTI_TURN_SCENARIOS],
)
def test_multi_turn_edit_and_restore_keep_history(
    scenario: dict,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fixture = ALL_FIXTURES[scenario["fixture"]]
    db_path = tmp_path / "data" / "index" / "zhifan.sqlite3"
    _seed_unit(db_path)
    _stub_model(monkeypatch, [_fixture_payload(fixture)])
    generated = explainer.get_or_generate_unit_explanation(
        learning_unit_id=UNIT_ID, db_path=db_path
    )
    artifact_id = generated["artifact"]["artifactId"]
    first = generated["artifact"]
    first_document = first["document"]
    first_html = first_document["html"]
    assert first["revision"] == 1

    second_title = f"{fixture['title']}（第 2 版）"
    second_summary = (
        f"{fixture['summary_markdown']}\n\n第二版只调整标题与摘要说明。"
    )
    rendered = build_generic_document(
        title=second_title,
        summary=second_summary,
        summary_markdown=second_summary,
        scene=fixture["scene"],
    )
    second_document = {
        **first_document,
        "title": second_title,
        "summaryMarkdown": second_summary,
        "html": rendered["html"],
    }
    assert second_document["html"] != first_html

    client = _revision_client(db_path, monkeypatch)
    edited = client.post(
        f"/api/artifacts/{artifact_id}/revisions",
        json={
            "expectedRevision": 1,
            "title": second_title,
            "document": second_document,
            "raw": second_summary,
        },
    )
    assert edited.status_code == 200, edited.text
    second = edited.json()
    assert second["revision"] == 2
    assert second["document"]["summaryMarkdown"] == second_summary

    old = client.get(f"/api/artifacts/{artifact_id}", params={"revision": 1})
    assert old.status_code == 200
    assert old.json()["document"]["html"] == first_html

    restored = client.post(
        f"/api/artifacts/{artifact_id}/revisions/1/restore",
        json={"expectedRevision": 2},
    )
    assert restored.status_code == 200, restored.text
    third = restored.json()
    assert third["revision"] == 3
    assert third["document"] == first_document

    revisions = client.get(f"/api/artifacts/{artifact_id}/revisions").json()
    assert revisions["currentRevision"] == 3
    assert [row["revision"] for row in revisions["revisions"]] == [1, 2, 3]
    for revision, expected_document in (
        (1, first_document),
        (2, second_document),
        (3, first_document),
    ):
        body = client.get(
            f"/api/artifacts/{artifact_id}", params={"revision": revision}
        )
        assert body.status_code == 200
        assert body.json()["revision"] == revision
        assert body.json()["document"] == expected_document


@pytest.mark.parametrize(
    "scenario",
    REVIEW_SCENARIOS,
    ids=[entry["id"] for entry in REVIEW_SCENARIOS],
)
def test_review_scenario_snapshot_is_emitted_and_readable(
    scenario: dict,
) -> None:
    fixture = ALL_FIXTURES[scenario["fixture"]]
    page = _run_runtime(
        _fixture_html(fixture),
        capture=[],
        capture_after=[],
        interactions=[],
    )
    messages = [
        entry["message"]
        for entry in page["messages"]
        if isinstance(entry.get("message"), dict)
        and entry["message"].get("type") == "zhifan:explainer:snapshot"
    ]
    assert len(messages) == 1, scenario["id"]
    message = messages[0]
    summary = message["summary"]
    assert summary
    assert message["snapshot"]["markdown"] == summary
    assert f"## {fixture['title']}" in summary
    assert "步骤 " in summary
    assert message["snapshot"]["label"]
    assert message["snapshot"]["label"] in summary
    assert message["snapshot"]["text"]
    assert message["snapshot"]["text"] in summary
