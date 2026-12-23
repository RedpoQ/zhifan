"""Slice 3B SYNTHETIC_REGRESSION: fixed four-format input, isolated real API."""
import hashlib
import json
from pathlib import Path

import fitz
import pytest
from docx import Document
from fastapi.testclient import TestClient
from pptx import Presentation
from pptx.oxml.xmlchemy import OxmlElement
from pptx.util import Inches

from app.main import app
from app.services.document_parsers import parse_pptx, parse_markdown, parse_docx
from app.services import document_processor, model_access
from app.services.learning_unit_service import generate_learning_units_for_document, save_learning_units
from app.storage import database

CODE = "def sample():\n    API_KEY = 'not-a-secret-test-value'\n\treturn lesson_chart.png  \n"


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    root = tmp_path / "data"
    monkeypatch.setattr(database, "get_default_data_dir", lambda: root)
    monkeypatch.setattr(database, "get_default_database_path", lambda: root / "index" / "zhifan.sqlite3")
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    return root


def fixed_input(tmp_path, suffix):
    path = tmp_path / ("reading." + suffix)
    if suffix == "md":
        # newline="\n" keeps the input bytes identical on every platform: the
        # parser preserves source line endings by design, so a text-mode write
        # on Windows (LF -> CRLF) would change the text under test, not the code.
        path.write_text("# Repeated\n\n" + "\n\n".join(f"paragraph-{i:02d}: " + "正文事实。" * 12 for i in range(40)) + "\n\n```python\n" + CODE * 100 + "```\n\n# Repeated\n\nDifferent topic.\n", encoding="utf-8", newline="\n")
    elif suffix == "docx":
        doc = Document()
        doc.add_heading("Reading chapter", 1)
        doc.add_paragraph("first paragraph\nsecond line")
        doc.add_paragraph("identical literal paragraph")
        doc.add_paragraph("identical literal paragraph")
        doc.add_paragraph(CODE)
        table = doc.add_table(rows=2, cols=2)
        for row, values in zip(table.rows, (("Name", "Value"), ("lesson_chart.png", "42"))):
            for cell, value in zip(row.cells, values):
                cell.text = value
        doc.save(path)
    elif suffix == "pdf":
        with fitz.open() as pdf:
            for i in range(2):
                page = pdf.new_page()
                page.insert_text((72, 72), f"Page {i + 1}\nFirst line\nSecond line\nlesson_chart.png")
            pdf.save(path)
    else:
        prs = Presentation()
        for i in range(2):
            slide = prs.slides.add_slide(prs.slide_layouts[6])
            frame = slide.shapes.add_textbox(Inches(1), Inches(1), Inches(7), Inches(3)).text_frame
            frame.text = f"Slide {i + 1}\n" + CODE
            item = frame.add_paragraph()
            item.text = "ordinary list item"
            item.level = 2  # Visual level must not invent literal whitespace.
            bullet = OxmlElement("a:buChar")
            bullet.set("char", "•")
            item._p.get_or_add_pPr().append(bullet)
            table = slide.shapes.add_table(2, 2, Inches(1), Inches(5), Inches(7), Inches(1)).table
            for row, values in zip(table.rows, (("Name", "Value"), ("file.png", "42"))):
                for cell, value in zip(row.cells, values):
                    cell.text = value
        prs.save(path)
    return path


def upload_and_units(client, path):
    db_path = database.get_default_database_path()
    if not db_path.exists():
        database.init_database(db_path)
    upload = client.post("/api/documents/upload", files={"file": (path.name, path.read_bytes(), "application/octet-stream")})
    assert upload.status_code == 200, upload.text
    document_id = upload.json()["documentId"]
    db = database.get_default_database_path()
    units = generate_learning_units_for_document(document_id, db_path=db, chunks_per_unit=100)
    save_learning_units(document_id, units, db_path=db)
    return document_id, units


