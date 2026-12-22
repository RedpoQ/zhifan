"""One renderer model for OpenUI, controlled HTML, static SVG and text (#1175).

What these cases hold down, and why each one exists:

* the family→renderer join is total over the registry's families and every
  renderer kind is reachable, so a family the registry grew without a renderer
  fails here instead of rendering a blank card;
* the four renderers share **one** identity: activity, Objective, artifact,
  revision, provenance and learner action are the same values on every
  selection, and the selections of one activity differ only in their renderer;
* a renderer switch mints nothing. The document has no field a learning record
  could be written into, ``activityEffect`` is ``none`` on every path, and the
  module imports no owner that could create or complete anything;
* a renderer that failed cannot complete the activity either: the failed rung,
  the exhausted chain and the text fallback all still say ``none``;
* degradation keeps the whole chain, with each rung's own reason, instead of
  collapsing to one word;
* a restore names artifact, revision, renderer and provenance mismatches and
  keeps the old artifact's own renderer — an artifact a newer revision replaced
  stays readable rather than being degraded to text;
* the text fallback is ``explainer_fallback``'s blocks and completeness verdict,
  passed through verbatim, so this module owns no second completeness rule;
* the trace is the runtime trace plus renderer facts, and the closed document
  carries no markup, so the HTML renderer stays one artifact protocol;
* the frontend vocabulary is the backend's, checked against the TypeScript file.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path
from typing import Any

import pytest

from app.services import (
    artifact_sources,
    explainer_fallback,
    learning_ui_contract as contract,
    learning_ui_renderer as renderer,
    learning_ui_runtime as runtime,
    visual_capability_routing as registry,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
MODULE_PATH = REPO_ROOT / "backend" / "app" / "services" / "learning_ui_renderer.py"
FRONTEND_PATH = (
    REPO_ROOT / "frontend" / "src" / "lib" / "workspace" / "renderer-fallback.ts"
)
NOT_RECORDS = frozenset(
    {"learnerFact", "observationId", "completed", "evidence", "activityStatus"}
)
MARKUP_KEYS = frozenset({"html", "svg", "css", "script", "srcDoc"})
WRITE_ATTRIBUTES = frozenset(
    {"create_activity", "start_activity", "complete_activity", "record_observation"}
)


def _identity(provenance: tuple[renderer.SourceProvenance, ...] | None = None):
    return renderer.RendererIdentity(
        activity=contract.ActivityIdentity(
            activity_id="act_1", activity_kind="reading", objective_id="obj_1"
        ),
        revision=contract.RevisionBinding(artifact_id="art_1", revision=3),
        learner_action=contract.LearnerAction(
            action=contract.SUBMIT_ACTION,
            component_id="answer_1",
            component_schema_ref=contract.ANSWER_SCHEMA_REF,
            submission_owner=contract.SUBMISSION_OWNER,
            submission_entry=contract.SUBMISSION_ENTRY,
        ),
        provenance=(
            renderer.read_sources(
                [
                    {"kind": "study_thread", "id": "thread_1"},
                    {
                        "kind": "learning_unit",
                        "id": "unit_1",
                        "documentId": "doc_1",
                        "contentRevisionId": "rev_1",
                    },
                ]
            )
            if provenance is None
            else provenance
        ),
    )


def _text(complete: bool = True):
    if complete:
        return renderer.text_fallback(
            "二次函数开口向上，顶点在原点。",
            ["a>0 时开口向上", "顶点在原点"],
            required_concepts=["开口向上", "顶点"],
        )
    return renderer.text_fallback(
        "这条讲解只说了开口向下。",
        ["a<0 时开口向下"],
        required_concepts=["开口向上", "顶点"],
    )


CHAIN = (
    "explainer.param_quadratic",
    "explainer.static_svg",
    "explainer.steps",
    "text.markdown",
)


def test_family_renderer_join_is_total_and_every_kind_is_reachable() -> None:
    assert set(renderer.FAMILY_RENDERERS) == registry.FAMILIES
    assert set(renderer.FAMILY_RENDERERS.values()) == set(renderer.RENDERER_KINDS)
    for capability in registry.DEFAULT_REGISTRY:
        assert renderer.renderer_for_capability(capability.id) == (
            renderer.FAMILY_RENDERERS[capability.family]
        )
    with pytest.raises(ValueError):
        renderer.renderer_for_family("not_a_family")
    with pytest.raises(ValueError):
        renderer.renderer_for_capability("explainer.missing")


def test_a_join_with_a_hole_on_either_side_is_refused() -> None:
    complete = dict(renderer.FAMILY_RENDERERS)
    missing = dict(complete)
    missing.pop("text")
    with pytest.raises(ValueError):
        renderer.validate_family_renderers(missing)
    unknown_renderer = {**complete, "text": "bitmap"}
    with pytest.raises(ValueError):
        renderer.validate_family_renderers(unknown_renderer)
    with pytest.raises(ValueError):
        renderer.validate_family_renderers({**complete, "not_a_family": "text"})
    unreachable = dict(complete)
    unreachable["static_svg"] = renderer.TEXT_RENDERER
    unreachable["mermaid_diagram"] = renderer.TEXT_RENDERER
    with pytest.raises(ValueError):
        renderer.validate_family_renderers(unreachable)


def test_four_renderers_share_one_identity_source_and_fallback_contract() -> None:
    identity = _identity()
    selections = {
        "openui": renderer.select_renderer(
            identity, chain=("openui.plot", "text.markdown"), text=_text()
        ),
        "controlled_html": renderer.select_renderer(
            identity, chain=("explainer.param_quadratic", "text.markdown"), text=_text()
        ),
        "static_svg": renderer.select_renderer(
            identity, chain=("explainer.static_svg", "text.markdown"), text=_text()
        ),
        "text": renderer.select_renderer(
            identity, chain=("text.markdown",), text=_text()
        ),
    }
    assert {kind: selection.renderer for kind, selection in selections.items()} == {
        kind: kind for kind in selections
    }

    documents = {kind: selection.document() for kind, selection in selections.items()}
    for kind, document in documents.items():
        assert selection_identity(document) == selection_identity(documents["openui"])
        assert document["activityEffect"] == renderer.ACTIVITY_EFFECT
        assert document["provenance"] == [
            {
                "kind": "study_thread",
                "id": "thread_1",
                "documentId": None,
                "contentRevisionId": None,
            },
            {
                "kind": "learning_unit",
                "id": "unit_1",
                "documentId": "doc_1",
                "contentRevisionId": "rev_1",
            },
        ]
        assert document["fallback"] is None or document["fallback"]["reason"] in (
            renderer.RENDERER_FALLBACK_REASONS
        )
        assert document["trace"]["activityId"] == "act_1"
        assert document["trace"]["artifactId"] == "art_1"
        assert document["trace"]["contractRevision"] == 3
        assert selections[kind].identity is identity


def selection_identity(document: dict[str, Any]) -> tuple[Any, ...]:
    return (
        document["activity"],
        document["revision"],
        document["learnerAction"],
        document["provenance"],
        document["trace"]["activityId"],
        document["trace"]["artifactId"],
        document["trace"]["contractRevision"],
    )


def test_switching_renderer_mints_no_activity_and_no_observation() -> None:
    identity = _identity()
    first = renderer.select_renderer(
        identity, chain=("openui.plot", "text.markdown"), text=_text()
    )
    second = renderer.select_renderer(
        identity,
        chain=("openui.plot", "text.markdown"),
        available=frozenset({renderer.TEXT_RENDERER}),
        text=_text(),
    )
    third = renderer.select_renderer(
        identity,
        chain=("openui.plot", "text.markdown"),
        failed=frozenset({renderer.OPENUI_RENDERER}),
        text=_text(),
    )
    assert {first.renderer, second.renderer, third.renderer} == {
        renderer.OPENUI_RENDERER,
        renderer.TEXT_RENDERER,
    }
    assert first.identity.record_keys() == second.identity.record_keys()
    assert second.identity.record_keys() == third.identity.record_keys()
    for selection in (first, second, third):
        document = selection.document()
        assert not NOT_RECORDS & set(document)
        assert selection.trace.activity_id == identity.activity.activity_id
        assert selection.trace.artifact_id == identity.revision.artifact_id
        assert selection.trace.contract_revision == identity.revision.revision
    assert renderer_imports() == frozenset()
    assert renderer_write_attributes() == frozenset()


def renderer_imports() -> frozenset[str]:
    forbidden = {
        "app.storage.database",
        "app.storage.repositories",
        "app.services.activity_service",
        "app.services.artifact_service",
        "app.services.artifact_revision_service",
    }
    found: set[str] = set()
    for node in ast.walk(ast.parse(MODULE_PATH.read_text(encoding="utf-8"))):
        names = imported_modules(node)
        found.update(forbidden & names)
    return frozenset(found)


def imported_modules(node: ast.AST) -> set[str]:
    if isinstance(node, ast.Import):
        return {alias.name for alias in node.names}
    if isinstance(node, ast.ImportFrom):
        return {f"{node.module}.{alias.name}" for alias in node.names} | {
            str(node.module)
        }
    return set()


def renderer_write_attributes() -> frozenset[str]:
    found: set[str] = set()
    for node in ast.walk(ast.parse(MODULE_PATH.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Attribute):
            found.add(node.attr)
        if isinstance(node, ast.FunctionDef):
            found.add(node.name)
    return frozenset(found & WRITE_ATTRIBUTES)


def test_a_failed_renderer_cannot_complete_the_activity() -> None:
    identity = _identity()
    chain = ("explainer.param_quadratic", "explainer.steps", "text.markdown")
    selections = (
        renderer.select_renderer(
            identity,
            chain=chain,
            failed=frozenset({renderer.CONTROLLED_HTML_RENDERER}),
            text=_text(),
        ),
        renderer.select_renderer(
            identity, chain=chain, available=frozenset(), text=_text()
        ),
        renderer.select_renderer(
            identity,
            chain=("text.markdown",),
            failed=frozenset({renderer.TEXT_RENDERER}),
        ),
        renderer.select_renderer(
            identity, chain=("text.markdown",), text=_text(complete=False)
        ),
    )
    for selection in selections:
        document = selection.document()
        assert document["activityEffect"] == renderer.ACTIVITY_EFFECT
        assert not NOT_RECORDS & set(document)
        assert "completed" not in str(document["activityEffect"])


def test_degradation_keeps_the_whole_chain_with_each_rung_its_own_reason() -> None:
    selection = renderer.select_renderer(
        _identity(),
        chain=CHAIN,
        available=frozenset({renderer.TEXT_RENDERER}),
        text=_text(),
        capability_reason="capability:capability_unavailable",
    )
    assert selection.renderer == renderer.TEXT_RENDERER
    assert [step.capability_id for step in selection.steps] == list(CHAIN)
    assert [step.status for step in selection.steps] == ["skipped"] * 3 + ["selected"]
    assert {step.reason for step in selection.steps[:-1]} == {
        renderer.RENDERER_UNAVAILABLE
    }
    assert selection.fallback is not None
    assert selection.fallback.reason == renderer.RENDERER_UNAVAILABLE
    assert selection.fallback.capability_reason == "capability:capability_unavailable"
    assert selection.trace_document()["rendererChain"] == [
        "controlled_html",
        "static_svg",
        "controlled_html",
        "text",
    ]
    assert selection.trace_document()["fallbackChain"] == list(CHAIN)


def test_a_failed_renderer_is_a_renderer_fact_not_a_capability_gap() -> None:
    selection = renderer.select_renderer(
        _identity(),
        chain=CHAIN,
        failed=frozenset(
            {renderer.CONTROLLED_HTML_RENDERER, renderer.STATIC_SVG_RENDERER}
        ),
        text=_text(),
    )
    assert selection.renderer == renderer.TEXT_RENDERER
    assert [step.reason for step in selection.steps[:2]] == [
        renderer.RENDERER_FAILED,
        renderer.RENDERER_FAILED,
    ]
    assert selection.fallback is not None
    assert selection.fallback.reason == renderer.RENDERER_FAILED


def test_nothing_renderable_is_named_rather_than_raised() -> None:
    selection = renderer.select_renderer(
        _identity(), chain=CHAIN, available=frozenset()
    )
    assert selection.renderer is None
    assert selection.capability_id is None
    assert selection.fallback is not None
    assert selection.fallback.reason == renderer.NOTHING_RENDERS
    assert selection.document()["renderer"] is None
    assert selection.document()["activityEffect"] == renderer.ACTIVITY_EFFECT


def test_the_contracts_own_text_capability_is_the_last_rung() -> None:
    selection = renderer.select_renderer(
        _identity(),
        chain=("openui.plot",),
        available=frozenset({renderer.TEXT_RENDERER}),
        text=_text(),
    )
    assert [step.capability_id for step in selection.steps] == [
        "openui.plot",
        contract.TEXT_FALLBACK_ID,
    ]
    assert selection.renderer == renderer.TEXT_RENDERER
    with pytest.raises(ValueError):
        renderer.select_renderer(_identity(), chain=(), text=_text())
    with pytest.raises(ValueError):
        renderer.select_renderer(_identity(), chain=("openui.missing",), text=_text())


def test_restore_names_each_mismatch_and_keeps_the_old_artifact() -> None:
    identity = _identity()
    selection = renderer.select_renderer(
        identity, chain=("explainer.param_quadratic", "text.markdown"), text=_text()
    )
    matching = renderer.RendererSnapshot(
        artifact_id="art_1",
        revision=3,
        renderer=renderer.CONTROLLED_HTML_RENDERER,
        provenance=identity.provenance,
    )
    restored = renderer.restore_renderer(selection, matching)
    assert restored.reason is None
    assert restored.read_only is False

    older = renderer.RendererSnapshot(
        artifact_id="art_1",
        revision=2,
        renderer=renderer.STATIC_SVG_RENDERER,
        provenance=identity.provenance,
    )
    moved = renderer.restore_renderer(selection, older)
    assert moved.reason == "revision-mismatch"
    assert moved.read_only is True
    assert (moved.artifact_id, moved.revision, moved.renderer) == (
        "art_1",
        2,
        renderer.STATIC_SVG_RENDERER,
    )
    document = moved.document()
    assert document["renderer"] == renderer.STATIC_SVG_RENDERER
    assert document["provenance"] == [entry.document() for entry in identity.provenance]

    other = renderer.restore_renderer(
        selection,
        renderer.RendererSnapshot(
            artifact_id="art_2",
            revision=3,
            renderer=renderer.OPENUI_RENDERER,
            provenance=identity.provenance,
        ),
    )
    assert other.reason == "artifact-mismatch"
    assert other.artifact_id == "art_2"
    assert other.document()["readOnly"] is True

    other_renderer = renderer.restore_renderer(
        selection,
        renderer.RendererSnapshot(
            artifact_id="art_1",
            revision=3,
            renderer=renderer.OPENUI_RENDERER,
            provenance=identity.provenance,
        ),
    )
    assert other_renderer.reason == "renderer-mismatch"
    assert other_renderer.renderer == renderer.OPENUI_RENDERER

    other_source = renderer.restore_renderer(
        selection,
        renderer.RendererSnapshot(
            artifact_id="art_1",
            revision=3,
            renderer=renderer.CONTROLLED_HTML_RENDERER,
            provenance=(),
        ),
    )
    assert other_source.reason == "provenance-mismatch"
    assert other_source.read_only is True


def test_text_fallback_uses_the_owners_blocks_and_completeness_verdict() -> None:
    complete = _text()
    assert [dict(block) for block in complete.blocks] == (
        explainer_fallback.build_fallback_blocks(
            "二次函数开口向上，顶点在原点。",
            ["a>0 时开口向上", "顶点在原点"],
            text_alternative=None,
        )
    )
    assert complete.complete is True
    selection = renderer.select_renderer(
        _identity(), chain=("text.markdown",), text=complete
    )
    assert selection.degraded is False
    assert selection.document()["text"]["complete"] is True
    assert selection.document()["activity"]["objectiveId"] == "obj_1"

    incomplete = _text(complete=False)
    weak = renderer.select_renderer(
        _identity(), chain=("text.markdown",), text=incomplete
    )
    assert weak.degraded is True
    assert weak.fallback is not None
    assert weak.fallback.reason == "text-incomplete"
    assert weak.fallback.diagnostic == incomplete.diagnostic
    assert weak.document()["text"]["missingConcepts"] == incomplete.completeness[
        "missingConcepts"
    ]
    assert incomplete.complete is False


def test_text_fallback_refuses_to_measure_nothing() -> None:
    with pytest.raises(ValueError):
        renderer.text_fallback("只有摘要。", ["一步"])
    measured = renderer.text_fallback(
        "只有摘要。", ["一步"], text_alternative="只有摘要。一步"
    )
    assert measured.completeness["threshold"] == (
        explainer_fallback.FALLBACK_COMPLETENESS_THRESHOLD
    )
    assert measured.completeness["textAlternative"] == "只有摘要。一步"


def test_provenance_accepts_exactly_the_source_owners_identity_entries() -> None:
    owned = artifact_sources.identity_sources(
        thread_id="thread_1",
        learning_unit_id="unit_1",
        document_id="doc_1",
        content_revision_id="rev_1",
    )
    read = renderer.read_sources(owned)
    assert [
        (entry.kind, entry.source_id, entry.document_id, entry.content_revision_id)
        for entry in read
    ] == [
        ("study_thread", "thread_1", None, None),
        ("learning_unit", "unit_1", "doc_1", "rev_1"),
    ]
    assert renderer.read_sources(None) == ()
    assert renderer.read_sources([]) == ()
    with pytest.raises(ValueError):
        renderer.read_sources([{"kind": "chunk", "id": "chunk_1", "excerpt": "…"}])
    with pytest.raises(ValueError):
        renderer.read_sources([{"kind": "study_thread", "id": "thread_1", "extra": 1}])
    with pytest.raises(ValueError):
        renderer.read_sources(
            [
                {"kind": "study_thread", "id": "thread_1"},
                {"kind": "study_thread", "id": "thread_1"},
            ]
        )


def test_trace_is_the_runtime_trace_with_renderer_facts_beside_it() -> None:
    selection = renderer.select_renderer(
        _identity(),
        chain=CHAIN,
        available=frozenset({renderer.TEXT_RENDERER}),
        text=_text(),
        state_revision=7,
        fault="contract-revision-mismatch",
    )
    document = selection.trace_document()
    assert set(runtime.TRACE_DOCUMENT_KEYS) <= set(document)
    for key, value in selection.trace.to_document().items():
        assert document[key] == value
    assert set(renderer.TRACE_RENDERER_KEYS) <= set(document)
    assert document["fault"] == "contract-revision-mismatch"
    assert document["stateRevision"] == 7
    with pytest.raises(runtime.LearningUIRuntimeError):
        renderer.select_renderer(
            _identity(), chain=CHAIN, text=_text(), fault="renderer-exploded"
        )


def test_the_selection_document_is_closed_and_carries_no_markup() -> None:
    selection = renderer.select_renderer(
        _identity(),
        chain=CHAIN,
        available=frozenset({renderer.TEXT_RENDERER}),
        text=_text(),
    )
    document = selection.document()
    assert set(document) == set(renderer.SELECTION_DOCUMENT_KEYS)
    assert not MARKUP_KEYS & set(document)
    for step in document["steps"]:
        assert set(step) == {"renderer", "capabilityId", "status", "reason"}
    assert set(document["fallback"]) == {"reason", "capabilityReason", "diagnostic"}


def frontend_vocabulary(name: str) -> tuple[str, ...]:
    source = FRONTEND_PATH.read_text(encoding="utf-8")
    block = re.search(
        rf"export const {name} = \[(?P<body>.*?)\] as const", source, re.DOTALL
    )
    assert block is not None, f"renderer-fallback.ts must declare {name}"
    return tuple(re.findall(r"'([^']+)'", block.group("body")))


def test_frontend_renderer_vocabulary_is_the_backends() -> None:
    assert frontend_vocabulary("RENDERER_KINDS") == renderer.RENDERER_KINDS
    assert (
        frontend_vocabulary("RENDERER_FALLBACK_REASONS")
        == renderer.RENDERER_FALLBACK_REASONS
    )
