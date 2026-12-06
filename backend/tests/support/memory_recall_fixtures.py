"""Seed the existing domain tables for the #487 recall-projection tests.

Why this module exists: the recall projection may only read, and its tests may
only use *the owners that already write*. A test that hand-inserted a
``weakness_items`` row would prove the projection reads a row no writer would
ever produce, so every fact here is created through the real command:

* the Document / LearningUnit skeleton uses the same fixture shape
  ``tests/test_agent_learning_context.py`` already seeds with
  (``generate_learning_units_for_document`` + ``save_learning_units``), so the
  unit is genuinely readable by ``document_reading.read_learning_unit`` - a recall
  test about material must not run on a unit the material reader refuses;
* WeaknessItems and AnswerAttempts come from ``answer_service.submit_answer``,
  the writer that owns them;
* Study threads come from ``study_thread_service.create_thread`` /
  ``update_thread``;
* legacy ``review_tasks`` rows come from ``tests/legacy_review_fixtures.py``, the
  sanctioned retirement fixture ("测试所需历史任务必须显式构造").

Nothing here is imported by application code.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from app.services import study_thread_service
from app.services.answer_service import submit_answer
from app.services.learning_unit_service import (
    generate_learning_units_for_document,
    save_learning_units,
)
from app.storage import (
    database,
    init_database,
    insert_chunks,
    insert_document,
    insert_question,
)
from tests.legacy_review_fixtures import seed_task

#: One fixed instant, so every seeded fact has a comparable timestamp.
FIXED_AT = "2026-01-02T00:00:00+00:00"

#: ``answer_service`` sets a WeaknessItem's ``concept`` to ``question.stem[:100]``,
#: so two questions with this stem produce two rows with the same normalized
#: concept - the recurrence the contract calls K2/P2.
SHARED_STEM = "命题：概念 B 与概念 A 是不同的理论框架。请只输入“正确”或“错误”。"
OTHER_STEM = "命题：概念 C 只适用于线性系统。请只输入“正确”或“错误”。"


@dataclass
class Seeded:
    """One seeded database plus the ids the tests need to refer to."""

    db_path: Path
    document_id: str = ""
    unit_ids: list[str] = field(default_factory=list)
    weakness_ids: dict[str, str] = field(default_factory=dict)
    attempt_ids: dict[str, str] = field(default_factory=dict)


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def init_recall_db(tmp_path: Path) -> Path:
    db_path = tmp_path / "recall.sqlite3"
    init_database(db_path)
    return db_path


def seed_document(
    db_path: Path, *, document_id: str = "doc-1", unit_count: int = 1
) -> list[str]:
    """A ready document with ``unit_count`` readable learning units."""

    timestamp = _now()
    with database.get_connection(db_path) as conn:
        insert_document(
            conn,
            id=document_id,
            title=f"文档 {document_id}",
            file_name=f"{document_id}.pdf",
            file_path=f"/nonexistent/{document_id}.pdf",
            page_count=unit_count,
            status="ready",
            created_at=timestamp,
            updated_at=timestamp,
        )
        insert_chunks(
            conn,
            [
                {
                    "id": f"{document_id}-chunk-000{index}",
                    "document_id": document_id,
                    "page_start": index,
                    "page_end": index,
                    "section": "",
                    "content": f"概念 {name} 是指某种特定的理论框架。它与其他概念有重要区别。",
                    "token_count": 30,
                    "created_at": timestamp,
                }
                for index, name in enumerate("ABCDEFG"[:unit_count], start=1)
            ],
        )
        conn.commit()
    units = generate_learning_units_for_document(
        document_id, db_path=db_path, chunks_per_unit=1
    )
    save_learning_units(document_id, units, db_path=db_path)
    assert len(units) == unit_count
    return [unit.id for unit in units]


def add_judgment_questions(
    db_path: Path,
    unit_id: str,
    question_ids: tuple[str, ...],
    *,
    stem: str = SHARED_STEM,
) -> tuple[str, ...]:
    """Locally judgeable questions, so an answer needs no model call."""

    timestamp = _now()
    with database.get_connection(db_path) as conn:
        for question_id in question_ids:
            insert_question(
                conn,
                id=question_id,
                learning_unit_id=unit_id,
                type="judgment",
                stem=stem,
                answer="正确",
                explanation="标准要点",
                source_refs_json="[]",
                difficulty=None,
                created_at=timestamp,
            )
        conn.commit()
    return question_ids


def answer_wrong(seeded: Seeded, question_ids: tuple[str, ...]) -> Seeded:
    """Answer wrong through the owning writer: Attempts + Weaknesses follow."""

    for question_id in question_ids:
        result = submit_answer(question_id, "错误", db_path=seeded.db_path)
        assert result is not None and result.result == "wrong", result
        assert result.weakness_item_id is not None
        seeded.weakness_ids[question_id] = result.weakness_item_id
        if result.attempt_id is not None:
            seeded.attempt_ids[question_id] = result.attempt_id
    return seeded


def seed_review_task(
    seeded: Seeded,
    question_id: str,
    *,
    status: str = "pending",
    created_at: str | None = None,
) -> str:
    """One historical review task for a seeded weakness (retirement fixture).

    ``created_at`` defaults to the weakness' own timestamp. A test that asserts
    the §4.5 order has to own this instant instead of inheriting "whenever the
    seed ran", or the same database state produces two different orders.
    """

    weakness_id = seeded.weakness_ids[question_id]
    with database.get_connection(seeded.db_path) as conn:
        return seed_task(conn, weakness_id, status=status, created_at=created_at)


def seed_thread(
    db_path: Path,
    *,
    thread_id: str,
    unit_id: str,
    document_id: str = "doc-1",
    next_action: str | None = None,
) -> str:
    """Create a unit-bound study thread through its command owner."""

    study_thread_service.create_thread(
        problem_statement="讲清概念 A 与概念 B 的区别",
        db_path=db_path,
        idempotency_key=f"create-{thread_id}",
        title=f"线程 {thread_id}",
        source={"documentId": document_id, "learningUnitId": unit_id},
        thread_id=thread_id,
    )
    if next_action is not None:
        study_thread_service.update_thread(
            thread_id,
            db_path=db_path,
            idempotency_key=f"update-{thread_id}",
            expected_thread_revision=1,
            next_action=next_action,
        )
    return thread_id


def business_row_counts(db_path: Path) -> dict[str, int]:
    """Row counts of the tables the projection is allowed to *read*."""

    tables = (
        "answer_attempts",
        "attempt_self_assessments",
        "weakness_items",
        "review_tasks",
        "study_threads",
        "study_thread_checkpoints",
        "conversations",
        "messages",
        "runs",
    )
    with database.get_connection(db_path) as conn:
        counts: dict[str, int] = {}
        for table in tables:
            exists = conn.execute(
                "SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name=?",
                (table,),
            ).fetchone()
            if exists[0]:
                counts[table] = int(
                    conn.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0]
                )
        return counts


def unit_revision(db_path: Path, unit_id: str) -> str:
    """The content revision the unit row was written at."""

    with database.get_connection(db_path) as conn:
        row = conn.execute(
            "SELECT content_revision_id FROM learning_units WHERE id = ?", (unit_id,)
        ).fetchone()
    assert row is not None
    return str(row[0])


def stub_material_reader(monkeypatch, db_path: Path) -> None:
    """Let the resolver read a seeded unit without a parsed document on disk.

    ``document_reading.read_learning_unit`` resolves real files under the document
    revision directory; a recall test is not about that reader, and
    ``tests/test_learning_context_thread_sync.py`` stubs it for the same reason.
    The stub still answers from the seeded rows, so the revision a candidate is
    compared against is the unit's real one.
    """

    from app.services.agent import learning_context

    def _read(document_id: str, unit_id: str, *, db_path_arg=None, **kwargs):
        with database.get_connection(db_path) as conn:
            unit = conn.execute(
                "SELECT title, content_revision_id FROM learning_units WHERE id = ? AND document_id = ?",
                (unit_id, document_id),
            ).fetchone()
        assert unit is not None, f"seeded unit {unit_id} missing"
        return {
            "documentId": document_id,
            "learningUnitId": unit_id,
            "contentRevisionId": str(unit[1]),
            "documentTitle": f"文档 {document_id}",
            "unitTitle": str(unit[0]),
            "status": "RESOLVED",
            "blocks": [{"id": "b1", "text": "概念 A 与概念 B 有区别。", "sources": []}],
            "limitations": [],
        }

    monkeypatch.setattr(
        learning_context.document_reading, "read_learning_unit", _read
    )


__all__ = [
    "FIXED_AT",
    "OTHER_STEM",
    "SHARED_STEM",
    "Seeded",
    "add_judgment_questions",
    "answer_wrong",
    "business_row_counts",
    "init_recall_db",
    "seed_document",
    "seed_review_task",
    "seed_thread",
    "stub_material_reader",
    "unit_revision",
]