@pytest.mark.parametrize("suffix", ["md", "docx", "pdf", "pptx"])
def test_real_api_full_body_no_key_no_writes(suffix, tmp_path):
    client = TestClient(app)
    path = fixed_input(tmp_path, suffix)
    document_id, units = upload_and_units(client, path)
    db = database.get_default_database_path()
    before = hashlib.sha256(db.read_bytes()).hexdigest()
    bodies = []
    for unit in units:
        response = client.get(f"/api/documents/{document_id}/learning-units/{unit.id}/reading")
        assert response.status_code == 200, response.text
        data = response.json()
        assert data["contentRevisionId"] == unit.content_revision_id
        assert data["status"] == ("RESOLVED" if suffix in ("md", "docx") else "PAGE_SCOPE")
        assert data["blocks"]
        bodies.append("\n".join(b["text"] for b in data["blocks"]))
        assert all(ref.chunkId in {c for b in data["blocks"] for c in b["chunkIds"]} for ref in unit.source_refs)
        if suffix in ("md", "docx"):
            assert all(b["locationType"] == "logical" and b["sources"] for b in data["blocks"])
            assert len({b["id"] for b in data["blocks"]}) == len(data["blocks"])
        else:
            assert [b["number"] for b in data["blocks"]] == [1, 2]
    assert hashlib.sha256(db.read_bytes()).hexdigest() == before
    joined = "\n".join(bodies)
    if suffix in ("docx", "pptx", "md"):
        assert CODE.rstrip("\n") in joined
    if suffix == "md":
        parsed = parse_markdown(path)
        assert joined == parsed.pages[0].text
        assert joined.count("paragraph-00:") == 1
        assert joined.count("def sample():") == 100
        assert len(joined) > 10000
    if suffix == "docx":
        assert joined == parse_docx(path).pages[0].text
        assert "Name | Value\nlesson_chart.png | 42" in joined
        assert joined.count("identical literal paragraph") == 2
    if suffix == "pptx":
        assert bodies[0] == "\n".join(p.text for p in parse_pptx(path).pages)
        assert "\nordinary list item" in joined and "\n    ordinary list item" not in joined
        assert "Name | Value\nfile.png | 42" in joined
    assert client.get(f"/api/documents/wrong/learning-units/{units[0].id}/reading").status_code == 404


def test_pptx_soft_break_and_whitespace_fixed_regression(tmp_path):
    prs = Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    frame = slide.shapes.add_textbox(0, 0, Inches(5), Inches(5)).text_frame
    frame.text = "    def f():\v\treturn x  \n\nordinary text"
    path = tmp_path / "soft.pptx"
    prs.save(path)
    assert parse_pptx(path).pages[0].text == "    def f():\n\treturn x  \n\nordinary text"


def test_missing_sidecar_fails_closed_and_revision_is_not_substituted(tmp_path):
    client = TestClient(app)
    path = fixed_input(tmp_path, "md")
    document_id, units = upload_and_units(client, path)
    db = database.get_default_database_path()
    with database.get_connection(db) as conn:
        doc = dict(conn.execute("SELECT * FROM documents WHERE id = ?", (document_id,)).fetchone())
    url = f"/api/documents/{document_id}/learning-units/{units[0].id}/reading"
    directory = Path(doc["file_path"]).parent
    meta_path = directory / "metadata.json"
    metadata = json.loads(meta_path.read_text(encoding="utf-8"))
    metadata["contentRevisionId"] = "unrelated_revision"
    meta_path.write_text(json.dumps(metadata), encoding="utf-8", newline="\n")
    result = client.get(url).json()
    assert result["status"] == "UNLOCATABLE" and result["blocks"] == []
    assert result["contentRevisionId"] == units[0].content_revision_id


@pytest.mark.parametrize("metadata", [None, [], "null_title"])
def test_malformed_metadata_returns_unlocatable_not_server_error(metadata, tmp_path):
    client = TestClient(app)
    document_id, units = upload_and_units(client, fixed_input(tmp_path, "docx"))
    with database.get_connection(database.get_default_database_path()) as conn:
        source = Path(conn.execute("SELECT file_path FROM documents WHERE id = ?", (document_id,)).fetchone()[0])
    metadata_path = source.parent / "metadata.json"
    if metadata == "null_title":
        metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
        metadata["title"] = None
    metadata_path.write_text(json.dumps(metadata), encoding="utf-8", newline="\n")
    response = client.get(f"/api/documents/{document_id}/learning-units/{units[0].id}/reading")
    assert response.status_code == 200
    assert response.json()["status"] == "UNLOCATABLE"
    assert response.json()["blocks"] == []


def test_blank_pdf_upload_is_explicit_failure(tmp_path):
    path = tmp_path / "blank.pdf"
    with fitz.open() as pdf:
        pdf.new_page()
        pdf.save(path)
    response = TestClient(app).post("/api/documents/upload", files={"file": (path.name, path.read_bytes(), "application/pdf")})
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "NO_TEXT_EXTRACTED"


