"""POST /api/documents/{document_id}/ask 测试。

使用 monkeypatch 替换 model_access.require_client() 和 ask_document_question()，
不真实调用 DeepSeek，不读取真实环境变量，不写入真实 data/。
"""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Iterator

import pytest
from fastapi.testclient import TestClient

from app.api import documents
from app.main import app
from app.services import model_access
from app.services.agent import wiring
from app.services.agent.memory_store import MemoryAgentStore
from app.services.agent.runtime_adapter import RuntimeConfigSnapshot
from app.services.agent.usage_service import UsageService
from app.services.question_answering import Citation, DocumentAnswer
from app.storage import connection as storage_connection, database, init_database

client = TestClient(app)


@pytest.fixture(autouse=True)
def _patch_paths(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    data_dir = tmp_path / "data"
    db_path = data_dir / "index" / "zhifan.sqlite3"
    monkeypatch.setattr(database, "get_default_data_dir", lambda: data_dir)
    monkeypatch.setattr(database, "get_default_database_path", lambda: db_path)


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------

def _ready_doc(document_id: str = "doc_001") -> dict[str, Any]:
    return {"id": document_id, "status": "ready", "title": "Test"}


def _processing_doc(document_id: str = "doc_001") -> dict[str, Any]:
    return {"id": document_id, "status": "processing", "title": "Test"}


def _fake_get_document(doc_row: dict[str, Any] | None):
    """返回一个替换 get_document 的工厂函数。"""

    def _get_document(conn: Any, document_id: str) -> dict[str, Any] | None:
        if doc_row is None:
            return None
        if doc_row["id"] == document_id:
            return doc_row
        return None

    return _get_document


def _fake_connection_context(doc_row: dict[str, Any] | None):
    """返回一个替换 get_connection 的上下文管理器工厂。"""

    class _FakeConn:
        pass

    class _FakeContextManager:
        def __enter__(self) -> _FakeConn:
            return _FakeConn()

        def __exit__(self, *args: Any) -> None:
            pass

        def close(self) -> None:
            # The endpoint now opens connections through database.connection(),
            # which closes on exit; the double has to tolerate that close().
            pass

    def _get_connection(db_path: Any = None) -> _FakeContextManager:
        return _FakeContextManager()

    return _get_connection


def _answered_result(
    document_id: str = "doc_001",
    question: str = "什么是机器学习？",
    answer: str = "机器学习是人工智能的一个分支。",
) -> DocumentAnswer:
    return DocumentAnswer(
        document_id=document_id,
        question=question,
        answer=answer,
        citations=[
            Citation(page_number=1, chunk_id="doc_001-chunk-0001", quote="Machine learning is..."),
            Citation(page_number=2, chunk_id="doc_001-chunk-0002", quote="Deep learning uses..."),
        ],
        context_chunks=[],
        status="answered",
        error_message=None,
    )


def _no_context_result(
    document_id: str = "doc_001",
    question: str = "什么是量子计算？",
) -> DocumentAnswer:
    return DocumentAnswer(
        document_id=document_id,
        question=question,
        answer="",
        citations=[],
        context_chunks=[],
        status="no_context",
        error_message="未找到与问题相关的原文内容。",
    )


def _llm_failed_result(
    document_id: str = "doc_001",
    question: str = "什么是机器学习？",
) -> DocumentAnswer:
    return DocumentAnswer(
        document_id=document_id,
        question=question,
        answer="",
        citations=[],
        context_chunks=[],
        status="llm_failed",
        error_message="请求超时。",
    )


def _patch_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """替换模型可用性判据，使其不读取真实配置或环境变量。

    端点现在走 ``require_access()`` 拿快照（记账需要 provider/model），所以替换的
    是它而不是 ``require_client()``；``snapshot`` 留空即「本用例不写记账行」。
    """
    monkeypatch.setattr(
        model_access,
        "require_access",
        lambda conversation_id=None: model_access.ModelAccess(
            ready=True,
            client=SimpleNamespace(),
            provenance="stub",
            model_id="stub",
        ),
    )


def _raise_unavailable():
    raise model_access.ModelUnavailable("no_profile")


def _patch_document(
    monkeypatch: pytest.MonkeyPatch,
    doc_row: dict[str, Any] | None,
) -> None:
    """替换 get_connection 和 get_document。"""
    monkeypatch.setattr(
        database,
        "get_connection",
        _fake_connection_context(doc_row),
    )
    monkeypatch.setattr(
        documents,
        "get_document",
        _fake_get_document(doc_row),
    )


# ---------------------------------------------------------------------------
# answered → 200
# ---------------------------------------------------------------------------


def test_answered_returns_200(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_document(monkeypatch, _ready_doc())
    _patch_env(monkeypatch)

    monkeypatch.setattr(
        documents,
        "ask_document_question",
        lambda **kwargs: _answered_result(),
    )

    response = client.post(
        "/api/documents/doc_001/ask",
        json={"question": "什么是机器学习？"},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["documentId"] == "doc_001"
    assert body["question"] == "什么是机器学习？"
    assert body["answer"] == "机器学习是人工智能的一个分支。"
    assert body["status"] == "answered"
    assert body["errorMessage"] is None
    assert len(body["citations"]) == 2
    assert body["citations"][0]["pageNumber"] == 1
    assert body["citations"][0]["chunkId"] == "doc_001-chunk-0001"
    assert body["citations"][0]["quote"] == "Machine learning is..."


# ---------------------------------------------------------------------------
# no_context → 200
# ---------------------------------------------------------------------------


def test_no_context_returns_200(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_document(monkeypatch, _ready_doc())
    _patch_env(monkeypatch)

    monkeypatch.setattr(
        documents,
        "ask_document_question",
        lambda **kwargs: _no_context_result(),
    )

    response = client.post(
        "/api/documents/doc_001/ask",
        json={"question": "什么是量子计算？"},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "no_context"
    assert body["answer"] == "资料中没有检索到足够相关内容，无法基于当前资料回答。"
    assert body["citations"] == []
    assert body["errorMessage"] == "未找到与问题相关的原文内容。"


# ---------------------------------------------------------------------------
# 空 question → 422
# ---------------------------------------------------------------------------


def test_empty_question_returns_422(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_document(monkeypatch, _ready_doc())

    response = client.post(
        "/api/documents/doc_001/ask",
        json={"question": ""},
    )

    assert response.status_code == 422
    body = response.json()
    assert body["detail"]["code"] == "INVALID_QUESTION"


def test_whitespace_question_returns_422(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_document(monkeypatch, _ready_doc())

    response = client.post(
        "/api/documents/doc_001/ask",
        json={"question": "   "},
    )

    assert response.status_code == 422
    body = response.json()
    assert body["detail"]["code"] == "INVALID_QUESTION"


# ---------------------------------------------------------------------------
# topK 校验
# ---------------------------------------------------------------------------


def test_default_top_k_is_5(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_document(monkeypatch, _ready_doc())
    _patch_env(monkeypatch)

    captured: dict[str, Any] = {}

    def fake_ask(**kwargs: Any) -> DocumentAnswer:
        captured.update(kwargs)
        return _answered_result()

    monkeypatch.setattr(documents, "ask_document_question", fake_ask)

    client.post(
        "/api/documents/doc_001/ask",
        json={"question": "什么是机器学习？"},
    )

    assert captured.get("top_k") == 5


def test_top_k_zero_returns_422(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_document(monkeypatch, _ready_doc())

    response = client.post(
        "/api/documents/doc_001/ask",
        json={"question": "什么是机器学习？", "topK": 0},
    )

    assert response.status_code == 422


def test_top_k_over_10_returns_422(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_document(monkeypatch, _ready_doc())

    response = client.post(
        "/api/documents/doc_001/ask",
        json={"question": "什么是机器学习？", "topK": 11},
    )

    assert response.status_code == 422


# ---------------------------------------------------------------------------
# document 不存在 → 404
# ---------------------------------------------------------------------------


def test_document_not_found_returns_404(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_document(monkeypatch, None)

    response = client.post(
        "/api/documents/nonexistent/ask",
        json={"question": "什么是机器学习？"},
    )

    assert response.status_code == 404
    body = response.json()
    assert body["detail"]["code"] == "DOCUMENT_NOT_FOUND"


# ---------------------------------------------------------------------------
# document 非 ready → 409
# ---------------------------------------------------------------------------


def test_document_not_ready_returns_409(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_document(monkeypatch, _processing_doc())

    response = client.post(
        "/api/documents/doc_001/ask",
        json={"question": "什么是机器学习？"},
    )

    assert response.status_code == 409
    body = response.json()
    assert body["detail"]["code"] == "DOCUMENT_NOT_READY"


# ---------------------------------------------------------------------------
# 没有可用模型 → 503，响应体与其它两个 AI 端点完全相同
# ---------------------------------------------------------------------------


def test_llm_not_configured_returns_503(monkeypatch: pytest.MonkeyPatch) -> None:
    """One body for "no model": the same code/reason/message/entry as every other caller.

    ``monkeypatch.setattr`` is the only mutation: a plain module attribute
    assignment before it would be recorded as the "old" value and leak into every
    later test in the same process.
    """

    _patch_document(monkeypatch, _ready_doc())
    monkeypatch.setattr(model_access, "require_client", _raise_unavailable)

    response = client.post(
        "/api/documents/doc_001/ask",
        json={"question": "什么是机器学习？"},
    )

    assert response.status_code == 503
    assert response.json()["detail"] == {
        "code": "MODEL_NOT_CONFIGURED",
        "reason": "no_profile",
        "message": model_access.UNAVAILABLE_MESSAGE,
        "settingsPath": "/settings?tab=settings-learning",
    }


def test_llm_not_configured_does_not_call_service(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_document(monkeypatch, _ready_doc())
    monkeypatch.setattr(model_access, "require_client", _raise_unavailable)

    def _unexpected_call(**kwargs: Any) -> DocumentAnswer:
        raise AssertionError("LLM 未配置时不应继续调用 ask_document_question")

    monkeypatch.setattr(documents, "ask_document_question", _unexpected_call)

    response = client.post(
        "/api/documents/doc_001/ask",
        json={"question": "什么是机器学习？"},
    )

    assert response.status_code == 503


# ---------------------------------------------------------------------------
# ask_document_question 返回 llm_failed → 502
# ---------------------------------------------------------------------------


def test_llm_failed_returns_502(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_document(monkeypatch, _ready_doc())
    _patch_env(monkeypatch)

    monkeypatch.setattr(
        documents,
        "ask_document_question",
        lambda **kwargs: _llm_failed_result(),
    )

    response = client.post(
        "/api/documents/doc_001/ask",
        json={"question": "什么是机器学习？"},
    )

    assert response.status_code == 502
    body = response.json()
    assert body["detail"]["code"] == "LLM_FAILED"
    assert body["detail"]["message"] == "failed to generate answer"


def test_llm_failed_response_hides_internal_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_document(monkeypatch, _ready_doc())
    _patch_env(monkeypatch)

    monkeypatch.setattr(
        documents,
        "ask_document_question",
        lambda **kwargs: DocumentAnswer(
            document_id="doc_001",
            question="什么是机器学习？",
            answer="",
            citations=[],
            context_chunks=[],
            status="llm_failed",
            error_message="upstream secret detail",
        ),
    )

    response = client.post(
        "/api/documents/doc_001/ask",
        json={"question": "什么是机器学习？"},
    )

    assert response.status_code == 502
    body = response.json()
    assert body["detail"]["code"] == "LLM_FAILED"
    assert body["detail"]["message"] == "failed to generate answer"
    assert "upstream secret detail" not in response.text


# ---------------------------------------------------------------------------
# 参数传递验证
# ---------------------------------------------------------------------------


def test_correct_params_passed_to_ask(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_document(monkeypatch, _ready_doc("doc_xyz"))
    _patch_env(monkeypatch)

    captured: dict[str, Any] = {}

    def fake_ask(**kwargs: Any) -> DocumentAnswer:
        captured.update(kwargs)
        return _answered_result(document_id="doc_xyz")

    monkeypatch.setattr(documents, "ask_document_question", fake_ask)

    client.post(
        "/api/documents/doc_xyz/ask",
        json={"question": "什么是深度学习？", "topK": 3},
    )

    assert captured.get("document_id") == "doc_xyz"
    assert captured.get("question") == "什么是深度学习？"
    assert captured.get("top_k") == 3
    assert captured.get("llm_client") is not None


def test_question_trimmed_before_passing_to_service(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_document(monkeypatch, _ready_doc("doc_xyz"))
    _patch_env(monkeypatch)

    captured: dict[str, Any] = {}

    def fake_ask(**kwargs: Any) -> DocumentAnswer:
        captured.update(kwargs)
        return _answered_result(
            document_id="doc_xyz",
            question=kwargs["question"],
        )

    monkeypatch.setattr(documents, "ask_document_question", fake_ask)

    response = client.post(
        "/api/documents/doc_xyz/ask",
        json={"question": "  什么是深度学习？  "},
    )

    assert response.status_code == 200
    assert captured.get("question") == "什么是深度学习？"
    assert response.json()["question"] == "什么是深度学习？"

def test_ask_opens_the_writable_connection_and_closes_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``ask_document`` uses ``connection()``, not a bare factory call.

    This is the call-site regression for the batch migration; the generic
    commit/rollback/close contract of the manager itself stays in
    ``tests/test_database_connection.py``.
    """
    # Only get_document is stubbed here, so the connection stays real; the tmp
    # database therefore has to exist (the other tests fake the whole factory).
    init_database(database.get_default_database_path())
    monkeypatch.setattr(documents, "get_document", _fake_get_document(_ready_doc()))
    _patch_env(monkeypatch)
    monkeypatch.setattr(
        documents,
        "ask_document_question",
        lambda **kwargs: _answered_result(),
    )

    captured: list[sqlite3.Connection] = []

    @contextmanager
    def spy(db_path: Any = None) -> Iterator[sqlite3.Connection]:
        with storage_connection(db_path) as conn:
            captured.append(conn)
            yield conn

    monkeypatch.setattr(documents, "connection", spy)

    response = client.post(
        "/api/documents/doc_001/ask",
        json={"question": "什么是机器学习？"},
    )

    assert response.status_code == 200, response.text
    assert len(captured) == 1
    # The connection was created in the TestClient thread, so probe a property
    # instead of execute(): in_transaction is thread-safe and raises the same
    # driver error for a closed connection.
    with pytest.raises(sqlite3.ProgrammingError, match="Cannot operate on a closed database"):
        captured[0].in_transaction


def _seeded_usage(monkeypatch: pytest.MonkeyPatch) -> MemoryAgentStore:
    """把记账服务换成内存实现，让本用例能读到真实写入的行。"""
    store = MemoryAgentStore()
    usage = UsageService(store, clock=lambda: datetime.now(UTC))
    monkeypatch.setattr(wiring, "peek_services", lambda: SimpleNamespace(usage=usage))
    return store


def test_ask_records_one_direct_call(monkeypatch: pytest.MonkeyPatch) -> None:
    """一次真实的教材问答在记账里留一行，且明确标为「不是 run 发的」。"""
    _patch_document(monkeypatch, _ready_doc())
    monkeypatch.setattr(
        model_access,
        "require_access",
        lambda conversation_id=None: model_access.ModelAccess(
            ready=True,
            client=SimpleNamespace(),
            provenance="magpie-local",
            model_id="test-model",
            snapshot=RuntimeConfigSnapshot(
                provider_profile_id="magpie-local",
                provider="magpie",
                model_id="test-model",
                base_url="http://127.0.0.1:1/v1",
                credential_ref="",
            ),
        ),
    )
    monkeypatch.setattr(documents, "ask_document_question", lambda **kwargs: _answered_result())
    store = _seeded_usage(monkeypatch)

    response = client.post("/api/documents/doc_001/ask", json={"question": "什么是机器学习？"})

    assert response.status_code == 200
    now = datetime.now(UTC)
    rows = list(
        store.list_provider_calls_between(since=now - timedelta(hours=1), until=now + timedelta(hours=1))
    )
    assert len(rows) == 1
    assert rows[0].source == "document_ask"
    assert rows[0].run_id is None
    assert rows[0].status == "ok"
    assert rows[0].model_id == "test-model"


def test_no_context_records_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    """没有检索到内容就没有调用模型，不能凭空记一行。"""
    _patch_document(monkeypatch, _ready_doc())
    monkeypatch.setattr(
        model_access,
        "require_access",
        lambda conversation_id=None: model_access.ModelAccess(
            ready=True,
            client=SimpleNamespace(),
            provenance="magpie-local",
            model_id="test-model",
            snapshot=RuntimeConfigSnapshot(
                provider_profile_id="magpie-local",
                provider="magpie",
                model_id="test-model",
                base_url="http://127.0.0.1:1/v1",
                credential_ref="",
            ),
        ),
    )
    monkeypatch.setattr(
        documents,
        "ask_document_question",
        lambda **kwargs: DocumentAnswer(
            document_id="doc_001",
            question="无关问题",
            answer="",
            citations=[],
            context_chunks=[],
            status="no_context",
            error_message="未找到与问题相关的原文内容。",
        ),
    )
    store = _seeded_usage(monkeypatch)

    response = client.post("/api/documents/doc_001/ask", json={"question": "无关问题"})

    assert response.status_code == 200
    now = datetime.now(UTC)
    rows = list(
        store.list_provider_calls_between(since=now - timedelta(hours=1), until=now + timedelta(hours=1))
    )
    assert rows == []
