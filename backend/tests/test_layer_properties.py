"""Four cross-module invariants, each stated as a property over generated inputs.

The four properties and the module that owns each one:

1. judgement determinism - :mod:`app.models.choice_criterion` decides a selection
   by the option *set*: the same set in any order, with any repetition, is the
   same verdict, and repeating the call changes nothing;
2. review schedule monotonicity - :mod:`app.services.fsrs_inference` and
   :mod:`app.services.fsrs_card_service` never schedule an easier rating earlier
   than a harder one on the same card, never shorten the next interval because
   the card was overdue longer, and always schedule strictly after the review;
3. migration repeatability - :func:`app.storage.database.init_database` on an
   already-migrated database applies no step, raises nothing, and leaves the
   schema and the ledger byte-identical;
4. cross-layer serialisation roundtrip - the ``due_at`` string the API emits is
   the storage column itself, both API request models accept that string
   unchanged, the write-path equality guard accepts the echo of it, and every
   stored ``due_at`` parses back to itself.

Each failure names the property and the input that broke it.
"""

from __future__ import annotations

import dataclasses
import functools
import json
import random
import sqlite3
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.api.questions import AnswerRequest, DueReviewVariantRequest
from app.main import app
from app.models.choice_criterion import (
    ChoiceCriterion,
    choice_criterion,
    judge_choice_selection,
)
from app.services import fsrs_card_service
from app.services.fsrs_inference import MemoryState, NextStates, next_states
from app.storage import database, migrations
from app.storage.repositories import insert_question

DAY_1 = datetime(2026, 1, 1, 12, tzinfo=UTC)
TOLERANCE = 1e-9


def _row(question_type: str, options: list[tuple[str, str]], correct: list[str]) -> dict[str, object]:
    return {
        "type": question_type,
        "options_json": json.dumps([{"key": key, "text": text} for key, text in options]),
        "correct_answers_json": json.dumps(correct),
    }


def _single_choice() -> ChoiceCriterion:
    criterion = choice_criterion(
        _row("single_choice", [("a", "甲"), ("b", "乙"), ("c", "丙")], ["b"])
    )
    assert criterion is not None
    return criterion


def _multi_choice() -> ChoiceCriterion:
    criterion = choice_criterion(
        _row("multiple_choice", [("a", "甲"), ("b", "乙"), ("c", "丙"), ("d", "丁")], ["a", "c"])
    )
    assert criterion is not None
    return criterion


def _selections(criterion: ChoiceCriterion) -> list[tuple[str, ...]]:
    keys = sorted(criterion.instrument.keys)
    return [
        tuple(keys[index] for index in range(len(keys)) if mask >> index & 1)
        for mask in range(1, 1 << len(keys))
    ]


@pytest.mark.parametrize("build_criterion", [_single_choice, _multi_choice], ids=["single", "multi"])
def test_judgement_determinism_ignores_order_repetition_and_repeated_calls(build_criterion) -> None:
    criterion = build_criterion()
    for selection in _selections(criterion):
        first = judge_choice_selection(criterion, selection)
        repeated = judge_choice_selection(criterion, selection)
        assert first == repeated, (
            "判定确定性被破坏：同一个选择重复判定得到不同结果。"
            f"输入 selection={selection}, "
            f"第一次={first.result}/{first.missing_points}/{first.error_reason}/{first.evaluation}, "
            f"第二次={repeated.result}/{repeated.missing_points}/{repeated.error_reason}/{repeated.evaluation}"
        )

        for spelling in (tuple(reversed(selection)), selection + (selection[0], f" {selection[0]} ")):
            verdict = judge_choice_selection(criterion, spelling)
            assert verdict == first, (
                "判定确定性被破坏：同一组选项的顺序或重复让判定改变。"
                f"输入 selection={selection}, spelling={spelling}, "
                f"基线={first.result}/{first.evaluation}, 实得={verdict.result}/{verdict.evaluation}"
            )


