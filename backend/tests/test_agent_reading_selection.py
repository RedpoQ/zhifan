"""#831: authorized reading selection preview, verification and run context."""

from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import agent as agent_api
from app.services import document_reading
from app.services.agent import learning_context, prompt as agent_prompt, wiring
from app.services.agent.fake_runtime import FakeRuntime
from app.services.agent.runtime_adapter import RuntimeStartRequest
from app.services.document_ingestion import ingest_parsed_document
from app.services.document_parsers import parse_markdown
from app.services.learning_unit_service import (
    generate_learning_units_for_document,
    save_learning_units,
)
from app.storage import database
from tests.agent_support import default_profile, make_services
from tests.support.database_bytes import checkpointed_bytes

SOURCE = (
    "# 第三章 推理\n\n"
    "## 第一节 相关性\n\n"
    "相关性不等于因果性，这是本段要记住的判断。\n\n"
    "重复词甲，重复词乙，重复词甲，是另一个段落。\n\n"
    "## 第二节 验证\n\n"
    "第二段的独有标记：验证要靠可复现的例子。\n"
)


def _ingest(
    tmp_path: Path, source: str = SOURCE
) -> tuple[Path, str, str, dict]:
    data_dir = tmp_path / "selection-data"
    db_path = data_dir / "index" / "zhifan.sqlite3"
    database.init_database(db_path)
    source_path = tmp_path / "selection.md"
    source_path.write_text(source, encoding="utf-8", newline="\n")
    ingested = ingest_parsed_document(
        parse_markdown(source_path), source_path, db_path=db_path, data_dir=data_dir
    )
    units = generate_learning_units_for_document(ingested.documentId, db_path=db_path)
    save_learning_units(ingested.documentId, units, db_path=db_path)
    assert len(units) == 1
    reading = document_reading.read_learning_unit(
        ingested.documentId, units[0].id, db_path=db_path
    )
    return db_path, ingested.documentId, units[0].id, reading


def _client() -> TestClient:
    app = FastAPI()
    app.include_router(agent_api.router, prefix="/api")
    return TestClient(app)


def _wire(db_path: Path, runtime: FakeRuntime):
    services, store, clock = make_services(
        runtime=runtime, profile=default_profile(), db_path=db_path
    )
    wiring.configure(services)
    return services, store, clock


def _block_containing(reading: dict, needle: str) -> dict:
    return next(block for block in reading["blocks"] if needle in block["text"])


def _query(db_path: Path, doc_id: str, unit_id: str, reading: dict, **overrides):
    block = _block_containing(reading, "相关性不等于因果性")
    text = block["text"]
    start = text.index("相关性不等于因果性")
    end = start + len("相关性不等于因果性")
    params = {
        "selectionDocumentId": doc_id,
        "selectionLearningUnitId": unit_id,
        "selectionContentRevisionId": reading["contentRevisionId"],
        "selectionBlockId": block["id"],
        "selectionCharStart": start,
        "selectionCharEnd": end,
        "selectionQuote": "相关性不等于因果性",
    }
    params.update(overrides)
    return params, block, start


def test_selection_preview_verifies_against_retained_text_without_writes(
    tmp_path: Path,
) -> None:
    db_path, doc_id, unit_id, reading = _ingest(tmp_path)
    _wire(db_path, FakeRuntime())
    client = _client()
    before = checkpointed_bytes(db_path)
    params, block, _ = _query(db_path, doc_id, unit_id, reading)

    response = client.get("/api/agent/learning-context", params=params)

    assert response.status_code == 200
    payload = response.json()
    selection = payload["selection"]
    assert payload["material"] is None
    assert selection["documentId"] == doc_id
    assert selection["learningUnitId"] == unit_id
    assert selection["contentRevisionId"] == reading["contentRevisionId"]
    assert selection["documentTitle"] == reading["documentTitle"]
    assert selection["unitTitle"] == reading["unitTitle"]
    assert selection["blockId"] == block["id"]
    assert selection["section"] == block["section"]
    assert selection["chunkIds"] == block["chunkIds"]
    assert selection["pageNumber"] is None
    assert selection["charStart"] == block["text"].index("相关性不等于因果性")
    assert selection["charEnd"] == selection["charStart"] + len("相关性不等于因果性")
    assert selection["quote"] == "相关性不等于因果性"
    assert selection["fingerprint"]
    assert payload["stamp"]["selectionFingerprint"] == selection["fingerprint"]
    assert payload["stamp"]["selectionBlockId"] == block["id"]
    assert payload["stamp"]["selectionRevisionId"] == reading["contentRevisionId"]
    assert checkpointed_bytes(db_path) == before


