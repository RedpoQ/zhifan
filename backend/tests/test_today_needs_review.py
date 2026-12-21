"""Today's read-only projection of unit-less practice-pack items needing review."""
from __future__ import annotations

import json
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services import (
    fsrs_card_service,
    interactive_explainer_service,
    model_access,
    study_thread_objective,
    study_thread_pack_coach_reveal,
    study_thread_service,
)
from app.storage import database

RAW_PACK = {
    "hint": "先回想函数定义的三个必要条件。",
    "items": [
        {
            "kind": "single_choice",
            "prompt": "函数定义必须同时满足哪一组要求？",
            "options": [
                {
                    "key": "A",
                    "label": "定义域、对应法则、值域",
                    "isCorrect": True,
                    "explanation": "三者缺一不可。",
                },
                {
                    "key": "B",
                    "label": "只要定义域非空即可",
                    "isCorrect": False,
                    "explanation": "缺少对应法则就无法确定取值。",
                },
            ],
            "noteTakeaway": "三条要求缺一不可。",
        },
        {
            "kind": "true_false",
            "prompt": "只要定义域非空，函数定义就完整。",
            "options": [
                {
                    "key": "true",
                    "label": "正确",
                    "isCorrect": False,
                    "explanation": "还要求对应法则与值域。",
                },
                {
                    "key": "false",
                    "label": "错误",
                    "isCorrect": True,
                    "explanation": "三条要求都要满足。",
                },
            ],
            "noteTakeaway": "定义域非空不等于定义完整。",
        },
    ],
}

CRITERION = {
    "type": "retrieval_text_set_v1",
    "responseMode": "text",
    "completion": "all_required",
    "requiredElements": [{"id": "r1", "acceptedTexts": ["定义域、对应法则、值域"]}],
}

EXPLANATION = {
    "title": "DNS 在做什么",
    "summaryMarkdown": "## DNS 在做什么\n\nDNS 把域名解析成 IP 地址。",
    "complexity": "static_card",
    "steps": [{"label": "解析器", "text": "递归解析器替客户端逐级查询。", "page": None}],
}


class _ScriptedModel:
    def __init__(self, reply: str) -> None:
        self.reply = reply

    def answer_with_context(self, *, question: str, context: str, **kwargs) -> str:
        return self.reply


@pytest.fixture()
def db_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "index" / "zhifan.sqlite3"
    monkeypatch.setattr(database, "get_default_database_path", lambda: path)
    monkeypatch.setattr(database, "get_default_data_dir", lambda: tmp_path)
    database.init_database(path)

    def fake(snapshot, *, focus_hint=None, retry_feedback=None, conversation_id=None):
        return json.loads(json.dumps(RAW_PACK))

    monkeypatch.setattr(study_thread_service, "_pack_model_generation", fake)
    return path


def _objective_thread(
    path: Path, *, thread_id: str, title: str, key: str
) -> tuple[str, dict]:
    thread = study_thread_service.create_thread(
        db_path=path,
        problem_statement=title,
        title=title,
        idempotency_key=key,
        thread_id=thread_id,
    )["bundle"]["thread"]
    study_thread_objective.seal_objective_version(
        thread["id"],
        db_path=path,
        idempotency_key=f"seal-{key}",
        action_text="回忆并写出",
        content_text="函数定义的三个必要条件",
        criterion=CRITERION,
    )
    generated = study_thread_service.generate_structured_practice_pack(
        thread["id"], db_path=path
    )
    return thread["id"], generated["pack"]


