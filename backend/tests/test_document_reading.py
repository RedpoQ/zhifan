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
from app.services import document_processor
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
    current = client.get(f"/api/documents/{document_id}/learning-units").json()["units"][0]
    new_body = client.get(f"/api/documents/{document_id}/learning-units/{current['id']}/reading").json()
    assert new_body["contentRevisionId"] == revised.content_revision_id
    assert "NEW REVISION ONLY" in new_body["blocks"][0]["text"]
