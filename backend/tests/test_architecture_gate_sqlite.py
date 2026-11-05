"""Architecture Gate rule G8: only ``app/storage`` may open a sqlite3 connection.

R1-013 collapsed read-only access into one implementation. A service or API
module that calls ``sqlite3.connect`` directly bypasses the connection and
transaction ownership that ``database.connection`` / ``database.readonly_connection``
provide, which is exactly the class of bug the earlier connection-lifecycle work
had to repair. The rule is static: ``ast`` only, nothing is imported or executed.

Scope is ``root/app`` (``backend`` here). Tests and scripts are outside the
scanned package, so they are excluded by construction rather than by an
exception list.

Known static limits (the gate must not be described as covering them):

* calls reached through ``getattr(sqlite3, "connect")``, ``importlib``,
  ``exec``/``eval``, or a connection factory passed in from elsewhere;
* a second alias created by re-binding (``open_db = sqlite3.connect``) before the
  call site - only ``import ... as`` aliases and ``from sqlite3 import connect``
  names are tracked;
* code generated before commit or rewritten at build time.
"""

from __future__ import annotations

import ast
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

RULE = "G8"
STORAGE_PACKAGE = ("app", "storage")


# ---------------------------------------------------------------------------
# Detector
# ---------------------------------------------------------------------------


