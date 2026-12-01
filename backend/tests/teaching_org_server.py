"""Isolated loopback server for the teaching-organization browser check.

Seeds the three states one real page path has to distinguish, all inside a
temporary data directory (never the user's learning database):

* ``empty``  - an imported Markdown document with no TeachingGroup yet;
* ``units``  - the same document after one explicit organization request;
* ``legacy`` - a document whose chapters were written by the pre-#287 import
  path (rows inserted directly, no explicit action in this process).

It prints one ``TEACHING_ORG_FIXTURES=`` line so the Node driver can assert on
real ids instead of guessing.
"""
import json
import os
import sqlite3
import sys
from datetime import UTC, datetime
from pathlib import Path

import uvicorn

from app import main
from app.storage import database
from env_isolation import isolated_test_data_directory

MARKDOWN = """# 计算机网络基础

## 一、分层模型

网络分层把通信问题拆成若干可独立演进的层。每一层只依赖下一层提供的服务，
因此实现可以替换而接口保持稳定。分层的代价是层间开销与信息冗余。

## 二、TCP 与 UDP

TCP 提供面向连接的可靠字节流；UDP 提供无连接的数据报。可靠性来自确认与重传，
而不是来自网络本身。端到端原则说明可靠性应当放在端点实现。

## 三、拥塞控制

拥塞控制关注网络整体负载，流量控制关注接收方缓冲。两者目标不同，混用会
导致误解。慢启动、拥塞避免、快速重传与快速恢复构成一个完整的控制回路。
"""


def _upload(client, name: str) -> str:
    response = client.post(
        "/api/documents/upload",
        files={"file": (name, MARKDOWN.encode("utf-8"), "text/markdown")},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "ready", body
    return body["documentId"]


def _insert_legacy_units(db_path: Path, document_id: str) -> None:
    """Rows exactly as the pre-#287 import path wrote them (no section anchors)."""

    timestamp = datetime.now(UTC).isoformat(timespec="seconds")
    with sqlite3.connect(db_path) as conn:
        conn.row_factory = sqlite3.Row
        revision = conn.execute(
            "SELECT current_content_revision_id FROM documents WHERE id = ?;",
            (document_id,),
        ).fetchone()[0]
        chunks = conn.execute(
            "SELECT id, page_start, section, content FROM chunks WHERE document_id = ?"
            " ORDER BY page_start, id;",
            (document_id,),
        ).fetchall()
        group = chunks[: max(1, len(chunks) // 2)]
        unit_id = f"{document_id}-{revision}-lu-0001"
        conn.execute(
            "INSERT INTO learning_units (id, document_id, title, summary, key_points_json,"
            " difficulties_json, source_refs_json, content_revision_id, status, created_at,"
            " updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);",
            (
                unit_id,
                document_id,
                "旧版章节：分层模型",
                "旧版导入路径直接写下的章节。",
                json.dumps([], ensure_ascii=False),
                json.dumps([], ensure_ascii=False),
                json.dumps(
                    [
                        {
                            "page": int(row["page_start"]),
                            "excerpt": str(row["content"])[:120],
                            "chunkId": str(row["id"]),
                        }
                        for row in group
                    ],
                    ensure_ascii=False,
                ),
                revision,
                "active",
                timestamp,
                timestamp,
            ),
        )
        conn.commit()


if __name__ == "__main__":
    with isolated_test_data_directory("zhifan-teaching-org-test-") as directory:
        root = Path(directory)
        db_path = root / "index" / "zhifan.sqlite3"
        database.get_default_data_dir = lambda: root
        database.get_default_database_path = lambda: db_path
        main.get_default_database_path = database.get_default_database_path
        os.environ.pop("ZHIFAN_DESKTOP_MODE", None)
        os.environ.pop("DEEPSEEK_API_KEY", None)
        os.environ.pop("ZHIFAN_LLM_API_KEY", None)
        os.environ.pop("OPENAI_API_KEY", None)

        from fastapi.testclient import TestClient

        client = TestClient(main.app)
        empty_document = _upload(client, "network-empty.md")
        organized_document = _upload(client, "network-organized.md")
        organized = client.post(
            f"/api/documents/{organized_document}/generate-learning-units", json={}
        )
        assert organized.status_code == 200, organized.text
        assert organized.json()["created"] >= 1, organized.text
        legacy_document = _upload(client, "network-legacy.md")
        _insert_legacy_units(db_path, legacy_document)

        print(
            "TEACHING_ORG_FIXTURES="
            + json.dumps(
                {
                    "empty": empty_document,
                    "units": organized_document,
                    "legacy": legacy_document,
                    "dbPath": str(db_path),
                }
            ),
            flush=True,
        )
        uvicorn.run(main.app, host="127.0.0.1", port=int(sys.argv[1]), log_level="warning")
