from __future__ import annotations

import io
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.storage import database

client = TestClient(app)


@pytest.fixture(autouse=True)
def _patch_paths(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    data_dir = tmp_path / "data"
    db_path = data_dir / "index" / "zhifan.sqlite3"
    monkeypatch.setattr(database, "get_default_data_dir", lambda: data_dir)
    monkeypatch.setattr(database, "get_default_database_path", lambda: db_path)


def _xml_escape(text: str) -> str:
    return (
        text.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )


def _docx_bytes(*, heading_style: str = "Heading1", heading_text: str, body_text: str) -> bytes:
    document_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        '<w:body>'
        f'<w:p><w:pPr><w:pStyle w:val="{heading_style}"/></w:pPr><w:r><w:t>{_xml_escape(heading_text)}</w:t></w:r></w:p>'
        f'<w:p><w:r><w:t>{_xml_escape(body_text)}</w:t></w:r></w:p>'
        '<w:sectPr/>'
        "</w:body>"
        "</w:document>"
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
        'xmlns:dc="http://purl.org/dc/elements/1.1/">'
        "<dc:title></dc:title>"
        "</cp:coreProperties>"
    )
    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
        '<Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles.main+xml"/>'
        '<Override PartName="/docProps/core.xml" ContentType="application/vnd.openxmlformats-package.core-properties+xml"/>'
        "</Types>"
    )
    rels_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>'
        '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties" Target="docProps/core.xml"/>'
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


def _upload_docx(
    file_name: str,
    heading_text: str,
    body_text: str,
    *,
    title: str | None = None,
) -> str:
    response = client.post(
        "/api/documents/upload",
        files={
            "file": (
                file_name,
                _docx_bytes(heading_text=heading_text, body_text=body_text),
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            )
        },
        data={"title": title if title is not None else Path(file_name).stem},
    )
    assert response.status_code == 200
    return str(response.json()["documentId"])


