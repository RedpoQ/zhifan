from pathlib import Path

from app.services.local_retrieval import ChunkSearchResult, search_chunks
from app.storage import get_connection, init_database, insert_chunks, insert_chunks_fts, insert_document


def _seed_db(db_path: Path, document_id: str = "doc_001") -> None:
    """向数据库写入测试文档和 chunk 数据。"""
    init_database(db_path)
    timestamp = "2026-06-07T00:00:00+00:00"

    with get_connection(db_path) as conn:
        insert_document(
            conn,
            id=document_id,
            title="Test Document",
            file_name="test.pdf",
            file_path="/tmp/test.pdf",
            page_count=3,
            status="ready",
            created_at=timestamp,
            updated_at=timestamp,
        )

        chunks = [
            {
                "id": f"{document_id}-chunk-0001",
                "document_id": document_id,
                "page_start": 1,
                "page_end": 1,
                "section": "chapter one",
                "content": "Machine learning is an important branch of artificial intelligence. "
                           "It uses data driven approaches to let computers learn patterns automatically.",
                "token_count": 30,
                "created_at": timestamp,
            },
            {
                "id": f"{document_id}-chunk-0002",
                "document_id": document_id,
                "page_start": 1,
                "page_end": 2,
                "section": "chapter two",
                "content": "Deep learning uses multi layer neural networks to solve complex nonlinear problems. "
                           "It has achieved breakthroughs in image recognition tasks.",
                "token_count": 30,
                "created_at": timestamp,
            },
            {
                "id": f"{document_id}-chunk-0003",
                "document_id": document_id,
                "page_start": 2,
                "page_end": 3,
                "section": "chapter three",
                "content": "Natural language processing enables computers to understand and generate human language. "
                           "It is a core direction of artificial intelligence research.",
                "token_count": 30,
                "created_at": timestamp,
            },
        ]
        insert_chunks(conn, chunks)
        insert_chunks_fts(conn, chunks)
        conn.commit()


def test_search_chunks_finds_matching_content(tmp_path: Path) -> None:
    db_path = tmp_path / "data" / "index" / "zhifan.sqlite3"
    _seed_db(db_path)

    results = search_chunks("machine learning", db_path=db_path)

    assert len(results) >= 1
    assert any("machine learning" in r.content.lower() for r in results)
    assert isinstance(results[0], ChunkSearchResult)
    assert results[0].chunk_id == "doc_001-chunk-0001"
    assert results[0].document_id == "doc_001"
    assert results[0].page_start == 1
    assert results[0].page_end == 1
    assert results[0].section == "chapter one"


def test_search_chunks_returns_page_start_page_end_and_content(tmp_path: Path) -> None:
    db_path = tmp_path / "data" / "index" / "zhifan.sqlite3"
    _seed_db(db_path)

    results = search_chunks("deep learning", db_path=db_path)

    assert len(results) >= 1
    r = results[0]
    assert r.page_start == 1
    assert r.page_end == 2
    assert "deep learning" in r.content.lower()
    assert isinstance(r.score, float)


def test_search_chunks_filters_by_document_id(tmp_path: Path) -> None:
    db_path = tmp_path / "data" / "index" / "zhifan.sqlite3"
    init_database(db_path)
    timestamp = "2026-06-07T00:00:00+00:00"

    with get_connection(db_path) as conn:
        for doc_id in ("doc_aaa", "doc_bbb"):
            insert_document(
                conn,
                id=doc_id,
                title=f"Document {doc_id}",
                file_name=f"{doc_id}.pdf",
                file_path=f"/tmp/{doc_id}.pdf",
                page_count=1,
                status="ready",
                created_at=timestamp,
                updated_at=timestamp,
            )
            chunks = [
                {
                    "id": f"{doc_id}-chunk-0001",
                    "document_id": doc_id,
                    "page_start": 1,
                    "page_end": 1,
                    "section": None,
                    "content": "Artificial intelligence is changing the world. "
                               "Machine learning is the most important technology in this field.",
                    "token_count": 20,
                    "created_at": timestamp,
                },
            ]
            insert_chunks(conn, chunks)
            insert_chunks_fts(conn, chunks)
        conn.commit()

    results = search_chunks("artificial intelligence", db_path=db_path, document_id="doc_aaa")

    assert len(results) >= 1
    assert all(r.document_id == "doc_aaa" for r in results)


def test_search_chunks_top_k_limits_results(tmp_path: Path) -> None:
    db_path = tmp_path / "data" / "index" / "zhifan.sqlite3"
    _seed_db(db_path)

    results = search_chunks("learning", db_path=db_path, top_k=2)

    assert len(results) <= 2