def _sampled_schedule_inputs(limit: int) -> list[tuple[MemoryState, float, float]]:
    generator = random.Random(20260101)
    return [
        (
            MemoryState(
                stability=generator.uniform(0.2, 600.0),
                difficulty=generator.uniform(1.0, 10.0),
                stability_fast=generator.uniform(0.2, 600.0),
            ),
            generator.uniform(0.0, 300.0),
            generator.uniform(0.7, 0.99),
        )
        for _ in range(limit)
    ]


def _intervals(outcomes: NextStates) -> list[float]:
    return [
        outcomes.again.interval_days,
        outcomes.hard.interval_days,
        outcomes.good.interval_days,
        outcomes.easy.interval_days,
    ]


def test_review_schedule_never_schedules_a_higher_rating_earlier(seeded_db: Path) -> None:
    rating_names = ("again", "hard", "good", "easy")
    for state, elapsed, retention in _sampled_schedule_inputs(120):
        by_rating = _intervals(next_states(state, elapsed, retention))
        for lower in range(3):
            assert by_rating[lower] <= by_rating[lower + 1] + TOLERANCE, (
                "复习排期单调被破坏：同一张卡上更高的评分排到了更早的时间。"
                f"输入 state={state}, elapsed={elapsed}, desired_retention={retention}, "
                f"评分 {rating_names[lower]}={by_rating[lower]} > "
                f"评分 {rating_names[lower + 1]}={by_rating[lower + 1]}"
            )
        for interval in by_rating:
            assert interval > 0.0, (
                "复习排期单调被破坏：排到了不晚于本次复查的时间。"
                f"输入 state={state}, elapsed={elapsed}, desired_retention={retention}, "
                f"intervals={by_rating}"
            )

    for retention in (0.7, 0.8, 0.9, 0.95, 0.99):
        by_rating = _intervals(next_states(None, 0.0, retention))
        assert by_rating == sorted(by_rating) and by_rating[0] > 0.0, (
            "复习排期单调被破坏：新卡上更高的评分排到了更早的时间。"
            f"输入 state=None, elapsed=0.0, desired_retention={retention}, intervals={by_rating}"
        )

    for state, elapsed, retention in _sampled_schedule_inputs(60):
        now = next_states(state, elapsed, retention)
        later = next_states(state, elapsed + 45.0, retention)
        for name, current_interval, later_interval in zip(
            rating_names, _intervals(now), _intervals(later), strict=True
        ):
            assert later_interval >= current_interval - TOLERANCE, (
                "复习排期单调被破坏：拖得更久复查反而缩短了下一次间隔。"
                f"输入 state={state}, elapsed={elapsed} 与 {elapsed + 45.0}, "
                f"desired_retention={retention}, 评分 {name}, {current_interval} -> {later_interval}"
            )

    due_by_rating = {
        rating: _due_card(seeded_db, f"rated-{rating}", "u1", rating) for rating in (1, 2, 3, 4)
    }
    for lower in range(1, 4):
        assert datetime.fromisoformat(due_by_rating[lower]) <= datetime.fromisoformat(
            due_by_rating[lower + 1]
        ), (
            "复习排期单调被破坏：真实卡表里更高的评分排到了更早的时间。"
            f"输入 评分为 {rating_names[lower - 1]} 的 due_at={due_by_rating[lower]}, "
            f"评分为 {rating_names[lower]} 的 due_at={due_by_rating[lower + 1]}"
        )

    for reviewed, stored in _rating_chain_due_ats(seeded_db):
        assert datetime.fromisoformat(stored) > reviewed, (
            "复习排期单调被破坏：真实卡表里的排期时间不晚于本次复查。"
            f"输入 reviewed_at={reviewed.isoformat()}, 存储 due_at={stored}"
        )


