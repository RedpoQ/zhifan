"""#745: document.read_unit returns an outline plus one authorized segment.

The production route is Policy Snapshot -> Authorized Material -> Tool Handler
-> Tool Result. These tests create a real frozen run policy through RunService
and execute the read through ActionDispatcher.execute_read, so the scoped
arguments and the material ids are both checked by the policy layer.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from app.services.agent.action_dispatcher import ActionDispatcher
from app.services.agent.authorization import AuthorizationService
from app.services.agent.fake_runtime import FakeRuntime
from app.services.agent.learning_context import MAX_MATERIAL_CHARS, MaterialContext
from app.services.agent.memory_store import MemoryAgentStore
from app.services.agent.policy_snapshot import UNIT_READ_TOOL, ToolPolicyReason
from app.services.agent.run_service import RunService
from app.services.agent.tools import ToolContext, ToolNotAllowed, build_default_catalog
from app.services.document_ingestion import ingest_parsed_document
from app.services.document_parsers import parse_markdown
from app.services.document_reading import read_learning_unit
from app.services.learning_unit_service import (
    GeneratedLearningUnit,
    generate_learning_units_for_document,
    merge_learning_units,
    save_learning_units,
)
from app.storage import database
from app.storage.repositories import insert_learning_unit
from tests.agent_support import default_profile

SECTIONS = 3
PARAGRAPHS_PER_SECTION = 6
PARAGRAPH_CHARS = 200
UNIT_CHARS = SECTIONS * PARAGRAPHS_PER_SECTION * PARAGRAPH_CHARS


def _paragraph(section: int, index: int) -> str:
    head = f"第{section}节第{index}段："
    return (head + "证据链" * ((PARAGRAPH_CHARS - len(head)) // 3 + 1))[:PARAGRAPH_CHARS]


SOURCE = "# 第三章 排序\n\n" + "\n\n".join(
    f"## 小节{section}\n\n"
    + "\n\n".join(
        _paragraph(section, index)
        for index in range(1, PARAGRAPHS_PER_SECTION + 1)
    )
    for section in range(1, SECTIONS + 1)
) + "\n"


@pytest.fixture()
def unit(tmp_path: Path) -> tuple[Path, str, str]:
    data_dir = tmp_path / "data"
    db_path = data_dir / "index" / "zhifan.sqlite3"
    database.init_database(db_path)
    source = tmp_path / "sorting.md"
    source.write_text(SOURCE, encoding="utf-8", newline="\n")
    ingested = ingest_parsed_document(
        parse_markdown(source), source, db_path=db_path, data_dir=data_dir
    )
    units = generate_learning_units_for_document(ingested.documentId, db_path=db_path)
    save_learning_units(ingested.documentId, units, db_path=db_path)
    assert len(units) == 1
    return db_path, ingested.documentId, units[0].id


def _ingested_units(
    tmp_path: Path, name: str, source: str
) -> tuple[Path, str, list[GeneratedLearningUnit]]:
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
    return db_path, ingested.documentId, units


def _material(
    db_path: Path, document_id: str, unit_id: str, *, revision: str | None = None
) -> MaterialContext:
    reading = read_learning_unit(document_id, unit_id, db_path=db_path)
    content_revision_id = revision or reading.get("contentRevisionId")
    assert isinstance(content_revision_id, str) and content_revision_id
    excerpt = str(reading.get("unitTitle") or "授权单元")
    return MaterialContext(
        document_id=document_id,
        learning_unit_id=unit_id,
        content_revision_id=content_revision_id,
        document_title=str(reading.get("documentTitle") or "资料"),
        unit_title=str(reading.get("unitTitle") or "单元"),
        excerpt=excerpt,
        char_count=len(excerpt),
        truncated=False,
        unit_status=str(reading.get("status") or "RESOLVED"),
        fingerprint="material-fp",
        limitations=tuple(str(item) for item in reading.get("limitations") or ()),
    )


class AuthorizedReadHarness:
    def __init__(self, db_path: Path, material: MaterialContext) -> None:
        self.catalog = build_default_catalog()
        self.store = MemoryAgentStore()
        self.runs = RunService(self.store, tool_catalog=self.catalog)
        self.runtime = FakeRuntime(mode="hang")
        record = self.runs.create_run(
            conversation_id="conv-read-unit",
            user_input="读这一节",
            runtime_kind="dsh",
            config=default_profile().snapshot(),
            selected_tools=(UNIT_READ_TOOL,),
            authorized_material=material,
        )
        self.run_id = record.id
        self.runs.start_run(record.id, adapter=self.runtime)
        self.policy = self.runs.tool_policy_for(record.id)
        assert self.policy is not None
        self.dispatcher = ActionDispatcher(
            store=self.store,
            runs=self.runs,
            authorizations=AuthorizationService(self.store),
            catalog=self.catalog,
            context=ToolContext(db_path=db_path),
        )

    def read(self, arguments: dict[str, object]) -> dict:
        return self.dispatcher.execute_read(
            run_id=self.run_id,
            tool_name=UNIT_READ_TOOL,
            arguments=arguments,
        ).payload["unit"]


def test_policy_allows_authorized_material_read_with_outline_and_bounded_segment(
    unit: tuple[Path, str, str],
) -> None:
    db_path, document_id, unit_id = unit
    material = _material(db_path, document_id, unit_id)
    harness = AuthorizedReadHarness(db_path, material)

    assert harness.policy.allowed_tools == frozenset({UNIT_READ_TOOL})
    assert harness.policy.authorized_material == material
    assert harness.policy.decision_for(
        UNIT_READ_TOOL,
        arguments={"documentId": document_id, "unitId": unit_id},
    ).allowed is True

    payload = harness.read({"documentId": document_id, "unitId": unit_id})

    segment = payload["segment"]
    outline = payload["outline"]
    assert isinstance(segment, dict)
    assert segment["index"] == 1
    assert isinstance(segment["text"], str) and segment["text"].strip()
    assert segment["charCount"] == len(segment["text"])
    assert segment["charCount"] <= MAX_MATERIAL_CHARS
    assert len(segment["text"]) < UNIT_CHARS
    assert payload["segmentCount"] == len(outline)
    assert len(outline) >= UNIT_CHARS // MAX_MATERIAL_CHARS
    assert [entry["index"] for entry in outline] == list(range(1, len(outline) + 1))
    assert sum(entry["charCount"] for entry in outline) >= UNIT_CHARS
    assert all(isinstance(entry["section"], str) and entry["section"] for entry in outline)
    assert segment["section"] == outline[0]["section"]
    assert payload["nextSegment"] == 2


def test_next_segment_is_contiguous_and_a_foreign_unit_is_refused(
    unit: tuple[Path, str, str],
) -> None:
    db_path, document_id, unit_id = unit
    material = _material(db_path, document_id, unit_id)
    harness = AuthorizedReadHarness(db_path, material)

    first = harness.read({"documentId": document_id, "unitId": unit_id})
    second = harness.read(
        {"documentId": document_id, "unitId": unit_id, "segment": 2}
    )

    assert first["segment"]["index"] == 1
    assert second["segment"]["index"] == 2
    assert second["segment"]["text"].strip()
    assert second["segment"]["text"] != first["segment"]["text"]
    assert second["segment"]["text"].strip() not in first["segment"]["text"]
    assert second["segment"]["charStart"] == first["segment"]["charEnd"]
    assert second["segment"]["charCount"] <= MAX_MATERIAL_CHARS
    assert harness.policy.decision_for(
        UNIT_READ_TOOL,
        arguments={"documentId": document_id, "unitId": unit_id, "segment": 2},
    ).allowed is True

    last = harness.read(
        {
            "documentId": document_id,
            "unitId": unit_id,
            "segment": second["segmentCount"],
        }
    )
    assert last["segment"]["index"] == second["segmentCount"]
    assert last["nextSegment"] is None

    with pytest.raises(ToolNotAllowed) as foreign_unit:
        harness.read({"documentId": document_id, "unitId": "other-unit", "segment": 2})
    assert (
        foreign_unit.value.detail["reason"]
        == ToolPolicyReason.OUTSIDE_READ_SCOPE.value
    )
    with pytest.raises(ToolNotAllowed) as foreign_document:
        harness.read({"documentId": "other-doc", "unitId": unit_id})
    assert (
        foreign_document.value.detail["reason"]
        == ToolPolicyReason.OUTSIDE_READ_SCOPE.value
    )
    with pytest.raises(ToolNotAllowed) as invalid_segment:
        harness.read({"documentId": document_id, "unitId": unit_id, "segment": 0})
    assert invalid_segment.value.detail["reason"] == "invalid_arguments"


def test_every_segment_partitions_the_original_body_with_exact_offsets(
    unit: tuple[Path, str, str],
) -> None:
    db_path, document_id, unit_id = unit
    reading = read_learning_unit(document_id, unit_id, db_path=db_path)
    expected_body = "\n\n".join(str(block["text"]) for block in reading["blocks"])
    material = _material(db_path, document_id, unit_id)
    harness = AuthorizedReadHarness(db_path, material)
    first = harness.read({"documentId": document_id, "unitId": unit_id})
    segment_count = first["segmentCount"]
    assert segment_count >= 2
    assert len(first["outline"]) == segment_count

    texts: list[str] = []
    offset = 0
    for index in range(1, segment_count + 1):
        payload = (
            first if index == 1 else harness.read(
                {"documentId": document_id, "unitId": unit_id, "segment": index}
            )
        )
        segment = payload["segment"]
        outline_entry = payload["outline"][index - 1]
        assert segment["index"] == index
        assert segment["charCount"] == len(segment["text"])
        assert segment["charCount"] <= MAX_MATERIAL_CHARS
        assert segment["charStart"] == offset
        assert segment["charEnd"] == offset + len(segment["text"])
        assert expected_body[segment["charStart"]:segment["charEnd"]] == segment["text"]
        assert outline_entry["index"] == index
        assert outline_entry["charStart"] == segment["charStart"]
        assert outline_entry["charEnd"] == segment["charEnd"]
        assert outline_entry["charCount"] == segment["charCount"]
        assert outline_entry["sections"] == segment["sections"]
        assert payload["nextSegment"] == (index + 1 if index < segment_count else None)
        texts.append(segment["text"])
        offset = segment["charEnd"]

    assert offset == len(expected_body)
    assert "".join(texts) == expected_body
    assert "".join(texts).count("\n\n") == expected_body.count("\n\n")


def test_outline_keeps_every_section_in_a_segment(tmp_path: Path) -> None:
    source = (
        "# 第一章 概览\n\n第一章正文。\n\n"
        "## 小节A\n\n小节A正文。\n\n"
        "# 第二章 边界\n\n第二章正文。\n\n"
        "## 小节B\n\n小节B正文。\n"
    )
    db_path, document_id, units = _ingested_units(tmp_path, "two-sections", source)
    assert len(units) == 2
    merge_learning_units(units[0].id, units[1].id, db_path=db_path)
    material = _material(db_path, document_id, units[0].id)
    harness = AuthorizedReadHarness(db_path, material)

    payload = harness.read({"documentId": document_id, "unitId": units[0].id})
    segment = payload["segment"]
    outline_entry = payload["outline"][0]
    expected_sections = ["第一章 概览", "小节A", "第二章 边界", "小节B"]
    assert payload["segmentCount"] == 1
    assert payload["nextSegment"] is None
    assert outline_entry["section"] == "第一章 概览"
    assert segment["section"] == "第一章 概览"
    assert outline_entry["sections"] == expected_sections
    assert segment["sections"] == expected_sections
    assert segment["text"] == "\n\n".join(
        [
            "第一章 概览",
            "第一章正文。",
            "小节A",
            "小节A正文。",
            "第二章 边界",
            "第二章正文。",
            "小节B",
            "小节B正文。",
        ]
    )


def test_an_oversized_unicode_block_is_split_without_losing_text(
    tmp_path: Path,
) -> None:
    long_text = "长" * 2600
    source = "# 超长段落\n\n" + long_text + "\n"
    db_path, document_id, units = _ingested_units(tmp_path, "oversized", source)
    assert len(units) == 1
    unit_id = units[0].id
    reading = read_learning_unit(document_id, unit_id, db_path=db_path)
    oversized = [block for block in reading["blocks"] if len(block["text"]) > MAX_MATERIAL_CHARS]
    assert len(oversized) == 1
    expected_body = "\n\n".join(str(block["text"]) for block in reading["blocks"])
    material = _material(db_path, document_id, unit_id)
    harness = AuthorizedReadHarness(db_path, material)
    first = harness.read({"documentId": document_id, "unitId": unit_id})
    segment_count = first["segmentCount"]
    assert segment_count >= 3

    texts: list[str] = []
    long_block_segments = 0
    offset = 0
    for index in range(1, segment_count + 1):
        payload = (
            first if index == 1 else harness.read(
                {"documentId": document_id, "unitId": unit_id, "segment": index}
            )
        )
        segment = payload["segment"]
        assert segment["charCount"] == len(segment["text"])
        assert segment["charCount"] <= MAX_MATERIAL_CHARS
        assert segment["charStart"] == offset
        assert segment["charEnd"] == offset + len(segment["text"])
        assert expected_body[segment["charStart"]:segment["charEnd"]] == segment["text"]
        if oversized[0]["id"] in segment["blockIds"]:
            long_block_segments += 1
        texts.append(segment["text"])
        offset = segment["charEnd"]

    assert long_block_segments >= 2
    assert "".join(texts) == expected_body
    assert long_text in "".join(texts)


def test_a_block_at_the_exact_budget_is_one_unicode_segment(tmp_path: Path) -> None:
    expected_text = "中" * (MAX_MATERIAL_CHARS - 1) + "界"
    db_path, document_id, units = _ingested_units(
        tmp_path, "exact-budget", expected_text + "\n"
    )
    assert len(units) == 1
    unit_id = units[0].id
    reading = read_learning_unit(document_id, unit_id, db_path=db_path)
    assert [block["text"] for block in reading["blocks"]] == [expected_text]
    material = _material(db_path, document_id, unit_id)
    harness = AuthorizedReadHarness(db_path, material)

    payload = harness.read({"documentId": document_id, "unitId": unit_id})
    segment = payload["segment"]
    assert payload["segmentCount"] == 1
    assert segment["text"] == expected_text
    assert segment["charCount"] == len(expected_text) == MAX_MATERIAL_CHARS
    assert segment["charStart"] == 0
    assert segment["charEnd"] == MAX_MATERIAL_CHARS
    assert payload["nextSegment"] is None
    assert len(payload["outline"]) == 1
    assert payload["outline"][0]["charCount"] == MAX_MATERIAL_CHARS


def test_segment_past_the_end_is_refused_and_bad_segments_hit_the_schema_gate(
    unit: tuple[Path, str, str],
) -> None:
    db_path, document_id, unit_id = unit
    material = _material(db_path, document_id, unit_id)
    harness = AuthorizedReadHarness(db_path, material)
    first = harness.read({"documentId": document_id, "unitId": unit_id})
    segment_count = first["segmentCount"]

    with pytest.raises(LookupError, match="该单元没有这一段"):
        harness.read(
            {"documentId": document_id, "unitId": unit_id, "segment": segment_count + 1}
        )

    invalid_segments = (
        (0, "minimum"),
        (-1, "minimum"),
        ("2", "type"),
        (True, "type"),
        (1.5, "type"),
    )
    for value, rule in invalid_segments:
        with pytest.raises(ToolNotAllowed) as excinfo:
            harness.read(
                {"documentId": document_id, "unitId": unit_id, "segment": value}
            )
        detail = excinfo.value.detail
        assert detail["reason"] == "invalid_arguments"
        assert detail["field"] == "segment"
        assert detail["rule"] == rule


def test_unlocatable_authorized_material_returns_no_fake_segment(
    unit: tuple[Path, str, str],
) -> None:
    db_path, document_id, _ = unit
    unlocatable_id = f"{document_id}-lu-unlocatable"
    timestamp = datetime.now(UTC).isoformat(timespec="seconds")
    with database.get_connection(db_path) as connection:
        insert_learning_unit(
            connection,
            id=unlocatable_id,
            document_id=document_id,
            title="不可定位单元",
            summary="",
            key_points_json="[]",
            difficulties_json="[]",
            source_refs_json=json.dumps(
                [{"page": 1, "excerpt": "", "chunkId": "chunk-missing"}]
            ),
            status="active",
            created_at=timestamp,
            updated_at=timestamp,
        )
        connection.commit()

    material = MaterialContext(
        document_id=document_id,
        learning_unit_id=unlocatable_id,
        content_revision_id="rev-authorized",
        document_title="资料",
        unit_title="不可定位单元",
        excerpt="",
        char_count=0,
        truncated=False,
        unit_status="UNLOCATABLE",
        fingerprint="material-fp",
        limitations=("无法可靠读取",),
    )
    harness = AuthorizedReadHarness(db_path, material)

    payload = harness.read(
        {"documentId": document_id, "unitId": unlocatable_id}
    )

    assert payload["status"] == "UNLOCATABLE"
    assert payload["limitations"]
    assert payload["segmentCount"] == 0
    assert payload["outline"] == []
    assert payload["segment"] is None
    assert payload["nextSegment"] is None
