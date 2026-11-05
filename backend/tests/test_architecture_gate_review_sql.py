"""G3: ``review_tasks`` write SQL lives only in ``app/storage``.

Contract: [`docs/ARCHITECTURE_GATE.md`](../../docs/ARCHITECTURE_GATE.md). The
detector is pure: it parses sources with ``ast`` and never imports, executes or
connects to the application.

Detected write statements (case-insensitive, newlines and quoted identifiers
allowed, optional ``schema.`` qualifier):

* ``INSERT [OR <conflict-clause>] INTO review_tasks``
* ``REPLACE INTO review_tasks``
* ``UPDATE review_tasks``
* ``DELETE FROM review_tasks``

The table name must match ``review_tasks`` exactly, so ``review_tasks_optional``
is a different table. Only string literals are inspected (docstrings excluded by
the shared helper); an f-string is folded to its literal segments, so a literal
table name next to an interpolated value stays visible.

Static limits this rule does **not** cover, per the gate contract: a table name
assembled at runtime (``f"UPDATE {table} ..."``, ``"... " + "review_tasks"``,
``%``/``format``), SQL built through ``executescript`` from computed fragments,
and code generated or rewritten before commit.
"""
from __future__ import annotations

import re

import pytest
from pathlib import Path

from tests.architecture_gate_support import (
    Violation,
    assert_no_unexpected,
    backend_root,
    iter_modules,
    load_baseline,
    parse,
    string_constants,
)

RULE = "G3"
STORAGE_PACKAGE = ("app", "storage")
DETAIL_LIMIT = 80

# SQLite accepts comments in place of whitespace and a conflict clause after
# INSERT/UPDATE. A gap unit consumes one whitespace character or one whole
# comment whose body cannot cross its own closing delimiter, so gaps stay
# linear. A bare table name must be separated from the keyword (or from the
# schema qualifier); a quoted identifier may close directly against the next
# keyword, which is still a token boundary.
_SQL_RUN = r"(?:\s|/\*(?:[^*]|\*(?!/))*\*/|--[^\n]*(?:\n|$))+"
_BARE_TABLE = r"review_tasks(?![A-Za-z0-9_])"
_QUOTED_TABLE = (
    r'(?:"review_tasks"(?!")'
    r"|'review_tasks'(?!')"
    r"|`review_tasks`(?!`)"
    r"|\[review_tasks\](?!\])"
    r")"
)
# A schema qualifier is one identifier followed by a dot; SQLite quotes it with
# the same four delimiters as the table and allows comments around the dot. A
# double quote, single quote or backtick is escaped by doubling it; a bracket
# identifier cannot contain `]` at all (SQLite rejects `]]`).
_QUOTED_NAME = (
    r'"(?:[^"]|"")*"'
    r"|'(?:[^']|'')*'"
    r"|`(?:[^`]|``)*`"
    r"|\[[^\]]*\]"
)
_SCHEMA = (
    rf"(?:[A-Za-z_][A-Za-z0-9_]*|{_QUOTED_NAME})"
    rf"(?:{_SQL_RUN})?\.(?:{_SQL_RUN})?"
)
_TABLE_EXPR = (
    rf"(?:{_SQL_RUN}(?:{_SCHEMA})?{_BARE_TABLE}"
    rf"|(?:{_SQL_RUN})?(?:{_SCHEMA})?{_QUOTED_TABLE})"
)

_WRITE_PATTERN = re.compile(
    rf"\b(?:"
    rf"INSERT{_SQL_RUN}(?:OR{_SQL_RUN}[A-Za-z]+{_SQL_RUN})?INTO"
    rf"|REPLACE{_SQL_RUN}INTO"
    rf"|UPDATE(?:{_SQL_RUN}OR{_SQL_RUN}[A-Za-z]+)?"
    rf"|DELETE{_SQL_RUN}FROM"
    rf"){_TABLE_EXPR}",
    re.IGNORECASE | re.DOTALL,
)


def _normalise(fragment: str) -> str:
    return re.sub(r"\s+", " ", fragment).strip()[:DETAIL_LIMIT]


def write_match(text: str) -> re.Match[str] | None:
    """First ``review_tasks`` write statement inside one string literal."""
    return _WRITE_PATTERN.search(text)