@pytest.mark.parametrize("damage", ["extra_tail", "missing_chunk", "missing_page", "table_separator", "missing_table_atom"])
def test_incomplete_persisted_content_never_silently_dropped(damage, tmp_path):
    client = TestClient(app)
    path = fixed_input(tmp_path, "pdf" if damage == "missing_page" else "docx")
    document_id, units = upload_and_units(client, path)
    with database.get_connection(database.get_default_database_path()) as conn:
        source = Path(conn.execute("SELECT file_path FROM documents WHERE id = ?", (document_id,)).fetchone()[0])
    sidecar = source.parent / ("pages.jsonl" if damage == "missing_page" else "chunks.jsonl")
    rows = [json.loads(line) for line in sidecar.read_text(encoding="utf-8").splitlines()]
    if damage == "extra_tail":
        rows[0]["content"] += "unattributed tail must not be silently dropped"
    elif damage in ("table_separator", "missing_table_atom"):
        table_row = next(row for row in rows if "Name | Value" in row["content"])
        if damage == "table_separator":
            # Atom quotes/hashes still resolve; the text BETWEEN cells must not
            # become arbitrary unattributed content in the full-body response.
            table_row["content"] = table_row["content"].replace("Name | Value", "Name ? Value")
        else:
            table_row["sourceSegments"] = [s for s in table_row["sourceSegments"]
                                           if not (s["locator"].get("rowOrdinal") == 1
                                                   and s["locator"].get("cellOrdinal") == 2)]
    else:
        rows.pop(0)
    sidecar.write_text("\n".join(json.dumps(row) for row in rows) + "\n", encoding="utf-8", newline="\n")
    result = client.get(f"/api/documents/{document_id}/learning-units/{units[0].id}/reading").json()
    assert result["status"] == "UNLOCATABLE"
    assert result["blocks"] == []


def test_docx_table_blank_cells_and_multiline_paragraphs(tmp_path):
    path = tmp_path / "blank-cells.docx"
    doc = Document()
    table = doc.add_table(rows=2, cols=2)
    table.cell(0, 1).text = "value"
    table.cell(0, 1).add_paragraph("    code\n\tline  ")
    table.cell(1, 0).text = "next row"
    doc.save(path)
    client = TestClient(app)
    document_id, units = upload_and_units(client, path)
    result = client.get(f"/api/documents/{document_id}/learning-units/{units[0].id}/reading").json()
    assert result["status"] == "RESOLVED"
    assert result["blocks"][0]["text"] == parse_docx(path).pages[0].text
    assert result["blocks"][0]["text"] == " | value\n    code\n\tline  \nnext row | "


@pytest.mark.parametrize("suffix", ["pdf", "pptx"])
def test_retained_page_revision_does_not_read_replacement_source(suffix, tmp_path, isolated):
    client = TestClient(app)
    document_id, units = upload_and_units(client, fixed_input(tmp_path, suffix))
    url = f"/api/documents/{document_id}/learning-units/{units[0].id}/reading"
    original = client.get(url).json()
    db = database.get_default_database_path()
    with database.get_connection(db) as conn:
        source = Path(conn.execute("SELECT file_path FROM documents WHERE id = ?", (document_id,)).fetchone()[0])
    if suffix == "pdf":
        with fitz.open() as pdf:
            pdf.new_page().insert_text((72, 72), "NEW REVISION ONLY")
            pdf.save(source)
    else:
        prs = Presentation()
        slide = prs.slides.add_slide(prs.slide_layouts[6])
        slide.shapes.add_textbox(0, 0, Inches(5), Inches(5)).text_frame.text = "NEW REVISION ONLY"
        prs.save(source)
    revised = document_processor.reprocess_document(document_id, db_path=db, data_dir=isolated)
    assert revised.error_message is None
    assert revised.content_revision_id != original["contentRevisionId"]
    fingerprint = hashlib.sha256(db.read_bytes()).hexdigest()
    assert client.get(url).json() == original
    assert hashlib.sha256(db.read_bytes()).hexdigest() == fingerprint
    # #414: a reprocess no longer regenerates chapters, so the rebuilt text is read
    # through the material's own structure. The chapter above still reads the text it
    # was built from, from the retained revision.
    outline = client.get(f"/api/documents/{document_id}/teaching-outline").json()
    section = outline["sections"][0]
    new_body = client.get(
        f"/api/documents/{document_id}/reading", params={"section": section["key"]}
    ).json()
    assert new_body["contentRevisionId"] == revised.content_revision_id
    assert "NEW REVISION ONLY" in new_body["blocks"][0]["text"]


# --- Issue #387: the material's own structure is readable before any teaching ---

