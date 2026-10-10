"""Read persisted revision material only. No parsing, generation or history writes."""
from __future__ import annotations

import json
import re
import sqlite3
from pathlib import Path

from .source_traceability import get_chunk_sources


def _validate_block_ranges(content: str, sources: list[dict], start: int, end: int) -> None:
    """Only parser-declared DOCX table separators may be unattributed.

    The resolver validates each source atom, not the gaps between table cells.
    Check those gaps here before presenting the entire block as effective text.
    """
    cursor = start
    previous = None
    for source in sources:
        a, b = source["chunkCharRange"]
        if source["blockCharRange"] != [a - start, b - start]:
            raise ValueError("block/chunk range mismatch")
        locator = source["locator"]
        separator = ""
        if previous is not None:
            if locator.get("format") != "docx" or "rowOrdinal" not in locator:
                raise ValueError("unexpected multi-atom block")
            if any(locator[key] != previous[key] for key in ("format", "part", "bodyChildOrdinal")):
                raise ValueError("inconsistent table identity")
            position = tuple(locator[key] for key in ("rowOrdinal", "cellOrdinal", "paragraphOrdinal"))
            row, cell, paragraph = (previous[key] for key in ("rowOrdinal", "cellOrdinal", "paragraphOrdinal"))
            if position == (row, cell, paragraph + 1):
                separator = "\n"
            elif position == (row, cell + 1, 1):
                separator = " | "
            elif position == (row + 1, 1, 1):
                separator = "\n"
            else:
                raise ValueError("missing or reordered table atom")
        elif "rowOrdinal" in locator and any(locator[key] != 1 for key in ("rowOrdinal", "cellOrdinal", "paragraphOrdinal")):
            raise ValueError("missing initial table atom")
        if a < cursor or content[cursor:a] != separator:
            raise ValueError("unattributed block content")
        cursor = b
        previous = locator
    if cursor != end:
        raise ValueError("unattributed block tail")


