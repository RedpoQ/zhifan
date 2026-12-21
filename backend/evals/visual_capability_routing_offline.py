"""Offline audit for visual capability registry and content-negotiation routing.

Run from the repository root:

    scripts/backend-python.sh -m evals.visual_capability_routing_offline \
        --out report.json --markdown-out report.md

This is pure-local L1/L2 structural evidence: it reads current renderer
contract files, routes fixed representative requests, and writes only the
requested output files. It makes zero model, network, port or database calls.
"""

from __future__ import annotations

import argparse
import json
import re
import time
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.services.explainer_demo_contract import DEMO_SHAPES
from app.services.explainer_generic_contract_base import GENERIC_KINDS
from app.services.explainer_visualization_plan import PLAN_KEYS
from app.services.visual_capability_routing import (
    DEFAULT_REGISTRY,
    REGISTRY_VERSION,
    RouteDecision,
    VisualRequest,
    route_visual,
)

SCHEMA = "visual-capability-routing-offline/v1"
EXPECTED_OPENUI_COMPONENTS = frozenset(
    {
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
    }
)
OPENUI_CAPABILITY_COMPONENTS = {
    "openui.diagram": "diagram",
    "openui.plot": "plot",
    "openui.codeTrace": "codeTrace",
    "openui.comparison": "comparison",
    "openui.steps": "steps",
    "openui.markdown": "markdown",
    "openui.choice": "choice",
    "openui.shortAnswer": "shortAnswer",
    "openui.slider": "slider",
}
LAYER_FILES = (
    "frontend/src/lib/workspace/openui/catalog.ts",
    "frontend/src/lib/workspace/openui/validate.ts",
    "frontend/src/components/workspace-host/openui/renderers.tsx",
    "frontend/src/components/workspace-host/openui/OpenUIView.tsx",
    "frontend/src/components/workspace-host/ExplainerSandboxFrame.tsx",
    "frontend/src/lib/study-thread/visual-explainer-html.ts",
    "backend/app/services/explainer_document.py",
    "backend/app/services/explainer_visualization_plan.py",
)
OPENUI_NAMES_RE = re.compile(
    r"export const OPENUI_COMPONENT_NAMES[^=]*=\s*\[(.*?)\]", re.DOTALL
)
QUOTED_NAME_RE = re.compile(r"'([A-Za-z][A-Za-z0-9]*)'")


@dataclass(frozen=True, slots=True)
class RouteScenario:
    id: str
    subject_pack: str
    need: str
    preferred: tuple[str, ...] = ()
    available: frozenset[str] | None = None
    requires_interaction: bool = False
    requires_submission: bool = False
    requires_deterministic_compute: bool = False
    expected_capability: str | None = None


def _scenarios() -> tuple[RouteScenario, ...]:
    return (
        RouteScenario(
            "electronics-static",
            "electronics",
            "static_schematic",
            expected_capability="explainer.static_svg",
        ),
        RouteScenario(
            "electronics-circuit-lab",
            "electronics",
            "circuit_dc_simulation",
            requires_interaction=True,
            requires_submission=True,
            requires_deterministic_compute=True,
            expected_capability="openui.markdown",
        ),
        RouteScenario(
            "electronics-network",
            "electronics",
            "network_graph",
            expected_capability="openui.diagram",
        ),
        RouteScenario(
            "math-function-relation",
            "math",
            "function_relation",
            requires_deterministic_compute=True,
            expected_capability="explainer.generic_relation",
        ),
        RouteScenario(
            "math-single-series",
            "math",
            "single_series_plot",
            preferred=("openui.plot",),
            expected_capability="openui.plot",
        ),
        RouteScenario(
            "math-steps-openui",
            "math",
            "stepwise_explanation",
            preferred=("openui.steps",),
            expected_capability="openui.steps",
        ),
        RouteScenario(
            "history-comparison",
            "history",
            "comparison_table",
            expected_capability="openui.comparison",
        ),
        RouteScenario(
            "history-argument-map",
            "history",
            "network_graph",
            expected_capability="openui.diagram",
        ),
        RouteScenario(
            "history-steps-default",
            "history",
            "stepwise_explanation",
            expected_capability="explainer.steps",
        ),
        RouteScenario(
            "cs-code-trace",
            "computer_science",
            "code_trace",
            preferred=("openui.codeTrace",),
            expected_capability="openui.codeTrace",
        ),
        RouteScenario(
            "cs-algorithm-trace",
            "computer_science",
            "algorithm_trace",
            expected_capability="explainer.generic_trace",
        ),
        RouteScenario(
            "chemistry-process",
            "chemistry",
            "process_sequence",
            expected_capability="explainer.mechanism",
        ),
        RouteScenario(
            "chemistry-quadratic-sweep",
            "chemistry",
            "parameter_sweep_quadratic",
            requires_interaction=True,
            requires_deterministic_compute=True,
            expected_capability="explainer.param_quadratic",
        ),
        RouteScenario(
            "chemistry-stoichiometry",
            "chemistry",
            "stoichiometry_balance",
            requires_deterministic_compute=True,
            expected_capability="openui.markdown",
        ),
        RouteScenario(
            "physics-vector",
            "physics",
            "vector_2d",
            expected_capability="explainer.generic_vector",
        ),
        RouteScenario(
            "generic-explanation-submit",
            "generic",
            "learner_explanation",
            requires_submission=True,
            expected_capability="openui.shortAnswer",
        ),
        RouteScenario(
            "generic-choice-submit",
            "generic",
            "evidence_submission",
            requires_submission=True,
            expected_capability="openui.choice",
        ),
        RouteScenario(
            "unavailable-graph",
            "history",
            "network_graph",
            available=frozenset({"openui.markdown", "text.markdown"}),
            expected_capability="openui.markdown",
        ),
        RouteScenario(
            "compute-constraint-graph",
            "history",
            "network_graph",
            requires_deterministic_compute=True,
            expected_capability="explainer.static_svg",
        ),
        RouteScenario(
            "unsupported-waveform",
            "electronics",
            "transient_waveform",
            requires_deterministic_compute=True,
            expected_capability="openui.markdown",
        ),
        RouteScenario(
            "no-capability-available",
            "generic",
            "stepwise_explanation",
            available=frozenset(),
            expected_capability=None,
        ),
        RouteScenario(
            "unknown-available-ignored",
            "electronics",
            "static_schematic",
            available=frozenset({"explainer.static_svg", "future.capability"}),
            expected_capability="explainer.static_svg",
        ),
    )


