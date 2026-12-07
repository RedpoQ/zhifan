"""按需教学组织：导入不写教学状态、锚点校验、部分覆盖是合法结果。

对应 Issue #287 的三条 L1 断言：

* 导入一篇 Markdown 后 ``learning_units`` / ``study_threads`` / ``questions`` /
  ``provider_calls`` 增量均为 0；
* 显式组织教学后单元带 section 锚点，区间重叠与越界输入被拒绝；
* 只组织文档的一部分是合法结果，且返回「已组织区间 / 未组织区间」。
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services import units_policy
from app.storage import database

client = TestClient(app)

def _body(seed: str, paragraphs: int) -> str:
    """Deterministic prose for a section, sized so one section spans several chunks.

    The chunker's reading target is 800..1200 characters, so a section needs
    roughly 2500 characters to become two chunks - which the contiguity check needs.
    """

    return "\n\n".join(
        f"{seed}第{index}段说明：分层把通信问题拆成可独立演进的层，每一层只依赖下一层提供的服务，"
        f"因此实现可以替换而接口保持稳定；分层的代价是层间开销与信息冗余。"
        for index in range(1, paragraphs + 1)
    )


def _markdown() -> str:
    # Every section here is top-level (#414): a chapter is the outermost heading, so
    # the document must not wrap these three in a single H1 container.
    return "\n\n".join(
        [
            "## 一、分层模型",
            _body("一、", 40),
            "## 二、TCP 与 UDP",
            _body("二、", 12),
            "## 三、拥塞控制",
            _body("三、", 5),
        ]
    )


# --- Issue #388 fixture: three small top-level sections -------------------------
#
# Each section is exactly one chunk, and each is its own chapter (#414). That is
# the shape the audit reproduced: a declared range keeps one chunk, and the
# chapter's wording and identity must stay inside it.

PARTIAL_SENTINELS = {
    "1.1 分层": "甲",
    "1.2 协议": "乙",
    "1.3 拥塞": "丙",
}


def _partial_markdown() -> str:
    return "\n\n".join(
        [
            "## 1.1 分层",
            "短句甲：分层把通信问题拆成可独立演进的层，每一层只依赖下一层提供的服务。",
            "## 1.2 协议",
            "短句乙：TCP 提供可靠的字节流，UDP 提供不可靠的数据报。",
            "## 1.3 拥塞",
            "短句丙：拥塞控制关注网络负载，避免发送端压垮整条链路。",
        ]
    )


COUNTERS = (
    "learning_units",
    "study_threads",
    "questions",
    "provider_calls",
    "documents",
    "chunks",
    "agent_runs",
)


@pytest.fixture(autouse=True)
def _patch_paths(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    data_dir = tmp_path / "data"
    db_path = data_dir / "index" / "zhifan.sqlite3"
    monkeypatch.setattr(database, "get_default_data_dir", lambda: data_dir)
    monkeypatch.setattr(database, "get_default_database_path", lambda: db_path)
    data_dir.mkdir(parents=True, exist_ok=True)
    from app.storage import init_database

    init_database(db_path)


def _db_path() -> Path:
    return database.get_default_database_path()


def _counts() -> dict[str, int]:
    """One SQL read of every table the import path must not grow."""

    with database.get_readonly_connection(_db_path()) as conn:
        return {
            table: int(conn.execute(f"SELECT COUNT(*) FROM {table};").fetchone()[0])
            for table in COUNTERS
        }


def _import_content(content: str, name: str) -> str:
    response = client.post(
        "/api/documents/upload",
        files={"file": (name, content.encode("utf-8"), "text/markdown")},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "ready"
    return body["documentId"]


def _import_markdown(name: str = "network.md") -> str:
    return _import_content(_markdown(), name)


def _import_partial_markdown(name: str = "partial.md") -> str:
    return _import_content(_partial_markdown(), name)


def _outline(document_id: str) -> dict:
    response = client.get(f"/api/documents/{document_id}/teaching-outline")
    assert response.status_code == 200, response.text
    return response.json()


def _organize(document_id: str, ranges: list[list[str]] | None = None) -> dict:
    payload = {} if ranges is None else {"ranges": ranges}
    response = client.post(
        f"/api/documents/{document_id}/generate-learning-units", json=payload
    )
    return {"status": response.status_code, "body": response.json()}


def _sections_by_title(document_id: str) -> dict[str, list[str]]:
    """The document's own sections, keyed by the title a reader sees."""

    return {
        section["title"]: section["chunkIds"]
        for section in _outline(document_id)["sections"]
    }


