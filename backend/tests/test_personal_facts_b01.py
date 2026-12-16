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
    activity_service,
    answer_service,
    goal_intent_service,
)
from app.services.agent import prompt, recall_sources, wiring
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
    goal_detail = client.get(f"/api/goals/{goal_id}").json()
    intent_version_id = goal_detail["intent"]["id"]
    goal_preview = _preview(client, goalId=goal_id)
    background = goal_preview["personalFacts"]["background"]
    assert background["state"] == "provided"
    texts = [item["text"] for item in background["items"]]
    assert any("边界正确的二分查找" in text for text in texts)
    for item in background["items"]:
        authorization = item["authorization"]
        assert authorization["basis"] == "scope"
        assert authorization["scope"]["goalId"] == goal_id
        assert authorization["inScope"] is True
        assert authorization["crossScope"] is False
        assert authorization["crossScopeRequiresExplicitGrant"] is False
        assert authorization["revocationApplies"] is False
        assert item["source"]["id"] == intent_version_id
        assert item["sourceRef"] == f"goal_intent_versions:{intent_version_id}"
        assert item["source"]["owner"] == "goal_intent_service.get_goal"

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
    assert note_fact["authorization"]["basis"] == "unknown"
    assert note_fact["authorization"]["inScope"] is False
    assert note_fact["authorization"]["crossScope"] is True
    assert note_fact["authorization"]["crossScopeRequiresExplicitGrant"] is True
    assert note_fact["authorization"]["revocationApplies"] is False
    assert note_fact["source"]["owner"] == "note_service.list_notes"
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
    assert contradiction["authorization"]["basis"] == "scope"
    assert contradiction["authorization"]["inScope"] is True
    assert contradiction["authorization"]["revocationApplies"] is True
    assert prior["items"][0]["authorization"]["revocationApplies"] is True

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
    assert "已按当前明确证据更正为" in model_input
    assert "不再作为当前依据" not in model_input
    assert "新作答「正确」" in model_input
    assert f"answer_attempts:{new_attempt}" in model_input
    assert prior["items"][0]["text"].endswith("现已被更新的「正确」结果取代。")

    granted = client.post(
        "/api/agent/memory/grant",
        json={**params, "sourceRef": f"answer_attempts:{new_attempt}"},
    )
    assert granted.status_code == 200, granted.text
    granted_fact = next(
        item
        for item in _preview(client, **params)["personalFacts"]["counterEvidence"]["items"]
        if item["sourceRef"] == f"answer_attempts:{new_attempt}"
    )
    assert granted_fact["authorization"]["basis"] == "explicit_grant"
    assert granted_fact["authorization"]["inScope"] is True
    assert granted_fact["authorization"]["crossScope"] is False
    assert granted_fact["authorization"]["revocationApplies"] is True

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
    assert facts["corrections"]["items"][0]["stance"] == "correction"
    assert facts["corrections"]["items"][0]["source"]["owner"] == "study_thread_service.append_checkpoint"
    record_fact = prerequisites["items"][0]
    assert record_fact["authorization"]["basis"] == "scope"
    assert record_fact["authorization"]["inScope"] is True
    assert record_fact["authorization"]["revocationApplies"] is True
    assert facts["corrections"]["items"][0]["authorization"]["revocationApplies"] is True
    checkpoint_refs = [
        item["sourceRef"]
        for group in ("prerequisites", "corrections")
        for item in facts[group]["items"]
    ]
    revoked = client.post(
        "/api/agent/memory/revoke",
        json={"sourceRef": f"study_threads:{thread_id}"},
    )
    assert revoked.status_code == 200, revoked.text
    after_revoke = _preview(client, studyThreadId=thread_id)["personalFacts"]
    assert after_revoke["prerequisites"]["items"] == []
    assert after_revoke["corrections"]["items"] == []
    encoded = json.dumps(after_revoke, ensure_ascii=False)
    assert "以前学过快排的分区" not in encoded
    assert "应当左闭右开" not in encoded
    for checkpoint_ref in checkpoint_refs:
        assert checkpoint_ref not in encoded