def test_selection_without_offsets_requires_a_unique_location(tmp_path: Path) -> None:
    db_path, doc_id, unit_id, reading = _ingest(tmp_path)
    _wire(db_path, FakeRuntime())
    client = _client()
    params, block, _ = _query(db_path, doc_id, unit_id, reading)
    for key in ("selectionCharStart", "selectionCharEnd"):
        params.pop(key)

    unique = client.get(
        "/api/agent/learning-context",
        params={**params, "selectionQuote": "本段要记住的判断"},
    )
    assert unique.status_code == 200
    assert unique.json()["selection"]["quote"] == "本段要记住的判断"
    expected_start = block["text"].index("本段要记住的判断")
    assert unique.json()["selection"]["charStart"] == expected_start

    repeat_block = _block_containing(reading, "重复词甲")
    ambiguous = client.get(
        "/api/agent/learning-context",
        params={
            **params,
            "selectionBlockId": repeat_block["id"],
            "selectionQuote": "重复词甲",
        },
    )
    assert ambiguous.status_code == 422
    detail = ambiguous.json()["detail"]
    assert detail["code"] == "VALIDATION_FAILED"
    assert detail["reason"] == "ambiguous_selection"


def test_selection_rejects_empty_over_limit_out_of_bounds_and_stale_revision(
    tmp_path: Path,
) -> None:
    db_path, doc_id, unit_id, reading = _ingest(tmp_path)
    _wire(db_path, FakeRuntime())
    client = _client()
    base, block, _ = _query(db_path, doc_id, unit_id, reading)

    empty = client.get(
        "/api/agent/learning-context",
        params={**base, "selectionQuote": "   "},
    )
    assert empty.status_code == 422
    assert empty.json()["detail"]["code"] == "VALIDATION_FAILED"

    over_limit = client.get(
        "/api/agent/learning-context",
        params={
            **base,
            "selectionCharStart": 0,
            "selectionCharEnd": 601,
            "selectionQuote": "字" * 601,
        },
    )
    assert over_limit.status_code == 422
    assert over_limit.json()["detail"]["limit"] == (
        learning_context.selection_context.MAX_SELECTION_CHARS
    )

    other_block = next(
        item for item in reading["blocks"] if item["id"] != block["id"]
    )
    wrong_block = client.get(
        "/api/agent/learning-context",
        params={
            **base,
            "selectionBlockId": other_block["id"],
            "selectionCharStart": 0,
            "selectionCharEnd": 3,
            "selectionQuote": other_block["text"][:3],
        },
    )
    assert wrong_block.status_code == 200

    quote_in_other_block = client.get(
        "/api/agent/learning-context",
        params={
            **base,
            "selectionBlockId": other_block["id"],
            "selectionCharStart": 0,
            "selectionCharEnd": len("相关性不等于因果性"),
            "selectionQuote": "相关性不等于因果性",
        },
    )
    assert quote_in_other_block.status_code == 422

    outside = client.get(
        "/api/agent/learning-context",
        params={**base, "selectionBlockId": "block-does-not-exist"},
    )
    assert outside.status_code == 422
    assert outside.json()["detail"]["code"] == "VALIDATION_FAILED"

    out_of_range = client.get(
        "/api/agent/learning-context",
        params={
            **base,
            "selectionCharStart": len(block["text"]) - 2,
            "selectionCharEnd": len(block["text"]) + 5,
        },
    )
    assert out_of_range.status_code == 422
    assert "超出" in out_of_range.json()["detail"]["message"]

    mismatch = client.get(
        "/api/agent/learning-context",
        params={**base, "selectionQuote": "与原文不一致的文本", "selectionCharStart": 0, "selectionCharEnd": 8},
    )
    assert mismatch.status_code == 422

    stale = client.get(
        "/api/agent/learning-context",
        params={**base, "selectionContentRevisionId": "rev-old"},
    )
    assert stale.status_code == 409
    assert stale.json()["detail"]["code"] == "STALE_CONTEXT"

    missing = client.get(
        "/api/agent/learning-context",
        params={
            **base,
            "selectionDocumentId": doc_id,
            "selectionLearningUnitId": "unit-missing",
        },
    )
    assert missing.status_code == 404
    assert missing.json()["detail"]["code"] == "RESOURCE_NOT_FOUND"