def _rating_chain_due_ats(db_path: Path) -> list[tuple[datetime, str]]:
    card = fsrs_card_service.create_card("u1", db_path=db_path, card_id="chained", now=DAY_1)
    card_id = str(card["id"])
    reviewed = DAY_1
    chain: list[tuple[datetime, str]] = []
    for step, rating in enumerate([1, 2, 3, 4] * 5):
        reviewed = reviewed + timedelta(days=0.5 + step)
        fsrs_card_service.record_rating(card_id, rating, db_path=db_path, now=reviewed)
        stored = fsrs_card_service.get_card(card_id, db_path=db_path)
        assert stored is not None
        chain.append((reviewed, str(stored["due_at"])))
    return chain


def _schema_snapshot(path: Path) -> list[tuple[str, str, str]]:
    with sqlite3.connect(path) as conn:
        return [
            (str(kind), str(name), str(sql))
            for kind, name, sql in conn.execute(
                "SELECT type, name, sql FROM sqlite_master ORDER BY type, name"
            )
        ]


def _ledger_snapshot(path: Path) -> list[tuple[str, str, str]]:
    with sqlite3.connect(path) as conn:
        return [
            (str(version), str(checksum), str(applied_at))
            for version, checksum, applied_at in conn.execute(
                "SELECT version, checksum, applied_at FROM schema_migrations ORDER BY version"
            )
        ]


def test_rerunning_migrations_applies_no_step_and_changes_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "index" / "zhifan.sqlite3"
    applied: list[str] = []
    registry = migrations.registered

    def counted(step: Callable[[sqlite3.Connection], None]) -> Callable[[sqlite3.Connection], None]:
        @functools.wraps(step)
        def run(conn: sqlite3.Connection) -> None:
            applied.append(step.__module__)
            step(conn)

        return run

    def counting_registry():
        return tuple(
            dataclasses.replace(migration, apply=counted(migration.apply))
            for migration in registry()
        )

    monkeypatch.setattr(migrations, "registered", counting_registry)
    database.init_database(path)
    assert applied, "迁移可重复性无法验证：第一次建库没有应用任何迁移步骤"
    schema_before, ledger_before = _schema_snapshot(path), _ledger_snapshot(path)
    applied.clear()

    try:
        database.init_database(path)
    except Exception as error:
        raise AssertionError(
            "迁移可重复被破坏：已迁移的库第二次启动抛错。"
            f"输入 database={path}, 异常={type(error).__name__}: {error}"
        ) from error

    assert applied == [], (
        "迁移可重复被破坏：已迁移的库第二次启动又执行了迁移步骤。"
        f"输入 database={path}, 重复执行的步骤={applied}"
    )
    assert _schema_snapshot(path) == schema_before, (
        "迁移可重复被破坏：第二次启动改变了 schema 定义。"
        f"输入 database={path}, "
        f"变化的定义={[item for item in _schema_snapshot(path) if item not in schema_before]}, "
        f"消失的定义={[item for item in schema_before if item not in _schema_snapshot(path)]}"
    )
    assert _ledger_snapshot(path) == ledger_before, (
        "迁移可重复被破坏：第二次启动改写了 ledger 行。"
        f"输入 database={path}, "
        f"变化的行={[item for item in _ledger_snapshot(path) if item not in ledger_before]}"
    )
    with sqlite3.connect(path) as conn:
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []


@pytest.fixture()
def seeded_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "index" / "zhifan.sqlite3"
    monkeypatch.setattr(database, "get_default_database_path", lambda: path)
    database.init_database(path)
    with database.connection(path) as conn:
        conn.execute(
            """INSERT INTO documents
               (id, title, file_name, file_path, status, current_content_revision_id, created_at, updated_at)
               VALUES ('doc', '合成资料', 'doc.md', 'doc.md', 'ready', 'rev-1', ?, ?)""",
            (DAY_1.isoformat(), DAY_1.isoformat()),
        )
        for unit_id, question_id, proposition in (
            ("u1", "q-boiling", "纯水在标准大气压下的沸点是一百摄氏度"),
            ("u2", "q-pressure", "低压环境会降低水的沸点"),
        ):
            conn.execute(
                """INSERT INTO learning_units
                   (id, document_id, title, content_revision_id, status, created_at, updated_at)
                   VALUES (?, 'doc', ?, 'rev-1', 'active', ?, ?)""",
                (unit_id, f"沸点与气压-{unit_id}", DAY_1.isoformat(), DAY_1.isoformat()),
            )
            insert_question(
                conn,
                id=question_id,
                learning_unit_id=unit_id,
                type="judgment",
                stem=f"命题：{proposition}。请只输入“正确”或“错误”。",
                answer="正确",
                explanation="",
                source_refs_json="[]",
                difficulty=None,
                created_at=DAY_1.isoformat(),
            )
    return path