def _table_counts(db_path: Path, tables: tuple[str, ...]) -> dict[str, int]:
    with sqlite3.connect(db_path) as conn:
        return {
            table: int(conn.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0])
            for table in tables
        }


def test_revoked_thread_never_resurrects_through_global_state_prompt_or_facts(env) -> None:
    client, db_path, runtime = env
    unit = seed_document(db_path, document_id="doc-b02", unit_count=1)[0]
    note = client.post(
        "/api/notes",
        json={
            "noteId": "note-b02",
            "title": "线程之外的独立笔记",
            "bodyMarkdown": "线程笔记正文",
            "idempotencyKey": "note-b02",
        },
    )
    assert note.status_code == 200, note.text
    created = client.post(
        "/api/study-threads",
        json={
            "idempotencyKey": "thread-b02",
            "problemStatement": "撤回线程的题干",
            "title": "会被撤回的线程标题",
            "sourceRef": {"documentId": "doc-b02", "learningUnitId": unit},
            "noteId": "note-b02",
        },
    )
    assert created.status_code in (200, 201), created.text
    thread_id = created.json()["bundle"]["thread"]["id"]

    before = _preview(client, scope="global")
    state = before["learningState"]["observed"]
    assert [item["id"] for item in state["threads"]["items"]] == [thread_id]
    pressure_before = next(
        item for item in state["reviewPressure"]["items"] if item["threadId"] == thread_id
    )
    assert pressure_before["title"] == "会被撤回的线程标题"
    assert "dueReviewCount" in pressure_before

    revoked = client.post(
        "/api/agent/memory/revoke",
        json={"sourceRef": f"study_threads:{thread_id}"},
    )
    assert revoked.status_code == 200, revoked.text

    for _ in range(2):
        after = _preview(client, scope="global")
        observed = after["learningState"]["observed"]
        assert observed["threads"]["items"] == []
        assert observed["reviewPressure"]["items"] == []
        wire_text = json.dumps(after, ensure_ascii=False)
        assert "会被撤回的线程标题" not in wire_text
        assert "撤回线程的题干" not in wire_text
        assert "线程之外的独立笔记" in wire_text
        rendered = prompt.render_prompt(
            user_input="全局再看一下", learning_context=after
        )
        assert "会被撤回的线程标题" not in rendered
        assert thread_id not in json.dumps(observed, ensure_ascii=False)

    run = client.post(
        "/api/agent/runs",
        json={
            "input": "撤回后全局再问",
            "runtimeKind": "fake",
            "context": {"scope": "global", **after["stamp"]},
        },
    )
    assert run.status_code == 202, run.text
    sent = run.json()["learningContext"]
    assert sent["learningState"]["observed"]["threads"]["items"] == []
    assert sent["learningState"]["observed"]["reviewPressure"]["items"] == []
    model_input = prompt.build_prompt(runtime.start_requests[-1])
    assert "会被撤回的线程标题" not in model_input
    assert thread_id not in json.dumps(sent["learningState"], ensure_ascii=False)


def test_global_facts_report_unknown_authorization_and_real_external_owner(env) -> None:
    client, db_path, _runtime = env
    activity_service.record_external_learning(
        raw_text="自己在外网看了一节课",
        dedupe_key="b01-external",
        occurred_on="2026-01-01",
        db_path=db_path,
    )
    created_note = client.post(
        "/api/notes",
        json={
            "noteId": "note-global",
            "title": "全局笔记",
            "bodyMarkdown": "只有用户自己知道的内容",
            "idempotencyKey": "note-global",
        },
    )
    assert created_note.status_code == 200, created_note.text

    facts = _preview(client, scope="global")["personalFacts"]
    items = facts["background"]["items"]
    external = next(
        item for item in items if item["kind"] == "external_practice_report"
    )
    assert external["source"]["owner"] == (
        "storage.activity_repository.list_external_learning_records"
    )
    assert external["authorization"]["basis"] == "unknown"
    assert external["authorization"]["inScope"] is False
    assert external["authorization"]["crossScope"] is False
    assert external["authorization"]["revocationApplies"] is False
    note = next(item for item in items if item["kind"] == "linked_note")
    assert note["sourceRef"] == "notes:note-global"
    assert note["authorization"]["basis"] == "unknown"
    assert note["authorization"]["inScope"] is False
    assert note["authorization"]["revocationApplies"] is False