def test_run_sends_only_the_confirmed_selection_and_prompt_carries_provenance(
    tmp_path: Path,
) -> None:
    db_path, doc_id, unit_id, reading = _ingest(tmp_path)
    runtime = FakeRuntime()
    _wire(db_path, runtime)
    client = _client()
    params, block, _ = _query(db_path, doc_id, unit_id, reading)

    preview = client.get("/api/agent/learning-context", params=params)
    assert preview.status_code == 200
    preview_body = preview.json()
    descriptor = {
        "documentId": doc_id,
        "learningUnitId": unit_id,
        "contentRevisionId": reading["contentRevisionId"],
        "blockId": block["id"],
        "charStart": preview_body["selection"]["charStart"],
        "charEnd": preview_body["selection"]["charEnd"],
        "quote": "相关性不等于因果性",
    }

    response = client.post(
        "/api/agent/runs",
        json={
            "input": "这里什么意思？",
            "runtimeKind": "fake",
            "context": {"selection": descriptor, **preview_body["stamp"]},
        },
    )

    assert response.status_code == 202
    body = response.json()
    assert body["learningContext"]["selection"] == preview_body["selection"]
    assert body["learningContext"]["material"] is None
    request: RuntimeStartRequest = runtime.start_requests[0]
    sent_context = request.context["learningContext"]
    assert sent_context["selection"] == preview_body["selection"]
    assert sent_context["stamp"] == preview_body["stamp"]

    prompt_text = agent_prompt.build_prompt(request)
    assert agent_prompt.SECTION_SELECTION in prompt_text
    assert preview_body["selection"]["quote"] in prompt_text
    assert reading["documentTitle"] in prompt_text
    assert reading["unitTitle"] in prompt_text
    assert reading["contentRevisionId"] in prompt_text
    assert block["id"] in prompt_text
    assert "第二段的独有标记" not in prompt_text
    assert "未选中的正文和其他窗格没有发送" in prompt_text
    assert "【数据·学习材料节选" not in prompt_text


def test_run_refuses_a_selection_stamp_that_does_not_match_the_preview(
    tmp_path: Path,
) -> None:
    db_path, doc_id, unit_id, reading = _ingest(tmp_path)
    runtime = FakeRuntime()
    _wire(db_path, runtime)
    client = _client()
    params, block, _ = _query(db_path, doc_id, unit_id, reading)
    preview = client.get("/api/agent/learning-context", params=params)
    preview_body = preview.json()
    changed_quote = "本段要记住的判断"
    start = block["text"].index(changed_quote)
    descriptor = {
        "documentId": doc_id,
        "learningUnitId": unit_id,
        "contentRevisionId": reading["contentRevisionId"],
        "blockId": block["id"],
        "charStart": start,
        "charEnd": start + len(changed_quote),
        "quote": changed_quote,
    }

    response = client.post(
        "/api/agent/runs",
        json={
            "input": "这里什么意思？",
            "runtimeKind": "fake",
            "context": {"selection": descriptor, **preview_body["stamp"]},
        },
    )

    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "STALE_CONTEXT"
    assert runtime.start_requests == []