def _seed_unit_material(path: Path) -> None:
    with closing(database.get_connection(path)) as conn:
        conn.execute(
            """
            INSERT INTO documents
              (id, title, file_name, file_path, page_count, status,
               created_at, updated_at, current_content_revision_id)
            VALUES ('doc-1','实验报告','report.md','/tmp/report.md',1,'ready',
                    '2026-01-01T00:00:00+00:00','2026-01-01T00:00:00+00:00','rev-1')
            """
        )
        conn.execute(
            """
            INSERT INTO learning_units
              (id, document_id, title, summary, key_points_json, difficulties_json,
               source_refs_json, content_revision_id, status, created_at, updated_at)
            VALUES ('unit-1','doc-1','图 3','摘要','[]','[]','[{"chunkId":"chunk-1"}]','rev-1',
                    'active','2026-01-01T00:00:00+00:00','2026-01-01T00:00:00+00:00')
            """
        )
        conn.execute(
            """
            INSERT INTO chunks
              (id, document_id, page_start, page_end, section, content, token_count, created_at)
            VALUES ('chunk-1','doc-1',1,1,'图 3','图 3 展示因果链',10,
                    '2026-01-01T00:00:00+00:00')
            """
        )
        conn.commit()


def _reveal(
    path: Path, thread_id: str, item_id: str, key: str, *, occurred_at: str | None = None
) -> str:
    if occurred_at is None:
        result = study_thread_pack_coach_reveal.record_practice_pack_coach_reveal(
            thread_id, item_id, db_path=path, idempotency_key=key
        )
        return str(result["itemId"])
    with pytest.MonkeyPatch.context() as clock:
        clock.setattr(study_thread_pack_coach_reveal, "now_iso", lambda: occurred_at)
        result = study_thread_pack_coach_reveal.record_practice_pack_coach_reveal(
            thread_id, item_id, db_path=path, idempotency_key=key
        )
    return str(result["itemId"])


def _snapshot(path: Path) -> list[str]:
    with database.readonly_connection(path) as conn:
        return list(conn.iterdump())


def _counts(path: Path) -> tuple[int, int]:
    with database.readonly_connection(path) as conn:
        cards = conn.execute("SELECT COUNT(*) FROM fsrs_cards").fetchone()[0]
        weakness = conn.execute("SELECT COUNT(*) FROM weakness_items").fetchone()[0]
    return int(cards), int(weakness)


def test_today_needs_review_projects_unitless_revealed_item_and_never_writes(db_path):
    thread_id, pack = _objective_thread(
        db_path, thread_id="thread-objective", title="函数定义复习", key="objective-1"
    )
    item = pack["items"][0]
    _reveal(
        db_path, thread_id, item["itemId"], "reveal-1",
        occurred_at="2026-03-01T08:00:00+00:00",
    )
    before = _snapshot(db_path)
    before_counts = _counts(db_path)

    response = TestClient(app).get("/api/review/today")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["items"] == []
    assert body["needs_review"] == [
        {
            "thread_id": thread_id,
            "thread_title": "函数定义复习",
            "item_id": item["itemId"],
            "prompt_summary": "函数定义必须同时满足哪一组要求？",
            "needs_review": True,
            "last_revealed_at": "2026-03-01T08:00:00+00:00",
        }
    ]
    assert "learning_unit_id" not in body["needs_review"][0]
    assert "learningUnitId" not in body["needs_review"][0]
    assert _snapshot(db_path) == before
    assert _counts(db_path) == before_counts == (0, 0)