def test_cross_scope_attempt_is_not_admitted_or_labeled_authorized(env) -> None:
    client, db_path, _runtime = env
    units = seed_document(db_path, document_id="doc-b03", unit_count=2)
    add_judgment_questions(db_path, units[0], ("q-scope-a",))
    add_judgment_questions(db_path, units[1], ("q-scope-b",))
    answer_a = client.post(
        "/api/questions/q-scope-a/answer",
        json={"answer": "错误", "idempotencyKey": "scope-a-wrong"},
    )
    assert answer_a.status_code == 200, answer_a.text
    attempt_a = str(answer_a.json()["attemptId"])
    answer_b = client.post(
        "/api/questions/q-scope-b/answer",
        json={"answer": "错误", "idempotencyKey": "scope-b-wrong"},
    )
    assert answer_b.status_code == 200, answer_b.text
    attempt_b = str(answer_b.json()["attemptId"])
    params = {"documentId": "doc-b03", "learningUnitId": units[0]}

    before = _preview(client, **params)
    counter = before["personalFacts"]["counterEvidence"]
    assert counter["state"] == "provided"
    assert [item["sourceRef"] for item in counter["items"]] == [
        f"answer_attempts:{attempt_a}"
    ]
    in_scope_auth = counter["items"][0]["authorization"]
    assert in_scope_auth["basis"] == "scope"
    assert in_scope_auth["inScope"] is True
    assert in_scope_auth["crossScope"] is False
    assert in_scope_auth["crossScopeRequiresExplicitGrant"] is False
    assert in_scope_auth["revocationApplies"] is True
    assert before["personalFacts"]["priorJudgments"]["state"] == "none"
    assert attempt_b not in json.dumps(before, ensure_ascii=False)

    granted = client.post(
        "/api/agent/memory/grant",
        json={**params, "sourceRef": f"answer_attempts:{attempt_b}"},
    )
    assert granted.status_code == 200, granted.text
    after_grant = _preview(client, **params)
    granted_candidate = next(
        item
        for item in after_grant["recall"]["candidates"]
        if item["ref"]["id"] == attempt_b
    )
    assert granted_candidate["ref"]["domain"] == "answer_attempts"
    assert granted_candidate["authorizedBy"] == "explicit_grant"
    after_counter = after_grant["personalFacts"]["counterEvidence"]
    assert [item["sourceRef"] for item in after_counter["items"]] == [
        f"answer_attempts:{attempt_a}"
    ]
    assert after_counter["items"][0]["authorization"]["basis"] == "scope"
    assert after_counter["items"][0]["authorization"]["inScope"] is True
    assert "explicit_grant" not in json.dumps(
        after_grant["personalFacts"], ensure_ascii=False
    )

    granted_in_scope = client.post(
        "/api/agent/memory/grant",
        json={**params, "sourceRef": f"answer_attempts:{attempt_a}"},
    )
    assert granted_in_scope.status_code == 200, granted_in_scope.text
    granted_fact = _preview(client, **params)["personalFacts"]["counterEvidence"][
        "items"
    ][0]
    assert granted_fact["sourceRef"] == f"answer_attempts:{attempt_a}"
    assert granted_fact["authorization"]["basis"] == "explicit_grant"
    assert granted_fact["authorization"]["inScope"] is True
    assert granted_fact["authorization"]["crossScope"] is False

    revoke = client.post(
        "/api/agent/memory/revoke",
        json={"sourceRef": f"answer_attempts:{attempt_b}"},
    )
    assert revoke.status_code == 200, revoke.text
    after_revoke = _preview(client, **params)
    assert attempt_b not in json.dumps(after_revoke, ensure_ascii=False)
    assert all(
        candidate["ref"]["id"] != attempt_b
        for candidate in after_revoke["recall"]["candidates"]
    )
    sticky = client.post(
        "/api/agent/memory/grant",
        json={**params, "sourceRef": f"answer_attempts:{attempt_b}"},
    )
    assert sticky.status_code == 409, sticky.text