def _anchored_titles(unit: dict, sections: dict[str, list[str]]) -> set[str]:
    owner = {
        chunk_id: title for title, chunk_ids in sections.items() for chunk_id in chunk_ids
    }
    return {owner[ref["chunkId"]] for ref in unit["sourceRefs"]}


def _assert_wording_matches_anchors(unit: dict, sections: dict[str, list[str]]) -> None:
    """A chapter may only describe the text its own ``sourceRefs`` anchor."""

    anchored = _anchored_titles(unit, sections)
    text = " ".join(
        [unit["title"], unit["summary"], *unit["keyPoints"], *unit["difficulties"]]
    )
    for title, sentinel in PARTIAL_SENTINELS.items():
        assert (sentinel in text) is (title in anchored), (
            f"单元 {unit['id']} 的文案与锚点不一致：锚点 {sorted(anchored)}，文案 {text!r}"
        )
    assert any(unit["title"].startswith(title) for title in anchored), (
        f"单元 {unit['id']} 的标题 {unit['title']!r} 不属于它的锚点 {sorted(anchored)}"
    )


def test_import_writes_material_but_no_teaching_state() -> None:
    before = _counts()

    document_id = _import_markdown()

    after = _counts()
    assert after["documents"] == before["documents"] + 1
    assert after["chunks"] > before["chunks"]
    # The three assertions this Issue owns: importing is a material operation only.
    assert after["learning_units"] == before["learning_units"] == 0
    assert after["study_threads"] == before["study_threads"] == 0
    assert after["questions"] == before["questions"] == 0
    assert after["provider_calls"] == before["provider_calls"] == 0
    assert document_id


def test_outline_exists_without_any_teaching_group() -> None:
    document_id = _import_markdown()
    before = _counts()

    outline = _outline(document_id)

    assert _counts() == before  # a read never writes
    assert outline["documentId"] == document_id
    titles = [section["title"] for section in outline["sections"]]
    assert titles == ["一、分层模型", "二、TCP 与 UDP", "三、拥塞控制"]
    assert outline["organizedRanges"] == []
    assert outline["organizedChunkCount"] == 0
    assert outline["totalChunkCount"] == sum(
        len(section["chunkIds"]) for section in outline["sections"]
    )
    # Nothing is organized yet, so every chunk is honestly reported as unorganized.
    assert sum(len(run["chunkIds"]) for run in outline["unorganizedRanges"]) == (
        outline["totalChunkCount"]
    )


def test_organize_all_creates_units_anchored_to_sections() -> None:
    document_id = _import_markdown()

    result = _organize(document_id)

    assert result["status"] == 200, result["body"]
    body = result["body"]
    assert body["created"] >= 1
    coverage = body["coverage"]
    assert coverage["organizedChunkCount"] == coverage["totalChunkCount"]
    assert coverage["unorganizedRanges"] == []
    # The reported ranges name the document's own sections and the units covering them.
    organized_sections = {run["section"] for run in coverage["organizedRanges"]}
    assert any(section.endswith("一、分层模型") for section in organized_sections)
    # Every unit carries a resolved section anchor in the response.
    assert all(unit["sectionKey"] for unit in body["units"])
    assert body["units"][0]["sourceRefs"][0]["chunkId"]


def test_partial_scope_is_a_legal_result_and_reports_the_rest() -> None:
    document_id = _import_markdown()
    outline = _outline(document_id)
    first_section = next(
        section
        for section in outline["sections"]
        if section["section"].endswith("一、分层模型")
    )

    result = _organize(document_id, [first_section["chunkIds"]])

    assert result["status"] == 200, result["body"]
    body = result["body"]
    assert body["created"] >= 1
    coverage = body["coverage"]
    assert coverage["organizedChunkCount"] == len(first_section["chunkIds"])
    assert coverage["unorganizedRanges"], "未组织的剩余部分必须被报告"
    unorganized = sum(len(run["chunkIds"]) for run in coverage["unorganizedRanges"])
    assert unorganized == coverage["totalChunkCount"] - len(first_section["chunkIds"])
    # Coverage is a report, not a gate: nothing was generated to fill the gap.
    assert len(body["units"]) == body["created"]


def test_overlapping_declared_ranges_are_rejected() -> None:
    document_id = _import_markdown()
    outline = _outline(document_id)
    first = outline["sections"][1]["chunkIds"]
    second = outline["sections"][2]["chunkIds"]

    result = _organize(document_id, [first, [first[-1], *second]])

    assert result["status"] == 422
    assert result["body"]["detail"]["code"] == "TEACHING_RANGE_OVERLAP"
    assert _counts()["learning_units"] == 0


