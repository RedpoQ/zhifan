from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from threading import Barrier
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services import answer_service, fsrs_card_service, model_access
from app.services.llm_client import LLMClientError
from app.storage import database
from app.storage.repositories import insert_question

DAY_1 = datetime(2026, 1, 1, 12, tzinfo=UTC)
EXCERPT = "液体的沸点随外界气压的降低而降低。"
CONTENT = EXCERPT + "标准大气压下水约在一百摄氏度沸腾。"
SOURCE_REF = {"page": 1, "excerpt": CONTENT, "chunkId": "chunk-1"}
ANCHOR_STEM = "命题：纯水在标准大气压下的沸点是一百摄氏度。请只输入“正确”或“错误”。"
TRANSFER_STEM = "命题：把开口烧杯搬到高原后，低气压会降低水的沸点。请只输入“正确”或“错误”。"


def _candidate(
    *,
    stem: str = TRANSFER_STEM,
    question_type: str = "judgment",
    correct_answers: list[str] | None = None,
    source_refs: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    if correct_answers is None:
        correct_answers = ["true"] if question_type == "judgment" else ["低气压会降低水的沸点"]
    return {
        "question": stem,
        "question_type": question_type,
        "options": (
            [{"key": "true", "text": "正确"}, {"key": "false", "text": "错误"}]
            if question_type == "judgment" else []
        ),
        "correct_answers": correct_answers,
        "source_refs": [SOURCE_REF] if source_refs is None else source_refs,
    }


class StubProvider:
    def __init__(
        self,
        payload: dict[str, Any] | None = None,
        *,
        raw: str | None = None,
        error: bool = False,
        on_call: Any = None,
    ) -> None:
        self.payload = payload if payload is not None else {"questions": [_candidate()]}
        self.raw = raw
        self.error = error
        self.on_call = on_call
        self.calls: list[tuple[str, str]] = []

    def answer_with_context(
        self, *, question: str, context: str, **kwargs: object
    ) -> str:
        self.calls.append((question, context))
        if self.on_call is not None:
            self.on_call()
        if self.error:
            raise LLMClientError("stub provider failed")
        return self.raw if self.raw is not None else json.dumps(self.payload, ensure_ascii=False)


@pytest.fixture()
def db_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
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
        conn.execute(
            """INSERT INTO chunks (id, document_id, page_start, page_end, content, created_at)
               VALUES ('chunk-1', 'doc', 1, 1, ?, ?)""",
            (CONTENT, DAY_1.isoformat()),
        )
        conn.execute(
            """INSERT INTO learning_units
               (id, document_id, title, summary, key_points_json, difficulties_json,
                source_refs_json, content_revision_id, status, created_at, updated_at)
               VALUES ('u1', 'doc', '沸点与气压', '比较不同气压下的沸点',
                       '["气压会改变液体沸点"]', '["迁移到新场景"]', ?, 'rev-1', 'active', ?, ?)""",
            (json.dumps([SOURCE_REF], ensure_ascii=False), DAY_1.isoformat(), DAY_1.isoformat()),
        )
        insert_question(
            conn,
            id="anchor",
            learning_unit_id="u1",
            type="judgment",
            stem=ANCHOR_STEM,
            answer="正确",
            explanation="标准大气压下水约在一百摄氏度沸腾。",
            source_refs_json=json.dumps([SOURCE_REF], ensure_ascii=False),
            difficulty=None,
            created_at=DAY_1.isoformat(),
        )
    answer_service.submit_answer("anchor", "错误", db_path=path)
    card = fsrs_card_service.create_card("u1", db_path=path, card_id="due-card", now=DAY_1)
    fsrs_card_service.record_rating(card["id"], 1, db_path=path, now=DAY_1)
    return path


def _add_unit(db_path: Path, unit_id: str, question_id: str, stem: str) -> None:
    with database.connection(db_path) as conn:
        conn.execute(
            """INSERT INTO learning_units
               (id, document_id, title, summary, key_points_json, difficulties_json,
                source_refs_json, content_revision_id, status, created_at, updated_at)
               VALUES (?, 'doc', ?, '比较气压与沸点', '[]', '[]', ?, 'rev-1', 'active', ?, ?)""",
            (unit_id, unit_id, json.dumps([SOURCE_REF], ensure_ascii=False),
             DAY_1.isoformat(), DAY_1.isoformat()),
        )
        insert_question(
            conn,
            id=question_id,
            learning_unit_id=unit_id,
            type="judgment",
            stem=stem,
            answer="正确",
            explanation="",
            source_refs_json=json.dumps([SOURCE_REF], ensure_ascii=False),
            difficulty=None,
            created_at=DAY_1.isoformat(),
        )


def _install_provider(monkeypatch: pytest.MonkeyPatch, provider: StubProvider) -> None:
    monkeypatch.setattr(model_access, "require_client", lambda: (provider, "test-stub"))


def _dump(db_path: Path) -> list[str]:
    with database.readonly_connection(db_path) as conn:
        return list(conn.iterdump())


def _count(db_path: Path, table: str) -> int:
    with database.readonly_connection(db_path) as conn:
        return conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]