def _literal_violations(path: Path, root: Path) -> list[Violation]:
    relative = path.relative_to(root).as_posix()
    violations: list[Violation] = []
    seen: set[Violation] = set()
    for text, lineno in string_constants(parse(path)):
        match = write_match(text)
        if match is None:
            continue
        # Point at the statement's own line inside a multi-line literal.
        line = lineno + text.count("\n", 0, match.start())
        violation = Violation(
            rule=RULE,
            key=f"{relative}:{line}",
            path=relative,
            line=line,
            detail=_normalise(text[match.start():]),
        )
        # The shared helper yields both the folded f-string and its literal
        # segments; report each distinct finding once.
        if violation not in seen:
            seen.add(violation)
            violations.append(violation)
    return violations


def detect_review_task_writes(root: Path) -> list[Violation]:
    """Every non-storage module under ``root/app`` that writes ``review_tasks``."""
    violations: list[Violation] = []
    for _module, path in iter_modules(root):
        if path.relative_to(root).parts[: len(STORAGE_PACKAGE)] == STORAGE_PACKAGE:
            continue
        violations.extend(_literal_violations(path, root))
    return sorted(violations, key=lambda item: (item.path, item.line, item.detail))


# ---------------------------------------------------------------------------
# Synthetic trees write real files: the gate must fail on an injected violation.
# ---------------------------------------------------------------------------


def _write_tree(tmp_path: Path, files: dict[str, str]) -> Path:
    for relative, source in files.items():
        target = tmp_path / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(source, encoding="utf-8", newline="\n")
    return tmp_path


def _detect_one(tmp_path: Path, relative: str, source: str) -> list[Violation]:
    root = _write_tree(tmp_path, {relative: source})
    return detect_review_task_writes(root)


def test_real_repository_has_no_review_task_writes_outside_storage() -> None:
    violations = detect_review_task_writes(backend_root())

    assert violations == []
    assert_no_unexpected(RULE, violations, load_baseline())


def test_detector_sees_the_writes_that_storage_is_allowed_to_own() -> None:
    """Anti-vacuous guard: the pattern matches the real storage layer."""
    root = backend_root()
    storage = root / "app" / "storage"
    matched = [
        path
        for path in sorted(storage.rglob("*.py"))
        if any(write_match(text) for text, _line in string_constants(parse(path)))
    ]

    assert storage / "repositories.py" in matched
    assert storage / "database.py" in matched
    # The same files WOULD be violations; only the storage exclusion spares them.
    assert _literal_violations(storage / "repositories.py", root)
    assert _literal_violations(storage / "database.py", root)
    assert detect_review_task_writes(root) == []


# ---------------------------------------------------------------------------
# Negative tests: injected violations must be detected.
# ---------------------------------------------------------------------------


def test_update_outside_storage_is_detected(tmp_path: Path) -> None:
    violations = _detect_one(
        tmp_path,
        "app/services/bad.py",
        "def write(conn, value):\n"
        '    conn.execute("UPDATE review_tasks SET status = ?", (value,))\n',
    )

    assert [violation.key for violation in violations] == ["app/services/bad.py:2"]
    assert violations[0].rule == RULE
    assert violations[0].path == "app/services/bad.py"
    assert violations[0].line == 2
    assert violations[0].detail.startswith("UPDATE review_tasks SET status = ?")
    assert len(violations[0].detail) <= DETAIL_LIMIT


def test_multiline_insert_is_detected(tmp_path: Path) -> None:
    source = (
        "def insert(conn):\n"
        "    conn.execute(\n"
        '        """\n'
        "        INSERT INTO review_tasks (\n"
        "          id, weakness_item_id, document_id\n"
        "        ) VALUES (?, ?, ?)\n"
        '        """,\n'
        "        tuple(),\n"
        "    )\n"
    )

    violations = _detect_one(tmp_path, "app/services/bad.py", source)

    assert len(violations) == 1
    assert violations[0].key == "app/services/bad.py:4"
    assert violations[0].detail.startswith("INSERT INTO review_tasks (")


