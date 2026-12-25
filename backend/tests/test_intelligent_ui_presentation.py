"""Production path for Intelligent UI presentations through artifact.create.

The tests drive the real dispatcher and the real workspace projection reader:
one thread -> selection record -> controlled artifact -> artifact_ready. They
cover the four first-phase modes (OpenUI, steps, static SVG, text), invalid
model output degrading to readable text with an explicit reason, thread /
objective / revision binding rejection, idempotent replay and the absence of
fabricated learning evidence or mastery.
"""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from app.services import artifact_service, learning_ui_selection, study_thread_service
from app.services.agent.action_dispatcher import WriteCommand
from app.services.agent.fake_runtime import FakeRuntime
from app.services.agent.policy_snapshot import (
    NATIVE_RUNTIME_KIND,
    create_tool_policy_snapshot,
)
from app.services.agent.run_events import read_page
from app.services.agent.runtime_adapter import EventType
from app.services.agent.tools import ToolNotAllowed
from app.services.intelligent_ui_plan import (
    IntelligentUIPresentationError,
    PresentationRefused,
    verify_artifact_binding,
)
from app.services.intelligent_ui_service import (
    prepare_presentation,
    select_presentation_for_thread,
)
from app.storage import init_database
from tests.agent_support import default_profile, make_services

ARTIFACT_TOOL = "artifact.create"
VALID_SVG = (
    '<svg viewBox="0 0 120 40">'
    '<rect x="1" y="1" width="30" height="20" fill="#eef"/>'
    '<text x="4" y="15">根结点</text>'
    "</svg>"
)
OPENUI_BLOCKS = [
    {"id": "intro", "component": "markdown", "props": {"text": "每次比较中点。"}},
]


@pytest.fixture()
def db_path(tmp_path: Path) -> Path:
    path = tmp_path / "data" / "index" / "zhifan.sqlite3"
    init_database(path)
    return path


class Harness:
    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        created = study_thread_service.create_thread(
            problem_statement="理解二分查找",
            db_path=db_path,
            idempotency_key="intelligent-ui-thread",
        )
        self.thread = created["bundle"]["thread"]
        self.thread_id = str(self.thread["id"])
        self.thread_revision = int(self.thread["revision"])
        self.services, self.store, _clock = make_services(db_path=db_path)
        runtime = FakeRuntime(mode="hang")
        record = self.services.runs.create_run(
            conversation_id="conv-intelligent-ui",
            user_input="解释二分查找",
            runtime_kind=runtime.kind,
            config=default_profile().snapshot(),
            selected_tools=(ARTIFACT_TOOL,),
        )
        self.services.runs.start_run(record.id, adapter=runtime)
        self.run_id = record.id
        self.policy = self.policy_with()

    def policy_with(
        self, *, thread_id: str | None = None, revision: int | None = None
    ):
        return create_tool_policy_snapshot(
            self.services.catalog,
            selected_tools=(ARTIFACT_TOOL,),
            source="test",
            runtime_kind=NATIVE_RUNTIME_KIND,
            authorized_thread_id=thread_id or self.thread_id,
            authorized_thread_revision=(
                self.thread_revision if revision is None else revision
            ),
        )

    def dispatch(self, payload: dict, *, key: str = "idem-1", policy=None):
        return self.services.dispatcher.dispatch(
            run_id=self.run_id,
            tool_name=ARTIFACT_TOOL,
            command=WriteCommand(
                command_id=f"cmd-{key}",
                idempotency_key=key,
                payload=payload,
            ),
            policy=policy or self.policy,
        )

    def view(self, result) -> dict:
        return artifact_service.get_artifact(result.resource_ids[0], db_path=self.db_path)

    def ready_events(self) -> list:
        page = read_page(self.store, self.run_id)
        return [
            event
            for event in page.events
            if event.type == EventType.ARTIFACT_READY
        ]

    def count(self, table: str) -> int:
        with sqlite3.connect(self.db_path) as connection:
            return int(connection.execute(f"SELECT count(*) FROM {table}").fetchone()[0])


def _openui_payload(**overrides: object) -> dict:
    payload = {
        "title": "二分查找对照",
        "learningIntent": "plain_explanation",
        "recommendedMedium": "openui",
        "summaryMarkdown": "用卡片解释二分查找。",
        "blocks": OPENUI_BLOCKS,
    }
    payload.update(overrides)
    return payload


