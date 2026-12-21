"""The two acceptance paths for a thread challenge, with the subnet example.

``docs/architecture/LEARNING_VISUAL_EXPLAINER_HANDOFF.md`` names the sample this
work is reviewed with: ``/24`` vs ``/22`` for the same pair of hosts, then a
``/26`` migration question. It also fixes the judging rule:

* a **Markdown manual prompt** has no frozen criterion set, so the thread records
  the prompt and the answer verbatim and reports ``not_judged``;
* a **bound practice choice** with a frozen standard (a real ``Question`` row with
  declared options and correct keys) is judged by the app from that standard —
  never by the model, and the card never carries the correct keys.

Both tests also check the "no early solution" rule: reading the saved answer back
never hands the learner the reference solution.
"""
from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import artifacts as artifacts_api
from app.services import artifact_service, model_access, study_thread_service
from app.storage import (
    database,
    init_database,
    insert_chunks,
    insert_document,
    insert_learning_unit,
)
from app.storage.repositories import insert_question

SUBNET_24_PROMPT = """## 检验题：同一对 IP，/24 掩码

两台主机 `192.168.1.20` 和 `192.168.2.50` 都使用 /24 掩码。

1. 分别写出它们的网络地址
2. 判断它们是否在同一子网

请先写推导，再给结论。"""

SUBNET_26_OPTIONS = [
    {"key": "A", "text": "192.168.1.0"},
    {"key": "B", "text": "192.168.1.32"},
    {"key": "C", "text": "192.168.1.64"},
    {"key": "D", "text": "192.168.2.0"},
]
SUBNET_26_CORRECT = ["A", "C"]
#: What the learner should work out; it must never travel with the prompt.
SUBNET_26_SOLUTION = "62 落在 0–63，网络地址 192.168.1.0；65 落在 64–127，网络地址 192.168.1.64。"


@pytest.fixture()
def db_path(tmp_path: Path) -> Path:
    path = tmp_path / "index" / "zhifan.sqlite3"
    init_database(path)
    return path


def _no_model(monkeypatch: pytest.MonkeyPatch) -> None:
    """Any model call in these paths is a failure, not a fallback."""

    def refuse():  # pragma: no cover - it must never run
        raise AssertionError("a frozen-standard judgement must not call the model")

    monkeypatch.setattr(model_access, "require_client", refuse)