def test_today_needs_review_skips_deleted_unit_bound_unrevealed_and_retired_items(db_path):
    _seed_unit_material(db_path)
    unit_thread = study_thread_service.create_thread(
        db_path=db_path,
        problem_statement="讲清图 3 的因果链",
        title="单元线程",
        idempotency_key="unit-1",
        source={
            "documentId": "doc-1",
            "learningUnitId": "unit-1",
            "chunkId": "chunk-1",
            "contentRevisionId": "rev-1",
        },
    )["bundle"]["thread"]
    unit_pack = study_thread_service.generate_structured_practice_pack(
        unit_thread["id"], db_path=db_path
    )["pack"]
    _reveal(db_path, unit_thread["id"], unit_pack["items"][0]["itemId"], "unit-reveal")

    unrevealed_id, _unrevealed_pack = _objective_thread(
        db_path, thread_id="thread-unrevealed", title="未暴露线程", key="unrevealed-1"
    )
    deleted_id, deleted_pack = _objective_thread(
        db_path, thread_id="thread-deleted", title="已删除线程", key="deleted-1"
    )
    _reveal(db_path, deleted_id, deleted_pack["items"][0]["itemId"], "deleted-reveal")
    with closing(database.get_connection(db_path)) as conn:
        conn.execute(
            "UPDATE study_threads SET deleted_at = ? WHERE id = ?",
            ("2026-03-02T00:00:00+00:00", deleted_id),
        )
        conn.commit()

    active_id, active_pack = _objective_thread(
        db_path, thread_id="thread-active", title="活跃线程", key="active-1"
    )
    retired_item = active_pack["items"][0]
    _reveal(
        db_path, active_id, retired_item["itemId"], "retired-reveal",
        occurred_at="2026-03-04T08:00:00+00:00",
    )
    regenerated = study_thread_service.generate_structured_practice_pack(
        active_id, db_path=db_path, regenerate=True, idempotency_key="active-regen"
    )["pack"]
    active_item = regenerated["items"][0]
    assert active_item["itemId"] != retired_item["itemId"]
    _reveal(
        db_path, active_id, active_item["itemId"], "active-reveal",
        occurred_at="2026-03-03T08:00:00+00:00",
    )

    body = TestClient(app).get("/api/review/today").json()

    assert [(entry["thread_id"], entry["item_id"]) for entry in body["needs_review"]] == [
        (active_id, active_item["itemId"])
    ]
    assert body["needs_review"][0]["thread_title"] == "活跃线程"
    assert unrevealed_id not in [entry["thread_id"] for entry in body["needs_review"]]


def test_today_needs_review_sorts_latest_reveal_first_then_ids_and_respects_limit(db_path):
    first_id, first_pack = _objective_thread(
        db_path, thread_id="thread-a", title="线程甲", key="sort-1"
    )
    second_id, second_pack = _objective_thread(
        db_path, thread_id="thread-b", title="线程乙", key="sort-2"
    )
    third_id, third_pack = _objective_thread(
        db_path, thread_id="thread-c", title="线程丙", key="sort-3"
    )
    for thread_id, pack, key, occurred_at in (
        (first_id, first_pack, "reveal-a", "2026-03-01T08:00:00+00:00"),
        (second_id, second_pack, "reveal-b", "2026-03-02T08:00:00+00:00"),
        (third_id, third_pack, "reveal-c", "2026-03-02T08:00:00+00:00"),
    ):
        _reveal(
            db_path, thread_id, pack["items"][0]["itemId"], key,
            occurred_at=occurred_at,
        )

    body = TestClient(app).get("/api/review/today").json()

    assert [entry["thread_id"] for entry in body["needs_review"]] == [
        "thread-b", "thread-c", "thread-a",
    ]
    limited = TestClient(app).get("/api/review/today?limit=1").json()
    assert [entry["thread_id"] for entry in limited["needs_review"]] == ["thread-b"]


def test_today_needs_review_covers_explainer_pack_threads(db_path, monkeypatch):
    thread = study_thread_service.create_thread(
        db_path=db_path,
        problem_statement="DNS 是什么？",
        title="自由探索 DNS",
        idempotency_key="explainer-1",
        thread_id="thread-explainer",
    )["bundle"]["thread"]
    model = _ScriptedModel(json.dumps(EXPLANATION, ensure_ascii=False))
    monkeypatch.setattr(model_access, "require_client", lambda **_kwargs: (model, "fake"))
    interactive_explainer_service.get_or_generate_unit_explanation(
        study_thread_id=thread["id"], db_path=db_path
    )
    pack = study_thread_service.generate_structured_practice_pack(
        thread["id"], db_path=db_path
    )["pack"]
    item = pack["items"][0]
    _reveal(db_path, thread["id"], item["itemId"], "explainer-reveal")

    body = TestClient(app).get("/api/review/today").json()

    assert [(entry["thread_id"], entry["item_id"]) for entry in body["needs_review"]] == [
        ("thread-explainer", item["itemId"])
    ]
    assert body["needs_review"][0]["thread_title"] == "自由探索 DNS"


