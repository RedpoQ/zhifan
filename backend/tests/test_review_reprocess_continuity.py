"""#823: 重解析后的今日队列恢复与仅可回看边界。

验收覆盖 L1（同源同内容重解析不丢到期任务）、L2（内容变化后从今日复习进入
仅可回看入口）与 L3（重复重解析、刷新与重启不重复建卡或评分，其他资料不受影响）。
全程使用隔离 SQLite、隔离数据根与受控模型 stub，不触碰真实数据或付费模型。
"""
from __future__ import annotations

import io
import json
import zipfile
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services import fsrs_card_service
from app.storage import database
from tests.model_support import JudgmentStubModel, use_stub_model

client = TestClient(app)


def _xml_escape(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _docx_bytes(*, heading_text: str, body_text: str) -> bytes:
    document_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        "<w:body>"
        '<w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr>'
        f"<w:r><w:t>{_xml_escape(heading_text)}</w:t></w:r></w:p>"
        f"<w:p><w:r><w:t>{_xml_escape(body_text)}</w:t></w:r></w:p>"
        "<w:sectPr/></w:body></w:document>"
    )
    styles_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:styles xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        '<w:style w:type="paragraph" w:styleId="Heading1"><w:name w:val="heading 1"/></w:style>'
        "</w:styles>"
    )
    core_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" '
        'xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title></dc:title></cp:coreProperties>'
    )
    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
        '<Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>'
        '<Override PartName="/docProps/core.xml" ContentType="application/vnd.openxmlformats-package.core-properties+xml"/>'
        "</Types>"
    )
    rels_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>'
        '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/metadata/core-properties" Target="docProps/core.xml"/>'
        "</Relationships>"
    )
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", content_types)
        archive.writestr("_rels/.rels", rels_xml)
        archive.writestr("docProps/core.xml", core_xml)
        archive.writestr("word/document.xml", document_xml)
        archive.writestr("word/styles.xml", styles_xml)
    return buffer.getvalue()


class TransferStubModel(JudgmentStubModel):
    """An admissible transfer candidate distinct from the original judgment stem."""

    def answer_with_context(
        self, *, question: str, context: str, **kwargs: object
    ) -> str:
        payload = json.loads(
            super().answer_with_context(question=question, context=context, **kwargs)
        )
        if "Additional task contract:" in question:
            payload["questions"][0]["question"] = (
                "命题：把水移到高原后沸点会降低。请只输入“正确”或“错误”。"
            )
        return json.dumps(payload, ensure_ascii=False)


@pytest.fixture(autouse=True)
def _isolated_environment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    data_dir = tmp_path / "data"
    db_path = data_dir / "index" / "zhifan.sqlite3"
    monkeypatch.setattr(database, "get_default_data_dir", lambda: data_dir)
    monkeypatch.setattr(database, "get_default_database_path", lambda: db_path)
    database.init_database(db_path)
    use_stub_model(monkeypatch, JudgmentStubModel())
    return db_path


def _db_path() -> Path:
    return database.get_default_database_path()


def _upload_docx(file_name: str, heading: str, body: str) -> str:
    response = client.post(
        "/api/documents/upload",
        files={
            "file": (
                file_name,
                _docx_bytes(heading_text=heading, body_text=body),
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            )
        },
        data={"title": Path(file_name).stem},
    )
    assert response.status_code == 200, response.text
    return str(response.json()["documentId"])


def _organize_unit(document_id: str) -> str:
    response = client.post(f"/api/documents/{document_id}/generate-learning-units")
    assert response.status_code == 200, response.text
    units = response.json()["units"]
    assert len(units) == 1, units
    return str(units[0]["id"])


def _generate_question(unit_id: str) -> str:
    response = client.post(f"/api/learning-units/{unit_id}/generate-questions")
    assert response.status_code == 200, response.text
    questions = response.json()["questions"]
    assert questions
    return str(questions[0]["id"])


def _question_answer(question_id: str) -> str:
    with database.readonly_connection(_db_path()) as conn:
        row = conn.execute("SELECT answer FROM questions WHERE id = ?", (question_id,)).fetchone()
    assert row is not None
    return str(row["answer"])


def _seed_due_card(unit_id: str, *, now: datetime) -> dict[str, object]:
    """建卡并在 40 天前模拟一次评级 3（Good）。"""
    rated_at = now - timedelta(days=40)
    card = fsrs_card_service.create_card(unit_id, db_path=_db_path(), now=rated_at)
    fsrs_card_service.record_rating(card["id"], 3, db_path=_db_path(), now=rated_at)
    return fsrs_card_service.get_card(str(card["id"]), db_path=_db_path()) or card


