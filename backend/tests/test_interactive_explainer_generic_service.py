"""Service wiring tests for the generic interactive explainer (#132 Phase 2)."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from app.services import interactive_explainer_service as explainer
from app.services import model_access
from app.services.explainer_demo_contract import DEMO_CAPABILITY_VERSION
from app.services.explainer_generic_script import GENERIC_EXECUTABLE_SCRIPT
from app.storage import database, init_database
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

DOC_ID = "doc-generic"
UNIT_ID = "doc-generic-rev1-lu-0001"
THREAD_ID = "thread-generic"

STEPS_RESPONSE = {
    "title": "二分查找的边界",
    "summaryMarkdown": "## 二分查找的边界\n\n取中点比较，按结果缩小范围。",
    "complexity": "interactive",
    "steps": [
        {"label": "取中点", "text": "计算区间中点。", "page": None},
        {"label": "比较", "text": "目标与中点比较。", "page": None},
    ],
}


@pytest.fixture()
def db_path(tmp_path: Path) -> Path:
    path = tmp_path / "data" / "index" / "zhifan.sqlite3"
    init_database(path)
    with database.connection(path) as conn:
        conn.execute(
            "INSERT INTO documents (id, title, file_name, file_path, page_count,"
            " status, created_at, updated_at, current_content_revision_id)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (DOC_ID, "资料", "资料.md", "/tmp/资料.md", 5, "ready", "t", "t", "rev1"),
        )
        conn.execute(
            "INSERT INTO learning_units (id, document_id, title, summary,"
            " key_points_json, difficulties_json, source_refs_json,"
            " content_revision_id, status, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                UNIT_ID,
                DOC_ID,
                "DNS 解析与算法执行",
                "本地解析器逐级询问，每轮比较缩小一半区间。",
                "[]",
                "[]",
                "[]",
                "rev1",
                "active",
                "t",
                "t",
            ),
        )
    return path


def _insert_material_chunk(path: Path, *, chunk_id: str, content: str) -> None:
    with database.connection(path) as conn:
        conn.execute(
            "INSERT INTO chunks (id, document_id, page_start, page_end, section,"
            " content, token_count, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (chunk_id, DOC_ID, 3, 3, "SQL JOIN", content, 10, "t"),
        )
        conn.execute(
            "UPDATE learning_units SET source_refs_json = ? WHERE id = ?",
            (json.dumps([{"chunkId": chunk_id}]), UNIT_ID),
        )


def _insert_thread(path: Path, *, thread_id: str = THREAD_ID) -> None:
    with database.connection(path) as conn:
        conn.execute(
            "INSERT INTO study_threads (id, title, problem_statement, checkpoint_summary,"
            " next_action, revision, source_json, note_id, conversation_id,"
            " review_session_id, deleted_at, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                thread_id,
                "DNS 解析怎么走",
                "DNS 解析为什么会逐级询问？",
                None,
                None,
                1,
                None,
                None,
                None,
                None,
                None,
                "t",
                "t",
            ),
        )


class FakeModel:
    def __init__(self, responses: list[object]) -> None:
        self.responses = list(responses)
        self.calls: list[tuple[str, str]] = []

    def answer_with_context(self, *, question: str, context: str, **kwargs: Any) -> str:
        self.calls.append((question, context))
        response = self.responses.pop(0) if self.responses else self.responses[-1]
        if isinstance(response, BaseException):
            raise response
        if isinstance(response, str):
            return response
        return json.dumps(response, ensure_ascii=False)


def _stub_model(monkeypatch: pytest.MonkeyPatch, responses: list[object]) -> FakeModel:
    model = FakeModel(responses)
    monkeypatch.setattr(model_access, "require_client", lambda **_kwargs: (model, "fake"))
    monkeypatch.setattr(
        model_access,
        "resolve",
        lambda: model_access.ModelAccess(ready=True, client=model, provenance="fake"),
    )
    return model


def _row_count(path: Path) -> int:
    with database.readonly_connection(path) as conn:
        return conn.execute(
            "SELECT COUNT(*) FROM artifacts WHERE renderer_kind = 'interactive_html'"
        ).fetchone()[0]


def _payload(raw: str, mutate: dict[str, Any] | None = None) -> str:
    data = json.loads(raw)
    if mutate is None:
        return json.dumps(data, ensure_ascii=False)
    for key, value in mutate.items():
        target = data
        parts = key.split(".")
        for part in parts[:-1]:
            target = target[int(part)] if isinstance(target, list) else target[part]
        last = parts[-1]
        if isinstance(target, list):
            target[int(last)] = value
        else:
            target[last] = value
    return json.dumps(data, ensure_ascii=False)


@pytest.mark.parametrize(
    ("raw", "shape", "marker"),
    [
        (DNS_MODEL_RESPONSE, "process", 'aria-label="角色交互与状态演进"'),
        (BINARY_SEARCH_MODEL_RESPONSE, "trace", 'id="trace-cell-0"'),
        (RELATION_MODEL_RESPONSE, "relation", 'id="relation-curve"'),
    ],
)
def test_generic_samples_generate_three_distinct_visual_forms(
    db_path: Path, monkeypatch: pytest.MonkeyPatch, raw: str, shape: str, marker: str
) -> None:
    model = _stub_model(monkeypatch, [raw])
    result = explainer.get_or_generate_unit_explanation(
        learning_unit_id=UNIT_ID, db_path=db_path
    )
    assert result["status"] == "generated"
    assert result["complexity"] == "interactive"
    assert result["demoShape"] == shape
    assert result["demoFamily"] is None
    assert result["demoFallbackReason"] is None
    assert len(model.calls) == 1
    document = result["artifact"]["document"]
    assert document["demoShape"] == shape
    assert document["demoShapeVersion"] == DEMO_CAPABILITY_VERSION
    assert marker in document["html"]
    assert GENERIC_EXECUTABLE_SCRIPT in document["html"]
    explainer.validate_interactive_html(document["html"])


def test_generic_row_is_a_cache_hit_and_get_preserves_generic_html_bytes(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    model = _stub_model(monkeypatch, [DNS_MODEL_RESPONSE])
    first = explainer.get_or_generate_unit_explanation(
        learning_unit_id=UNIT_ID, db_path=db_path
    )
    again = explainer.get_or_generate_unit_explanation(
        learning_unit_id=UNIT_ID, db_path=db_path
    )
    cached = explainer.get_unit_explanation(learning_unit_id=UNIT_ID, db_path=db_path)
    assert again["status"] == "cache_hit"
    assert cached["status"] == "cache_hit"
    assert len(model.calls) == 1
    first_html = first["artifact"]["document"]["html"]
    assert again["artifact"]["document"]["html"] == first_html
    assert cached["artifact"]["document"]["html"] == first_html
    assert cached["demoShape"] == "process"
    assert cached["artifact"]["artifactId"] == first["artifact"]["artifactId"]


def test_generic_shape_is_part_of_the_cache_key(db_path: Path) -> None:
    binding = explainer._resolve_binding(
        learning_unit_id=UNIT_ID, study_thread_id=None, db_path=db_path
    )
    keys = {
        explainer._demo_cache_key(binding, shape)
        for shape in (
            "steps", "mechanism", "param", "process", "trace", "relation", "vector"
        )
    }
    assert len(keys) == 7


def test_generic_force_interactive_upgrades_a_row_from_previous_build(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(explainer, "DEMO_CAPABILITY_VERSION", DEMO_CAPABILITY_VERSION - 1)
    model = _stub_model(monkeypatch, [STEPS_RESPONSE, DNS_MODEL_RESPONSE])
    first = explainer.get_or_generate_unit_explanation(
        learning_unit_id=UNIT_ID, db_path=db_path
    )
    assert first["demoShape"] == "steps"
    monkeypatch.setattr(explainer, "DEMO_CAPABILITY_VERSION", DEMO_CAPABILITY_VERSION)
    upgraded = explainer.get_or_generate_unit_explanation(
        learning_unit_id=UNIT_ID, force_interactive=True, db_path=db_path
    )
    assert len(model.calls) == 2
    assert upgraded["status"] == "regenerated"
    assert upgraded["demoShape"] == "process"
    assert upgraded["artifact"]["artifactId"] == first["artifact"]["artifactId"]
    assert upgraded["artifact"]["revision"] == 2
    again = explainer.get_or_generate_unit_explanation(
        learning_unit_id=UNIT_ID, force_interactive=True, db_path=db_path
    )
    assert len(model.calls) == 2
    assert again["status"] == "cache_hit"
    assert again["demoShape"] == "process"


def test_generic_regenerate_replaces_the_same_artifact_in_place(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    model = _stub_model(monkeypatch, [DNS_MODEL_RESPONSE, BINARY_SEARCH_MODEL_RESPONSE])
    first = explainer.get_or_generate_unit_explanation(
        learning_unit_id=UNIT_ID, db_path=db_path
    )
    regenerated = explainer.get_or_generate_unit_explanation(
        learning_unit_id=UNIT_ID, regenerate=True, db_path=db_path
    )
    assert len(model.calls) == 2
    assert regenerated["status"] == "regenerated"
    assert regenerated["demoShape"] == "trace"
    assert regenerated["artifact"]["artifactId"] == first["artifact"]["artifactId"]
    assert regenerated["artifact"]["revision"] == 2
    assert 'id="trace-cell-0"' in regenerated["artifact"]["document"]["html"]


def test_invalid_generic_answer_writes_no_artifact(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    invalid = _payload(DNS_MODEL_RESPONSE, {"summaryMarkdown": ""})
    model = _stub_model(monkeypatch, [invalid, invalid])
    with pytest.raises(explainer.ExplainerError) as excinfo:
        explainer.get_or_generate_unit_explanation(
            learning_unit_id=UNIT_ID, force_interactive=True, db_path=db_path
        )
    assert excinfo.value.code == "INVALID_MODEL_RESPONSE"
    assert excinfo.value.status == 502
    assert len(model.calls) == 2
    assert _row_count(db_path) == 0
    with pytest.raises(explainer.ExplainerError) as missing:
        explainer.get_unit_explanation(learning_unit_id=UNIT_ID, db_path=db_path)
    assert missing.value.code == "RESOURCE_NOT_FOUND"


def test_invalid_generic_regenerate_keeps_the_existing_row(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    invalid = _payload(DNS_MODEL_RESPONSE, {"summaryMarkdown": ""})
    model = _stub_model(monkeypatch, [DNS_MODEL_RESPONSE, invalid, invalid])
    first = explainer.get_or_generate_unit_explanation(
        learning_unit_id=UNIT_ID, db_path=db_path
    )
    with pytest.raises(explainer.ExplainerError) as excinfo:
        explainer.get_or_generate_unit_explanation(
            learning_unit_id=UNIT_ID, regenerate=True, db_path=db_path
        )
    assert excinfo.value.code == "INVALID_MODEL_RESPONSE"
    assert len(model.calls) == 3
    cached = explainer.get_unit_explanation(learning_unit_id=UNIT_ID, db_path=db_path)
    assert cached["artifact"]["revision"] == first["artifact"]["revision"]
    assert cached["artifact"]["document"]["html"] == (
        first["artifact"]["document"]["html"]
    )
    assert _row_count(db_path) == 1


def test_no_material_generic_generation_drops_invented_anchors(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _insert_thread(db_path)
    raw = _payload(
        DNS_MODEL_RESPONSE,
        {
            "summaryMarkdown": "## DNS 解析过程\n\n本地解析器逐级询问 [原文 p.3]。",
            "scene.steps.0.label": "查询 example.com [原文 p.4]",
        },
    )
    model = _stub_model(monkeypatch, [raw])
    result = explainer.get_or_generate_unit_explanation(
        study_thread_id=THREAD_ID, db_path=db_path
    )
    assert result["status"] == "generated"
    assert result["materialScope"] == "none"
    assert result["complexity"] == "interactive"
    assert result["demoShape"] == "process"
    document = result["artifact"]["document"]
    assert document["materialScope"] == "none"
    assert "[原文 p." not in json.dumps(document, ensure_ascii=False)
    explainer.validate_interactive_html(document["html"])
    question, context = model.calls[0]
    assert "没有绑定任何资料" in question
    assert "scene" in question
    assert "process" in question
    assert "DNS 解析为什么会逐级询问" in context


def test_no_material_svg_generation_drops_invented_anchors(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _insert_thread(db_path)
    response = {
        "title": "DNS 解析 [原文 p.4]",
        "summaryMarkdown": "## DNS 解析过程\n\n本地解析器逐级询问 [原文 p.3]。",
        "textAlternative": "DNS 递归解析：解析器逐级询问根服务器、.com 服务器与权威服务器。",
        "complexity": "interactive",
        "steps": [],
        "svg": (
            '<svg viewBox="0 0 720 420">'
            '<text x="1" y="1">见 [原文 p.9]</text>'
            '<g aria-label="注 [原文 p.8]"><rect width="1" height="1"/></g>'
            "</svg>"
        ),
        "visualization": {
            "needed": True,
            "type": "inline_svg",
            "medium": "inline_svg",
            "genre": "流程",
            "rationale": "用图说明解析顺序。",
            "learningIntent": "看懂逐级询问。",
        },
    }
    model = _stub_model(monkeypatch, [response])
    result = explainer.get_or_generate_unit_explanation(
        study_thread_id=THREAD_ID, db_path=db_path
    )
    assert result["status"] == "generated"
    assert result["materialScope"] == "none"
    assert result["demoShape"] == "svg"
    document = result["artifact"]["document"]
    assert "[原文 p." not in json.dumps(document, ensure_ascii=False)
    assert "DNS 解析" in document["html"]
    assert "见" in document["html"]
    explainer.validate_interactive_html(document["html"])
    question, _context = model.calls[0]
    assert "没有绑定任何资料" in question


def test_no_material_svg_with_split_anchor_degrades_to_text(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _insert_thread(db_path)
    response = {
        "title": "DNS 解析",
        "summaryMarkdown": "## DNS 解析过程\n\n本地解析器逐级询问。",
        "textAlternative": "DNS 递归解析：解析器逐级询问根服务器、.com 服务器与权威服务器。",
        "complexity": "interactive",
        "steps": [],
        "svg": (
            '<svg viewBox="0 0 720 420">'
            '<text x="1" y="1">[原文 <tspan>p.9]</tspan></text>'
            "</svg>"
        ),
        "visualization": {
            "needed": True,
            "type": "inline_svg",
            "medium": "inline_svg",
            "genre": "流程",
            "rationale": "用图说明解析顺序。",
            "learningIntent": "看懂逐级询问。",
        },
    }
    _stub_model(monkeypatch, [response])
    result = explainer.get_or_generate_unit_explanation(
        study_thread_id=THREAD_ID, db_path=db_path
    )
    assert result["status"] == "generated"
    assert result["materialScope"] == "none"
    assert result["demoShape"] == "steps"
    assert result["demoFallbackReason"] == "svg:rejected"
    document = result["artifact"]["document"]
    assert "[原文 p." not in json.dumps(document, ensure_ascii=False)
    assert document["html"] == ""
    assert document["visualization"] is None


def test_provider_failure_retry_keeps_a_generic_answer_unmarked(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    model = _stub_model(
        monkeypatch,
        [explainer.LLMRequestError("HTTP 502：Provider 请求失败。"), DNS_MODEL_RESPONSE],
    )
    result = explainer.get_or_generate_unit_explanation(
        learning_unit_id=UNIT_ID, force_interactive=True, db_path=db_path
    )
    assert len(model.calls) == 2
    assert result["status"] == "generated"
    assert result["demoShape"] == "process"
    assert result["demoFallbackReason"] is None
    assert "scene" not in model.calls[1][0]
    assert "mechanism" not in model.calls[1][0]


def test_generic_prompt_is_carried_and_trimmed_for_the_steps_only_retry() -> None:
    for prompt in (explainer._MODEL_PROMPT, explainer._NO_MATERIAL_MODEL_PROMPT):
        assert "scene" in prompt
        assert "process" in prompt
        assert "trace" in prompt
        assert "relation" in prompt
        assert "优先用下面的通用场景契约" in prompt
        for token in ("流程→process", "轨迹→trace", "曲线→relation"):
            assert token in prompt
        assert "只写报文与状态本身" not in prompt
        assert "after 取 1..步骤条数" in prompt
    assert "summaryMarkdown 只能描述实际会渲染的内容" in explainer._MODEL_PROMPT
    assert "不得声称存在演示里没有的滑块" in explainer._MODEL_PROMPT
    assert "summaryMarkdown 只能描述演示实际提供的滑块、动画、曲线、图例、交点或面板" in (
        explainer._NO_MATERIAL_MODEL_PROMPT
    )
    for token in ("滑块", "动画播放", "多条曲线", "图例", "交点标注", "侧边独立面板"):
        assert token in explainer._MODEL_PROMPT
    for prompt in (explainer._SHORT_MODEL_PROMPT, explainer._SHORT_NO_MATERIAL_MODEL_PROMPT):
        assert "不得承诺演示没有的滑块、动画或曲线" in prompt
    assert "scene" not in explainer._STEPS_ONLY_PROMPT
    assert "scene" not in explainer._STEPS_ONLY_NO_MATERIAL_PROMPT
    assert "mechanism" not in explainer._STEPS_ONLY_PROMPT
    assert "summaryMarkdown 只能描述实际会渲染的内容" in explainer._STEPS_ONLY_PROMPT


def test_malformed_scene_falls_back_to_the_readable_text_answer(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    response = {
        "title": "DNS 解析的降级说明",
        "summaryMarkdown": "## DNS 解析\n\n本地解析器逐级询问根、顶级域和权威服务器。",
        "complexity": "interactive",
        "steps": [
            {"label": "问本地解析器", "text": "客户端先问本地解析器。", "page": None},
            {"label": "逐级转介", "text": "根与顶级域依次返回转介。", "page": None},
        ],
        "scene": {
            "kind": "process",
            "entities": [{"id": "only", "name": "只有一个实体"}],
            "steps": [],
        },
    }
    model = _stub_model(monkeypatch, [response])

    result = explainer.get_or_generate_unit_explanation(
        learning_unit_id=UNIT_ID, db_path=db_path
    )

    assert len(model.calls) == 1, "a discarded scene must not trigger a model retry"
    assert result["status"] == "generated"
    assert result["demoShape"] == "steps"
    assert result["demoFallbackReason"] == "scene:process:entities"
    document = result["artifact"]["document"]
    assert document["complexity"] == "interactive"
    assert document["summaryMarkdown"] == response["summaryMarkdown"]
    explainer.validate_interactive_html(document["html"])
    assert "客户端先问本地解析器。" in json.dumps(document["fallbackBlocks"], ensure_ascii=False)


def test_malformed_scene_in_pure_generic_answer_degrades_to_readable_text(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    malformed = _payload(
        DNS_MODEL_RESPONSE,
        {
            "complexity": "interactive",
            "scene.entities": [{"id": "only", "name": "只有一个实体"}],
        },
    )
    model = _stub_model(monkeypatch, [malformed])

    result = explainer.get_or_generate_unit_explanation(
        learning_unit_id=UNIT_ID, db_path=db_path
    )

    assert len(model.calls) == 1, "a discarded scene must degrade without a retry"
    assert result["status"] == "generated"
    assert result["complexity"] == "static_card"
    assert result["demoShape"] == "steps"
    assert result["demoFallbackReason"] == "scene:process:entities"
    document = result["artifact"]["document"]
    assert document["summaryMarkdown"] == json.loads(malformed)["summaryMarkdown"]
    assert document["html"] == ""
    stored = explainer.get_unit_explanation(learning_unit_id=UNIT_ID, db_path=db_path)
    assert stored["status"] == "cache_hit"
    assert stored["artifact"]["document"]["summaryMarkdown"] == document["summaryMarkdown"]
    assert stored["demoFallbackReason"] == "scene:process:entities"


def test_forced_interactive_malformed_scene_without_steps_stays_a_readable_card(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    malformed = _payload(
        DNS_MODEL_RESPONSE,
        {
            "complexity": "interactive",
            "scene.entities": [{"id": "only", "name": "只有一个实体"}],
        },
    )
    model = _stub_model(monkeypatch, [malformed])

    result = explainer.get_or_generate_unit_explanation(
        learning_unit_id=UNIT_ID, force_interactive=True, db_path=db_path
    )

    assert len(model.calls) == 1
    assert result["status"] == "generated"
    assert result["complexity"] == "static_card"
    assert result["demoShape"] == "steps"
    assert result["demoFallbackReason"] == "scene:process:entities"
    document = result["artifact"]["document"]
    assert document["complexity"] == "static_card"
    assert document["html"] == ""
    assert document["summaryMarkdown"] == json.loads(malformed)["summaryMarkdown"]
    stored = explainer.get_unit_explanation(learning_unit_id=UNIT_ID, db_path=db_path)
    assert stored["complexity"] == "static_card"
    assert stored["artifact"]["document"]["html"] == ""


@pytest.mark.parametrize(
    "steps",
    ["missing", [], [{"label": "", "text": "", "page": None}]],
    ids=["missing", "empty", "invalid"],
)
@pytest.mark.parametrize("force_interactive", [False, True])
def test_interactive_answer_with_malformed_scene_and_no_usable_steps_degrades(
    db_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    steps: object,
    force_interactive: bool,
) -> None:
    data = json.loads(DNS_MODEL_RESPONSE)
    data["complexity"] = "interactive"
    data["scene"] = {
        "kind": "process",
        "entities": [{"id": "only", "name": "只有一个实体"}],
        "steps": [],
    }
    if steps != "missing":
        data["steps"] = steps
    malformed = json.dumps(data, ensure_ascii=False)
    model = _stub_model(monkeypatch, [malformed])

    result = explainer.get_or_generate_unit_explanation(
        learning_unit_id=UNIT_ID,
        force_interactive=force_interactive,
        db_path=db_path,
    )

    assert len(model.calls) == 1
    assert result["status"] == "generated"
    assert result["complexity"] == "static_card"
    assert result["demoShape"] == "steps"
    assert result["demoFallbackReason"] == "scene:process:entities"
    document = result["artifact"]["document"]
    assert document["complexity"] == "static_card"
    assert document["html"] == ""
    assert document["summaryMarkdown"] == data["summaryMarkdown"]
    stored = explainer.get_unit_explanation(learning_unit_id=UNIT_ID, db_path=db_path)
    assert stored["complexity"] == "static_card"
    assert stored["artifact"]["document"]["html"] == ""


def test_malformed_generic_regenerate_keeps_the_usable_interactive_version(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    malformed = _payload(
        DNS_MODEL_RESPONSE,
        {"scene.entities": [{"id": "only", "name": "只有一个实体"}]},
    )
    model = _stub_model(monkeypatch, [DNS_MODEL_RESPONSE, malformed])

    first = explainer.get_or_generate_unit_explanation(
        learning_unit_id=UNIT_ID, db_path=db_path
    )
    assert first["complexity"] == "interactive"
    before = first["artifact"]["document"]

    second = explainer.get_or_generate_unit_explanation(
        learning_unit_id=UNIT_ID, regenerate=True, db_path=db_path
    )

    assert len(model.calls) == 2
    assert second["status"] == "degraded_kept"
    assert second["demoShape"] == "process"
    assert second["demoFallbackReason"] is None
    assert second["artifact"]["revision"] == first["artifact"]["revision"]
    document = second["artifact"]["document"]
    assert document["complexity"] == "interactive"
    assert document["html"] == before["html"]
    assert document["demoFallbackReason"] is None
    stored = explainer.get_unit_explanation(learning_unit_id=UNIT_ID, db_path=db_path)
    assert stored["artifact"]["revision"] == first["artifact"]["revision"]
    assert stored["artifact"]["document"]["html"] == before["html"]


def test_degraded_regenerate_keeps_the_usable_interactive_version(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    degraded = {
        "title": "退化成步骤的图解",
        "summaryMarkdown": "## 退化\n\n仍有可读文字。",
        "complexity": "interactive",
        "steps": [
            {"label": "一", "text": "第一步。", "page": None},
            {"label": "二", "text": "第二步。", "page": None},
        ],
        "demo": {
            "shape": "mechanism",
            "participants": [{"id": "only", "name": "只有一方"}],
            "messages": [],
            "states": [],
        },
    }
    model = _stub_model(monkeypatch, [DNS_MODEL_RESPONSE, degraded])

    first = explainer.get_or_generate_unit_explanation(
        learning_unit_id=UNIT_ID, db_path=db_path
    )
    before_html = first["artifact"]["document"]["html"]
    assert first["demoShape"] == "process"

    second = explainer.get_or_generate_unit_explanation(
        learning_unit_id=UNIT_ID, regenerate=True, db_path=db_path
    )

    assert len(model.calls) == 2
    assert second["status"] == "degraded_kept"
    assert second["demoShape"] == "process"
    assert second["demoFallbackReason"] is None
    assert second["artifact"]["revision"] == first["artifact"]["revision"]
    document = second["artifact"]["document"]
    assert document["html"] == before_html
    assert document["demoShape"] == "process"
    assert document["demoFallbackReason"] is None

    read = explainer.get_unit_explanation(learning_unit_id=UNIT_ID, db_path=db_path)
    assert read["artifact"]["revision"] == first["artifact"]["revision"]
    assert read["artifact"]["document"]["html"] == before_html


@pytest.mark.parametrize(
    ("raw", "shape", "marker"),
    [
        (
            SUPPLY_DEMAND_MODEL_RESPONSE,
            "relation",
            'id="relation-keypoint-value-eq">x = 4, y = 6<',
        ),
        (VECTOR_MODEL_RESPONSE, "vector", 'id="vector-magnitude">5<'),
        (PROCESS_MODES_MODEL_RESPONSE, "process", 'id="mode-1"'),
        (TRACE_ARRAY_MODEL_RESPONSE, "trace", 'id="trace-value-0"'),
    ],
)
def test_extended_generic_samples_generate_and_validate(
    db_path: Path, monkeypatch: pytest.MonkeyPatch, raw: str, shape: str, marker: str
) -> None:
    model = _stub_model(monkeypatch, [raw])
    result = explainer.get_or_generate_unit_explanation(
        learning_unit_id=UNIT_ID, db_path=db_path
    )
    assert result["status"] == "generated"
    assert result["complexity"] == "interactive"
    assert result["demoShape"] == shape
    assert result["demoFallbackReason"] is None
    assert len(model.calls) == 1
    document = result["artifact"]["document"]
    assert document["demoShape"] == shape
    assert document["demoShapeVersion"] == DEMO_CAPABILITY_VERSION
    assert marker in document["html"]
    explainer.validate_interactive_html(document["html"])


@pytest.mark.parametrize("excerpt", ["按 user_id 匹配", "只保留匹配上的行"])
def test_process_modes_steps_enter_fallback_rendered_text_and_citations(
    db_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    excerpt: str,
) -> None:
    scene = json.loads(PROCESS_MODES_MODEL_RESPONSE)["scene"]
    chunk_id = "chunk-join"
    _insert_material_chunk(
        db_path,
        chunk_id=chunk_id,
        content="SQL JOIN 中 INNER JOIN 先按 user_id 匹配，只保留匹配上的行。",
    )
    response = json.loads(PROCESS_MODES_MODEL_RESPONSE)
    response["citations"] = [
        {"chunkId": chunk_id, "page": 3, "excerpt": excerpt}
    ]
    _stub_model(monkeypatch, [json.dumps(response, ensure_ascii=False)])

    result = explainer.get_or_generate_unit_explanation(
        learning_unit_id=UNIT_ID, db_path=db_path
    )

    assert result["demoShape"] == "process"
    document = result["artifact"]["document"]
    steps_block = next(
        block
        for block in document["fallbackBlocks"]
        if block.get("component") == "steps"
    )
    points = steps_block["props"]["steps"]
    joined = "\n".join(points)
    for mode in scene["modes"]:
        assert mode["label"] in joined
        for step in mode["steps"]:
            assert step["label"] in joined
            assert step["note"] in joined
    assert any(excerpt in point for point in points)
    assert [
        source
        for source in result["artifact"]["sources"]
        if source.get("kind") == "chunk"
    ] == [
        {
            "kind": "chunk",
            "chunkId": chunk_id,
            "documentId": DOC_ID,
            "contentRevisionId": "rev1",
            "learningUnitId": UNIT_ID,
            "page": 3,
            "excerpt": excerpt,
        }
    ]


def test_extended_capabilities_are_in_the_generation_prompt() -> None:
    for prompt in (explainer._MODEL_PROMPT, explainer._NO_MATERIAL_MODEL_PROMPT):
        for token in ("vector", "series", "keypoints", "modes", "swap", "atan2"):
            assert token in prompt
        assert "没有时间动画或拖拽" in prompt
    assert "向量→vector" in explainer._MODEL_PROMPT
