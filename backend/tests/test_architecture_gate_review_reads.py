"""G5: API GET handlers may only open read-only database connections.

The AST detector covers decorated GET handlers throughout ``app/api``.
See ``docs/ARCHITECTURE_GATE.md`` for the import forms and static limits.
"""
from __future__ import annotations

import ast
from importlib.util import resolve_name
from pathlib import Path

import pytest

from tests.architecture_gate_support import (
    Violation,
    assert_no_unexpected,
    backend_root,
    iter_modules,
    load_baseline,
    parse,
)

RULE = "G5"

API_PACKAGE = "app/api"

#: The read-only entries this repository actually has.
READ_ENTRY_NAMES = frozenset({"get_readonly_connection", "readonly_connection"})
#: Entries that open or create a writable database.
WRITE_ENTRY_NAMES = frozenset({"connection", "get_connection", "init_database"})
#: Modules that expose those entries.
STORAGE_MODULES = frozenset({"app.storage", "app.storage.database"})


# ---------------------------------------------------------------------------
# Static helpers
# ---------------------------------------------------------------------------


def _dotted(node: ast.AST) -> str | None:
    """``a.b.c`` for an attribute chain rooted at a name, otherwise ``None``."""
    parts: list[str] = []
    current = node
    while isinstance(current, ast.Attribute):
        parts.append(current.attr)
        current = current.value
    if not isinstance(current, ast.Name):
        return None
    parts.append(current.id)
    return ".".join(reversed(parts))


def _storage_bindings(package: str, tree: ast.Module) -> tuple[set[str], dict[str, str]]:
    names: set[str] = set()
    aliases: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            module = ("." * node.level) + (node.module or "")
            try:
                module = resolve_name(module, package)
            except ImportError:
                continue
            for alias in node.names:
                local = alias.asname or alias.name
                if module in STORAGE_MODULES and alias.name in WRITE_ENTRY_NAMES:
                    names.add(local)
                qualified = f"{module}.{alias.name}"
                if qualified in STORAGE_MODULES:
                    aliases[local] = qualified
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name in STORAGE_MODULES and alias.asname is not None:
                    aliases[alias.asname] = alias.name
    return names, aliases


def write_calls(
    handler: ast.FunctionDef | ast.AsyncFunctionDef,
    *,
    names: set[str],
    aliases: dict[str, str],
) -> list[tuple[int, str]]:
    """Return the line and spelling of write entry calls in the handler body."""
    calls: list[tuple[int, str]] = []
    nodes = (node for statement in handler.body for node in ast.walk(statement))
    for child in nodes:
        if not isinstance(child, ast.Call):
            continue
        func = child.func
        if isinstance(func, ast.Name) and func.id in names:
            calls.append((child.lineno, func.id))
            continue
        if not isinstance(func, ast.Attribute) or func.attr not in WRITE_ENTRY_NAMES:
            continue
        head = _dotted(func.value)
        if head is None:
            continue
        package, _, suffix = head.partition(".")
        module = aliases.get(package, package) + (f".{suffix}" if suffix else "")
        if module in STORAGE_MODULES:
            calls.append((child.lineno, f"{head}.{func.attr}"))
    return sorted(calls)


def _is_get_decorator(decorator: ast.AST) -> bool:
    if not isinstance(decorator, ast.Call) or not isinstance(decorator.func, ast.Attribute):
        return False
    if decorator.func.attr == "get":
        return True
    if decorator.func.attr != "api_route":
        return False
    for keyword in decorator.keywords:
        if keyword.arg != "methods" or not isinstance(keyword.value, (ast.List, ast.Tuple)):
            continue
        for element in keyword.value.elts:
            if (
                isinstance(element, ast.Constant)
                and isinstance(element.value, str)
                and element.value.upper() == "GET"
            ):
                return True
    return False


def get_handlers(tree: ast.Module) -> list[ast.FunctionDef | ast.AsyncFunctionDef]:
    return [
        node
        for node in tree.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        and any(_is_get_decorator(item) for item in node.decorator_list)
    ]


def detect_api_get_write_connections(root: Path) -> list[Violation]:
    """GET handlers under ``root/app/api`` that open a write connection."""
    violations: list[Violation] = []
    for module, path in iter_modules(root, API_PACKAGE):
        relative = path.relative_to(root).as_posix()
        tree = parse(path)
        names, aliases = _storage_bindings(module.rpartition(".")[0], tree)
        for handler in get_handlers(tree):
            for ordinal, (line, spelling) in enumerate(
                write_calls(handler, names=names, aliases=aliases), start=1
            ):
                suffix = "" if ordinal == 1 else f"#{ordinal}"
                violations.append(
                    Violation(
                        rule=RULE,
                        key=f"{relative} -> {handler.name}{suffix}",
                        path=relative,
                        line=line,
                        detail=(
                            f"GET handler {handler.name} opens a writable connection "
                            f"through {spelling}; use get_readonly_connection"
                        ),
                    )
                )
    return sorted(violations, key=lambda item: (item.path, item.line))