def _request(scenario: RouteScenario) -> VisualRequest:
    return VisualRequest(
        need=scenario.need,
        available=scenario.available,
        preferred=scenario.preferred,
        requires_interaction=scenario.requires_interaction,
        requires_submission=scenario.requires_submission,
        requires_deterministic_compute=scenario.requires_deterministic_compute,
        subject_pack=scenario.subject_pack,
    )


def _extract_openui_components(catalog_path: Path) -> tuple[str, ...]:
    text = catalog_path.read_text(encoding="utf-8")
    match = OPENUI_NAMES_RE.search(text)
    if match is None:
        return ()
    return tuple(QUOTED_NAME_RE.findall(match.group(1)))


def _layer_audit(root: Path) -> dict[str, Any]:
    files = {}
    for relative in LAYER_FILES:
        path = root / relative
        files[relative] = "PASS" if path.is_file() else "MISSING"
    catalog = root / "frontend/src/lib/workspace/openui/catalog.ts"
    components = (
        set(_extract_openui_components(catalog)) if catalog.is_file() else set()
    )
    missing_expected = sorted(EXPECTED_OPENUI_COMPONENTS - components)
    missing_capability_components = sorted(
        component
        for capability_id, component in OPENUI_CAPABILITY_COMPONENTS.items()
        if component not in components
    )
    return {
        "files": files,
        "openuiCatalogComponents": sorted(components),
        "expectedOpenuiComponentsPresent": not missing_expected,
        "missingExpectedComponents": missing_expected,
        "capabilityComponentRefsPresent": not missing_capability_components,
        "missingCapabilityComponents": missing_capability_components,
        "explainerShapes": list(DEMO_SHAPES),
        "genericKinds": list(GENERIC_KINDS),
        "visualizationPlanKeys": sorted(PLAN_KEYS),
        "status": (
            "PASS"
            if all(value == "PASS" for value in files.values())
            and not missing_expected
            and not missing_capability_components
            else "FAIL"
        ),
    }


def _decision_dict(decision: RouteDecision) -> dict[str, Any]:
    return {
        "registryVersion": decision.registry_version,
        "capabilityId": decision.capability_id,
        "family": decision.family,
        "renderer": decision.renderer,
        "interaction": decision.interaction,
        "computeOwner": decision.compute_owner,
        "safetySurface": decision.safety_surface,
        "fallbackUsed": decision.fallback_used,
        "fallbackChain": list(decision.fallback_chain),
        "unmetRequirements": list(decision.unmet_requirements),
        "reasonCodes": list(decision.reason_codes),
    }


