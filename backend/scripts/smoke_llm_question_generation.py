"""Manual real-LLM smoke test for question generation.

This script is intentionally not a pytest test and is not part of CI.
It performs a real network call only when:

1. It is run manually.
2. A model is actually usable, and
3. --confirm-real-llm-call is passed.

"Usable" is decided by ``app.services.model_access`` -- never here:

* a configured provider (``agent_providers`` + selection + readable credential)
  wins, because that is the source the product uses; the script then talks to
  that endpoint, whatever it is;
* with **no** provider row at all (a fresh smoke database), the legacy
  environment client is the fallback, so ``DEEPSEEK_API_KEY`` /
  ``ZHIFAN_LLM_API_KEY`` (plus ``DEEPSEEK_BASE_URL`` / ``DEEPSEEK_MODEL`` to point
  at a local OpenAI-compatible endpoint) is what a manual run uses.

There is no rule-based fallback to expect any more: without a model the script
prints the same reason the API returns and exits non-zero.

It never prints or writes the API key.
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from datetime import UTC, datetime
from pathlib import Path


BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.models.question_types import normalize_question_type  # noqa: E402
from app.services.model_access import ModelUnavailable  # noqa: E402
from app.services.question_service import (  # noqa: E402
    generate_questions_for_learning_unit_result,
)
from app.storage import (  # noqa: E402
    get_connection,
    init_database,
    insert_chunks,
    insert_document,
    insert_learning_unit,
)


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Run one manual real-LLM smoke test for question generation."
    )
    parser.add_argument(
        "--confirm-real-llm-call",
        action="store_true",
        help="Required. Confirms this manual run may call the DeepSeek API.",
    )
    return parser.parse_args()


def _seed_smoke_database(db_path: Path) -> str:
    init_database(db_path)
    timestamp = datetime.now(UTC).isoformat(timespec="seconds")
    document_id = "smoke-doc-001"
    learning_unit_id = "smoke-unit-001"
    chunk_id = "smoke-doc-001-chunk-0001"
    # A source ref resolves only when it quotes the chunk verbatim (or is the
    # canonical excerpt); a sentence fragment would close the model's context and
    # the smoke run would report ``llm_no_context`` instead of exercising the call.
    chunk_content = (
        "主动回忆训练是一种学习方式：学习者先在没有提示的情况下尝试提取知识，"
        "然后对照反馈发现遗漏点。它适合检查概念理解、区分相近概念，"
        "并把错误沉淀为后续复习任务。"
    )
    source_refs = [
        {
            "page": 1,
            "excerpt": chunk_content,
            "chunkId": chunk_id,
        }
    ]

    conn = get_connection(db_path)
    try:
        insert_document(
            conn,
            id=document_id,
            title="LLM smoke test document",
            file_name="llm-smoke.pdf",
            file_path="/tmp/llm-smoke.pdf",
            page_count=1,
            status="ready",
            created_at=timestamp,
            updated_at=timestamp,
        )
        insert_chunks(
            conn,
            [
                {
                    "id": chunk_id,
                    "document_id": document_id,
                    "page_start": 1,
                    "page_end": 1,
                    "section": "",
                    "content": chunk_content,
                    "token_count": 120,
                    "created_at": timestamp,
                }
            ],
        )
        insert_learning_unit(
            conn,
            id=learning_unit_id,
            document_id=document_id,
            title="主动回忆训练",
            summary="主动回忆训练通过先提取、后反馈的方式暴露理解缺口。",
            key_points_json=json.dumps(
                [
                    "主动回忆训练要求学习者先尝试提取知识，再根据反馈修正理解。",
                    "遗漏点应沉淀为后续复习任务。",
                ],
                ensure_ascii=False,
            ),
            difficulties_json=json.dumps(
                ["容易把主动回忆误解为直接查看答案。"],
                ensure_ascii=False,
            ),
            source_refs_json=json.dumps(source_refs, ensure_ascii=False),
            status="new",
            created_at=timestamp,
            updated_at=timestamp,
        )
        conn.commit()
    finally:
        conn.close()

    return learning_unit_id


def main() -> int:
    args = _parse_args()

    if not args.confirm_real_llm_call:
        print("ERROR: pass --confirm-real-llm-call to run this manual smoke test.")
        return 2

    with tempfile.TemporaryDirectory(prefix="zhifan-llm-smoke-") as tmp_dir:
        db_path = Path(tmp_dir) / "index" / "smoke.sqlite3"
        learning_unit_id = _seed_smoke_database(db_path)
        try:
            result = generate_questions_for_learning_unit_result(
                learning_unit_id,
                db_path=db_path,
                max_questions=2,
            )
        except ModelUnavailable as exc:
            body = exc.body()
            print(f"model_unavailable_reason: {body['reason']}")
            print(f"model_unavailable_message: {body['message']}")
            print(f"model_unavailable_settings: {body['settingsPath']}")
            return 2

    print(f"strategy: {result.strategy}")
    print(f"llm_status: {result.llm_status}")
    print(f"question_count: {len(result.questions)}")

    if result.llm_status == "parse_failed":
        print(
            "parse_failed_hint: empty content with finish_reason=length;"
            " check max_completion_tokens / thinking.disabled / provider reasoning mode"
        )

    if not result.questions:
        print("ERROR: no questions generated.")
        return 1

    for idx, question in enumerate(result.questions, start=1):
        print(f"question_{idx}_type: {question.type}")
        print(f"question_{idx}_stem: {question.stem}")

    if result.strategy != "llm_generated":
        print(f"ERROR: expected strategy llm_generated, got {result.strategy}.")
        return 1

    invalid_types = [
        question.type
        for question in result.questions
        if normalize_question_type(question.type) != question.type
    ]
    if invalid_types:
        print(f"ERROR: non-canonical question types: {invalid_types}")
        return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
