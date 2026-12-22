"""Architecture gate: OpenUI and HTML share one learning-fact contract.

The learning facts around an activity — activity/objective identity, revision
binding, submission owner/entry, selected capability and mastery neutrality —
are owned once by ``backend/app/services/learning_ui_contract.py``. OpenUI
(``learning_ui_renderer.py`` + ``controlled_circuit_template.py``) and the HTML
path must import those definitions, not each keep their own copy. On the client,
the HTML ``interactive_html`` decoder is content-only: it must not define or
consume learning-fact fields, and the OpenUI adapter must not write submissions
or observations itself — the shared host callback does that through the artifact
client.

``text.markdown`` is a capability id owned by the registry
(``app/services/visual_capability_routing.py``) and exposed once as
``TEXT_FALLBACK_ID`` in the contract. It may be named literally only in the
registry entries themselves, the contract constant, and two declared
preferred-chain reference tables (``learning_ui_selection.py`` and
``agent/teaching_turn_guidance.py``); those two sites reference a capability in
a preference chain rather than re-declaring a fact constant, so they are
explicitly listed. Every other module must import ``TEXT_FALLBACK_ID`` instead
of writing the literal, so a second fallback-id constant cannot be introduced
elsewhere.

Static limits: a duplicate fact written as a computed property key or a value
passed through an opaque helper is invisible here.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

from tests.architecture_gate_support import (
    Violation,
    assert_no_unexpected,
    iter_modules,
    load_baseline,
    parse,
    string_constants,
)
from tests.support.architecture_gate_frontend import (
    frontend_files,
    line_for_offset,
    strip_frontend_comments,
)

RULE = "LEARNING-UI-FACT-OWNERSHIP"
REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
CONTRACT_MODULE = "backend/app/services/learning_ui_contract.py"
CONTRACT_VALUES = {
    "SUBMIT_ACTION": "submit-answer",
    "SUBMISSION_OWNER": "app.services.artifact_service",
    "SUBMISSION_ENTRY": "submit_artifact_answer",
    "TEXT_FALLBACK_ID": "text.markdown",
    "ANSWER_SCHEMA_REF": "openui:catalog_v2:shortAnswer",
}
_TEXT_FALLBACK_ID = CONTRACT_VALUES["TEXT_FALLBACK_ID"]
_UNIQUE_VALUES = (
    "submit-answer",
    "app.services.artifact_service",
    "submit_artifact_answer",
    "openui:catalog_v2:shortAnswer",
    _TEXT_FALLBACK_ID,
)
_ALLOWED_LITERAL_FILES = {
    CONTRACT_MODULE,
    "backend/app/services/visual_capability_routing.py",
}
_TEXT_FALLBACK_REFERENCE_FILES = {
    "backend/app/services/learning_ui_selection.py",
    "backend/app/services/agent/teaching_turn_guidance.py",
}
_REQUIRED_IMPORTS = {
    "backend/app/services/controlled_circuit_template.py": {
        "SUBMIT_ACTION",
        "SUBMISSION_OWNER",
        "SUBMISSION_ENTRY",
        "TEXT_FALLBACK_ID",
        "ANSWER_SCHEMA_REF",
        "RevisionBinding",
        "ActivityIdentity",
        "LearnerAction",
    },
    "backend/app/services/learning_ui_renderer.py": {
        "TEXT_FALLBACK_ID",
        "RevisionBinding",
        "ActivityIdentity",
        "LearnerAction",
    },
}
_REQUIRED_CONTRACT_NAMES = set(CONTRACT_VALUES) | {
    "RevisionBinding",
    "ActivityIdentity",
    "LearnerAction",
}
_FRONTEND_HTML_DECODER = "frontend/src/lib/workspace/explainer-artifact.ts"
_HTML_FORBIDDEN_FACTS = re.compile(
    r"\b(activityId|activityKind|objectiveId|submissionOwner|submissionEntry|"
    r"activityEffect|masteryClaim|observationId|contractRevision|selectedCapability|"
    r"capabilityId|learningObservation)\b"
)
_FRONTEND_OPENUI_ADAPTER = (
    "frontend/src/components/workspace-host/openui/openui-adapter.ts"
)
_OPENUI_ADAPTER_FORBIDDEN = re.compile(
    r"\bsubmitArtifactAnswer\b|\brecordObservation\b|\bsubmitEvidence\b|"
    r"\bfrom\s+['\"]@?/?lib/clients/artifacts['\"]"
)
_BACKEND_FORBIDDEN_IMPORTS = (
    "app.storage",
    "sqlite3",
)
_BACKEND_FORBIDDEN_CALLS = frozenset(
    {
        "record_observation",
        "start_activity",
        "complete_activity",
        "submit_artifact_answer",
        "edit_artifact_revision",
    }
)
_TEMPLATE_OWNER_FILES = (
    "backend/app/services/controlled_circuit_template.py",
    "backend/app/services/learning_ui_renderer.py",
    "backend/app/services/learning_ui_selection.py",
    "backend/app/services/learning_ui_contract.py",
    "backend/app/services/explainer_projection.py",
)


def _contract_assignments(tree: ast.Module) -> dict[str, ast.AST]:
    found: dict[str, ast.AST] = {}
    for node in tree.body:
        if isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            for target in targets:
                if isinstance(target, ast.Name):
                    found[target.id] = node.value
    return found


def _backend_violations(root: Path) -> list[Violation]:
    violations: list[Violation] = []
    contract_path = root / CONTRACT_MODULE
    contract_tree: ast.Module | None = None
    if contract_path.is_file():
        contract_tree = parse(contract_path)
        assignments = _contract_assignments(contract_tree)
        for name, expected in CONTRACT_VALUES.items():
            value_node = assignments.get(name)
            actual = (
                value_node.value
                if isinstance(value_node, ast.Constant)
                else None
            )
            if actual != expected:
                violations.append(
                    Violation(
                        rule=RULE,
                        key=f"{CONTRACT_MODULE}:1:{name}",
                        path=CONTRACT_MODULE,
                        line=getattr(value_node, "lineno", 1) if value_node else 1,
                        detail=(
                            f"shared contract constant `{name}` is {actual!r}, expected "
                            f"{expected!r}; OpenUI and HTML must share this one definition (#1177)"
                        ),
                    )
                )
        class_names = {
            node.name
            for node in contract_tree.body
            if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
        }
        missing_names = sorted(_REQUIRED_CONTRACT_NAMES - set(assignments) - class_names)
        if missing_names:
            violations.append(
                Violation(
                    rule=RULE,
                    key=f"{CONTRACT_MODULE}:1:missing-shared-facts",
                    path=CONTRACT_MODULE,
                    line=1,
                    detail=(
                        f"shared contract is missing {missing_names}; both OpenUI and HTML "
                        "paths must consume the single learning-fact owner (#1177)"
                    ),
                )
            )

    backend = root / "backend"
    if not (backend / "app").is_dir():
        return violations
    for _, path in iter_modules(backend):
        relative = path.relative_to(root).as_posix()
        tree = parse(path)

        for value, line in string_constants(tree):
            if value not in _UNIQUE_VALUES:
                continue
            allowed = relative in _ALLOWED_LITERAL_FILES or (
                value == _TEXT_FALLBACK_ID
                and relative in _TEXT_FALLBACK_REFERENCE_FILES
            )
            if allowed:
                continue
            if value == _TEXT_FALLBACK_ID:
                detail = (
                    "duplicates capability id `text.markdown`; it may appear only in "
                    "app/services/visual_capability_routing.py registry entries, the "
                    f"TEXT_FALLBACK_ID constant in {CONTRACT_MODULE}, or the declared "
                    "preferred-chain reference sites "
                    f"{sorted(_TEXT_FALLBACK_REFERENCE_FILES)}; import TEXT_FALLBACK_ID "
                    "instead of re-declaring it elsewhere (#1177)"
                )
            else:
                detail = (
                    f"duplicates shared learning fact literal `{value}`; "
                    f"import it from {CONTRACT_MODULE} instead of maintaining "
                    "a second copy in the OpenUI/HTML path (#1177)"
                )
            violations.append(
                Violation(
                    rule=RULE,
                    key=f"{relative}:{line}:duplicate-{value}",
                    path=relative,
                    line=line,
                    detail=detail,
                )
            )

        required = _REQUIRED_IMPORTS.get(relative)
        if required is not None:
            imported_from_contract: set[str] = set()
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom) and node.module == (
                    "app.services.learning_ui_contract"
                ):
                    imported_from_contract.update(alias.name for alias in node.names)
            missing = sorted(required - imported_from_contract)
            if missing:
                violations.append(
                    Violation(
                        rule=RULE,
                        key=f"{relative}:1:missing-contract-imports",
                        path=relative,
                        line=1,
                        detail=(
                            f"does not import {missing} from app.services.learning_ui_contract; "
                            "OpenUI and HTML must not maintain separate learning facts "
                            "(#1177)"
                        ),
                    )
                )

        if relative in _TEMPLATE_OWNER_FILES:
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        if alias.name in _BACKEND_FORBIDDEN_IMPORTS or alias.name.startswith(
                            "app.storage"
                        ):
                            line = getattr(node, "lineno", 1)
                            violations.append(
                                Violation(
                                    rule=RULE,
                                    key=f"{relative}:{line}:storage-import",
                                    path=relative,
                                    line=line,
                                    detail=(
                                        f"learning-fact owner imports `{alias.name}`; "
                                        "templates/renderers must not write activity, "
                                        "observation or artifact facts themselves (#1177)"
                                    ),
                                )
                            )
                elif isinstance(node, ast.ImportFrom):
                    module = node.module or ""
                    if module in _BACKEND_FORBIDDEN_IMPORTS or module.startswith(
                        "app.storage"
                    ):
                        line = getattr(node, "lineno", 1)
                        violations.append(
                            Violation(
                                rule=RULE,
                                key=f"{relative}:{line}:storage-import",
                                path=relative,
                                line=line,
                                detail=(
                                    f"learning-fact owner imports `{module}`; "
                                    "templates/renderers must not write activity, "
                                    "observation or artifact facts themselves (#1177)"
                                ),
                            )
                        )
                elif isinstance(node, ast.Call):
                    name = (
                        node.func.id
                        if isinstance(node.func, ast.Name)
                        else node.func.attr
                        if isinstance(node.func, ast.Attribute)
                        else None
                    )
                    if name in _BACKEND_FORBIDDEN_CALLS:
                        line = getattr(node, "lineno", 1)
                        violations.append(
                            Violation(
                                rule=RULE,
                                key=f"{relative}:{line}:write-call-{name}",
                                path=relative,
                                line=line,
                                detail=(
                                    f"learning-fact owner calls `{name}`; OpenUI/HTML "
                                    "contract and renderer owners must be read/format-only, "
                                    "writes belong to artifact/activity owners (#1177)"
                                ),
                            )
                        )
    return violations


def _frontend_violations(root: Path) -> list[Violation]:
    violations: list[Violation] = []
    html_decoder = root / _FRONTEND_HTML_DECODER
    if html_decoder.is_file():
        stripped = strip_frontend_comments(html_decoder.read_text(encoding="utf-8"))
        for match in _HTML_FORBIDDEN_FACTS.finditer(stripped):
            line = line_for_offset(stripped, match.start())
            violations.append(
                Violation(
                    rule=RULE,
                    key=f"{_FRONTEND_HTML_DECODER}:{line}:{match.group(1)}",
                    path=_FRONTEND_HTML_DECODER,
                    line=line,
                    detail=(
                        f"HTML explainer decoder declares learning fact `{match.group(1)}`; "
                        "interactive_html is content-only and must not maintain a second "
                        "copy of OpenUI activity/objective/submission facts (#1177)"
                    ),
                )
            )
    adapter = root / _FRONTEND_OPENUI_ADAPTER
    if adapter.is_file():
        stripped = strip_frontend_comments(adapter.read_text(encoding="utf-8"))
        for match in _OPENUI_ADAPTER_FORBIDDEN.finditer(stripped):
            line = line_for_offset(stripped, match.start())
            violations.append(
                Violation(
                    rule=RULE,
                    key=f"{_FRONTEND_OPENUI_ADAPTER}:{line}:fact-write",
                    path=_FRONTEND_OPENUI_ADAPTER,
                    line=line,
                    detail=(
                        f"OpenUI adapter references `{match.group(0)}`; submissions and "
                        "observations belong to the shared host callback/artifact client, "
                        "not a second OpenUI-local fact writer (#1177)"
                    ),
                )
            )
    return violations


def detect_learning_ui_fact_ownership(repository_root: Path) -> list[Violation]:
    return _backend_violations(repository_root) + _frontend_violations(
        repository_root
    )


def test_repository_shares_one_learning_fact_contract() -> None:
    violations = detect_learning_ui_fact_ownership(REPOSITORY_ROOT)
    assert violations == [], "\n".join(v.render() for v in violations)
    assert_no_unexpected(RULE, violations, load_baseline())


def test_duplicate_fact_and_html_learning_fields_fail(tmp_path: Path) -> None:
    contract = tmp_path / CONTRACT_MODULE
    contract.parent.mkdir(parents=True)
    contract.write_text(
        'SUBMIT_ACTION = "submit-answer"\n'
        'SUBMISSION_OWNER = "app.services.artifact_service"\n'
        'SUBMISSION_ENTRY = "submit_artifact_answer"\n'
        'TEXT_FALLBACK_ID = "text.markdown"\n'
        'ANSWER_SCHEMA_REF = "openui:catalog_v2:shortAnswer"\n'
        "class RevisionBinding: pass\n"
        "class ActivityIdentity: pass\n"
        "class LearnerAction: pass\n",
        encoding="utf-8",
    )
    circuit = tmp_path / "backend/app/services/controlled_circuit_template.py"
    circuit.parent.mkdir(parents=True, exist_ok=True)
    circuit.write_text(
        'SUBMISSION_OWNER = "app.services.artifact_service"\n'
        "def build(capability):\n"
        "    return {'owner': SUBMISSION_OWNER}\n",
        encoding="utf-8",
    )
    decoder = tmp_path / _FRONTEND_HTML_DECODER
    decoder.parent.mkdir(parents=True)
    decoder.write_text(
        "export function decodeArtifact(value: any) {\n"
        "  return { activityId: value.activityId, objectiveId: value.objectiveId }\n"
        "}\n",
        encoding="utf-8",
    )
    adapter = tmp_path / _FRONTEND_OPENUI_ADAPTER
    adapter.parent.mkdir(parents=True, exist_ok=True)
    adapter.write_text(
        "export function submit() {\n"
        "  return submitArtifactAnswer({ answer: 'x' })\n"
        "}\n",
        encoding="utf-8",
    )
    violations = detect_learning_ui_fact_ownership(tmp_path)
    rendered = "\n".join(v.render() for v in violations)
    assert "controlled_circuit_template.py:1" in rendered
    assert "duplicates shared learning fact literal" in rendered
    assert "app.services.learning_ui_contract" in rendered
    assert "controlled_circuit_template.py:1:missing-contract-imports" in "\n".join(
        v.key for v in violations
    )
    assert f"{_FRONTEND_HTML_DECODER}:2" in rendered
    assert "activityId" in rendered
    assert "content-only" in rendered
    assert f"{_FRONTEND_OPENUI_ADAPTER}:2" in rendered
    assert "submitArtifactAnswer" in rendered


def test_text_fallback_capability_id_literal_outside_owners_fails(
    tmp_path: Path,
) -> None:
    unrelated = tmp_path / "backend/app/services/unrelated.py"
    unrelated.parent.mkdir(parents=True)
    unrelated.write_text('X = "text.markdown"\n', encoding="utf-8")
    violations = detect_learning_ui_fact_ownership(tmp_path)
    assert len(violations) == 1
    violation = violations[0]
    assert violation.path == "backend/app/services/unrelated.py"
    assert violation.line == 1
    assert violation.key == "backend/app/services/unrelated.py:1:duplicate-text.markdown"
    assert "text.markdown" in violation.detail
    assert "TEXT_FALLBACK_ID" in violation.detail
    assert "visual_capability_routing.py" in violation.detail


def test_declared_text_fallback_reference_sites_are_allowed(tmp_path: Path) -> None:
    for relative in (
        "backend/app/services/learning_ui_selection.py",
        "backend/app/services/agent/teaching_turn_guidance.py",
    ):
        path = tmp_path / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            'PREFERRED = ("openui.markdown", "text.markdown")\n',
            encoding="utf-8",
        )
    violations = detect_learning_ui_fact_ownership(tmp_path)
    assert violations == []
