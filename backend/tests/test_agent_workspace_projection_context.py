"""#1161: the Agent context consumes the unified Learning Workspace projection.

The contract these tests fix:

* one workspace, one revision, one stamp. ``workspaceProjection`` in the Agent
  context is the *same* projection the Sidebar and the Concept Map read from
  ``GET /api/study-threads/{id}/workspace-projection`` - same owner call, same
  ``revision``, same ``stamp``, same sub-projection stamps - never a second
  derivation;
* the copy is bound to the thread revision the run resolved. A forward thread
  revision is adopted (auto-save), a backwards or fabricated projection revision
  is ``STALE_CONTEXT``, a projection read at another revision is
  ``REVISION_CONFLICT``, and a read that fails states ``unavailable`` with its
  reason instead of looking like an empty workspace;
* the Adaptive trace records which projection revision and stamp the turn
  consumed, so an audited turn can be replayed against the exact workspace;
* no Activity completion becomes a mastery claim, and no other thread's or
  objective version's structure reaches the context.
"""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.activities import router as activities_router
from app.api.notes import router as notes_router
from app.api.study_threads import router as study_threads_router
from app.services import learning_workspace_projection as unified_projection
from app.services.agent import (
    learning_context,
    prompt,
    workspace_projection_context,
)
from app.services.agent.adaptive_teaching import build_adaptive_turn
from app.services.agent.teaching import TeachingMode
from app.services.agent.tools.catalog import build_default_catalog
from app.services.study_thread_common import StudyThreadError
from app.storage import database

SECTION_HEADER = workspace_projection_context.SECTION_WORKSPACE_PROJECTION
NOTICE = workspace_projection_context.PROJECTION_NOTICE
NON_MASTERY_STATES = {"untouched", "touched", "learning", "difficulty"}
SNAPSHOT_AT = "2026-12-01T09:00:00+00:00"


@pytest.fixture()
def db_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "index" / "zhifan.sqlite3"
    monkeypatch.setattr(database, "get_default_database_path", lambda: path)
    database.init_database(path)
    return path


@pytest.fixture()
def api(db_path: Path) -> TestClient:
    assert db_path.exists()
    application = FastAPI()
    application.include_router(study_threads_router, prefix="/api")
    application.include_router(notes_router, prefix="/api")
    application.include_router(activities_router, prefix="/api")
    return TestClient(application)


def _create_workspace(
    api: TestClient,
    key: str,
    *,
    statement: str = "梳理线性代数",
    title: str | None = "线性代数",
) -> dict:
    payload: dict = {
        "confirmed": True,
        "decision": "create",
        "idempotencyKey": key,
        "problemStatement": statement,
    }
    if title is not None:
        payload["title"] = title
    response = api.post("/api/study-threads/confirm", json=payload)
    assert response.status_code == 201, response.text
    return response.json()["bundle"]


def _write_note(api: TestClient, note_id: str, key: str) -> None:
    updated = api.put(
        f"/api/notes/{note_id}",
        json={
            "expectedRevision": 1,
            "idempotencyKey": key,
            "bodyMarkdown": "# 特征值\n# 特征向量\n",
        },
    )
    assert updated.status_code == 200, updated.text


def _seal_objective(api: TestClient, thread_id: str, key: str) -> str:
    response = api.post(
        f"/api/study-threads/{thread_id}/objectives",
        json={
            "idempotencyKey": key,
            "actionText": "回忆特征值定义",
            "contentText": "掌握特征值",
            "criterion": {
                "type": "retrieval_text_set_v1",
                "responseMode": "text",
                "completion": "all_required",
                "requiredElements": [{"id": "r1", "acceptedTexts": ["特征值定义"]}],
            },
        },
    )
    assert response.status_code == 201, response.text
    return response.json()["objectiveVersion"]["id"]


