"""VISUALIZATION-CONTRACT: replay desensitized visualization traces.

The delivered visualization contracts are pure validators, but before this gate
a contract regression could pass unit tests while a real model failure trace
silently changed outcome. The fixtures under
``tests/fixtures/visualization-traces/`` are desensitized traces for the five
delivered failure classes:

* OpenUI props errors (#1137);
* SVG trusted-shell id and ARIA reference conflicts (#1138);
* Vega-Lite blank-chart specs (#1139);
* Mermaid invalid statements (#1140);
* fallback concept-recall false negatives (#1141).

Each trace is replayed through the production contract entry that owns it.
Failures name the capability, trace id, compact payload, expected outcome and
classification, and the actual error classification. Frontend diagnostic codes
are pinned by text where the backend replay cannot execute TypeScript.

Static limits: this gate proves contract behavior on committed traces, not that
the frontend actually renders or that a live model produced those payloads.
"""

from __future__ import annotations

import json
import re
import xml.etree.ElementTree as ET
from collections import defaultdict
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

from tests.architecture_gate_support import Violation, backend_root

RULE = "VISUALIZATION-CONTRACT"
TRACE_SCHEMA = "visualization_trace_v1"
FIXTURE_DIR = Path("tests") / "fixtures" / "visualization-traces"
CAPABILITIES = frozenset({"openui", "svg", "vega_lite", "mermaid", "fallback"})
OUTCOMES = frozenset({"accept", "reject"})

_ID_ATTR_RE = re.compile(r'\bid="([^"]+)"')
_GET_ELEMENT_RE = re.compile(r'getElementById\("([^"]+)"\)')

DECLARED_TRACE_IDS = frozenset(
    {
        "openui-unknown-prop",
        "openui-wrong-prop-type",
        "openui-invalid-slider-reference",
        "openui-valid-card",
        "svg-legacy-shell-id-aria",
        "svg-invalid-aria-idref",
        "svg-invalid-id",
        "vega-lite-blank-chart",
        "vega-lite-valid-bar",
        "mermaid-invalid-statement",
        "mermaid-click-link",
        "fallback-paraphrase-complete",
        "fallback-partial-incomplete",
    }
)

REQUIRED_CAPABILITY_CLASSIFICATIONS = {
    "openui": frozenset(
        {
            "openui_unknown_prop",
            "openui_invalid_prop_value",
            "openui_invalid_slider_reference",
        }
    ),
    "svg": frozenset({"svg_shell_id_isolated", "svg_invalid_aria_idref"}),
    "vega_lite": frozenset({"zero_pixel_combination"}),
    "mermaid": frozenset({"unsupported_statement", "link_not_allowed"}),
    "fallback": frozenset({"fallback:complete", "fallback:incomplete"}),
}


@dataclass(frozen=True)
class ReplayOutcome:
    """One replayed trace result and its stable classification."""

    outcome: str
    classification: str
    detail: str
    extra: Mapping[str, Any] = field(default_factory=dict)


def _fixture_dir(root: Path) -> Path:
    return root / FIXTURE_DIR


def _relative(root: Path, path: Path) -> str:
    try:
        return path.relative_to(root).as_posix()
    except ValueError:
        return path.as_posix()