def _svg_payload(**overrides: object) -> dict:
    payload = {
        "title": "二分查找树",
        "learningIntent": "structural_relation",
        "recommendedMedium": "explainer.static_svg",
        "summaryMarkdown": "树结构展示每次比较后保留的区间。",
        "svg": VALID_SVG,
        "visualization": {
            "needed": True,
            "type": "inline_svg",
            "medium": "inline_svg",
            "genre": "树/层级",
            "rationale": "结构关系用静态图解更清楚",
            "learningIntent": "理解二分查找的区间收缩结构",
        },
    }
    payload.update(overrides)
    return payload


def _steps_payload(**overrides: object) -> dict:
    payload = {
        "title": "二分查找步骤",
        "learningIntent": "stepwise_explanation",
        "recommendedMedium": "explainer.steps",
        "summaryMarkdown": "两步缩小查找区间。",
        "steps": [
            {"label": "比较中点", "text": "用中点与目标比较。"},
            {"label": "缩小范围", "text": "保留可能包含目标的一半。"},
        ],
    }
    payload.update(overrides)
    return payload


def _text_payload(**overrides: object) -> dict:
    payload = {
        "title": "二分查找文字说明",
        "learningIntent": "text_fallback",
        "recommendedMedium": "text",
        "summaryMarkdown": "每次比较中点，把查找区间缩小一半。",
    }
    payload.update(overrides)
    return payload