def _sqlite_module_aliases(tree: ast.Module) -> set[str]:
    """Names bound to the ``sqlite3`` module in this file."""
    aliases = {"sqlite3"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == "sqlite3":
                    aliases.add(alias.asname or "sqlite3")
    return aliases


def _connect_names(tree: ast.Module) -> set[str]:
    """Names bound to ``sqlite3.connect`` by ``from sqlite3 import connect``."""
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and not node.level and node.module == "sqlite3":
            for alias in node.names:
                if alias.name == "connect":
                    names.add(alias.asname or "connect")
    return names


def _connect_sites(path: Path) -> list[tuple[int, str]]:
    """``(line, form)`` for every direct sqlite3 connect call in one file.

    ``form`` is the source spelling that was matched, so the failure message
    names what has to change. Imports anywhere in the file count, including
    deferred ones inside functions: the call is what matters, not the scope.
    """
    tree = parse(path)
    module_aliases = _sqlite_module_aliases(tree)
    imported_names = _connect_names(tree)
    sites: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        if (
            isinstance(func, ast.Attribute)
            and func.attr == "connect"
            and isinstance(func.value, ast.Name)
            and func.value.id in module_aliases
        ):
            sites.append((node.lineno, f"{func.value.id}.connect"))
        elif isinstance(func, ast.Name) and func.id in imported_names:
            sites.append((node.lineno, func.id))
    return sorted(sites)


def _connect_violations(path: Path, root: Path) -> list[Violation]:
    """Violations for one file, ignoring the storage exclusion."""
    relative = path.relative_to(root).as_posix()
    return [
        Violation(
            rule=RULE,
            key=f"{relative}:{line}",
            path=relative,
            line=line,
            detail=f"{relative}:{line} opens a raw sqlite3 connection via {form}",
        )
        for line, form in _connect_sites(path)
    ]


def detect_raw_sqlite_connections(root: Path) -> list[Violation]:
    """Every non-storage module under ``root/app`` that opens its own connection."""
    violations: list[Violation] = []
    for _module, path in iter_modules(root):
        if path.relative_to(root).parts[: len(STORAGE_PACKAGE)] == STORAGE_PACKAGE:
            continue
        violations.extend(_connect_violations(path, root))
    return sorted(violations, key=lambda item: (item.path, item.line))


# ---------------------------------------------------------------------------
# Gate tests against the real repository
# ---------------------------------------------------------------------------


def test_real_repository_opens_sqlite_connections_only_in_storage() -> None:
    violations = detect_raw_sqlite_connections(backend_root())

    assert load_baseline()[RULE] == {}
    assert_no_unexpected(RULE, violations, load_baseline())
    assert violations == []


def test_detector_sees_the_connections_the_storage_exclusion_spares() -> None:
    """Anti-vacuous guard: the two real factories WOULD be violations."""
    root = backend_root()
    database = root / "app" / "storage" / "database.py"

    assert [form for _line, form in _connect_sites(database)] == [
        "sqlite3.connect",
        "sqlite3.connect",
    ]
    assert len(_connect_violations(database, root)) == 2
    # Only the storage exclusion keeps the repository green.
    assert detect_raw_sqlite_connections(root) == []


# ---------------------------------------------------------------------------
# Synthetic trees: negative tests (a gate without one is not a gate)
# ---------------------------------------------------------------------------


def _app_tree(tmp_path: Path, files: dict[str, str]) -> Path:
    skeletons = {
        "app/__init__.py": "",
        "app/services/__init__.py": "",
        "app/storage/__init__.py": "",
    }
    root = tmp_path / "tree"
    for relative, source in {**skeletons, **files}.items():
        target = root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(source, encoding="utf-8", newline="\n")
    return root


def test_g8_detects_sqlite3_connect_outside_storage(tmp_path: Path) -> None:
    root = _app_tree(
        tmp_path,
        {
            "app/services/x.py": (
                "import sqlite3\n"
                "\n"
                "\n"
                "def open_db(path):\n"
                '    return sqlite3.connect(path)\n'
            )
        },
    )

    violations = detect_raw_sqlite_connections(root)

    assert [violation.key for violation in violations] == ["app/services/x.py:5"]
    assert violations[0].rule == RULE
    assert violations[0].path == "app/services/x.py"
    assert violations[0].line == 5
    assert "sqlite3.connect" in violations[0].detail


def test_g8_detects_connect_imported_directly_from_sqlite3(tmp_path: Path) -> None:
    root = _app_tree(
        tmp_path,
        {
            "app/services/y.py": (
                "from sqlite3 import connect\n"
                "\n"
                "\n"
                "def open_db(path):\n"
                '    return connect(path, uri=True)\n'
            )
        },
    )

    violations = detect_raw_sqlite_connections(root)

    assert [violation.key for violation in violations] == ["app/services/y.py:5"]
    assert violations[0].detail.endswith("via connect")


def test_g8_detects_aliased_module_and_renamed_import(tmp_path: Path) -> None:
    root = _app_tree(
        tmp_path,
        {
            "app/services/aliased.py": (
                "import sqlite3 as db\n"
                "\n"
                "\n"
                "def open_db(path):\n"
                '    return db.connect(path)\n'
            ),
            "app/api/renamed.py": (
                "from sqlite3 import connect as connect_ro\n"
                "\n"
                "\n"
                "def open_db(path):\n"
                '    return connect_ro(path)\n'
            ),
        },
    )

    keys = [violation.key for violation in detect_raw_sqlite_connections(root)]

    # Sorted by path, then line.
    assert keys == ["app/api/renamed.py:5", "app/services/aliased.py:5"]


def test_g8_allows_the_storage_layer(tmp_path: Path) -> None:
    root = _app_tree(
        tmp_path,
        {
            "app/storage/database.py": (
                "import sqlite3\n"
                "\n"
                "\n"
                "def get_connection(path):\n"
                '    return sqlite3.connect(path)\n'
            )
        },
    )

    assert detect_raw_sqlite_connections(root) == []
    # The same file is a violation once the artificially restrictive scope says so.
    assert _connect_violations(root / "app" / "storage" / "database.py", root)


def test_g8_ignores_mentions_and_non_connect_sqlite3_api(tmp_path: Path) -> None:
    """Comments, docstrings, annotations and Row/Connection use are not calls."""
    root = _app_tree(
        tmp_path,
        {
            "app/services/quiet.py": (
                '"""Never call sqlite3.connect() here; use database.connection()."""\n'
                "import sqlite3\n"
                "\n"
                "\n"
                "# sqlite3.connect(path) is forbidden in this layer\n"
                "def read(conn: sqlite3.Connection) -> sqlite3.Row | None:\n"
                '    """Rows come from the caller; see sqlite3.connect."""\n'
                "    return conn.execute(\"SELECT 1\").fetchone()\n"
            )
        },
    )

    assert detect_raw_sqlite_connections(root) == []


def test_g8_ratchet_rejects_a_baseline_that_misses_a_site(tmp_path: Path) -> None:
    root = _app_tree(
        tmp_path,
        {"app/services/z.py": "import sqlite3\n\n\ndef open_db(p):\n    return sqlite3.connect(p)\n"},
    )
    violations = detect_raw_sqlite_connections(root)

    with pytest.raises(AssertionError, match="new violations"):
        assert_no_unexpected(RULE, violations, {RULE: {}})