def test_goal_only_note_fact_reports_unknown_cross_scope_until_scope_is_authorized(
    env,
) -> None:
    client, db_path, _runtime = env
    unit = seed_document(db_path, document_id="doc-b05", unit_count=1)[0]
    goal_id = _create_goal(client)
    created_note = client.post(
        "/api/notes",
        json={
            "noteId": "note-b05",
            "title": "目标笔记",
            "bodyMarkdown": "目标关联笔记正文",
            "idempotencyKey": "note-b05",
        },
    )
    assert created_note.status_code == 200, created_note.text
    linked = client.put("/api/notes/note-b05/goals", json={"goalIds": [goal_id]})
    assert linked.status_code == 200, linked.text

    goal_only = _preview(client, goalId=goal_id)
    items = goal_only["personalFacts"]["background"]["items"]
    note_fact = next(item for item in items if item["kind"] == "linked_note")
    assert note_fact["authorization"]["basis"] == "unknown"
    assert note_fact["authorization"]["inScope"] is False
    assert note_fact["authorization"]["crossScope"] is True
    assert note_fact["authorization"]["crossScopeRequiresExplicitGrant"] is True
    goal_fact = next(
        item for item in items if item["kind"] == "goal_completion_criteria"
    )
    assert goal_fact["authorization"]["basis"] == "scope"
    assert goal_fact["authorization"]["inScope"] is True
    assert goal_fact["authorization"]["crossScope"] is False
    assert goal_fact["authorization"]["crossScopeRequiresExplicitGrant"] is False

    scoped = _preview(
        client, goalId=goal_id, documentId="doc-b05", learningUnitId=unit
    )
    scoped_items = scoped["personalFacts"]["background"]["items"]
    scoped_note = next(item for item in scoped_items if item["kind"] == "linked_note")
    assert scoped_note["sourceRef"] == "notes:note-b05"
    assert scoped_note["authorization"]["basis"] == "scope"
    assert scoped_note["authorization"]["inScope"] is True
    assert scoped_note["authorization"]["crossScope"] is False
    assert scoped_note["authorization"]["crossScopeRequiresExplicitGrant"] is False