def _payload_json(payload: Any) -> str:
    try:
        return json.dumps(
            payload,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
    except (TypeError, ValueError):
        return repr(payload)


def _trace_problem(document: Any) -> str | None:
    if not isinstance(document, Mapping):
        return "trace must be a JSON object"
    if document.get("schema") != TRACE_SCHEMA:
        return f"schema must be {TRACE_SCHEMA!r}"
    identifier = document.get("id")
    if not isinstance(identifier, str) or not identifier.strip():
        return "id must be a non-empty string"
    if document.get("capability") not in CAPABILITIES:
        return f"capability must be one of {sorted(CAPABILITIES)}"
    provenance = document.get("provenance")
    if not isinstance(provenance, str) or not provenance.strip():
        return "provenance must declare the desensitized trace source"
    if not isinstance(document.get("payload"), Mapping):
        return "payload must be an object"
    expect = document.get("expect")
    if not isinstance(expect, Mapping):
        return "expect must be an object"
    if expect.get("outcome") not in OUTCOMES:
        return "expect.outcome must be accept or reject"
    classification = expect.get("classification")
    if not isinstance(classification, str) or not classification.strip():
        return "expect.classification must be a non-empty string"
    pin = document.get("frontendPin")
    if pin is not None:
        if not isinstance(pin, Mapping):
            return "frontendPin must be an object"
        if not isinstance(pin.get("path"), str) or not pin["path"].strip():
            return "frontendPin.path must be a non-empty string"
        tokens = pin.get("tokens")
        if (
            not isinstance(tokens, list)
            or not tokens
            or any(not isinstance(token, str) or not token for token in tokens)
        ):
            return "frontendPin.tokens must be a non-empty list of strings"
    return None


def _load_traces(
    root: Path, violations: list[Violation]
) -> list[tuple[str, Mapping[str, Any]]]:
    directory = _fixture_dir(root)
    relative_dir = _relative(root, directory)
    if not directory.is_dir():
        violations.append(
            Violation(
                RULE,
                "fixtures:missing",
                relative_dir,
                1,
                "capability=trace-fixture payload=<missing> "
                "classification=fixtures_missing: visualization trace directory "
                f"does not exist: {directory}",
            )
        )
        return []
    paths = sorted(directory.glob("*.json"))
    if not paths:
        violations.append(
            Violation(
                RULE,
                "fixtures:empty",
                relative_dir,
                1,
                "capability=trace-fixture payload=<empty> "
                "classification=fixtures_empty: no *.json trace files",
            )
        )
        return []
    traces: list[tuple[str, Mapping[str, Any]]] = []
    seen: set[str] = set()
    for path in paths:
        relative = _relative(root, path)
        try:
            document = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            violations.append(
                Violation(
                    RULE,
                    f"malformed:{relative}",
                    relative,
                    1,
                    "capability=trace-fixture payload=<unreadable> "
                    f"classification=malformed_trace: {exc}",
                )
            )
            continue
        problem = _trace_problem(document)
        if problem is not None:
            capability = (
                document.get("capability", "trace-fixture")
                if isinstance(document, Mapping)
                else "trace-fixture"
            )
            violations.append(
                Violation(
                    RULE,
                    f"malformed:{relative}",
                    relative,
                    1,
                    f"capability={capability} payload={_payload_json(document)} "
                    f"classification=malformed_trace: {problem}",
                )
            )
            continue
        identifier = str(document["id"])
        if identifier in seen:
            violations.append(
                Violation(
                    RULE,
                    f"duplicate:{identifier}",
                    relative,
                    1,
                    f"capability={document['capability']} "
                    f"payload={_payload_json(document['payload'])} "
                    "classification=duplicate_trace_id: id "
                    f"{identifier!r} appears more than once",
                )
            )
            continue
        seen.add(identifier)
        traces.append((relative, document))
    return traces


def _classify_openui(message: str) -> str:
    if "不在 OpenUI v2 白名单内" in message:
        return "openui_component_not_allowed"
    if "不认识属性" in message:
        return "openui_unknown_prop"
    if "缺少必填属性" in message:
        return "openui_missing_prop"
    if "bindSliderId" in message:
        return "openui_invalid_slider_reference"
    if "缺少 id" in message:
        return "openui_missing_id"
    if "id 重复" in message:
        return "openui_duplicate_id"
    if "props 必须是对象" in message:
        return "openui_invalid_props_type"
    if "属性组合不合法" in message or "不合法" in message:
        return "openui_invalid_prop_value"
    value_tokens = ("必须是", "必须在", "不能", "不允许", "只能")
    if any(token in message for token in value_tokens):
        return "openui_invalid_prop_value"
    return "openui_contract_error"


def _replay_openui(payload: Mapping[str, Any]) -> ReplayOutcome:
    from app.services.agent.tools.artifacts import normalize_artifact_arguments
    from app.services.artifact_revision_validation import validate_revision_document

    kind = payload.get("kind", "openui")
    if not isinstance(kind, str):
        return ReplayOutcome(
            "reject",
            "trace_payload_invalid",
            "openui payload.kind must be a string",
        )
    blocks = payload.get("blocks")
    if not isinstance(blocks, list):
        return ReplayOutcome(
            "reject",
            "trace_payload_invalid",
            "openui payload.blocks must be an array",
        )
    normalized = normalize_artifact_arguments({"blocks": blocks})
    try:
        validate_revision_document(kind, normalized["blocks"])
    except ValueError as exc:
        message = str(exc)
        return ReplayOutcome("reject", _classify_openui(message), message)
    return ReplayOutcome(
        "accept",
        "openui_valid_card",
        f"validate_revision_document accepted {len(blocks)} block(s)",
    )


def _classify_svg(message: str) -> str:
    if "aria-labelledby" in message or "aria-describedby" in message:
        if "禁用内容" in message:
            return "svg_forbidden_value"
        return "svg_invalid_aria_idref"
    if "viewBox 或数值 width/height" in message:
        return "svg_invalid_dimensions"
    if "viewBox" in message:
        return "svg_invalid_viewbox"
    if "id 只允许" in message:
        return "svg_invalid_id"
    if "事件属性" in message:
        return "svg_event_handler"
    if "不允许的 SVG 标签" in message or "元素标签无效" in message:
        return "svg_disallowed_tag"
    if "不允许的 SVG 属性" in message or "不允许属性" in message:
        return "svg_disallowed_attribute"
    if "命名空间" in message:
        return "svg_disallowed_namespace"
    if "class 只允许" in message:
        return "svg_invalid_class"
    if "DOCTYPE" in message or "注释" in message or "XML 声明" in message:
        return "svg_forbidden_markup"
    if "XML 片段" in message or "根元素必须是" in message:
        return "svg_parse_error"
    if "必须是字符串" in message:
        return "svg_invalid_source_type"
    if "不能为空" in message:
        return "svg_empty_source"
    if "长度上限" in message:
        return "svg_source_too_long"
    if any(token in message for token in ("禁用内容", "过长", "的值无效", "控制字符")):
        return "svg_forbidden_value"
    if "标签有效" in message:
        return "svg_disallowed_tag"
    return "svg_contract_error"


def _root_attribute(element: ET.Element, name: str) -> str | None:
    for key, value in element.attrib.items():
        if key.lower() == name:
            return value
    return None


def _svg_shell_problem(
    canonical: str, html: str, payload: Mapping[str, Any]
) -> tuple[str, str] | None:
    ids = _ID_ATTR_RE.findall(html)
    duplicates = sorted({item for item in ids if ids.count(item) > 1})
    if duplicates:
        return (
            "svg_shell_id_collision",
            f"duplicate HTML id values after shell wrapping: {', '.join(duplicates)}",
        )
    required = (
        "zhifan-shell:title",
        "zhifan-shell:summary",
        "zhifan-shell:snapshot",
        "zhifan-shell:explainer-data",
    )
    missing = [item for item in required if item not in ids]
    if missing:
        return (
            "svg_shell_namespace_missing",
            f"trusted shell ids missing: {', '.join(missing)}",
        )
    targets = _GET_ELEMENT_RE.findall(html)
    legacy_targets = sorted(
        {item for item in targets if not item.startswith("zhifan-shell:")}
    )
    if legacy_targets:
        return (
            "svg_shell_script_legacy_target",
            "trusted shell script still targets unnamespaced ids: "
            + ", ".join(legacy_targets),
        )
    if 'id="zhifan-shell:' in canonical:
        return (
            "svg_shell_namespace_in_payload",
            "canonical SVG used the trusted shell id namespace",
        )
    raw_svg = payload.get("svg")
    if not isinstance(raw_svg, str):
        return ("svg_parse_replay_failed", "payload.svg is not a string")
    try:
        original_root = ET.fromstring(raw_svg)
        canonical_root = ET.fromstring(canonical)
    except ET.ParseError as exc:
        return ("svg_parse_replay_failed", str(exc))
    for attribute in ("aria-labelledby", "aria-describedby"):
        original_value = _root_attribute(original_root, attribute)
        if (
            original_value is not None
            and _root_attribute(canonical_root, attribute) != original_value
        ):
            return (
                "svg_aria_reference_lost",
                f"SVG root attribute {attribute}={original_value!r} was not preserved",
            )
    return None


def _replay_svg(payload: Mapping[str, Any]) -> ReplayOutcome:
    from app.services.explainer_svg_visualization import (
        render_svg_visualization_html,
        validate_inline_svg,
    )

    if "svg" not in payload:
        return ReplayOutcome(
            "reject", "trace_payload_invalid", "svg payload.svg is required"
        )
    raw_svg = payload["svg"]
    title = payload.get("title", "标题")
    summary = payload.get("summary", "摘要。")
    if not isinstance(title, str) or not isinstance(summary, str):
        return ReplayOutcome(
            "reject",
            "trace_payload_invalid",
            "svg payload.title and payload.summary must be strings",
        )
    try:
        canonical = validate_inline_svg(raw_svg)
    except ValueError as exc:
        message = str(exc)
        return ReplayOutcome("reject", _classify_svg(message), message)
    try:
        html = render_svg_visualization_html(
            title=title, summary=summary, svg=canonical
        )
    except ValueError as exc:
        message = str(exc)
        return ReplayOutcome("reject", _classify_svg(message), message)
    problem = _svg_shell_problem(canonical, html, payload)
    if problem is not None:
        classification, detail = problem
        return ReplayOutcome("accept", classification, detail)
    return ReplayOutcome(
        "accept",
        "svg_shell_id_isolated",
        "canonical SVG stays intact and trusted shell ids use the "
        "zhifan-shell namespace",
    )


def _replay_vega_lite(payload: Mapping[str, Any]) -> ReplayOutcome:
    from app.services.vega_lite_contract import (
        VegaLiteSpecError,
        validate_vega_lite_spec,
    )

    if "spec" not in payload:
        return ReplayOutcome(
            "reject", "trace_payload_invalid", "vega_lite payload.spec is required"
        )
    try:
        validate_vega_lite_spec(payload["spec"])
    except VegaLiteSpecError as exc:
        return ReplayOutcome(
            "reject",
            exc.code,
            f"{exc.path}: {exc.message}",
            {"path": exc.path, "message": exc.message},
        )
    return ReplayOutcome(
        "accept", "vega_lite_valid_spec", "validate_vega_lite_spec accepted the spec"
    )


def _replay_mermaid(payload: Mapping[str, Any]) -> ReplayOutcome:
    from app.services.mermaid_diagram_contract import (
        MermaidDiagramError,
        validate_mermaid_diagram,
    )

    if "source" not in payload:
        return ReplayOutcome(
            "reject", "trace_payload_invalid", "mermaid payload.source is required"
        )
    try:
        diagram = validate_mermaid_diagram(payload["source"])
    except MermaidDiagramError as exc:
        return ReplayOutcome(
            "reject",
            exc.code,
            exc.message,
            {"code": exc.code, "message": exc.message},
        )
    return ReplayOutcome(
        "accept",
        "mermaid_valid_diagram",
        f"validate_mermaid_diagram accepted {diagram.diagram_type} "
        f"({diagram.node_count} nodes, {diagram.edge_count} edges)",
    )


def _replay_fallback(payload: Mapping[str, Any]) -> ReplayOutcome:
    from app.services.explainer_fallback import assess_fallback_completeness

    fallback_text = payload.get("fallbackText")
    if not isinstance(fallback_text, str):
        return ReplayOutcome(
            "reject",
            "trace_payload_invalid",
            "fallback payload.fallbackText must be a string",
        )
    text_alternative = payload.get("textAlternative")
    if text_alternative is not None and not isinstance(text_alternative, str):
        return ReplayOutcome(
            "reject",
            "trace_payload_invalid",
            "fallback payload.textAlternative must be a string or null",
        )
    required_concepts = payload.get("requiredConcepts")
    if required_concepts is not None and (
        not isinstance(required_concepts, list)
        or any(not isinstance(item, str) for item in required_concepts)
    ):
        return ReplayOutcome(
            "reject",
            "trace_payload_invalid",
            "fallback payload.requiredConcepts must be a list of strings",
        )
    report = assess_fallback_completeness(
        fallback_text,
        text_alternative=text_alternative,
        required_concepts=required_concepts,
    )
    complete = bool(report["complete"])
    classification = (
        "fallback:complete" if complete else str(report["diagnostic"])
    )
    return ReplayOutcome(
        "accept" if complete else "reject",
        classification,
        f"recall={report['recall']} missing={report['missingConcepts']}",
        {
            "recall": report["recall"],
            "missingConcepts": list(report["missingConcepts"]),
            "degraded": bool(report["degraded"]),
            "reason": report["reason"],
        },
    )


def _replay_trace(trace: Mapping[str, Any]) -> ReplayOutcome:
    capability = trace["capability"]
    payload = trace["payload"]
    if capability == "openui":
        return _replay_openui(payload)
    if capability == "svg":
        return _replay_svg(payload)
    if capability == "vega_lite":
        return _replay_vega_lite(payload)
    if capability == "mermaid":
        return _replay_mermaid(payload)
    if capability == "fallback":
        return _replay_fallback(payload)
    return ReplayOutcome(
        "reject",
        "unknown_capability",
        f"no replay entry for capability {capability!r}",
    )


def _expectation_problems(
    expect: Mapping[str, Any], actual: ReplayOutcome
) -> list[str]:
    problems: list[str] = []
    if actual.outcome != expect["outcome"]:
        problems.append(
            f"outcome expected {expect['outcome']!r}, got {actual.outcome!r}"
        )
    if actual.classification != expect["classification"]:
        problems.append(
            f"classification expected {expect['classification']!r}, "
            f"got {actual.classification!r}"
        )
    if "minimumRecall" in expect:
        recall = actual.extra.get("recall")
        minimum = float(expect["minimumRecall"])
        if not isinstance(recall, (int, float)) or recall < minimum:
            problems.append(f"recall {recall!r} is below minimum {minimum!r}")
    if "missingConceptsContains" in expect:
        expected_missing = expect["missingConceptsContains"]
        missing = actual.extra.get("missingConcepts")
        if not isinstance(missing, list):
            problems.append("missingConcepts is unavailable in the replay result")
        else:
            absent = [
                concept for concept in expected_missing if concept not in missing
            ]
            if absent:
                problems.append(
                    f"missingConcepts lacks {absent!r}; got {missing!r}"
                )
    return problems


def _frontend_pin_problem(
    trace: Mapping[str, Any], root: Path
) -> str | None:
    pin = trace.get("frontendPin")
    if pin is None:
        return None
    repo = root.parent if root.name == "backend" else root
    path = repo / pin["path"]
    if not path.is_file():
        return f"frontendPin path does not exist: {pin['path']}"
    text = path.read_text(encoding="utf-8", errors="ignore")
    missing = [token for token in pin["tokens"] if token not in text]
    if missing:
        return f"frontendPin {pin['path']} lost diagnostic token(s) {missing!r}"
    return None


def detect_visualization_contract(root: Path) -> list[Violation]:
    """Replay every fixture trace and report mismatched contract outcomes."""
    violations: list[Violation] = []
    traces = _load_traces(root, violations)
    for relative, trace in traces:
        capability = str(trace["capability"])
        trace_id = str(trace["id"])
        payload = trace["payload"]
        expect = trace["expect"]
        payload_text = _payload_json(payload)
        actual = _replay_trace(trace)
        problems = _expectation_problems(expect, actual)
        pin_problem = _frontend_pin_problem(trace, root)
        if pin_problem is not None:
            problems.append(f"frontend contract pin failed: {pin_problem}")
        if not problems:
            continue
        extras = (
            f" extra={_payload_json(dict(actual.extra))}" if actual.extra else ""
        )
        detail = (
            f"capability={capability} trace={trace_id} payload={payload_text} "
            f"expected={expect['outcome']}/{expect['classification']} "
            f"actual={actual.outcome}/{actual.classification} "
            f"errorClassification={actual.classification} "
            f"problems={' | '.join(problems)} detail={actual.detail}{extras}"
        )
        violations.append(
            Violation(
                RULE,
                f"{capability}:{trace_id}",
                relative,
                1,
                detail,
            )
        )
    return violations


def test_real_repository_visualization_traces_pass_the_contracts() -> None:
    root = backend_root()
    load_problems: list[Violation] = []
    traces = _load_traces(root, load_problems)
    assert load_problems == [], "\n".join(
        violation.render() for violation in load_problems
    )
    violations = detect_visualization_contract(root)
    assert violations == [], "\n".join(
        violation.render() for violation in violations
    )
    assert traces


def test_fixture_coverage_cannot_shrink_silently() -> None:
    load_problems: list[Violation] = []
    traces = _load_traces(backend_root(), load_problems)
    assert load_problems == []
    discovered_ids = {str(trace["id"]) for _, trace in traces}
    assert discovered_ids == DECLARED_TRACE_IDS, (
        "visualization trace fixtures changed. Discovered "
        f"{sorted(discovered_ids)}, declared {sorted(DECLARED_TRACE_IDS)}. "
        "Update DECLARED_TRACE_IDS and REQUIRED_CAPABILITY_CLASSIFICATIONS "
        "in the same change."
    )
    coverage: dict[str, set[str]] = defaultdict(set)
    for _, trace in traces:
        coverage[str(trace["capability"])].add(
            str(trace["expect"]["classification"])
        )
    assert set(coverage) == CAPABILITIES
    for capability, expected in REQUIRED_CAPABILITY_CLASSIFICATIONS.items():
        assert expected <= coverage[capability], (
            f"{capability} traces must cover {sorted(expected)}, "
            f"found {sorted(coverage[capability])}"
        )


def _write_trace(
    root: Path,
    *,
    trace_id: str,
    capability: str,
    payload: Mapping[str, Any],
    outcome: str,
    classification: str,
    frontend_pin: Mapping[str, Any] | None = None,
) -> Path:
    directory = root / FIXTURE_DIR
    directory.mkdir(parents=True, exist_ok=True)
    trace: dict[str, Any] = {
        "schema": TRACE_SCHEMA,
        "id": trace_id,
        "capability": capability,
        "provenance": "synthetic negative-test trace; no user data",
        "payload": payload,
        "expect": {
            "outcome": outcome,
            "classification": classification,
        },
    }
    if frontend_pin is not None:
        trace["frontendPin"] = dict(frontend_pin)
    path = directory / f"{trace_id}.json"
    path.write_text(
        json.dumps(trace, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return path


NEGATIVE_CASES = (
    (
        "openui",
        {
            "kind": "openui",
            "blocks": [
                {
                    "id": "m1",
                    "component": "markdown",
                    "props": {"text": "正文", "extra": 1},
                }
            ],
        },
        "reject",
        "openui_unknown_prop",
    ),
    (
        "svg",
        {
            "svg": '<svg viewBox="0 0 10 10" aria-labelledby="bad!">'
            '<rect width="1" height="1"/></svg>'
        },
        "reject",
        "svg_invalid_aria_idref",
    ),
    (
        "vega_lite",
        {
            "spec": {
                "data": {"values": [{"x": "甲", "y": 1}]},
                "mark": "bar",
                "encoding": {
                    "x": {"field": "x", "type": "nominal"},
                    "y": {
                        "field": "y",
                        "type": "quantitative",
                        "scale": {"type": "log"},
                    },
                },
            }
        },
        "reject",
        "zero_pixel_combination",
    ),
    (
        "mermaid",
        {"source": "flowchart TD\nA -->\n"},
        "reject",
        "unsupported_statement",
    ),
    (
        "fallback",
        {
            "fallbackText": "根结点 8 分出左子树 3。",
            "textAlternative": "二叉搜索树，根结点 8，左子树 3，右子树 10",
        },
        "reject",
        "fallback:incomplete",
    ),
)


@pytest.mark.parametrize(
    ("capability", "payload", "expected_outcome", "actual_classification"),
    NEGATIVE_CASES,
)
def test_a_mismatched_trace_reports_capability_payload_and_classification(
    tmp_path: Path,
    capability: str,
    payload: dict[str, Any],
    expected_outcome: str,
    actual_classification: str,
) -> None:
    root = tmp_path / "backend"
    _write_trace(
        root,
        trace_id=f"mismatch-{capability}",
        capability=capability,
        payload=payload,
        outcome=expected_outcome,
        classification="deliberately-wrong-classification",
    )

    violations = detect_visualization_contract(root)

    assert len(violations) == 1, [v.render() for v in violations]
    detail = violations[0].detail
    assert f"capability={capability}" in detail
    assert f"payload={_payload_json(payload)}" in detail
    assert f"errorClassification={actual_classification}" in detail
    assert f"actual={expected_outcome}/{actual_classification}" in detail
    assert violations[0].key == f"{capability}:mismatch-{capability}"


def test_a_reverted_svg_aria_acceptance_is_reported_by_classification(
    tmp_path: Path,
) -> None:
    root = tmp_path / "backend"
    payload = {
        "svg": '<svg viewBox="0 0 10 10" aria-labelledby="bad!">'
        '<rect width="1" height="1"/></svg>'
    }
    _write_trace(
        root,
        trace_id="svg-aria-regression",
        capability="svg",
        payload=payload,
        outcome="accept",
        classification="svg_shell_id_isolated",
    )

    violations = detect_visualization_contract(root)

    assert len(violations) == 1, [v.render() for v in violations]
    assert "capability=svg" in violations[0].detail
    assert "payload=" + _payload_json(payload) in violations[0].detail
    assert "actual=reject/svg_invalid_aria_idref" in violations[0].detail


def test_a_malformed_trace_is_named_with_capability_and_classification(
    tmp_path: Path,
) -> None:
    directory = tmp_path / FIXTURE_DIR
    directory.mkdir(parents=True)
    (directory / "broken.json").write_text("{not-json", encoding="utf-8")

    violations = detect_visualization_contract(tmp_path)

    assert len(violations) == 1
    assert "capability=trace-fixture" in violations[0].detail
    assert "classification=malformed_trace" in violations[0].detail
    assert violations[0].path == "tests/fixtures/visualization-traces/broken.json"


def test_a_missing_fixture_directory_fails_loudly(tmp_path: Path) -> None:
    violations = detect_visualization_contract(tmp_path)

    assert len(violations) == 1
    assert violations[0].key == "fixtures:missing"
    assert "classification=fixtures_missing" in violations[0].detail


def test_a_missing_frontend_diagnostic_pin_names_capability_payload_and_classification(
    tmp_path: Path,
) -> None:
    root = tmp_path / "backend"
    frontend = tmp_path / "frontend" / "src" / "lib" / "visual"
    frontend.mkdir(parents=True)
    (frontend / "vega-lite-renderer.ts").write_text(
        "export const marker = 'renamed_reason'\n", encoding="utf-8"
    )
    payload = {
        "spec": {
            "data": {"values": [{"x": "甲", "y": 1}]},
            "mark": "bar",
            "encoding": {
                "x": {"field": "x", "type": "nominal"},
                "y": {
                    "field": "y",
                    "type": "quantitative",
                    "scale": {"type": "log"},
                },
            },
        }
    }
    _write_trace(
        root,
        trace_id="vega-frontend-pin",
        capability="vega_lite",
        payload=payload,
        outcome="reject",
        classification="zero_pixel_combination",
        frontend_pin={
            "path": "frontend/src/lib/visual/vega-lite-renderer.ts",
            "tokens": ["empty_chart"],
        },
    )

    violations = detect_visualization_contract(root)

    assert len(violations) == 1, [v.render() for v in violations]
    assert "capability=vega_lite" in violations[0].detail
    assert "payload=" + _payload_json(payload) in violations[0].detail
    assert "frontend contract pin failed" in violations[0].detail
    assert "empty_chart" in violations[0].detail