def test_fstring_with_a_literal_table_name_is_detected(tmp_path: Path) -> None:
    source = (
        "def write(conn, value):\n"
        '    conn.execute(f"UPDATE review_tasks SET status = {value}")\n'
    )

    violations = _detect_one(tmp_path, "app/services/bad.py", source)

    assert [violation.key for violation in violations] == ["app/services/bad.py:2"]
    assert "UPDATE review_tasks" in violations[0].detail


def test_other_write_forms_are_detected(tmp_path: Path) -> None:
    source = (
        "def write(conn):\n"
        '    conn.execute("delete from review_tasks where id = ?", ("x",))\n'
        '    conn.execute("REPLACE INTO review_tasks (id) VALUES (?)", ("x",))\n'
        '    conn.execute("insert or ignore into review_tasks (id) VALUES (?)", ("x",))\n'
        '    conn.execute("UPDATE main.review_tasks SET status = ?", ("x",))\n'
        '    conn.execute("UPDATE \'review_tasks\' SET status = ?", ("x",))\n'
    )

    violations = _detect_one(tmp_path, "app/services/bad.py", source)

    assert [violation.key for violation in violations] == [
        "app/services/bad.py:2",
        "app/services/bad.py:3",
        "app/services/bad.py:4",
        "app/services/bad.py:5",
        "app/services/bad.py:6",
    ]


def test_several_modules_are_reported_in_a_stable_order(tmp_path: Path) -> None:
    root = _write_tree(
        tmp_path,
        {
            "app/services/b.py": 'cursor.execute("DELETE FROM review_tasks")\n',
            "app/api/a.py": 'conn.execute("UPDATE review_tasks SET status = 1")\n',
            "app/core/c.py": 'conn.execute("INSERT INTO review_tasks DEFAULT VALUES")\n',
        },
    )

    violations = detect_review_task_writes(root)

    assert [violation.path for violation in violations] == [
        "app/api/a.py",
        "app/core/c.py",
        "app/services/b.py",
    ]


# ---------------------------------------------------------------------------
# False-positive tests: reads, look-alike tables, comments, docstrings, tests/.
# ---------------------------------------------------------------------------


def test_write_inside_storage_is_not_detected(tmp_path: Path) -> None:
    violations = _detect_one(
        tmp_path,
        "app/storage/ok.py",
        "def write(conn):\n"
        '    conn.execute("UPDATE review_tasks SET status = ?", ("x",))\n'
        '    conn.execute("INSERT INTO review_tasks (id) VALUES (?)", ("x",))\n',
    )

    assert violations == []


def test_select_is_not_detected(tmp_path: Path) -> None:
    violations = _detect_one(
        tmp_path,
        "app/services/ok.py",
        "def read(conn, review_task_id):\n"
        "    return conn.execute(\n"
        '        "SELECT * FROM review_tasks WHERE id = ?", (review_task_id,)\n'
        "    ).fetchone()\n",
    )

    assert violations == []


def test_look_alike_table_names_are_not_detected(tmp_path: Path) -> None:
    violations = _detect_one(
        tmp_path,
        "app/services/ok.py",
        "def write(conn):\n"
        '    conn.execute("UPDATE review_tasks_optional SET status = ?", ("x",))\n'
        '    conn.execute("INSERT INTO review_tasks_archive (id) VALUES (?)", ("x",))\n'
        '    conn.execute("DELETE FROM review_tasks_backup")\n',
    )

    assert violations == []


def test_comments_and_docstrings_are_not_detected(tmp_path: Path) -> None:
    source = (
        '"""Module docstring: never call "DELETE FROM review_tasks" here."""\n'
        "\n"
        "\n"
        "def read(conn):\n"
        '    """Do not run "UPDATE review_tasks SET status = 1" from a service."""\n'
        "    # Keep DELETE FROM review_tasks inside app/storage.\n"
        "    return conn.execute(\"SELECT 1\").fetchone()\n"
    )

    violations = _detect_one(tmp_path, "app/services/ok.py", source)

    assert violations == []


def test_writes_outside_the_app_package_are_not_detected(tmp_path: Path) -> None:
    # The tree must contain app/ so the scan is non-empty: otherwise the test
    # would pass even if the detector walked the whole root.
    root = _write_tree(
        tmp_path,
        {
            "app/__init__.py": "",
            "app/services/ok.py": "VALUE = 1\n",
            "tests/write.py": (
                "def write(conn):\n"
                '    conn.execute("UPDATE review_tasks SET status = ?", ("x",))\n'
            ),
        },
    )

    assert iter_modules(root)
    assert detect_review_task_writes(root) == []