# ---------------------------------------------------------------------------
# Synthetic trees: the gate must fail on an injected violation.
# ---------------------------------------------------------------------------


def _write_tree(tmp_path: Path, files: dict[str, str]) -> Path:
    for relative, source in files.items():
        target = tmp_path / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(source, encoding="utf-8", newline="\n")
    return tmp_path


def _detect_one(tmp_path: Path, relative: str, source: str) -> list[Violation]:
    return detect_api_get_write_connections(_write_tree(tmp_path, {relative: source}))


# ---------------------------------------------------------------------------
# Gate tests against the real repository
# ---------------------------------------------------------------------------


def test_real_repository_gets_do_not_open_writable_connections() -> None:
    violations = detect_api_get_write_connections(backend_root())

    assert load_baseline()[RULE] == {}
    assert_no_unexpected(RULE, violations, load_baseline())
    assert violations == []


def test_detector_recognises_the_real_review_get_handlers() -> None:
    """Anti-vacuous guard: the scan is not empty and the read entry is used."""
    root = backend_root()
    tree = parse(root / "app" / "api" / "review_tasks.py")
    handlers = [handler.name for handler in get_handlers(tree)]
    read_calls = [
        node.lineno
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr in READ_ENTRY_NAMES
    ]

    assert {
        "get_review_tasks",
        "get_review_task_detail",
        "get_validation_question",
    } <= set(handlers)
    assert read_calls
    assert detect_api_get_write_connections(root) == []


# ---------------------------------------------------------------------------
# Negative tests: injected violations must be detected.
# ---------------------------------------------------------------------------


def test_module_attribute_write_connection_is_detected(tmp_path: Path) -> None:
    source = (
        "from app.storage import database\n"
        "\n"
        "\n"
        "@router.get('/review-tasks')\n"
        "def list_tasks():\n"
        "    with database.connection(database.get_default_database_path()) as conn:\n"
        "        return conn.execute('SELECT 1').fetchall()\n"
    )

    violations = _detect_one(tmp_path, "app/api/review_tasks.py", source)

    assert [violation.key for violation in violations] == [
        "app/api/review_tasks.py -> list_tasks"
    ]
    assert violations[0].rule == RULE
    assert violations[0].line == 6
    assert "database.connection" in violations[0].detail


def test_direct_import_write_connection_is_detected(tmp_path: Path) -> None:
    source = (
        "from app.storage.database import get_connection\n"
        "\n"
        "\n"
        "@router.get('/review-schedules')\n"
        "def list_schedules():\n"
        "    conn = get_connection()\n"
        "    return conn.execute('SELECT 1').fetchall()\n"
    )

    violations = _detect_one(tmp_path, "app/api/review_sessions.py", source)

    assert [violation.line for violation in violations] == [6]
    assert "get_connection" in violations[0].detail


def test_api_route_decorator_with_get_method_is_detected(tmp_path: Path) -> None:
    source = (
        "from app.storage import connection\n"
        "\n"
        "\n"
        "@router.api_route('/review-tasks', methods=['GET'])\n"
        "def list_tasks():\n"
        "    with connection() as conn:\n"
        "        return conn.execute('SELECT 1').fetchall()\n"
    )

    violations = _detect_one(tmp_path, "app/api/review_tasks.py", source)

    assert [violation.line for violation in violations] == [6]


def test_dotted_module_path_is_detected(tmp_path: Path) -> None:
    source = (
        "import app.storage.database as db\n"
        "\n"
        "\n"
        "@router.get('/review-tasks')\n"
        "def list_tasks():\n"
        "    return db.init_database()\n"
    )

    violations = _detect_one(tmp_path, "app/api/review_tasks.py", source)

    assert [violation.line for violation in violations] == [6]
    assert "init_database" in violations[0].detail


def test_a_renamed_import_is_detected(tmp_path: Path) -> None:
    source = (
        "from app.storage.database import connection as writer\n"
        "\n"
        "\n"
        "@router.get('/review-tasks')\n"
        "def list_tasks():\n"
        "    with writer() as conn:\n"
        "        return conn.execute('SELECT 1').fetchall()\n"
    )

    violations = _detect_one(tmp_path, "app/api/review_tasks.py", source)

    assert [violation.line for violation in violations] == [6]
    assert "writer" in violations[0].detail


def test_two_write_connections_in_one_handler_are_both_reported(
    tmp_path: Path,
) -> None:
    source = (
        "from app.storage import database\n"
        "\n"
        "\n"
        "@router.get('/review-tasks')\n"
        "def list_tasks():\n"
        "    database.init_database()\n"
        "    with database.connection() as conn:\n"
        "        return conn.execute('SELECT 1').fetchall()\n"
    )

    violations = _detect_one(tmp_path, "app/api/review_tasks.py", source)

    assert [violation.key for violation in violations] == [
        "app/api/review_tasks.py -> list_tasks",
        "app/api/review_tasks.py -> list_tasks#2",
    ]
    assert [violation.line for violation in violations] == [6, 7]


