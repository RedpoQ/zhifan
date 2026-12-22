"""Learning UI expression selection from the unified projection (#1176).

What these cases hold down:

* seven learning intents each select one registered capability, and the
  renderer/mount/compute owner come from the registry entry rather than a
  second table or hard-coded availability list;
* the auditable record binds Activity, Objective, projection revision/stamp,
  selected capability, renderer, fallback chain, unmet requirements and the
  selection reason;
* unmet requirements and the fallback chain are recorded, not swallowed;
* a selection that would cross an Objective version, workspace revision,
  stamp, source content revision, Activity or thread is refused;
* Activity completion and Concept overlay state never become a mastery claim;
* the on-demand Skill publishes into a run-private skill directory with the
  six "when" rules, contains no executable code or capability list, and never
  enters the resident system prefix.
"""

from __future__ import annotations

import ast
import json
import stat
from pathlib import Path

import pytest

from app.services import learning_ui_selection as selection
from app.services.agent.prompt import build_system_prompt
from app.services.learning_ui_renderer import RENDERER_MOUNTS
from app.services.learning_workspace_projection import (
    build_learning_workspace_projection,
)
from app.services.visual_capability_routing import (
    DEFAULT_REGISTRY,
    REGISTRY_VERSION,
    capability_by_id,
)

SERVICES_ROOT = Path(__file__).resolve().parents[1] / "app" / "services"
SELECTION_MODULE = SERVICES_ROOT / "learning_ui_selection.py"
SKILL_MODULE = SERVICES_ROOT / "learning_ui_selection_skill.py"
SIX_WHEN_PHRASES = (
    "什么时候选 OpenUI",
    "什么时候选参数探索",
    "什么时候选受控 HTML",
    "什么时候选 SVG",
    "什么时候退回纯文字",
    "什么时候不要画图",
)


def _projection(
    *,
    revision: int = 3,
    objective_id: str = "objective-1",
    activity_status: str = "completed",
    overlay_state: str = "validated",
    activity_ids: tuple[str, ...] = ("activity-1",),
) -> dict[str, object]:
    workspace = {
        "id": "thread-1",
        "revision": revision,
        "title": "线性代数",
        "identity": {"id": "thread-1", "revision": revision},
        "problemStatement": "为什么特征值重要？",
        "mounts": {
            "objectiveVersionId": objective_id,
            "sources": [
                {
                    "documentId": "doc-1",
                    "learningUnitId": "unit-1",
                    "contentRevisionId": "content-rev-7",
                }
            ],
            "activities": {"checkpointCount": 1},
            "learningUnits": [],
        },
    }
    candidate = {
        "workspace": {"id": "thread-1", "revision": revision},
        "projectionVersion": "concept_candidate_projection_v1",
        "stamp": "sha256:candidates",
        "concepts": [
            {
                "id": "concept-1",
                "label": "特征值",
                "sources": [
                    {
                        "sourceType": "material",
                        "revision": 1,
                        "locator": {
                            "documentId": "doc-1",
                            "contentRevisionId": "content-rev-7",
                        },
                    }
                ],
            }
        ],
        "relations": [],
        "limitations": [],
    }
    overlay = {
        "workspace": {"id": "thread-1", "revision": revision},
        "projectionVersion": "concept_overlay_projection_v1",
        "stamp": "sha256:overlay",
        "objective": {
            "objectiveVersionId": objective_id,
            "available": True,
            "contentText": "理解特征值",
            "actionText": "解释定义",
            "basis": "objective_version",
        },
        "concepts": [
            {
                "conceptId": "concept-1",
                "state": overlay_state,
                "activities": [
                    {
                        "activityId": identifier,
                        "title": (
                            "解释特征值"
                            if identifier == "activity-1"
                            else "回顾特征向量"
                        ),
                        "activityKind": "explain",
                        "activityType": "concept_explanation",
                        "status": (
                            activity_status
                            if identifier == "activity-1"
                            else "active"
                        ),
                    }
                    for identifier in activity_ids
                ],
            }
        ],
        "limitations": [],
    }
    return build_learning_workspace_projection(
        workspace=workspace,
        source_state={
            "status": "bound",
            "source": {
                "documentId": "doc-1",
                "contentRevisionId": "content-rev-7",
            },
            "detail": None,
        },
        candidate_projection=candidate,
        overlay_projection=overlay,
    )