SHORT_MARKDOWN = (
    "## 一、分层模型\n\n"
    "网络分层把通信问题拆成若干可独立演进的层。每一层只依赖下一层提供的服务。\n\n"
    "分层模型让每一层只关心自己提供的服务与下一层的接口。\n\n"
    "## 二、拥塞控制\n\n"
    "拥塞控制关注网络整体负载，流量控制关注接收方缓冲。\n"
)


def upload_short_markdown(client, tmp_path) -> str:
    database.init_database(database.get_default_database_path())
    path = tmp_path / "short.md"
    path.write_text(SHORT_MARKDOWN, encoding="utf-8", newline="\n")
    upload = client.post(
        "/api/documents/upload",
        files={"file": (path.name, path.read_bytes(), "text/markdown")},
    )
    assert upload.status_code == 200, upload.text
    return upload.json()["documentId"]


def table_counts(db) -> dict[str, int]:
    with database.get_connection(db) as conn:
        return {
            table: conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            for table in ("chunks", "learning_units", "study_threads", "wrong_questions")
        }


def current_revision(db, document_id: str) -> str | None:
    with database.get_connection(db) as conn:
        row = conn.execute(
            "SELECT current_content_revision_id FROM documents WHERE id = ?", (document_id,)
        ).fetchone()
    return row[0]


def test_document_section_is_readable_before_any_teaching_organization(tmp_path, monkeypatch):
    """#387: import only produces material; its own anchors already read.

    The contract under test is DEF-07 §1 / PRD A-02: reading is deterministic, so
    a document that has chunks but no learning unit must still answer with the
    exact persisted text of one structural section, and the read must not write.
    """
    client = TestClient(app)
    document_id = upload_short_markdown(client, tmp_path)
    db = database.get_default_database_path()

    units = client.get(f"/api/documents/{document_id}/learning-units").json()
    assert units["units"] == [] and units["total"] == 0
    outline = client.get(f"/api/documents/{document_id}/teaching-outline").json()
    assert outline["organizedChunkCount"] == 0
    assert outline["totalChunkCount"] >= 2
    assert len(outline["sections"]) >= 2
    section = outline["sections"][0]
    assert section["unitIds"] == []

    before = table_counts(db)
    assert before["learning_units"] == 0
    assert before["study_threads"] == 0 and before["wrong_questions"] == 0
    fingerprint = hashlib.sha256(db.read_bytes()).hexdigest()

    def _forbid_model():
        raise AssertionError("阅读路径不得解析或调用模型")

    monkeypatch.setattr(model_access, "require_client", _forbid_model)
    monkeypatch.setattr(model_access, "resolve", _forbid_model)

    response = client.get(f"/api/documents/{document_id}/reading", params={"section": section["key"]})
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["status"] == "RESOLVED"
    assert data["sectionKey"] == section["key"]
    assert data["sectionTitle"] == section["title"]
    assert data["contentRevisionId"] == current_revision(db, document_id)
    assert data["blocks"], data
    body = "\n".join(block["text"] for block in data["blocks"])
    assert "网络分层把通信问题拆成若干可独立演进的层。" in body
    # 来源与版本身份来自持久化结构，不由服务端重新推算。
    assert all(block["sources"] for block in data["blocks"])
    assert {cid for block in data["blocks"] for cid in block["chunkIds"]} == set(section["chunkIds"])

    # 只读一个区间：别的区间正文不会混进来。
    other = outline["sections"][1]
    other_data = client.get(
        f"/api/documents/{document_id}/reading", params={"section": other["key"]}
    ).json()
    other_body = "\n".join(block["text"] for block in other_data["blocks"])
    assert other_data["contentRevisionId"] == current_revision(db, document_id)
    assert {cid for block in other_data["blocks"] for cid in block["chunkIds"]} == set(other["chunkIds"])
    assert other_body and other_body != body

    after = table_counts(db)
    assert after == before
    assert hashlib.sha256(db.read_bytes()).hexdigest() == fingerprint


@pytest.mark.parametrize("anchor", ["不存在的章节", "__run-9999"])
def test_unknown_section_anchor_is_rejected_without_reading(tmp_path, anchor):
    """An anchor that is not one of this document's current sections is not read."""

    client = TestClient(app)
    document_id = upload_short_markdown(client, tmp_path)
    response = client.get(f"/api/documents/{document_id}/reading", params={"section": anchor})
    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "READING_ANCHOR_NOT_FOUND"
    missing_document = client.get("/api/documents/wrong/reading", params={"section": anchor})
    assert missing_document.status_code == 404
    assert missing_document.json()["detail"]["code"] == "READING_ANCHOR_NOT_FOUND"
    assert client.get(f"/api/documents/{document_id}/reading").status_code == 422


