"""#801: exact ObjectiveVersion evidence reaches the coach without a Goal binding.

Behaviour contract:

* a thread's persisted ``objectiveVersionId`` travels through the agent context
  and its preview/send stamp, never from a model argument or request field;
* with no explicit Goal, the coach snapshot reads that exact sealed version's
  evidence aggregation and carries supporting and counter Attempts together;
* an older version stays readable by its exact URL/id, while the thread context
  reports only the version the thread currently points at;
* a no-material Objective practice pack is found by thread and receipt, keeps
  every Question unbound (``objective_version_id=None``), and never becomes
  formal evidence for the version it practises.
"""
from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.objectives import router as objectives_router
from app.api.questions import router as questions_router
from app.api.study_threads import router as study_threads_router
from app.services import (
    evidence_aggregation_service,
    evidence_interpretation_service,
    study_thread_objective,
    study_thread_practice_pack,
    study_thread_service,
)
from app.services.agent import learning_context, prompt
from app.services.agent.objective_evidence_projection import SOURCE
from app.storage import database
from tests.support.database_bytes import checkpointed_bytes

AS_OF = "2026-01-02T00:00:00+00:00"
FROZEN_TEXT = "三个必要条件：定义域、对应法则、值域。"
WRONG_TEXT = "与冻结判据无关的一句话。"
OTHER_TEXT = "另一条并列判据：单调性。"

CRITERION = {
    "type": "retrieval_text_set_v1",
    "responseMode": "text",
    "completion": "all_required",
    "requiredElements": [{"id": "r1", "acceptedTexts": [FROZEN_TEXT]}],
}

RAW_PACK = {
    "hint": "先回想函数定义的三条要求。",
    "items": [
        {
            "kind": "single_choice",
            "prompt": "函数定义必须同时满足哪一组要求？",
            "options": [
                {
                    "key": "A",
                    "label": "定义域、对应法则、值域",
                    "isCorrect": True,
                    "explanation": "三者缺一不可。",
                },
                {
                    "key": "B",
                    "label": "只要定义域非空即可",
                    "isCorrect": False,
                    "explanation": "缺少对应法则就无法确定取值。",
                },
            ],
            "noteTakeaway": "三条要求缺一不可。",
        },
        {
            "kind": "true_false",
            "prompt": "只要定义域非空，函数定义就完整。",
            "options": [
                {
                    "key": "true",
                    "label": "正确",
                    "isCorrect": False,
                    "explanation": "还要求对应法则与值域。",
                },
                {
                    "key": "false",
                    "label": "错误",
                    "isCorrect": True,
                    "explanation": "三条要求都要满足。",
                },
            ],
            "noteTakeaway": "定义域非空不等于定义完整。",
        },
    ],
}


@pytest.fixture()
def db_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "index" / "zhifan.sqlite3"
    monkeypatch.setattr(database, "get_default_database_path", lambda: path)
    database.init_database(path)
    return path


@pytest.fixture()
def api(db_path: Path) -> TestClient:
    app = FastAPI()
    app.include_router(study_threads_router, prefix="/api")
    app.include_router(objectives_router, prefix="/api")
    app.include_router(questions_router, prefix="/api")
    return TestClient(app)


def _objective_body(
    key: str,
    *,
    content_text: str = "函数定义的三个必要条件",
    criterion: dict | None = None,
) -> dict:
    return {
        "idempotencyKey": key,
        "actionText": "回忆并写出",
        "contentText": content_text,
        "criterion": criterion or CRITERION,
    }


