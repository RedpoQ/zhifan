"""Architecture gate: HTML renderers stay inside the frozen sandbox contract.

Controlled HTML may only reach a learner through the frozen contract: the
backend validates the exact CSP + script + style allowlist in
``explainer_document.validate_interactive_html``, every HTML persistence path
re-runs ``validate_explainer_document``, and the frontend puts the document in
one iframe owned by ``ExplainerSandboxFrame`` with exactly
``sandbox="allow-scripts"`` (never ``allow-same-origin`` or sibling tokens).
A raw iframe, a missing CSP check or a skipped validation call is a sandbox
bypass even when the current HTML happens to be safe.

Static limits: browser-enforced iframe attributes are checked as JSX text and
TSX blocks; an iframe injected at runtime through DOM APIs is invisible here.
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

RULE = "LEARNING-UI-HTML-SANDBOX"
REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
FRONTEND_IFRAME_PREFIXES = (
    "frontend/src/components",
    "frontend/src/pages",
    "frontend/src/lib",
)
SANDBOX_FRAME = "frontend/src/components/workspace-host/ExplainerSandboxFrame.tsx"
SANDBOX_OWNER = "frontend/src/components/workspace-host/ExplainerSandboxFrame.tsx"
_REQUIRED_SANDBOX_USERS = (
    "frontend/src/components/workspace-host/ExplainerView.tsx",
    "frontend/src/components/study-thread/ThreadExplainPane.tsx",
)
_IFRAME_TAG = re.compile(r"<iframe\b[^>]*>", re.IGNORECASE | re.DOTALL)
_SANDBOX_ATTR = re.compile(r"\bsandbox\s*=\s*\{?\s*(['\"])(.*?)\1")
_REQUIRED_BACKEND_CALLS = (
    (
        "backend/app/services/explainer_document.py",
        "validate_interactive_html",
        "_validate_csp_meta",
    ),
    (
        "backend/app/services/artifact_revision_validation.py",
        "validate_revision_document",
        "validate_explainer_document",
    ),
    (
        "backend/app/services/explainer_projection.py",
        "project_known_script",
        "validate_interactive_html",
    ),
)
_CSP_RENDER_PATHS = (
    (
        "backend/app/services/controlled_circuit_template.py",
        "_render_html",
        "CONTENT_SECURITY_POLICY",
    ),
)


def _frontend_violations(root: Path) -> list[Violation]:
    violations: list[Violation] = []
    for relative, path in frontend_files(root, FRONTEND_IFRAME_PREFIXES):
        if relative.endswith(".d.ts"):
            continue
        raw = path.read_text(encoding="utf-8")
        stripped = strip_frontend_comments(raw)
        tags = list(_IFRAME_TAG.finditer(stripped))
        if not tags:
            continue
        if relative != SANDBOX_OWNER:
            for tag in tags:
                line = line_for_offset(stripped, tag.start())
                violations.append(
                    Violation(
                        rule=RULE,
                        key=f"{relative}:{line}:raw-iframe",
                        path=relative,
                        line=line,
                        detail=(
                            "raw <iframe> bypasses ExplainerSandboxFrame; controlled HTML "
                            "must mount only through the single frozen sandbox frame with "
                            'sandbox="allow-scripts" (#1177)'
                        ),
                    )
                )
            continue
        for tag in tags:
            line = line_for_offset(stripped, tag.start())
            attr = _SANDBOX_ATTR.search(tag.group(0))
            if attr is None or attr.group(2) != "allow-scripts":
                value = None if attr is None else attr.group(2)
                violations.append(
                    Violation(
                        rule=RULE,
                        key=f"{relative}:{line}:sandbox",
                        path=relative,
                        line=line,
                        detail=(
                            f'<iframe> sandbox is {value!r}; it must be exactly '
                            '"allow-scripts" (no allow-same-origin, scripts + same origin '
                            "would escape the frozen sandbox contract) (#1177)"
                        ),
                    )
                )
    for relative in _REQUIRED_SANDBOX_USERS:
        path = root / relative
        if not path.is_file():
            continue
        stripped = strip_frontend_comments(path.read_text(encoding="utf-8"))
        if "<ExplainerSandboxFrame" not in stripped:
            violations.append(
                Violation(
                    rule=RULE,
                    key=f"{relative}:1:missing-sandbox-frame",
                    path=relative,
                    line=1,
                    detail=(
                        "interactive HTML does not render through ExplainerSandboxFrame; "
                        "the frozen sandbox contract is the only allowed mount (#1177)"
                    ),
                )
            )
    return violations


def _calls(node: ast.FunctionDef) -> set[str]:
    found: set[str] = set()
    for child in ast.walk(node):
        if isinstance(child, ast.Call):
            if isinstance(child.func, ast.Name):
                found.add(child.func.id)
            elif isinstance(child.func, ast.Attribute):
                found.add(child.func.attr)
    return found


def _names(node: ast.AST) -> set[str]:
    found: set[str] = set()
    for child in ast.walk(node):
        if isinstance(child, ast.Name):
            found.add(child.id)
        elif isinstance(child, ast.Attribute):
            found.add(child.attr)
    return found


def _function(tree: ast.AST, name: str) -> ast.FunctionDef | None:
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == name:
            return node
    return None


def _backend_violations(root: Path) -> list[Violation]:
    violations: list[Violation] = []
    for relative, function_name, required_call in _REQUIRED_BACKEND_CALLS:
        path = root / relative
        if not path.is_file():
            continue
        function = _function(parse(path), function_name)
        if function is None:
            violations.append(
                Violation(
                    rule=RULE,
                    key=f"{relative}:1:missing-{function_name}",
                    path=relative,
                    line=1,
                    detail=(
                        f"missing `{function_name}`; the sandbox contract requires this "
                        f"validator boundary to call `{required_call}` (#1177)"
                    ),
                )
            )
            continue
        if required_call not in _calls(function):
            violations.append(
                Violation(
                    rule=RULE,
                    key=f"{relative}:{function.lineno}:{function_name}",
                    path=relative,
                    line=function.lineno,
                    detail=(
                        f"`{function_name}` does not call `{required_call}`; controlled "
                        "HTML bypasses the frozen CSP/script sandbox validator (#1177)"
                    ),
                )
            )
    for relative, function_name, required_name in _CSP_RENDER_PATHS:
        path = root / relative
        if not path.is_file():
            continue
        function = _function(parse(path), function_name)
        if function is None or required_name not in _names(function):
            line = function.lineno if function is not None else 1
            violations.append(
                Violation(
                    rule=RULE,
                    key=f"{relative}:{line}:{function_name}-csp",
                    path=relative,
                    line=line,
                    detail=(
                        f"`{function_name}` does not embed `{required_name}` into the "
                        "rendered controlled HTML; the frozen sandbox contract requires "
                        "the exact CSP meta before assets (#1177)"
                    ),
                )
            )
    return violations


def detect_learning_ui_html_sandbox(repository_root: Path) -> list[Violation]:
    return _frontend_violations(repository_root) + _backend_violations(
        repository_root
    )


def test_repository_html_stays_in_frozen_sandbox() -> None:
    violations = detect_learning_ui_html_sandbox(REPOSITORY_ROOT)
    assert violations == [], "\n".join(v.render() for v in violations)
    assert_no_unexpected(RULE, violations, load_baseline())


def test_raw_iframe_and_escaping_sandbox_fail(tmp_path: Path) -> None:
    view = tmp_path / "frontend/src/components/workspace-host/ExplainerView.tsx"
    view.parent.mkdir(parents=True)
    view.write_text(
        "export function ExplainerView() {\n"
        "  return <iframe sandbox=\"allow-scripts allow-same-origin\" srcDoc={html} />\n"
        "}\n",
        encoding="utf-8",
    )
    violations = detect_learning_ui_html_sandbox(tmp_path)
    rendered = "\n".join(v.render() for v in violations)
    assert "frontend/src/components/workspace-host/ExplainerView.tsx:2" in rendered
    assert "raw <iframe>" in rendered
    assert "ExplainerSandboxFrame" in rendered

    frame = tmp_path / SANDBOX_FRAME
    frame.write_text(
        "export function ExplainerSandboxFrame() {\n"
        "  return <iframe sandbox=\"allow-scripts allow-same-origin\" srcDoc={html} />\n"
        "}\n",
        encoding="utf-8",
    )
    violations = detect_learning_ui_html_sandbox(tmp_path)
    frame_render = "\n".join(v.render() for v in violations)
    assert "ExplainerSandboxFrame.tsx:2" in frame_render
    assert "sandbox is 'allow-scripts allow-same-origin'" in frame_render
    assert "allow-same-origin" in frame_render


def test_backend_missing_csp_and_validation_call_fail(tmp_path: Path) -> None:
    document = tmp_path / "backend/app/services/explainer_document.py"
    document.parent.mkdir(parents=True)
    document.write_text(
        "def validate_interactive_html(html):\n"
        "    return None\n",
        encoding="utf-8",
    )
    revision = tmp_path / "backend/app/services/artifact_revision_validation.py"
    revision.write_text(
        "def validate_revision_document(kind, document):\n"
        "    return None\n",
        encoding="utf-8",
    )
    circuit = tmp_path / "backend/app/services/controlled_circuit_template.py"
    circuit.write_text(
        "def _render_html(inputs, boundary):\n"
        "    return '<html></html>'\n",
        encoding="utf-8",
    )
    violations = detect_learning_ui_html_sandbox(tmp_path)
    rendered = "\n".join(v.render() for v in violations)
    assert "backend/app/services/explainer_document.py:1" in rendered
    assert "_validate_csp_meta" in rendered
    assert "backend/app/services/artifact_revision_validation.py:1" in rendered
    assert "validate_explainer_document" in rendered
    assert "backend/app/services/controlled_circuit_template.py:1" in rendered
    assert "CONTENT_SECURITY_POLICY" in rendered
