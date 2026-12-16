"""B01 E5/M04-06: real-entry personalized facts, correction, removal and revoke.

Every fact in these tests is created through the owning API/command entry (goal,
note, attempt, study-thread checkpoint, revoke); the preview and run wire are
then read back from the real HTTP endpoints. No projection input is hand-built.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services import (
    answer_service,
)
from app.services.agent import prompt, wiring
from app.services.agent.fake_runtime import FakeRuntime
from app.storage import database, init_database
from tests.agent_support import default_profile, make_services
from tests.support.memory_recall_fixtures import (
    add_judgment_questions,
    seed_document,
    stub_material_reader,
)

SNAPSHOT_AT = "2026-01-02T00:00:00+00:00"


@pytest.fixture()
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    data_dir = tmp_path / "data"
    db_path = data_dir / "index" / "zhifan.sqlite3"
    db_path.parent.mkdir(parents=True)
    monkeypatch.setattr(database, "get_default_data_dir", lambda: data_dir)
    monkeypatch.setattr(database, "get_default_database_path", lambda: db_path)
    init_database(db_path)
    stub_material_reader(monkeypatch, db_path)
    runtime = FakeRuntime()
    services, _store, _clock = make_services(
        runtime=runtime, profile=default_profile(), db_path=db_path
    )
    wiring.configure(services)
    client = TestClient(app)
    yield client, db_path, runtime
    wiring.reset()


def _preview(client: TestClient, **params: str) -> dict:
    response = client.get("/api/agent/learning-context", params=params)
    assert response.status_code == 200, response.text
    return response.json()


def _create_goal(client: TestClient) -> str:
    response = client.post(
        "/api/goals",
        json={
            "goalId": "goal-b01",
            "name": "掌握二分查找边界",
            "goalKind": "open_learning",
            "description": "已有循环和数组基础",
            "completionCriteria": "能徒手写出边界正确的二分查找",
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    return str(body.get("id") or body["goal"]["id"])


def test_unknown_without_source_and_sourced_goal_note_correction_removal(env) -> None:
    client, db_path, _runtime = env
    unit = seed_document(db_path, document_id="doc-b01", unit_count=1)[0]
    counts_before = _table_counts(db_path, ("goals", "goal_intent_versions", "notes", "note_revisions"))

    no_selection = _preview(client)
    facts = no_selection["personalFacts"]
    assert facts["background"]["state"] == "unknown"
    assert facts["background"]["reason"] == "no_scope_selected"
    assert facts["prerequisites"]["state"] == "unknown"
    assert facts["priorJudgments"]["state"] == "unknown"
    assert facts["counterEvidence"]["state"] == "unknown"
    assert facts["corrections"]["state"] == "unknown"
    assert _table_counts(db_path, ("goals", "goal_intent_versions", "notes", "note_revisions")) == counts_before

    unit_only = _preview(
        client, documentId="doc-b01", learningUnitId=unit
    )["personalFacts"]
    assert unit_only["background"]["state"] == "unknown"
    assert unit_only["background"]["reason"] == "no_authorized_source"
    assert unit_only["prerequisites"]["state"] == "unknown"

    goal_id = _create_goal(client)
    goal_preview = _preview(client, goalId=goal_id)
    background = goal_preview["personalFacts"]["background"]
    assert background["state"] == "provided"
    texts = [item["text"] for item in background["items"]]
    assert any("边界正确的二分查找" in text for text in texts)
    for item in background["items"]:
        assert item["authorization"]["basis"] == "selected_scope_only"
        assert item["authorization"]["scope"]["goalId"] == goal_id
        assert item["source"]["owner"] == "goal_intent_service.get_goal"
        assert item["sourceRef"].startswith("goal_intent_versions:")

    created_note = client.post(
        "/api/notes",
        json={
            "noteId": "note-b01",
            "title": "二分草稿",
            "bodyMarkdown": "旧理解：右边界要减一",
            "idempotencyKey": "create-note-b01",
        },
    )
    assert created_note.status_code == 200, created_note.text
    linked = client.put("/api/notes/note-b01/goals", json={"goalIds": [goal_id]})
    assert linked.status_code == 200, linked.text
    note_preview = _preview(client, goalId=goal_id)
    note_items = note_preview["personalFacts"]["background"]["items"]
    note_fact = next(item for item in note_items if item["kind"] == "linked_note")
    assert note_fact["sourceRef"] == "notes:note-b01"
    assert "旧理解：右边界要减一" in note_fact["text"]
    assert note_preview["learningState"]["observed"]["relatedNotes"]["items"][0]["noteId"] == "note-b01"

    updated = client.put(
        "/api/notes/note-b01",
        json={
            "expectedRevision": 1,
            "idempotencyKey": "update-note-b01",
            "title": "二分草稿（已纠正）",
            "bodyMarkdown": "纠正后：右边界取左闭右开",
        },
    )
    assert updated.status_code == 200, updated.text
    corrected = next(
        item
        for item in _preview(client, goalId=goal_id)["personalFacts"]["background"]["items"]
        if item["kind"] == "linked_note"
    )
    assert "纠正后：右边界取左闭右开" in corrected["text"]
    assert "旧理解" not in corrected["text"]
    with sqlite3.connect(db_path) as conn:
        revisions = conn.execute(
            "SELECT body_markdown FROM note_revisions WHERE note_id = 'note-b01' ORDER BY revision"
        ).fetchall()
    assert [row[0] for row in revisions] == ["旧理解：右边界要减一", "纠正后：右边界取左闭右开"]

    deleted = client.delete("/api/notes/note-b01")
    assert deleted.status_code == 200, deleted.text
    after_delete = _preview(client, goalId=goal_id)["personalFacts"]["background"]["items"]
    assert all(item["kind"] != "linked_note" for item in after_delete)
    assert all("note-b01" not in str(item) for item in after_delete)

    intent_updated = client.post(
        f"/api/goals/{goal_id}/intent",
        json={"completionCriteria": "新条件：解释左闭右开"},
    )
    assert intent_updated.status_code == 200, intent_updated.text
    after_intent = _preview(client, goalId=goal_id)["personalFacts"]["background"]["items"]
    assert any("新条件：解释左闭右开" in item["text"] for item in after_intent)
    assert all("能徒手写出边界正确的二分查找" not in item["text"] for item in after_intent)
    detail = client.get(f"/api/goals/{goal_id}").json()
    assert len(detail["intentVersions"]) == 2


def test_contrary_evidence_revokes_without_resurrection_through_real_endpoints(
    env, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, db_path, runtime = env

    class _AnswerClock(datetime):
        current = datetime(2026, 1, 2, 10, 0, 0, tzinfo=UTC)

        @classmethod
        def now(cls, tz=None):
            return cls.current if tz is None else cls.current.astimezone(tz)

    monkeypatch.setattr(answer_service, "datetime", _AnswerClock)
    unit = seed_document(db_path, document_id="doc-b01", unit_count=1)[0]
    add_judgment_questions(db_path, unit, ("q-b01",))
    goal_id = _create_goal(client)
    params = {"goalId": goal_id, "documentId": "doc-b01", "learningUnitId": unit}

    before = _preview(client, **params)["personalFacts"]
    assert before["priorJudgments"]["state"] == "unknown"
    assert before["counterEvidence"]["state"] == "unknown"

    _AnswerClock.current = datetime(2026, 1, 2, 10, 0, 0, tzinfo=UTC)
    wrong = client.post(
        "/api/questions/q-b01/answer",
        json={"answer": "错误", "idempotencyKey": "wrong-1"},
    )
    assert wrong.status_code == 200, wrong.text
    old_attempt = str(wrong.json()["attemptId"])
    after_wrong = _preview(client, **params)["personalFacts"]
    assert after_wrong["priorJudgments"]["state"] == "none"
    assert after_wrong["priorJudgments"]["reason"] == "no_superseded_judgment"
    counter = after_wrong["counterEvidence"]
    assert counter["state"] == "provided"
    assert counter["items"][0]["sourceRef"] == f"answer_attempts:{old_attempt}"
    assert counter["items"][0]["stance"] == "counter"

    _AnswerClock.current = datetime(2026, 1, 2, 10, 0, 5, tzinfo=UTC)
    correct = client.post(
        "/api/questions/q-b01/answer",
        json={"answer": "正确", "idempotencyKey": "correct-2"},
    )
    assert correct.status_code == 200, correct.text
    new_attempt = str(correct.json()["attemptId"])
    preview = _preview(client, **params)
    facts = preview["personalFacts"]
    prior = facts["priorJudgments"]
    assert prior["state"] == "provided"
    assert prior["items"][0]["state"] == "superseded"
    assert prior["items"][0]["sourceRef"] == f"answer_attempts:{old_attempt}"
    assert prior["items"][0]["supersededBy"]["sourceRef"] == f"answer_attempts:{new_attempt}"
    contradiction = next(
        item
        for item in facts["counterEvidence"]["items"]
        if item.get("stance") == "contradicts_prior_judgment"
    )
    assert contradiction["sourceRef"] == f"answer_attempts:{new_attempt}"
    assert contradiction["contradictsRef"] == f"answer_attempts:{old_attempt}"
    assert contradiction["verification"] == "observed_attempt_evidence"
    assert facts["notEvidence"] is True

    created_run = client.post(
        "/api/agent/runs",
        json={
            "input": "我上一题错了，现在这题对了，请解释为什么",
            "runtimeKind": "fake",
            "context": preview["stamp"],
        },
    )
    assert created_run.status_code == 202, created_run.text
    sent = created_run.json()["learningContext"]
    assert sent["personalFacts"] == facts
    request = runtime.start_requests[-1]
    model_input = prompt.build_prompt(request)
    assert prompt.SECTION_PERSONAL_FACTS in model_input
    assert "修正解释：" in model_input
    assert f"answer_attempts:{new_attempt}" in model_input

    revoke = client.post(
        "/api/agent/memory/revoke",
        json={"sourceRef": f"answer_attempts:{old_attempt}"},
    )
    assert revoke.status_code == 200, revoke.text
    after_revoke = _preview(client, **params)
    revoked_facts = after_revoke["personalFacts"]
    assert revoked_facts["priorJudgments"]["state"] == "none"
    assert revoked_facts["priorJudgments"]["items"] == []
    assert revoked_facts["counterEvidence"]["state"] == "none"
    revoked_attempts = after_revoke["learningState"]["observed"]["recentAttempts"]["items"]
    assert [item["attemptId"] for item in revoked_attempts] == [new_attempt]
    wire_text = json.dumps(after_revoke, ensure_ascii=False)
    assert old_attempt not in wire_text
    revoked_input = prompt.render_prompt(
        user_input="撤回旧判断后再看", learning_context=after_revoke
    )
    assert old_attempt not in revoked_input
    assert "修正解释：" not in revoked_input

    sticky = client.post(
        "/api/agent/memory/grant",
        json={**params, "sourceRef": f"answer_attempts:{old_attempt}"},
    )
    assert sticky.status_code == 409, sticky.text
    rebuilt = _preview(client, **params)
    assert old_attempt not in json.dumps(rebuilt, ensure_ascii=False)


def test_confirmed_correction_and_learning_record_are_sourced_from_checkpoints(env) -> None:
    client, db_path, _runtime = env
    unit = seed_document(db_path, document_id="doc-b01", unit_count=1)[0]
    created = client.post(
        "/api/study-threads",
        json={
            "idempotencyKey": "thread-b01",
            "problemStatement": "解释二分查找的边界",
            "title": "二分边界线程",
            "sourceRef": {"documentId": "doc-b01", "learningUnitId": unit},
        },
    )
    assert created.status_code in (200, 201), created.text
    thread_id = created.json()["bundle"]["thread"]["id"]
    bundle = client.get(f"/api/study-threads/{thread_id}").json()
    revision = int(bundle["thread"]["revision"])

    first = client.post(
        f"/api/study-threads/{thread_id}/checkpoints",
        json={
            "idempotencyKey": "cp-record",
            "expectedThreadRevision": revision,
            "entryKind": "learning_record",
            "learnerQuote": "以前学过快排的分区",
        },
    )
    assert first.status_code in (200, 201), first.text
    after_first = client.get(f"/api/study-threads/{thread_id}").json()
    second = client.post(
        f"/api/study-threads/{thread_id}/checkpoints",
        json={
            "idempotencyKey": "cp-correction",
            "expectedThreadRevision": int(after_first["thread"]["revision"]),
            "entryKind": "correction",
            "learnerQuote": "我刚才说右边界减一是错的，应当左闭右开",
            "evidenceQuote": "区间不变式和循环条件",
        },
    )
    assert second.status_code in (200, 201), second.text

    facts = _preview(client, studyThreadId=thread_id)["personalFacts"]
    prerequisites = facts["prerequisites"]
    assert prerequisites["state"] == "provided"
    assert "以前学过快排的分区" in prerequisites["items"][0]["text"]
    assert prerequisites["items"][0]["verification"] == "user_confirmed_record_not_mastery"
    assert prerequisites["items"][0]["sourceRef"].startswith("study_thread_checkpoints:")
    corrections = facts["corrections"]
    assert corrections["state"] == "provided"
    assert "应当左闭右开" in corrections["items"][0]["text"]
    assert corrections["items"][0]["stance"] == "correction"
    assert corrections["items"][0]["source"]["owner"] == "study_thread_service.append_checkpoint"


def _table_counts(db_path: Path, tables: tuple[str, ...]) -> dict[str, int]:
    with sqlite3.connect(db_path) as conn:
        return {
            table: int(conn.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0])
            for table in tables
        }