def read_learning_unit(document_id: str, unit_id: str, *, db_path: Path | str) -> dict:
    connection = sqlite3.connect(Path(db_path).resolve().as_uri() + "?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    try:
        unit = connection.execute("SELECT * FROM learning_units WHERE id = ? AND document_id = ?", (unit_id, document_id)).fetchone()
        doc = connection.execute("SELECT * FROM documents WHERE id = ?", (document_id,)).fetchone()
    finally:
        connection.close()
    if unit is None or doc is None:
        raise LookupError("学习单元或文档不存在。")
    revision = unit["content_revision_id"]
    result = {"documentId": document_id, "learningUnitId": unit_id,
              "contentRevisionId": revision, "documentTitle": "资料（该修订标题不可定位）",
              "unitTitle": unit["title"], "status": "UNLOCATABLE", "blocks": [],
              "limitations": []}
    try:
        if not revision or not re.fullmatch(r"[A-Za-z0-9_-]+", revision):
            raise ValueError("missing revision")
        directory = Path(doc["file_path"]).parent
        metadata = json.loads((directory / "metadata.json").read_text(encoding="utf-8"))
        if metadata.get("contentRevisionId") != revision:
            directory = directory / "revisions" / revision
            metadata = json.loads((directory / "metadata.json").read_text(encoding="utf-8"))
        if metadata.get("documentId") != document_id or metadata.get("contentRevisionId") != revision:
            raise ValueError("revision mismatch")
        title = metadata["title"]
        if not isinstance(title, str):
            raise ValueError("invalid revision title")
        result["documentTitle"] = title
        rows = [json.loads(line) for line in (directory / "chunks.jsonl").read_text(encoding="utf-8").splitlines()]
        refs = json.loads(unit["source_refs_json"] or "[]")
        ids = {ref["chunkId"] for ref in refs}
        selected = [row for row in rows if row["id"] in ids]
        if not ids or len(selected) != len(ids):
            raise ValueError("missing chunks")
        if any(row.get("documentId") != document_id or row.get("contentRevisionId") != revision for row in selected):
            raise ValueError("chunk revision mismatch")
        suffix = Path(metadata["fileName"]).suffix.lower()
        blocks = []
        if suffix in (".md", ".markdown", ".docx"):
            seen = {}
            for row in selected:
                resolved = get_chunk_sources(document_id, revision, row["id"], db_path=db_path)
                if resolved["status"] != "RESOLVED":
                    raise ValueError("unresolved sources")
                groups = {}
                for source in resolved["sources"]:
                    groups.setdefault(source["blockId"], []).append(source)
                cursor = 0
                for block_index, (block_id, sources) in enumerate(groups.items()):
                    start = min(s["chunkCharRange"][0] for s in sources)
                    end = max(s["chunkCharRange"][1] for s in sources)
                    # Only the chunker's declared inter-block newline may be
                    # omitted. Never silently discard unattributed text.
                    if row["content"][cursor:start] != ("\n" if block_index else "") or start < cursor:
                        raise ValueError("unattributed chunk content")
                    cursor = end
                    _validate_block_ranges(row["content"], sources, start, end)
                    text = row["content"][start:end]
                    identity = [(s["locator"], s["quoteSha256"]) for s in sources]
                    if block_id in seen:
                        previous = seen[block_id]
                        if previous[0] != text or previous[1] != identity:
                            raise ValueError("inconsistent overlapping block")
                        previous[2]["chunkIds"].append(row["id"])
                        continue
                    block = {"id": block_id, "text": text, "section": row["section"],
                             "chunkIds": [row["id"]], "locationType": "logical",
                             "sources": sources}
                    seen[block_id] = (text, identity, block)
                    blocks.append(block)
                if cursor != len(row["content"]):
                    raise ValueError("unattributed chunk tail")
            result["status"] = "RESOLVED"
            result["limitations"] = ["文本型阅读；标题和表格以基础文本结构展示，不还原原始版面。"]
        elif suffix in (".pdf", ".pptx"):
            pages = [json.loads(line) for line in (directory / "pages.jsonl").read_text(encoding="utf-8").splitlines()]
            numbers = {n for row in selected for n in range(row["pageStart"], row["pageEnd"] + 1)}
            for page in pages:
                if page["pageNumber"] not in numbers:
                    continue
                if page["documentId"] != document_id:
                    raise ValueError("page document mismatch")
                blocks.append({"id": page["id"], "text": page["text"], "section": None,
                               "chunkIds": [r["id"] for r in selected if r["pageStart"] <= page["pageNumber"] <= r["pageEnd"]],
                               "locationType": "page" if suffix == ".pdf" else "slide",
                               "number": page["pageNumber"], "sources": []})
            located = {b["number"] for b in blocks}
            if not blocks or len(located) != len(blocks):
                raise ValueError("missing or duplicate pages")
            if numbers != located:
                # Missing is not safely distinguishable from an omitted blank
                # slide in legacy PPTX. Fail closed rather than silently skip.
                raise ValueError("incomplete page scope")
            result["status"] = "PAGE_SCOPE"
            result["limitations"] = ["显示该单元覆盖的完整页/幻灯片，可能包含相邻单元内容；已有存储不支持精确字符定位。",
                                      "PDF 使用已提取文本顺序，不保证复杂多栏版面顺序。" if suffix == ".pdf" else
                                      "PPTX 仅提取文本框和基础表格；不还原位置、项目符号层级、动画、图片、图表、组合对象或备注。"]
        else:
            raise ValueError("unsupported format")
        result["blocks"] = blocks
    except (OSError, ValueError, KeyError, TypeError, IndexError, AttributeError):
        result.update(status="UNLOCATABLE", blocks=[], limitations=["该修订的来源结构缺失或不匹配，无法可靠读取；未替换为当前版本。"])
    return result