@pytest.mark.parametrize(
    ("intent", "capability_id", "renderer", "family"),
    [
        (
            selection.EXPRESSION_PLAIN,
            "openui.markdown",
            "openui",
            "openui_component",
        ),
        (
            selection.EXPRESSION_STEPS,
            "openui.steps",
            "openui",
            "openui_component",
        ),
        (
            selection.EXPRESSION_STRUCTURE,
            "mermaid.diagram",
            "static_svg",
            "mermaid_diagram",
        ),
        (
            selection.EXPRESSION_PARAMETER,
            "explainer.param_quadratic",
            "controlled_html",
            "explainer_template",
        ),
        (
            selection.EXPRESSION_CODE_TRACE,
            "openui.codeTrace",
            "openui",
            "openui_component",
        ),
        (
            selection.EXPRESSION_CONTROLLED_COMPLEX,
            "explainer.circuit_network",
            "controlled_html",
            "explainer_template",
        ),
        (
            selection.EXPRESSION_TEXT_FALLBACK,
            "text.markdown",
            "text",
            "text",
        ),
    ],
    ids=list(selection.SELECTION_INTENTS),
)
def test_each_learning_intent_selects_its_registered_capability(
    intent: str,
    capability_id: str,
    renderer: str,
    family: str,
) -> None:
    projection = _projection()
    record = selection.select_learning_ui(projection, intent)
    capability = capability_by_id(capability_id)
    assert capability is not None
    assert capability_id in {entry.id for entry in DEFAULT_REGISTRY}
    assert record.intent == intent
    assert record.expression_label == selection.EXPRESSION_REQUESTS[intent].label
    assert record.selected_capability == capability_id
    assert record.capability_family == family
    assert record.renderer == renderer
    assert record.renderer_mount == RENDERER_MOUNTS[renderer]
    assert record.compute_owner == capability.compute_owner
    assert record.safety_surface == capability.safety_surface
    assert record.interaction == capability.interaction
    assert record.registry_version == REGISTRY_VERSION
    assert record.projection.revision == 3
    assert record.projection.stamp == projection["stamp"]
    assert record.projection.workspace_id == "thread-1"
    assert record.objective.objective_version_id == "objective-1"
    assert record.activity is not None
    assert record.activity.activity_id == "activity-1"
    assert record.selection_reason
    assert record.reason_codes
    assert record.fallback_used is False
    assert record.fallback_chain == ()
    assert record.unmet_requirements == ()
    assert record.activity_effect == "none"
    assert record.mastery_claim == "none"


def test_selection_record_is_auditable_and_json_serializable() -> None:
    projection = _projection()
    record = selection.select_learning_ui(projection, selection.EXPRESSION_STEPS)
    document = record.document()
    required = {
        "activity",
        "objective",
        "projection",
        "selectedCapability",
        "renderer",
        "fallbackChain",
        "unmetRequirements",
        "selectionReason",
    }
    assert required <= set(document)
    assert document["projection"]["revision"] == projection["revision"]
    assert document["projection"]["stamp"] == projection["stamp"]
    assert document["projection"]["workspaceId"] == "thread-1"
    assert document["activity"]["activityId"] == "activity-1"
    assert document["objective"]["objectiveVersionId"] == "objective-1"
    assert document["selectedCapability"] == "openui.steps"
    assert document["renderer"] == "openui"
    assert document["rendererMount"] == RENDERER_MOUNTS["openui"]
    assert document["activityEffect"] == "none"
    assert document["masteryClaim"] == "none"
    assert document["readOnly"] is True
    assert document["sourceRevisionIds"] == ["content-rev-7"]
    assert json.loads(json.dumps(document, ensure_ascii=False)) == document


def test_unmet_requirements_are_recorded_when_no_capability_is_available() -> None:
    record = selection.select_learning_ui(
        _projection(),
        selection.EXPRESSION_STRUCTURE,
        available=frozenset(),
    )
    assert record.selected_capability is None
    assert record.renderer is None
    assert record.renderer_mount is None
    assert record.compute_owner is None
    assert record.fallback_used is True
    assert "capability_unavailable" in record.unmet_requirements
    assert "no_fallback_available" in record.unmet_requirements
    assert "no_capability_available" in record.reason_codes
    assert record.fallback_chain
    assert all(
        capability_by_id(item) is not None for item in record.fallback_chain
    )
    assert record.mastery_claim == "none"


def test_fallback_chain_is_recorded_from_registered_fallbacks() -> None:
    primary = capability_by_id("explainer.param_quadratic")
    assert primary is not None
    assert primary.fallback_ids == ("explainer.generic_relation", "openui.plot")
    record = selection.select_learning_ui(
        _projection(),
        selection.EXPRESSION_PARAMETER,
        available=frozenset({"explainer.generic_relation"}),
    )
    assert record.selected_capability == "explainer.generic_relation"
    assert record.renderer == "controlled_html"
    assert record.capability_family == "explainer_template"
    assert record.fallback_used is True
    assert record.unmet_requirements == ("capability_unavailable",)
    assert record.fallback_chain[:3] == (
        "explainer.param_quadratic",
        "explainer.generic_relation",
        "openui.plot",
    )
    assert "text.markdown" in record.fallback_chain
    assert "fallback_applied" in record.reason_codes
    assert record.selected_capability in record.fallback_chain


