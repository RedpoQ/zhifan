"""Architecture gate: pages must not build formal learning structure from material fields.

The unified ``LearningWorkspaceProjection`` (``app/services/learning_workspace_projection.py``)
is the only read model for formal learning structure. A page, component or
projection consumer that turns a material unit's ``keyPoints`` / ``difficulties``
(or raw backend material columns) into ``objectives`` / ``learningSteps`` /
``learningStructure`` creates a second, unrevisioned learning structure that no
longer agrees with the projection the learner saw.

Static limits: this rule matches object-literal keys and backend AST dict
literals, plus short same-statement assignments. Values reached through a
renamed helper, a computed property key or data loaded at runtime are invisible
here and remain an architecture-review question.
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
)
from tests.support.architecture_gate_frontend import (
    frontend_files,
    line_for_offset,
    strip_frontend_comments,
)

RULE = "LEARNING-UI-FORMAL-STRUCTURE"
REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
FRONTEND_PREFIXES = (
    "frontend/src/pages",
    "frontend/src/components",
    "frontend/src/lib/workspace",
    "frontend/src/lib/study-thread",
)
FORMAL_KEYS = frozenset(
    {
        "activeobjective",
        "learningobjectives",
        "objectives",
        "learningstructure",
        "learningsteps",
        "lessonsteps",
        "studyplan",
        "reviewqueue",
    }
)
_FRONTEND_FORMAL = re.compile(
    r"(?<![\w$])(activeObjective|learningObjectives|objectives|learningStructure|"
    r"learningSteps|lessonSteps|studyPlan|reviewQueue)\s*:\s*([^\n,}]*)"
)
_FRONTEND_ASSIGNMENT = re.compile(
    r"\b(?:const|let|var)\s+\w*(?:objective|structure|learningStep|lessonStep|studyPlan|reviewQueue)\w*\s*=\s*([^\n;]*)",
    re.IGNORECASE,
)
_MATERIAL_FRONTEND = re.compile(
    r"\b(keyPoints|difficulties|difficultyDescription|explanation|summary|rawText|"
    r"learningUnit|materialUnit)\b"
)
_MATERIAL_BACKEND = frozenset(
    {"key_points", "difficulties", "difficulty_description", "keyPoints"}
)


def _frontend_violations(root: Path) -> list[Violation]:
    violations: list[Violation] = []
    for relative, path in frontend_files(root, FRONTEND_PREFIXES):
        raw = path.read_text(encoding="utf-8")
        stripped = strip_frontend_comments(raw)
        for match in _FRONTEND_FORMAL.finditer(stripped):
            value = match.group(2)
            material = _MATERIAL_FRONTEND.search(value)
            if material is None:
                continue
            line = line_for_offset(stripped, match.start())
            key = match.group(1)
            term = material.group(1)
            violations.append(
                Violation(
                    rule=RULE,
                    key=f"{relative}:{line}:{key}",
                    path=relative,
                    line=line,
                    detail=(
                        f"`{key}` is assembled from source-material field `{term}`; "
                        "render the unified LearningWorkspaceProjection "
                        "(app/services/learning_workspace_projection.py) instead of "
                        "rebuilding formal learning structure from material fields (#1177)"
                    ),
                )
            )
        for match in _FRONTEND_ASSIGNMENT.finditer(stripped):
            value = match.group(1)
            material = _MATERIAL_FRONTEND.search(value)
            if material is None:
                continue
            line = line_for_offset(stripped, match.start())
            violations.append(
                Violation(
                    rule=RULE,
                    key=f"{relative}:{line}:assignment",
                    path=relative,
                    line=line,
                    detail=(
                        f"formal learning structure assignment reads source-material field "
                        f"`{material.group(1)}`; use the unified "
                        "LearningWorkspaceProjection instead (#1177)"
                    ),
                )
            )
    return violations


def _normalize_key(value: str) -> str:
    return value.replace("_", "").replace("-", "").lower()


def _node_text(node: ast.AST) -> str:
    try:
        return ast.unparse(node)
    except Exception:  # pragma: no cover - ast.unparse is available on supported Python
        return ""


def _owner_name(node: ast.AST, parents: dict[ast.AST, ast.AST]) -> str:
    current: ast.AST | None = node
    while current is not None:
        if isinstance(current, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            return current.name
        current = parents.get(current)
    return "<module>"


def _backend_violations(root: Path) -> list[Violation]:
    violations: list[Violation] = []
    backend = root / "backend"
    if not (backend / "app").is_dir():
        return violations
    for _, path in iter_modules(backend):
        tree = parse(path)
        parents: dict[ast.AST, ast.AST] = {}
        for parent in ast.walk(tree):
            for child in ast.iter_child_nodes(parent):
                parents[child] = parent
        relative = path.relative_to(root).as_posix()
        for node in ast.walk(tree):
            if not isinstance(node, ast.Dict):
                continue
            for key_node, value_node in zip(node.keys, node.values):
                if not isinstance(key_node, ast.Constant) or not isinstance(
                    key_node.value, str
                ):
                    continue
                if _normalize_key(key_node.value) not in FORMAL_KEYS:
                    continue
                names = {
                    sub.id
                    for sub in ast.walk(value_node)
                    if isinstance(sub, ast.Name)
                } | {
                    sub.attr
                    for sub in ast.walk(value_node)
                    if isinstance(sub, ast.Attribute)
                } | {
                    sub.value
                    for sub in ast.walk(value_node)
                    if isinstance(sub, ast.Constant) and isinstance(sub.value, str)
                }
                material = sorted(names & _MATERIAL_BACKEND)
                if not material:
                    continue
                line = getattr(node, "lineno", 1)
                owner = _owner_name(node, parents)
                violations.append(
                    Violation(
                        rule=RULE,
                        key=f"{relative}:{line}:{key_node.value}",
                        path=relative,
                        line=line,
                        detail=(
                            f"`{key_node.value}` in `{owner}` is built from source-material "
                            f"field `{material[0]}`; learning structure must come from the "
                            "unified LearningWorkspaceProjection, not material columns (#1177)"
                        ),
                    )
                )
    return violations


def detect_learning_ui_formal_structure(repository_root: Path) -> list[Violation]:
    return _frontend_violations(repository_root) + _backend_violations(repository_root)


def test_repository_has_no_material_assembled_formal_structure() -> None:
    violations = detect_learning_ui_formal_structure(REPOSITORY_ROOT)
    assert violations == [], "\n".join(v.render() for v in violations)
    assert_no_unexpected(RULE, violations, load_baseline())


def test_frontend_material_assembly_fails_with_file_and_semantics(tmp_path: Path) -> None:
    page = tmp_path / "frontend/src/pages/StudyWorkbenchPage.tsx"
    page.parent.mkdir(parents=True)
    page.write_text(
        "export function StudyWorkbenchPage({ unit }) {\n"
        "  const formal = { objectives: unit.keyPoints.map((title) => ({ title })) }\n"
        "  return <div>{formal.objectives.length}</div>\n"
        "}\n",
        encoding="utf-8",
    )
    violations = detect_learning_ui_formal_structure(tmp_path)
    assert [(v.path, v.line) for v in violations] == [
        ("frontend/src/pages/StudyWorkbenchPage.tsx", 2)
    ]
    detail = violations[0].detail
    assert "objectives" in detail
    assert "keyPoints" in detail
    assert "LearningWorkspaceProjection" in detail


def test_backend_material_dict_fails_with_symbol_and_file(tmp_path: Path) -> None:
    module = tmp_path / "backend/app/api/learning_units.py"
    module.parent.mkdir(parents=True)
    module.write_text(
        "def material_payload(row):\n"
        "    return {'objectives': [{'title': row['key_points'][0]}]}\n",
        encoding="utf-8",
    )
    violations = detect_learning_ui_formal_structure(tmp_path)
    assert len(violations) == 1
    violation = violations[0]
    assert violation.path == "backend/app/api/learning_units.py"
    assert violation.line == 2
    assert "material_payload" in violation.detail
    assert "objectives" in violation.detail
    assert "key_points" in violation.detail