def test_one_retained_revision_is_parsed_once_per_read(tmp_path, monkeypatch):
    """N retained units of one revision must not parse the sidecar N times.

    Re-parsing a document keeps its old units pointing at one revision directory.
    Checking readability per unit used to read `metadata.json` and parse the whole
    `chunks.jsonl` again for every unit of that revision.
    """
    from app.services import document_reading as reading

    directory = tmp_path / "rev-1"
    directory.mkdir()
    (directory / "metadata.json").write_text(
        json.dumps({"title": "资料", "fileName": "a.md"}), encoding="utf-8"
    )
    rows = [
        {
            "id": chunk_id,
            "documentId": "doc-1",
            "contentRevisionId": "rev-1",
            "content": text,
            "section": None,
        }
        for chunk_id, text in (("c1", "abc"), ("c2", "def"))
    ]
    (directory / "chunks.jsonl").write_text(
        "\n".join(json.dumps(row, ensure_ascii=False) for row in rows) + "\n",
        encoding="utf-8",
    )
    parsed_revisions: list[str] = []

    def directory_for(_document_id, revision, _file_path):
        parsed_revisions.append(revision)
        return directory

    monkeypatch.setattr(reading, "_revision_sidecar_directory", directory_for)
    monkeypatch.setattr(
        reading,
        "get_chunk_sources",
        lambda _document_id, _revision, chunk_id, **_kwargs: {
            "status": "RESOLVED",
            "sources": [
                {
                    "blockId": f"block-{chunk_id}",
                    "chunkCharRange": [0, 3],
                    "blockCharRange": [0, 3],
                    "locator": {"format": "md", "chunkId": chunk_id},
                    "quoteSha256": chunk_id,
                }
            ],
        },
    )
    cache: dict = {}

    refs = json.dumps([{"chunkId": "c1"}])
    assert reading.revision_blocks_are_readable(
        "doc-1", "rev-1", refs, "/a.md", tmp_path, cache
    )
    (directory / "chunks.jsonl").unlink()
    assert reading.revision_blocks_are_readable(
        "doc-1", "rev-1", json.dumps([{"chunkId": "c2"}]), "/a.md", tmp_path, cache
    )

    assert parsed_revisions == ["rev-1"]
    missing = json.dumps([{"chunkId": "missing"}])
    assert not reading.revision_blocks_are_readable(
        "doc-1", "rev-1", missing, "/a.md", tmp_path, cache
    )
    assert parsed_revisions == ["rev-1"]


def test_one_retained_page_revision_is_parsed_once_per_read(tmp_path, monkeypatch):
    """The page formats share the same one-parse-per-revision rule as the text."""
    from app.services import document_reading as reading

    directory = tmp_path / "rev-2"
    directory.mkdir()
    (directory / "metadata.json").write_text(
        json.dumps({"title": "资料", "fileName": "a.pdf"}), encoding="utf-8"
    )
    rows = [
        {
            "id": chunk_id,
            "documentId": "doc-2",
            "contentRevisionId": "rev-2",
            "content": text,
            "section": None,
            "pageStart": page,
            "pageEnd": page,
        }
        for chunk_id, text, page in (("c1", "第一页", 1), ("c2", "第二页", 2))
    ]
    (directory / "chunks.jsonl").write_text(
        "\n".join(json.dumps(row, ensure_ascii=False) for row in rows) + "\n",
        encoding="utf-8",
    )
    pages = [
        {"id": f"page-{page}", "documentId": "doc-2", "pageNumber": page, "text": text}
        for page, text in ((1, "第一页"), (2, "第二页"))
    ]
    (directory / "pages.jsonl").write_text(
        "\n".join(json.dumps(page, ensure_ascii=False) for page in pages) + "\n",
        encoding="utf-8",
    )
    parsed_revisions: list[str] = []

    def directory_for(_document_id, revision, _file_path):
        parsed_revisions.append(revision)
        return directory

    monkeypatch.setattr(reading, "_revision_sidecar_directory", directory_for)
    cache: dict = {}

    assert reading.revision_blocks_are_readable(
        "doc-2", "rev-2", json.dumps([{"chunkId": "c1"}]), "/a.pdf", tmp_path, cache
    )
    (directory / "pages.jsonl").unlink()
    assert reading.revision_blocks_are_readable(
        "doc-2", "rev-2", json.dumps([{"chunkId": "c2"}]), "/a.pdf", tmp_path, cache
    )

    assert parsed_revisions == ["rev-2"]