def test_availability_is_negotiated_by_the_registry() -> None:
    record = selection.select_learning_ui(
        _projection(),
        selection.EXPRESSION_PLAIN,
        available=frozenset({"does.not.exist"}),
    )
    assert record.selected_capability is None
    assert "unknown_available_ids_ignored" in record.reason_codes
    assert "capability_unavailable" in record.unmet_requirements


def test_cross_objective_and_cross_revision_selection_is_refused() -> None:
    projection = _projection()
    with pytest.raises(selection.LearningUISelectionError) as objective_error:
        selection.select_learning_ui(
            projection,
            selection.EXPRESSION_PLAIN,
            objective_version_id="objective-other",
        )
    assert objective_error.value.code == selection.ERROR_OBJECTIVE_MISMATCH
    with pytest.raises(selection.LearningUISelectionError) as revision_error:
        selection.select_learning_ui(
            projection,
            selection.EXPRESSION_PLAIN,
            expected_revision=4,
        )
    assert revision_error.value.code == selection.ERROR_REVISION_MISMATCH
    with pytest.raises(selection.LearningUISelectionError) as stamp_error:
        selection.select_learning_ui(
            projection,
            selection.EXPRESSION_PLAIN,
            expected_stamp="sha256:other",
        )
    assert stamp_error.value.code == selection.ERROR_REVISION_MISMATCH
    with pytest.raises(selection.LearningUISelectionError) as source_error:
        selection.select_learning_ui(
            projection,
            selection.EXPRESSION_PLAIN,
            source_revision_id="content-rev-other",
        )
    assert source_error.value.code == selection.ERROR_SOURCE_REVISION_MISMATCH
    accepted = selection.select_learning_ui(
        projection,
        selection.EXPRESSION_PLAIN,
        objective_version_id="objective-1",
        expected_revision=3,
        expected_stamp=projection["stamp"],
        source_revision_id="content-rev-7",
    )
    assert accepted.selected_capability == "openui.markdown"


def test_activity_outside_the_projection_is_refused() -> None:
    with pytest.raises(selection.LearningUISelectionError) as excinfo:
        selection.select_learning_ui(
            _projection(),
            selection.EXPRESSION_PLAIN,
            activity_id="activity-other",
        )
    assert excinfo.value.code == selection.ERROR_ACTIVITY_NOT_IN_PROJECTION


def test_multiple_projection_activities_require_an_explicit_activity_id() -> None:
    projection = _projection(activity_ids=("activity-1", "activity-2"))
    with pytest.raises(selection.LearningUISelectionError) as excinfo:
        selection.select_learning_ui(projection, selection.EXPRESSION_PLAIN)
    assert excinfo.value.code == selection.ERROR_ACTIVITY_AMBIGUOUS
    assert "activity-1" in str(excinfo.value)
    assert "activity-2" in str(excinfo.value)
    chosen = selection.select_learning_ui(
        projection,
        selection.EXPRESSION_PLAIN,
        activity_id="activity-2",
    )
    assert chosen.activity is not None
    assert chosen.activity.activity_id == "activity-2"
    assert chosen.activity.title == "回顾特征向量"


