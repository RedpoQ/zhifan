"""#824: old paragraph references across a document revision change.

L1 covers a same-named chapter replaced, a paragraph moved, and a paragraph
deleted; the old reference resolves from its retained revision or says why it
cannot. L2 covers explicit new-version selection: no write on cancel, stale
selections refused, and the accepted source records the revision it really
resolved. L3 verifies the new version inherits no old formal evidence, schedule
or mastery while history stays traceable. Isolated SQLite + stub model only.
"""
from __future__ import annotations

import io
import json
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services import fsrs_card_service, review_session_service
from app.storage import database
from tests.model_support import JudgmentStubModel, use_stub_model

client = TestClient(app)


def _xml_escape(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _docx_sections(sections: list[tuple[str, list[str]]]) -> bytes:
    paragraphs = []
    for heading_text, bodies in sections:
        paragraphs.append(
            '<w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr>'
            f"<w:r><w:t>{_xml_escape(heading_text)}</w:t></w:r></w:p>"
        )
        for body in bodies:
            paragraphs.append(
                f"<w:p><w:r><w:t>{_xml_escape(body)}</w:t></w:r></w:p>"
            )
    document_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        "<w:body>" + "".join(paragraphs) + "<w:sectPr/></w:body></w:document>"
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


def _upload_docx(file_name: str, sections: list[tuple[str, list[str]]]) -> str:
    response = client.post(
        "/api/documents/upload",
        files={
            "file": (
                file_name,
                _docx_sections(sections),
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            )
        },
        data={"title": Path(file_name).stem},
    )
    assert response.status_code == 200, response.text
    return str(response.json()["documentId"])


def _organize(document_id: str) -> list[dict]:
    response = client.post(f"/api/documents/{document_id}/generate-learning-units")
    assert response.status_code == 200, response.text
    return list(response.json()["units"])


def _document_row(document_id: str) -> dict:
    with database.readonly_connection(_db_path()) as conn:
        row = conn.execute("SELECT * FROM documents WHERE id = ?", (document_id,)).fetchone()
    assert row is not None
    return dict(row)


def _chunk_content(chunk_id: str) -> str:
    with database.readonly_connection(_db_path()) as conn:
        row = conn.execute("SELECT content FROM chunks WHERE id = ?", (chunk_id,)).fetchone()
    assert row is not None
    return str(row["content"])


def _open_paragraph_thread(
    document_id: str, unit: dict, *, key: str
) -> dict:
    if "sourceRefs" in unit:
        source_refs = unit["sourceRefs"]
        revision = unit["contentRevisionId"]
    else:
        source_refs = json.loads(unit["source_refs_json"])
        revision = unit["content_revision_id"]
    chunk_id = source_refs[0]["chunkId"]
    response = client.post(
        "/api/study-threads/open-unit",
        json={
            "idempotencyKey": key,
            "problemStatement": "旧版段落课题",
            "title": unit["title"],
            "sourceRef": {
                "documentId": document_id,
                "learningUnitId": unit["id"],
                "chunkId": chunk_id,
                "contentRevisionId": revision,
            },
        },
    )
    assert response.status_code in (200, 201), response.text
    return response.json()["bundle"]


def _thread(thread_id: str) -> dict:
    response = client.get(f"/api/study-threads/{thread_id}")
    assert response.status_code == 200, response.text
    return response.json()


def _recovery(thread_id: str) -> dict:
    response = client.get(f"/api/study-threads/{thread_id}/source-recovery")
    assert response.status_code == 200, response.text
    return response.json()


def _reprocess(document_id: str, sections: list[tuple[str, list[str]]]) -> dict:
    stored = Path(_document_row(document_id)["file_path"])
    stored.write_bytes(_docx_sections(sections))
    response = client.post(f"/api/documents/{document_id}/reprocess")
    assert response.status_code == 200, response.text
    return response.json()


def _add_record_checkpoint(thread: dict, *, key: str) -> None:
    response = client.post(
        f"/api/study-threads/{thread['id']}/checkpoints",
        json={
            "idempotencyKey": key,
            "expectedThreadRevision": thread["revision"],
            "entryKind": "learning_record",
            "learnerQuote": "我记得旧版这段的要点",
            "evidenceQuote": "旧版正文",
        },
    )
    assert response.status_code in (200, 201), response.text


def _candidate_source_ref(candidate: dict) -> dict:
    return {
        "documentId": candidate["documentId"],
        "learningUnitId": candidate["learningUnitId"],
        "chunkId": candidate["chunkId"],
        "contentRevisionId": candidate["contentRevisionId"],
    }


def _patch_source(thread_id: str, *, revision: int, source_ref: dict, key: str):
    return client.patch(
        f"/api/study-threads/{thread_id}",
        json={
            "idempotencyKey": key,
            "expectedThreadRevision": revision,
            "sourceRef": source_ref,
        },
    )


def test_same_heading_change_keeps_old_paragraph_and_offers_new_version_without_rebinding() -> None:
    document_id = _upload_docx(
        "same-heading.docx",
        [("第一节", ["旧版正文：同名章节换文前这一段必须留下出处。"])],
    )
    old_unit = _organize(document_id)[0]
    old_revision = _document_row(document_id)["current_content_revision_id"]
    bundle = _open_paragraph_thread(document_id, old_unit, key="old-thread")
    thread_id = bundle["thread"]["id"]
    old_source = bundle["thread"]["sourceRef"]
    _add_record_checkpoint(bundle["thread"], key="history-1")

    _reprocess(
        document_id,
        [("第一节", ["新版正文：同名章节已经换成另一段内容。"])],
    )
    after = _thread(thread_id)
    assert after["sourceState"]["status"] == "unlocatable"
    assert after["sourceState"]["detail"] == "chunk_not_in_document"
    assert after["thread"]["sourceRef"] == old_source
    assert len(after["checkpoints"]) == 1

    before_organize = _recovery(thread_id)
    assert before_organize["oldReference"]["status"] == "readable"
    assert before_organize["oldReference"]["contentRevisionId"] == old_revision
    assert "同名章节换文前这一段必须留下出处" in before_organize["oldReference"]["excerpt"]
    assert before_organize["oldReference"]["canOpenOriginal"] is True
    assert before_organize["currentVersion"]["status"] == "unorganized"
    assert before_organize["candidates"] == []
    assert before_organize["currentVersion"]["contentRevisionId"] != old_revision

    new_units = _organize(document_id)
    assert len(new_units) == 1
    after_organize = _recovery(thread_id)
    assert after_organize["currentVersion"]["status"] == "ready"
    current_revision = after_organize["currentVersion"]["contentRevisionId"]
    assert current_revision != old_revision
    assert after_organize["candidates"], after_organize
    candidate = after_organize["candidates"][0]
    assert candidate["contentRevisionId"] == current_revision
    assert candidate["chunkId"] != old_source["chunkId"]
    assert "新版正文：同名章节已经换成另一段内容" in candidate["excerpt"]
    assert after_organize["oldReference"]["status"] == "readable"
    assert _thread(thread_id)["thread"]["sourceRef"] == old_source


def test_moved_paragraph_is_offered_as_a_candidate_not_silently_followed() -> None:
    document_id = _upload_docx(
        "moved.docx",
        [
            ("第一节", ["固定开头段落。", "这段将在新版移动到第二节。"]),
            ("第二节", ["第二节原有段落。"]),
        ],
    )
    units = _organize(document_id)
    first_unit = next(unit for unit in units if unit["title"] == "第一节")
    old_revision = _document_row(document_id)["current_content_revision_id"]
    bundle = _open_paragraph_thread(document_id, first_unit, key="moved-thread")
    thread_id = bundle["thread"]["id"]
    old_source = bundle["thread"]["sourceRef"]
    assert "这段将在新版移动到第二节" in _chunk_content(old_source["chunkId"])

    _reprocess(
        document_id,
        [
            ("第一节", ["固定开头段落。"]),
            ("第二节", ["第二节原有段落。", "这段将在新版移动到第二节。"]),
        ],
    )
    _organize(document_id)
    recovery = _recovery(thread_id)
    assert recovery["oldReference"]["status"] == "readable"
    assert recovery["oldReference"]["contentRevisionId"] == old_revision
    assert "这段将在新版移动到第二节" in recovery["oldReference"]["excerpt"]
    moved_candidates = [
        candidate
        for candidate in recovery["candidates"]
        if "这段将在新版移动到第二节" in candidate["excerpt"]
    ]
    assert moved_candidates, recovery["candidates"]
    assert moved_candidates[0]["chunkId"] != old_source["chunkId"]
    assert moved_candidates[0]["contentRevisionId"] != old_revision
    current = _thread(thread_id)
    assert current["sourceState"]["status"] == "unlocatable"
    assert current["thread"]["sourceRef"] == old_source


def test_deleted_paragraph_keeps_history_and_explains_when_old_reference_is_unavailable() -> None:
    document_id = _upload_docx(
        "deleted.docx",
        [
            ("保留章节", ["保留的内容。"]),
            ("将删除章节", ["这一段会在新版被删除。"]),
        ],
    )
    units = _organize(document_id)
    deleted_unit = next(unit for unit in units if unit["title"] == "将删除章节")
    old_revision = _document_row(document_id)["current_content_revision_id"]
    bundle = _open_paragraph_thread(document_id, deleted_unit, key="deleted-thread")
    thread_id = bundle["thread"]["id"]
    _add_record_checkpoint(bundle["thread"], key="deleted-history")
    stored = Path(_document_row(document_id)["file_path"])

    _reprocess(document_id, [("保留章节", ["保留的内容。"])])
    readable = _recovery(thread_id)
    assert readable["oldReference"]["status"] == "readable"
    assert readable["oldReference"]["contentRevisionId"] == old_revision
    assert "这一段会在新版被删除" in readable["oldReference"]["excerpt"]
    assert len(_thread(thread_id)["checkpoints"]) == 1

    (stored.parent / "chunks.jsonl").unlink()
    unavailable = _recovery(thread_id)
    assert unavailable["oldReference"]["status"] == "unavailable"
    assert unavailable["oldReference"]["reason"] == "revision_unreadable"
    assert unavailable["oldReference"]["excerpt"] is None
    history = _thread(thread_id)
    assert len(history["checkpoints"]) == 1
    assert history["checkpoints"][0]["learnerQuote"] == "我记得旧版这段的要点"
    assert history["checkpoints"][0]["source"]["contentRevisionId"] == old_revision


def test_new_version_selection_refuses_stale_choices_and_records_the_actual_revision() -> None:
    document_id = _upload_docx(
        "select.docx",
        [("第一节", ["第一版段落内容。"])],
    )
    old_unit = _organize(document_id)[0]
    old_revision = _document_row(document_id)["current_content_revision_id"]
    bundle = _open_paragraph_thread(document_id, old_unit, key="select-thread")
    thread_id = bundle["thread"]["id"]
    old_source = bundle["thread"]["sourceRef"]

    _reprocess(document_id, [("第一节", ["第二版段落内容。"])])
    _organize(document_id)
    second = _recovery(thread_id)["candidates"][0]
    assert second["contentRevisionId"] != old_revision

    _reprocess(document_id, [("第一节", ["第三版段落内容。"])])
    current = _thread(thread_id)
    stale = _patch_source(
        thread_id,
        revision=current["thread"]["revision"],
        source_ref=_candidate_source_ref(second),
        key="stale-candidate",
    )
    assert stale.status_code == 422, stale.text
    assert stale.json()["detail"]["code"] == "INVALID_SOURCE_REF"
    assert stale.json()["detail"]["details"]["status"] == "unlocatable"
    unchanged = _thread(thread_id)
    assert unchanged["thread"]["sourceRef"] == old_source
    assert unchanged["thread"]["revision"] == current["thread"]["revision"]

    _organize(document_id)
    third = _recovery(thread_id)["candidates"][0]
    mismatched_revision = _patch_source(
        thread_id,
        revision=unchanged["thread"]["revision"],
        source_ref={
            **_candidate_source_ref(third),
            "contentRevisionId": old_revision,
        },
        key="mismatched-revision",
    )
    assert mismatched_revision.status_code == 422, mismatched_revision.text
    assert mismatched_revision.json()["detail"]["code"] == "INVALID_SOURCE_REF"
    still_unchanged = _thread(thread_id)
    assert still_unchanged["thread"]["sourceRef"] == old_source
    assert still_unchanged["thread"]["revision"] == unchanged["thread"]["revision"]

    chosen = _patch_source(
        thread_id,
        revision=still_unchanged["thread"]["revision"],
        source_ref=_candidate_source_ref(third),
        key="chosen-new-version",
    )
    assert chosen.status_code == 200, chosen.text
    assert chosen.json()["thread"]["sourceRef"] == _candidate_source_ref(third)
    assert chosen.json()["thread"]["sourceRef"]["contentRevisionId"] == third["contentRevisionId"]
    rebound = _thread(thread_id)
    assert rebound["sourceState"]["status"] == "ready"
    assert rebound["sourceState"]["source"]["contentRevisionId"] == third["contentRevisionId"]
    reading = client.get(
        f"/api/documents/{document_id}/learning-units/{third['learningUnitId']}/reading"
    )
    assert reading.status_code == 200, reading.text
    assert reading.json()["contentRevisionId"] == third["contentRevisionId"]
    assert "第三版段落内容" in "".join(block["text"] for block in reading.json()["blocks"])


def _generate_question(unit_id: str) -> str:
    response = client.post(f"/api/learning-units/{unit_id}/generate-questions")
    assert response.status_code == 200, response.text
    questions = response.json()["questions"]
    assert questions
    return str(questions[0]["id"])


def _counts(unit_ids: list[str]) -> dict[str, int]:
    placeholders = ",".join("?" for _ in unit_ids)
    with database.readonly_connection(_db_path()) as conn:
        return {
            "cards": int(conn.execute(
                f"SELECT COUNT(*) FROM fsrs_cards WHERE learning_unit_id IN ({placeholders})",
                unit_ids,
            ).fetchone()[0]),
            "attempts": int(conn.execute(
                "SELECT COUNT(*) FROM answer_attempts a JOIN questions q ON q.id = a.question_id "
                f"WHERE q.learning_unit_id IN ({placeholders})",
                unit_ids,
            ).fetchone()[0]),
            "questions": int(conn.execute(
                f"SELECT COUNT(*) FROM questions WHERE learning_unit_id IN ({placeholders})",
                unit_ids,
            ).fetchone()[0]),
            "schedules": int(conn.execute(
                "SELECT COUNT(*) FROM review_schedules"
            ).fetchone()[0]),
        }


def test_rebound_new_version_does_not_inherit_old_evidence_schedule_or_mastery() -> None:
    document_id = _upload_docx(
        "continuity.docx",
        [("第一节", ["旧版带题目的段落，用于生成正式证据与复习卡片。"])],
    )
    old_unit = _organize(document_id)[0]
    old_unit_id = old_unit["id"]
    question_id = _generate_question(old_unit_id)
    bundle = _open_paragraph_thread(document_id, old_unit, key="evidence-thread")
    thread_id = bundle["thread"]["id"]
    old_source = bundle["thread"]["sourceRef"]
    old_revision = old_source["contentRevisionId"]

    card = fsrs_card_service.create_card(old_unit_id, db_path=_db_path())
    assert card is not None
    card_id = str(card["id"])
    fsrs_card_service.record_rating(card_id, 3, db_path=_db_path())

    started = client.post(
        f"/api/study-threads/{thread_id}/challenges",
        json={
            "idempotencyKey": "bound-challenge",
            "expectedThreadRevision": bundle["thread"]["revision"],
            "mode": "manual",
            "practiceQuestionId": question_id,
        },
    )
    assert started.status_code in (200, 201), started.text
    started_body = started.json()
    prompt_id = started_body["challenge"]["promptId"]
    session_id = started_body["challenge"]["reviewSessionId"]
    submitted = client.post(
        f"/api/study-threads/{thread_id}/challenges/{prompt_id}/submit",
        json={"idempotencyKey": "bound-answer", "selectedOptionKeys": ["true"]},
    )
    assert submitted.status_code in (200, 201), submitted.text
    old_judgement = submitted.json()["submission"]["formalJudgement"]
    assert old_judgement["source"] == "app_judged"
    assert old_judgement["attemptId"]
    schedule = review_session_service.schedule_next_check(
        session_id,
        db_path=_db_path(),
        due_at="2099-01-01T00:00:00+00:00",
    )["schedule"]
    before_counts = _counts([old_unit_id])

    _reprocess(
        document_id,
        [("第一节", ["新版带题目的段落，新版不能自动继承旧版的证据与排期。"])],
    )
    new_units = _organize(document_id)
    assert len(new_units) == 1
    new_unit_id = new_units[0]["id"]
    assert new_unit_id != old_unit_id
    candidate = _recovery(thread_id)["candidates"][0]
    current = _thread(thread_id)
    chosen = _patch_source(
        thread_id,
        revision=current["thread"]["revision"],
        source_ref=_candidate_source_ref(candidate),
        key="evidence-rebind",
    )
    assert chosen.status_code == 200, chosen.text

    rebound = _thread(thread_id)
    assert rebound["sourceState"]["status"] == "ready"
    assert rebound["thread"]["sourceRef"]["contentRevisionId"] == candidate["contentRevisionId"]
    assert _counts([old_unit_id]) == before_counts
    assert _counts([new_unit_id])["cards"] == 0
    assert _counts([new_unit_id])["questions"] == 0
    assert _counts([new_unit_id])["attempts"] == 0
    current_card = fsrs_card_service.get_card(card_id, db_path=_db_path())
    assert current_card is not None
    assert current_card["learning_unit_id"] == old_unit_id
    assert rebound["schedule"]["scheduleId"] == schedule["id"]

    history_checkpoint = next(
        checkpoint
        for checkpoint in rebound["checkpoints"]
        if checkpoint["responseId"] is not None
    )
    assert history_checkpoint["source"]["contentRevisionId"] == old_revision
    assert history_checkpoint["source"]["chunkId"] == old_source["chunkId"]
    assert rebound["latestSubmission"]["formalJudgement"]["attemptId"] == old_judgement["attemptId"]

    practice_questions = client.get(f"/api/study-threads/{thread_id}/practice-questions")
    assert practice_questions.status_code == 200, practice_questions.text
    assert practice_questions.json()["questions"] == []
    refused = client.post(
        f"/api/study-threads/{thread_id}/challenges",
        json={
            "idempotencyKey": "old-standard-on-new-version",
            "expectedThreadRevision": rebound["thread"]["revision"],
            "mode": "manual",
            "practiceQuestionId": question_id,
        },
    )
    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"]["code"] == "INVALID_CHALLENGE"
    assert refused.json()["detail"]["details"]["detail"] == "question_not_in_thread_unit"
