"""An ordinary resumed run reads a user's acceptance, not a model suggestion."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.services import review_session_service, study_thread_service
from app.services.agent.child_env import child_environment
from app.storage import database
from tests.support.dsh_capture import prompt_texts
from tests.support.runtime_fixtures import dsh_logs, dsh_runtime, wait_terminal
from tests.test_coach_recommendation_accept import (
    _recommendation, _saved_answer, api, services,
)

from tests.test_document_reading import upload_and_units


@pytest.fixture
def db_path(tmp_path, monkeypatch):
    monkeypatch.setenv("ZHIFAN_IPC_DATA_DIR", str(tmp_path))
    db = tmp_path / "index" / "zhifan.sqlite3"
    monkeypatch.setattr(database, "get_default_data_dir", lambda: tmp_path)
    monkeypatch.setattr(database, "get_default_database_path", lambda: db)
    database.init_database(db)
    return db


HINT = "先区分图中变化的先后次序，再选择。"


def _record(db, services, api, monkeypatch):
    from app.main import app

    article = db.parent.parent / "因果链.md"
    article.write_text("# 图 3\n\n甲先变化，乙随后变化，两者并非同时变化。\n", encoding="utf-8")
    doc_id, units = upload_and_units(TestClient(app), article)
    unit_id = units[0].id
    thread = study_thread_service.create_thread(
        db_path=db, problem_statement="解释图 3 的因果关系", idempotency_key="resume-confirmed",
        source={"documentId": doc_id, "learningUnitId": unit_id},
    )["bundle"]["thread"]
    item_id = _saved_answer(db, monkeypatch, thread)
    with database.get_connection(db) as conn:
        question_id = conn.execute("SELECT question_id FROM answer_attempts").fetchone()[0]
        # One candidate, so reviewing the pack item offers explanation rather than
        # a second question. This is test material, not a learner operation.
        conn.execute("DELETE FROM questions WHERE learning_unit_id=? AND id<>?", (unit_id, question_id))
        conn.commit()
    challenge = study_thread_service.start_challenge(
        thread["id"], db_path=db, idempotency_key="resume-challenge",
        expected_thread_revision=thread["revision"], practice_question_id=question_id,
        mode="manual",
    )["challenge"]
    review_session_service.record_hint(
        challenge["reviewSessionId"], prompt_id=challenge["promptId"], body=HINT, db_path=db,
    )
    result = study_thread_service.submit_challenge(
        thread["id"], challenge["promptId"], selected_option_keys=["true"],
        db_path=db, idempotency_key="resume-answer",
    )
    thread, submission = result["thread"], result["submission"]
    assert submission["formalJudgement"]["result"] == "wrong"
    assert submission["hintUsed"] and submission["hints"][0]["body"] == HINT
    rec, _ = _recommendation(services, api, thread, item_id)
    assert rec["kind"] == "explain_step"
    path = f"/api/study-threads/{thread['id']}/coach-recommendations/{rec['recommendationId']}/accept"
    unaccepted = study_thread_service.get_thread_bundle(thread["id"], db_path=db)
    assert unaccepted.get("acceptedExplanation") is None
    out = api.post(path, json={"expectedThreadRevision": thread["revision"]})
    assert out.status_code == 200, out.text
    assert out.json()["status"] == "applied"
    return thread, submission, rec, out.json()["target"]["prompt"]


def _restart_request(root: Path, stage: str, thread_ids: list[str]) -> None:
    """A new app process and normal HTTP routes, with just DSH replaced by its stdio fixture."""
    from app.main import app
    from app.services.agent.wiring import get_services

    log_dir = root / stage
    log_dir.mkdir()
    prompt_log, call_log = dsh_logs(log_dir)
    runtime, _ = dsh_runtime(log_dir, prompt_log=prompt_log, call_log=call_log)
    counts = []
    with TestClient(app) as client:
        svc = get_services()
        svc.runtimes.register(runtime)
        for tid in thread_ids:
            preview = client.get("/api/agent/learning-context", params={"studyThreadId": tid})
            assert preview.is_success, preview.text
            run = client.post("/api/agent/runs", json={
                "input": "接着这个线程继续", "runtimeKind": "dsh",
                "context": {"studyThreadId": tid, **preview.json()["stamp"]},
            })
            assert run.status_code == 202, run.text
            body = run.json()
            terminal = wait_terminal(svc.runs, body["runId"])
            assert terminal.state == "completed", (terminal.state, terminal.error_code)
            counts.append(body["historyOmitted"])
    (log_dir / "state.json").write_text(json.dumps([os.getpid(), counts]))


@pytest.mark.skipif(os.name != "posix", reason="controlled DSH launcher uses /bin/sh")
def test_reopened_app_scopes_the_confirmed_step_and_exact_saved_answer(
    db_path, services, api, monkeypatch, tmp_path,
):
    thread, submission, _, accepted = _record(db_path, services, api, monkeypatch)
    other = study_thread_service.create_thread(
        db_path=db_path, problem_statement="另一个学习任务", idempotency_key="second-thread",
    )["bundle"]["thread"]
    for i in range(24):
        services.conversations.append(
            thread["conversationId"], role="user" if i % 2 == 0 else "assistant",
            content=f"历史第{i}轮：" + "超" * 340,
        )
    # No ambient credentials, user configuration, network provider, or desktop.
    home = tmp_path / "home"
    home.mkdir()
    # Preserve the CI interpreter's loader path, never the parent credentials.
    env = child_environment({"PATH": os.defpath, "HOME": str(home), "LANG": "C.UTF-8",
                             "ZHIFAN_IPC_DATA_DIR": str(db_path.parent.parent)})
    pids = []
    for label, tids in (("before", [thread["id"]]), ("reopened", [thread["id"], other["id"]])):
        result = subprocess.run(
            [sys.executable, "-m", "tests.test_coach_receipt_resume", str(tmp_path), label, *tids],
            env=env, cwd=Path(__file__).resolve().parents[1], timeout=60,
            capture_output=True, text=True,
        )
        assert result.returncode == 0, result.stderr + result.stdout
        pid, omitted = json.loads((tmp_path / label / "state.json").read_text())
        pids.append(pid)
        assert omitted[0] > 0
        frames = prompt_texts(dsh_logs(tmp_path / label)[0])
        assert len(frames) == len(tids)  # reading an acceptance never sends an extra run
        sent = frames[0]
        for fact in (submission["promptId"], submission["responseId"], HINT,
                     f"用户原文作答：{submission['answerText']}", "提交时的判定：错误", accepted):
            assert fact in sent
        assert "历史第0轮" not in sent
        if len(frames) == 2:
            for private in (thread["id"], submission["responseId"], HINT, accepted):
                assert private not in frames[1]
    assert pids[0] != pids[1]


def test_revised_thread_drops_the_old_receipt_and_keeps_its_explicit_next_action(
    db_path, services, api, monkeypatch,
):
    thread, _, _, _ = _record(db_path, services, api, monkeypatch)
    next_action = "下一轮自己画出两个变量的先后顺序。"
    study_thread_service.update_thread(
        thread["id"], db_path=db_path, idempotency_key="explicit-step",
        expected_thread_revision=thread["revision"], next_action=next_action,
    )
    context = api.get("/api/agent/learning-context", params={"studyThreadId": thread["id"]}).json()
    assert context["thread"]["nextAction"] == next_action
    assert "acceptedExplanation" not in context["thread"]


def test_removing_the_original_recommendation_does_not_resurrect_its_prompt(
    db_path, services, api, monkeypatch,
):
    from app.services.agent import coach_review
    from app.storage.agent_repository import find_message_ref

    thread, _, rec, accepted = _record(db_path, services, api, monkeypatch)
    assert study_thread_service.get_thread_bundle(
        thread["id"], db_path=db_path,
    )["acceptedExplanation"] == accepted
    with database.get_connection(db_path) as conn:
        source = find_message_ref(
            conn, conversation_id=thread["conversationId"], ref_kind=coach_review.RECOMMENDATION_REF_KIND,
            key="recommendationId", value=rec["recommendationId"],
        )
        conn.execute("DELETE FROM messages WHERE id=?", (source["id"],))
        conn.commit()
    assert study_thread_service.get_thread_bundle(
        thread["id"], db_path=db_path,
    )["acceptedExplanation"] is None


if __name__ == "__main__":
    _restart_request(Path(sys.argv[1]), sys.argv[2], sys.argv[3:])
