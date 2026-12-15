"""Three-way hint state across the six learning surfaces (#797).

The contract distinguishes a displayed hint, an explicit negative record and a
missing field. These tests pin the pure adapters, the real write/read surfaces
that expose them, legacy records with no field, and the pack group scope.
"""
from __future__ import annotations

import json
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.models.hint_state import (
    HINT_SCOPE_CHALLENGE_SUBMISSION,
    HINT_SCOPE_OPENUI_CARD_SUBMISSION,
    HINT_SCOPE_PRACTICE_PACK_GROUP,
    HINT_SCOPE_REVIEW_RESPONSE,
    HINT_SCOPE_STANDARD_RETRIEVAL_DELIVERY,
    HINT_SCOPE_WORKBENCH_OBSERVATION,
    HINT_SOURCE_CHALLENGE,
    HINT_SOURCE_OPENUI_CARD,
    HINT_SOURCE_PRACTICE_PACK,
    HINT_SOURCE_REVIEW,
    HINT_SOURCE_STANDARD_RETRIEVAL,
    HINT_SOURCE_WORKBENCH,
    HINT_STATE_NOT_RECORDED,
    HINT_STATE_SHOWN,
    HINT_STATE_UNKNOWN,
)
from app.services import (
    activity_service,
    answer_service,
    artifact_service,
    recall_service,
    review_session_service,
    study_thread_coach_review,
    study_thread_coaching,
    study_thread_service,
)
from app.services.agent import global_learning_state
from app.services.hint_state_projection import (
    answer_attempt_hint_state,
    challenge_hint_state,
    openui_card_hint_state,
    practice_pack_hint_state,
    review_hint_state,
    standard_retrieval_hint_state,
    workbench_hint_state,
)
from app.services.agent import thread_submission
from app.services.retrieval_contract import DELIVERY_FACTS
from app.storage import database
from app.storage.repositories import (
    insert_answer_attempt,
    insert_document,
    insert_learning_unit,
    insert_question,
)
from app.storage.activity_repository import insert_learning_observation
from app.storage.study_thread_repository import insert_receipt
from tests.test_study_thread_practice_pack import (
    RAW_PACK,
    _create_thread,
    _fake_pack_generator,
    _seed_source,
)

T = "2026-01-01T00:00:00+00:00"


@pytest.fixture()
def db_path(tmp_path: Path) -> Path:
    path = tmp_path / "index" / "zhifan.sqlite3"
    database.init_database(path)
    return path


def _state(value: dict) -> str:
    return str(value["state"])


def test_six_sources_return_three_states_with_source_and_scope() -> None:
    pack_cases = ({"hintUsed": True}, {"hintUsed": False}, {})
    challenge_cases = ({"hintUsed": True}, {"hintUsed": False}, {})
    workbench_cases = ({"hintUsed": True}, {"hintUsed": False}, {})
    review_cases = ({"hintUsed": True}, {"hintUsed": False}, {})
    card_cases = ({"hintUsed": True}, {"hintUsed": False}, {})
    expected = (HINT_STATE_SHOWN, HINT_STATE_NOT_RECORDED, HINT_STATE_UNKNOWN)

    for record, state in zip(pack_cases, expected):
        view = practice_pack_hint_state(
            record, thread_id="t-1", item_id="pack-1-item-1", pack_id="pack-1"
        )
        assert view["state"] == state
        assert view["source"] == HINT_SOURCE_PRACTICE_PACK
        assert view["scope"]["kind"] == HINT_SCOPE_PRACTICE_PACK_GROUP
        assert view["scope"]["groupScoped"] is True
        assert view["scope"]["retroactive"] is False
        assert "not_independence_proof" in view["limitations"]

    for record, state in zip(challenge_cases, expected):
        view = challenge_hint_state(
            record,
            thread_id="t-1",
            challenge_id="c-1",
            prompt_id="p-1",
            response_id="r-1",
        )
        assert view["state"] == state
        assert view["source"] == HINT_SOURCE_CHALLENGE
        assert view["scope"]["kind"] == HINT_SCOPE_CHALLENGE_SUBMISSION

    retrieval_cases = (
        ({**DELIVERY_FACTS, "assistance": "hint"}, HINT_STATE_SHOWN),
        (dict(DELIVERY_FACTS), HINT_STATE_NOT_RECORDED),
        (None, HINT_STATE_UNKNOWN),
        ({**DELIVERY_FACTS, "version": "old"}, HINT_STATE_UNKNOWN),
        ({"version": DELIVERY_FACTS["version"], "scope": DELIVERY_FACTS["scope"],
          "assistance": "unknown"}, HINT_STATE_UNKNOWN),
    )
    for facts, state in retrieval_cases:
        context = {} if facts is None else {"appDeliveryFacts": facts}
        view = standard_retrieval_hint_state(
            context, question_id="q-1", attempt_id="a-1"
        )
        assert view["state"] == state
        assert view["source"] == HINT_SOURCE_STANDARD_RETRIEVAL
        assert view["scope"]["kind"] == HINT_SCOPE_STANDARD_RETRIEVAL_DELIVERY

    for record, state in zip(workbench_cases, expected):
        view = workbench_hint_state(
            record, activity_id="act-1", observation_id="obs-1"
        )
        assert view["state"] == state
        assert view["source"] == HINT_SOURCE_WORKBENCH
        assert view["scope"]["kind"] == HINT_SCOPE_WORKBENCH_OBSERVATION

    for record, state in zip(review_cases, expected):
        view = review_hint_state(
            record, session_id="s-1", prompt_id="p-1", response_id="r-1"
        )
        assert view["state"] == state
        assert view["source"] == HINT_SOURCE_REVIEW
        assert view["scope"]["kind"] == HINT_SCOPE_REVIEW_RESPONSE

    for record, state in zip(card_cases, expected):
        view = openui_card_hint_state(
            record,
            artifact_id="art-1",
            revision=1,
            component_id="q-1",
            observation_id="obs-1",
        )
        assert view["state"] == state
        assert view["source"] == HINT_SOURCE_OPENUI_CARD
        assert view["scope"]["kind"] == HINT_SCOPE_OPENUI_CARD_SUBMISSION

    missing_field_views = (
        practice_pack_hint_state({}, thread_id="t-1", item_id="i-1"),
        challenge_hint_state({}, thread_id="t-1", challenge_id="c-1", prompt_id="p-1"),
        workbench_hint_state({}),
        review_hint_state({}),
        openui_card_hint_state({}),
    )
    assert all(view["state"] == HINT_STATE_UNKNOWN for view in missing_field_views)
    assert all(view.get("reason") == "field_missing" for view in missing_field_views)
    missing_facts = standard_retrieval_hint_state({})
    assert missing_facts["state"] == HINT_STATE_UNKNOWN
    assert missing_facts["reason"] == "delivery_facts_missing"