def test_today_needs_review_does_not_change_the_bound_unit_due_queue(db_path):
    _seed_unit_material(db_path)
    past = datetime(2020, 1, 1, tzinfo=UTC)
    card = fsrs_card_service.create_card(
        "unit-1", db_path=db_path, card_id="release:unit-1", now=past
    )
    fsrs_card_service.record_rating(card["id"], 1, db_path=db_path, now=past)
    thread_id, pack = _objective_thread(
        db_path, thread_id="thread-with-due", title="并行线程", key="due-1"
    )
    item = pack["items"][0]
    _reveal(db_path, thread_id, item["itemId"], "due-reveal")
    before = _snapshot(db_path)

    body = TestClient(app).get("/api/review/today").json()

    assert [entry["card_id"] for entry in body["items"]] == ["release:unit-1"]
    assert [entry["thread_id"] for entry in body["needs_review"]] == [thread_id]
    assert _snapshot(db_path) == before


_RETEST_VARIANT_PACK = {
    "hint": "",
    "items": [
        {
            "kind": "true_false",
            "prompt": "换一个场景后，定义域非空是否足以完整定义函数？",
            "options": [
                {
                    "key": "true",
                    "label": "正确",
                    "isCorrect": False,
                    "explanation": "还需要对应法则与值域。",
                },
                {
                    "key": "false",
                    "label": "错误",
                    "isCorrect": True,
                    "explanation": "函数定义需要三者同时满足。",
                },
            ],
            "noteTakeaway": "定义域非空不等于定义完整。",
        }
    ],
}


def test_today_needs_review_removes_item_after_independent_retest_clear_and_restores_on_reveal(
    db_path: Path,
) -> None:
    from app.services import (
        study_thread_pack_retest_variant,
        study_thread_pack_review_state as review_state,
    )

    thread_id, pack = _objective_thread(
        db_path, thread_id="thread-retest-clear", title="函数定义复测", key="retest-clear-1"
    )
    item = pack["items"][0]
    _reveal(
        db_path, thread_id, item["itemId"], "reveal-retest-clear",
        occurred_at="2026-03-01T08:00:00+00:00",
    )
    initial = TestClient(app).get("/api/review/today").json()
    assert [(entry["thread_id"], entry["item_id"]) for entry in initial["needs_review"]] == [
        (thread_id, item["itemId"])
    ]

    variant = study_thread_pack_retest_variant.generate_pack_retest_variant(
        thread_id,
        item["itemId"],
        db_path=db_path,
        idempotency_key="retest-clear-variant",
        generate=lambda snapshot, *, focus_hint=None, retry_feedback=None, conversation_id=None: json.loads(
            json.dumps(_RETEST_VARIANT_PACK)
        ),
    )
    with pytest.MonkeyPatch.context() as clock:
        clock.setattr(
            review_state,
            "now_iso",
            lambda: "2026-03-02T08:00:00+00:00",
        )
        submitted = TestClient(app).post(
            f"/api/study-threads/{thread_id}/practice-pack/items/{item['itemId']}"
            f"/retest-variant/{variant['variantId']}/submit",
            json={"idempotencyKey": "retest-clear-submit", "selectedKey": "false"},
        )
    assert submitted.status_code == 200, submitted.text
    assert submitted.json()["reviewState"] == "cleared_independently"

    cleared = TestClient(app).get("/api/review/today").json()
    assert cleared["needs_review"] == []

    _reveal(
        db_path, thread_id, item["itemId"], "reveal-retest-restore",
        occurred_at="2026-03-05T08:00:00+00:00",
    )
    restored = TestClient(app).get("/api/review/today").json()
    assert len(restored["needs_review"]) == 1
    assert restored["needs_review"][0]["thread_id"] == thread_id
    assert restored["needs_review"][0]["item_id"] == item["itemId"]
    assert restored["needs_review"][0]["last_revealed_at"] == "2026-03-05T08:00:00+00:00"
