"""Approved Slice 3A: fixed Phase 2 regressions + temporary revision/history data."""
import hashlib
import json
from pathlib import Path

import pytest

from tests.model_support import use_stub_model
from docx import Document
from docx.enum.style import WD_STYLE_TYPE
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from fastapi.testclient import TestClient

from app.main import app
from app.services import document_processor, question_service
from app.services.document_parsers import ParseError, parse_docx, parse_markdown
from app.services.learning_unit_service import generate_learning_units_for_document
from app.services.source_traceability import get_chunk_sources
from app.services.text_chunker import chunk_pages
from app.storage import database

FIXTURES = Path(__file__).parent / "fixtures" / "source-fidelity"
NAMES = ("SR-ZF-B01-DOCX-001", "SR-ZF-B02-DOCX-001", "SR-ZF-B02-MD-001")


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    root = tmp_path / "data"
    monkeypatch.setattr(database, "get_default_data_dir", lambda: root)
    monkeypatch.setattr(database, "get_default_database_path", lambda: root / "index" / "zhifan.sqlite3")
    use_stub_model(monkeypatch)
    database.init_database(database.get_default_database_path())
    return root


def _parse(name):
    directory = FIXTURES / name
    path = next(directory.glob("input.*"))
    parser = parse_docx if path.suffix == ".docx" else parse_markdown
    return path, parser(path), json.loads((directory / "expected.json").read_text(encoding="utf-8"))


def test_frozen_fixtures_are_byte_identical():
    for path, expected in json.loads((FIXTURES / "SHA256.json").read_text(encoding="utf-8")).items():
        assert hashlib.sha256((FIXTURES / path).read_bytes()).hexdigest() == expected


@pytest.mark.parametrize("name", NAMES)
def test_frozen_facts_code_and_heading_ownership(name):
    path, parsed, expected = _parse(name)
    chunks = chunk_pages(parsed.pages, headings=parsed.headings, blocks=parsed.blocks)
    assert parsed.sourceSha256 == hashlib.sha256(path.read_bytes()).hexdigest()
    assert parsed.blocks and chunks
    if "code_lines" in expected:
        # Compare full lines without stripping, truncation or regex normalization.
        actual = [line for block in parsed.blocks for line in block.text.splitlines()]
        selected = [line for line in actual if line in expected["code_lines"]]
        assert selected == expected["code_lines"]
        for line in expected["code_lines"]:
            assert any(line in chunk.content.splitlines() for chunk in chunks)
        # Separate DOCX paragraphs represent consecutive code lines, not
        # invented blank lines between every statement.
        assert "\n".join(expected["code_lines"]) in parsed.pages[0].text
        for identifier in expected["critical_identifiers"]:
            assert identifier in parsed.pages[0].text
        assert "第一步：使用 matplotlib.pyplot。" in parsed.pages[0].text
        assert "第二步：保存 lesson_chart.png，不静默截断限定条件。" in parsed.pages[0].text
    else:
        assert len(parsed.headings) == 5
        for item in expected["ordered_blocks"]:
            if item.get("text"):
                assert any(b.text == item["text"] for b in parsed.blocks)
            elif item["kind"] == "table":
                assert any(b.text == "\n".join(" | ".join(row) for row in item["cells"]) for b in parsed.blocks)
        repeated = [b for b in parsed.blocks if b.text == "重复标题"]
        assert len(repeated) == 2 and repeated[0].section != repeated[1].section
        assert [p["text"] for p in repeated[0].sources[0]["headingPath"]] == ["VIS 可视化", "重复标题"]
        assert [p["text"] for p in repeated[1].sources[0]["headingPath"]] == ["OPS 运维", "重复标题"]
    for chunk in chunks:
        if "VIS" in (chunk.section or ""):
            assert "service_restart_identifier" not in chunk.content
            assert "LRN 先写下" not in chunk.content
        if "OPS" in (chunk.section or ""):
            assert "lesson_chart.png" not in chunk.content
        for source in chunk.sourceSegments:
            assert source["locator"]["format"] in ("docx", "markdown")
            assert "page" not in source["locator"]