def test_thread_entry_reads_the_public_projection_reader(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    calls: list[tuple[str, object]] = []

    def fake_reader(thread_id: str, *, db_path: object) -> dict[str, object]:
        calls.append((thread_id, db_path))
        return _projection()

    monkeypatch.setattr(selection, "read_learning_workspace_projection", fake_reader)
    db_path = tmp_path / "zhifan.sqlite3"
    record = selection.select_learning_ui_for_thread(
        "thread-1",
        selection.EXPRESSION_STEPS,
        db_path=db_path,
    )
    assert calls == [("thread-1", db_path)]
    assert record.projection.workspace_id == "thread-1"


def test_thread_entry_refuses_a_projection_from_another_thread(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(
        selection,
        "read_learning_workspace_projection",
        lambda thread_id, *, db_path: _projection(),
    )
    with pytest.raises(selection.LearningUISelectionError) as excinfo:
        selection.select_learning_ui_for_thread(
            "thread-other",
            selection.EXPRESSION_STEPS,
            db_path=tmp_path / "zhifan.sqlite3",
        )
    assert excinfo.value.code == selection.ERROR_THREAD_MISMATCH


def test_only_the_unified_read_only_projection_is_consumed() -> None:
    projection = _projection()
    with pytest.raises(selection.LearningUISelectionError) as version_error:
        selection.select_learning_ui(
            {**projection, "projectionVersion": "another_projection_v1"},
            selection.EXPRESSION_PLAIN,
        )
    assert version_error.value.code == selection.ERROR_UNSUPPORTED_PROJECTION
    with pytest.raises(selection.LearningUISelectionError) as readonly_error:
        selection.select_learning_ui(
            {**projection, "readOnly": False},
            selection.EXPRESSION_PLAIN,
        )
    assert readonly_error.value.code == selection.ERROR_INVALID_PROJECTION
    with pytest.raises(selection.LearningUISelectionError) as intent_error:
        selection.select_learning_ui(projection, "draw_anything")
    assert intent_error.value.code == selection.ERROR_INVALID_INTENT


def test_activity_completion_and_overlay_state_are_not_mastery() -> None:
    record = selection.select_learning_ui(
        _projection(activity_status="completed", overlay_state="mastered"),
        selection.EXPRESSION_PLAIN,
    )
    assert record.activity is not None
    assert record.activity.status == "completed"
    assert record.activity_effect == "none"
    assert record.mastery_claim == "none"
    serialized = json.dumps(record.document(), ensure_ascii=False)
    assert "mastered" not in serialized
    assert "validated" not in serialized


def test_skill_publishes_into_a_run_private_directory(tmp_path: Path) -> None:
    run_home = tmp_path / "homes" / "run-1"
    run_skills = run_home / "skills"
    run_skills.mkdir(mode=0o700, parents=True)
    skill_id = selection.publish(run_skills)
    assert skill_id == selection.SKILL_ID == "learning-ui-selection"
    path = run_skills / f"{skill_id}.md"
    assert path.is_file()
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert stat.S_IMODE(run_skills.stat().st_mode) == 0o700
    text = path.read_text(encoding="utf-8")
    assert text.startswith(
        f"---\nname: {skill_id}\ndescription: {selection.SKILL_SUMMARY}\n---\n"
    )
    guidance = selection.render_learning_ui_selection_guidance()
    assert guidance in text
    for phrase in SIX_WHEN_PHRASES:
        assert phrase in text


def test_skill_body_carries_no_code_or_capability_id_list() -> None:
    guidance = selection.render_learning_ui_selection_guidance()
    for token in (
        "```",
        "<script",
        "<svg",
        "sqlite",
        "INSERT ",
        "UPDATE ",
        "def ",
        "import ",
        "render_",
        "write_private_text",
    ):
        assert token not in guidance
    for capability in DEFAULT_REGISTRY:
        assert capability.id not in guidance


def test_skill_and_selection_own_no_computation_rendering_or_storage() -> None:
    forbidden_modules = {
        "sqlite3",
        "subprocess",
        "app.storage",
    }
    forbidden_import_fragments = (
        "templates",
        "svg_visualization",
        "artifact_service",
        "activity_service",
        "observation",
        "explainer_demo_script",
    )
    forbidden_calls = {
        "connect",
        "execute",
        "open",
        "write_text",
        "write_bytes",
        "record_observation",
        "start_activity",
        "complete_activity",
        "create_artifact",
        "VisualCapability",
    }
    for path in (SELECTION_MODULE, SKILL_MODULE):
        source = path.read_text(encoding="utf-8")
        assert "DEFAULT_CAPABILITIES" not in source
        tree = ast.parse(source)
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert alias.name not in forbidden_modules, alias.name
                    assert not alias.name.startswith("app.storage.")
                    assert not any(
                        fragment in alias.name
                        for fragment in forbidden_import_fragments
                    ), alias.name
            elif isinstance(node, ast.ImportFrom):
                module = node.module or ""
                assert module not in forbidden_modules, module
                assert not module.startswith("app.storage.")
                assert not any(
                    fragment in module for fragment in forbidden_import_fragments
                ), module
            elif isinstance(node, ast.Call):
                name = None
                if isinstance(node.func, ast.Name):
                    name = node.func.id
                elif isinstance(node.func, ast.Attribute):
                    name = node.func.attr
                assert name not in forbidden_calls, f"{path.name}: {name}"
    selection_tree = ast.parse(SELECTION_MODULE.read_text(encoding="utf-8"))
    called = {
        node.func.id
        for node in ast.walk(selection_tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
    }
    assert "route_visual" in called
    assert "capability_by_id" in called
    assert "read_learning_workspace_projection" in called


def test_skill_guidance_never_enters_the_resident_prefix() -> None:
    prefix = build_system_prompt()
    guidance = selection.render_learning_ui_selection_guidance()
    assert selection.SKILL_ID not in prefix
    assert guidance not in prefix
    assert "什么时候选 OpenUI" not in prefix