def test_run_refuses_missing_stamp_and_malformed_selection(tmp_path: Path) -> None:
    db_path, doc_id, unit_id, reading = _ingest(tmp_path)
    runtime = FakeRuntime()
    _wire(db_path, runtime)
    client = _client()
    params, block, _ = _query(db_path, doc_id, unit_id, reading)
    descriptor = {
        "documentId": doc_id,
        "learningUnitId": unit_id,
        "contentRevisionId": reading["contentRevisionId"],
        "blockId": block["id"],
        "quote": "相关性不等于因果性",
    }

    missing_stamp = client.post(
        "/api/agent/runs",
        json={
            "input": "这里什么意思？",
            "runtimeKind": "fake",
            "context": {"selection": descriptor},
        },
    )
    assert missing_stamp.status_code == 422
    assert missing_stamp.json()["detail"]["details"]["missingFields"]

    extra_field = client.post(
        "/api/agent/runs",
        json={
            "input": "这里什么意思？",
            "runtimeKind": "fake",
            "context": {
                "selection": {**descriptor, "screenText": "整屏内容"},
                **client.get("/api/agent/learning-context", params=params).json()["stamp"],
            },
        },
    )
    assert extra_field.status_code == 422
    assert extra_field.json()["detail"]["code"] == "VALIDATION_FAILED"
    assert runtime.start_requests == []


def test_no_selection_and_global_preview_keep_existing_shape(tmp_path: Path) -> None:
    db_path, doc_id, unit_id, reading = _ingest(tmp_path)
    _wire(db_path, FakeRuntime())
    client = _client()

    plain = client.get("/api/agent/learning-context")
    assert plain.status_code == 200
    assert plain.json()["selection"] is None
    assert plain.json()["material"] is None

    global_preview = client.get("/api/agent/learning-context", params={"scope": "global"})
    assert global_preview.status_code == 200
    assert global_preview.json()["selection"] is None
    assert global_preview.json()["stamp"]["contextFingerprint"]

    combined = client.get(
        "/api/agent/learning-context",
        params={"scope": "global", **{k: v for k, v in _query(db_path, doc_id, unit_id, reading)[0].items()}},
    )
    assert combined.status_code == 422
    assert combined.json()["detail"]["code"] == "VALIDATION_FAILED"


def test_selection_cannot_combine_with_a_different_material_unit(tmp_path: Path) -> None:
    db_path, doc_id, unit_id, reading = _ingest(tmp_path)
    _wire(db_path, FakeRuntime())
    client = _client()
    params, _, _ = _query(db_path, doc_id, unit_id, reading)

    other_source = tmp_path / "other.md"
    other_source.write_text("# 另一份资料\n\n另一单元的正文。\n", encoding="utf-8", newline="\n")
    other = ingest_parsed_document(
        parse_markdown(other_source),
        other_source,
        db_path=db_path,
        data_dir=tmp_path / "selection-data",
    )
    other_units = generate_learning_units_for_document(other.documentId, db_path=db_path)
    save_learning_units(other.documentId, other_units, db_path=db_path)

    response = client.get(
        "/api/agent/learning-context",
        params={**params, "documentId": other.documentId, "learningUnitId": other_units[0].id},
    )
    assert response.status_code == 409
    detail = response.json()["detail"]
    assert detail["code"] == "REVISION_CONFLICT"
    assert detail["mismatchedFields"] == [
        "selection.documentId",
        "selection.learningUnitId",
    ]

SOURCE_NON_BMP = (
    "# 非BMP讲义\n\n"
    "## 第一节 相关\n\n"
    "𠀀😀  相关性𠮷不等于因果性  𠮷𠀀后置标记。\n"
)