def test_anchor_outside_the_current_revision_is_rejected() -> None:
    document_id = _import_markdown()
    outline = _outline(document_id)
    current = outline["sections"][1]["chunkIds"]

    result = _organize(
        document_id,
        [current, [f"{document_id}-revision_deadbeef-chunk-9999"]],
    )

    assert result["status"] == 422
    assert result["body"]["detail"]["code"] == "TEACHING_ANCHOR_OUT_OF_REVISION"
    assert _counts()["learning_units"] == 0


def test_non_contiguous_range_is_rejected() -> None:
    document_id = _import_markdown()
    outline = _outline(document_id)
    long_section = max(outline["sections"], key=lambda s: len(s["chunkIds"]))
    assert len(long_section["chunkIds"]) >= 3, "需要一个含三个以上 chunk 的章节"

    result = _organize(
        document_id, [[long_section["chunkIds"][0], long_section["chunkIds"][2]]]
    )

    assert result["status"] == 422
    assert result["body"]["detail"]["code"] == "TEACHING_RANGE_INVALID"


def test_repeating_the_same_request_creates_nothing() -> None:
    document_id = _import_markdown()
    first = _organize(document_id)
    assert first["body"]["created"] >= 1
    after_first = _counts()

    second = _organize(document_id)

    assert second["status"] == 200
    assert second["body"]["created"] == 0
    assert _counts() == after_first


def test_organize_unknown_document_and_not_ready_document() -> None:
    missing = _organize("doc-missing")
    assert missing["status"] == 404
    assert missing["body"]["detail"]["code"] == "DOCUMENT_NOT_FOUND"

    from datetime import UTC, datetime

    from app.storage import insert_document

    timestamp = datetime.now(UTC).isoformat(timespec="seconds")
    with database.get_connection(_db_path()) as conn:
        insert_document(
            conn,
            id="doc-parsed",
            title="解析中",
            file_name="x.md",
            file_path="/tmp/x.md",
            page_count=1,
            status="processing",
            created_at=timestamp,
            updated_at=timestamp,
        )
        conn.commit()

    not_ready = _organize("doc-parsed")
    assert not_ready["status"] == 409
    assert not_ready["body"]["detail"]["code"] == "DOCUMENT_NOT_READY"


def test_units_policy_endpoint_reports_the_switch(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(units_policy.UNITS_ON_DEMAND_ENV, "1")
    on = client.get("/api/units-policy")
    assert on.status_code == 200
    assert on.json() == {"onDemand": True}

    monkeypatch.setenv(units_policy.UNITS_ON_DEMAND_ENV, "0")
    off = client.get("/api/units-policy")
    assert off.json() == {"onDemand": False}


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("1", True),
        ("true", True),
        ("ON", True),
        ("0", False),
        ("false", False),
        ("", units_policy.DEFAULT_ON_DEMAND),
        ("maybe", units_policy.DEFAULT_ON_DEMAND),
    ],
)
def test_units_policy_reads_one_environment_value(raw: str, expected: bool) -> None:
    assert units_policy.on_demand({units_policy.UNITS_ON_DEMAND_ENV: raw}) is expected


def test_units_policy_default_is_the_documented_one() -> None:
    assert units_policy.on_demand({}) is units_policy.DEFAULT_ON_DEMAND


def test_organize_is_the_only_writer_of_units_on_an_imported_document() -> None:
    """An imported document has no unit until the explicit action is called."""

    document_id = _import_markdown()
    with database.get_readonly_connection(_db_path()) as conn:
        assert conn.execute(
            "SELECT COUNT(*) FROM learning_units WHERE document_id = ?;", (document_id,)
        ).fetchone()[0] == 0

    _organize(document_id)

    with database.get_readonly_connection(_db_path()) as conn:
        rows = conn.execute(
            "SELECT id, source_refs_json FROM learning_units WHERE document_id = ?;",
            (document_id,),
        ).fetchall()
    assert rows
    import json

    for row in rows:
        refs = json.loads(row["source_refs_json"])
        assert refs and all(ref["chunkId"] for ref in refs)


# --- Issue #388: a declared range owns its wording, and the rest stays organizable


