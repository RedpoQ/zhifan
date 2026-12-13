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


def _seed_chinese_db(db_path: Path, contents: dict[str, list[str]]) -> None:
    """写入中文资料：键为文档 id，值为该文档的 chunk 正文列表。"""
    init_database(db_path)
    timestamp = "2026-06-07T00:00:00+00:00"

    with get_connection(db_path) as conn:
        for document_id, texts in contents.items():
            insert_document(
                conn,
                id=document_id,
                title=f"资料 {document_id}",
                file_name=f"{document_id}.pdf",
                file_path=f"/tmp/{document_id}.pdf",
                page_count=len(texts),
                status="ready",
                created_at=timestamp,
                updated_at=timestamp,
            )
            chunks = [
                {
                    "id": f"{document_id}-chunk-{index:04d}",
                    "document_id": document_id,
                    "page_start": index,
                    "page_end": index,
                    "section": f"第 {index} 章",
                    "content": text,
                    "token_count": 30,
                    "created_at": timestamp,
                }
                for index, text in enumerate(texts, start=1)
            ]
            insert_chunks(conn, chunks)
            insert_chunks_fts(conn, chunks)
        conn.commit()


def test_search_chunks_finds_chinese_word_inside_a_sentence(tmp_path: Path) -> None:
    """中文词必须能从一整串连续汉字里被搜到，而不是要求一字不差命中整句。

    「隔离级别」是四个汉字，凑不出一个比自身更短的四字窗口，所以它走
    `content LIKE` 子串路径；这条钉住的是「词出现在句子中间也能搜到」，与索引
    怎么分词无关。m0759 之前 chunks_fts 用 unicode61，整串连续汉字是一个 token，
    那时这类查询确实只有子串路径能命中。
    """
    db_path = tmp_path / "data" / "index" / "zhifan.sqlite3"
    _seed_chinese_db(
        db_path,
        {
            "doc_cn": [
                "数据库的事务隔离级别分为四种，读未提交是最低的一级，串行化最高。",
                "索引结构决定了查询计划的选择。",
            ]
        },
    )

    results = search_chunks("隔离级别", db_path=db_path)

    assert len(results) == 1
    assert results[0].chunk_id == "doc_cn-chunk-0001"
    assert results[0].document_id == "doc_cn"


def test_search_chunks_chinese_natural_language_question_is_not_always_empty(
    tmp_path: Path,
) -> None:
    """整句中文自然语言提问不再必然空结果，且空结果仍返回空列表而不是抛错。"""
    db_path = tmp_path / "data" / "index" / "zhifan.sqlite3"
    _seed_chinese_db(
        db_path,
        {
            "doc_cn": [
                "数据库的事务隔离级别分为四种，读未提交是最低的一级，串行化最高。",
            ]
        },
    )

    results = search_chunks("读未提交和串行化有什么区别", db_path=db_path)

    assert len(results) >= 1
    assert all(r.document_id == "doc_cn" for r in results)
    assert search_chunks("量子纠缠与超弦理论的统一", db_path=db_path) == []


def test_search_chunks_chinese_query_does_not_leak_outside_document_scope(
    tmp_path: Path,
) -> None:
    """同一中文词出现在两份资料里时，document_id 过滤仍然挡住授权范围外的 chunk。"""
    db_path = tmp_path / "data" / "index" / "zhifan.sqlite3"
    _seed_chinese_db(
        db_path,
        {
            "doc_scope_in": ["数据库的事务隔离级别分为四种，串行化最高。"],
            "doc_scope_out": ["并发控制里的隔离级别直接决定可见的中间状态。"],
        },
    )

    for document_id in ("doc_scope_in", "doc_scope_out"):
        results = search_chunks("隔离级别", db_path=db_path, document_id=document_id)

        assert len(results) == 1
        assert all(r.document_id == document_id for r in results)
        assert all("隔离级别" in r.content for r in results)


def test_search_chunks_finds_a_two_character_chinese_word(tmp_path: Path) -> None:
    """两个汉字（「复习」这类最常用的词）走子串路径，trigram 索引不到三个字符以下。"""
    db_path = tmp_path / "data" / "index" / "zhifan.sqlite3"
    _seed_chinese_db(
        db_path,
        {
            "doc_cn": [
                "今日复习的目标是把昨天的错题再做一遍。",
                "索引结构决定了查询计划的选择。",
            ]
        },
    )

    results = search_chunks("复习", db_path=db_path)

    assert len(results) == 1
    assert results[0].chunk_id == "doc_cn-chunk-0001"
    assert results[0].score == 0.0


def test_search_chunks_three_character_query_finds_a_word_inside_it(
    tmp_path: Path,
) -> None:
    """三个汉字的查询只生成一个等于自身的四字窗口，必须退到子串路径才能命中词语。"""
    db_path = tmp_path / "data" / "index" / "zhifan.sqlite3"
    _seed_chinese_db(
        db_path,
        {
            "doc_cn": [
                "这个计划需要三天才能跑完。",
                "索引结构决定了查询路径的选择。",
            ]
        },
    )

    results = search_chunks("计划表", db_path=db_path)

    assert len(results) == 1
    assert results[0].chunk_id == "doc_cn-chunk-0001"


def test_search_chunks_four_character_query_finds_a_word_inside_it(
    tmp_path: Path,
) -> None:
    """四个汉字的查询在语料只有其中两个字时也必须命中，而不是只剩整句短语。"""
    db_path = tmp_path / "data" / "index" / "zhifan.sqlite3"
    _seed_chinese_db(
        db_path,
        {
            "doc_cn": [
                "今日复习的目标是把昨天的错题再做一遍。",
                "索引结构决定了查询路径的选择。",
            ]
        },
    )

    results = search_chunks("怎么复习", db_path=db_path)

    assert len(results) == 1
    assert results[0].chunk_id == "doc_cn-chunk-0001"
    assert results[0].score == 0.0


def test_search_chunks_short_chinese_word_does_not_leak_outside_document_scope(
    tmp_path: Path,
) -> None:
    """子串路径同样只返回授权范围内的 chunk。"""
    db_path = tmp_path / "data" / "index" / "zhifan.sqlite3"
    _seed_chinese_db(
        db_path,
        {
            "doc_scope_in": ["今日复习的目标是把昨天的错题再做一遍。"],
            "doc_scope_out": ["复习排期由 FSRS 卡片的历史评分决定。"],
        },
    )

    results = search_chunks("复习", db_path=db_path, document_id="doc_scope_out")

    assert len(results) == 1
    assert results[0].document_id == "doc_scope_out"
    assert search_chunks("复习", db_path=db_path) != []