@pytest.mark.parametrize("name", NAMES)
def test_persisted_raw_source_backtracking_and_lu_boundaries(name, isolated):
    path, _, _ = _parse(name)
    db = database.get_default_database_path()
    result = document_processor.process_document(path, db_path=db, data_dir=isolated)
    assert result.status == "ready", result.error_message
    units = generate_learning_units_for_document(result.document_id, db_path=db, chunks_per_unit=100)
    # Deliberately high grouping factor must never override section ownership.
    with database.get_connection(db) as conn:
        revision = conn.execute("SELECT current_content_revision_id FROM documents WHERE id = ?", (result.document_id,)).fetchone()[0]
        chunks = {row["id"]: dict(row) for row in conn.execute("SELECT * FROM chunks")}
    for unit in units:
        assert len({chunks[ref.chunkId]["section"] for ref in unit.source_refs}) == 1
        for ref in unit.source_refs:
            resolved = get_chunk_sources(result.document_id, revision, ref.chunkId, db_path=db)
            assert resolved["status"] == "RESOLVED"
            for source in resolved["sources"]:
                assert source["documentId"] == result.document_id
                assert source["contentRevisionId"] == revision
                assert source["quoteSha256"] == hashlib.sha256(source["quote"].encode()).hexdigest()
    # No page-based dedup: every chunk contributes a link, including same-page chunks.
    assert {ref.chunkId for unit in units for ref in unit.source_refs} == set(chunks)


@pytest.mark.parametrize("newline", ["\n", "\r\n", "\r"])
def test_markdown_raw_newlines_code_symbols_and_setext(newline, tmp_path, isolated):
    path = tmp_path / "newlines.md"
    code = newline.join(["def f():", "    value = '<a>_x_**y** lesson_chart.png'", "", "    return value"]) + newline
    raw = newline.join(["主章", "====", "", "~~~python"]) + newline + code + newline.join(["~~~", "", "## 子章", "", "正文。"])
    path.write_bytes(raw.encode())
    parsed = parse_markdown(path)
    assert any(b.text == code for b in parsed.blocks)
    assert [t for _, t in parsed.headings] == ["主章", "子章"]
    result = document_processor.process_document(path, db_path=database.get_default_database_path(), data_dir=isolated)
    assert result.status == "ready"
    units = generate_learning_units_for_document(result.document_id, db_path=database.get_default_database_path())
    for unit in units:
        for ref in unit.source_refs:
            resolved = get_chunk_sources(result.document_id, unit.content_revision_id, ref.chunkId, db_path=database.get_default_database_path())
            assert resolved["status"] == "RESOLVED"
            for source in resolved["sources"]:
                if source["locator"]["format"] == "markdown":
                    a, b = source["locator"]["byteRange"]
                    assert path.read_bytes()[a:b].decode() == source["quote"]


def test_atomic_oversize_and_no_cross_section_overlap(tmp_path):
    path = tmp_path / "long.md"
    code = "    " + "technical_identifier_" * 200 + "\n"
    path.write_text("# A\n\n```\n" + code + "```\n\n# B\n\nother topic", encoding="utf-8", newline="\n")
    parsed = parse_markdown(path)
    chunks = chunk_pages(parsed.pages, chunk_size=50, chunk_overlap=20, blocks=parsed.blocks)
    assert any(c.content == code and c.tokenCount > 50 for c in chunks)
    assert all(not ("technical_identifier_" in c.content and "other topic" in c.content) for c in chunks)


def test_docx_tabs_breaks_style_inheritance_and_repeated_siblings(tmp_path):
    path = tmp_path / "literal.docx"
    doc = Document()
    style = doc.styles.add_style("My subsection", WD_STYLE_TYPE.PARAGRAPH)
    style.base_style = doc.styles["Heading 3"]
    doc.add_heading("父章", 1)
    for _ in range(2):
        doc.add_paragraph("重复小节", style=style)
        doc.add_paragraph("\tdef f():\n    return lesson_chart.png  ")
    doc.save(path)
    parsed = parse_docx(path)
    repeats = [b for b in parsed.blocks if b.text == "重复小节"]
    # A repeated identical heading path is told apart by an occurrence marker, not
    # by the internal locator (which stays in `headingPath[].sourcePosition`).
    assert repeats[0].section == "父章 / 重复小节"
    assert repeats[1].section == "父章 / 重复小节（2）"
    assert repeats[0].sources[0]["headingPath"][-1]["sourcePosition"] != repeats[1].sources[0]["headingPath"][-1]["sourcePosition"]
    assert repeats[0].sources[0]["headingPath"][-1]["level"] == 3
    assert sum(b.text == "\tdef f():\n    return lesson_chart.png  " for b in parsed.blocks) == 2


