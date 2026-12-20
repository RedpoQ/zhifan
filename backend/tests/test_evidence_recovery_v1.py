from __future__ import annotations

import json
from contextlib import closing
from pathlib import Path

import pytest
from fastapi import HTTPException

from app.api.agent_context_request import central_workbench
from app.services import (
    interactive_explainer_service as explainer,
    model_access,
    note_service,
    study_thread_service,
)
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
    db_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    raw_pack: dict | None = None,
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
        return json.loads(json.dumps(raw_pack or _COACH_REVEAL_PACK))

    monkeypatch.setattr(study_thread_service, "_pack_model_generation", fake)
    generated = study_thread_service.generate_structured_practice_pack(
        thread_id, db_path=db_path
    )
    pack = generated["pack"]
    return thread_id, next(
        (item for item in pack["items"] if item["kind"] == "true_false"),
        pack["items"][0],
    )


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


_SHORT_ANSWER_PACK = {
    "hint": "先回想图 3 的因果链。",
    "items": [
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
        {
            "kind": "short_answer",
            "prompt": "用自己的话说明图 3 的因果链。",
            "answer": "甲先发生，乙是结果。",
            "noteTakeaway": "因果链的顺序来自原文的先后关系。",
        },
    ],
}


def _existing_observation_counts(path: Path) -> dict[str, int]:
    with closing(database.get_readonly_connection(path)) as conn:
        return {
            table: conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            for table in (
                "learning_observations",
                "weakness_items",
                "fsrs_cards",
                "fsrs_review_history",
                "answer_attempts",
            )
        }


def test_correct_pack_submission_without_hint_records_one_observation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "index" / "zhifan.sqlite3"
    monkeypatch.setattr(database, "get_default_database_path", lambda: path)
    database.init_database(path)
    thread_id, item = _seed_practice_pack_thread(path, monkeypatch)
    api = _practice_pack_api(path, monkeypatch)
    url = (
        f"/api/study-threads/{thread_id}/practice-pack/items/{item['itemId']}/submit"
    )

    first = api.post(
        url, json={"idempotencyKey": "submit-correct", "selectedKey": "false"}
    )
    assert first.status_code == 200, first.text
    body = first.json()
    assert body["result"] == "correct"
    assert body["observationId"]
    assert body["weaknessItemId"] is None
    assert body["review"] is None

    with closing(database.get_readonly_connection(path)) as conn:
        row = conn.execute(
            "SELECT method, hint_used, body, resource_kind, resource_id, details_json"
            " FROM learning_observations WHERE id = ?",
            (body["observationId"],),
        ).fetchone()
    assert row is not None
    assert row["method"] == "practice_pack_submission"
    assert row["hint_used"] == 0
    assert row["body"] == "错误"
    assert row["resource_kind"] == "practice"
    assert row["resource_id"] == item["questionId"]
    details = json.loads(row["details_json"])
    assert details["itemId"] == item["itemId"]
    assert details["questionId"] == item["questionId"]
    assert details["kind"] == item["kind"]
    assert details["result"] == "correct"
    assert details["judged"] is True
    assert details["independentMastery"] is True
    counts = _existing_observation_counts(path)
    assert counts == {
        "learning_observations": 1,
        "weakness_items": 0,
        "fsrs_cards": 0,
        "fsrs_review_history": 0,
        "answer_attempts": 1,
    }

    replay = api.post(
        url, json={"idempotencyKey": "submit-correct", "selectedKey": "false"}
    )
    assert replay.status_code == 200, replay.text
    assert replay.json()["status"] == "already_applied"
    assert replay.json()["observationId"] == body["observationId"]
    assert _existing_observation_counts(path) == counts