def test_production_entry_calls_thread_selection_and_creates_openui(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[tuple[str, str]] = []
    original = learning_ui_selection.select_learning_ui_for_thread

    def spy(thread_id, intent, **kwargs):
        calls.append((thread_id, intent))
        return original(thread_id, intent, **kwargs)

    monkeypatch.setattr(learning_ui_selection, "select_learning_ui_for_thread", spy)
    harness = Harness(db_path)

    result = harness.dispatch(_openui_payload())

    assert result.status == "applied"
    assert calls == [(harness.thread_id, "plain_explanation")]
    view = harness.view(result)
    assert view["kind"] == "openui"
    assert view["document"]["components"] == OPENUI_BLOCKS
    selection = view["document"]["uiSelection"]
    assert selection["intent"] == "plain_explanation"
    assert selection["selectedCapability"].startswith("openui.")
    assert selection["renderer"] == "openui"
    assert selection["mount"] == "openui"
    assert isinstance(selection["fallbackChain"], list)
    assert isinstance(selection["reasonCodes"], list)
    assert selection["artifactKind"] == "openui"
    assert selection["artifactRevision"] == 1
    assert selection["activityEffect"] == "none"
    assert selection["masteryClaim"] == "none"
    assert [source["kind"] for source in view["sources"]] == ["study_thread"]
    ready = harness.ready_events()
    assert len(ready) == 1
    payload = dict(ready[0].payload)
    assert payload["presentation"]["renderer"] == "openui"
    assert payload["presentation"]["mount"] == "openui"


def test_svg_path_uses_static_svg_contract_and_records_renderer(db_path: Path) -> None:
    harness = Harness(db_path)

    result = harness.dispatch(_svg_payload())

    view = harness.view(result)
    document = view["document"]
    assert view["kind"] == "interactive_html"
    assert document["demoShape"] == "svg"
    assert document["complexity"] == "interactive"
    assert document["visualization"]["needed"] is True
    assert "<svg" in document["html"]
    selection = document["uiSelection"]
    assert selection["selectedCapability"] == "explainer.static_svg"
    assert selection["renderer"] == "static_svg"
    assert selection["mount"] == "controlled_html"
    assert "explainer.static_svg" in selection["fallbackChain"]
    assert selection["fallbackReason"] is None
    assert selection["degraded"] is False


def test_steps_path_renders_trusted_steps_template(db_path: Path) -> None:
    harness = Harness(db_path)

    result = harness.dispatch(_steps_payload())

    view = harness.view(result)
    document = view["document"]
    assert view["kind"] == "interactive_html"
    assert document["demoShape"] == "steps"
    assert document["complexity"] == "interactive"
    assert "explainer-data" in document["html"]
    selection = document["uiSelection"]
    assert selection["selectedCapability"] == "explainer.steps"
    assert selection["renderer"] == "controlled_html"
    assert selection["mount"] == "controlled_html"
    assert selection["degraded"] is False


def test_text_path_is_readable_and_not_marked_degraded(db_path: Path) -> None:
    harness = Harness(db_path)

    result = harness.dispatch(_text_payload())

    view = harness.view(result)
    document = view["document"]
    assert view["kind"] == "interactive_html"
    assert document["complexity"] == "static_card"
    assert document["html"] == ""
    assert document["summaryMarkdown"] == "每次比较中点，把查找区间缩小一半。"
    selection = document["uiSelection"]
    assert selection["selectedCapability"] == "text.markdown"
    assert selection["renderer"] == "text"
    assert selection["mount"] == "text"
    assert selection["degraded"] is False
    assert selection["fallbackReason"] is None


@pytest.mark.parametrize(
    "payload, expected_reason",
    [
        (
            {
                "title": "没有选择",
                "summaryMarkdown": "模型没有给出可用选择时保留的文字。",
            },
            "selection:model_no_choice",
        ),
        (
            {
                "title": "非法意图",
                "learningIntent": "draw_anything",
                "summaryMarkdown": "意图非法时保留的文字。",
            },
            "selection:invalid_intent",
        ),
        (
            {
                "title": "未知媒介",
                "recommendedMedium": "hologram",
                "summaryMarkdown": "媒介未知时保留的文字。",
            },
            "selection:unknown_medium",
        ),
    ],
)
def test_model_without_usable_choice_falls_back_to_readable_text(
    db_path: Path, payload: dict, expected_reason: str
) -> None:
    harness = Harness(db_path)

    result = harness.dispatch(payload)

    view = harness.view(result)
    document = view["document"]
    assert view["kind"] == "interactive_html"
    assert document["complexity"] == "static_card"
    assert document["html"] == ""
    assert document["summaryMarkdown"]
    assert document["degraded"] is True
    assert document["reason"] == expected_reason
    selection = document["uiSelection"]
    assert selection["renderer"] == "text"
    assert selection["mount"] == "text"
    assert selection["fallbackReason"] == expected_reason
    assert selection["reasonCodes"][-1] == expected_reason
    assert selection["fallbackChain"]


@pytest.mark.parametrize(
    "bad_svg",
    [
        '<svg viewBox="0 0 10 10"><script>alert(1)</script></svg>',
        '<svg viewBox="0 0 10 10"><image href="https://example.com/a.png"/></svg>',
        '<svg viewBox="0 0 10 10" onload="alert(1)"><rect width="2" height="2"/></svg>',
    ],
)
def test_illegal_svg_is_rejected_and_falls_back_to_readable_text(
    db_path: Path, bad_svg: str
) -> None:
    harness = Harness(db_path)

    result = harness.dispatch(_svg_payload(svg=bad_svg))

    view = harness.view(result)
    document = view["document"]
    assert view["kind"] == "interactive_html"
    assert document["complexity"] == "static_card"
    assert document["html"] == ""
    assert document["degraded"] is True
    assert document["reason"] == "svg:rejected"
    assert document["summaryMarkdown"] == "树结构展示每次比较后保留的区间。"
    selection = document["uiSelection"]
    assert selection["renderer"] == "text"
    assert selection["mount"] == "text"
    assert selection["fallbackReason"] == "svg:rejected"
    assert "text.markdown" in selection["fallbackChain"]


def test_unknown_openui_component_is_rejected_and_falls_back_to_text(
    db_path: Path,
) -> None:
    harness = Harness(db_path)

    result = harness.dispatch(
        _openui_payload(
            blocks=[{"id": "bad", "component": "spreadsheet", "props": {}}]
        )
    )

    view = harness.view(result)
    document = view["document"]
    assert view["kind"] == "interactive_html"
    assert document["complexity"] == "static_card"
    assert document["html"] == ""
    assert document["reason"] == "openui:unknown_component"
    assert "components" not in document
    assert document["summaryMarkdown"] == "用卡片解释二分查找。"
    selection = document["uiSelection"]
    assert selection["renderer"] == "text"
    assert selection["fallbackReason"] == "openui:unknown_component"
    assert "text.markdown" in selection["fallbackChain"]


def test_thread_revision_mismatch_is_rejected_without_writing(db_path: Path) -> None:
    harness = Harness(db_path)
    stale_policy = harness.policy_with(revision=harness.thread_revision + 1)

    with pytest.raises(ToolNotAllowed) as excinfo:
        harness.dispatch(_openui_payload(), policy=stale_policy)

    assert excinfo.value.code == "MODEL_CAPABILITY_UNSUPPORTED"
    assert excinfo.value.detail["reason"] == "selection_rejected"
    assert excinfo.value.detail["code"] == "revision_mismatch"
    assert harness.count("artifacts") == 0
    assert harness.ready_events() == []


def test_objective_thread_and_artifact_binding_mismatches_are_rejected(
    db_path: Path,
) -> None:
    harness = Harness(db_path)
    with pytest.raises(PresentationRefused) as objective_error:
        select_presentation_for_thread(
            thread_id=harness.thread_id,
            db_path=db_path,
            intent="plain_explanation",
            payload_kind="openui",
            objective_version_id="objective-other",
        )
    assert objective_error.value.code == "objective_mismatch"

    with pytest.raises(PresentationRefused) as thread_error:
        select_presentation_for_thread(
            thread_id="thread-missing",
            db_path=db_path,
            intent="plain_explanation",
            payload_kind="openui",
        )
    assert thread_error.value.code

    result = harness.dispatch(_svg_payload())
    document = harness.view(result)["document"]
    with pytest.raises(IntelligentUIPresentationError) as binding_error:
        verify_artifact_binding(document, thread_id="thread-other")
    assert binding_error.value.code == "ARTIFACT_BINDING_MISMATCH"
    with pytest.raises(IntelligentUIPresentationError) as revision_error:
        verify_artifact_binding(
            document,
            thread_id=harness.thread_id,
            workspace_revision=harness.thread_revision + 1,
        )
    assert revision_error.value.code == "ARTIFACT_BINDING_MISMATCH"


def test_repeated_request_is_idempotent_and_artifact_ready_is_emitted_once(
    db_path: Path,
) -> None:
    harness = Harness(db_path)
    payload = _steps_payload()

    first = harness.dispatch(payload, key="idem-repeat")
    replay = harness.dispatch(payload, key="idem-repeat")

    assert first.status == "applied"
    assert replay.status == "already_applied"
    assert replay.resource_ids == first.resource_ids
    assert harness.count("artifacts") == 1
    ready = harness.ready_events()
    assert len(ready) == 1
    assert dict(ready[0].payload)["artifactId"] == first.resource_ids[0]


def test_presentation_selection_does_not_write_learning_evidence_or_mastery(
    db_path: Path,
) -> None:
    harness = Harness(db_path)
    activities_before = harness.count("learning_activities")
    observations_before = harness.count("learning_observations")

    result = harness.dispatch(_svg_payload())

    assert harness.count("learning_activities") == activities_before
    assert harness.count("learning_observations") == observations_before
    view = harness.view(result)
    selection = view["document"]["uiSelection"]
    assert selection["activityEffect"] == "none"
    assert selection["masteryClaim"] == "none"
    serialized = json.dumps(view["document"], ensure_ascii=False)
    assert "mastered" not in serialized
    assert "validated" not in serialized
    assert "evidence" not in serialized.lower()


def test_unknown_presentation_fields_are_rejected_and_bad_visualization_degrades(
    db_path: Path,
) -> None:
    harness = Harness(db_path)

    with pytest.raises(ToolNotAllowed) as excinfo:
        harness.dispatch(
            _text_payload(visualization={"needed": False, "script": "alert(1)"}),
            key="bad-visualization-field",
        )
    assert excinfo.value.detail["field"] == "visualization.script"
    assert harness.count("artifacts") == 0

    direct = prepare_presentation(
        thread_id=harness.thread_id,
        db_path=db_path,
        arguments={
            "learningIntent": "text_fallback",
            "recommendedMedium": "text",
            "summaryMarkdown": "只有可读文字。",
            "visualization": {"needed": False, "script": "alert(1)"},
        },
        title="直接服务降级",
        expected_revision=harness.thread_revision,
    )
    assert direct.degraded is True
    assert direct.fallback_reason == "visualization:unknown_field"
    assert direct.document["visualization"] is None
    assert direct.document["reason"] == "visualization:unknown_field"

    svg = harness.dispatch(
        _svg_payload(
            visualization={
                "needed": False,
                "type": "inline_svg",
                "medium": "inline_svg",
                "genre": "树/层级",
                "rationale": "声明不需要图解但给了 SVG",
                "learningIntent": "理解区间收缩",
            }
        ),
        key="visualization-mismatch",
    )
    document = harness.view(svg)["document"]
    assert document["complexity"] == "static_card"
    assert document["degraded"] is True
    assert document["reason"] == "visualization:payload_mismatch"
    assert document["html"] == ""
    assert document["uiSelection"]["fallbackReason"] == "visualization:payload_mismatch"

    with pytest.raises(ToolNotAllowed) as missing:
        harness.dispatch({"title": "只有标题"}, key="title-only")
    assert missing.value.detail["field"] == "blocks"