@pytest.mark.parametrize("kind", ["revision", "drawing", "merged_table", "math"])
def test_unsupported_docx_is_explicit_not_silent(kind, tmp_path):
    doc = Document()
    paragraph = doc.add_paragraph("正文")
    if kind == "merged_table":
        table = doc.add_table(rows=1, cols=2)
        table.cell(0, 0).merge(table.cell(0, 1)).text = "无法验收的合并布局"
    else:
        tag = {"revision": "w:ins", "drawing": "w:drawing", "math": "m:oMath"}[kind]
        paragraph._p.append(OxmlElement(tag))
    path = tmp_path / "unsupported.docx"
    doc.save(path)
    with pytest.raises(ParseError, match="无法可靠保真"):
        parse_docx(path)


@pytest.mark.parametrize("suffix", ["md", "docx"])
def test_reprocess_changes_only_current_revision_not_frozen_history(suffix, tmp_path, isolated):
    path = tmp_path / ("history." + suffix)
    text = "主动回忆是指学习者在没有提示的情况下尝试提取知识。主动回忆帮助识别遗漏并强化记忆。"
    if suffix == "md":
        path.write_text("# 主动回忆\n\n" + text, encoding="utf-8", newline="\n")
    else:
        doc = Document()
        doc.add_heading("主动回忆", 1)
        doc.add_paragraph(text)
        doc.save(path)
    client = TestClient(app)
    response = client.post("/api/documents/upload", files={"file": (path.name, path.read_bytes(), "application/octet-stream")})
    assert response.status_code == 200, response.text
    document_id = response.json()["documentId"]
    lu = client.post(f"/api/documents/{document_id}/generate-learning-units").json()["units"][0]["id"]
    generated = client.post(f"/api/learning-units/{lu}/generate-questions")
    assert generated.status_code == 200, generated.text
    q = generated.json()["questions"][0]["id"]
    assert client.post(f"/api/questions/{q}/answer", json={"answer": "无关回答"}).status_code == 200
    db = database.get_default_database_path()
    tables = ("learning_units", "questions", "answer_attempts", "review_tasks")
    with database.get_connection(db) as conn:
        before = {table: [dict(r) for r in conn.execute(f"SELECT * FROM {table}")] for table in tables}
        document = dict(conn.execute("SELECT * FROM documents WHERE id = ?", (document_id,)).fetchone())
    old_revision = document["current_content_revision_id"]
    old_chunk = json.loads(before["learning_units"][0]["source_refs_json"])[0]["chunkId"]
    original_source = get_chunk_sources(document_id, old_revision, old_chunk, db_path=db)
    assert original_source["status"] == "RESOLVED"
    reading_url = f"/api/documents/{document_id}/learning-units/{lu}/reading"
    original_reading = client.get(reading_url).json()
    assert original_reading["status"] == "RESOLVED"
    # Simulate a changed uploaded file, in isolated data only.
    source = Path(document["file_path"])
    if suffix == "md":
        source.write_text("# 新主题\n\n新版本只讨论另外一个主题。", encoding="utf-8", newline="\n")
    else:
        doc = Document()
        doc.add_heading("新主题", 1)
        doc.add_paragraph("新版本只讨论另外一个主题。")
        doc.save(source)
    result = document_processor.reprocess_document(document_id, db_path=db, data_dir=isolated)
    assert result.error_message is None
    assert result.content_revision_id != old_revision
    with database.get_connection(db) as conn:
        for table in tables:
            old_ids = {row["id"] for row in before[table]}
            assert [dict(r) for r in conn.execute(f"SELECT * FROM {table}") if r["id"] in old_ids] == before[table]
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    # Frozen original bytes/locations survive replacing current chunks/source.
    db_hash = hashlib.sha256(db.read_bytes()).hexdigest()
    assert get_chunk_sources(document_id, old_revision, old_chunk, db_path=db) == original_source
    assert client.get(reading_url).json() == original_reading
    assert hashlib.sha256(db.read_bytes()).hexdigest() == db_hash
    assert get_chunk_sources(document_id, result.content_revision_id, old_chunk, db_path=db)["status"] == "UNLOCATABLE"
    current_units = generate_learning_units_for_document(document_id, db_path=db)
    for unit in current_units:
        for ref in unit.source_refs:
            assert get_chunk_sources(document_id, result.content_revision_id, ref.chunkId, db_path=db)["status"] == "RESOLVED"
    assert client.post(f"/api/questions/{q}/answer", json={"answer": "不能续答"}).status_code == 409
    evidence = Path(document["file_path"]).parent / ("source-evidence." + suffix)
    evidence.write_bytes(b"tampered")
    assert get_chunk_sources(document_id, old_revision, old_chunk, db_path=db)["status"] == "UNLOCATABLE"
    assert client.get(reading_url).json()["status"] == "UNLOCATABLE"