def _due_card(db_path: Path, card_id: str, unit_id: str, rating: int) -> str:
    card = fsrs_card_service.create_card(unit_id, db_path=db_path, card_id=card_id, now=DAY_1)
    fsrs_card_service.record_rating(str(card["id"]), rating, db_path=db_path, now=DAY_1)
    advanced = fsrs_card_service.get_card(card_id, db_path=db_path)
    assert advanced is not None
    return str(advanced["due_at"])


def test_due_at_roundtrips_between_api_models_and_the_storage_column(seeded_db: Path) -> None:
    api = TestClient(app)
    for card_id, unit_id, rating in (("card-boiling", "u1", 1), ("card-pressure", "u2", 4)):
        stored = _due_card(seeded_db, card_id, unit_id, rating)

        target = api.get(f"/api/review/today/{card_id}")
        assert target.status_code == 200, (
            "跨层序列化往返无法验证：到期卡没有出现在今日队列里。"
            f"输入 card={card_id}, unit={unit_id}, rating={rating}, due_at={stored}, 响应={target.text}"
        )
        emitted = target.json()["due_at"]
        assert emitted == stored, (
            "跨层序列化往返被破坏：API 输出的 due_at 与存储列不是同一个值。"
            f"输入 card={card_id}, 存储={stored}, API={emitted}"
        )
        assert DueReviewVariantRequest(expectedReviewDueAt=emitted).expectedReviewDueAt == stored, (
            "跨层序列化往返被破坏：换境题请求模型不能原样接住 API 输出的 due_at。"
            f"输入 card={card_id}, due_at={emitted}"
        )
        request = AnswerRequest(
            answer="正确",
            reviewCardId=card_id,
            expectedReviewDueAt=emitted,
            idempotencyKey=f"roundtrip-{card_id}",
        )
        assert request.expectedReviewDueAt == stored, (
            "跨层序列化往返被破坏：作答请求模型改写了 API 输出的 due_at。"
            f"输入 card={card_id}, due_at={emitted}, 请求模型={request.expectedReviewDueAt}"
        )

        question_id = target.json()["question"]["id"]
        answered = api.post(f"/api/questions/{question_id}/answer", json=request.model_dump())
        assert answered.status_code == 200, (
            "跨层序列化往返被破坏：把 API 自己输出的 due_at 原样送回写路径不被接受。"
            f"输入 card={card_id}, due_at={emitted}, 响应={answered.text}"
        )
        advanced_card = fsrs_card_service.get_card(card_id, db_path=seeded_db)
        assert advanced_card is not None
        advanced = str(advanced_card["due_at"])
        assert advanced != stored, (
            "跨层序列化往返被破坏：这次复查没有写出新的 due_at。"
            f"输入 card={card_id}, 之前={stored}, 之后={advanced}"
        )

    for reviewed, stored in _rating_chain_due_ats(seeded_db):
        parsed = datetime.fromisoformat(stored)
        assert parsed.isoformat() == stored and parsed.utcoffset() == timedelta(0), (
            "跨层序列化往返被破坏：存储的 due_at 不是可原样往返的 UTC ISO-8601。"
            f"输入 reviewed_at={reviewed.isoformat()}, 存储 due_at={stored}"
        )
