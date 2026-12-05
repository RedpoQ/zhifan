"""Contract test: three learning-fact boundaries must hold in docs **and** schema.

Ported with #122/#123 (`docs/reports/ISSUE122_LEARNING_MODEL_V2_CONTRACT.md` §4).
The rule being locked: a statement that the authoritative contracts make about
append-only learner facts, ReviewTask legacy compatibility, and note/review
content must stay true in the shipped DDL. A test that only read the docs would
pass after a migration dropped a trigger; a test that only read the schema would
pass after the contract stopped claiming it.

Static only: reads files, never opens a database, never starts a service.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from tests.architecture_gate_support import backend_root

CONTRACT_DOC = "docs/ARCHITECTURE_CONTRACT.md"
LEARNING_DOC = "docs/architecture/LEARNING_AGENT_CONTRACT.md"
STATE_MATRIX_DOC = "docs/ux/STATE_MATRIX.md"
DECISIONS_DOC = "docs/DECISIONS.md"

SCHEMA = Path("app") / "storage" / "schema.sql"
MIGRATIONS = Path("app") / "storage" / "migrations"
REVIEW_TASK_SERVICE = Path("app") / "services" / "review_task_service.py"

#: Triggers that make "append rather than rewrite" a database rule, by owner.
APPEND_ONLY_TRIGGERS = {
    "attempt_self_assessments": (
        "self_assessments_no_replace",
        "self_assessments_no_update",
        "self_assessments_no_delete",
    ),
    "note_revisions": ("note_revisions_no_update", "note_revisions_no_delete"),
    "notes": ("notes_no_delete",),
    "review_session_prompts": (
        "review_session_prompts_no_update",
        "review_session_prompts_no_delete",
    ),
    "review_session_hints": (
        "review_session_hints_no_update",
        "review_session_hints_no_delete",
    ),
    "review_session_responses": (
        "review_session_responses_no_update",
        "review_session_responses_no_delete",
    ),
    "review_sessions": ("review_sessions_no_delete",),
    "review_schedules": ("review_schedules_no_delete",),
    "review_response_feedback": (
        "review_response_feedback_no_update",
        "review_response_feedback_no_delete",
    ),
}


def repo_root() -> Path:
    return backend_root().parent


def _read(path: Path, label: str) -> str:
    assert path.is_file(), f"missing contract artefact: {label}"
    return path.read_text(encoding="utf-8")


def read_repo_file(relative: str | Path) -> str:
    return _read(repo_root() / relative, str(relative))


def read_backend_file(relative: Path) -> str:
    return _read(backend_root() / relative, f"backend/{relative}")


def storage_ddl() -> str:
    """Every shipped DDL statement: the frozen baseline plus each step module."""
    parts = [read_backend_file(SCHEMA)]
    for step in sorted((backend_root() / MIGRATIONS).glob("m*.py")):
        parts.append(step.read_text(encoding="utf-8"))
    return "\n".join(parts)


def test_review_task_is_a_read_only_legacy_compatibility_layer() -> None:
    contract = read_repo_file(CONTRACT_DOC)
    assert "只读兼容" in contract
    assert "LEGACY_WEAKNESS_READ_ONLY" in contract
    assert "review_tasks" in contract

    decisions = read_repo_file(DECISIONS_DOC)
    assert "LEGACY_WEAKNESS_READ_ONLY" in decisions

    # The owner must still refuse, not merely "not be called".
    service = read_backend_file(REVIEW_TASK_SERVICE)
    assert "class LegacyWeaknessReviewTaskReadOnlyError" in service
    assert 'code = "LEGACY_WEAKNESS_READ_ONLY"' in service
    assert "legacy_weakness_retired" in service

    # Retiring the queue must not have deleted the fact: historical rows stay.
    schema = read_backend_file(SCHEMA)
    assert "CREATE TABLE IF NOT EXISTS review_tasks" in schema
    assert "'validated'" in schema


def test_attempts_and_self_assessments_are_append_only() -> None:
    ddl = storage_ddl()
    for trigger in APPEND_ONLY_TRIGGERS["attempt_self_assessments"]:
        assert trigger in ddl, f"self-assessment append-only trigger missing: {trigger}"

    learning = read_repo_file(LEARNING_DOC)
    assert "Attempt append-only" in learning
    assert "attempt_self_assessments" in learning
    assert "append-only" in learning

    # The idempotency mapping lives in a side table precisely because the attempt
    # table is the append-only fact table (0014 module docstring).
    step_0014 = read_backend_file(MIGRATIONS / "m0014_answer_attempt_idempotency.py")
    assert "append-only" in step_0014
    assert "answer_attempt_idempotency" in step_0014

    # No module outside storage may rewrite or delete an attempt, and storage may
    # only backfill the derived observation context.
    app_root = backend_root() / "app"
    storage_root = backend_root() / "app" / "storage"
    write_re = re.compile(
        r"\b(?:UPDATE\s+answer_attempts\s+SET|DELETE\s+FROM\s+answer_attempts"
        r"|INSERT\s+(?:OR\s+\w+\s+)?INTO\s+answer_attempts)\b",
        re.IGNORECASE,
    )
    set_re = re.compile(r"UPDATE\s+answer_attempts\s+SET\s+(.+?)\s+WHERE", re.IGNORECASE | re.DOTALL)
    for path in sorted(app_root.rglob("*.py")):
        text = path.read_text(encoding="utf-8")
        for match in write_re.finditer(text):
            statement = match.group(0).upper()
            assert storage_root in path.parents, (
                f"{path.relative_to(repo_root())} writes {statement}; "
                "attempt writes belong to app/storage"
            )
            if statement.startswith("UPDATE"):
                assignments = set_re.search(text[match.start():])
                assert assignments is not None, f"unparsed attempt UPDATE in {path}"
                columns = {
                    part.split("=")[0].strip().strip('"').strip("'")
                    for part in assignments.group(1).split(",")
                }
                assert columns == {"observation_context_json"}, (
                    f"{path.relative_to(repo_root())} rewrites attempt facts: {sorted(columns)}"
                )


def test_note_and_review_content_triggers_still_exist() -> None:
    ddl = storage_ddl()
    for table, triggers in APPEND_ONLY_TRIGGERS.items():
        for trigger in triggers:
            assert trigger in ddl, f"{table} append-only trigger missing: {trigger}"

    # The UI contract names the same rule for note revisions and review content.
    state_matrix = read_repo_file(STATE_MATRIX_DOC)
    assert "append-only" in state_matrix
    assert "note_revisions" in state_matrix or "修订 N+1" in state_matrix

    # Note identity: the body has exactly one home, and it is the revision row.
    notes_step = read_backend_file(MIGRATIONS / "m0003_notes.py")
    assert "body_markdown" in notes_step
    assert "current_revision" in notes_step


@pytest.mark.parametrize(
    "report",
    [
        "docs/reports/ISSUE122_LEARNING_MODEL_V2_CONTRACT.md",
        "docs/reports/REVIEW_OWNERSHIP_2026-11-09.md",
    ],
)
def test_ported_reports_declare_their_cross_checked_baseline(report: str) -> None:
    text = read_repo_file(report)
    baseline = re.search(r"本报告核对基线：`([0-9a-f]{7,40})`", text)
    assert baseline is not None, f"{report} does not declare a cross-checked baseline"
    assert "ARCHITECTURE_CONTRACT" in text
    assert "../ARCHITECTURE_CONTRACT.md" in text, (
        f"{report} must link the authoritative contract it was checked against"
    )