def test_docx_special_hyphens_are_not_silently_dropped(tmp_path):
    doc = Document()
    run = doc.add_paragraph().add_run("technical")
    run._r.append(OxmlElement("w:noBreakHyphen"))
    run._r.append(OxmlElement("w:softHyphen"))
    run.add_text("identifier")
    path = tmp_path / "hyphens.docx"
    doc.save(path)
    parsed = parse_docx(path)
    assert parsed.blocks[0].text == "technical\u2011\u00adidentifier"


def test_docx_explicit_body_outline_overrides_heading_style(tmp_path):
    doc = Document()
    doc.add_heading("父章节", 1)
    paragraph = doc.add_heading("不是标题的正文", 2)
    outline = OxmlElement("w:outlineLvl")
    outline.set(qn("w:val"), "9")
    paragraph._p.get_or_add_pPr().append(outline)
    path = tmp_path / "outline.docx"
    doc.save(path)
    parsed = parse_docx(path)
    assert parsed.headings == [(0, "父章节")]
    assert parsed.blocks[-1].sources[0]["headingPath"][-1]["text"] == "父章节"


def test_docx_preserves_blank_code_paragraphs_and_numbers(tmp_path):
    doc = Document()
    lines = ["def f():", "    value = 3", "", "    return value", "3"]
    for line in lines:
        doc.add_paragraph(line)
    path = tmp_path / "blank-code.docx"
    doc.save(path)
    parsed = parse_docx(path)
    chunks = chunk_pages(parsed.pages, blocks=parsed.blocks)
    assert parsed.pages[0].text == "\n".join(lines)
    assert chunks[0].content == parsed.pages[0].text


@pytest.mark.parametrize("corruption", ["lines", "bytes", "legacy", "shape"])
def test_locator_metadata_corruption_and_missing_legacy_fails_closed(corruption, tmp_path, isolated):
    path = tmp_path / "duplicates.md"
    path.write_text("# 标题\n\n重复内容\n\n重复内容\n", encoding="utf-8", newline="\n")
    db = database.get_default_database_path()
    result = document_processor.process_document(path, db_path=db, data_dir=isolated)
    units = generate_learning_units_for_document(result.document_id, db_path=db)
    revision = units[0].content_revision_id
    chunk_id = units[0].source_refs[0].chunkId
    directory = isolated / "documents" / result.document_id
    assert get_chunk_sources(result.document_id, revision, chunk_id, db_path=db)["status"] == "RESOLVED"
    if corruption == "shape":
        (directory / "metadata.json").write_text("[]", encoding="utf-8", newline="\n")
    elif corruption == "legacy":
        metadata = json.loads((directory / "metadata.json").read_text(encoding="utf-8"))
        metadata.pop("sourceEvidenceFile")
        (directory / "metadata.json").write_text(json.dumps(metadata), encoding="utf-8", newline="\n")
    else:
        rows = [json.loads(line) for line in (directory / "chunks.jsonl").read_text(encoding="utf-8").splitlines()]
        duplicates = [s for s in rows[0]["sourceSegments"] if "重复内容" in s["quote"]]
        assert len(duplicates) == 2
        if corruption == "lines":
            duplicates[0]["locator"]["lines1BasedHalfOpen"] = duplicates[1]["locator"]["lines1BasedHalfOpen"]
        else:
            # Identical text at another byte offset must not count as alignment.
            duplicates[0]["locator"]["byteRange"] = duplicates[1]["locator"]["byteRange"]
        (directory / "chunks.jsonl").write_text("\n".join(json.dumps(row) for row in rows) + "\n", encoding="utf-8", newline="\n")
    assert get_chunk_sources(result.document_id, revision, chunk_id, db_path=db)["status"] == "UNLOCATABLE"


