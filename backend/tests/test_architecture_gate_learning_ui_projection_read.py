"""Architecture gate: the Learning UI reads the unified workspace projection only.

Formal learning structure must come from the single canonical projection owner
(``app/services/learning_workspace_projection.py``) through its public reader
``read_learning_workspace_projection``. Three bypasses recur:

* a handler builds its own projection by calling
  ``build_learning_workspace_projection`` directly instead of reading it through
  the projection reader;
* a Learning UI owner imports ``app.storage`` / ``sqlite3`` or executes SQL to
  assemble its own learning structure;
* a page/component reaches ``fetch`` / ``getTransport`` or the low-level
  transport directly instead of going through the typed clients and the
  canonical projection DTO.

Static limits: dynamic imports, computed attribute names and an injected
transport wrapper are invisible to this AST/text rule.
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

RULE = "LEARNING-UI-PROJECTION-READ"
REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
FRONTEND_PREFIXES = (
    "frontend/src/pages",
    "frontend/src/components",
    "frontend/src/lib/workspace",
    "frontend/src/lib/study-thread",
)
_FORBIDDEN_TRANSPORT = re.compile(
    r"\bfetch\s*\(|\bgetTransport\s*\(|\bfrom\s+['\"]@?/?lib/(?:transport|api)['\"]"
)
_PROJECTION_MARKERS = ("LearningWorkspaceProjection", "learning-workspace", "learningWorkspace")
_REQUIRED_READER_FILES = (
    "backend/app/services/learning_ui_selection.py",
    "backend/app/api/study_threads.py",
)
_PROJECTION_OWNER = "backend/app/services/learning_workspace_projection.py"


def _frontend_violations(root: Path) -> list[Violation]:
    violations: list[Violation] = []
    for relative, path in frontend_files(root, FRONTEND_PREFIXES):
        raw = path.read_text(encoding="utf-8")
        if relative.startswith("frontend/src/lib/clients/"):
            continue
        stripped = strip_frontend_comments(raw)
        if not any(marker in stripped for marker in _PROJECTION_MARKERS):
            continue
        for match in _FORBIDDEN_TRANSPORT.finditer(stripped):
            line = line_for_offset(stripped, match.start())
            violations.append(
                Violation(
                    rule=RULE,
                    key=f"{relative}:{line}:transport",
                    path=relative,
                    line=line,
                    detail=(
                        "direct fetch/getTransport bypasses the typed client and the "
                        "canonical LearningWorkspaceProjection DTO; read through "
                        "frontend/src/lib/clients + app.services."
                        "learning_workspace_projection.read_learning_workspace_projection (#1177)"
                    ),
                )
            )
    return violations


def _call_name(node: ast.AST) -> str | None:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return None


def _imported_names(tree: ast.AST) -> dict[str, list[tuple[int, str]]]:
    imports: dict[str, list[tuple[int, str]]] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imports.setdefault(alias.name, []).append(
                    (getattr(node, "lineno", 1), alias.name)
                )
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            for alias in node.names:
                imports.setdefault(module, []).append(
                    (getattr(node, "lineno", 1), f"{module}.{alias.name}")
                )
    return imports


def _backend_violations(root: Path) -> list[Violation]:
    violations: list[Violation] = []
    backend = root / "backend"
    if not (backend / "app").is_dir():
        return violations

    for _, module_path in iter_modules(backend):
        relative = module_path.relative_to(root).as_posix()
        tree = parse(module_path)
        parents: dict[ast.AST, ast.AST] = {}
        for parent in ast.walk(tree):
            for child in ast.iter_child_nodes(parent):
                parents[child] = parent

        # 1. No module outside the projection owner may call the builder.
        if relative != _PROJECTION_OWNER:
            for node in ast.walk(tree):
                if isinstance(node, ast.Call) and _call_name(node.func) == (
                    "build_learning_workspace_projection"
                ):
                    line = getattr(node, "lineno", 1)
                    owner = next(
                        (
                            parent.name
                            for parent in _ancestors(node, parents)
                            if isinstance(
                                parent,
                                (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef),
                            )
                        ),
                        "<module>",
                    )
                    violations.append(
                        Violation(
                            rule=RULE,
                            key=f"{relative}:{line}:build-bypass",
                            path=relative,
                            line=line,
                            detail=(
                                f"`{owner}` calls build_learning_workspace_projection "
                                "directly; consumers must read the canonical projection "
                                "through read_learning_workspace_projection (#1177)"
                            ),
                        )
                    )
            for module_name, aliases in _imported_names(tree).items():
                for line, imported in aliases:
                    if imported.endswith(".build_learning_workspace_projection"):
                        violations.append(
                            Violation(
                                rule=RULE,
                                key=f"{relative}:{line}:build-import",
                                path=relative,
                                line=line,
                                detail=(
                                    f"imports {imported} outside the projection owner; "
                                    "read through read_learning_workspace_projection (#1177)"
                                ),
                            )
                        )

        # 2. UI owners never reach storage/SQL and selection/api files must call the reader.
        ui_owner = (
            relative.startswith("backend/app/services/learning_ui_")
            or relative
            in {
                "backend/app/services/controlled_circuit_template.py",
                "backend/app/services/explainer_projection.py",
                "backend/app/api/study_threads.py",
            }
        )
        if ui_owner:
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        if alias.name == "sqlite3" or alias.name.startswith(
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
                                        f"imports `{alias.name}` in a Learning UI owner; "
                                        "read the canonical projection instead of raw storage (#1177)"
                                    ),
                                )
                            )
                elif isinstance(node, ast.ImportFrom):
                    module = node.module or ""
                    if module == "sqlite3" or module.startswith("app.storage"):
                        line = getattr(node, "lineno", 1)
                        violations.append(
                            Violation(
                                rule=RULE,
                                key=f"{relative}:{line}:storage-import",
                                path=relative,
                                line=line,
                                detail=(
                                    f"imports from `{module}` in a Learning UI owner; "
                                    "read the canonical projection instead of raw storage (#1177)"
                                ),
                            )
                        )
                elif isinstance(node, ast.Call) and _call_name(node.func) == "execute":
                    line = getattr(node, "lineno", 1)
                    violations.append(
                        Violation(
                            rule=RULE,
                            key=f"{relative}:{line}:sql-execute",
                            path=relative,
                            line=line,
                            detail=(
                                "executes SQL directly in a Learning UI owner; the formal "
                                "structure must come from the canonical projection reader (#1177)"
                            ),
                        )
                    )

        if relative in _REQUIRED_READER_FILES:
            referenced = {
                node.id
                for node in ast.walk(tree)
                if isinstance(node, ast.Name)
            } | {
                node.attr
                for node in ast.walk(tree)
                if isinstance(node, ast.Attribute)
            }
            if "read_learning_workspace_projection" not in referenced:
                violations.append(
                    Violation(
                        rule=RULE,
                        key=f"{relative}:1:reader-missing",
                        path=relative,
                        line=1,
                        detail=(
                            "never calls read_learning_workspace_projection; the Learning UI "
                            "must consume the unified LearningWorkspaceProjection (#1177)"
                        ),
                    )
                )
    return violations


def _ancestors(
    node: ast.AST, parents: dict[ast.AST, ast.AST]
) -> list[ast.AST]:
    chain: list[ast.AST] = []
    current = parents.get(node)
    while current is not None:
        chain.append(current)
        current = parents.get(current)
    return chain


def detect_learning_ui_projection_read(repository_root: Path) -> list[Violation]:
    return _frontend_violations(repository_root) + _backend_violations(
        repository_root
    )


def test_repository_learning_ui_reads_unified_projection() -> None:
    violations = detect_learning_ui_projection_read(REPOSITORY_ROOT)
    assert violations == [], "\n".join(v.render() for v in violations)
    assert_no_unexpected(RULE, violations, load_baseline())


def test_frontend_direct_fetch_fails_naming_file_and_projection(tmp_path: Path) -> None:
    page = tmp_path / "frontend/src/pages/StudyWorkbenchPage.tsx"
    page.parent.mkdir(parents=True)
    page.write_text(
        "export async function load() {\n"
        "  return fetch('/api/study-threads/t1/learning-workspace')\n"
        "}\n",
        encoding="utf-8",
    )
    violations = detect_learning_ui_projection_read(tmp_path)
    assert [(v.path, v.line) for v in violations] == [
        ("frontend/src/pages/StudyWorkbenchPage.tsx", 2)
    ]
    assert "LearningWorkspaceProjection" in violations[0].detail
    assert "fetch" in violations[0].detail


def test_builder_bypass_and_storage_in_ui_owner_fail(tmp_path: Path) -> None:
    api = tmp_path / "backend/app/api/study_threads.py"
    api.parent.mkdir(parents=True)
    api.write_text(
        "from app.storage import database\n"
        "from app.services import learning_workspace_projection as projection\n"
        "\n"
        "def get_learning_workspace(thread_id: str, db_path):\n"
        "    return projection.build_learning_workspace_projection(thread_id, db_path=db_path)\n",
        encoding="utf-8",
    )
    selection = tmp_path / "backend/app/services/learning_ui_selection.py"
    selection.parent.mkdir(parents=True)
    selection.write_text(
        "def choose(thread_id, db_path):\n"
        "    return {'selection': None}\n",
        encoding="utf-8",
    )
    violations = detect_learning_ui_projection_read(tmp_path)
    rendered = "\n".join(v.render() for v in violations)
    assert "backend/app/api/study_threads.py:1" in rendered
    assert "app.storage" in rendered
    assert "backend/app/api/study_threads.py:5" in rendered
    assert "build_learning_workspace_projection" in rendered
    assert "backend/app/services/learning_ui_selection.py:1" in rendered
    assert "read_learning_workspace_projection" in rendered