def test_search_chunks_top_k_one_returns_at_most_one(tmp_path: Path) -> None:
    db_path = tmp_path / "data" / "index" / "zhifan.sqlite3"
    _seed_db(db_path)

    results = search_chunks("learning", db_path=db_path, top_k=1)

    assert len(results) <= 1


def test_search_chunks_empty_query_returns_empty(tmp_path: Path) -> None:
    db_path = tmp_path / "data" / "index" / "zhifan.sqlite3"
    _seed_db(db_path)

    assert search_chunks("", db_path=db_path) == []
    assert search_chunks("   ", db_path=db_path) == []


def test_search_chunks_top_k_zero_returns_empty(tmp_path: Path) -> None:
    db_path = tmp_path / "data" / "index" / "zhifan.sqlite3"
    _seed_db(db_path)

    assert search_chunks("machine learning", db_path=db_path, top_k=0) == []
    assert search_chunks("machine learning", db_path=db_path, top_k=-1) == []


def test_search_chunks_no_match_returns_empty(tmp_path: Path) -> None:
    db_path = tmp_path / "data" / "index" / "zhifan.sqlite3"
    _seed_db(db_path)

    results = search_chunks("quantum entanglement superstring", db_path=db_path)

    assert results == []


def test_search_chunks_nonexistent_db_returns_empty(tmp_path: Path) -> None:
    results = search_chunks("test", db_path=tmp_path / "no" / "such" / "db.sqlite3")

    assert results == []


def test_search_chunks_top_k_gt_20_is_clamped(tmp_path: Path) -> None:
    db_path = tmp_path / "data" / "index" / "zhifan.sqlite3"
    init_database(db_path)
    timestamp = "2026-06-07T00:00:00+00:00"

    with get_connection(db_path) as conn:
        insert_document(
            conn,
            id="doc_many",
            title="Many Chunks",
            file_name="many.pdf",
            file_path="/tmp/many.pdf",
            page_count=30,
            status="ready",
            created_at=timestamp,
            updated_at=timestamp,
        )
        chunks = [
            {
                "id": f"doc_many-chunk-{i:04d}",
                "document_id": "doc_many",
                "page_start": i,
                "page_end": i,
                "section": None,
                "content": f"This is chunk number {i} about machine learning and deep learning concepts.",
                "token_count": 20,
                "created_at": timestamp,
            }
            for i in range(1, 26)
        ]
        insert_chunks(conn, chunks)
        insert_chunks_fts(conn, chunks)
        conn.commit()

    results = search_chunks("machine learning", db_path=db_path, top_k=100)

    assert len(results) <= 20


def test_search_chunks_section_is_none_when_absent(tmp_path: Path) -> None:
    db_path = tmp_path / "data" / "index" / "zhifan.sqlite3"
    init_database(db_path)
    timestamp = "2026-06-07T00:00:00+00:00"

    with get_connection(db_path) as conn:
        insert_document(
            conn,
            id="doc_nosection",
            title="No Section Document",
            file_name="nosection.pdf",
            file_path="/tmp/nosection.pdf",
            page_count=1,
            status="ready",
            created_at=timestamp,
            updated_at=timestamp,
        )
        chunks = [
            {
                "id": "doc_nosection-chunk-0001",
                "document_id": "doc_nosection",
                "page_start": 1,
                "page_end": 1,
                "section": None,
                "content": "This chunk has no chapter metadata and tests the section None case.",
                "token_count": 20,
                "created_at": timestamp,
            },
        ]
        insert_chunks(conn, chunks)
        insert_chunks_fts(conn, chunks)
        conn.commit()

    results = search_chunks("chapter metadata", db_path=db_path)

    assert len(results) >= 1
    assert results[0].section is None


def test_search_chunks_score_is_bm25_ascending(tmp_path: Path) -> None:
    db_path = tmp_path / "data" / "index" / "zhifan.sqlite3"
    init_database(db_path)
    timestamp = "2026-06-07T00:00:00+00:00"

    with get_connection(db_path) as conn:
        insert_document(
            conn,
            id="doc_score",
            title="Score Test",
            file_name="score.pdf",
            file_path="/tmp/score.pdf",
            page_count=2,
            status="ready",
            created_at=timestamp,
            updated_at=timestamp,
        )
        chunks = [
            {
                "id": "doc_score-chunk-0001",
                "document_id": "doc_score",
                "page_start": 1,
                "page_end": 1,
                "section": None,
                "content": "Machine learning is the core technology of artificial intelligence. "
                           "Machine learning models require large amounts of training data.",
                "token_count": 20,
                "created_at": timestamp,
            },
            {
                "id": "doc_score-chunk-0002",
                "document_id": "doc_score",
                "page_start": 2,
                "page_end": 2,
                "section": None,
                "content": "Data analysis also uses machine learning methods in some cases, "
                           "but here it is only briefly mentioned.",
                "token_count": 20,
                "created_at": timestamp,
            },
        ]
        insert_chunks(conn, chunks)
        insert_chunks_fts(conn, chunks)
        conn.commit()

    results = search_chunks("machine learning", db_path=db_path, top_k=2)

    assert len(results) == 2
    # bm25 分数越小越相关，第一个结果应该更相关
    assert results[0].score <= results[1].score
    assert "machine learning" in results[0].content.lower()