@pytest.mark.parametrize(("raw", "display"), [
    ("![保留 **Revision** 与 `Instrument Snapshot`](diagram.png)\n",
     "保留 Revision 与 Instrument Snapshot (diagram.png)"),
    ("[参考资料](https://example.com/guide?id=42#history)\n",
     "参考资料 (https://example.com/guide?id=42#history)"),
    ("[参考资料][guide]\n\n[guide]: https://example.com/revision\n",
     "参考资料 (https://example.com/revision)"),
    ("[![图表说明](diagram.png)](https://example.com/chart)\n",
     "图表说明 (diagram.png) (https://example.com/chart)"),
])
def test_markdown_inline_facts_preserved_with_original_source(raw, display, tmp_path, isolated):
    path = tmp_path / "inline.md"
    path.write_bytes(raw.encode("utf-8"))
    parsed = parse_markdown(path)
    assert parsed.pages[0].text == display
    assert parsed.sourceSha256 == hashlib.sha256(path.read_bytes()).hexdigest()
    db = database.get_default_database_path()
    result = document_processor.process_document(path, db_path=db, data_dir=isolated)
    assert result.status == "ready", result.error_message
    unit = generate_learning_units_for_document(result.document_id, db_path=db)[0]
    resolved = get_chunk_sources(result.document_id, unit.content_revision_id, unit.source_refs[0].chunkId, db_path=db)
    assert resolved["status"] == "RESOLVED"
    source = resolved["sources"][0]
    start, end = source["locator"]["byteRange"]
    assert path.read_bytes()[start:end].decode("utf-8") == source["quote"]
    assert source["quoteSha256"] == hashlib.sha256(source["quote"].encode("utf-8")).hexdigest()
    assert source["locator"]["lines1BasedHalfOpen"] == [1, 2]
    assert source["textRelation"] == "derived_from_source_span"
    assert source["displaySha256"] == hashlib.sha256(display.encode("utf-8")).hexdigest()
    assert source["quote"] != display  # Derived text need not equal original bytes.
    with database.get_connection(db) as conn:
        content = conn.execute("SELECT content FROM chunks WHERE id = ?", (unit.source_refs[0].chunkId,)).fetchone()[0]
    assert content == display


@pytest.mark.parametrize("corruption", ["wrong_range", "wrong_content", "missing_hash", "wrong_quote", "unknown_relation"])
def test_derived_display_consistency_rejects_corruption(corruption, tmp_path, isolated):
    path = tmp_path / "derived.md"
    path.write_text("**alpha**\n\n**bravo**\n", encoding="utf-8", newline="\n")
    db = database.get_default_database_path()
    result = document_processor.process_document(path, db_path=db, data_dir=isolated)
    unit = generate_learning_units_for_document(result.document_id, db_path=db)[0]
    chunk_id = unit.source_refs[0].chunkId
    revision = unit.content_revision_id
    assert get_chunk_sources(result.document_id, revision, chunk_id, db_path=db)["status"] == "RESOLVED"
    sidecar = isolated / "documents" / result.document_id / "chunks.jsonl"
    rows = [json.loads(line) for line in sidecar.read_text(encoding="utf-8").splitlines()]
    row = next(row for row in rows if row["id"] == chunk_id)
    first, second = row["sourceSegments"]
    assert first["textRelation"] == second["textRelation"] == "derived_from_source_span"
    assert first["quote"] == "**alpha**\n"
    start, end = first["chunkCharRange"]
    assert row["content"][start:end] == "alpha" != first["quote"]
    if corruption == "wrong_range":
        # In bounds and the same length, but points to another displayed fact.
        first["chunkCharRange"] = second["chunkCharRange"]
    elif corruption == "wrong_content":
        row["content"] = row["content"].replace("alpha", "ALPHA")
    elif corruption == "missing_hash":
        first.pop("displaySha256", None)
    elif corruption == "unknown_relation":
        first["textRelation"] = "unknown"
    else:
        # Matching stored quote/hash is not sufficient: raw bytes must agree too.
        first["quote"] = "**wrong**\n"
        first["quoteSha256"] = hashlib.sha256(first["quote"].encode("utf-8")).hexdigest()
    sidecar.write_text("\n".join(json.dumps(row) for row in rows) + "\n", encoding="utf-8", newline="\n")
    db_hash = hashlib.sha256(db.read_bytes()).hexdigest()
    sidecar_hash = hashlib.sha256(sidecar.read_bytes()).hexdigest()
    resolved = get_chunk_sources(result.document_id, revision, chunk_id, db_path=db)
    assert resolved["status"] == "UNLOCATABLE"
    assert hashlib.sha256(db.read_bytes()).hexdigest() == db_hash
    assert hashlib.sha256(sidecar.read_bytes()).hexdigest() == sidecar_hash


def test_source_changed_between_parse_and_publish_fails_closed(tmp_path, isolated):
    from app.services.document_ingestion import ingest_parsed_document
    path = tmp_path / "race.md"
    path.write_text("# 原文\n\n原始事实", encoding="utf-8", newline="\n")
    parsed = parse_markdown(path)
    path.write_text("# 改写\n\n不同事实", encoding="utf-8", newline="\n")
    with pytest.raises(ParseError, match="发生变化"):
        ingest_parsed_document(parsed, path, db_path=database.get_default_database_path(), data_dir=isolated)
    with database.get_connection(database.get_default_database_path()) as conn:
        assert conn.execute("SELECT COUNT(*) FROM documents").fetchone()[0] == 0
    assert not list((isolated / "documents").iterdir())