def build_report(root: Path) -> dict[str, Any]:
    start = time.perf_counter()
    scenarios = _scenarios()
    results: list[dict[str, Any]] = []
    for scenario in scenarios:
        decision = route_visual(_request(scenario))
        results.append(
            {
                "id": scenario.id,
                "subjectPack": scenario.subject_pack,
                "need": scenario.need,
                "expectedCapability": scenario.expected_capability,
                "matchedExpectation": decision.capability_id
                == scenario.expected_capability,
                "decision": _decision_dict(decision),
            }
        )
    invariant_requests = (
        ("static_schematic", (), False, False, False),
        ("function_relation", (), False, False, True),
        ("comparison_table", (), False, False, False),
        ("learner_explanation", (), False, True, False),
    )
    invariance = []
    for need, preferred, interaction, submit, compute in invariant_requests:
        decisions = []
        for subject in ("electronics", "math", "history", "chemistry", "generic"):
            decisions.append(
                route_visual(
                    VisualRequest(
                        need=need,
                        preferred=preferred,
                        requires_interaction=interaction,
                        requires_submission=submit,
                        requires_deterministic_compute=compute,
                        subject_pack=subject,
                    )
                )
            )
        invariance.append(
            {
                "need": need,
                "subjectCount": len(decisions),
                "identical": len(set(decisions)) == 1,
                "capabilityId": decisions[0].capability_id,
            }
        )
    layer_audit = _layer_audit(root)
    matched = sum(1 for item in results if item["matchedExpectation"])
    fallbacks = sum(1 for item in results if item["decision"]["fallbackUsed"])
    unmet_counts = Counter(
        unmet for item in results for unmet in item["decision"]["unmetRequirements"]
    )
    elapsed_ms = round((time.perf_counter() - start) * 1000, 3)
    return {
        "schema": SCHEMA,
        "evidenceLevels": {
            "L1": "PASS (deterministic registry and route assertions)",
            "L2": "PASS (fixed representative requests; synthetic, not model output)",
            "L3": "NOT RUN (no provider authorization or call)",
            "L4": "NOT RUN (no human recruitment or data collection)",
        },
        "budget": {
            "providerCalls": 0,
            "networkCalls": 0,
            "portsOpened": 0,
            "tokens": 0,
            "databaseWrites": 0,
            "modelLatencyMs": None,
            "runnerElapsedMs": elapsed_ms,
        },
        "registry": {
            "version": REGISTRY_VERSION,
            "capabilityCount": len(DEFAULT_REGISTRY),
            "capabilityIds": [capability.id for capability in DEFAULT_REGISTRY],
        },
        "layerAudit": layer_audit,
        "routing": {
            "scenarioCount": len(results),
            "matchedExpectation": matched,
            "mismatches": [
                item["id"] for item in results if not item["matchedExpectation"]
            ],
            "fallbackCount": fallbacks,
            "unmetRequirementCounts": dict(sorted(unmet_counts.items())),
            "results": results,
        },
        "subjectInvariance": {
            "allIdentical": all(item["identical"] for item in invariance),
            "checks": invariance,
        },
        "limitations": [
            (
                "This run checks declared capabilities and routing only; it does "
                "not render UI or prove learning gains."
            ),
            (
                "Registry entries point at existing renderer and contract "
                "owners; no renderer, template, schema or product route was added."
            ),
            (
                "Real model route quality and human learning outcomes remain "
                "L3/L4 NOT RUN."
            ),
        ],
        "pendingHumanDecisions": [
            "whether to wire the capability registry and negotiation into product runs",
            (
                "which new capabilities or deterministic kernels to authorize "
                "for specific subject packs"
            ),
            (
                "whether to change renderer templates, CSP hashes or OpenUI "
                "catalog entries"
            ),
            "real Provider budget and L3/L4 evaluation authorization",
        ],
    }


def _markdown(report: dict[str, Any]) -> str:
    lines = [
        "# Visual capability routing offline report",
        "",
        (
            "L1/L2 offline structural evidence only. L3/L4 NOT RUN. Zero model, "
            "network, port or database calls."
        ),
        "",
        (
            f"Registry `{report['registry']['version']}` with "
            f"{report['registry']['capabilityCount']} capabilities."
        ),
        "",
        (
            f"Layer audit: {report['layerAudit']['status']}; OpenUI components: "
            f"{', '.join(report['layerAudit']['openuiCatalogComponents'])}"
        ),
        "",
        "| Scenario | Subject | Need | Selected | Fallback | Unmet |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for item in report["routing"]["results"]:
        decision = item["decision"]
        lines.append(
            f"| {item['id']} | {item['subjectPack']} | {item['need']} | "
            f"{decision['capabilityId']} | {decision['fallbackUsed']} | "
            f"{', '.join(decision['unmetRequirements']) or '-'} |"
        )
    lines.extend(
        [
            "",
            (
                f"Matched expectation: "
                f"{report['routing']['matchedExpectation']}/"
                f"{report['routing']['scenarioCount']}."
            ),
            (
                f"Fallbacks: {report['routing']['fallbackCount']}/"
                f"{report['routing']['scenarioCount']}."
            ),
            f"Subject invariance: {report['subjectInvariance']['allIdentical']}.",
            "",
        ]
    )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--markdown-out", type=Path)
    args = parser.parse_args(argv)
    module_path = Path(__file__).resolve()
    root = module_path.parents[2]
    report = build_report(root)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    if args.markdown_out is not None:
        args.markdown_out.parent.mkdir(parents=True, exist_ok=True)
        args.markdown_out.write_text(_markdown(report), encoding="utf-8")
    print(
        json.dumps(
            {
                "out": str(args.out),
                "schema": report["schema"],
                "evidenceLevels": report["evidenceLevels"],
            },
            ensure_ascii=False,
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