def test_a_markdown_manual_prompt_is_recorded_verbatim_and_not_judged(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _no_model(monkeypatch)
    thread = study_thread_service.create_thread(
        db_path=db_path,
        problem_statement="讲清子网掩码如何改变同网判断",
        idempotency_key="subnet-thread",
    )["bundle"]["thread"]
    started = study_thread_service.start_challenge(
        thread["id"],
        db_path=db_path,
        idempotency_key="subnet-challenge-24",
        expected_thread_revision=thread["revision"],
        mode="manual",
        prompt_body=SUBNET_24_PROMPT,
    )["challenge"]

    answer = "192.168.1.20 → 192.168.1.0；192.168.2.50 → 192.168.2.0，所以不在同一子网。"
    submitted = study_thread_service.submit_challenge(
        thread["id"],
        started["promptId"],
        db_path=db_path,
        idempotency_key="subnet-answer-24",
        answer_text=answer,
    )["submission"]

    # Saved, not rewritten: the Markdown prompt is the prompt that was asked.
    assert submitted["promptBody"] == SUBNET_24_PROMPT
    assert "## 检验题" in submitted["promptBody"]
    assert submitted["interaction"] == "text"
    assert submitted["answerText"] == answer
    assert submitted["hintUsed"] is False
    assert submitted["formalJudgement"] == {
        "result": "unknown",
        "source": "not_judged",
        "reason": "no_frozen_rubric",
        "capabilityStatus": "unverified",
    }
    # Reading the answer back is the same snapshot, and carries no solution text.
    read_back = study_thread_service.get_challenge_submission(
        thread["id"], started["promptId"], db_path=db_path
    )
    assert read_back["answerText"] == answer
    assert read_back["formalJudgement"] == submitted["formalJudgement"]
    assert SUBNET_26_SOLUTION not in json.dumps(read_back, ensure_ascii=False)
    assert "192.168.1.64" not in json.dumps(read_back, ensure_ascii=False)


def test_a_bound_practice_choice_is_judged_from_the_frozen_standard(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The /26 migration question as a card bound to a real question row."""
    db_path = tmp_path / "data" / "index" / "zhifan.sqlite3"
    init_database(db_path)
    monkeypatch.setattr(artifact_service, "default_db_path", lambda: db_path)
    _no_model(monkeypatch)

    timestamp = datetime.now(UTC).isoformat(timespec="seconds")
    document_id = "doc-subnet"
    unit_id = "doc-subnet-unit-001"
    question_id = "question-subnet-26"
    with database.get_connection(db_path) as conn:
        insert_document(
            conn,
            id=document_id,
            title="子网掩码笔记",
            file_name="subnet.pdf",
            file_path="/tmp/subnet.pdf",
            page_count=1,
            status="ready",
            created_at=timestamp,
            updated_at=timestamp,
        )
        insert_chunks(
            conn,
            [
                {
                    "id": f"{document_id}-chunk-0001",
                    "document_id": document_id,
                    "page_start": 1,
                    "page_end": 1,
                    "section": "",
                    "content": "/26 的块大小是 64。",
                    "token_count": 20,
                    "created_at": timestamp,
                }
            ],
        )
        insert_learning_unit(
            conn,
            id=unit_id,
            document_id=document_id,
            title="子网划分",
            summary="按掩码求网络地址。",
            key_points_json=json.dumps(["块大小"], ensure_ascii=False),
            difficulties_json=json.dumps(["第三段混淆"], ensure_ascii=False),
            source_refs_json="[]",
            status="active",
            created_at=timestamp,
            updated_at=timestamp,
        )
        insert_question(
            conn,
            id=question_id,
            learning_unit_id=unit_id,
            type="multiple_choice",
            interaction_mode="multiple_choice",
            stem="/26 掩码下，192.168.1.62 与 192.168.1.65 的网络地址分别是？",
            answer="192.168.1.0\n192.168.1.64",
            explanation="按 64 的块大小分组。",
            options_json=json.dumps(SUBNET_26_OPTIONS, ensure_ascii=False),
            correct_answers_json=json.dumps(SUBNET_26_CORRECT),
            source_refs_json="[]",
            difficulty="L2",
            created_at=timestamp,
        )
        conn.commit()

    # The card is bound to the question; the binding comes from the question row.
    view = artifact_service.create_artifact(
        kind="openui",
        title="子网迁移检验",
        document=[
            {
                "id": "subnet-choice",
                "component": "choice",
                "props": {
                    "prompt": "/26 掩码下，两个主机的网络地址分别是？",
                    "options": ["占位一", "占位二"],
                },
            }
        ],
        raw="[]",
        sources=[],
        catalog_version=1,
        schema_version=1,
        practice_question_id=question_id,
        db_path=db_path,
    )
    binding = view["practiceChoice"]
    assert binding is not None
    assert binding["interactionMode"] == "multiple_choice"
    assert [entry["key"] for entry in binding["options"]] == ["A", "B", "C", "D"]
    assert [entry["text"] for entry in binding["options"]] == [
        option["text"] for option in SUBNET_26_OPTIONS
    ]
    # The binding never carries the answer or the solution.
    serialized = json.dumps(view, ensure_ascii=False).lower()
    for forbidden in ("correctkeys", "correct_answers", "correctanswers", "iscorrect"):
        assert forbidden not in serialized
    assert SUBNET_26_SOLUTION not in json.dumps(view, ensure_ascii=False)

    app = FastAPI()
    app.include_router(artifacts_api.router, prefix="/api")
    client = TestClient(app)

    correct = client.post(
        f"/api/artifacts/{view['artifactId']}/submissions",
        json={
            "revision": view["revision"],
            "componentId": "subnet-choice",
            "answer": {"kind": "choice", "selectedOptionKeys": ["A", "C"]},
            "hintUsed": False,
        },
    )
    assert correct.status_code == 200, correct.text
    judgement = correct.json()["feedback"]["judgement"]
    # The formal verdict comes from the frozen option set, not from a model.
    assert judgement["source"] == "app_judged"
    assert judgement["result"] == "correct"

    with database.get_connection(db_path) as conn:
        attempt = conn.execute(
            "SELECT user_answer, observation_context_json FROM answer_attempts"
            " WHERE question_id = ? ORDER BY rowid DESC LIMIT 1;",
            (question_id,),
        ).fetchone()
    assert attempt["user_answer"] == "192.168.1.0\n192.168.1.64"
    context = json.loads(str(attempt["observation_context_json"]))
    assert context["scorerRan"] is True
    assert context["evaluationCriterion"]["identity"] == "closed_option_set_v1"

    # A selection that misses one address is a real failure, still app-judged.
    # A second card is used because a submission dedupes on (card, revision,
    # component, answer): reusing the same card would be an idempotency conflict,
    # not a second attempt.
    second = artifact_service.create_artifact(
        kind="openui",
        title="子网迁移检验（再练一次）",
        document=[
            {
                "id": "subnet-choice",
                "component": "choice",
                "props": {
                    "prompt": "/26 掩码下，两个主机的网络地址分别是？",
                    "options": ["占位一", "占位二"],
                },
            }
        ],
        raw="[]",
        sources=[],
        catalog_version=1,
        schema_version=1,
        practice_question_id=question_id,
        db_path=db_path,
    )
    wrong = client.post(
        f"/api/artifacts/{second['artifactId']}/submissions",
        json={
            "revision": second["revision"],
            "componentId": "subnet-choice",
            "answer": {"kind": "choice", "selectedOptionKeys": ["A"]},
            "hintUsed": True,
        },
    )
    assert wrong.status_code == 200, wrong.text
    wrong_judgement = wrong.json()["feedback"]["judgement"]
    assert wrong_judgement["source"] == "app_judged"
    assert wrong_judgement["result"] == "wrong"
    # The response never states which option was missing.
    assert "192.168.1.64" not in wrong.text