def _counts(document_id: str, card_id: str) -> dict[str, int]:
    with database.readonly_connection(_db_path()) as conn:
        return {
            "cards": int(conn.execute(
                "SELECT COUNT(*) FROM fsrs_cards WHERE learning_unit_id IN "
                "(SELECT id FROM learning_units WHERE document_id = ?)",
                (document_id,),
            ).fetchone()[0]),
            "history": int(conn.execute(
                "SELECT COUNT(*) FROM fsrs_review_history WHERE card_id = ?", (card_id,)
            ).fetchone()[0]),
            "attempts": int(conn.execute(
                "SELECT COUNT(*) FROM answer_attempts a JOIN questions q ON q.id = a.question_id "
                "JOIN learning_units lu ON lu.id = q.learning_unit_id WHERE lu.document_id = ?",
                (document_id,),
            ).fetchone()[0]),
        }


def _stored_source(document_id: str) -> Path:
    with database.readonly_connection(_db_path()) as conn:
        row = conn.execute("SELECT file_path FROM documents WHERE id = ?", (document_id,)).fetchone()
    assert row is not None
    return Path(str(row["file_path"]))


def _unit_revision(unit_id: str) -> str:
    with database.readonly_connection(_db_path()) as conn:
        row = conn.execute(
            "SELECT content_revision_id FROM learning_units WHERE id = ?", (unit_id,)
        ).fetchone()
    assert row is not None
    return str(row["content_revision_id"])


def _current_revision(document_id: str) -> str:
    with database.readonly_connection(_db_path()) as conn:
        row = conn.execute(
            "SELECT current_content_revision_id FROM documents WHERE id = ?",
            (document_id,),
        ).fetchone()
    assert row is not None
    return str(row["current_content_revision_id"])


def test_same_content_reprocess_keeps_original_due_task_answerable_and_idempotent() -> None:
    now = datetime.now(UTC)
    document_id = _upload_docx(
        "continuity.docx",
        "连续复习要求保留原有到期任务",
        "重解析未改变学习内容时，原有到期任务必须保留原卡与历史身份。",
    )
    unit_id = _organize_unit(document_id)
    question_id = _generate_question(unit_id)
    card = _seed_due_card(unit_id, now=now)
    card_id = str(card["id"])
    old_revision = _unit_revision(unit_id)

    before = client.get("/api/review/today?limit=5").json()
    assert [item["card_id"] for item in before["items"]] == [card_id]

    first = client.post(f"/api/documents/{document_id}/reprocess")
    assert first.status_code == 200, first.text
    second = client.post(f"/api/documents/{document_id}/reprocess")
    assert second.status_code == 200, second.text

    queue = client.get("/api/review/today?limit=5").json()
    assert [item["card_id"] for item in queue["items"]] == [card_id]
    assert queue["items"][0]["material_state"] == "retained_same_content"
    assert queue["recoverable"] == []
    assert _counts(document_id, card_id) == {"cards": 1, "history": 1, "attempts": 0}

    reading = client.get(f"/api/documents/{document_id}/learning-units/{unit_id}/reading")
    assert reading.status_code == 200, reading.text
    assert reading.json()["status"] == "RESOLVED"
    assert reading.json()["contentRevisionId"] == old_revision

    target = client.get(f"/api/review/today/{card_id}")
    assert target.status_code == 200, target.text
    target_body = target.json()
    assert target_body["availability"] == "answerable"
    assert target_body["material_state"] == "retained_same_content"
    assert target_body["question"]["id"] == question_id
    assert target_body["preparation"]["variant"]["unavailable_reason"] == "SOURCE_SUPERSEDED"

    answer = _question_answer(question_id)
    submit_body = {
        "answer": answer,
        "reviewCardId": card_id,
        "expectedReviewDueAt": target_body["due_at"],
        "idempotencyKey": "same-content-review-1",
    }
    submitted = client.post(f"/api/questions/{question_id}/answer", json=submit_body)
    assert submitted.status_code == 200, submitted.text
    replayed = client.post(f"/api/questions/{question_id}/answer", json=submit_body)
    assert replayed.status_code == 200, replayed.text
    assert replayed.json()["attemptId"] == submitted.json()["attemptId"]
    # 初始卡评分 + 这一次到期复查评分；重放与再次重解析都不追加。
    assert _counts(document_id, card_id) == {"cards": 1, "history": 2, "attempts": 1}

    third = client.post(f"/api/documents/{document_id}/reprocess")
    assert third.status_code == 200, third.text
    client.get("/api/review/today?limit=5")
    database.init_database(_db_path())
    assert _counts(document_id, card_id) == {"cards": 1, "history": 2, "attempts": 1}