def _create_thread(api: TestClient, key: str = "thread-1") -> str:
    response = api.post(
        "/api/study-threads",
        json={
            "idempotencyKey": key,
            "problemStatement": "函数为什么需要定义域？",
            "sourceRef": None,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()["bundle"]["thread"]["id"]


def _seal(api: TestClient, thread_id: str, key: str, **overrides) -> str:
    response = api.post(
        f"/api/study-threads/{thread_id}/objectives",
        json=_objective_body(key, **overrides),
    )
    assert response.status_code in (200, 201), response.text
    return response.json()["objectiveVersion"]["id"]


def _instrument_question(api: TestClient, version_id: str) -> str:
    response = api.post(
        f"/api/objectives/{version_id}/instruments", json={"maxQuestions": 1}
    )
    assert response.status_code == 200, response.text
    return response.json()["questions"][0]["id"]


def _answer(api: TestClient, question_id: str, text: str, key: str) -> str:
    response = api.post(
        f"/api/questions/{question_id}/answer",
        json={"answer": text, "idempotencyKey": key, "hintUsed": False},
    )
    assert response.status_code == 200, response.text
    return response.json()["attemptId"]


def _evidence(context: learning_context.LearningContext) -> dict:
    assert context.learning_state is not None
    return context.learning_state["observed"]["objectiveEvidence"]


def test_no_goal_thread_context_reads_support_and_counter_for_exact_version(
    api: TestClient, db_path: Path
) -> None:
    thread_id = _create_thread(api)
    version_id = _seal(api, thread_id, "seal-1")
    question_id = _instrument_question(api, version_id)
    supporting_id = _answer(api, question_id, FROZEN_TEXT, "answer-support")
    counter_id = _answer(api, question_id, WRONG_TEXT, "answer-counter")

    before = checkpointed_bytes(db_path)
    context = learning_context.resolve_learning_context(
        db_path=db_path, study_thread_id=thread_id, snapshot_at=AS_OF
    )
    assert checkpointed_bytes(db_path) == before

    assert context.goal is None
    assert context.thread is not None
    assert context.thread.objective_version_id == version_id
    wire = context.to_wire()
    assert wire["thread"]["objectiveVersionId"] == version_id
    assert wire["stamp"]["objectiveVersionId"] == version_id

    evidence = _evidence(context)
    assert evidence["source"] == SOURCE
    assert evidence["state"] == "ready"
    assert evidence["objectiveVersionId"] == version_id
    assert evidence["supported"] is True
    assert evidence["contested"] is True
    assert evidence["supportingCount"] == 1
    assert evidence["counterCount"] == 1
    assert evidence["supportingAttemptIds"] == [supporting_id]
    assert evidence["counterAttemptIds"] == [counter_id]
    assert evidence["coverageStatus"] == "observed"
    assert evidence["requiredDimensions"] == ["criterion_text_contract"]
    assert evidence["unobservedDimensions"] == []
    assert evidence["missing"] == []
    assert "external_resources_unknown" in evidence["limitations"]
    assert "criterion_text_contract_observation_only" in evidence["limitations"]

    rendered = prompt.render_prompt(
        user_input="继续", learning_context=context._model_view()
    )
    assert version_id in rendered
    assert "能力目标版本：" in rendered
    assert '"objectiveEvidence"' in rendered
    assert '"supported":true' in rendered
    assert '"contested":true' in rendered
    assert "external_resources_unknown" in rendered


def test_old_version_stays_readable_but_never_represents_the_current_thread(
    api: TestClient, db_path: Path
) -> None:
    thread_id = _create_thread(api)
    first_version = _seal(api, thread_id, "seal-1")
    question_id = _instrument_question(api, first_version)
    supporting_id = _answer(api, question_id, FROZEN_TEXT, "answer-support")
    counter_id = _answer(api, question_id, WRONG_TEXT, "answer-counter")
    second_version = _seal(
        api,
        thread_id,
        "seal-2",
        content_text="函数定义的另外两个必要条件",
    )
    assert second_version != first_version

    context = learning_context.resolve_learning_context(
        db_path=db_path, study_thread_id=thread_id, snapshot_at=AS_OF
    )
    assert context.thread is not None
    assert context.thread.objective_version_id == second_version
    evidence = _evidence(context)
    assert evidence["objectiveVersionId"] == second_version
    assert evidence["supported"] is False
    assert evidence["contested"] is False
    assert evidence["supportingCount"] == 0
    assert evidence["counterCount"] == 0
    assert evidence["relevantUnobserved"] is True
    assert evidence["coverageStatus"] == "unobserved"
    assert evidence["unobservedDimensions"] == ["criterion_text_contract"]
    assert evidence["missing"] == ["criterion_text_contract"]
    assert first_version not in json.dumps(evidence, ensure_ascii=False)

    old_profile = evidence_aggregation_service.read_claim_profile(
        db_path=db_path, objective_version_id=first_version
    )
    assert old_profile["supported"] is True
    assert old_profile["contested"] is True
    assert old_profile["supportingAttemptIds"] == [supporting_id]
    assert old_profile["counterAttemptIds"] == [counter_id]
    assert api.get(f"/api/objectives/{first_version}").status_code == 200
    old_url = api.get(f"/api/objectives/{first_version}/claim-profile")
    assert old_url.status_code == 200
    assert (old_url.json()["supported"], old_url.json()["contested"]) == (True, True)

    rendered = prompt.render_prompt(
        user_input="继续", learning_context=context._model_view()
    )
    assert f"能力目标版本：{second_version}" in rendered


def test_thread_without_objective_reports_missing_evidence_marker(
    api: TestClient, db_path: Path
) -> None:
    thread_id = _create_thread(api)

    context = learning_context.resolve_learning_context(
        db_path=db_path, study_thread_id=thread_id, snapshot_at=AS_OF
    )
    evidence = _evidence(context)

    assert evidence["source"] == SOURCE
    assert evidence["state"] == "not_provided"
    assert evidence["reason"] == "thread_has_no_objective_version"
    assert evidence["objectiveVersionId"] is None
    assert evidence["supported"] is None
    assert evidence["contested"] is None
    assert evidence["missing"] == ["objectiveVersionId"]
    assert evidence["limitations"] == []
    rendered = prompt.render_prompt(
        user_input="继续", learning_context=context._model_view()
    )
    assert "能力目标版本：（这个线程还没有密封能力目标版本）" in rendered
    assert '"state":"not_provided"' in rendered


def _fake_pack_generator(
    snapshot, *, focus_hint=None, retry_feedback=None, conversation_id=None
):
    return json.loads(json.dumps(RAW_PACK))


def test_ordinary_objective_pack_is_found_by_thread_and_receipt_without_binding_questions(
    db_path: Path,
) -> None:
    created = study_thread_service.create_thread(
        db_path=db_path,
        problem_statement="函数为什么需要这三条要求？",
        idempotency_key="thread-free",
    )
    thread_id = str(created["bundle"]["thread"]["id"])
    version_id = study_thread_objective.seal_objective_version(
        thread_id,
        db_path=db_path,
        idempotency_key="seal-1",
        action_text="回忆并写出",
        content_text="函数定义的三个必要条件",
        criterion=CRITERION,
    )["objectiveVersion"]["id"]

    generated = study_thread_practice_pack.generate_structured_practice_pack(
        thread_id, db_path=db_path, generate=_fake_pack_generator
    )
    assert generated["status"] == "applied"
    assert generated["unitId"] is None
    assert generated["objectiveVersionId"] == version_id
    pack = generated["pack"]
    assert pack["objectiveVersionId"] == version_id
    question_ids = [item["questionId"] for item in pack["items"]]

    with closing(sqlite3.connect(db_path)) as conn:
        rows = conn.execute(
            "SELECT id, learning_unit_id, objective_version_id FROM questions"
            " WHERE id IN (?, ?) ORDER BY id;",
            tuple(question_ids),
        ).fetchall()
        receipt = conn.execute(
            "SELECT command, thread_id FROM study_thread_receipts"
            " WHERE thread_id = ? AND command = ?;",
            (thread_id, study_thread_practice_pack.PACK_COMMAND),
        ).fetchone()
    assert len(rows) == 2
    assert all(row[1] is None and row[2] is None for row in rows)
    assert receipt == (study_thread_practice_pack.PACK_COMMAND, thread_id)

    read = study_thread_service.get_practice_pack(thread_id, db_path=db_path)
    assert read["status"] == "ready"
    assert read["unitId"] is None
    assert read["objectiveVersionId"] == version_id
    assert read["pack"]["packId"] == pack["packId"]

    item = pack["items"][0]
    wrong_key = "B"
    assert wrong_key in [option["key"] for option in item["options"]]
    submitted = study_thread_service.submit_practice_pack_item(
        thread_id,
        item["itemId"],
        db_path=db_path,
        idempotency_key="pack-wrong",
        selected_key=wrong_key,
        hint_used=False,
    )
    assert submitted["result"] == "wrong"
    assert submitted["objectiveVersionId"] == version_id
    assert submitted["cardId"] is not None

    assert (
        evidence_interpretation_service.read_evidence_ledger(
            db_path=db_path, objective_version_id=version_id
        )
        == []
    )
    profile = evidence_aggregation_service.read_claim_profile(
        db_path=db_path, objective_version_id=version_id
    )
    assert profile["supported"] is False
    assert profile["contested"] is False
    assert profile["supportingAttemptIds"] == []
    assert profile["counterAttemptIds"] == []

    after = study_thread_service.get_practice_pack(thread_id, db_path=db_path)
    assert after["status"] == "ready"
    assert after["pack"]["packId"] == pack["packId"]
    assert after["submissions"][item["itemId"]]["result"] == "wrong"
    with closing(sqlite3.connect(db_path)) as conn:
        still_unbound = conn.execute(
            "SELECT learning_unit_id, objective_version_id FROM questions"
            " WHERE id IN (?, ?);",
            tuple(question_ids),
        ).fetchall()
    assert still_unbound == [(None, None), (None, None)]
