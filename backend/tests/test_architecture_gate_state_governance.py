"""G15: state writes and FSRS identity construction stay with their owners."""
from __future__ import annotations

import ast
import re
from collections import Counter
from pathlib import Path

import pytest

from tests.architecture_gate_support import (
    Violation,
    assert_no_unexpected,
    backend_root,
    iter_modules,
    load_baseline,
    parse,
    sql_write_pattern,
    string_constants,
)

RULE = "G15"

# (module, top-level function, SQL verb). Several domain events can share a table.
WRITE_OWNERS = {
    "documents": (
        ("app.storage.repositories", "insert_document", "insert"),
        ("app.services.document_ingestion", "replace_document_content", "update"),
        ("app.storage.backup_repository", "update_document_file_path", "update"),
        ("app.storage.database", "_migrate_existing_database", "update"),
    ),
    "learning_units": (
        ("app.storage.repositories", "insert_learning_unit", "insert"),
        ("app.storage.repositories", "delete_learning_units_by_document", "delete"),
        ("app.services.learning_unit_service", "hide_learning_unit", "update"),
        ("app.services.learning_unit_service", "merge_learning_units", "update"),
        ("app.storage.database", "_migrate_existing_database", "update"),
    ),
    "agent_providers": (
        ("app.storage.agent_repository", "insert_agent_provider", "insert"),
        ("app.storage.agent_repository", "update_agent_provider", "update"),
        ("app.storage.agent_repository", "delete_agent_provider", "delete"),
    ),
    "learning_activities": (
        ("app.storage.activity_repository", "insert_activity", "insert"),
        ("app.storage.activity_repository", "update_activity_completion", "update"),
    ),
    "study_thread_receipts": (("app.storage.study_thread_repository", "insert_receipt", "insert"),),
    "fsrs_review_history": (("app.storage.fsrs_repository", "insert_review", "insert"),),
    "artifacts": (
        ("app.storage.artifact_repository", "insert_artifact", "insert"),
        ("app.storage.artifact_repository", "refresh_explainer", "insert"),
        ("app.storage.artifact_repository", "refresh_explainer", "update"),
    ),
    "agent_runs": (
        ("app.storage.agent_repository", "insert_run", "insert"),
        ("app.storage.agent_repository", "cas_run_state", "update"),
        ("app.storage.agent_repository", "set_run_last_seq", "update"),
    ),
    "explainer_generation_sessions": (
        ("app.storage.explainer_session_repository", "insert_running", "insert"),
        ("app.storage.explainer_session_repository", "finish", "update"),
        ("app.storage.explainer_session_repository", "interrupt_running", "update"),
    ),
    "practice_pack_generation_sessions": (
        ("app.storage.practice_pack_session_repository", "insert_running", "insert"),
        ("app.storage.practice_pack_session_repository", "finish", "update"),
        (
            "app.storage.practice_pack_session_repository",
            "interrupt_running",
            "update",
        ),
    ),
}
SQL_WRITES = {table: sql_write_pattern(table) for table in WRITE_OWNERS}
ALIAS_TABLE = "fsrs_card_id_aliases"
ALIAS_TABLE_REFERENCE = re.compile(rf"\b{ALIAS_TABLE}\b", re.IGNORECASE)


def _identity_issue(module: str, function: str, literal: str) -> tuple[str, str] | None:
    origin = (module, function)
    for prefix, owner in (
        ("release:", ("app.services.release_projection_service", "practice_card_id")),
        ("pack-card-", ("app.services.study_thread_due_review", "_pack_question_id_from_card")),
    ):
        if literal.startswith(prefix) and origin != owner:
            return prefix, "Construct release card IDs with release_projection_service.practice_card_id"
    if ALIAS_TABLE_REFERENCE.search(literal) and not (
        module == "app.storage.fsrs_repository"
        and (function == "resolve_card_id" or (function == "<module>" and literal == ALIAS_TABLE))
    ):
        return ALIAS_TABLE, "Resolve historical IDs through fsrs_repository.resolve_card_id"
    return None