def _append_checkpoint(api: TestClient, thread_id: str, *, key: str) -> dict:
    response = api.post(
        f"/api/study-threads/{thread_id}/checkpoints",
        json={
            "idempotencyKey": key,
            "expectedThreadRevision": 1,
            "entryKind": "learning_record",
            "learnerQuote": "先复习特征值定义",
            "checkpointSummary": "已复习定义",
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


def _completed_activity(
    api: TestClient,
    *,
    title: str,
    resources: list[dict],
) -> dict:
    created = api.post(
        "/api/activities",
        json={
            "activityKind": "practice",
            "title": title,
            "status": "active",
            "resources": resources,
        },
    )
    assert created.status_code == 200, created.text
    activity = created.json()
    closed = api.post(
        f"/api/activities/{activity['id']}/complete",
        json={"status": "completed"},
    )
    assert closed.status_code == 200, closed.text
    return closed.json()


def _record_observation(
    api: TestClient,
    activity: dict,
    *,
    resource: dict,
    thread_id: str,
    objective_id: str,
    dedupe_key: str,
) -> None:
    response = api.post(
        f"/api/activities/{activity['id']}/observations",
        json={
            "resourceRef": resource,
            "sourceType": "app_observed",
            "method": "self_check",
            "dedupeKey": dedupe_key,
            "hintUsed": True,
            "body": "特征值 作答错误",
            "details": {
                "threadId": thread_id,
                "objectiveVersionId": objective_id,
                "prompt": "判断特征值的定义",
                "result": "wrong",
                "judged": True,
            },
        },
    )
    assert response.status_code == 200, response.text


def _seed_workspace(api: TestClient, *, key: str = "agent-projection") -> tuple:
    bundle = _create_workspace(api, key)
    thread_id = bundle["thread"]["id"]
    note_id = bundle["thread"]["noteId"]
    _write_note(api, note_id, f"{key}-note")
    objective_id = _seal_objective(api, thread_id, f"{key}-objective")
    note_link = {"kind": "note", "id": note_id}
    activity = _completed_activity(
        api,
        title="练习特征值",
        resources=[note_link, {"kind": "practice", "id": "pack-eigenvalue"}],
    )
    _record_observation(
        api,
        activity,
        resource=note_link,
        thread_id=thread_id,
        objective_id=objective_id,
        dedupe_key=f"{key}-observation",
    )
    return thread_id, note_id, objective_id


def _resolve(
    db_path: Path, thread_id: str, *, at: str = SNAPSHOT_AT
) -> learning_context.LearningContext:
    return learning_context.resolve_learning_context(
        db_path=db_path, study_thread_id=thread_id, snapshot_at=at
    )


def _wire(context: learning_context.LearningContext) -> dict:
    projection = context.to_wire()["workspaceProjection"]
    assert isinstance(projection, dict)
    return projection


def _reading(db_path: Path) -> dict[str, int]:
    tables = ("study_threads", "notes", "note_revisions", "learning_activities")
    with closing(sqlite3.connect(db_path)) as conn:
        return {
            table: int(conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])
            for table in tables
        }


def test_agent_context_carries_the_projection_the_workspace_reads(
    api: TestClient, db_path: Path
) -> None:
    thread_id, _note_id, objective_id = _seed_workspace(api)
    endpoint = api.get(f"/api/study-threads/{thread_id}/workspace-projection")
    assert endpoint.status_code == 200, endpoint.text
    projection = endpoint.json()

    before = _reading(db_path)
    context = _resolve(db_path, thread_id)
    after = _reading(db_path)
    assert after == before

    wire = _wire(context)
    assert wire["state"] == "provided"
    assert wire["source"] == workspace_projection_context.PROJECTION_SOURCE
    assert wire["readOnly"] is True
    assert wire["writesFormalFacts"] is False

    assert wire["workspaceId"] == projection["workspace"]["id"] == thread_id
    assert wire["revision"] == projection["workspace"]["revision"]
    assert wire["revision"] == projection["revision"]
    assert wire["revision"] == context.thread.revision
    assert wire["stamp"] == projection["stamp"]
    assert wire["stamp"].startswith("sha256:")
    assert wire["projectionVersion"] == projection["projectionVersion"]
    assert wire["subProjections"] == {
        "conceptCandidates": projection["subProjections"]["conceptCandidates"],
        "conceptOverlays": projection["subProjections"]["conceptOverlays"],
    }
    assert wire["objectiveVersionId"] == objective_id
    assert wire["focusQuestion"]["text"] == projection["focusQuestion"]["text"]
    assert wire["focusQuestion"]["source"] == projection["focusQuestion"]["source"]
    assert wire["objective"]["objectiveVersionId"] == objective_id
    assert wire["objective"]["available"] is True

    endpoint_labels = [item["label"] for item in projection["concepts"]]
    assert {item["label"] for item in wire["concepts"]} <= set(endpoint_labels)
    assert wire["concepts"]
    endpoint_relations = {item["id"] for item in projection["relations"]}
    assert {item["relationId"] for item in wire["relations"]} <= endpoint_relations
    endpoint_sources = projection["sources"]
    assert len(wire["sources"]) <= len(endpoint_sources)
    for source in wire["sources"]:
        assert source in endpoint_sources
    assert {item["activityId"] for item in wire["activities"]} <= {
        item["activityId"] for item in projection["activities"]
    }

    endpoint_overlays = {
        item["conceptId"]: item for item in projection["evidenceOverlays"]
    }
    assert wire["evidenceOverlays"]
    for overlay in wire["evidenceOverlays"]:
        source_overlay = endpoint_overlays[overlay["conceptId"]]
        assert overlay["state"] == source_overlay["state"]
        assert overlay["stateLabel"] == source_overlay["stateLabel"]
        assert overlay["nextActivity"]["title"] == (
            source_overlay["nextActivity"]["title"]
        )
        assert overlay["nextActivity"]["objectiveAligned"] == (
            source_overlay["nextActivity"]["objectiveAligned"]
        )

    stamp = context.stamp()
    assert stamp["workspaceProjectionWorkspaceId"] == thread_id
    assert stamp["workspaceProjectionRevision"] == projection["workspace"]["revision"]
    assert stamp["workspaceProjectionStamp"] == projection["stamp"]
    assert stamp["threadRevision"] == stamp["workspaceProjectionRevision"]


def test_the_rendered_context_carries_the_projection_as_data(
    api: TestClient, db_path: Path
) -> None:
    thread_id, _note_id, _objective_id = _seed_workspace(api)
    context = _resolve(db_path, thread_id)
    rendered = prompt.render_context_sections(context._model_view())

    assert SECTION_HEADER in rendered
    assert f"workspaceId={thread_id}" in rendered
    assert "聚焦问题：梳理线性代数" in rendered
    assert "概念：" in rendered
    assert "不是掌握结论" in rendered
    assert NOTICE in rendered
    assert rendered.index(SECTION_HEADER) > rendered.index(
        prompt.SECTION_THREAD
    )


def test_a_run_without_a_thread_has_no_projection_and_no_section(
    db_path: Path,
) -> None:
    context = learning_context.resolve_learning_context(
        db_path=db_path, global_scope=True
    )
    wire = context.to_wire()["workspaceProjection"]
    assert wire["state"] == "not_provided"
    assert wire["stateBasis"] == (
        workspace_projection_context.PROJECTION_NOT_PROVIDED_REASON
    )
    assert wire["workspaceId"] is None
    assert wire["revision"] is None
    assert wire["stamp"] is None
    assert wire["projectionVersion"] is None
    assert context.stamp()["workspaceProjectionRevision"] is None
    assert workspace_projection_context.render_workspace_projection_section(
        context._model_view()
    ) == ""


def test_forward_thread_revision_is_adopted_and_records_the_new_projection(
    api: TestClient, db_path: Path
) -> None:
    thread_id, _note_id, _objective_id = _seed_workspace(api)
    previewed = _resolve(db_path, thread_id)
    preview_stamp = previewed.stamp()
    assert preview_stamp["workspaceProjectionRevision"] == 1

    _append_checkpoint(api, thread_id, key="agent-projection-checkpoint")

    sent = _resolve(db_path, thread_id)
    assert sent.thread.revision == 2
    assert sent.stamp()["workspaceProjectionRevision"] == 2
    assert sent.stamp()["workspaceProjectionStamp"] != (
        preview_stamp["workspaceProjectionStamp"]
    )
    assert sent.stamp()["threadRevision"] == 2

    learning_context.require_same_context(preview_stamp, sent)


def test_a_fabricated_projection_revision_is_refused(
    api: TestClient, db_path: Path
) -> None:
    thread_id, _note_id, _objective_id = _seed_workspace(api)
    context = _resolve(db_path, thread_id)
    stamp = context.stamp()
    assert stamp["workspaceProjectionRevision"] == 1

    for field, value in (
        ("workspaceProjectionRevision", 5),
        ("workspaceProjectionRevision", -1),
        ("workspaceProjectionRevision", 1.0),
        ("workspaceProjectionStamp", "sha256:fabricated"),
        ("workspaceProjectionWorkspaceId", "thread-elsewhere"),
    ):
        fabricated = stamp | {field: value}
        with pytest.raises(learning_context.ContextUnavailable) as raised:
            learning_context.require_same_context(fabricated, context)
        assert raised.value.code == "STALE_CONTEXT"
        assert field in raised.value.detail["staleFields"]


def test_an_older_previewed_projection_is_the_forward_drift_it_is(
    api: TestClient, db_path: Path
) -> None:
    thread_id, _note_id, _objective_id = _seed_workspace(api)
    context = _resolve(db_path, thread_id)
    stamp = context.stamp()
    older = stamp | {
        "threadRevision": 1,
        "workspaceProjectionRevision": 0,
        "workspaceProjectionStamp": "sha256:older",
    }

    learning_context.require_same_context(older, context)
    assert context.stamp()["workspaceProjectionRevision"] == 1


def test_a_projection_read_at_another_revision_is_a_conflict(
    api: TestClient, db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    thread_id, _note_id, _objective_id = _seed_workspace(api)
    real = unified_projection.read_learning_workspace_projection(
        thread_id, db_path=db_path
    )
    advanced = json.loads(json.dumps(real))
    advanced["workspace"]["revision"] += 1
    advanced["workspace"]["identity"]["revision"] += 1
    advanced["revision"] += 1

    def _advanced(thread_id: str, *, db_path: Path | str) -> dict:
        del thread_id, db_path
        return advanced

    monkeypatch.setattr(
        unified_projection, "read_learning_workspace_projection", _advanced
    )
    with pytest.raises(
        workspace_projection_context.WorkspaceProjectionConflict
    ) as raised:
        _resolve(db_path, thread_id)
    assert raised.value.code == "REVISION_CONFLICT"
    assert raised.value.detail["projectionRevision"] == 2
    assert raised.value.detail["threadRevision"] == 1
    assert raised.value.detail["studyThreadId"] == thread_id


def test_a_failed_projection_read_is_an_explicit_unavailable_state(
    api: TestClient, db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    thread_id, _note_id, _objective_id = _seed_workspace(api)

    def _fail(thread_id: str, *, db_path: Path | str) -> dict:
        del thread_id, db_path
        raise StudyThreadError("RESOURCE_NOT_FOUND", "学习空间投影不存在。", 404)

    monkeypatch.setattr(
        unified_projection, "read_learning_workspace_projection", _fail
    )
    context = _resolve(db_path, thread_id)
    wire = _wire(context)
    assert wire["state"] == "unavailable"
    assert wire["stateBasis"] == "RESOURCE_NOT_FOUND"
    assert wire["revision"] is None
    assert wire["stamp"] is None
    assert context.stamp()["workspaceProjectionRevision"] is None
    rendered = prompt.render_context_sections(context._model_view())
    assert SECTION_HEADER in rendered
    assert "本次没有读到统一工作区投影（原因：RESOURCE_NOT_FOUND）" in rendered
    assert "概念：" not in rendered


def test_two_threads_never_mix_their_projection(api: TestClient, db_path: Path) -> None:
    first_id, _first_note, first_objective = _seed_workspace(
        api, key="agent-projection-first"
    )
    second_bundle = _create_workspace(
        api, "agent-projection-second", statement="梳理概率论", title="概率论"
    )
    second_id = second_bundle["thread"]["id"]

    first = _wire(_resolve(db_path, first_id))
    second = _wire(_resolve(db_path, second_id))

    assert first["workspaceId"] == first_id
    assert second["workspaceId"] == second_id
    assert first["stamp"] != second["stamp"]
    assert first["title"] == "线性代数"
    assert second["title"] == "概率论"
    assert second["focusQuestion"]["text"] == "梳理概率论"
    assert first["objectiveVersionId"] == first_objective
    assert second["objectiveVersionId"] is None
    assert first["objective"]["objectiveVersionId"] == first_objective
    assert second["objective"] is None or (
        second["objective"]["objectiveVersionId"] is None
    )
    assert all(item["conceptId"] != first_id for item in second["concepts"])
    assert not [
        item
        for item in second["concepts"]
        if item["conceptId"] in {concept["conceptId"] for concept in first["concepts"]}
    ]


def test_a_completed_activity_is_a_record_not_a_mastery_claim(
    api: TestClient, db_path: Path
) -> None:
    thread_id, _note_id, _objective_id = _seed_workspace(api)
    context = _resolve(db_path, thread_id)
    wire = _wire(context)

    assert wire["evidenceOverlays"]
    assert {item["state"] for item in wire["evidenceOverlays"]} <= NON_MASTERY_STATES
    assert all(
        item["stateLabel"] not in {"已掌握", "掌握"}
        for item in wire["evidenceOverlays"]
    )
    assert wire["recordSummary"]["state"] in {
        "no_records",
        "records",
        "unavailable",
    }
    assert all(
        overlay["limitations"] for overlay in wire["evidenceOverlays"]
    )
    rendered = prompt.render_context_sections(context._model_view())
    assert "掌握结论" in rendered
    assert "不是掌握结论" in rendered


def test_the_adaptive_trace_records_the_consumed_projection(
    api: TestClient, db_path: Path
) -> None:
    thread_id, _note_id, _objective_id = _seed_workspace(api)
    context = _resolve(db_path, thread_id)
    wire_context = context.to_wire()
    projection = wire_context["workspaceProjection"]

    turn = build_adaptive_turn(
        requested_mode=TeachingMode.GUIDED,
        user_input="我还是分不清特征值",
        history=(),
        history_meta=None,
        learning_context_wire=wire_context,
        catalog=build_default_catalog(),
        runtime_kind="dsh",
        selected_tools=(),
        authorized_material=context.material,
        authorized_thread_id=thread_id,
        authorized_thread_revision=context.thread.revision,
        authorized_global_scope=False,
    )
    trace = turn.trace["workspaceProjection"]
    assert trace["state"] == "provided"
    assert trace["source"] == workspace_projection_context.PROJECTION_SOURCE
    assert trace["workspaceId"] == thread_id
    assert trace["revision"] == projection["revision"]
    assert trace["stamp"] == projection["stamp"]
    assert trace["subProjections"] == projection["subProjections"]
    assert trace["conceptIds"] == [
        item["conceptId"] for item in projection["concepts"]
    ]
    assert trace["evidenceOverlayConceptIds"] == [
        item["conceptId"] for item in projection["evidenceOverlays"]
    ]
    assert trace["nextActivityConceptIds"]
    assert trace["readOnly"] is True
    assert trace["writesFormalFacts"] is False
    assert turn.run_context["adaptiveTrace"]["workspaceProjection"] == trace
    assert turn.run_context["learningContext"]["workspaceProjection"] == projection
    assert "workspaceProjection" not in turn.trace["inputSources"]["learningContext"]


def test_trace_summary_without_a_projection_states_not_provided() -> None:
    summary = workspace_projection_context.trace_summary({"goal": None})
    assert summary["state"] == (
        workspace_projection_context.PROJECTION_STATE_NOT_PROVIDED
    )
    assert summary["stateBasis"] == "learning_context_has_no_workspace_projection"
    assert workspace_projection_context.trace_summary(None)["state"] == (
        workspace_projection_context.PROJECTION_STATE_NOT_PROVIDED
    )


def test_the_agent_copy_is_bounded_and_says_what_it_omitted(
    api: TestClient, db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    thread_id, _note_id, _objective_id = _seed_workspace(api)
    real = unified_projection.read_learning_workspace_projection(
        thread_id, db_path=db_path
    )
    inflated = json.loads(json.dumps(real))
    inflated["concepts"] = [
        dict(inflated["concepts"][0], id=f"concept-{index}")
        for index in range(workspace_projection_context.MAX_PROJECTION_CONCEPTS + 3)
    ]
    inflated["focusQuestion"]["text"] = "长" * 1_200
    inflated["nextAction"] = "动" * 1_000
    for overlay in inflated["evidenceOverlays"]:
        overlay["nextActivity"] = dict(
            overlay["nextActivity"], title="步" * 1_000
        )

    def _inflated(thread_id: str, *, db_path: Path | str) -> dict:
        del thread_id, db_path
        return inflated

    monkeypatch.setattr(
        unified_projection, "read_learning_workspace_projection", _inflated
    )
    wire = _wire(_resolve(db_path, thread_id))

    assert len(wire["concepts"]) == (
        workspace_projection_context.MAX_PROJECTION_CONCEPTS
    )
    assert wire["omittedConcepts"] == 3
    assert len(wire["focusQuestion"]["text"]) <= (
        workspace_projection_context.MAX_FOCUS_QUESTION_CHARS
        + len(workspace_projection_context.TRUNCATION_MARK)
    )
    assert wire["focusQuestion"]["truncated"] is True
    assert wire["nextAction"].endswith(workspace_projection_context.TRUNCATION_MARK)
    assert len(wire["nextAction"]) <= (
        workspace_projection_context.MAX_PROJECTION_TEXT_CHARS
        + len(workspace_projection_context.TRUNCATION_MARK)
    )
    for overlay in wire["evidenceOverlays"]:
        title = overlay["nextActivity"]["title"]
        assert title.endswith(workspace_projection_context.TRUNCATION_MARK)
        assert len(title) <= (
            workspace_projection_context.MAX_PROJECTION_TEXT_CHARS
            + len(workspace_projection_context.TRUNCATION_MARK)
        )
    rendered = prompt.render_context_sections(
        _resolve(db_path, thread_id)._model_view()
    )
    assert "另有 3 个 Concept 因本次预算没有发送。" in rendered


def test_two_turns_on_one_thread_record_each_projection_revision(
    api: TestClient, db_path: Path
) -> None:
    from app.services.agent.adaptive_teaching import TeachingHarness
    from app.services.agent.fake_runtime import FakeRuntime
    from app.services.agent.run_command import start_conversation_run
    from app.services.agent.runtime_adapter import RunState
    from tests.agent_support import default_profile, make_services

    thread_id, _note_id, _objective_id = _seed_workspace(api)
    runtime = FakeRuntime()
    services, _store, _clock = make_services(
        runtime=runtime, db_path=db_path, profile=default_profile()
    )
    services.conversations.create(title="特征值两回合", conversation_id="conv-1161")

    first = _resolve(db_path, thread_id)
    first_record = start_conversation_run(
        services=services,
        adapter=runtime,
        conversation_id="conv-1161",
        user_input="我还是分不清特征值和特征向量",
        teaching_mode=TeachingMode.GUIDED.value,
        teaching_harness=TeachingHarness.ADAPTIVE,
        learning=first,
    )
    assert first_record.state is RunState.COMPLETED
    first_trace = runtime.start_requests[-1].context["adaptiveTrace"]
    first_projection = first_trace["workspaceProjection"]
    assert first_projection["state"] == "provided"
    assert first_projection["revision"] == 1
    assert first_projection["stamp"] == first.stamp()["workspaceProjectionStamp"]
    assert first_projection["workspaceId"] == thread_id
    assert first_projection["nextActivityConceptIds"]

    _append_checkpoint(api, thread_id, key="agent-projection-two-turn")

    second = _resolve(db_path, thread_id)
    second_runtime = FakeRuntime()
    second_record = start_conversation_run(
        services=services,
        adapter=second_runtime,
        conversation_id="conv-1161",
        user_input="那我先自己说说区别",
        teaching_mode=TeachingMode.GUIDED.value,
        teaching_harness=TeachingHarness.ADAPTIVE,
        learning=second,
    )
    assert second_record.state is RunState.COMPLETED
    second_trace = second_runtime.start_requests[-1].context["adaptiveTrace"]
    second_projection = second_trace["workspaceProjection"]
    assert second_projection["revision"] == 2
    assert second_projection["revision"] == second.thread.revision
    assert second_projection["stamp"] == second.stamp()["workspaceProjectionStamp"]
    assert second_projection["stamp"] != first_projection["stamp"]
    assert second_projection["workspaceId"] == first_projection["workspaceId"]
    assert second_projection["readOnly"] is True
    assert second_projection["writesFormalFacts"] is False
    assert services.runs.get_run(second_record.id).context["adaptiveTrace"][
        "workspaceProjection"
    ] == second_projection


def test_a_revoked_thread_projection_is_not_consumed(
    api: TestClient, db_path: Path
) -> None:
    from app.services.agent import memory_control

    thread_id, _note_id, _objective_id = _seed_workspace(api)
    before = _wire(_resolve(db_path, thread_id))
    assert before["state"] == "provided"
    assert {"特征值", "特征向量"} <= {item["label"] for item in before["concepts"]}

    memory_control.revoke_source(
        source_ref=f"study_threads:{thread_id}", db_path=db_path
    )
    revoked = _resolve(db_path, thread_id)
    wire = _wire(revoked)
    assert wire["state"] == "unavailable"
    assert wire["stateBasis"] == workspace_projection_context.PROJECTION_REVOKED_REASON
    assert wire["revision"] is None
    assert "concepts" not in wire
    rendered = prompt.render_context_sections(revoked._model_view())
    assert "特征值" not in rendered
    assert "特征向量" not in rendered
    assert "本次没有读到统一工作区投影（原因：study_thread_revoked）" in rendered


def test_a_projection_conflict_from_the_owner_is_a_refusal(
    api: TestClient, db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    thread_id, _note_id, _objective_id = _seed_workspace(api)

    def _conflict(thread_id: str, *, db_path: Path | str) -> dict:
        del thread_id, db_path
        raise StudyThreadError(
            "WORKSPACE_PROJECTION_CONFLICT", "工作区在读取过程中发生了变更。", 409
        )

    monkeypatch.setattr(
        unified_projection, "read_learning_workspace_projection", _conflict
    )
    with pytest.raises(
        workspace_projection_context.WorkspaceProjectionConflict
    ) as raised:
        _resolve(db_path, thread_id)
    assert raised.value.code == "REVISION_CONFLICT"
    assert raised.value.detail["reason"] == "WORKSPACE_PROJECTION_CONFLICT"
    assert raised.value.detail["threadRevision"] == 1


def test_a_revocation_during_the_read_is_not_leaked(
    api: TestClient, db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.services.agent import memory_control

    thread_id, _note_id, _objective_id = _seed_workspace(api)
    real = unified_projection.read_learning_workspace_projection

    def _revoke_while_reading(thread_id: str, *, db_path: Path | str) -> dict:
        payload = real(thread_id, db_path=db_path)
        memory_control.revoke_source(
            source_ref=f"study_threads:{thread_id}", db_path=db_path
        )
        return payload

    monkeypatch.setattr(
        unified_projection,
        "read_learning_workspace_projection",
        _revoke_while_reading,
    )
    context = _resolve(db_path, thread_id)
    wire = _wire(context)
    assert wire["state"] == "unavailable"
    assert wire["stateBasis"] == workspace_projection_context.PROJECTION_REVOKED_REASON
    assert "concepts" not in wire
    assert context.stamp()["workspaceProjectionRevision"] is None
    rendered = prompt.render_context_sections(context._model_view())
    assert "study_thread_revoked" in rendered
    assert "概念：" not in rendered

    after = _resolve(db_path, thread_id)
    assert _wire(after)["stateBasis"] == (
        workspace_projection_context.PROJECTION_REVOKED_REASON
    )
    assert "特征值" not in prompt.render_context_sections(after._model_view())
