"""#804: bounded material segment context, outline/unread range and stamp drift."""

from __future__ import annotations

from pathlib import Path

import pytest

from app.services import document_query_service
from app.services.agent import learning_context, prompt
from app.services.document_ingestion import ingest_parsed_document
from app.services.document_parsers import parse_markdown
from app.services.learning_unit_service import (
    generate_learning_units_for_document,
    save_learning_units,
)
from app.storage import database
from tests.support.database_bytes import checkpointed_bytes

SECTIONS = 3
PARAGRAPHS_PER_SECTION = 6
PARAGRAPH_CHARS = 200


def _paragraph(section: int, index: int) -> str:
    head = f"第{section}节第{index}段："
    return (head + "证据链" * ((PARAGRAPH_CHARS - len(head)) // 3 + 1))[:PARAGRAPH_CHARS]


LONG_SOURCE = "# 第三章 排序\n\n" + "\n\n".join(
    f"## 小节{section}\n\n"
    + "\n\n".join(
        _paragraph(section, index)
        for index in range(1, PARAGRAPHS_PER_SECTION + 1)
    )
    for section in range(1, SECTIONS + 1)
) + "\n"
SHORT_SOURCE = "# 短单元\n\n只有一段的短正文。\n"


def _ingest_unit(tmp_path: Path, name: str, source: str) -> tuple[Path, str, str]:
    data_dir = tmp_path / name
    db_path = data_dir / "index" / "zhifan.sqlite3"
    database.init_database(db_path)
    source_path = tmp_path / f"{name}.md"
    source_path.write_text(source, encoding="utf-8", newline="\n")
    ingested = ingest_parsed_document(
        parse_markdown(source_path), source_path, db_path=db_path, data_dir=data_dir
    )
    units = generate_learning_units_for_document(ingested.documentId, db_path=db_path)
    save_learning_units(ingested.documentId, units, db_path=db_path)
    assert len(units) == 1
    return db_path, ingested.documentId, units[0].id


def _resolve(db_path: Path, document_id: str, unit_id: str):
    return learning_context.resolve_learning_context(
        db_path=db_path,
        document_id=document_id,
        learning_unit_id=unit_id,
    )


def test_long_unit_context_is_bounded_segment_one_with_outline_and_unread_range(
    tmp_path: Path,
) -> None:
    db_path, document_id, unit_id = _ingest_unit(tmp_path, "long", LONG_SOURCE)
    before = checkpointed_bytes(db_path)
    context = _resolve(db_path, document_id, unit_id)
    material = context.material
    assert material is not None
    projected = document_query_service.read_unit(
        document_id,
        unit_id,
        db_path=db_path,
        char_budget=learning_context.MAX_MATERIAL_CHARS,
        segment=1,
    )

    assert material.segment_index == 1
    assert material.segment_count == projected["segmentCount"]
    assert material.segment_count >= 3
    assert material.next_segment == projected["nextSegment"] == 2
    assert material.excerpt == projected["segment"]["text"]
    assert 0 < len(material.excerpt) <= learning_context.MAX_MATERIAL_CHARS
    assert material.char_count == len(material.excerpt)
    assert material.truncated is True
    assert material.segment_char_start == projected["segment"]["charStart"]
    assert material.segment_char_end == projected["segment"]["charEnd"]
    assert material.segment_char_end == material.segment_char_start + len(material.excerpt)
    assert material.total_chars == projected["outline"][-1]["charEnd"]
    assert material.total_chars > material.segment_char_end
    assert material.fingerprint == learning_context.fingerprint(material.excerpt)
    assert len(material.outline) == material.segment_count
    for entry, raw in zip(material.outline, projected["outline"], strict=True):
        assert entry.index == raw["index"]
        assert entry.section == raw["section"]
        assert list(entry.sections) == raw["sections"]
        assert entry.char_count == raw["charCount"]
        assert entry.char_start == raw["charStart"]
        assert entry.char_end == raw["charEnd"]

    wire = material.to_wire()
    assert wire["segmentIndex"] == 1
    assert wire["segmentCount"] == material.segment_count
    assert wire["totalChars"] == material.total_chars
    assert wire["nextSegment"] == 2
    assert len(wire["outline"]) == material.segment_count

    rendered = prompt.render_context_sections(context._model_view())
    assert material.excerpt in rendered
    assert f"当前段：第 1/{material.segment_count} 段" in rendered
    assert "资料大纲（每段的段号、字符区间与标题）：" in rendered
    assert (
        f"未读范围：第 2–{material.segment_count} 段，"
        f"字符 {material.segment_char_end}–{material.total_chars}"
        f"（还有 {material.total_chars - material.segment_char_end} 字未发送）。"
    ) in rendered
    assert "document.read_unit(segment=2)" in rendered
    assert f'documentId="{material.document_id}"' in rendered
    assert f'unitId="{material.learning_unit_id}"' in rendered
    assert "不要假装读过全文" in rendered
    assert "第3节第6段：" not in rendered
    assert checkpointed_bytes(db_path) == before


def test_short_unit_has_no_fake_unread_range_or_truncation_notice(
    tmp_path: Path,
) -> None:
    db_path, document_id, unit_id = _ingest_unit(tmp_path, "short", SHORT_SOURCE)
    context = _resolve(db_path, document_id, unit_id)
    material = context.material
    assert material is not None

    assert material.segment_index == 1
    assert material.segment_count == 1
    assert material.next_segment is None
    assert material.truncated is False
    assert material.excerpt == "短单元\n\n只有一段的短正文。"
    assert material.segment_char_start == 0
    assert material.segment_char_end == material.total_chars == len(material.excerpt)
    assert material.char_count == len(material.excerpt)
    assert [entry.index for entry in material.outline] == [1]

    rendered = prompt.render_context_sections(context._model_view())
    assert material.excerpt in rendered
    assert "未读范围" not in rendered
    assert "document.read_unit" not in rendered
    assert "不要假装读过全文" not in rendered
    assert "当前段：" not in rendered
    assert "资料大纲" not in rendered


def test_material_stamp_tracks_segment_semantics_and_refuses_drift(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = tmp_path / "learning.sqlite3"
    database.init_database(db_path)
    revision = "rev-segment-test"
    reader_state = {"body": "甲" * 1_300}

    def fake_reading(document_id: str, unit_id: str, *, db_path):
        return {
            "documentId": document_id,
            "learningUnitId": unit_id,
            "contentRevisionId": revision,
            "documentTitle": "分段资料",
            "unitTitle": "长单元",
            "status": "RESOLVED",
            "blocks": [
                {"id": "b1", "text": reader_state["body"], "section": "第一小节", "sources": []}
            ],
            "limitations": ["文本型阅读。"],
        }

    monkeypatch.setattr(
        learning_context.document_reading, "read_learning_unit", fake_reading
    )
    preview = learning_context.resolve_learning_context(
        db_path=db_path,
        document_id="doc-segment",
        learning_unit_id="unit-segment",
    )
    assert preview.material is not None
    stamp = preview.stamp()
    assert stamp["materialSegmentIndex"] == 1
    assert stamp["materialSegmentCount"] == 2
    assert isinstance(stamp["materialReadingFingerprint"], str)
    assert stamp["materialReadingFingerprint"]
    assert stamp["materialFingerprint"] == learning_context.fingerprint(
        preview.material.excerpt
    )

    reader_state["body"] = "甲" * 1_200 + "乙" * 200
    changed_unread = learning_context.resolve_learning_context(
        db_path=db_path,
        document_id="doc-segment",
        learning_unit_id="unit-segment",
    )
    assert changed_unread.material is not None
    assert changed_unread.material.excerpt == preview.material.excerpt
    assert changed_unread.material.fingerprint == preview.material.fingerprint
    assert changed_unread.material.segment_count == preview.material.segment_count
    with pytest.raises(learning_context.ContextUnavailable) as unread_error:
        learning_context.require_same_context(stamp, changed_unread)
    assert unread_error.value.code == "STALE_CONTEXT"
    stale = set(unread_error.value.detail["staleFields"])
    assert "materialReadingFingerprint" in stale
    assert "contextFingerprint" in stale

    reader_state["body"] = "丙" * 1_200 + "乙" * 200
    changed_excerpt = learning_context.resolve_learning_context(
        db_path=db_path,
        document_id="doc-segment",
        learning_unit_id="unit-segment",
    )
    with pytest.raises(learning_context.ContextUnavailable) as excerpt_error:
        learning_context.require_same_context(stamp, changed_excerpt)
    assert excerpt_error.value.code == "STALE_CONTEXT"
    excerpt_stale = set(excerpt_error.value.detail["staleFields"])
    assert "materialFingerprint" in excerpt_stale
    assert "materialReadingFingerprint" in excerpt_stale
    assert "contextFingerprint" in excerpt_stale


def test_material_segment_wire_round_trips_through_tool_policy(
    tmp_path: Path,
) -> None:
    from app.services.agent.policy_snapshot import create_tool_policy_snapshot
    from app.services.agent.tools import build_default_catalog

    db_path, document_id, unit_id = _ingest_unit(tmp_path, "policy", LONG_SOURCE)
    context = _resolve(db_path, document_id, unit_id)
    assert context.material is not None
    policy = create_tool_policy_snapshot(
        build_default_catalog(),
        selected_tools=("document.read_unit",),
        source="test",
        runtime_kind="dsh",
        authorized_material=context.material,
    )
    restored = type(policy).from_wire(policy.to_wire())
    assert restored.authorized_material == context.material
    assert restored.authorized_material is not None
    assert restored.authorized_material.outline == context.material.outline
    assert restored.authorized_material.next_segment == 2