def test_short_answer_pack_submission_records_unjudged_observation_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "index" / "zhifan.sqlite3"
    monkeypatch.setattr(database, "get_default_database_path", lambda: path)
    database.init_database(path)
    thread_id, _item = _seed_practice_pack_thread(
        path, monkeypatch, raw_pack=_SHORT_ANSWER_PACK
    )
    api = _practice_pack_api(path, monkeypatch)
    pack = api.get(f"/api/study-threads/{thread_id}/practice-pack").json()["pack"]
    short = next(item for item in pack["items"] if item["kind"] == "short_answer")
    url = (
        f"/api/study-threads/{thread_id}/practice-pack/items/{short['itemId']}/submit"
    )

    response = api.post(
        url,
        json={
            "idempotencyKey": "submit-short",
            "text": "因为甲先发生，乙是结果。",
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["result"] == "unknown"
    assert body["judged"] is False
    assert body["observationId"]
    assert body["weaknessItemId"] is None
    assert body["review"] is None

    with closing(database.get_readonly_connection(path)) as conn:
        row = conn.execute(
            "SELECT method, hint_used, body, details_json"
            " FROM learning_observations WHERE id = ?",
            (body["observationId"],),
        ).fetchone()
    assert row is not None
    assert row["method"] == "practice_pack_submission"
    assert row["hint_used"] == 0
    assert row["body"] == "因为甲先发生，乙是结果。"
    details = json.loads(row["details_json"])
    assert details["kind"] == "short_answer"
    assert details["result"] == "unknown"
    assert details["judged"] is False
    assert details["independentMastery"] is False
    counts = _existing_observation_counts(path)
    assert counts == {
        "learning_observations": 1,
        "weakness_items": 0,
        "fsrs_cards": 0,
        "fsrs_review_history": 0,
        "answer_attempts": 1,
    }


_EXPLAINER_REPLY = json.dumps(
    {
        "title": "图 3 因果链",
        "summaryMarkdown": "## 图 3 因果链\n\n甲先发生，乙是结果。",
        "complexity": "static_card",
        "steps": [{"label": "顺序", "text": "甲先于乙。", "page": None}],
    },
    ensure_ascii=False,
)


class _ScriptedExplainerModel:
    def answer_with_context(self, *, question, context, **kwargs):
        return _EXPLAINER_REPLY


def _seed_explainer_pack_thread(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[str, dict]:
    thread = study_thread_service.create_thread(
        db_path=db_path,
        problem_statement="讲清图 3 的因果链",
        idempotency_key="explainer-thread",
    )["bundle"]["thread"]
    monkeypatch.setattr(
        model_access,
        "require_client",
        lambda **_kwargs: (_ScriptedExplainerModel(), "fake"),
    )
    explainer.get_or_generate_unit_explanation(
        study_thread_id=thread["id"], db_path=db_path
    )
    monkeypatch.setattr(
        study_thread_service,
        "_pack_model_generation",
        lambda snapshot, *, focus_hint=None, retry_feedback=None, conversation_id=None: json.loads(
            json.dumps(_COACH_REVEAL_PACK)
        ),
    )
    generated = study_thread_service.generate_structured_practice_pack(
        thread["id"], db_path=db_path
    )
    return thread["id"], generated["pack"]


def test_source_free_pack_submission_records_observation_without_fsrs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "index" / "zhifan.sqlite3"
    monkeypatch.setattr(database, "get_default_database_path", lambda: path)
    database.init_database(path)
    thread_id, pack = _seed_explainer_pack_thread(path, monkeypatch)
    api = _practice_pack_api(path, monkeypatch)
    expected = {
        "learning_observations": 1,
        "weakness_items": 0,
        "fsrs_cards": 0,
        "fsrs_review_history": 0,
        "answer_attempts": 1,
    }
    for index, (item, selected_key) in enumerate(
        [(pack["items"][0], "false"), (pack["items"][1], "B")]
    ):
        response = api.post(
            f"/api/study-threads/{thread_id}/practice-pack/items/{item['itemId']}/submit",
            json={
                "idempotencyKey": f"source-free-{index}",
                "selectedKey": selected_key,
            },
        )
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["unitId"] is None
        assert body["objectiveVersionId"] is None
        assert body["observationId"]
        assert body["cardId"] is None
        if index == 1:
            assert body["review"]["scheduled"] is False
        with closing(database.get_readonly_connection(path)) as conn:
            row = conn.execute(
                "SELECT details_json FROM learning_observations WHERE id = ?",
                (body["observationId"],),
            ).fetchone()
        assert row is not None
        details = json.loads(row["details_json"])
        assert details["independentMastery"] is False
        expected["learning_observations"] = index + 1
        expected["answer_attempts"] = index + 1
        expected["weakness_items"] = 0 if index == 0 else 1
        counts = _existing_observation_counts(path)
        assert counts["fsrs_cards"] == 0
        assert counts["fsrs_review_history"] == 0
        assert counts["learning_observations"] == expected["learning_observations"]
    with closing(database.get_readonly_connection(path)) as conn:
        rows = conn.execute(
            "SELECT learning_unit_id, objective_version_id FROM questions"
        ).fetchall()
    assert rows
    assert all(row["learning_unit_id"] is None for row in rows)
    assert all(row["objective_version_id"] is None for row in rows)


def test_pack_hint_exposure_is_persisted_and_idempotent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "index" / "zhifan.sqlite3"
    monkeypatch.setattr(database, "get_default_database_path", lambda: path)
    database.init_database(path)
    thread_id, _item = _seed_practice_pack_thread(path, monkeypatch)
    api = _practice_pack_api(path, monkeypatch)
    pack_id = api.get(f"/api/study-threads/{thread_id}/practice-pack").json()["pack"][
        "packId"
    ]
    url = f"/api/study-threads/{thread_id}/practice-pack/hint-exposure"

    first = api.post(url, json={"idempotencyKey": "hint-exposure-1"})
    assert first.status_code == 200, first.text
    body = first.json()
    assert body["status"] == "applied"
    assert body["threadId"] == thread_id
    assert body["packId"] == pack_id
    assert body["observationId"]
    assert body["tag"] == "hint_exposed"
    assert body["independentMastery"] is False

    repeated = api.post(url, json={"idempotencyKey": "hint-exposure-1"})
    assert repeated.status_code == 200, repeated.text
    assert repeated.json()["status"] == "already_applied"
    assert repeated.json()["observationId"] == body["observationId"]

    with closing(database.get_readonly_connection(path)) as conn:
        rows = conn.execute(
            "SELECT method, hint_used, resource_kind, resource_id, details_json"
            " FROM learning_observations WHERE method = 'practice_pack_hint_exposure'"
        ).fetchall()
    assert len(rows) == 1
    row = rows[0]
    assert row["hint_used"] == 1
    assert row["resource_kind"] == "practice"
    assert row["resource_id"] == pack_id
    details = json.loads(row["details_json"])
    assert details["packId"] == pack_id
    assert details["tag"] == "hint_exposed"
    assert details["independentMastery"] is False
    counts = _existing_observation_counts(path)
    assert counts["answer_attempts"] == 0
    assert counts["fsrs_cards"] == 0
    assert counts["weakness_items"] == 0


def test_submit_after_persisted_hint_exposure_is_detected_as_hint_used(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "index" / "zhifan.sqlite3"
    monkeypatch.setattr(database, "get_default_database_path", lambda: path)
    database.init_database(path)
    thread_id, item = _seed_practice_pack_thread(path, monkeypatch)
    api = _practice_pack_api(path, monkeypatch)
    pack_url = f"/api/study-threads/{thread_id}/practice-pack"
    pack_id = api.get(pack_url).json()["pack"]["packId"]
    exposed = api.post(
        f"{pack_url}/hint-exposure",
        json={"idempotencyKey": f"hint-{thread_id}-{pack_id}"},
    )
    assert exposed.status_code == 200, exposed.text
    assert api.get(pack_url).status_code == 200

    submitted = api.post(
        f"{pack_url}/items/{item['itemId']}/submit",
        json={
            "idempotencyKey": "submit-after-hint",
            "selectedKey": "false",
            "hintUsed": False,
        },
    )
    assert submitted.status_code == 200, submitted.text
    body = submitted.json()
    assert body["result"] == "correct"
    assert body["hintUsed"] is True
    assert body["hintState"]["state"] == "shown"
    assert body["hintState"]["scope"]["kind"] == "practice_pack_group"
    assert body["observationId"]
    assert body["observationId"] != exposed.json()["observationId"]
    with closing(database.get_readonly_connection(path)) as conn:
        submission_row = conn.execute(
            "SELECT method, hint_used FROM learning_observations WHERE id = ?",
            (body["observationId"],),
        ).fetchone()
        exposure_rows = conn.execute(
            "SELECT COUNT(*) FROM learning_observations"
            " WHERE method = 'practice_pack_hint_exposure'"
        ).fetchone()[0]
    assert submission_row is not None
    assert submission_row["method"] == "practice_pack_submission"
    assert submission_row["hint_used"] == 1
    assert exposure_rows == 1


def test_hint_exposure_stays_scoped_to_its_pack_version(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "index" / "zhifan.sqlite3"
    monkeypatch.setattr(database, "get_default_database_path", lambda: path)
    database.init_database(path)
    thread_id, _item = _seed_practice_pack_thread(path, monkeypatch)
    api = _practice_pack_api(path, monkeypatch)
    pack_url = f"/api/study-threads/{thread_id}/practice-pack"
    old_pack = api.get(pack_url).json()["pack"]
    exposed = api.post(
        f"{pack_url}/hint-exposure",
        json={"idempotencyKey": "hint-old-pack"},
    )
    assert exposed.status_code == 200, exposed.text

    regenerated = api.post(
        pack_url, json={"regenerate": True, "idempotencyKey": "regen-pack-b"}
    )
    assert regenerated.status_code == 200, regenerated.text
    new_pack = regenerated.json()["pack"]
    assert new_pack["packId"] != old_pack["packId"]
    new_item = next(item for item in new_pack["items"] if item["kind"] == "true_false")
    submitted = api.post(
        f"{pack_url}/items/{new_item['itemId']}/submit",
        json={
            "idempotencyKey": "submit-new-pack",
            "selectedKey": "false",
            "hintUsed": False,
        },
    )
    assert submitted.status_code == 200, submitted.text
    body = submitted.json()
    assert body["hintUsed"] is False
    assert body["hintState"]["state"] == "not_recorded"


def test_non_mastery_actions_still_write_no_learning_observation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "index" / "zhifan.sqlite3"
    monkeypatch.setattr(database, "get_default_database_path", lambda: path)
    database.init_database(path)
    thread_id, _item = _seed_practice_pack_thread(path, monkeypatch)
    api = _practice_pack_api(path, monkeypatch)
    bundle = study_thread_service.get_thread_bundle(thread_id, db_path=path)
    thread = bundle["thread"]

    assert api.get(f"/api/study-threads/{thread_id}/practice-pack").status_code == 200
    assert api.get(f"/api/study-threads/{thread_id}/practice-questions").status_code == 200
    challenge = study_thread_service.start_challenge(
        thread_id,
        db_path=path,
        idempotency_key="ordinary-qa-challenge",
        expected_thread_revision=int(thread["revision"]),
        mode="manual",
        prompt_body="用自己的话解释图 3。",
    )["challenge"]
    submitted = study_thread_service.submit_challenge(
        thread_id,
        challenge["promptId"],
        db_path=path,
        idempotency_key="ordinary-qa-answer",
        answer_text="两个变量有先后关系。",
    )
    assert submitted["submission"]["formalJudgement"]["source"] == "not_judged"
    note = note_service.get_note(thread["noteId"], db_path=path)
    note_service.update_note(
        thread["noteId"],
        expected_revision=note["revision"],
        body_markdown="【笔记】普通编辑不是掌握证据。",
        idempotency_key="ordinary-note-edit",
        db_path=path,
    )
    counts = _existing_observation_counts(path)
    assert counts["learning_observations"] == 0
    assert counts["answer_attempts"] == 0
    assert counts["fsrs_cards"] == 0
    assert counts["weakness_items"] == 0


_RETEST_VARIANT_PROMPT = "换成温度升高场景后，反应速率一定同步增快。"


def _variant_raw(*, prompt: str = _RETEST_VARIANT_PROMPT, kind: str = "true_false") -> dict:
    if kind == "short_answer":
        return {
            "hint": "",
            "items": [
                {
                    "kind": "short_answer",
                    "prompt": "用一句话说明温度与反应速率的关系。",
                    "answer": "温度升高通常加快反应。",
                }
            ],
        }
    return {
        "hint": "",
        "items": [
            {
                "kind": "true_false",
                "prompt": prompt,
                "options": [
                    {
                        "key": "true",
                        "label": "正确",
                        "isCorrect": True,
                        "explanation": "温度升高提高反应速率。",
                    },
                    {
                        "key": "false",
                        "label": "错误",
                        "isCorrect": False,
                        "explanation": "并非所有反应都同步增快。",
                    },
                ],
                "noteTakeaway": "温度升高通常加快反应。",
            }
        ],
    }


def _install_retest_generator(monkeypatch: pytest.MonkeyPatch, fake) -> None:
    from app.services import study_thread_pack_retest_variant as retest_variant

    monkeypatch.setattr(retest_variant, "generate_retest_variant_from_model", fake)


def _retest_url(thread_id: str, item_id: str) -> str:
    return (
        f"/api/study-threads/{thread_id}/practice-pack/items/{item_id}"
        "/retest-variant"
    )


def _reveal_item(api, thread_id: str, item_id: str, key: str = "coach-reveal-retest") -> None:
    revealed = api.post(
        f"/api/study-threads/{thread_id}/practice-pack/items/{item_id}/coach-reveal",
        json={"idempotencyKey": key},
    )
    assert revealed.status_code == 200, revealed.text


def _retest_counts(path: Path) -> dict[str, int]:
    with closing(database.get_readonly_connection(path)) as conn:
        return {
            table: conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            for table in (
                "questions",
                "study_thread_receipts",
                "learning_observations",
                "answer_attempts",
            )
        }


def test_retest_variant_generates_new_stem_and_persists_association(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "index" / "zhifan.sqlite3"
    monkeypatch.setattr(database, "get_default_database_path", lambda: path)
    database.init_database(path)
    thread_id, item = _seed_practice_pack_thread(path, monkeypatch)
    api = _practice_pack_api(path, monkeypatch)
    _reveal_item(api, thread_id, item["itemId"])
    pack_url = f"/api/study-threads/{thread_id}/practice-pack"
    pack_before = api.get(pack_url).json()["pack"]

    calls: list[dict] = []

    def fake(snapshot, *, focus_hint=None, retry_feedback=None, conversation_id=None):
        calls.append({"retry_feedback": retry_feedback, "snapshot": snapshot})
        return _variant_raw()

    _install_retest_generator(monkeypatch, fake)
    response = api.post(_retest_url(thread_id, item["itemId"]), json={"idempotencyKey": "retest-1"})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "applied"
    assert body["threadId"] == thread_id
    assert body["sourceItemId"] == item["itemId"]
    assert body["sourceQuestionId"] == item["questionId"]
    assert body["sourcePackId"] == pack_before["packId"]
    assert body["variantId"].startswith("retest-variant-")
    assert body["idempotencyKey"] == "retest-1"
    assert body["generatedAt"]
    variant = body["variant"]
    assert set(variant) == {"itemId", "questionId", "kind", "prompt", "options"}
    assert variant["prompt"] == _RETEST_VARIANT_PROMPT
    assert variant["prompt"] != item["prompt"]
    assert variant["itemId"] == body["itemId"]
    assert variant["questionId"] == body["questionId"]
    assert variant["kind"] == "true_false"
    assert [opt["key"] for opt in variant["options"]] == ["true", "false"]
    for option in variant["options"]:
        assert set(option) == {"key", "label"}
    assert "noteTakeaway" not in response.text
    assert len(calls) == 1

    with closing(database.get_readonly_connection(path)) as conn:
        question = conn.execute(
            "SELECT stem, instrument_snapshot_json FROM questions WHERE id = ?",
            (body["questionId"],),
        ).fetchone()
        assert question is not None
        assert question["stem"] == variant["prompt"]
        snapshot = json.loads(question["instrument_snapshot_json"])
        assert snapshot["generation"]["path"] == "practice_pack_retest_variant"
        receipt = conn.execute(
            "SELECT command, result_json FROM study_thread_receipts WHERE idempotency_key = ?",
            ("retest-1",),
        ).fetchone()
        assert receipt is not None
        assert receipt["command"] == "generate_practice_pack_retest_variant"
        stored = json.loads(receipt["result_json"])
        assert stored["sourceItemId"] == item["itemId"]
        assert stored["sourcePackId"] == pack_before["packId"]
        assert stored["sourceQuestionId"] == item["questionId"]
        assert stored["variantId"] == body["variantId"]
        assert stored["questionId"] == body["questionId"]
        assert stored["generatedAt"] == body["generatedAt"]
        assert stored["idempotencyKey"] == "retest-1"

    after = api.get(pack_url).json()
    assert after["pack"]["items"] == pack_before["items"]


def test_retest_variant_replays_same_key_without_second_model_call_or_save(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "index" / "zhifan.sqlite3"
    monkeypatch.setattr(database, "get_default_database_path", lambda: path)
    database.init_database(path)
    thread_id, item = _seed_practice_pack_thread(path, monkeypatch)
    api = _practice_pack_api(path, monkeypatch)
    _reveal_item(api, thread_id, item["itemId"])
    calls: list[dict] = []

    def fake(snapshot, *, focus_hint=None, retry_feedback=None, conversation_id=None):
        calls.append({"snapshot": snapshot})
        return _variant_raw()

    _install_retest_generator(monkeypatch, fake)
    url = _retest_url(thread_id, item["itemId"])
    first = api.post(url, json={"idempotencyKey": "retest-replay"})
    assert first.status_code == 200, first.text
    counts_after_first = _retest_counts(path)

    repeated = api.post(url, json={"idempotencyKey": "retest-replay"})
    assert repeated.status_code == 200, repeated.text
    assert repeated.json()["status"] == "already_applied"
    assert repeated.json()["variantId"] == first.json()["variantId"]
    assert repeated.json()["questionId"] == first.json()["questionId"]
    assert repeated.json()["variant"] == first.json()["variant"]
    assert len(calls) == 1
    assert _retest_counts(path) == counts_after_first

    other_item = next(
        entry
        for entry in api.get(f"/api/study-threads/{thread_id}/practice-pack").json()["pack"]["items"]
        if entry["itemId"] != item["itemId"]
    )
    conflict = api.post(
        _retest_url(thread_id, other_item["itemId"]),
        json={"idempotencyKey": "retest-replay"},
    )
    assert conflict.status_code == 409, conflict.text
    assert conflict.json()["detail"]["code"] == "IDEMPOTENCY_CONFLICT"
    assert len(calls) == 1


def test_retest_variant_without_model_fails_clearly_and_writes_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "index" / "zhifan.sqlite3"
    monkeypatch.setattr(database, "get_default_database_path", lambda: path)
    database.init_database(path)
    thread_id, item = _seed_practice_pack_thread(path, monkeypatch)
    api = _practice_pack_api(path, monkeypatch)
    _reveal_item(api, thread_id, item["itemId"])
    before = _retest_counts(path)
    calls: list[int] = []

    def unavailable(*args, **kwargs):
        calls.append(1)
        raise model_access.ModelUnavailable("no_credential", "还没有可用的模型。")

    from app.services import study_thread_coaching

    monkeypatch.setattr(study_thread_coaching, "generate_retest_variant", unavailable)
    response = api.post(_retest_url(thread_id, item["itemId"]), json={"idempotencyKey": "retest-no-model"})
    assert response.status_code == 503, response.text
    detail = response.json()["detail"]
    assert detail["code"] == "MODEL_NOT_CONFIGURED"
    assert "模型" in detail["message"]
    assert "variant" not in response.json()
    assert len(calls) == 1
    assert _retest_counts(path) == before
    pack = api.get(f"/api/study-threads/{thread_id}/practice-pack").json()["pack"]
    assert pack["items"][0]["prompt"] == item["prompt"] or any(
        entry["prompt"] == item["prompt"] for entry in pack["items"]
    )
    assert all(entry.get("variantId") is None for entry in pack["items"])


def test_retest_variant_rejects_item_without_needs_review_and_skips_model(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "index" / "zhifan.sqlite3"
    monkeypatch.setattr(database, "get_default_database_path", lambda: path)
    database.init_database(path)
    thread_id, item = _seed_practice_pack_thread(path, monkeypatch)
    api = _practice_pack_api(path, monkeypatch)
    before = _retest_counts(path)
    calls: list[int] = []

    def fake(*args, **kwargs):
        calls.append(1)
        return _variant_raw()

    _install_retest_generator(monkeypatch, fake)
    response = api.post(_retest_url(thread_id, item["itemId"]), json={"idempotencyKey": "retest-not-review"})
    assert response.status_code == 409, response.text
    assert response.json()["detail"]["code"] == "PRACTICE_PACK_ITEM_NOT_NEEDS_REVIEW"
    assert calls == []
    assert _retest_counts(path) == before

    missing = api.post(
        _retest_url(thread_id, "not-an-item"),
        json={"idempotencyKey": "retest-missing-item"},
    )
    assert missing.status_code == 404, missing.text
    assert calls == []


@pytest.mark.parametrize(
    "candidate",
    [
        _variant_raw(prompt="图 3 中两个变量同时变化。"),
        _variant_raw(prompt="请选择符合图 3 的说法：因果方向是甲到乙。"),
        _variant_raw(kind="short_answer"),
    ],
)
def test_retest_variant_rejects_invalid_candidate_after_one_retry_and_writes_nothing(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    candidate: dict,
) -> None:
    path = tmp_path / "index" / "zhifan.sqlite3"
    monkeypatch.setattr(database, "get_default_database_path", lambda: path)
    database.init_database(path)
    thread_id, item = _seed_practice_pack_thread(path, monkeypatch)
    api = _practice_pack_api(path, monkeypatch)
    _reveal_item(api, thread_id, item["itemId"])
    before = _retest_counts(path)
    calls: list[dict] = []

    def fake(snapshot, *, focus_hint=None, retry_feedback=None, conversation_id=None):
        calls.append({"retry_feedback": retry_feedback})
        return json.loads(json.dumps(candidate))

    _install_retest_generator(monkeypatch, fake)
    response = api.post(_retest_url(thread_id, item["itemId"]), json={"idempotencyKey": "retest-bad"})
    assert response.status_code == 503, response.text
    assert response.json()["detail"]["code"] == "MODEL_GENERATION_FAILED"
    assert response.json()["detail"]["message"]
    assert len(calls) == 2
    assert calls[0]["retry_feedback"] is None
    assert calls[1]["retry_feedback"]
    assert _retest_counts(path) == before


def test_retest_variant_retries_once_with_feedback_then_accepts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "index" / "zhifan.sqlite3"
    monkeypatch.setattr(database, "get_default_database_path", lambda: path)
    database.init_database(path)
    thread_id, item = _seed_practice_pack_thread(path, monkeypatch)
    api = _practice_pack_api(path, monkeypatch)
    _reveal_item(api, thread_id, item["itemId"])
    calls: list[dict] = []

    def fake(snapshot, *, focus_hint=None, retry_feedback=None, conversation_id=None):
        calls.append({"retry_feedback": retry_feedback})
        if len(calls) == 1:
            return _variant_raw(prompt=item["prompt"])
        return _variant_raw()

    _install_retest_generator(monkeypatch, fake)
    response = api.post(_retest_url(thread_id, item["itemId"]), json={"idempotencyKey": "retest-retry"})
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "applied"
    assert response.json()["variant"]["prompt"] == _RETEST_VARIANT_PROMPT
    assert len(calls) == 2
    assert calls[0]["retry_feedback"] is None
    assert calls[1]["retry_feedback"]


def test_central_workbench_hides_retest_variant_stem_at_zero_attempts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("ZHIFAN_EVIDENCE_RECOVERY_V1", raising=False)
    ctx = _valid_practice_context()
    ctx["centralWorkbench"]["practiceItem"] = {
        "itemId": "retest-variant-1-item-1",
        "kind": "single_choice",
        "prompt": "换成不同场景后的同概念复测题题干。",
        "visibleOptions": [
            {"key": "A", "label": "甲因导致乙果"},
            {"key": "B", "label": "乙因导致甲果"},
        ],
        "attemptCount": 0,
        "hintViewed": False,
        "revealRequested": False,
    }
    parsed = central_workbench(ctx, expected_thread_id="thread-1")
    assert parsed is not None
    assert parsed["practiceItem"]["itemId"] == "retest-variant-1-item-1"
    assert parsed["practiceItem"]["prompt"] is None
    assert parsed["practiceItem"]["visibleOptions"] == []
    assert parsed["practiceItem"]["attemptCount"] == 0
    assert parsed["practiceItem"]["revealRequested"] is False
    rendered = render_central_workbench_section(parsed)
    assert "换成不同场景后的同概念复测题题干" not in rendered
    assert "甲因导致乙果" not in rendered
    assert "防剧透保护隐藏" in rendered


def _variant_submit_url(thread_id: str, item_id: str, variant_id: str) -> str:
    return (
        f"/api/study-threads/{thread_id}/practice-pack/items/{item_id}"
        f"/retest-variant/{variant_id}/submit"
    )


def _generate_variant(api, thread_id: str, item_id: str, key: str = "retest-for-submit") -> dict:
    with pytest.MonkeyPatch.context() as monkey:
        _install_retest_generator(
            monkey,
            lambda snapshot, *, focus_hint=None, retry_feedback=None, conversation_id=None: _variant_raw(),
        )
        response = api.post(_retest_url(thread_id, item_id), json={"idempotencyKey": key})
    assert response.status_code == 200, response.text
    return response.json()


def _review_state_counts(path: Path) -> dict[str, int]:
    with closing(database.get_readonly_connection(path)) as conn:
        return {
            table: conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            for table in (
                "learning_observations",
                "answer_attempts",
                "study_thread_receipts",
                "weakness_items",
                "fsrs_cards",
                "fsrs_review_history",
            )
        }


def test_retest_variant_first_unaided_correct_clears_needs_review(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "index" / "zhifan.sqlite3"
    monkeypatch.setattr(database, "get_default_database_path", lambda: path)
    database.init_database(path)
    thread_id, item = _seed_practice_pack_thread(path, monkeypatch)
    api = _practice_pack_api(path, monkeypatch)
    _reveal_item(api, thread_id, item["itemId"], "reveal-clear")
    variant = _generate_variant(api, thread_id, item["itemId"])
    url = _variant_submit_url(thread_id, item["itemId"], variant["variantId"])

    response = api.post(
        url,
        json={"idempotencyKey": "variant-clear-1", "selectedKey": "true", "hintUsed": False},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "applied"
    assert body["result"] == "correct"
    assert body["firstAttempt"] is True
    assert body["unaided"] is True
    assert body["reviewState"] == "cleared_independently"
    assert body["needsReview"] is False
    assert body["coachRevealed"] is False
    assert body["sourceItemId"] == item["itemId"]
    assert body["variantId"] == variant["variantId"]
    assert body["observationId"]
    assert body["attemptId"]

    with closing(database.get_readonly_connection(path)) as conn:
        row = conn.execute(
            "SELECT method, hint_used, details_json FROM learning_observations WHERE id = ?",
            (body["observationId"],),
        ).fetchone()
    assert row is not None
    assert row["method"] == "practice_pack_retest_variant_submit"
    assert row["hint_used"] == 0
    details = json.loads(row["details_json"])
    assert details["reviewState"] == "cleared_independently"
    assert details["firstAttempt"] is True
    assert details["unaided"] is True
    assert details["itemId"] == item["itemId"]
    assert details["variantId"] == variant["variantId"]

    pack_url = f"/api/study-threads/{thread_id}/practice-pack"
    before_read = _practice_pack_read_snapshot(path, thread_id)
    pack_body = api.get(pack_url).json()
    after_read = _practice_pack_read_snapshot(path, thread_id)
    assert after_read == before_read
    entry = next(
        entry for entry in pack_body["pack"]["items"] if entry["itemId"] == item["itemId"]
    )
    assert entry["needsReview"] is False
    assert entry["coachRevealed"] is False

    counts = _review_state_counts(path)
    replay = api.post(
        url,
        json={"idempotencyKey": "variant-clear-1", "selectedKey": "true", "hintUsed": False},
    )
    assert replay.status_code == 200, replay.text
    assert replay.json()["status"] == "already_applied"
    assert replay.json()["observationId"] == body["observationId"]
    assert replay.json()["attemptId"] == body["attemptId"]
    assert _review_state_counts(path) == counts

    conflict = api.post(
        url,
        json={"idempotencyKey": "variant-clear-1", "selectedKey": "false", "hintUsed": False},
    )
    assert conflict.status_code == 409, conflict.text
    assert conflict.json()["detail"]["code"] == "IDEMPOTENCY_CONFLICT"

    stale = api.post(
        url,
        json={"idempotencyKey": "variant-clear-after-clear", "selectedKey": "true"},
    )
    assert stale.status_code == 409, stale.text
    assert stale.json()["detail"]["code"] == "PRACTICE_PACK_ITEM_NOT_NEEDS_REVIEW"
    assert _review_state_counts(path) == counts


def test_retest_variant_wrong_then_correct_refreshes_exposure_without_clearing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.services import (
        study_thread_pack_coach_reveal,
        study_thread_pack_review_state as review_state,
    )

    path = tmp_path / "index" / "zhifan.sqlite3"
    monkeypatch.setattr(database, "get_default_database_path", lambda: path)
    database.init_database(path)
    thread_id, item = _seed_practice_pack_thread(path, monkeypatch)
    api = _practice_pack_api(path, monkeypatch)
    with pytest.MonkeyPatch.context() as clock:
        clock.setattr(
            study_thread_pack_coach_reveal,
            "now_iso",
            lambda: "2026-01-01T00:00:00+00:00",
        )
        _reveal_item(api, thread_id, item["itemId"], "reveal-old")
    variant = _generate_variant(api, thread_id, item["itemId"])
    url = _variant_submit_url(thread_id, item["itemId"], variant["variantId"])
    times = iter(
        ["2026-01-02T00:00:00+00:00", "2026-01-03T00:00:00+00:00"]
    )
    monkeypatch.setattr(review_state, "now_iso", lambda: next(times))

    wrong = api.post(
        url, json={"idempotencyKey": "variant-wrong-1", "selectedKey": "false"}
    )
    assert wrong.status_code == 200, wrong.text
    wrong_body = wrong.json()
    assert wrong_body["result"] == "wrong"
    assert wrong_body["reviewState"] == "needs_review"
    assert wrong_body["needsReview"] is True
    assert wrong_body["firstAttempt"] is True
    assert wrong_body["lastRevealedAt"] == "2026-01-02T00:00:00+00:00"

    pack_url = f"/api/study-threads/{thread_id}/practice-pack"
    entry = next(
        entry
        for entry in api.get(pack_url).json()["pack"]["items"]
        if entry["itemId"] == item["itemId"]
    )
    assert entry["needsReview"] is True
    assert entry["lastRevealedAt"] == "2026-01-02T00:00:00+00:00"

    retry = api.post(
        url, json={"idempotencyKey": "variant-correct-second", "selectedKey": "true"}
    )
    assert retry.status_code == 200, retry.text
    retry_body = retry.json()
    assert retry_body["result"] == "correct"
    assert retry_body["firstAttempt"] is False
    assert retry_body["unaided"] is True
    assert retry_body["reviewState"] == "needs_review"
    assert retry_body["needsReview"] is True
    assert retry_body["lastRevealedAt"] == "2026-01-03T00:00:00+00:00"

    entry = next(
        entry
        for entry in api.get(pack_url).json()["pack"]["items"]
        if entry["itemId"] == item["itemId"]
    )
    assert entry["needsReview"] is True
    assert entry["coachRevealed"] is True
    assert entry["lastRevealedAt"] == "2026-01-03T00:00:00+00:00"


def test_retest_variant_hint_used_request_does_not_clear(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "index" / "zhifan.sqlite3"
    monkeypatch.setattr(database, "get_default_database_path", lambda: path)
    database.init_database(path)
    thread_id, item = _seed_practice_pack_thread(path, monkeypatch)
    api = _practice_pack_api(path, monkeypatch)
    _reveal_item(api, thread_id, item["itemId"], "reveal-hint-request")
    variant = _generate_variant(api, thread_id, item["itemId"], key="retest-hint-request")
    url = _variant_submit_url(thread_id, item["itemId"], variant["variantId"])

    response = api.post(
        url,
        json={"idempotencyKey": "variant-hint-1", "selectedKey": "true", "hintUsed": True},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["result"] == "correct"
    assert body["firstAttempt"] is True
    assert body["unaided"] is False
    assert body["reviewState"] == "needs_review"
    assert body["needsReview"] is True
    with closing(database.get_readonly_connection(path)) as conn:
        row = conn.execute(
            "SELECT hint_used FROM learning_observations WHERE id = ?",
            (body["observationId"],),
        ).fetchone()
    assert row is not None
    assert row["hint_used"] == 1
    entry = next(
        entry
        for entry in api.get(f"/api/study-threads/{thread_id}/practice-pack").json()[
            "pack"
        ]["items"]
        if entry["itemId"] == item["itemId"]
    )
    assert entry["needsReview"] is True


def test_retest_variant_persisted_hint_exposure_does_not_clear(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "index" / "zhifan.sqlite3"
    monkeypatch.setattr(database, "get_default_database_path", lambda: path)
    database.init_database(path)
    thread_id, item = _seed_practice_pack_thread(path, monkeypatch)
    api = _practice_pack_api(path, monkeypatch)
    _reveal_item(api, thread_id, item["itemId"], "reveal-hint-exposure")
    variant = _generate_variant(api, thread_id, item["itemId"], key="retest-hint-exposure")
    pack_url = f"/api/study-threads/{thread_id}/practice-pack"
    exposed = api.post(
        f"{pack_url}/hint-exposure",
        json={"idempotencyKey": "hint-exposure-for-variant"},
    )
    assert exposed.status_code == 200, exposed.text

    response = api.post(
        _variant_submit_url(thread_id, item["itemId"], variant["variantId"]),
        json={"idempotencyKey": "variant-after-hint", "selectedKey": "true", "hintUsed": False},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["result"] == "correct"
    assert body["unaided"] is False
    assert body["hintUsed"] is True
    assert body["reviewState"] == "needs_review"
    assert body["needsReview"] is True
    entry = next(
        entry
        for entry in api.get(pack_url).json()["pack"]["items"]
        if entry["itemId"] == item["itemId"]
    )
    assert entry["needsReview"] is True


def test_coach_reveal_again_after_clear_restores_needs_review(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.services import (
        study_thread_pack_coach_reveal,
        study_thread_pack_review_state as review_state,
    )

    path = tmp_path / "index" / "zhifan.sqlite3"
    monkeypatch.setattr(database, "get_default_database_path", lambda: path)
    database.init_database(path)
    thread_id, item = _seed_practice_pack_thread(path, monkeypatch)
    api = _practice_pack_api(path, monkeypatch)
    with pytest.MonkeyPatch.context() as clock:
        clock.setattr(
            study_thread_pack_coach_reveal,
            "now_iso",
            lambda: "2026-01-31T00:00:00+00:00",
        )
        _reveal_item(api, thread_id, item["itemId"], "reveal-before-clear")
    variant = _generate_variant(api, thread_id, item["itemId"], key="retest-reveal-again")
    with pytest.MonkeyPatch.context() as clock:
        clock.setattr(
            review_state,
            "now_iso",
            lambda: "2026-02-01T00:00:00+00:00",
        )
        cleared = api.post(
            _variant_submit_url(thread_id, item["itemId"], variant["variantId"]),
            json={"idempotencyKey": "variant-clear-for-reveal", "selectedKey": "true"},
        )
    assert cleared.status_code == 200, cleared.text
    pack_url = f"/api/study-threads/{thread_id}/practice-pack"

    with pytest.MonkeyPatch.context() as clock:
        clock.setattr(
            study_thread_pack_coach_reveal,
            "now_iso",
            lambda: "2026-02-02T00:00:00+00:00",
        )
        again = api.post(
            f"{pack_url}/items/{item['itemId']}/coach-reveal",
            json={"idempotencyKey": "reveal-after-clear"},
        )
    assert again.status_code == 200, again.text
    entry = next(
        entry
        for entry in api.get(pack_url).json()["pack"]["items"]
        if entry["itemId"] == item["itemId"]
    )
    assert entry["needsReview"] is True
    assert entry["coachRevealed"] is True
    assert entry["lastRevealedAt"] == "2026-02-02T00:00:00+00:00"


def test_direct_original_item_correct_submission_does_not_clear_needs_review(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "index" / "zhifan.sqlite3"
    monkeypatch.setattr(database, "get_default_database_path", lambda: path)
    database.init_database(path)
    thread_id, item = _seed_practice_pack_thread(path, monkeypatch)
    api = _practice_pack_api(path, monkeypatch)
    _reveal_item(api, thread_id, item["itemId"], "reveal-original-redo")
    pack_url = f"/api/study-threads/{thread_id}/practice-pack"

    response = api.post(
        f"{pack_url}/items/{item['itemId']}/submit",
        json={"idempotencyKey": "original-correct-redo", "selectedKey": "false"},
    )

    assert response.status_code == 200, response.text
    assert response.json()["result"] == "correct"
    entry = next(
        entry
        for entry in api.get(pack_url).json()["pack"]["items"]
        if entry["itemId"] == item["itemId"]
    )
    assert entry["needsReview"] is True
    assert entry["coachRevealed"] is True
    with closing(database.get_readonly_connection(path)) as conn:
        rows = conn.execute(
            "SELECT COUNT(*) FROM learning_observations"
            " WHERE method = 'practice_pack_retest_variant_submit'"
        ).fetchone()[0]
    assert int(rows) == 0


def test_retest_variant_submit_rejects_foreign_or_missing_variant(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "index" / "zhifan.sqlite3"
    monkeypatch.setattr(database, "get_default_database_path", lambda: path)
    database.init_database(path)
    thread_id, item = _seed_practice_pack_thread(path, monkeypatch)
    api = _practice_pack_api(path, monkeypatch)
    _reveal_item(api, thread_id, item["itemId"], "reveal-foreign")
    variant = _generate_variant(api, thread_id, item["itemId"], key="retest-foreign")
    pack = api.get(f"/api/study-threads/{thread_id}/practice-pack").json()["pack"]
    other_item = next(entry for entry in pack["items"] if entry["itemId"] != item["itemId"])
    counts = _review_state_counts(path)

    foreign = api.post(
        _variant_submit_url(thread_id, other_item["itemId"], variant["variantId"]),
        json={"idempotencyKey": "foreign-variant-submit", "selectedKey": "true"},
    )
    assert foreign.status_code == 404, foreign.text
    assert foreign.json()["detail"]["code"] == "RESOURCE_NOT_FOUND"

    missing = api.post(
        _variant_submit_url(thread_id, item["itemId"], "retest-variant-missing"),
        json={"idempotencyKey": "missing-variant-submit", "selectedKey": "true"},
    )
    assert missing.status_code == 404, missing.text
    assert missing.json()["detail"]["code"] == "RESOURCE_NOT_FOUND"

    invalid = api.post(
        _variant_submit_url(thread_id, item["itemId"], variant["variantId"]),
        json={"idempotencyKey": "invalid-variant-answer", "selectedKey": "ZZZ"},
    )
    assert invalid.status_code == 422, invalid.text
    assert invalid.json()["detail"]["code"] == "INVALID_RESPONSE"
    assert _review_state_counts(path) == counts
    entry = next(
        entry
        for entry in api.get(f"/api/study-threads/{thread_id}/practice-pack").json()[
            "pack"
        ]["items"]
        if entry["itemId"] == item["itemId"]
    )
    assert entry["needsReview"] is True


def test_retest_variant_submit_rolls_back_when_receipt_store_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.services import study_thread_pack_review_state as review_state

    path = tmp_path / "index" / "zhifan.sqlite3"
    monkeypatch.setattr(database, "get_default_database_path", lambda: path)
    database.init_database(path)
    thread_id, item = _seed_practice_pack_thread(path, monkeypatch)
    api = _practice_pack_api(path, monkeypatch)
    _reveal_item(api, thread_id, item["itemId"], "reveal-atomic")
    variant = _generate_variant(api, thread_id, item["itemId"], key="retest-atomic")
    counts = _review_state_counts(path)

    def fail_receipt(*args, **kwargs):
        raise RuntimeError("receipt store failed")

    monkeypatch.setattr(review_state, "store_receipt", fail_receipt)
    with pytest.raises(RuntimeError):
        review_state.submit_retest_variant(
            thread_id,
            item["itemId"],
            variant["variantId"],
            db_path=path,
            idempotency_key="variant-atomic-fail",
            selected_key="true",
            hint_used=False,
        )

    assert _review_state_counts(path) == counts
    entry = next(
        entry
        for entry in api.get(f"/api/study-threads/{thread_id}/practice-pack").json()[
            "pack"
        ]["items"]
        if entry["itemId"] == item["itemId"]
    )
    assert entry["needsReview"] is True