def test_selection_uses_unicode_code_points_for_non_bmp_offsets_and_prompt(
    tmp_path: Path,
) -> None:
    db_path, doc_id, unit_id, reading = _ingest(tmp_path, SOURCE_NON_BMP)
    runtime = FakeRuntime()
    _wire(db_path, runtime)
    client = _client()
    block = _block_containing(reading, "相关性𠮷不等于因果性")
    text = block["text"]
    quote = "相关性𠮷不等于因果性"
    start = text.index(quote)
    end = start + len(quote)
    utf16_start = len(text[:start].encode("utf-16-le")) // 2
    utf16_end = utf16_start + len(quote.encode("utf-16-le")) // 2
    assert (utf16_start, utf16_end) != (start, end)
    params = {
        "selectionDocumentId": doc_id,
        "selectionLearningUnitId": unit_id,
        "selectionContentRevisionId": reading["contentRevisionId"],
        "selectionBlockId": block["id"],
        "selectionCharStart": start,
        "selectionCharEnd": end,
        "selectionQuote": quote,
    }

    accepted = client.get("/api/agent/learning-context", params=params)
    assert accepted.status_code == 200
    selection = accepted.json()["selection"]
    assert selection["quote"] == quote
    assert selection["charStart"] == start
    assert selection["charEnd"] == end

    wrong_utf16 = client.get(
        "/api/agent/learning-context",
        params={
            **params,
            "selectionCharStart": utf16_start,
            "selectionCharEnd": utf16_end,
        },
    )
    assert wrong_utf16.status_code == 422
    assert wrong_utf16.json()["detail"]["code"] == "VALIDATION_FAILED"

    untrimmed = client.get(
        "/api/agent/learning-context",
        params={
            **params,
            "selectionCharStart": start - 1,
            "selectionCharEnd": end + 1,
            "selectionQuote": text[start - 1 : end + 1],
        },
    )
    assert untrimmed.status_code == 422

    preview_body = accepted.json()
    response = client.post(
        "/api/agent/runs",
        json={
            "input": "这里什么意思？",
            "runtimeKind": "fake",
            "context": {
                "selection": {
                    "documentId": doc_id,
                    "learningUnitId": unit_id,
                    "contentRevisionId": reading["contentRevisionId"],
                    "blockId": block["id"],
                    "charStart": selection["charStart"],
                    "charEnd": selection["charEnd"],
                    "quote": quote,
                },
                **preview_body["stamp"],
            },
        },
    )

    assert response.status_code == 202
    assert response.json()["learningContext"]["selection"] == selection
    request: RuntimeStartRequest = runtime.start_requests[0]
    prompt_text = agent_prompt.build_prompt(request)
    assert quote in prompt_text
    assert f"字符 {start}–{end}" in prompt_text
    assert "𠀀后置标记" not in prompt_text


def test_selection_limit_counts_unicode_code_points_600_ok_601_refused(
    tmp_path: Path,
) -> None:
    six_hundred = "😀" * learning_context.selection_context.MAX_SELECTION_CHARS
    six_hundred_one = "𠮷" * (
        learning_context.selection_context.MAX_SELECTION_CHARS + 1
    )
    source = (
        "# 上限讲义\n\n"
        "## 第一节 上限\n\n"
        f"{six_hundred}\n\n"
        f"{six_hundred_one}\n"
    )
    db_path, doc_id, unit_id, reading = _ingest(tmp_path, source)
    _wire(db_path, FakeRuntime())
    client = _client()
    block = _block_containing(reading, six_hundred)
    over_block = _block_containing(reading, six_hundred_one)
    base = {
        "selectionDocumentId": doc_id,
        "selectionLearningUnitId": unit_id,
        "selectionContentRevisionId": reading["contentRevisionId"],
    }

    accepted = client.get(
        "/api/agent/learning-context",
        params={
            **base,
            "selectionBlockId": block["id"],
            "selectionCharStart": 0,
            "selectionCharEnd": learning_context.selection_context.MAX_SELECTION_CHARS,
            "selectionQuote": six_hundred,
        },
    )
    assert accepted.status_code == 200
    assert accepted.json()["selection"]["charEnd"] == (
        learning_context.selection_context.MAX_SELECTION_CHARS
    )

    refused = client.get(
        "/api/agent/learning-context",
        params={
            **base,
            "selectionBlockId": over_block["id"],
            "selectionCharStart": 0,
            "selectionCharEnd": learning_context.selection_context.MAX_SELECTION_CHARS + 1,
            "selectionQuote": six_hundred_one,
        },
    )
    assert refused.status_code == 422
    detail = refused.json()["detail"]
    assert detail["code"] == "VALIDATION_FAILED"
    assert detail["limit"] == learning_context.selection_context.MAX_SELECTION_CHARS
    assert detail["length"] == (
        learning_context.selection_context.MAX_SELECTION_CHARS + 1
    )
