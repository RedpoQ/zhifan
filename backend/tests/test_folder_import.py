"""Issue #424: importing a folder makes one material per note, one unit set each.

The decision (2026-12-04): **one note is one material**, so the material list can
search, delete and re-import each note on its own, while a note's chapters stay
what #414 already derives from its outermost headings. A note with no headings is
exactly one unit named after the material.

This file pins the two rules the batch entry owns:

* isolation - one bad file never hides or discards the others;
* idempotency - the same bytes re-imported report the existing material instead
  of creating a copy.

It also pins the wiring: chapter grouping is not re-implemented here, it goes
through ``teaching_organization.organize_document``.
"""

from __future__ import annotations

import base64
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services import document_processor, teaching_organization
from app.storage import connection as storage_connection
from app.storage import database

client = TestClient(app)

FILLER = "三次握手的核心是双方各自确认收发能力，四次挥手则分别关闭两个方向的数据流。"
NO_HEADING_NOTE = "# "  # placeholder replaced per test


@pytest.fixture(autouse=True)
def isolated(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "data"
    monkeypatch.setattr(database, "get_default_data_dir", lambda: root)
    monkeypatch.setattr(
        database, "get_default_database_path", lambda: root / "index" / "zhifan.sqlite3"
    )
    database.init_database(database.get_default_database_path())
    return root


def _body(chars: int = 900) -> str:
    return (FILLER * (chars // len(FILLER) + 1))[:chars]


def _write(directory: Path, name: str, text: str) -> Path:
    path = directory / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")
    return path


def _documents() -> list[dict]:
    with database.get_connection(database.get_default_database_path()) as conn:
        return [dict(row) for row in conn.execute("SELECT * FROM documents;").fetchall()]


def _import(paths: list[Path], *, organize_units: bool = True):
    return document_processor.import_materials(
        paths,
        db_path=database.get_default_database_path(),
        data_dir=database.get_default_data_dir(),
        organize_units=organize_units,
    )


# ---------------------------------------------------------------------------
# one note = one material, chapters unchanged (#414)
# ---------------------------------------------------------------------------


def test_note_without_headings_is_one_material_with_one_unit_named_after_it(
    tmp_path: Path,
) -> None:
    note = _write(tmp_path / "notes", "常见网络排错命令.md", _body() + "\n")

    result = _import([note])

    assert result.failed == []
    assert len(result.imported) == 1
    item = result.imported[0]
    assert item.status == "created"
    assert item.chunk_count > 0
    assert item.unit_count == 1
    # The unit is named by the material, never by a body fragment.
    assert item.unit_titles == ["常见网络排错命令"]
    assert item.organization == "organized"


def test_note_with_several_top_level_sections_is_one_material_with_many_units(
    tmp_path: Path,
) -> None:
    note = _write(
        tmp_path / "notes",
        "复习方法.md",
        "## 间隔重复\n\n" + _body(400) + "\n\n"
        "## 主动回忆\n\n" + _body(400) + "\n\n"
        "## 交错练习\n\n" + _body(400) + "\n",
    )

    result = _import([note])

    assert len(result.imported) == 1
    item = result.imported[0]
    assert item.unit_count == 3
    assert item.unit_titles == ["间隔重复", "主动回忆", "交错练习"]
    # One material means one row in the material list, not three.
    assert len(_documents()) == 1


# ---------------------------------------------------------------------------
# isolation of a per-file failure
# ---------------------------------------------------------------------------


def test_one_bad_file_does_not_hide_or_discard_the_others(tmp_path: Path) -> None:
    good = _write(tmp_path / "notes", "好资料.md", _body() + "\n")
    unsupported = _write(tmp_path / "notes", "旧格式.txt", "随便写点\n")
    empty = _write(tmp_path / "notes", "空资料.md", "")

    result = _import([good, unsupported, empty])

    assert [item.file_name for item in result.imported] == ["好资料.md"]
    codes = {failure.file_name: failure.code for failure in result.failed}
    assert codes == {
        "旧格式.txt": document_processor.UNSUPPORTED_FILE_TYPE,
        "空资料.md": document_processor.NO_TEXT_EXTRACTED,
    }
    # The successful file is really there and readable: nothing rolled it back.
    documents = _documents()
    assert [row["file_name"] for row in documents] == ["好资料.md"]
    assert documents[0]["status"] == "ready"


def test_missing_path_is_reported_as_a_failure_not_an_exception(tmp_path: Path) -> None:
    result = _import([tmp_path / "not-there.md"])

    assert result.imported == []
    assert [(failure.code, failure.file_name) for failure in result.failed] == [
        (document_processor.SOURCE_NOT_FOUND, "not-there.md")
    ]


def test_organization_failure_keeps_the_material_and_says_why(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    note = _write(tmp_path / "notes", "组织会失败.md", _body() + "\n")

    def boom(document_id: str, *, ranges=None, db_path) -> dict:
        raise teaching_organization.TeachingOrganizationError(
            "DOCUMENT_NOT_READY", "文档尚未就绪。", 409
        )

    monkeypatch.setattr(teaching_organization, "organize_document", boom)

    result = _import([note])

    assert len(result.imported) == 1
    item = result.imported[0]
    assert item.status == "created"
    assert item.organization == "failed"
    assert item.organization_code == "DOCUMENT_NOT_READY"
    assert [row["file_name"] for row in _documents()] == ["组织会失败.md"]


# ---------------------------------------------------------------------------
# idempotency: identity is the content fingerprint
# ---------------------------------------------------------------------------


def test_reimporting_the_same_bytes_reports_existing_without_a_copy(tmp_path: Path) -> None:
    note = _write(tmp_path / "notes", "重复导入.md", _body() + "\n")

    first = _import([note])
    second = _import([note])

    assert [item.status for item in first.imported] == ["created"]
    assert [item.status for item in second.imported] == ["existing"]
    assert second.imported[0].document_id == first.imported[0].document_id
    assert len(_documents()) == 1
    # Repeating the request organizes nothing twice; it reports the same chapter.
    assert second.imported[0].unit_titles == first.imported[0].unit_titles


def test_batch_retry_ignores_a_failed_copy_of_the_same_source(tmp_path: Path) -> None:
    note = _write(tmp_path / "notes", "重新导入.md", _body() + "\n")
    first = _import([note], organize_units=False).imported[0]
    with database.connection() as conn:
        conn.execute("UPDATE documents SET status = 'failed' WHERE id = ?", (first.document_id,))
        conn.execute("DELETE FROM chunks WHERE document_id = ?", (first.document_id,))
        conn.execute("DELETE FROM chunks_fts WHERE document_id = ?", (first.document_id,))

    retried = _import([note], organize_units=False).imported[0]

    assert retried.status == "created"
    assert retried.document_id != first.document_id
    assert retried.chunk_count > 0
    assert sorted(row["status"] for row in _documents()) == ["failed", "ready"]


def test_same_note_name_in_two_folders_with_different_content_is_two_materials(
    tmp_path: Path,
) -> None:
    a = _write(tmp_path / "a", "笔记.md", "## 甲\n\n" + _body(400) + "\n")
    b = _write(tmp_path / "b", "笔记.md", "## 乙\n\n" + _body(400) + "\n")

    result = _import([a, b])

    assert [item.status for item in result.imported] == ["created", "created"]
    assert len(_documents()) == 2


def test_identical_bytes_under_a_different_name_is_the_same_material(
    tmp_path: Path,
) -> None:
    first = _write(tmp_path / "a", "原名.md", _body() + "\n")
    copy = _write(tmp_path / "b", "副本.md", _body() + "\n")

    created = _import([first])
    reused = _import([copy])

    assert reused.imported[0].status == "existing"
    assert reused.imported[0].document_id == created.imported[0].document_id
    assert len(_documents()) == 1


# ---------------------------------------------------------------------------
# the HTTP entry: one request, three source shapes
# ---------------------------------------------------------------------------


def test_api_directory_import_reports_imported_and_failed_per_file(tmp_path: Path) -> None:
    root = tmp_path / "vault" / "方法与工作流"
    _write(root, "文件一.md", "## 甲\n\n" + _body(400) + "\n")
    _write(root, "子目录/文件二.md", _body() + "\n")
    _write(root, ".obsidian/隐藏.md", _body() + "\n")
    _write(root, "图片.png", "not markdown")

    response = client.post(
        "/api/documents/import-batch", json={"directory": str(root)}
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["importedCount"] == 2
    assert body["createdCount"] == 2
    assert body["failedCount"] == 0
    assert sorted(item["fileName"] for item in body["imported"]) == ["文件一.md", "文件二.md"]
    assert body["unitCount"] == sum(item["unitCount"] for item in body["imported"])
    names = {item["fileName"]: item for item in body["imported"]}
    assert names["文件一.md"]["unitTitles"] == ["甲"]
    assert names["文件二.md"]["unitTitles"] == ["文件二"]
    assert len(client.get("/api/documents").json()["documents"]) == 2


def test_api_partial_failure_is_still_200_and_keeps_the_success_visible(
    tmp_path: Path,
) -> None:
    root = tmp_path / "vault"
    _write(root, "可导入.md", _body() + "\n")
    _write(root, "空白.md", "")

    response = client.post("/api/documents/import-batch", json={"directory": str(root)})

    assert response.status_code == 200
    body = response.json()
    assert body["importedCount"] == 1
    assert body["failedCount"] == 1
    assert body["failed"][0]["code"] == document_processor.NO_TEXT_EXTRACTED
    listed = client.get("/api/documents").json()["documents"]
    assert [row["fileName"] for row in listed] == ["可导入.md"]


def test_inline_import_keeps_each_original_filename_and_fallback_title() -> None:
    names = ("原始甲.md", "原始乙.md")
    response = client.post("/api/documents/import-batch", json={
        "files": [
            {
                "fileName": name,
                "relativePath": f"folder/{name}",
                "contentBase64": base64.b64encode(f"正文 {index} {_body(400)}".encode()).decode(),
            }
            for index, name in enumerate(names)
        ],
        "organizeUnits": False,
    })

    assert response.status_code == 200, response.text
    result = response.json()
    assert result["failed"] == []
    expected = [(name, Path(name).stem) for name in names]
    assert [(item["fileName"], item["title"]) for item in result["imported"]] == expected
    assert sorted((row["file_name"], row["title"]) for row in _documents()) == sorted(expected)


def test_api_inline_files_are_labelled_by_relative_path(tmp_path: Path) -> None:
    payload = {
        "files": [
            {
                "fileName": "笔记.md",
                "relativePath": "方法与工作流/笔记.md",
                "contentBase64": base64.b64encode(
                    ("## 甲\n\n" + _body(400) + "\n").encode()
                ).decode(),
            },
            {
                "fileName": "说明.txt",
                "relativePath": "方法与工作流/说明.txt",
                "contentBase64": base64.b64encode(b"nope").decode(),
            },
        ]
    }

    response = client.post("/api/documents/import-batch", json=payload)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["importedCount"] == 1
    item = body["imported"][0]
    assert item["relativePath"] == "方法与工作流/笔记.md"
    # A temp hand-off path is never echoed back as the material's source.
    assert item["sourcePath"] is None
    assert item["unitCount"] == 1
    assert body["failed"][0]["code"] == document_processor.UNSUPPORTED_FILE_TYPE


def test_api_requires_exactly_one_source(tmp_path: Path) -> None:
    note = _write(tmp_path, "笔记.md", _body() + "\n")

    missing = client.post("/api/documents/import-batch", json={})
    both = client.post(
        "/api/documents/import-batch",
        json={"directory": str(tmp_path), "paths": [str(note)]},
    )

    assert missing.status_code == 422
    assert missing.json()["detail"]["code"] == "IMPORT_SOURCE_INVALID"
    assert both.status_code == 422
    assert both.json()["detail"]["code"] == "IMPORT_SOURCE_INVALID"


def test_api_reports_an_empty_directory_instead_of_a_silent_success(tmp_path: Path) -> None:
    root = tmp_path / "empty"
    root.mkdir()

    response = client.post("/api/documents/import-batch", json={"directory": str(root)})

    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "NO_IMPORTABLE_FILES"


def test_api_organize_units_false_keeps_the_material_readable(tmp_path: Path) -> None:
    note = _write(tmp_path, "先收进来.md", _body() + "\n")

    response = client.post(
        "/api/documents/import-batch",
        json={"paths": [str(note)], "organizeUnits": False},
    )

    assert response.status_code == 200, response.text
    item = response.json()["imported"][0]
    assert item["organization"]["status"] == "skipped"
    assert item["unitCount"] == 0
    assert item["chunkCount"] > 0
    assert item["title"] == "先收进来"
    with storage_connection(database.get_default_database_path()) as conn:
        assert conn.execute("SELECT COUNT(*) FROM chunks;").fetchone()[0] > 0