def test_search_chunks_supports_cplusplus_phrase_query(tmp_path: Path) -> None:
    db_path = tmp_path / "data" / "index" / "zhifan.sqlite3"
    init_database(db_path)
    timestamp = "2026-06-07T00:00:00+00:00"

    with get_connection(db_path) as conn:
        insert_document(
            conn,
            id="doc_cpp",
            title="C++ Notes",
            file_name="cpp.pdf",
            file_path="/tmp/cpp.pdf",
            page_count=1,
            status="ready",
            created_at=timestamp,
            updated_at=timestamp,
        )
        chunks = [
            {
                "id": "doc_cpp-chunk-0001",
                "document_id": "doc_cpp",
                "page_start": 1,
                "page_end": 1,
                "section": None,
                "content": "C++ template metaprogramming is useful in systems programming.",
                "token_count": 20,
                "created_at": timestamp,
            },
        ]
        insert_chunks(conn, chunks)
        insert_chunks_fts(conn, chunks)
        conn.commit()

    results = search_chunks("C++", db_path=db_path)

    assert len(results) == 1
    assert results[0].document_id == "doc_cpp"


def test_search_chunks_supports_slash_phrase_query_and_document_filter(tmp_path: Path) -> None:
    db_path = tmp_path / "data" / "index" / "zhifan.sqlite3"
    init_database(db_path)
    timestamp = "2026-06-07T00:00:00+00:00"

    with get_connection(db_path) as conn:
        for doc_id in ("doc_ai_ml_match", "doc_ai_ml_other"):
            insert_document(
                conn,
                id=doc_id,
                title=doc_id,
                file_name=f"{doc_id}.pdf",
                file_path=f"/tmp/{doc_id}.pdf",
                page_count=1,
                status="ready",
                created_at=timestamp,
                updated_at=timestamp,
            )
        insert_chunks(
            conn,
            [
                {
                    "id": "doc_ai_ml_match-chunk-0001",
                    "document_id": "doc_ai_ml_match",
                    "page_start": 1,
                    "page_end": 1,
                    "section": None,
                    "content": "AI/ML platform design focuses on pipelines and evaluation.",
                    "token_count": 20,
                    "created_at": timestamp,
                },
                {
                    "id": "doc_ai_ml_other-chunk-0001",
                    "document_id": "doc_ai_ml_other",
                    "page_start": 1,
                    "page_end": 1,
                    "section": None,
                    "content": "AI/ML glossary for cross-team collaboration.",
                    "token_count": 20,
                    "created_at": timestamp,
                },
            ],
        )
        insert_chunks_fts(
            conn,
            [
                {
                    "id": "doc_ai_ml_match-chunk-0001",
                    "document_id": "doc_ai_ml_match",
                    "content": "AI/ML platform design focuses on pipelines and evaluation.",
                },
                {
                    "id": "doc_ai_ml_other-chunk-0001",
                    "document_id": "doc_ai_ml_other",
                    "content": "AI/ML glossary for cross-team collaboration.",
                },
            ],
        )
        conn.commit()

    results = search_chunks("AI/ML", db_path=db_path, document_id="doc_ai_ml_match")

    assert len(results) == 1
    assert results[0].document_id == "doc_ai_ml_match"


def test_search_chunks_supports_embedded_double_quotes(tmp_path: Path) -> None:
    db_path = tmp_path / "data" / "index" / "zhifan.sqlite3"
    init_database(db_path)
    timestamp = "2026-06-07T00:00:00+00:00"

    with get_connection(db_path) as conn:
        insert_document(
            conn,
            id="doc_quotes",
            title="Quoted Query",
            file_name="quotes.pdf",
            file_path="/tmp/quotes.pdf",
            page_count=1,
            status="ready",
            created_at=timestamp,
            updated_at=timestamp,
        )
        chunks = [
            {
                "id": "doc_quotes-chunk-0001",
                "document_id": "doc_quotes",
                "page_start": 1,
                "page_end": 1,
                "section": None,
                "content": 'The API mentions the phrase "exact match" for diagnostics.',
                "token_count": 20,
                "created_at": timestamp,
            },
        ]
        insert_chunks(conn, chunks)
        insert_chunks_fts(conn, chunks)
        conn.commit()

    results = search_chunks('"exact match"', db_path=db_path)

    assert len(results) == 1
    assert results[0].document_id == "doc_quotes"
