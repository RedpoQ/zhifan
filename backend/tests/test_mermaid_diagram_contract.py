"""Offline contract and routing tests for the controlled Mermaid diagram."""

from __future__ import annotations

from pathlib import Path

import pytest

from app.services.mermaid_diagram_contract import (
    MAX_EDGES,
    MAX_LABEL_LENGTH,
    MAX_LAYOUT_WORK,
    MAX_NODES,
    MAX_OUTPUT_LENGTH,
    MAX_SOURCE_LENGTH,
    SCHEMA_REF,
    VALIDATION_ERROR_CODES,
    MermaidDiagramError,
    mermaid_text_alternative,
    validate_mermaid_diagram,
)
from app.services.visual_capability_routing import (
    DEFAULT_REGISTRY,
    VisualRequest,
    capability_by_id,
    resolve_schema_ref,
    route_visual,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
FRONTEND_CONTRACT = (
    REPO_ROOT / "frontend" / "src" / "lib" / "workspace" / "mermaid" / "contract.ts"
)
FRONTEND_COMPONENT = (
    REPO_ROOT
    / "frontend"
    / "src"
    / "components"
    / "workspace-host"
    / "mermaid"
    / "MermaidDiagramBlock.tsx"
)


def test_valid_flowchart_is_canonicalized_and_counted_deterministically() -> None:
    source = "flowchart TD\r\n  A[开始] --> B{判断}\r\n  B -->|是| C[结束]\r\n\r\n"
    first = validate_mermaid_diagram(source)
    second = validate_mermaid_diagram(source)
    assert first == second
    assert first.source == "flowchart TD\n  A[开始] --> B{判断}\n  B -->|是| C[结束]\n"
    assert first.diagram_type == "flowchart"
    assert first.node_count == 3
    assert first.edge_count == 2
    assert first.text_alternative == first.source.strip()


def test_valid_sequence_diagram_is_counted_and_canonical() -> None:
    source = (
        "sequenceDiagram\n"
        "  participant A as 用户\n"
        "  participant B as 系统\n"
        "  A->>B: 请求\n"
        "  B-->>A: 响应\n"
    )
    diagram = validate_mermaid_diagram(source)
    assert diagram.diagram_type == "sequence"
    assert diagram.node_count == 2
    assert diagram.edge_count == 2
    assert diagram.source == source


@pytest.mark.parametrize(
    ("source", "code"),
    (
        ("", "empty_source"),
        ("   \n\t", "empty_source"),
        ("x" * (MAX_SOURCE_LENGTH + 1), "source_too_long"),
        ("flowchart TD\nA-->B\x00", "control_character"),
        (
            "%%{init: {\"securityLevel\":\"loose\"}}%%\nflowchart TD\nA-->B\n",
            "directive_not_allowed",
        ),
        (
            "---\nconfig:\n  securityLevel: loose\n---\nflowchart TD\nA-->B\n",
            "frontmatter_not_allowed",
        ),
        (
            "flowchart TD\nA-->B\nclick A \"https://evil.example/x\"\n",
            "external_url_not_allowed",
        ),
        (
            "flowchart TD\nA-->B\nclick A callback\n",
            "link_not_allowed",
        ),
        (
            "flowchart TD\nA[<img src=x onerror=alert(1)>] --> B\n",
            "markup_not_allowed",
        ),
        (
            "flowchart TD\nA[url(https://evil.example/font.woff)] --> B\n",
            "external_url_not_allowed",
        ),
        (
            "flowchart TD\nA[data:text/html,<b>x</b>] --> B\n",
            "external_url_not_allowed",
        ),
        (
            "flowchart TD\nA-->B\nsecurityLevel: loose\n",
            "dangerous_config_not_allowed",
        ),
        ("pie title X\n", "unsupported_diagram_type"),
        ("flowchart TD\nA -->\n", "unsupported_statement"),
        ("sequenceDiagram\nA->>B without colon\n", "unsupported_statement"),
        ("flowchart TD\nA-->B\nlinkStyle default stroke:red\n", "link_not_allowed"),
        ("flowchart TD\nA--B\n", "unsupported_statement"),
        ("flowchart TD\nA==B\n", "unsupported_statement"),
        ("flowchart TD\nA<--B\n", "unsupported_statement"),
        ("flowchart TD\nA[] --> B\n", "unsupported_statement"),
        ('flowchart TD\nA[""] --> B\n', "unsupported_statement"),
        ("flowchart TD\nA[a|b] --> B\n", "unsupported_statement"),
        ('flowchart TD\nA[a"b] --> B\n', "unsupported_statement"),
        ("flowchart TD\nA[a(b] --> B\n", "unsupported_statement"),
        (
            "sequenceDiagram\nparticipant A\nloop L\nelse X\nA->>A: x\nend\n",
            "unsupported_statement",
        ),
        (
            "sequenceDiagram\nparticipant A\nalt X\nand Y\nA->>A: x\nend\n",
            "unsupported_statement",
        ),
        (
            "sequenceDiagram\nparticipant A\ncritical X\nelse Y\nA->>A: x\nend\n",
            "unsupported_statement",
        ),
    ),
)
def test_invalid_sources_are_rejected_with_explicit_diagnostics(
    source: str, code: str
) -> None:
    with pytest.raises(MermaidDiagramError) as excinfo:
        validate_mermaid_diagram(source)
    assert excinfo.value.code == code


def test_controlled_statements_accepted_by_contract_render_in_renderer_subset() -> None:
    for source in (
        "flowchart TD\nA<-->B\n",
        "flowchart TD\nA---B\n",
        "flowchart TD\nA-.->B\n",
        "flowchart TD\nA==>B\n",
        "flowchart TD\nA--oB\n",
        "flowchart TD\nA--xB\n",
        "flowchart TD\nA~~~B\n",
        'flowchart TD\nA["a|b(c)"] --> B\n',
        "sequenceDiagram\nparticipant A\nalt X\nA->>A: x\nelse Y\nA->>A: y\nend\n",
        "sequenceDiagram\nparticipant A\npar X\nA->>A: x\nand Y\nA->>A: y\nend\n",
        "sequenceDiagram\nparticipant A\ncritical X\nA->>A: x\noption Y\nA->>A: y\nend\n",
    ):
        diagram = validate_mermaid_diagram(source)
        assert diagram.source == source


def test_validation_error_codes_are_stable_and_mirrored_by_frontend() -> None:
    contract = FRONTEND_CONTRACT.read_text(encoding="utf-8")
    for code in VALIDATION_ERROR_CODES:
        assert f"'{code}'" in contract
    assert len(VALIDATION_ERROR_CODES) == 18


def test_node_and_edge_and_label_limits_are_enforced() -> None:
    chain = "flowchart TD\n" + "\n".join(
        f"N{index} --> N{index + 1}" for index in range(MAX_NODES)
    )
    with pytest.raises(MermaidDiagramError) as node_error:
        validate_mermaid_diagram(chain)
    assert node_error.value.code == "node_limit_exceeded"

    edges = "flowchart TD\n" + "\n".join(
        "A --> B" for _ in range(MAX_EDGES + 1)
    )
    with pytest.raises(MermaidDiagramError) as edge_error:
        validate_mermaid_diagram(edges)
    assert edge_error.value.code == "edge_limit_exceeded"

    long_label = "x" * (MAX_LABEL_LENGTH + 1)
    with pytest.raises(MermaidDiagramError) as label_error:
        validate_mermaid_diagram(f"flowchart TD\nA[{long_label}] --> B\n")
    assert label_error.value.code == "label_too_long"


def test_sequence_depth_and_participant_limits_are_enforced() -> None:
    deep = "sequenceDiagram\nparticipant A\n" + "loop 深层\n" * 9 + "A->>A: hi\n" + "end\n" * 9
    with pytest.raises(MermaidDiagramError) as excinfo:
        validate_mermaid_diagram(deep)
    assert excinfo.value.code == "depth_limit_exceeded"

    participants = "sequenceDiagram\n" + "\n".join(
        f"participant P{index}" for index in range(MAX_NODES + 1)
    )
    with pytest.raises(MermaidDiagramError) as participant_error:
        validate_mermaid_diagram(participants)
    assert participant_error.value.code == "node_limit_exceeded"


def test_text_alternative_is_bounded_and_non_string_is_empty() -> None:
    assert mermaid_text_alternative(None) == ""
    assert mermaid_text_alternative(42) == ""
    oversized = "x" * (MAX_SOURCE_LENGTH + 50)
    assert len(mermaid_text_alternative(oversized)) == MAX_SOURCE_LENGTH


def test_registry_registers_mermaid_capability_and_schema_ref() -> None:
    capability = capability_by_id("mermaid.diagram")
    assert capability is not None
    assert len(DEFAULT_REGISTRY) == 26
    assert capability.family == "mermaid_diagram"
    assert capability.schema_ref == SCHEMA_REF
    assert capability.needs == (
        "flowchart_diagram",
        "sequence_diagram",
        "relationship_diagram",
    )
    assert capability.fallback_ids == (
        "openui.diagram",
        "explainer.static_svg",
        "explainer.steps",
        "openui.markdown",
    )
    target = resolve_schema_ref(capability.schema_ref)
    assert target.validators[0].module == "app.services.mermaid_diagram_contract"
    assert target.validators[0].attribute == "validate_mermaid_diagram"


def test_mermaid_routes_by_explicit_need_and_falls_back_deterministically() -> None:
    selected = route_visual(VisualRequest(need="flowchart_diagram"))
    assert selected.capability_id == "mermaid.diagram"
    assert selected.fallback_used is False
    assert selected.family == "mermaid_diagram"
    assert route_visual(VisualRequest(need="sequence_diagram")).capability_id == (
        "mermaid.diagram"
    )
    assert route_visual(VisualRequest(need="relationship_diagram")).capability_id == (
        "mermaid.diagram"
    )

    without_mermaid = frozenset(
        {
            "openui.diagram",
            "explainer.static_svg",
            "explainer.steps",
            "openui.markdown",
            "text.markdown",
        }
    )
    degraded = route_visual(
        VisualRequest(
            need="flowchart_diagram",
            available=without_mermaid,
            preferred=("openui.diagram",),
        )
    )
    assert degraded.fallback_used is True
    assert degraded.capability_id == "openui.diagram"
    assert "capability_unavailable" in degraded.unmet_requirements

    fallback_default = route_visual(
        VisualRequest(need="flowchart_diagram", available=without_mermaid)
    )
    assert fallback_default.fallback_used is True
    assert fallback_default.capability_id == "openui.markdown"

    static_only = route_visual(
        VisualRequest(
            need="sequence_diagram",
            available=frozenset({"explainer.static_svg", "explainer.steps"}),
            preferred=("explainer.static_svg",),
        )
    )
    assert static_only.fallback_used is True
    assert static_only.capability_id == "explainer.static_svg"

    steps_only = route_visual(
        VisualRequest(
            need="sequence_diagram",
            available=frozenset({"explainer.steps", "text.markdown"}),
        )
    )
    assert steps_only.fallback_used is True
    assert steps_only.capability_id == "explainer.steps"

    text_only = route_visual(
        VisualRequest(
            need="relationship_diagram",
            available=frozenset({"text.markdown"}),
        )
    )
    assert text_only.fallback_used is True
    assert text_only.capability_id == "text.markdown"

    constrained = route_visual(
        VisualRequest(
            need="flowchart_diagram",
            requires_deterministic_compute=True,
        )
    )
    assert constrained.fallback_used is True
    assert constrained.capability_id == "openui.diagram"
    assert constrained.unmet_requirements == ("requires_deterministic_compute",)


def test_frontend_contract_mirrors_backend_limits_and_component_is_explicit() -> None:
    contract = FRONTEND_CONTRACT.read_text(encoding="utf-8")
    for label, value in (
        ("maxSourceLength", MAX_SOURCE_LENGTH),
        ("maxNodes", MAX_NODES),
        ("maxEdges", MAX_EDGES),
        ("maxLabelLength", MAX_LABEL_LENGTH),
        ("maxOutputLength", MAX_OUTPUT_LENGTH),
        ("maxLayoutWork", MAX_LAYOUT_WORK),
    ):
        assert f"{label}: {value}" in contract
    assert f"MERMAID_SCHEMA_REF = '{SCHEMA_REF}'" in contract
    assert FRONTEND_COMPONENT.is_file()
    renderers = (
        REPO_ROOT
        / "frontend"
        / "src"
        / "components"
        / "workspace-host"
        / "openui"
        / "renderers.tsx"
    ).read_text(encoding="utf-8")
    catalog = (
        REPO_ROOT / "frontend" / "src" / "lib" / "workspace" / "openui" / "catalog.ts"
    ).read_text(encoding="utf-8")
    assert "MermaidDiagramBlock" not in renderers
    assert "mermaid" not in catalog.lower()
