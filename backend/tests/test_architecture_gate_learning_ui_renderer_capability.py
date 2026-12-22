"""Architecture gate: renderer choice goes through the capability registry.

``app/services/visual_capability_routing.py`` is the only capability registry.
Every Learning UI owner that names a renderer, selects a capability or builds a
contract must read that registry: ``capability_by_id`` for registered entries,
``route_visual`` for selection. A hardcoded renderer return or a frontend
capability-id literal bypasses the registry and can route a learner to a
capability the registry never approved.

Static limits: a registry entry looked up through a computed module attribute,
or a capability id assembled from pieces at runtime, is invisible here.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

from tests.architecture_gate_support import (
    Violation,
    assert_no_unexpected,
    load_baseline,
    parse,
)
from tests.support.architecture_gate_frontend import (
    frontend_files,
    line_for_offset,
    strip_frontend_comments,
)

RULE = "LEARNING-UI-RENDERER-CAPABILITY"
REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
FRONTEND_BYPASS_PREFIXES = (
    "frontend/src/lib/workspace",
    "frontend/src/components/workspace-host",
    "frontend/src/components/layout",
)
_FRONTEND_CAPABILITY_ID = re.compile(
    r"""['"`](?:openui|explainer|compute_kernel|text|mermaid|static_svg)\.[a-z][a-z0-9_]+"""
)
_FRONTEND_REQUIRED_CALLS = {
    "frontend/src/components/workspace-host/ExplainerView.tsx": "selectArtifactRenderer",
}
_REQUIRED_BACKEND_CALLS = (
    (
        "backend/app/services/learning_ui_renderer.py",
        "renderer_for_capability",
        "capability_by_id",
    ),
    (
        "backend/app/services/learning_ui_selection.py",
        "select_learning_ui",
        "route_visual",
    ),
    (
        "backend/app/services/learning_ui_contract.py",
        "build_learning_ui_contract",
        "capability_by_id",
    ),
    (
        "backend/app/services/controlled_circuit_template.py",
        "_capability",
        "capability_by_id",
    ),
)


def _frontend_violations(root: Path) -> list[Violation]:
    violations: list[Violation] = []
    for relative, path in frontend_files(root, FRONTEND_BYPASS_PREFIXES):
        raw = path.read_text(encoding="utf-8")
        stripped = strip_frontend_comments(raw)
        for match in _FRONTEND_CAPABILITY_ID.finditer(stripped):
            line = line_for_offset(stripped, match.start())
            literal = match.group(0).lstrip("'\"`") + "*"
            violations.append(
                Violation(
                    rule=RULE,
                    key=f"{relative}:{line}:capability-id",
                    path=relative,
                    line=line,
                    detail=(
                        f"hardcodes capability id `{literal}` in the renderer layer; "
                        "renderer/capability selection must come from the backend "
                        "visual_capability_routing registry, not a frontend literal (#1177)"
                    ),
                )
            )
    for relative, required_call in _FRONTEND_REQUIRED_CALLS.items():
        path = root / relative
        if not path.is_file():
            continue
        stripped = strip_frontend_comments(path.read_text(encoding="utf-8"))
        if not re.search(rf"\b{re.escape(required_call)}\s*\(", stripped):
            violations.append(
                Violation(
                    rule=RULE,
                    key=f"{relative}:1:missing-{required_call}",
                    path=relative,
                    line=1,
                    detail=(
                        f"does not call {required_call}; the explainer renderer must use "
                        "the shared fail-closed renderer chain instead of choosing a "
                        "capability locally (#1177)"
                    ),
                )
            )
    return violations


def _function_calls(node: ast.FunctionDef) -> set[str]:
    names: set[str] = set()
    for child in ast.walk(node):
        if isinstance(child, ast.Call):
            if isinstance(child.func, ast.Name):
                names.add(child.func.id)
            elif isinstance(child.func, ast.Attribute):
                names.add(child.func.attr)
    return names


def _backend_violations(root: Path) -> list[Violation]:
    violations: list[Violation] = []
    for relative, function_name, required_call in _REQUIRED_BACKEND_CALLS:
        path = root / relative
        if not path.is_file():
            continue
        tree = parse(path)
        functions = {
            node.name: node
            for node in ast.walk(tree)
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        }
        function = functions.get(function_name)
        if function is None:
            violations.append(
                Violation(
                    rule=RULE,
                    key=f"{relative}:1:missing-{function_name}",
                    path=relative,
                    line=1,
                    detail=(
                        f"expected `{function_name}` to consult the visual capability "
                        "registry via "
                        f"{required_call}; without it renderer selection bypasses the registry (#1177)"
                    ),
                )
            )
            continue
        if required_call not in _function_calls(function):
            violations.append(
                Violation(
                    rule=RULE,
                    key=f"{relative}:{function.lineno}:{function_name}",
                    path=relative,
                    line=function.lineno,
                    detail=(
                        f"`{function_name}` does not call `{required_call}`; renderer "
                        "and capability selection must read app/services/"
                        "visual_capability_routing.py instead of hardcoding a choice (#1177)"
                    ),
                )
            )
    return violations


def detect_learning_ui_renderer_capability(repository_root: Path) -> list[Violation]:
    return _frontend_violations(repository_root) + _backend_violations(
        repository_root
    )


def test_repository_renderer_uses_capability_registry() -> None:
    violations = detect_learning_ui_renderer_capability(REPOSITORY_ROOT)
    assert violations == [], "\n".join(v.render() for v in violations)
    assert_no_unexpected(RULE, violations, load_baseline())


def test_hardcoded_renderer_and_frontend_capability_fail(tmp_path: Path) -> None:
    renderer = tmp_path / "backend/app/services/learning_ui_renderer.py"
    renderer.parent.mkdir(parents=True)
    renderer.write_text(
        "def renderer_for_capability(capability_id):\n"
        "    return 'openui'\n",
        encoding="utf-8",
    )
    view = tmp_path / "frontend/src/components/workspace-host/ExplainerView.tsx"
    view.parent.mkdir(parents=True)
    view.write_text(
        "export function ExplainerView() {\n"
        "  const capabilityId = 'openui.answer_card'\n"
        "  return <div>{capabilityId}</div>\n"
        "}\n",
        encoding="utf-8",
    )
    violations = detect_learning_ui_renderer_capability(tmp_path)
    rendered = "\n".join(v.render() for v in violations)
    assert "backend/app/services/learning_ui_renderer.py:1" in rendered
    assert "renderer_for_capability" in rendered
    assert "capability_by_id" in rendered
    assert "frontend/src/components/workspace-host/ExplainerView.tsx:2" in rendered
    assert "openui.answer_card" in rendered
    assert "visual_capability_routing" in rendered
