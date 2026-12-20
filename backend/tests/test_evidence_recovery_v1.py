from __future__ import annotations

import json
from contextlib import closing
from pathlib import Path

import pytest
from fastapi import HTTPException

from app.api.agent_context_request import central_workbench
from app.services import study_thread_service
from app.services.agent.central_workbench import render_central_workbench_section
from app.services.study_thread_continuity import derive_read_only_recovery_projection
from app.storage import database


def _valid_practice_context() -> dict[str, object]:
    return {
        "centralWorkbench": {
            "threadId": "thread-1",
            "tab": "challenge",
            "artifact": None,
            "practiceItem": {
                "itemId": "pack-item-1",
                "kind": "true_false",
                "prompt": "二叉树中某个结点的左右子结点互换后，得到的仍是同一棵二叉树。",
                "visibleOptions": [
                    {"key": "true", "label": "正确"},
                    {"key": "false", "label": "错误"},
                ],
                "attemptCount": 0,
                "hintViewed": False,
            },
        }
    }


def test_central_workbench_practice_item_enabled_by_default(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("ZHIFAN_EVIDENCE_RECOVERY_V1", raising=False)
    parsed = central_workbench(_valid_practice_context(), expected_thread_id="thread-1")
    assert parsed is not None
    assert parsed["practiceItem"] is not None
    assert parsed["practiceItem"]["itemId"] == "pack-item-1"
    rendered = render_central_workbench_section(parsed)
    assert "防剧透保护隐藏" in rendered
    assert "当前中央没有可读取的工件" not in rendered


def test_central_workbench_option_a_hides_stem_at_zero_attempts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("ZHIFAN_EVIDENCE_RECOVERY_V1", raising=False)
    parsed = central_workbench(_valid_practice_context(), expected_thread_id="thread-1")
    assert parsed is not None
    assert parsed["practiceItem"]["itemId"] == "pack-item-1"
    assert parsed["practiceItem"]["prompt"] is None
    assert parsed["practiceItem"]["visibleOptions"] == []
    rendered = render_central_workbench_section(parsed)
    assert "防剧透保护隐藏" in rendered
    assert "二叉树中某个结点的左右子结点互换后" not in rendered


def test_central_workbench_exposes_stem_after_first_attempt(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("ZHIFAN_EVIDENCE_RECOVERY_V1", raising=False)
    ctx = _valid_practice_context()
    ctx["centralWorkbench"]["practiceItem"]["attemptCount"] = 1
    parsed = central_workbench(ctx, expected_thread_id="thread-1")
    assert parsed is not None
    assert parsed["practiceItem"]["prompt"] is not None
    rendered = render_central_workbench_section(parsed)
    assert "二叉树中某个结点的左右子结点互换后" in rendered
    assert "true: 正确 | false: 错误" in rendered
    assert "精准复盘错因" in rendered


def test_central_workbench_exposes_stem_when_reveal_requested(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("ZHIFAN_EVIDENCE_RECOVERY_V1", raising=False)
    ctx = _valid_practice_context()
    ctx["centralWorkbench"]["practiceItem"]["revealRequested"] = True
    parsed = central_workbench(ctx, expected_thread_id="thread-1")
    assert parsed is not None
    assert parsed["practiceItem"]["prompt"] is not None
    assert parsed["practiceItem"]["revealRequested"] is True
    rendered = render_central_workbench_section(parsed)
    assert "二叉树中某个结点的左右子结点互换后" in rendered
    assert "教练已讲 · 需回看 / 非独立掌握" in rendered
    assert "请直接讲清正确答案" in rendered


@pytest.mark.parametrize(
    "forbidden_key,forbidden_value",
    [
        ("correctKey", "false"),
        ("correctKeys", ["false"]),
        ("expectedAnswer", "错误"),
        ("noteTakeaway", "左右子结点有次序"),
        ("correctExplanation", "互换后是另一棵树"),
        ("isCorrect", True),
    ],
)
def test_central_workbench_rejects_protected_answer_fields(
    monkeypatch: pytest.MonkeyPatch,
    forbidden_key: str,
    forbidden_value: object,
) -> None:
    monkeypatch.delenv("ZHIFAN_EVIDENCE_RECOVERY_V1", raising=False)
    ctx = _valid_practice_context()
    ctx["centralWorkbench"]["practiceItem"][forbidden_key] = forbidden_value
    with pytest.raises(HTTPException) as exc_info:
        central_workbench(ctx, expected_thread_id="thread-1")
    assert exc_info.value.status_code == 422


def test_central_workbench_rejects_is_correct_inside_visible_options(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("ZHIFAN_EVIDENCE_RECOVERY_V1", raising=False)
    ctx = _valid_practice_context()
    ctx["centralWorkbench"]["practiceItem"]["visibleOptions"][0]["isCorrect"] = False
    with pytest.raises(HTTPException) as exc_info:
        central_workbench(ctx, expected_thread_id="thread-1")
    assert exc_info.value.status_code == 422


def test_derive_read_only_recovery_projection_is_enabled_by_default(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    empty_thread = {
        "title": "数据结构的二叉树",
        "problem_statement": "数据结构的二叉树",
        "checkpoint_summary": None,
        "next_action": None,
    }
    monkeypatch.delenv("ZHIFAN_EVIDENCE_RECOVERY_V1", raising=False)
    derived = derive_read_only_recovery_projection(
        empty_thread, unfinished_practice_item_id="item-2"
    )
    assert derived["derived"] is True
    assert "item-2" in derived["checkpointSummary"]
    assert "item-2" in derived["nextAction"]
    assert derived["targetTab"] == "challenge"


def test_derive_read_only_recovery_projection_follows_fixed_priority(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("ZHIFAN_EVIDENCE_RECOVERY_V1", raising=False)
    thread = {
        "title": "线程标题",
        "problem_statement": "主问题陈述",
        "checkpoint_summary": None,
        "next_action": None,
    }
    challenge = derive_read_only_recovery_projection(
        thread,
        unanswered_challenge_prompt="为什么交换左右子树不是同一棵树？",
        latest_user_message="我卡在归纳步骤",
    )
    assert challenge["derived"] is True
    assert challenge["targetTab"] == "challenge"
    assert "为什么交换左右子树不是同一棵树？"[:40] in challenge["nextAction"]

    message = derive_read_only_recovery_projection(
        thread, latest_user_message="我卡在归纳步骤"
    )
    assert message["derived"] is True
    assert message["targetTab"] == "explainer"
    assert "我卡在归纳步骤" in message["nextAction"]

    fallback = derive_read_only_recovery_projection(thread)
    assert fallback["derived"] is True
    assert "线程标题" in fallback["checkpointSummary"]
    assert "线程标题" in fallback["nextAction"]

    untitled = {
        "title": None,
        "problem_statement": "只有主问题陈述",
        "checkpoint_summary": None,
        "next_action": None,
    }
    assert "只有主问题陈述" in derive_read_only_recovery_projection(untitled)["nextAction"]


def test_derive_read_only_recovery_projection_keeps_manual_values(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("ZHIFAN_EVIDENCE_RECOVERY_V1", raising=False)
    manual_thread = {
        "title": "子网掩码课题",
        "problem_statement": "子网掩码怎么算",
        "checkpoint_summary": "已完成 /24 判断",
        "next_action": "练习 /26 边界",
    }
    manual = derive_read_only_recovery_projection(
        manual_thread,
        unfinished_practice_item_id="item-9",
        unanswered_challenge_prompt="未作答检验题",
        latest_user_message="最近用户消息",
    )
    assert manual["derived"] is False
    assert manual["checkpointSummary"] == "已完成 /24 判断"
    assert manual["nextAction"] == "练习 /26 边界"

    summary_only = {
        "title": "子网掩码课题",
        "problem_statement": "子网掩码怎么算",
        "checkpoint_summary": "已手动断点",
        "next_action": None,
    }
    half = derive_read_only_recovery_projection(
        summary_only, unfinished_practice_item_id="item-3"
    )
    assert half["checkpointSummary"] == "已手动断点"
    assert "item-3" in half["nextAction"]


def test_list_threads_derives_checkpoint_without_writing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("ZHIFAN_EVIDENCE_RECOVERY_V1", raising=False)
    db_path = tmp_path / "index" / "zhifan.sqlite3"
    database.init_database(db_path)
    created = study_thread_service.create_thread(
        db_path=db_path,
        problem_statement="准备实验报告汇报",
        idempotency_key="create-1",
    )
    thread_id = created["bundle"]["thread"]["id"]

    def snapshot() -> tuple[int, str | None, str | None, int]:
        with closing(database.get_readonly_connection(db_path)) as conn:
            row = conn.execute(
                "SELECT revision, checkpoint_summary, next_action "
                "FROM study_threads WHERE id = ?",
                (thread_id,),
            ).fetchone()
            checkpoints = conn.execute(
                "SELECT COUNT(*) FROM study_thread_checkpoints WHERE thread_id = ?",
                (thread_id,),
            ).fetchone()[0]
        return (
            int(row["revision"]),
            row["checkpoint_summary"],
            row["next_action"],
            int(checkpoints),
        )

    before = snapshot()
    first = study_thread_service.list_threads(db_path=db_path)
    second = study_thread_service.list_threads(db_path=db_path)
    after = snapshot()

    thread = next(item for item in first["threads"] if item["id"] == thread_id)
    assert thread["checkpointSummary"] == "待开始：准备实验报告汇报"
    assert thread["nextAction"] == "进入「准备实验报告汇报」继续下一步"
    again = next(item for item in second["threads"] if item["id"] == thread_id)
    assert again["nextAction"] == thread["nextAction"]

    assert before == (1, None, None, 0)
    assert after == before


_COACH_REVEAL_PACK = {
    "hint": "先回想图 3 的因果链。",
    "items": [
        {
            "kind": "true_false",
            "prompt": "图 3 中两个变量同时变化。",
            "options": [
                {
                    "key": "true",
                    "label": "正确",
                    "isCorrect": False,
                    "explanation": "两个变量是先后关系，不是同时变化。",
                },
                {
                    "key": "false",
                    "label": "错误",
                    "isCorrect": True,
                    "explanation": "图中两个变量确实不是同时变化。",
                },
            ],
            "noteTakeaway": "两个变量是先后关系。",
        },
        {
            "kind": "single_choice",
            "prompt": "图 3 展示的因果方向是？",
            "options": [
                {
                    "key": "A",
                    "label": "甲导致乙",
                    "isCorrect": True,
                    "explanation": "图中箭头从甲指向乙。",
                },
                {
                    "key": "B",
                    "label": "乙导致甲",
                    "isCorrect": False,
                    "explanation": "图中箭头方向相反。",
                },
            ],
            "noteTakeaway": "因果方向是甲到乙。",
        },
    ],
}


def _seed_practice_pack_thread(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[str, dict]:
    revision = "rev-1"
    with closing(database.get_connection(db_path)) as conn:
        conn.execute(
            """
            INSERT INTO documents
              (id, title, file_name, file_path, page_count, status,
               created_at, updated_at, current_content_revision_id)
            VALUES ('doc-1','实验报告','report.md','/tmp/report.md',1,'ready',
                    '2026-01-01T00:00:00+00:00','2026-01-01T00:00:00+00:00',?)
            """,
            (revision,),
        )
        conn.execute(
            """
            INSERT INTO learning_units
              (id, document_id, title, summary, key_points_json, difficulties_json,
               source_refs_json, content_revision_id, status, created_at, updated_at)
            VALUES ('unit-1','doc-1','图 3','摘要','[]','[]','[{"chunkId":"chunk-1"}]',?,'active',
                    '2026-01-01T00:00:00+00:00','2026-01-01T00:00:00+00:00')
            """,
            (revision,),
        )
        conn.execute(
            """
            INSERT INTO chunks
              (id, document_id, page_start, page_end, section, content,
               token_count, created_at)
            VALUES ('chunk-1','doc-1',1,1,'图 3','图 3 展示因果链',10,
                    '2026-01-01T00:00:00+00:00')
            """
        )
        conn.commit()
    created = study_thread_service.create_thread(
        db_path=db_path,
        problem_statement="讲清图 3 的因果链",
        idempotency_key="create-1",
        source={
            "documentId": "doc-1",
            "learningUnitId": "unit-1",
            "chunkId": "chunk-1",
            "contentRevisionId": revision,
        },
    )
    thread_id = created["bundle"]["thread"]["id"]

    def fake(snapshot, *, focus_hint=None, retry_feedback=None, conversation_id=None):
        return json.loads(json.dumps(_COACH_REVEAL_PACK))

    monkeypatch.setattr(study_thread_service, "_pack_model_generation", fake)
    generated = study_thread_service.generate_structured_practice_pack(
        thread_id, db_path=db_path
    )
    pack = generated["pack"]
    return thread_id, next(item for item in pack["items"] if item["kind"] == "true_false")


def test_coach_reveal_endpoint_is_enabled_by_default(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from app.api.study_threads import router

    monkeypatch.delenv("ZHIFAN_EVIDENCE_RECOVERY_V1", raising=False)
    path = tmp_path / "index" / "zhifan.sqlite3"
    monkeypatch.setattr(database, "get_default_database_path", lambda: path)
    database.init_database(path)
    thread_id, item = _seed_practice_pack_thread(path, monkeypatch)

    app = FastAPI()
    app.include_router(router, prefix="/api")
    api = TestClient(app)
    url = (
        f"/api/study-threads/{thread_id}/practice-pack/items/{item['itemId']}"
        "/coach-reveal"
    )

    first = api.post(url, json={"idempotencyKey": "coach-reveal-1"})
    assert first.status_code == 200, first.text
    body = first.json()
    assert body["status"] == "applied"
    assert body["tag"] == "coach_revealed_needs_review"
    assert body["tagLabel"] == "教练已讲 · 需回看"
    assert body["independentMastery"] is False
    assert body["observationId"]

    repeated = api.post(url, json={"idempotencyKey": "coach-reveal-1"})
    assert repeated.status_code == 200, repeated.text
    assert repeated.json()["status"] == "already_applied"
    assert repeated.json()["observationId"] == body["observationId"]

    with closing(database.get_readonly_connection(path)) as conn:
        rows = conn.execute(
            "SELECT method, hint_used, details_json FROM learning_observations "
            "WHERE method = 'practice_pack_coach_reveal'"
        ).fetchall()
        attempts = conn.execute("SELECT COUNT(*) FROM answer_attempts").fetchone()[0]
    assert len(rows) == 1
    assert rows[0]["hint_used"] == 1
    details = json.loads(rows[0]["details_json"])
    assert details["tag"] == "coach_revealed_needs_review"
    assert details["independentMastery"] is False
    assert details["answerExposure"] == "exposed"
    assert attempts == 0


def _practice_pack_read_snapshot(db_path: Path, thread_id: str) -> dict[str, object]:
    with closing(database.get_readonly_connection(db_path)) as conn:
        thread = conn.execute(
            "SELECT revision, checkpoint_summary, next_action "
            "FROM study_threads WHERE id = ?",
            (thread_id,),
        ).fetchone()
        counts = {
            table: conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            for table in (
                "learning_observations",
                "study_thread_receipts",
                "answer_attempts",
                "study_thread_checkpoints",
            )
        }
        hinted = conn.execute(
            "SELECT COALESCE(SUM(hint_used), 0) FROM learning_observations"
        ).fetchone()[0]
    return {
        "revision": int(thread["revision"]),
        "summary": thread["checkpoint_summary"],
        "nextAction": thread["next_action"],
        "counts": counts,
        "hinted": int(hinted),
    }


def _practice_pack_api(path: Path, monkeypatch: pytest.MonkeyPatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from app.api.study_threads import router

    monkeypatch.setattr(database, "get_default_database_path", lambda: path)
    app = FastAPI()
    app.include_router(router, prefix="/api")
    return TestClient(app)


def test_practice_pack_read_reports_no_exposure_for_untouched_items(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "index" / "zhifan.sqlite3"
    monkeypatch.setattr(database, "get_default_database_path", lambda: path)
    database.init_database(path)
    thread_id, _item = _seed_practice_pack_thread(path, monkeypatch)
    api = _practice_pack_api(path, monkeypatch)

    response = api.get(f"/api/study-threads/{thread_id}/practice-pack")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "ready"
    items = body["pack"]["items"]
    assert len(items) == 2
    for item in items:
        assert item["needsReview"] is False
        assert item["coachRevealed"] is False
        assert item["lastRevealedAt"] is None


def test_practice_pack_read_derives_coach_reveal_state_without_writing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("ZHIFAN_EVIDENCE_RECOVERY_V1", raising=False)
    path = tmp_path / "index" / "zhifan.sqlite3"
    monkeypatch.setattr(database, "get_default_database_path", lambda: path)
    database.init_database(path)
    thread_id, item = _seed_practice_pack_thread(path, monkeypatch)
    api = _practice_pack_api(path, monkeypatch)
    pack_url = f"/api/study-threads/{thread_id}/practice-pack"
    reveal_url = (
        f"/api/study-threads/{thread_id}/practice-pack/items/{item['itemId']}"
        "/coach-reveal"
    )

    revealed = api.post(reveal_url, json={"idempotencyKey": "coach-reveal-1"})
    assert revealed.status_code == 200, revealed.text

    with closing(database.get_readonly_connection(path)) as conn:
        row = conn.execute(
            "SELECT activity_id, resource_kind, resource_id, occurred_at "
            "FROM learning_observations WHERE method = 'practice_pack_coach_reveal'"
        ).fetchone()
    revealed_at = row["occurred_at"]
    older_details = {
        "itemId": item["itemId"],
        "questionId": item["questionId"],
        "kind": item["kind"],
        "prompt": "旧记录",
        "tag": "coach_revealed_needs_review",
        "assistance": "assisted",
        "answerExposure": "exposed",
        "independentMastery": False,
    }
    with closing(database.get_connection(path)) as conn:
        conn.execute(
            """
            INSERT INTO learning_observations
              (id, activity_id, resource_kind, resource_id, source_type, method,
               hint_used, occurred_at, observed_revision, body, details_json,
               dedupe_key, request_fingerprint, supersedes_id, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "obs-older-exposure",
                row["activity_id"],
                row["resource_kind"],
                row["resource_id"],
                "app_observed",
                "practice_pack_coach_reveal",
                1,
                "2020-01-01T00:00:00+00:00",
                None,
                "旧记录",
                json.dumps(older_details, ensure_ascii=False),
                "pack:older-exposure",
                "0" * 64,
                None,
                "2020-01-01T00:00:00+00:00",
            ),
        )
        conn.commit()

    before = _practice_pack_read_snapshot(path, thread_id)
    response = api.get(pack_url)
    second = api.get(pack_url)
    after = _practice_pack_read_snapshot(path, thread_id)

    assert response.status_code == 200, response.text
    assert second.status_code == 200, second.text
    assert after == before
    items = {entry["itemId"]: entry for entry in response.json()["pack"]["items"]}
    assert items[item["itemId"]]["needsReview"] is True
    assert items[item["itemId"]]["coachRevealed"] is True
    assert items[item["itemId"]]["lastRevealedAt"] == revealed_at
    others = [entry for key, entry in items.items() if key != item["itemId"]]
    assert others
    for entry in others:
        assert entry["needsReview"] is False
        assert entry["coachRevealed"] is False
        assert entry["lastRevealedAt"] is None