def test_changed_content_reprocess_offers_view_only_recovery_without_touching_other_material() -> None:
    now = datetime.now(UTC)
    document_id = _upload_docx(
        "changed.docx",
        "资料内容变化后旧版章节是只能回看的记录",
        "修改资料后旧版到期任务只能回看，不能继续作答。",
    )
    unit_id = _organize_unit(document_id)
    question_id = _generate_question(unit_id)
    card = _seed_due_card(unit_id, now=now)
    card_id = str(card["id"])
    old_revision = _unit_revision(unit_id)

    other_id = _upload_docx(
        "other.docx",
        "另外一份资料的到期任务可以继续作答",
        "其他资料的到期任务不受这一份资料重解析的影响。",
    )
    other_unit = _organize_unit(other_id)
    other_question = _generate_question(other_unit)
    other_card = _seed_due_card(other_unit, now=now)
    other_card_id = str(other_card["id"])

    before = client.get("/api/review/today?limit=5").json()
    assert {item["card_id"] for item in before["items"]} == {card_id, other_card_id}

    _stored_source(document_id).write_bytes(
        _docx_bytes(
            heading_text="资料内容更新后旧版章节是只能回看的记录",
            body_text="重新解析读到了不同的资料正文，旧版只能回看，不能继续作答。",
        )
    )
    reprocessed = client.post(f"/api/documents/{document_id}/reprocess")
    assert reprocessed.status_code == 200, reprocessed.text

    queue = client.get("/api/review/today?limit=5").json()
    assert [item["card_id"] for item in queue["items"]] == [other_card_id]
    recoverable = [item for item in queue["recoverable"] if item["card_id"] == card_id]
    assert len(recoverable) == 1
    entry = recoverable[0]
    assert entry["learning_unit_id"] == unit_id
    assert entry["document_id"] == document_id
    assert entry["content_revision_id"] == old_revision
    assert entry["can_read"] is True
    assert entry["reason"] == "MATERIAL_CONTENT_CHANGED"
    assert "仅可回看" in entry["message"]

    # 旧章仍可从保留的 revision 安全回看。
    reading = client.get(f"/api/documents/{document_id}/learning-units/{unit_id}/reading")
    assert reading.status_code == 200, reading.text
    assert reading.json()["status"] == "RESOLVED"
    assert reading.json()["contentRevisionId"] == old_revision

    target = client.get(f"/api/review/today/{card_id}")
    assert target.status_code == 200, target.text
    target_body = target.json()
    assert target_body["availability"] == "view_only"
    assert target_body["question"] is None
    assert target_body["recovery"]["reason"] == "MATERIAL_CONTENT_CHANGED"
    assert target_body["recovery"]["document_id"] == document_id
    assert target_body["recovery"]["learning_unit_id"] == unit_id
    assert target_body["recovery"]["content_revision_id"] == old_revision
    assert target_body["recovery"]["can_read"] is True
    assert target_body["preparation"]["variant"]["unavailable_reason"] == "SOURCE_SUPERSEDED"

    refused = client.post(
        f"/api/questions/{question_id}/answer",
        json={
            "answer": _question_answer(question_id),
            "reviewCardId": card_id,
            "expectedReviewDueAt": target_body["due_at"],
            "idempotencyKey": "changed-view-only-1",
        },
    )
    assert refused.status_code == 409
    assert refused.json()["detail"]["code"] == "REVIEW_CARD_MISMATCH"
    assert _counts(document_id, card_id) == {"cards": 1, "history": 1, "attempts": 0}

    # 再重解析、刷新与模拟重启：不重复建卡/评分，其他资料仍可作答。
    assert client.post(f"/api/documents/{document_id}/reprocess").status_code == 200
    database.init_database(_db_path())
    restarted = TestClient(app)
    queue_after = restarted.get("/api/review/today?limit=5").json()
    assert [item["card_id"] for item in queue_after["items"]] == [other_card_id]
    assert any(item["card_id"] == card_id for item in queue_after["recoverable"])
    assert _counts(document_id, card_id) == {"cards": 1, "history": 1, "attempts": 0}

    other_target = restarted.get(f"/api/review/today/{other_card_id}")
    assert other_target.status_code == 200
    assert other_target.json()["availability"] == "answerable"
    assert other_target.json()["question"]["id"] == other_question
    assert _counts(other_id, other_card_id) == {"cards": 1, "history": 1, "attempts": 0}