def _upload_markdown(file_name: str, title: str) -> str:
    response = client.post(
        "/api/documents/upload",
        files={
            "file": (
                file_name,
                b"# Reprocess identity\n\nThis note has enough text to create a chunk.",
                "text/markdown",
            )
        },
        data={"title": title},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["fileName"] == file_name
    assert body["title"] == title
    return str(body["documentId"])


def _document_identity(document_id: str) -> tuple[str, str, str]:
    db_path = database.get_default_database_path()
    with database.get_connection(db_path) as conn:
        row = conn.execute(
            "SELECT id, title, file_name FROM documents WHERE id = ?;",
            (document_id,),
        ).fetchone()

    assert row is not None
    return str(row["id"]), str(row["title"]), str(row["file_name"])


def _generate_units(document_id: str) -> list[dict[str, object]]:
    response = client.post(f"/api/documents/{document_id}/generate-learning-units")
    assert response.status_code == 200
    return list(response.json()["units"])


def _generate_questions(learning_unit_id: str) -> list[dict[str, object]]:
    response = client.post(f"/api/learning-units/{learning_unit_id}/generate-questions")
    assert response.status_code == 200
    return list(response.json()["questions"])


def _answer_wrong(question_id: str) -> None:
    response = client.post(
        f"/api/questions/{question_id}/answer",
        json={"answer": "错误答案"},
    )
    assert response.status_code == 200
    assert response.json()["result"] in {"wrong", "partial", "unknown"}


def test_reprocess_preserves_markdown_identity_and_regenerates_learning_units() -> None:
    document_id = _upload_markdown("notes.md", "自定义 Markdown 标题")
    original_identity = _document_identity(document_id)
    _generate_units(document_id)

    response = client.post(f"/api/documents/{document_id}/reprocess")

    assert response.status_code == 200
    body = response.json()
    assert body["documentId"] == document_id
    assert body["chunksCount"] >= 1
    assert body["learningUnitsCount"] >= 1
    assert body["deletedCounts"]["chunks"] >= 1
    assert body["deletedCounts"]["learningUnits"] >= 1
    assert _document_identity(document_id) == original_identity
    assert original_identity == (document_id, "自定义 Markdown 标题", "notes.md")


def test_reprocess_rebuilds_learning_units_and_clears_related_records() -> None:
    document_id = _upload_docx(
        "dirty-outline.docx",
        "一、总体复习策略",
        "先梳理章节，再按重点概念完成回忆训练。",
        title="保留的 DOCX 标题",
    )
    original_identity = _document_identity(document_id)
    units = _generate_units(document_id)
    questions = _generate_questions(str(units[0]["id"]))
    _answer_wrong(str(questions[0]["id"]))
    review_tasks_response = client.get(f"/api/documents/{document_id}/review-tasks")
    assert review_tasks_response.status_code == 200
    assert review_tasks_response.json()["total"] >= 1

    db_path = database.get_default_database_path()
    with database.get_connection(db_path) as conn:
        conn.execute(
            "UPDATE learning_units SET title = ? WHERE id = ?;",
            ("CHAIN_APPROX_SIMPLE", str(units[0]["id"])),
        )
        conn.commit()

    response = client.post(f"/api/documents/{document_id}/reprocess")

    assert response.status_code == 200
    body = response.json()
    assert body["documentId"] == document_id
    assert body["chunksCount"] >= 1
    assert body["learningUnitsCount"] >= 1
    assert body["deletedCounts"]["learningUnits"] >= 1
    assert body["deletedCounts"]["questions"] >= 1
    assert body["deletedCounts"]["answerAttempts"] >= 1
    assert body["deletedCounts"]["weaknessItems"] >= 1
    assert body["deletedCounts"]["reviewTasks"] >= 1
    assert "CHAIN_APPROX_SIMPLE" not in body["learningUnitTitles"]
    assert all(title not in {"1", "2", "3", "6"} for title in body["learningUnitTitles"])
    assert _document_identity(document_id) == original_identity
    assert original_identity == (document_id, "保留的 DOCX 标题", "dirty-outline.docx")

    with database.get_connection(db_path) as conn:
        unit_titles = [
            row["title"]
            for row in conn.execute(
                "SELECT title FROM learning_units WHERE document_id = ? ORDER BY id ASC;",
                (document_id,),
            ).fetchall()
        ]
        question_count = conn.execute(
            """
            SELECT COUNT(*) AS cnt
            FROM questions q
            JOIN learning_units lu ON lu.id = q.learning_unit_id
            WHERE lu.document_id = ?;
            """,
            (document_id,),
        ).fetchone()["cnt"]
        attempt_count = conn.execute(
            """
            SELECT COUNT(*) AS cnt
            FROM answer_attempts a
            JOIN questions q ON q.id = a.question_id
            JOIN learning_units lu ON lu.id = q.learning_unit_id
            WHERE lu.document_id = ?;
            """,
            (document_id,),
        ).fetchone()["cnt"]
        weakness_count = conn.execute(
            "SELECT COUNT(*) AS cnt FROM weakness_items WHERE document_id = ?;",
            (document_id,),
        ).fetchone()["cnt"]
        review_task_count = conn.execute(
            "SELECT COUNT(*) AS cnt FROM review_tasks WHERE document_id = ?;",
            (document_id,),
        ).fetchone()["cnt"]

    assert unit_titles == body["learningUnitTitles"]
    assert question_count == 0
    assert attempt_count == 0
    assert weakness_count == 0
    assert review_task_count == 0
    assert all("CHAIN_APPROX_SIMPLE" not in title for title in unit_titles)


def test_reprocess_does_not_change_other_documents() -> None:
    first_document_id = _upload_docx(
        "first.docx",
        "第一章 图像处理基础",
        "图像由像素组成。",
    )
    second_document_id = _upload_docx(
        "second.docx",
        "第二章 网络基础",
        "HTTP 与 DNS 都会出现在正文中。",
    )

    _generate_units(first_document_id)
    second_units = _generate_units(second_document_id)

    db_path = database.get_default_database_path()
    with database.get_connection(db_path) as conn:
        before_titles = [
            row["title"]
            for row in conn.execute(
                "SELECT title FROM learning_units WHERE document_id = ? ORDER BY id ASC;",
                (second_document_id,),
            ).fetchall()
        ]

    response = client.post(f"/api/documents/{first_document_id}/reprocess")

    assert response.status_code == 200
    with database.get_connection(db_path) as conn:
        after_titles = [
            row["title"]
            for row in conn.execute(
                "SELECT title FROM learning_units WHERE document_id = ? ORDER BY id ASC;",
                (second_document_id,),
            ).fetchall()
        ]

    assert before_titles == after_titles
    assert before_titles == [str(unit["title"]) for unit in second_units]


def test_reprocess_returns_clear_error_when_source_file_missing() -> None:
    document_id = _upload_docx(
        "missing-source.docx",
        "第三章 特征提取",
        "SIFT 特征点检测使用高斯差分金字塔。",
    )

    db_path = database.get_default_database_path()
    with database.get_connection(db_path) as conn:
        document_row = conn.execute(
            "SELECT file_path FROM documents WHERE id = ?;",
            (document_id,),
        ).fetchone()

    assert document_row is not None
    Path(document_row["file_path"]).unlink()

    response = client.post(f"/api/documents/{document_id}/reprocess")

    assert response.status_code == 409
    body = response.json()
    assert body["detail"]["code"] == "SOURCE_FILE_MISSING"
    assert "原始上传文件不存在" in body["detail"]["message"]