def test_an_unknown_module_that_does_not_write_has_no_violations(tmp_path: Path) -> None:
    root = _write_tree(
        tmp_path,
        {
            "app/__init__.py": "",
            "app/services/ok.py": "VALUE = 1\n",
        },
    )

    assert detect_review_task_writes(root) == []


# ---------------------------------------------------------------------------
# Review follow-up: conflict clauses and SQL comments stay literal SQL
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "sql",
    [
        "UPDATE OR IGNORE review_tasks SET status = 'completed'",
        "UPDATE /* reason */ review_tasks SET status = 'completed'",
        "INSERT /* reason */ INTO review_tasks (id) VALUES (?)",
        "UPDATE\nOR\nROLLBACK\nreview_tasks SET status = 1",
    ],
)
def test_conflict_clauses_and_sql_comments_are_detected(
    tmp_path: Path, sql: str
) -> None:
    source = f"def write(conn):\n    conn.execute({sql!r})\n"

    violations = _detect_one(tmp_path, "app/services/bad.py", source)

    assert len(violations) == 1
    assert violations[0].key == "app/services/bad.py:2"


@pytest.mark.parametrize(
    "sql",
    [
        'UPDATE "review_tasks archive" SET status = 1',
        'UPDATE "review_tasks.backup" SET status = 1',
    ],
)
def test_quoted_look_alike_identifiers_are_not_detected(
    tmp_path: Path, sql: str
) -> None:
    source = f"def write(conn):\n    conn.execute({sql!r})\n"

    violations = _detect_one(tmp_path, "app/services/bad.py", source)

    assert violations == []


@pytest.mark.parametrize(
    "sql",
    [
        'UPDATE "review_tasks"SET status = 1',
        "UPDATE" + " " * 2000 + "review_tasks SET status = 1",
    ],
)
def test_tightly_quoted_and_wide_gaps_are_detected(tmp_path: Path, sql: str) -> None:
    source = f"def write(conn):\n    conn.execute({sql!r})\n"

    violations = _detect_one(tmp_path, "app/services/bad.py", source)

    assert len(violations) == 1


@pytest.mark.parametrize(
    "sql",
    [
        "UPDATE /* a */ other_table SET /* b */ review_tasks = 1",
        'UPDATE "review_tasks""archive" SET status = 1',
    ],
)
def test_comments_do_not_swallow_the_next_token(tmp_path: Path, sql: str) -> None:
    source = f"def write(conn):\n    conn.execute({sql!r})\n"

    violations = _detect_one(tmp_path, "app/services/bad.py", source)

    assert violations == []


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT UPDATEreview_tasks FROM other_table",
        "SELECT INSERTINTOreview_tasks FROM other_table",
        "SELECT DELETEFROMreview_tasks FROM other_table",
    ],
)
def test_keywords_glued_to_a_column_name_are_not_detected(
    tmp_path: Path, sql: str
) -> None:
    source = f"def read(conn):\n    conn.execute({sql!r})\n"

    violations = _detect_one(tmp_path, "app/services/ok.py", source)

    assert violations == []


@pytest.mark.parametrize(
    "sql",
    [
        'UPDATE "main"."review_tasks" SET status = 1',
        'UPDATE main."review_tasks" SET status = 1',
        'UPDATE "main".review_tasks SET status = 1',
        "UPDATE `main`.`review_tasks` SET status = 1",
        "DELETE FROM [main].[review_tasks]",
        "UPDATE main/*x*/.review_tasks SET x = 1",
        "UPDATE main. /*x*/ review_tasks SET x = 1",
        'UPDATE "ma""in".review_tasks SET status = 1',
        "UPDATE `ma``in`.review_tasks SET status = 1",
        "UPDATE 'ma''in'.review_tasks SET status = 1",
    ],
)
def test_schema_qualified_writes_are_detected(tmp_path: Path, sql: str) -> None:
    source = f"def write(conn):\n    conn.execute({sql!r})\n"

    violations = _detect_one(tmp_path, "app/services/bad.py", source)

    assert len(violations) == 1