def test_practice_pack_group_scope_marks_later_submission_not_earlier(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = _seed_source(db_path)
    thread = _create_thread(db_path, source=source)
    _fake_pack_generator(monkeypatch)
    generated = study_thread_service.generate_structured_practice_pack(
        thread["id"], db_path=db_path
    )
    pack = generated["pack"]
    first, second = pack["items"][0], pack["items"][1]

    earlier = study_thread_service.submit_practice_pack_item(
        thread["id"],
        first["itemId"],
        db_path=db_path,
        idempotency_key="pack-earlier",
        selected_key="false",
        hint_used=False,
    )
    later = study_thread_service.submit_practice_pack_item(
        thread["id"],
        second["itemId"],
        db_path=db_path,
        idempotency_key="pack-later",
        selected_key="A",
        hint_used=True,
    )

    assert earlier["hintState"]["state"] == HINT_STATE_NOT_RECORDED
    assert later["hintState"]["state"] == HINT_STATE_SHOWN
    assert earlier["hintState"]["source"] == HINT_SOURCE_PRACTICE_PACK
    assert earlier["hintState"]["scope"]["kind"] == HINT_SCOPE_PRACTICE_PACK_GROUP
    assert earlier["hintState"]["scope"]["packId"] == pack["packId"]
    assert later["hintState"]["scope"]["packId"] == pack["packId"]
    assert later["hintState"]["scope"]["retroactive"] is False

    fetched = study_thread_service.get_practice_pack(thread["id"], db_path=db_path)
    assert fetched["submissions"][first["itemId"]]["hintState"]["state"] == (
        HINT_STATE_NOT_RECORDED
    )
    assert fetched["submissions"][second["itemId"]]["hintState"]["state"] == (
        HINT_STATE_SHOWN
    )
    for item_id in (first["itemId"], second["itemId"]):
        assert "per_item_independent_help" not in fetched["submissions"][item_id][
            "hintState"
        ]["scope"]


def test_legacy_pack_receipt_without_hint_field_stays_unknown_and_is_not_false(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = _seed_source(db_path)
    thread = _create_thread(db_path, source=source)
    _fake_pack_generator(monkeypatch)
    generated = study_thread_service.generate_structured_practice_pack(
        thread["id"], db_path=db_path
    )
    item = generated["pack"]["items"][0]
    legacy_result = {
        "status": "applied",
        "itemId": item["itemId"],
        "questionId": item["questionId"],
        "result": "wrong",
        "selectedKey": "true",
        "selectedLabel": "正确",
        "correctKey": "false",
        "correctLabel": "错误",
        "correctExplanation": "两个变量是先后关系。",
        "judged": True,
        "wrongOrHint": True,
        "review": None,
    }
    with database.get_connection(db_path) as conn:
        insert_receipt(
            conn,
            idempotency_key="legacy-pack-receipt",
            thread_id=thread["id"],
            command="submit_practice_pack_item",
            request_fingerprint="a" * 64,
            result_json=json.dumps(legacy_result, ensure_ascii=False),
            created_at=T,
        )
        conn.commit()

    fetched = study_thread_service.get_practice_pack(thread["id"], db_path=db_path)
    stored = fetched["submissions"][item["itemId"]]
    assert stored["hintState"]["state"] == HINT_STATE_UNKNOWN
    assert stored["hintState"]["reason"] == "field_missing"
    assert "hintUsed" not in stored

    plan = study_thread_coach_review.plan_review(
        thread["id"],
        thread_revision=thread["revision"],
        submission_ref={"kind": "practice_pack_item", "itemId": item["itemId"]},
        recommendation_id="rec-legacy",
        db_path=db_path,
    )
    assert "作答前是否看过提示：未知" in plan.submission_text
    assert "作答前是否看过提示：否" not in plan.submission_text
    assert "提示状态：未知" in plan.submission_text
    assert "来源：practice_pack" in plan.submission_text


def test_challenge_snapshot_and_thread_submission_carry_three_way_state(
    db_path: Path,
) -> None:
    thread = study_thread_service.create_thread(
        db_path=db_path,
        problem_statement="讲清楚一个知识点",
        idempotency_key="challenge-thread",
    )["bundle"]["thread"]
    challenge = study_thread_service.start_challenge(
        thread["id"],
        db_path=db_path,
        idempotency_key="challenge-start",
        expected_thread_revision=thread["revision"],
        mode="manual",
        prompt_body="用自己的话解释。",
    )["challenge"]
    submitted = study_thread_service.submit_challenge(
        thread["id"],
        challenge["promptId"],
        db_path=db_path,
        idempotency_key="challenge-submit",
        answer_text="这是我的回答。",
    )["submission"]

    assert submitted["hintState"]["state"] == HINT_STATE_NOT_RECORDED
    assert submitted["hintState"]["source"] == HINT_SOURCE_CHALLENGE
    assert submitted["hintState"]["scope"]["kind"] == HINT_SCOPE_CHALLENGE_SUBMISSION
    assert submitted["hintUsed"] is False

    raw = {
        "threadId": thread["id"],
        "challengeId": submitted["challengeId"],
        "reviewSessionId": submitted["reviewSessionId"],
        "promptId": submitted["promptId"],
        "promptBody": submitted["promptBody"],
        "answerText": submitted["answerText"],
        "responseId": submitted["responseId"],
        "challengeState": "submitted",
        "formalJudgement": submitted["formalJudgement"],
        "hints": [],
    }
    legacy = thread_submission.project_thread_submission(raw, thread_id=thread["id"])
    assert legacy is not None
    assert legacy.hint_state["state"] == HINT_STATE_UNKNOWN
    assert legacy.hint_used is None
    rendered = thread_submission.render_thread_submission_lines(
        {"submission": legacy.to_wire()}
    )
    assert any("提示记录状态未知" in line for line in rendered)
    assert not any("作答前没有查看提示" in line for line in rendered)

    explicit = thread_submission.project_thread_submission(
        {**raw, "hintUsed": False}, thread_id=thread["id"]
    )
    assert explicit is not None
    assert explicit.hint_state["state"] == HINT_STATE_NOT_RECORDED
    assert explicit.hint_used is False


def test_workbench_observation_and_review_response_expose_three_way_state(
    db_path: Path,
) -> None:
    activity = activity_service.start_activity(
        activity_kind="practice",
        title="练习",
        db_path=db_path,
    )
    observation = activity_service.record_observation(
        activity_id=activity["id"],
        resource={"kind": "document", "id": "doc-1"},
        source_type="app_observed",
        method="manual_answer",
        dedupe_key="obs-default",
        body="我的回答",
        db_path=db_path,
    ).observation
    assert observation["hintState"]["state"] == HINT_STATE_UNKNOWN
    assert observation["hintState"]["source"] == HINT_SOURCE_WORKBENCH
    assert observation["hintState"]["scope"]["kind"] == HINT_SCOPE_WORKBENCH_OBSERVATION

    shown = activity_service.record_observation(
        activity_id=activity["id"],
        resource={"kind": "document", "id": "doc-1"},
        source_type="app_observed",
        method="manual_answer",
        dedupe_key="obs-shown",
        hint_used=True,
        body="看提示后的回答",
        db_path=db_path,
    ).observation
    assert shown["hintState"]["state"] == HINT_STATE_SHOWN

    created = review_session_service.create_session(
        scope_kind="concept",
        scope={"conceptId": "c-1"},
        db_path=db_path,
    )["session"]
    active = review_session_service.activate_session(
        created["id"], db_path=db_path, expected_revision=created["revision"]
    )
    response = review_session_service.record_response(
        active["id"], body="复习回答", hint_used=False, db_path=db_path
    )["response"]
    assert response["hintState"]["state"] == HINT_STATE_NOT_RECORDED
    assert response["hintState"]["source"] == HINT_SOURCE_REVIEW
    assert response["hintState"]["scope"]["kind"] == HINT_SCOPE_REVIEW_RESPONSE

    hinted = review_session_service.record_response(
        active["id"], body="看提示后的复习回答", hint_used=True, db_path=db_path
    )["response"]
    assert hinted["hintState"]["state"] == HINT_STATE_SHOWN


def test_learning_state_projection_carries_review_hint_state(tmp_path: Path) -> None:
    from tests.test_agent_hint_condition import _answer, _goal_db, _review, _session

    db = _goal_db(tmp_path)
    session = _session(db)
    _answer(db, session, body="没看提示作答。", hint_used=False)
    assert _review(db)["lastAnswerHintState"]["state"] == HINT_STATE_NOT_RECORDED

    _answer(
        db,
        session,
        body="看了提示作答。",
        hint_used=True,
        occurred_at="2026-01-01T11:00:00+00:00",
    )
    assert _review(db)["lastAnswerHintState"]["state"] == HINT_STATE_SHOWN


def test_standard_retrieval_attempt_reads_delivery_facts_and_keeps_legacy_unknown(
    db_path: Path,
) -> None:
    with closing(database.get_connection(db_path)) as conn:
        insert_document(
            conn,
            id="doc-retrieval",
            title="检索资料",
            file_name="retrieval.md",
            file_path="/tmp/retrieval.md",
            page_count=1,
            status="ready",
            created_at=T,
            updated_at=T,
        )
        insert_learning_unit(
            conn,
            id="unit-retrieval",
            document_id="doc-retrieval",
            title="检索单元",
            summary="摘要",
            key_points_json="[]",
            difficulties_json="[]",
            source_refs_json="[]",
            status="active",
            created_at=T,
            updated_at=T,
        )
        insert_question(
            conn,
            id="q-retrieval",
            learning_unit_id="unit-retrieval",
            type="concept_recall",
            stem="请写出要点。",
            answer="要点",
            explanation="",
            source_refs_json="[]",
            difficulty=None,
            created_at=T,
        )
        hinted_context = {
            "appDeliveryFacts": {**DELIVERY_FACTS, "assistance": "hint"}
        }
        plain_context = {"appDeliveryFacts": dict(DELIVERY_FACTS)}
        insert_answer_attempt(
            conn,
            id="attempt-hinted",
            question_id="q-retrieval",
            user_answer="要点",
            result="correct",
            missing_points_json="[]",
            error_reason="",
            source_refs_json="[]",
            created_at=T,
            observation_context_json=json.dumps(hinted_context),
        )
        insert_answer_attempt(
            conn,
            id="attempt-plain",
            question_id="q-retrieval",
            user_answer="要点",
            result="correct",
            missing_points_json="[]",
            error_reason="",
            source_refs_json="[]",
            created_at=T,
            observation_context_json=json.dumps(plain_context),
        )
        insert_answer_attempt(
            conn,
            id="attempt-legacy",
            question_id="q-retrieval",
            user_answer="要点",
            result="correct",
            missing_points_json="[]",
            error_reason="",
            source_refs_json="[]",
            created_at=T,
            observation_context_json=json.dumps({}),
        )
        conn.commit()

    hinted = recall_service.get_attempt(
        "doc-retrieval", "attempt-hinted", db_path=db_path
    )
    plain = recall_service.get_attempt("doc-retrieval", "attempt-plain", db_path=db_path)
    legacy = recall_service.get_attempt(
        "doc-retrieval", "attempt-legacy", db_path=db_path
    )

    assert hinted["hintState"]["state"] == HINT_STATE_SHOWN
    assert hinted["hintState"]["source"] == HINT_SOURCE_STANDARD_RETRIEVAL
    assert hinted["hintState"]["scope"]["kind"] == (
        HINT_SCOPE_STANDARD_RETRIEVAL_DELIVERY
    )
    assert plain["hintState"]["state"] == HINT_STATE_NOT_RECORDED
    assert legacy["hintState"]["state"] == HINT_STATE_UNKNOWN


def test_openui_artifact_submission_exposes_card_hint_state(db_path: Path) -> None:
    artifact = artifact_service.create_artifact(
        kind="openui",
        title="交互题卡",
        document=[
            {
                "id": "q1",
                "component": "shortAnswer",
                "props": {"prompt": "说明理由"},
            }
        ],
        raw="[]",
        sources=[],
        catalog_version=1,
        schema_version=1,
        db_path=db_path,
    )
    submitted = artifact_service.submit_artifact_answer(
        artifact_id=artifact["artifactId"],
        expected_revision=1,
        component_id="q1",
        answer={"kind": "short-answer", "text": "我的理由。"},
        hint_used=True,
        db_path=db_path,
    )
    state = submitted["observation"]["hintState"]
    assert state["state"] == HINT_STATE_SHOWN
    assert state["source"] == HINT_SOURCE_OPENUI_CARD
    assert state["scope"]["kind"] == HINT_SCOPE_OPENUI_CARD_SUBMISSION
    assert state["scope"]["artifactId"] == artifact["artifactId"]

    plain_artifact = artifact_service.create_artifact(
        kind="openui",
        title="另一张交互题卡",
        document=[
            {
                "id": "q1",
                "component": "shortAnswer",
                "props": {"prompt": "说明另一条理由"},
            }
        ],
        raw="[]",
        sources=[],
        catalog_version=1,
        schema_version=1,
        db_path=db_path,
    )
    plain = artifact_service.submit_artifact_answer(
        artifact_id=plain_artifact["artifactId"],
        expected_revision=1,
        component_id="q1",
        answer={"kind": "short-answer", "text": "另一份理由。"},
        db_path=db_path,
    )
    assert plain["observation"]["hintState"]["state"] == HINT_STATE_UNKNOWN


def test_api_omitted_hint_used_is_unknown_explicit_false_is_not_recorded_and_true_is_shown(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data_dir = tmp_path / "data"
    api_db = data_dir / "index" / "zhifan.sqlite3"
    monkeypatch.setattr(database, "get_default_data_dir", lambda: data_dir)
    monkeypatch.setattr(database, "get_default_database_path", lambda: api_db)
    database.init_database(api_db)
    client = TestClient(app)
    source = _seed_source(api_db)
    expected = {
        "omitted": HINT_STATE_UNKNOWN,
        "false": HINT_STATE_NOT_RECORDED,
        "true": HINT_STATE_SHOWN,
    }
    payloads = {
        "omitted": {},
        "false": {"hintUsed": False},
        "true": {"hintUsed": True},
    }

    activity = client.post(
        "/api/activities",
        json={
            "activityKind": "practice",
            "title": "练习",
            "resources": [{"kind": "document", "id": "doc-1"}],
        },
    ).json()
    for label in expected:
        response = client.post(
            f"/api/activities/{activity['id']}/observations",
            json={
                "resourceRef": {"kind": "document", "id": "doc-1"},
                "sourceType": "app_observed",
                "method": "manual_answer",
                "dedupeKey": f"activity-{label}",
                "body": "回答",
                **payloads[label],
            },
        )
        assert response.status_code == 200, response.text
        assert response.json()["observation"]["hintState"]["state"] == expected[label]

    for label in expected:
        artifact = artifact_service.create_artifact(
            kind="openui",
            title=f"题卡-{label}",
            document=[
                {
                    "id": "q1",
                    "component": "shortAnswer",
                    "props": {"prompt": "说明理由"},
                }
            ],
            raw="[]",
            sources=[],
            catalog_version=1,
            schema_version=1,
            db_path=api_db,
        )
        response = client.post(
            f"/api/artifacts/{artifact['artifactId']}/submissions",
            json={
                "revision": 1,
                "componentId": "q1",
                "answer": {"kind": "short-answer", "text": "我的理由"},
                **payloads[label],
            },
        )
        assert response.status_code == 200, response.text
        assert response.json()["observation"]["hintState"]["state"] == expected[label]

    session = client.post(
        "/api/review-sessions",
        json={"scopeKind": "concept", "scope": {"conceptId": "c-api"}},
    ).json()["session"]
    active = client.post(
        f"/api/review-sessions/{session['id']}/activate",
        json={"expectedRevision": session["revision"]},
    ).json()
    for label in expected:
        response = client.post(
            f"/api/review-sessions/{session['id']}/responses",
            json={
                "body": f"复习回答-{label}",
                "dedupeKey": f"review-{label}",
                **payloads[label],
            },
        )
        assert response.status_code == 200, response.text
        assert response.json()["response"]["hintState"]["state"] == expected[label]

    with closing(database.get_connection(api_db)) as conn:
        insert_question(
            conn,
            id="q-hint-api",
            learning_unit_id="unit-1",
            type="concept_recall",
            stem="请写出标准答案。",
            answer="标准答案",
            explanation="",
            source_refs_json="[]",
            difficulty=None,
            created_at=T,
        )
        conn.commit()
    for label in expected:
        response = client.post(
            "/api/questions/q-hint-api/answer",
            json={"answer": "标准答案", **payloads[label]},
        )
        assert response.status_code == 200, response.text
        assert response.json()["observation"]["hintState"]["state"] == expected[label]

    _fake_pack_generator(monkeypatch)
    for label in expected:
        thread = study_thread_service.create_thread(
            db_path=api_db,
            problem_statement=f"讲清题包提示状态 {label}",
            idempotency_key=f"thread-hint-api-{label}",
            source=source,
        )["bundle"]["thread"]
        generated = client.post(
            f"/api/study-threads/{thread['id']}/practice-pack", json={}
        )
        assert generated.status_code == 200, generated.text
        item = next(
            entry
            for entry in generated.json()["pack"]["items"]
            if entry["kind"] == "true_false"
        )
        response = client.post(
            f"/api/study-threads/{thread['id']}/practice-pack/items/"
            f"{item['itemId']}/submit",
            json={
                "idempotencyKey": f"pack-hint-api-{label}",
                "selectedKey": "false",
                **payloads[label],
            },
        )
        assert response.status_code == 200, response.text
        assert response.json()["hintState"]["state"] == expected[label]


def _api_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[TestClient, Path]:
    data_dir = tmp_path / "data"
    api_db = data_dir / "index" / "zhifan.sqlite3"
    monkeypatch.setattr(database, "get_default_data_dir", lambda: data_dir)
    monkeypatch.setattr(database, "get_default_database_path", lambda: api_db)
    database.init_database(api_db)
    return TestClient(app), api_db


def test_pack_group_hint_shown_derives_later_api_submission_without_retroactive_change(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, api_db = _api_env(tmp_path, monkeypatch)
    source = _seed_source(api_db)
    _fake_pack_generator(monkeypatch)

    def create_and_start(key: str) -> tuple[str, dict]:
        thread = study_thread_service.create_thread(
            db_path=api_db,
            problem_statement=f"题包 {key}",
            idempotency_key=f"thread-{key}",
            source=source,
        )["bundle"]["thread"]
        generated = client.post(
            f"/api/study-threads/{thread['id']}/practice-pack", json={}
        )
        assert generated.status_code == 200, generated.text
        return thread["id"], generated.json()["pack"]

    thread_id, pack = create_and_start("forward")
    first, second = pack["items"][0], pack["items"][1]
    first_response = client.post(
        f"/api/study-threads/{thread_id}/practice-pack/items/{first['itemId']}/submit",
        json={"idempotencyKey": "fwd-1", "selectedKey": "false", "hintUsed": True},
    )
    assert first_response.status_code == 200, first_response.text
    assert first_response.json()["hintState"]["state"] == HINT_STATE_SHOWN
    second_response = client.post(
        f"/api/study-threads/{thread_id}/practice-pack/items/{second['itemId']}/submit",
        json={"idempotencyKey": "fwd-2", "selectedKey": "A"},
    )
    assert second_response.status_code == 200, second_response.text
    assert second_response.json()["hintState"]["state"] == HINT_STATE_SHOWN

    reverse_id, reverse_pack = create_and_start("reverse")
    first, second = reverse_pack["items"][0], reverse_pack["items"][1]
    earlier = client.post(
        f"/api/study-threads/{reverse_id}/practice-pack/items/{first['itemId']}/submit",
        json={"idempotencyKey": "rev-1", "selectedKey": "false"},
    )
    assert earlier.status_code == 200, earlier.text
    assert earlier.json()["hintState"]["state"] == HINT_STATE_UNKNOWN
    later = client.post(
        f"/api/study-threads/{reverse_id}/practice-pack/items/{second['itemId']}/submit",
        json={"idempotencyKey": "rev-2", "selectedKey": "A", "hintUsed": True},
    )
    assert later.status_code == 200, later.text
    assert later.json()["hintState"]["state"] == HINT_STATE_SHOWN
    listed = client.get(f"/api/study-threads/{reverse_id}/practice-pack")
    assert listed.status_code == 200, listed.text
    stored = listed.json()["submissions"]
    assert stored[first["itemId"]]["hintState"]["state"] == HINT_STATE_UNKNOWN
    assert stored[second["itemId"]]["hintState"]["state"] == HINT_STATE_SHOWN


def test_idempotency_keys_distinguish_omitted_from_explicit_false(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, api_db = _api_env(tmp_path, monkeypatch)
    source = _seed_source(api_db)
    _fake_pack_generator(monkeypatch)

    activity = client.post(
        "/api/activities",
        json={
            "activityKind": "practice",
            "title": "练习",
            "resources": [{"kind": "document", "id": "doc-1"}],
        },
    ).json()
    observation_url = f"/api/activities/{activity['id']}/observations"
    observation_body = {
        "resourceRef": {"kind": "document", "id": "doc-1"},
        "sourceType": "app_observed",
        "method": "manual_answer",
        "dedupeKey": "hint-omitted-vs-false",
        "body": "回答",
    }
    assert client.post(observation_url, json=observation_body).status_code == 200
    conflict = client.post(observation_url, json={**observation_body, "hintUsed": False})
    assert conflict.status_code == 409, conflict.text
    assert conflict.json()["detail"]["code"] == "IDEMPOTENCY_CONFLICT"

    session = client.post(
        "/api/review-sessions",
        json={"scopeKind": "concept", "scope": {"conceptId": "c-key"}},
    ).json()["session"]
    client.post(
        f"/api/review-sessions/{session['id']}/activate",
        json={"expectedRevision": session["revision"]},
    )
    response_url = f"/api/review-sessions/{session['id']}/responses"
    response_body = {
        "body": "复习回答",
        "dedupeKey": "review-omitted-vs-false",
    }
    assert client.post(response_url, json=response_body).status_code == 200
    conflict = client.post(response_url, json={**response_body, "hintUsed": False})
    assert conflict.status_code == 409, conflict.text
    assert conflict.json()["detail"]["code"] == "IDEMPOTENCY_CONFLICT"

    with closing(database.get_connection(api_db)) as conn:
        insert_question(
            conn,
            id="q-key-conflict",
            learning_unit_id="unit-1",
            type="concept_recall",
            stem="请写出标准答案。",
            answer="标准答案",
            explanation="",
            source_refs_json="[]",
            difficulty=None,
            created_at=T,
        )
        conn.commit()
    answer_body = {"answer": "标准答案", "idempotencyKey": "answer-omitted-vs-false"}
    assert client.post("/api/questions/q-key-conflict/answer", json=answer_body).status_code == 200
    conflict = client.post(
        "/api/questions/q-key-conflict/answer",
        json={**answer_body, "hintUsed": False},
    )
    assert conflict.status_code == 409, conflict.text
    assert conflict.json()["detail"]["code"] == "IDEMPOTENCY_CONFLICT"

    thread = study_thread_service.create_thread(
        db_path=api_db,
        problem_statement="题包冲突",
        idempotency_key="thread-key-conflict",
        source=source,
    )["bundle"]["thread"]
    generated = client.post(
        f"/api/study-threads/{thread['id']}/practice-pack", json={}
    ).json()["pack"]
    item = generated["items"][0]
    submit_url = (
        f"/api/study-threads/{thread['id']}/practice-pack/items/{item['itemId']}/submit"
    )
    submit_body = {"idempotencyKey": "pack-omitted-vs-false", "selectedKey": "false"}
    assert client.post(submit_url, json=submit_body).status_code == 200
    conflict = client.post(submit_url, json={**submit_body, "hintUsed": False})
    assert conflict.status_code == 409, conflict.text
    assert conflict.json()["detail"]["code"] == "IDEMPOTENCY_CONFLICT"


def test_short_answer_pack_keeps_hint_state_and_creates_no_hint_weakness(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = _seed_source(db_path)
    pack_reply = {
        "hint": "先回想定义。",
        "items": [
            {
                "kind": "single_choice",
                "prompt": "图 3 的箭头指向哪一边？",
                "options": [
                    {"key": "A", "label": "从甲到乙", "isCorrect": True,
                     "explanation": "原文写甲到乙。"},
                    {"key": "B", "label": "从乙到甲", "isCorrect": False,
                     "explanation": "方向相反。"},
                ],
            },
            {
                "kind": "short_answer",
                "prompt": "用自己的话说明图 3 的因果链为什么不能颠倒。",
                "answer": "因为甲先发生，乙是结果。",
            },
        ],
    }
    monkeypatch.setattr(
        study_thread_service,
        "_pack_model_generation",
        lambda snapshot, *, focus_hint=None, retry_feedback=None, conversation_id=None: json.loads(
            json.dumps(pack_reply)
        ),
    )
    for key, hint_used, expected in (
        ("short-omitted", None, HINT_STATE_UNKNOWN),
        ("short-shown", True, HINT_STATE_SHOWN),
        ("short-false", False, HINT_STATE_NOT_RECORDED),
    ):
        thread = _create_thread(db_path, key=f"thread-{key}", source=source)
        generated = study_thread_service.generate_structured_practice_pack(
            thread["id"], db_path=db_path
        )["pack"]
        item = next(entry for entry in generated["items"] if entry["kind"] == "short_answer")
        kwargs = {} if hint_used is None else {"hint_used": hint_used}
        result = study_thread_service.submit_practice_pack_item(
            thread["id"],
            item["itemId"],
            db_path=db_path,
            idempotency_key=f"submit-{key}",
            text="因为甲先发生，乙是结果。",
            **kwargs,
        )
        assert result["hintState"]["state"] == expected
        assert result["weaknessItemId"] is None


def test_legacy_observation_row_projects_unknown_even_when_boolean_is_one(
    db_path: Path,
) -> None:
    activity = activity_service.start_activity(
        activity_kind="practice",
        title="旧观察",
        resources=[{"kind": "document", "id": "doc-1"}],
        db_path=db_path,
    )
    with closing(database.get_connection(db_path)) as conn:
        insert_learning_observation(
            conn,
            id="obs-legacy-openui",
            activity_id=activity["id"],
            resource_kind="document",
            resource_id="doc-1",
            source_type="app_observed",
            method="openui_submission",
            hint_used=True,
            occurred_at=T,
            observed_revision=None,
            body="旧作答",
            details_json=json.dumps({"componentId": "q1"}),
            dedupe_key="legacy-openui-obs",
            request_fingerprint="a" * 64,
            supersedes_id=None,
            created_at=T,
        )
        conn.commit()
        row = conn.execute(
            "SELECT * FROM learning_observations WHERE id = 'obs-legacy-openui'"
        ).fetchone()
    observation = activity_service.list_observations(activity["id"], db_path=db_path)[
        "observations"
    ][0]
    assert observation["hintState"]["state"] == HINT_STATE_UNKNOWN
    assert observation["hintUsed"] is None
    from app.services.hint_state_projection import openui_card_observation_hint_state

    card_state = openui_card_observation_hint_state(
        row,
        artifact_id="art-1",
        revision=1,
        component_id="q1",
        observation_id="obs-legacy-openui",
    )
    assert card_state["state"] == HINT_STATE_UNKNOWN
    assert card_state["source"] == HINT_SOURCE_OPENUI_CARD


def test_unknown_hint_state_is_not_collapsed_in_coach_comment_or_global_state(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tests.test_agent_hint_condition import _goal_db, _review, _session

    class RecordingClient:
        output = "继续补充依据。"
        sent: dict = {}

        def answer_with_context(self, *, context: str, **_kwargs: object) -> str:
            self.sent = json.loads(context)
            return self.output

    client = RecordingClient()
    monkeypatch.setattr(
        study_thread_coaching,
        "require_client",
        lambda **_kwargs: (client, "fixture"),
    )
    unknown_hint = {
        "state": HINT_STATE_UNKNOWN,
        "label": "未知",
        "source": HINT_SOURCE_CHALLENGE,
        "scope": {"kind": HINT_SCOPE_CHALLENGE_SUBMISSION},
    }
    study_thread_coaching.comment_on_response(
        prompt_body="题面", answer_text="作答", hint_used=unknown_hint
    )
    assert client.sent["hintUsed"] is None
    assert client.sent["hintState"]["state"] == HINT_STATE_UNKNOWN

    db = _goal_db(tmp_path)
    session = _session(db)
    review_session_service.record_response(
        session["id"], body="未提供字段的历史作答。", db_path=db
    )
    review = _review(db)
    assert review["lastAnswerHintState"]["state"] == HINT_STATE_UNKNOWN
    assert review["lastAnswerHintUsed"]["value"] is None
    globals_state = global_learning_state.resolve_global_learning_state(
        db_path=db, as_of="2026-01-02T00:00:00+00:00"
    )
    recent = globals_state["observed"]["review"]["recentResponses"]["items"][0]
    assert recent["hintState"]["state"] == HINT_STATE_UNKNOWN
    assert recent["hintUsed"] is None
    assert globals_state["observed"]["review"]["lastAnswerHintUsed"]["value"] is None


def test_answer_attempt_hint_state_merges_only_proven_same_submission_sources():
    from app.models.answer_submission import submission_fingerprint
    from app.models.hint_state import hint_state_flag

    raw = {"answer": "正确", "answerPayload": {}, "action": "answer"}
    old = submission_fingerprint("正确", {})
    omitted = submission_fingerprint("正确", {}, hint_used=None)
    hinted = submission_fingerprint("正确", {}, hint_used=True)
    other = submission_fingerprint("错误", {})

    def state(context, fingerprint=None, weakness=False):
        view = answer_attempt_hint_state(
            context,
            question_id="q-1",
            attempt_id="a-1",
            request_fingerprint=fingerprint,
            has_hint_dependency=weakness,
        )
        return view["state"], hint_state_flag(view)

    assert state({"rawSubmission": raw}) == (HINT_STATE_UNKNOWN, None)
    assert state({"rawSubmission": raw}, old) == (HINT_STATE_NOT_RECORDED, False)
    assert state({"rawSubmission": raw}, omitted) == (HINT_STATE_UNKNOWN, None)
    assert state({"rawSubmission": raw}, hinted) == (HINT_STATE_SHOWN, True)
    assert state({"rawSubmission": raw, "hintUsed": False}, old) == (
        HINT_STATE_NOT_RECORDED,
        False,
    )
    assert state(
        {
            "rawSubmission": raw,
            "hintUsed": True,
            "appDeliveryFacts": {**DELIVERY_FACTS, "assistance": "hint"},
        },
        hinted,
        True,
    ) == (HINT_STATE_SHOWN, True)
    assert state({"rawSubmission": raw, "hintUsed": False}, other) == (
        HINT_STATE_UNKNOWN,
        None,
    )
    assert state({"hintUsed": False}, hinted) == (HINT_STATE_UNKNOWN, None)
    assert state({"rawSubmission": raw, "hintUsed": False}, None, True) == (
        HINT_STATE_SHOWN,
        True,
    )