def detect_state_governance(root: Path) -> list[Violation]:
    violations: list[Violation] = []
    for module, path in iter_modules(root):
        relative = path.relative_to(root).as_posix()
        if relative.startswith("app/storage/migrations/"):
            continue
        tree = parse(path)
        functions = [node for node in tree.body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))]
        sites: set[tuple[int, str, str, str]] = set()
        for literal, start in string_constants(tree):
            function = next(
                (node.name for node in functions if node.lineno <= start <= (node.end_lineno or node.lineno)),
                "<module>",
            )
            for table, pattern in SQL_WRITES.items():
                for match in pattern.finditer(literal):
                    verb = match.lastgroup
                    if (module, function, verb) in WRITE_OWNERS[table]:
                        continue
                    owners = ", ".join(
                        f"{owner_module}.{owner_function}"
                        for owner_module, owner_function, operation in WRITE_OWNERS[table]
                        if operation == verb
                    )
                    action = f"use {owners}" if owners else "this operation has no runtime owner"
                    line = start + literal.count("\n", 0, match.start())
                    detail = f"{verb} {table} outside its owner ({action})"
                    sites.add((line, function, f"{verb} {table}", detail))
            identity = _identity_issue(module, function, literal)
            if identity is not None:
                fact, action = identity
                sites.add((start, function, fact, action))

        counts: Counter[str] = Counter()
        for line, function, fact, detail in sorted(sites):
            key = f"{relative} -> {function}: {fact}"
            counts[key] += 1
            suffix = f"#{counts[key]}" if counts[key] > 1 else ""
            violations.append(Violation(RULE, key + suffix, relative, line, detail))
    return violations


def test_real_repository_keeps_state_with_its_owners() -> None:
    baseline = load_baseline()
    assert baseline.get(RULE, {}) == {}
    assert_no_unexpected(RULE, detect_state_governance(backend_root()), baseline)


def _source(root: Path, path: str, source: str) -> None:
    file = root / path
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(source, encoding="utf-8")


@pytest.mark.parametrize(("module", "sql", "operation"), [
    ("services/extra.py", "UPDATE /* reason */ main.[agent_runs] SET state = ?", "update agent_runs"),
    ("storage/agent_repository.py", "UPDATE agent_runs SET state = ?", "update agent_runs"),
    ("services/extra.py", "UPDATE documents SET status = ?", "update documents"),
    ("services/extra.py", "UPDATE learning_units SET status = ?", "update learning_units"),
    ("services/extra.py", "UPDATE agent_providers SET auth_mode = ?, source = ?", "update agent_providers"),
    ("services/extra.py", "UPDATE learning_activities SET ended_at = ?", "update learning_activities"),
    ("services/extra.py", "REPLACE INTO study_thread_receipts VALUES (?)", "replace study_thread_receipts"),
    ("services/extra.py", "DELETE FROM fsrs_review_history", "delete fsrs_review_history"),
    ("services/extra.py", "INSERT OR REPLACE INTO artifacts VALUES (?)", "insert artifacts"),
])
def test_reports_a_second_state_writer(tmp_path: Path, module: str, sql: str, operation: str) -> None:
    path = f"app/{module}"
    _source(tmp_path, path, f"def other_writer(conn):\n    conn.execute({sql!r})\n")

    violations = detect_state_governance(tmp_path)

    assert [(item.rule, item.key, item.line) for item in violations] == [
        (RULE, f"{path} -> other_writer: {operation}", 2),
    ]


@pytest.mark.parametrize(("expression", "owner"), [
    ('f"release:objective:{version}"', "practice_card_id"),
    ('"pack-card-" + question_id', "practice_card_id"),
    ('"SELECT card_id FROM fsrs_card_id_aliases WHERE old_card_id = ?"', "resolve_card_id"),
])
def test_reports_a_second_card_identity_source(tmp_path: Path, expression: str, owner: str) -> None:
    _source(tmp_path, "app/services/other.py", f"def lookup():\n    return {expression}\n")

    violations = detect_state_governance(tmp_path)

    assert len(violations) == 1
    assert violations[0].rule == RULE
    assert violations[0].line == 2
    assert owner in violations[0].detail


def test_allows_registered_writes_and_identity_resolution(tmp_path: Path) -> None:
    _source(tmp_path, "app/storage/agent_repository.py", """
def cas_run_state(conn, columns):
    conn.execute(f"UPDATE agent_runs SET {columns} WHERE id = ?")

def get_run(conn):
    conn.execute("SELECT state FROM agent_runs")
    conn.execute("UPDATE agent_runs_archive SET state = ?")
""")
    _source(tmp_path, "app/storage/migrations/m0578_state_invariants.py", """
def apply(conn):
    conn.execute("UPDATE agent_runs SET state = 'interrupted'")
""")
    _source(tmp_path, "app/services/release_projection_service.py", """
def practice_card_id(unit):
    return f"release:{unit}"
""")
    _source(tmp_path, "app/services/other.py", """
def lookup(conn, old_id):
    return fsrs_repository.resolve_card_id(conn, old_id)
""")

    assert detect_state_governance(tmp_path) == []