def _target(api: TestClient, card_id: str = "due-card") -> dict[str, Any]:
    response = api.get(f"/api/review/today/{card_id}")
    assert response.status_code == 200, response.text
    return response.json()


def _variant(api: TestClient, target: dict[str, Any], card_id: str = "due-card") -> dict[str, Any]:
    response = api.post(
        f"/api/review/today/{card_id}/variant",
        json={"expectedReviewDueAt": target["due_at"]},
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_generation_persists_and_get_reuses_the_same_transfer_question(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    provider = StubProvider()
    _install_provider(monkeypatch, provider)
    api = TestClient(app)
    target = _target(api)
    attempts_before = _count(db_path, "answer_attempts")
    card_before = fsrs_card_service.get_card("due-card", db_path=db_path)

    generated = _variant(api, target)
    assert generated["selection_reason"] == "transfer"
    assert generated["card_id"] == "due-card"
    assert generated["due_at"] == target["due_at"]
    assert generated["question"]["id"].startswith("transfer-")
    assert generated["question"]["type"] == "judgment"
    assert generated["question"]["interaction_mode"] == "text"
    assert generated["question"]["options"] == []
    assert generated["question"]["stem"] == TRANSFER_STEM
    assert "answer" not in generated["question"]
    assert "explanation" not in generated["question"]
    assert len(provider.calls) == 1
    prompt, context = provider.calls[0]
    assert ANCHOR_STEM in prompt
    assert "materially different real-world scenario" in prompt
    assert EXCERPT in context

    before_read = _dump(db_path)
    reused = _target(api)
    assert reused["selection_reason"] == "transfer"
    assert reused["question"] == generated["question"]
    assert _dump(db_path) == before_read
    assert _variant(api, target)["question"] == generated["question"]
    assert len(provider.calls) == 1
    assert _count(db_path, "questions") == 2
    assert _count(db_path, "answer_attempts") == attempts_before
    assert fsrs_card_service.get_card("due-card", db_path=db_path) == card_before


def test_transfer_question_is_judged_by_the_existing_answer_api(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install_provider(monkeypatch, StubProvider())
    api = TestClient(app)
    target = _target(api)
    generated = _variant(api, target)

    response = api.post(
        f"/api/questions/{generated['question']['id']}/answer",
        json={
            "answer": "正确",
            "reviewCardId": "due-card",
            "expectedReviewDueAt": target["due_at"],
            "idempotencyKey": "transfer-answer",
        },
    )
    assert response.status_code == 200, response.text
    assert response.json()["result"] == "correct"
    with database.readonly_connection(db_path) as conn:
        row = conn.execute(
            "SELECT result FROM answer_attempts WHERE question_id = ?",
            (generated["question"]["id"],),
        ).fetchone()
        assert row["result"] == "correct"


@pytest.mark.parametrize("hint_used", [False, True], ids=["latest-formal", "hint-dependency"])
def test_latest_formal_or_hint_dependent_question_is_the_transfer_anchor(
    db_path: Path, monkeypatch: pytest.MonkeyPatch, hint_used: bool
) -> None:
    unit_id = "hint-unit" if hint_used else "formal-unit"
    question_id = "hint-anchor" if hint_used else "formal-anchor"
    anchor_stem = ANCHOR_STEM
    _add_unit(db_path, unit_id, question_id, anchor_stem)
    answer_service.submit_answer(
        question_id, "正确", db_path=db_path, hint_used=hint_used,
    )
    card = fsrs_card_service.create_card(
        unit_id, db_path=db_path, card_id="anchor-card", now=DAY_1,
    )
    fsrs_card_service.record_rating(card["id"], 1, db_path=db_path, now=DAY_1)
    provider = StubProvider()
    _install_provider(monkeypatch, provider)
    api = TestClient(app)

    generated = _variant(api, _target(api, "anchor-card"), "anchor-card")
    assert generated["selection_reason"] == "transfer"
    assert anchor_stem in provider.calls[0][0]


def test_generation_without_a_model_does_not_write(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def unavailable() -> Any:
        raise model_access.ModelUnavailable("no_profile")

    monkeypatch.setattr(model_access, "require_client", unavailable)
    api = TestClient(app)
    target = _target(api)
    before = _dump(db_path)

    response = api.post(
        "/api/review/today/due-card/variant",
        json={"expectedReviewDueAt": target["due_at"]},
    )
    assert response.status_code == 503, response.text
    assert response.json()["detail"]["code"] == "MODEL_NOT_CONFIGURED"
    assert _dump(db_path) == before


@pytest.mark.parametrize(
    "payload",
    [
        {"questions": [_candidate(stem=ANCHOR_STEM)]},
        {"questions": [_candidate(
            stem="请说明低气压如何改变水的沸点",
            question_type="understanding",
        )]},
        {"questions": [_candidate(source_refs=[{
            "page": 1, "excerpt": EXCERPT, "chunkId": "missing-chunk",
        }])]},
        {"questions": [_candidate(
            stem="命题：低气压会降低水的沸点，因此该说法正确。请只输入“正确”或“错误”。",
        )]},
    ],
    ids=["duplicate-stem", "non-judgment", "stale-source", "answer-in-proposition"],
)
def test_rejected_candidates_do_not_write(
    db_path: Path, monkeypatch: pytest.MonkeyPatch, payload: dict[str, Any]
) -> None:
    _install_provider(monkeypatch, StubProvider(payload))
    api = TestClient(app)
    target = _target(api)
    before = _dump(db_path)

    response = api.post(
        "/api/review/today/due-card/variant",
        json={"expectedReviewDueAt": target["due_at"]},
    )
    assert response.status_code == 422, response.text
    assert response.json()["detail"]["code"] == "CANDIDATES_REJECTED"
    assert _dump(db_path) == before


def test_provider_failure_does_not_write(db_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _install_provider(monkeypatch, StubProvider(raw="not-json"))
    api = TestClient(app)
    target = _target(api)
    before = _dump(db_path)

    response = api.post(
        "/api/review/today/due-card/variant",
        json={"expectedReviewDueAt": target["due_at"]},
    )
    assert response.status_code == 502, response.text
    assert response.json()["detail"]["code"] == "LLM_FAILED"
    assert _dump(db_path) == before


def test_stale_due_at_is_refused_before_calling_the_model(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    provider = StubProvider()
    _install_provider(monkeypatch, provider)
    api = TestClient(app)
    before = _dump(db_path)

    response = api.post(
        "/api/review/today/due-card/variant",
        json={"expectedReviewDueAt": "1999-01-01T00:00:00+00:00"},
    )
    assert response.status_code == 409, response.text
    assert response.json()["detail"]["code"] == "REVIEW_CARD_MISMATCH"
    assert provider.calls == []
    assert _dump(db_path) == before


def test_card_change_during_generation_is_rechecked_before_save(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def change_card() -> None:
        with database.connection(db_path) as conn:
            conn.execute(
                "UPDATE fsrs_cards SET due_at = ? WHERE id = 'due-card'",
                ("2099-01-01T00:00:00+00:00",),
            )

    _install_provider(monkeypatch, StubProvider(on_call=change_card))
    api = TestClient(app)
    target = _target(api)
    questions_before = _count(db_path, "questions")
    attempts_before = _count(db_path, "answer_attempts")

    response = api.post(
        "/api/review/today/due-card/variant",
        json={"expectedReviewDueAt": target["due_at"]},
    )
    assert response.status_code == 409, response.text
    assert response.json()["detail"]["code"] == "REVIEW_CARD_MISMATCH"
    assert _count(db_path, "questions") == questions_before
    assert _count(db_path, "answer_attempts") == attempts_before


def test_revision_change_during_generation_rolls_back_the_question(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def change_revision() -> None:
        with database.connection(db_path) as conn:
            conn.execute("UPDATE documents SET current_content_revision_id = 'rev-2' WHERE id = 'doc'")
            conn.execute("UPDATE learning_units SET content_revision_id = 'rev-2' WHERE id = 'u1'")

    _install_provider(monkeypatch, StubProvider(on_call=change_revision))
    api = TestClient(app)
    target = _target(api)
    questions_before = _count(db_path, "questions")
    attempts_before = _count(db_path, "answer_attempts")

    response = api.post(
        "/api/review/today/due-card/variant",
        json={"expectedReviewDueAt": target["due_at"]},
    )
    assert response.status_code == 409, response.text
    assert response.json()["detail"]["code"] == "CONTENT_REVISION_SUPERSEDED"
    assert _count(db_path, "questions") == questions_before
    assert _count(db_path, "answer_attempts") == attempts_before


@pytest.mark.parametrize("next_context", ["new-due", "new-card"])
def test_expired_variant_is_not_reused_or_answerable_in_a_new_context(
    db_path: Path, monkeypatch: pytest.MonkeyPatch, next_context: str
) -> None:
    _install_provider(monkeypatch, StubProvider())
    api = TestClient(app)
    original = _target(api)
    generated = _variant(api, original)
    variant_id = generated["question"]["id"]
    if next_context == "new-due":
        card_id = "due-card"
        with database.connection(db_path) as conn:
            conn.execute(
                "UPDATE fsrs_cards SET due_at = ? WHERE id = ?",
                (datetime.now(UTC).isoformat(), card_id),
            )
    else:
        card_id = "next-card"
        card = fsrs_card_service.create_card(
            "u1", db_path=db_path, card_id=card_id, now=DAY_1,
        )
        fsrs_card_service.record_rating(card["id"], 1, db_path=db_path, now=DAY_1)
        with database.connection(db_path) as conn:
            conn.execute(
                "UPDATE fsrs_cards SET due_at = ? WHERE id = ?",
                (original["due_at"], card_id),
            )
            conn.execute(
                "UPDATE fsrs_cards SET due_at = ? WHERE id = 'due-card'",
                ("2099-01-01T00:00:00+00:00",),
            )

    target = _target(api, card_id)
    assert target["selection_reason"] != "transfer"
    assert target["question"]["id"] != variant_id
    attempts_before = _count(db_path, "answer_attempts")
    response = api.post(
        f"/api/questions/{variant_id}/answer",
        json={
            "answer": "正确",
            "reviewCardId": card_id,
            "expectedReviewDueAt": target["due_at"],
            "idempotencyKey": f"forged-{next_context}",
        },
    )
    assert response.status_code == 409, response.text
    assert response.json()["detail"]["code"] == "REVIEW_CARD_MISMATCH"
    assert _count(db_path, "answer_attempts") == attempts_before


def test_concurrent_generation_saves_one_stable_question(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    barrier = Barrier(2)
    provider = StubProvider(on_call=barrier.wait)
    _install_provider(monkeypatch, provider)
    target = _target(TestClient(app))
    body = {"expectedReviewDueAt": target["due_at"]}

    def submit() -> tuple[int, dict[str, Any]]:
        response = TestClient(app).post("/api/review/today/due-card/variant", json=body)
        return response.status_code, response.json()

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: submit(), range(2)))
    assert [status for status, _ in results] == [200, 200], results
    assert results[0][1]["question"] == results[1][1]["question"]
    assert len(provider.calls) == 2
    assert _count(db_path, "questions") == 2