def test_unreadable_old_revision_reports_can_read_false_in_today_and_detail() -> None:
    now = datetime.now(UTC)
    document_id = _upload_docx(
        "unreadable.docx",
        "旧版章节损坏后必须保留记录",
        "资料内容变化后旧版章节损坏，不能继续作答也不能回看。",
    )
    unit_id = _organize_unit(document_id)
    question_id = _generate_question(unit_id)
    card = _seed_due_card(unit_id, now=now)
    card_id = str(card["id"])

    _stored_source(document_id).write_bytes(
        _docx_bytes(
            heading_text="资料内容更新后旧版章节损坏",
            body_text="重新解析读到了不同的资料正文，旧版章节随后损坏。",
        )
    )
    assert client.post(f"/api/documents/{document_id}/reprocess").status_code == 200
    (_stored_source(document_id).parent / "chunks.jsonl").unlink()

    queue = client.get("/api/review/today?limit=5").json()
    entry = next(item for item in queue["recoverable"] if item["card_id"] == card_id)
    assert entry["can_read"] is False
    assert entry["reason"] == "SOURCE_NOT_READABLE"
    assert "无法作答或回看" in entry["message"]

    target = client.get(f"/api/review/today/{card_id}")
    assert target.status_code == 200, target.text
    target_body = target.json()
    assert target_body["availability"] == "view_only"
    assert target_body["recovery"]["can_read"] is False
    assert target_body["recovery"]["reason"] == "SOURCE_NOT_READABLE"
    assert "无法作答或回看" in target_body["recovery"]["message"]
    assert target_body["preparation"]["variant"]["message"] == target_body["recovery"]["message"]

    reading = client.get(f"/api/documents/{document_id}/learning-units/{unit_id}/reading")
    assert reading.status_code == 200, reading.text
    assert reading.json()["status"] == "UNLOCATABLE"

    refused = client.post(
        f"/api/questions/{question_id}/answer",
        json={
            "answer": _question_answer(question_id),
            "reviewCardId": card_id,
            "expectedReviewDueAt": target_body["due_at"],
            "idempotencyKey": "unreadable-old-view-only-1",
        },
    )
    assert refused.status_code == 409
    assert refused.json()["detail"]["code"] == "REVIEW_CARD_MISMATCH"
    assert _counts(document_id, card_id) == {"cards": 1, "history": 1, "attempts": 0}


def test_old_revision_readability_is_independent_of_comparison_equivalence() -> None:
    now = datetime.now(UTC)
    document_id = _upload_docx(
        "comparison-unreadable.docx",
        "无法比较时旧版章节必须仍可回看",
        "当前修订 sidecar 缺失导致无法比较，但旧版章节仍能可靠读取。",
    )
    unit_id = _organize_unit(document_id)
    _generate_question(unit_id)
    card = _seed_due_card(unit_id, now=now)
    card_id = str(card["id"])
    old_revision = _unit_revision(unit_id)

    _stored_source(document_id).write_bytes(
        _docx_bytes(
            heading_text="新修订内容已经变化",
            body_text="重新解析读到了不同的资料正文，当前修订 sidecar 随后缺失。",
        )
    )
    assert client.post(f"/api/documents/{document_id}/reprocess").status_code == 200
    current_revision = _current_revision(document_id)
    assert current_revision != old_revision
    (
        _stored_source(document_id).parent / "revisions" / current_revision / "metadata.json"
    ).unlink()

    reading = client.get(f"/api/documents/{document_id}/learning-units/{unit_id}/reading")
    assert reading.status_code == 200, reading.text
    assert reading.json()["status"] == "RESOLVED"
    assert reading.json()["contentRevisionId"] == old_revision

    queue = client.get("/api/review/today?limit=5").json()
    entry = next(item for item in queue["recoverable"] if item["card_id"] == card_id)
    assert entry["can_read"] is True
    assert entry["reason"] == "SOURCE_NOT_READABLE"
    assert "仅可回看旧版章节" in entry["message"]

    target = client.get(f"/api/review/today/{card_id}")
    assert target.status_code == 200, target.text
    target_body = target.json()
    assert target_body["availability"] == "view_only"
    assert target_body["recovery"]["reason"] == "SOURCE_NOT_READABLE"
    assert target_body["recovery"]["can_read"] is True
    assert target_body["recovery"]["document_id"] == document_id
    assert target_body["recovery"]["learning_unit_id"] == unit_id
    assert target_body["recovery"]["content_revision_id"] == old_revision
    assert "仅可回看旧版章节" in target_body["recovery"]["message"]
    assert _counts(document_id, card_id) == {"cards": 1, "history": 1, "attempts": 0}