def test_several_review_modules_are_reported_in_a_stable_order(
    tmp_path: Path,
) -> None:
    source = (
        "from app.storage import database\n"
        "\n"
        "\n"
        "@router.get('/x')\n"
        "def read():\n"
        "    return database.get_connection()\n"
    )
    root = _write_tree(
        tmp_path,
        {
            "app/api/review_tasks.py": source,
            "app/api/review_sessions.py": source,
        },
    )

    violations = detect_api_get_write_connections(root)

    assert [violation.path for violation in violations] == [
        "app/api/review_sessions.py",
        "app/api/review_tasks.py",
    ]


# ---------------------------------------------------------------------------
# False-positive tests: read-only and out-of-scope shapes stay green.
# ---------------------------------------------------------------------------


def test_readonly_connection_entries_are_not_detected(tmp_path: Path) -> None:
    source = (
        "from contextlib import closing\n"
        "\n"
        "from app.storage import database\n"
        "from app.storage.database import get_readonly_connection, readonly_connection\n"
        "\n"
        "\n"
        "@router.get('/review-tasks')\n"
        "def list_tasks():\n"
        "    with closing(get_readonly_connection(database.get_default_database_path())) as conn:\n"
        "        first = conn.execute('SELECT 1').fetchall()\n"
        "    with readonly_connection(database.get_default_database_path()) as conn:\n"
        "        return first + conn.execute('SELECT 1').fetchall()\n"
    )

    violations = _detect_one(tmp_path, "app/api/review_tasks.py", source)

    assert violations == []


def test_write_connection_in_a_post_handler_is_not_detected(tmp_path: Path) -> None:
    source = (
        "from app.storage import database\n"
        "\n"
        "\n"
        "@router.post('/review-tasks/{id}/start')\n"
        "def start_task(id: str):\n"
        "    with database.connection() as conn:\n"
        "        conn.execute('UPDATE review_tasks SET status = 1')\n"
        "    return {}\n"
    )

    violations = _detect_one(tmp_path, "app/api/review_tasks.py", source)

    assert violations == []


def test_write_connection_outside_a_handler_is_not_detected(tmp_path: Path) -> None:
    source = (
        "from app.storage import database\n"
        "\n"
        "\n"
        "def _migrate():\n"
        "    with database.connection() as conn:\n"
        "        conn.execute('SELECT 1')\n"
        "\n"
        "\n"
        "@router.get('/review-tasks')\n"
        "def list_tasks():\n"
        "    return []\n"
    )

    violations = _detect_one(tmp_path, "app/api/review_tasks.py", source)

    assert violations == []


@pytest.mark.parametrize("relative", ["app/api/documents.py", "app/api/library/documents.py"])
def test_non_review_api_modules_are_checked(tmp_path: Path, relative: str) -> None:
    source = (
        "from app import storage as db\n"
        "\n"
        "@router.get('/documents')\n"
        "async def list_documents():\n"
        "    return db.database.get_connection()\n"
    )

    violations = _detect_one(tmp_path, relative, source)

    assert [violation.key for violation in violations] == [f"{relative} -> list_documents"]


def test_relative_import_in_a_nested_api_module_is_checked(tmp_path: Path) -> None:
    source = (
        "from ...storage import connection as writer\n"
        "\n"
        "@router.api_route('/library', methods=('POST', 'get'))\n"
        "async def library():\n"
        "    return writer()\n"
    )

    violations = _detect_one(tmp_path, "app/api/library/routes.py", source)

    assert [violation.line for violation in violations] == [5]
    assert "writer" in violations[0].detail


def test_a_look_alike_named_function_is_not_a_write_entry(tmp_path: Path) -> None:
    source = (
        "from app.services.review_task_service import connection\n"
        "\n"
        "\n"
        "@router.get('/review-tasks')\n"
        "def list_tasks():\n"
        "    return connection()\n"
    )

    violations = _detect_one(tmp_path, "app/api/review_tasks.py", source)

    assert violations == []


def test_tests_and_scripts_outside_the_api_package_are_not_detected(
    tmp_path: Path,
) -> None:
    source = (
        "from app.storage import database\n"
        "\n"
        "\n"
        "@router.get('/review-tasks')\n"
        "def list_tasks():\n"
        "    return database.get_connection()\n"
    )
    root = _write_tree(
        tmp_path,
        {
            "app/api/__init__.py": "",
            "app/api/review_notes.py": "VALUE = 1\n",
            "tests/review_sample.py": source,
        },
    )

    assert iter_modules(root)
    assert detect_api_get_write_connections(root) == []


@pytest.mark.parametrize(
    "relative",
    ["app/api/review_notes.py", "app/api/reviews.py", "app/api/review_.py"],
)
def test_modules_without_handlers_have_no_violations(
    tmp_path: Path, relative: str
) -> None:
    violations = _detect_one(tmp_path, relative, "VALUE = 1\n")

    assert violations == []