def test_declaring_the_first_section_keeps_the_chapter_inside_its_anchors() -> None:
    """#388: keep one chunk and the chapter must not describe the other two."""

    document_id = _import_partial_markdown()
    sections = _sections_by_title(document_id)
    first = sections["1.1 分层"]

    result = _organize(document_id, [first])

    assert result["status"] == 200, result["body"]
    body = result["body"]
    assert body["created"] == 1
    unit = body["units"][0]
    assert [ref["chunkId"] for ref in unit["sourceRefs"]] == first
    _assert_wording_matches_anchors(unit, sections)
    kept_id = unit["id"]

    # The same declared range again creates nothing: the chunk is already organized.
    before = _counts()
    repeated = _organize(document_id, [first])
    assert repeated["status"] == 200, repeated["body"]
    assert repeated["body"]["created"] == 0
    assert _counts() == before

    # Organizing the rest afterwards completes coverage instead of colliding with
    # the chapter the first request already wrote (the audit's 503).
    rest = _organize(document_id)

    assert rest["status"] == 200, rest["body"]
    # #414: each remaining top-level section is its own chapter, not one merged
    # group of small siblings.
    assert rest["body"]["created"] == 2
    units = rest["body"]["units"]
    assert {unit["id"] for unit in units} >= {kept_id}, "旧单元 ID 必须保持不变"
    assert {ref["chunkId"] for unit in units for ref in unit["sourceRefs"]} == {
        chunk_id for chunk_ids in sections.values() for chunk_id in chunk_ids
    }
    for unit in units:
        _assert_wording_matches_anchors(unit, sections)
    assert rest["body"]["coverage"]["unorganizedRanges"] == []


def test_supplement_after_the_middle_section_organizes_both_sides() -> None:
    """#388: a gap in the middle is two chapters, not one illegal range (the 422)."""

    document_id = _import_partial_markdown()
    sections = _sections_by_title(document_id)
    middle = sections["1.2 协议"]

    first = _organize(document_id, [middle])

    assert first["status"] == 200, first["body"]
    assert first["body"]["created"] == 1
    unit = first["body"]["units"][0]
    assert [ref["chunkId"] for ref in unit["sourceRefs"]] == middle
    _assert_wording_matches_anchors(unit, sections)
    kept = {
        "id": unit["id"],
        "summary": unit["summary"],
        "chunkIds": [ref["chunkId"] for ref in unit["sourceRefs"]],
    }

    rest = _organize(document_id)

    assert rest["status"] == 200, rest["body"]
    assert rest["body"]["created"] == 2, "中间已组织，两侧各成一个单元"
    units = rest["body"]["units"]
    assert len(units) == 3
    # The chapter the first request wrote is kept as it was, not rewritten.
    kept_after = next(unit for unit in units if unit["id"] == kept["id"])
    assert kept_after["summary"] == kept["summary"]
    assert [ref["chunkId"] for ref in kept_after["sourceRefs"]] == kept["chunkIds"]
    assert {ref["chunkId"] for unit in units for ref in unit["sourceRefs"]} == {
        chunk_id for chunk_ids in sections.values() for chunk_id in chunk_ids
    }
    for unit in units:
        _assert_wording_matches_anchors(unit, sections)
    assert rest["body"]["coverage"]["unorganizedRanges"] == []

    before = _counts()
    again = _organize(document_id)
    assert again["status"] == 200, again["body"]
    assert again["body"]["created"] == 0
    assert _counts() == before


def test_reading_and_switching_chapters_writes_nothing() -> None:
    """Opening the reader, moving between chapters and listing them is read-only."""

    document_id = _import_markdown()
    organized = _organize(document_id)["body"]
    assert organized["units"]
    before = _counts()

    for unit in organized["units"]:
        reading = client.get(
            f"/api/documents/{document_id}/learning-units/{unit['id']}/reading"
        )
        assert reading.status_code == 200, reading.text
    listed = client.get(f"/api/documents/{document_id}/learning-units")
    assert listed.status_code == 200
    _outline(document_id)

    after = _counts()
    assert after == before
    assert after["study_threads"] == 0
    assert after["agent_runs"] == 0


def test_legacy_unit_list_is_byte_identical_with_the_switch_on_or_off(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """旧资料（已有单元）的单元列表不受开关影响：响应逐字段一致。

    列表读取根本不询问开关；这条用例把「不询问」钉成可观察事实，将来有人把开关
    塞进读路径时会立刻变红。两边的差别只有本次调用之间没有任何写入。
    """

    document_id = _import_markdown()
    _organize(document_id)
    path = f"/api/documents/{document_id}/learning-units"

    monkeypatch.setenv(units_policy.UNITS_ON_DEMAND_ENV, "0")
    off = client.get(path)
    monkeypatch.setenv(units_policy.UNITS_ON_DEMAND_ENV, "1")
    on = client.get(path)

    assert off.status_code == 200 and on.status_code == 200
    assert off.json() == on.json()
    # 旧行也带着解析出来的 section 锚点，说明兼容读取不需要重写行。
    assert off.json()["units"]
    assert all(unit["sectionKey"] for unit in off.json()["units"])