def test_same_content_reprocess_rejects_saved_transfer_variant_everywhere(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    model = use_stub_model(monkeypatch, TransferStubModel())
    now = datetime.now(UTC)
    document_id = _upload_docx(
        "retained-variant.docx",
        "同内容重解析必须保留旧卡并拒绝换境题",
        "重解析未改变学习内容时，保留旧卡的换境题缓存与执行必须一致拒绝。",
    )
    unit_id = _organize_unit(document_id)
    question_id = _generate_question(unit_id)
    card = _seed_due_card(unit_id, now=now)
    card_id = str(card["id"])
    card_before = fsrs_card_service.get_card(card_id, db_path=_db_path())
    assert card_before is not None

    original_target = client.get(f"/api/review/today/{card_id}").json()
    generated = client.post(
        f"/api/review/today/{card_id}/variant",
        json={"expectedReviewDueAt": original_target["due_at"]},
    )
    assert generated.status_code == 200, generated.text
    variant_id = generated.json()["question"]["id"]
    assert variant_id.startswith("transfer-")
    reused = client.get(f"/api/review/today/{card_id}").json()
    assert reused["selection_reason"] == "transfer"
    assert reused["question"]["id"] == variant_id
    calls_before = len(model.calls)

    assert client.post(f"/api/documents/{document_id}/reprocess").status_code == 200
    card_after = fsrs_card_service.get_card(card_id, db_path=_db_path())
    assert card_after is not None
    assert card_after["id"] == card_before["id"]
    assert card_after["due_at"] == card_before["due_at"]
    assert _counts(document_id, card_id) == {"cards": 1, "history": 1, "attempts": 0}

    target = client.get(f"/api/review/today/{card_id}").json()
    assert target["material_state"] == "retained_same_content"
    assert target["availability"] == "answerable"
    assert target["question"]["id"] == question_id
    assert target["selection_reason"] != "transfer"
    assert target["preparation"]["variant"]["unavailable_reason"] == "SOURCE_SUPERSEDED"
    assert target["preparation"]["recall"]["unavailable_reason"] == "SOURCE_SUPERSEDED"

    rejected_create = client.post(
        f"/api/review/today/{card_id}/variant",
        json={"expectedReviewDueAt": target["due_at"]},
    )
    assert rejected_create.status_code == 409, rejected_create.text
    assert rejected_create.json()["detail"]["code"] == "REVIEW_CARD_MISMATCH"
    assert len(model.calls) == calls_before

    variant_answer = _question_answer(variant_id)
    refused = client.post(
        f"/api/questions/{variant_id}/answer",
        json={
            "answer": variant_answer,
            "reviewCardId": card_id,
            "expectedReviewDueAt": target["due_at"],
            "idempotencyKey": "retained-variant-direct-1",
        },
    )
    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"]["code"] == "REVIEW_CARD_MISMATCH"
    legacy_refused = client.post(
        f"/api/questions/{variant_id}/answer",
        json={"answer": variant_answer, "reviewCardId": card_id},
    )
    assert legacy_refused.status_code == 409, legacy_refused.text
    assert legacy_refused.json()["detail"]["code"] == "CONTENT_REVISION_SUPERSEDED"
    assert _counts(document_id, card_id) == {"cards": 1, "history": 1, "attempts": 0}

    submit_body = {
        "answer": _question_answer(question_id),
        "reviewCardId": card_id,
        "expectedReviewDueAt": target["due_at"],
        "idempotencyKey": "retained-ordinary-1",
    }
    submitted = client.post(f"/api/questions/{question_id}/answer", json=submit_body)
    assert submitted.status_code == 200, submitted.text
    replayed = client.post(f"/api/questions/{question_id}/answer", json=submit_body)
    assert replayed.status_code == 200, replayed.text
    assert replayed.json()["attemptId"] == submitted.json()["attemptId"]
    assert _counts(document_id, card_id) == {"cards": 1, "history": 2, "attempts": 1}