def test_personal_facts_dependency_failures_map_to_typed_503(
    env, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, db_path, _runtime = env
    _create_goal(client)
    stamp = _preview(client, goalId="goal-b01")["stamp"]
    original_get_goal = goal_intent_service.get_goal

    goal_calls: list[str] = []

    def goal_storage_failure(goal_id: str, *, db_path):
        goal_calls.append(goal_id)
        if len(goal_calls) >= 3:
            raise sqlite3.OperationalError("database is locked")
        return original_get_goal(goal_id, db_path=db_path)

    monkeypatch.setattr(goal_intent_service, "get_goal", goal_storage_failure)
    locked = client.get("/api/agent/learning-context", params={"goalId": "goal-b01"})
    assert locked.status_code == 503, locked.text
    assert locked.json()["detail"]["code"] == "SOURCE_UNAVAILABLE"
    assert len(goal_calls) == 3
    monkeypatch.setattr(goal_intent_service, "get_goal", original_get_goal)

    missing_calls: list[str] = []

    def goal_vanished(goal_id: str, *, db_path):
        missing_calls.append(goal_id)
        if len(missing_calls) >= 3:
            raise goal_intent_service.GoalError("RESOURCE_NOT_FOUND", "目标不存在")
        return original_get_goal(goal_id, db_path=db_path)

    monkeypatch.setattr(goal_intent_service, "get_goal", goal_vanished)
    missing = client.get("/api/agent/learning-context", params={"goalId": "goal-b01"})
    assert missing.status_code == 503, missing.text
    assert missing.json()["detail"]["code"] == "SOURCE_UNAVAILABLE"
    assert len(missing_calls) == 3
    missing_calls.clear()
    run = client.post(
        "/api/agent/runs",
        json={
            "input": "目标消失后再发",
            "runtimeKind": "fake",
            "context": stamp,
        },
    )
    assert run.status_code == 503, run.text
    assert run.json()["detail"]["code"] == "SOURCE_UNAVAILABLE"
    assert len(missing_calls) == 3
    monkeypatch.setattr(goal_intent_service, "get_goal", original_get_goal)

    original_scope = recall_sources.scope_from_context
    scope_calls: list[str] = []

    def scope_storage_failure(context, *, db_path):
        scope_calls.append(str(getattr(context, "snapshot_at", "")))
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(recall_sources, "scope_from_context", scope_storage_failure)
    unavailable = client.get(
        "/api/agent/learning-context", params={"goalId": "goal-b01"}
    )
    assert unavailable.status_code == 503, unavailable.text
    assert unavailable.json()["detail"]["code"] == "SOURCE_UNAVAILABLE"
    assert len(scope_calls) == 1


def test_all_attempts_revoked_keeps_recent_attempts_consistent(env) -> None:
    client, db_path, _runtime = env
    unit = seed_document(db_path, document_id="doc-b04", unit_count=1)[0]
    add_judgment_questions(db_path, unit, ("q-all-revoked",))
    params = {"documentId": "doc-b04", "learningUnitId": unit}
    answered = client.post(
        "/api/questions/q-all-revoked/answer",
        json={"answer": "错误", "idempotencyKey": "all-revoked-wrong"},
    )
    assert answered.status_code == 200, answered.text
    attempt_id = str(answered.json()["attemptId"])
    before = _preview(client, **params)["learningState"]["observed"]["recentAttempts"]
    assert before["state"] == "records"
    assert before["count"] == 1
    assert before["items"][0]["attemptId"] == attempt_id

    revoked = client.post(
        "/api/agent/memory/revoke",
        json={"sourceRef": f"answer_attempts:{attempt_id}"},
    )
    assert revoked.status_code == 200, revoked.text
    after = _preview(client, **params)
    recent = after["learningState"]["observed"]["recentAttempts"]
    assert recent["state"] == "no_records"
    assert recent["count"] == 0
    assert recent["countComplete"] is True
    assert recent["items"] == []
    assert recent["omitted"] == 0
    assert "truncation" not in recent
    assert attempt_id not in json.dumps(after, ensure_ascii=False)
    assert after["personalFacts"]["counterEvidence"]["state"] == "unknown"
    assert after["personalFacts"]["counterEvidence"]["reason"] == "no_observed_attempts"


PERSONAL_FACTS_FIELD_PATHS = (
    Path(__file__).parent / "fixtures" / "learning-state" / "personal-facts-field-paths.json"
)


def _field_paths(value: object, prefix: str = "") -> set[str]:
    if isinstance(value, dict) and value:
        paths: set[str] = set()
        for key, child in value.items():
            paths |= _field_paths(child, f"{prefix}.{key}" if prefix else key)
        return paths
    if isinstance(value, list):
        if not value:
            return {prefix + "[]"}
        paths = set()
        for child in value:
            paths |= _field_paths(child, prefix + "[]")
        return paths
    return {prefix}


def test_personal_facts_prompt_fields_match_the_committed_panel_contract(
    env, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, db_path, _runtime = env

    class _Clock(datetime):
        current = datetime(2026, 1, 2, 10, 0, 0, tzinfo=UTC)

        @classmethod
        def now(cls, tz=None):
            return cls.current if tz is None else cls.current.astimezone(tz)

    monkeypatch.setattr(answer_service, "datetime", _Clock)
    units = seed_document(db_path, document_id="doc-paths", unit_count=1)
    add_judgment_questions(db_path, units[0], ("q-path",))
    goal_id = _create_goal(client)
    note = client.post(
        "/api/notes",
        json={
            "noteId": "note-paths",
            "title": "路径笔记",
            "bodyMarkdown": "摘要行",
            "idempotencyKey": "note-paths",
        },
    )
    assert note.status_code == 200, note.text
    linked = client.put("/api/notes/note-paths/goals", json={"goalIds": [goal_id]})
    assert linked.status_code == 200, linked.text
    params = {"goalId": goal_id, "documentId": "doc-paths", "learningUnitId": units[0]}
    _Clock.current = datetime(2026, 1, 2, 10, 0, 0, tzinfo=UTC)
    wrong = client.post(
        "/api/questions/q-path/answer",
        json={"answer": "错误", "idempotencyKey": "paths-wrong"},
    )
    assert wrong.status_code == 200, wrong.text
    _Clock.current = datetime(2026, 1, 2, 10, 0, 5, tzinfo=UTC)
    correct = client.post(
        "/api/questions/q-path/answer",
        json={"answer": "正确", "idempotencyKey": "paths-correct"},
    )
    assert correct.status_code == 200, correct.text
    goal_facts = _preview(client, **params)["personalFacts"]

    created = client.post(
        "/api/study-threads",
        json={
            "idempotencyKey": "thread-paths",
            "problemStatement": "解释边界",
            "title": "路径线程",
            "sourceRef": {"documentId": "doc-paths", "learningUnitId": units[0]},
        },
    )
    assert created.status_code in (200, 201), created.text
    thread_id = created.json()["bundle"]["thread"]["id"]
    revision = int(client.get(f"/api/study-threads/{thread_id}").json()["thread"]["revision"])
    recorded = client.post(
        f"/api/study-threads/{thread_id}/checkpoints",
        json={
            "idempotencyKey": "paths-record",
            "expectedThreadRevision": revision,
            "entryKind": "learning_record",
            "learnerQuote": "学过排序",
        },
    )
    assert recorded.status_code in (200, 201), recorded.text
    revision = int(client.get(f"/api/study-threads/{thread_id}").json()["thread"]["revision"])
    corrected = client.post(
        f"/api/study-threads/{thread_id}/checkpoints",
        json={
            "idempotencyKey": "paths-correction",
            "expectedThreadRevision": revision,
            "entryKind": "correction",
            "learnerQuote": "边界改左闭右开",
            "evidenceQuote": "不变式",
        },
    )
    assert corrected.status_code in (200, 201), corrected.text
    thread_facts = _preview(client, studyThreadId=thread_id)["personalFacts"]

    paths = sorted(_field_paths(goal_facts) | _field_paths(thread_facts))
    normalized = sorted(
        path
        for path in paths
        if not (path.endswith("[]") and any(other.startswith(path + ".") for other in paths))
    )
    committed = json.loads(PERSONAL_FACTS_FIELD_PATHS.read_text(encoding="utf-8"))
    assert normalized == committed["personalFactFieldPaths"], (
        "personal facts prompt fields changed: update the panel and regenerate "
        f"{PERSONAL_FACTS_FIELD_PATHS.name} deliberately"
    )
    # The prompt renders exactly the same JSON field set the panel reads.
    rendered = prompt.render_personal_facts_section(goal_facts)
    body = rendered.split("\n", 1)[1]
    assert prompt.SECTION_PERSONAL_FACTS in rendered
    assert sorted(_field_paths(json.loads(body))) == sorted(
        path
        for path in _field_paths(goal_facts)
        if not (
            path.endswith("[]")
            and any(other.startswith(path + ".") for other in _field_paths(goal_facts))
        )
    )
