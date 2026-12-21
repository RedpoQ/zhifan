"""Coach review (#351): the review command reads a saved answer, writes no half-state.

What these tests prove, in the order a reviewer would check them:

* a saved practice-pack item is read back **from the thread's own receipt** — the
  prompt, the declared options, the answer given, the verdict saved with it and
  whether a hint was used — and the review run carries those facts plus the one
  next step the server chose;
* an OpenUI observation with a committed verdict is reviewed against that verdict;
  an observation with none is ``pending_judgement`` and never quotes a verdict it
  does not have;
* the recommendation is chosen from the thread's own judgeable questions in the
  source unit, excluding the question just answered, and falls back to
  ``explain_step`` when there is none to bind;
* a stale thread revision, a submission from another thread, a busy conversation
  and a missing provider are all refused **before** a run or a message exists, so
  the saved answer is exactly as it was;
* only a ``completed`` run leaves a recommendation on its assistant message.

Nothing here calls a model or a provider: the runtime is the deterministic
``FakeRuntime`` and the verdicts come from the answer owner, which never needs a
model.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import agent as agent_api
from app.api import coach_reviews as coach_reviews_api
from app.services import activity_service, artifact_service, study_thread_service
from app.services.agent import learning_context, wiring
from app.services.agent.fake_runtime import FakeRuntime, text
from app.services.agent.provider_service import ProviderDraft, ProviderModel
from app.services.agent.runtime_adapter import FinishReason, RuntimeOutcome
from app.services.agent.wiring import build_services
from app.services.agent_store_sqlite import build_store
from app.services.study_thread_service import StudyThreadError
from app.storage import database, init_database
from app.storage.artifact_repository import insert_artifact


DOCUMENT_ID = "doc-coach"
UNIT_ID = "doc-coach-unit-001"
OTHER_QUESTION_ID = "question-coach-other"
REVIEW_REPLY = "你答对了这一步的因果方向，但第二段的判断没有依据。"

RAW_PACK = {
    "hint": "先回想图 3 的因果链。",
    "items": [
        {
            "kind": "true_false",
            "prompt": "图 3 中两个变量同时变化。",
            "options": [
                {
                    "key": "true",
                    "label": "正确",
                    "isCorrect": False,
                    "explanation": "两个变量是先后关系。",
                },
                {
                    "key": "false",
                    "label": "错误",
                    "isCorrect": True,
                    "explanation": "图中确实不是同时变化。",
                },
            ],
            "noteTakeaway": "两个变量是先后关系。",
        },
        {
            "kind": "single_choice",
            "prompt": "图 3 展示的因果方向是？",
            "options": [
                {
                    "key": "A",
                    "label": "甲导致乙",
                    "isCorrect": True,
                    "explanation": "箭头从甲指向乙。",
                },
                {"key": "B", "label": "乙导致甲", "isCorrect": False, "explanation": "方向相反。"},
                {"key": "C", "label": "两者无关", "isCorrect": False, "explanation": "存在关系。"},
            ],
            "noteTakeaway": "因果方向是甲到乙。",
        },
    ],
}

SHORT_ANSWER_PACK = {
    "hint": "先回想图 3 的因果链。",
    "items": [
        RAW_PACK["items"][1],
        {
            "kind": "short_answer",
            "prompt": "用自己的话说明图 3 的因果链为什么不能颠倒。",
            "answer": "因为甲先发生、乙是结果，颠倒顺序就没有原文依据。",
            "noteTakeaway": "因果顺序来自原文的先后关系。",
        },
    ],
}

TIMESTAMP = "2026-01-01T00:00:00+00:00"


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _readable_unit(monkeypatch: pytest.MonkeyPatch) -> None:
    """The unit's excerpt is read through the material owner, which is not what
    these tests verify (a real one needs a parsed document directory on disk).
    The provider-facing projection is stubbed at that one seam; the thread, the
    submission, the verdict and the recommendation are all real.
    """

    def fake_reading(document_id: str, unit_id: str, *, db_path):  # noqa: ANN001
        return {
            "documentId": document_id,
            "learningUnitId": unit_id,
            "contentRevisionId": "rev-1",
            "documentTitle": "实验报告",
            "unitTitle": "图 3",
            "status": "RESOLVED",
            "blocks": [
                {"id": "b1", "text": "图 3 展示甲导致乙的因果链。", "sources": []}
            ],
            "limitations": [],
        }

    monkeypatch.setattr(
        learning_context.document_reading, "read_learning_unit", fake_reading
    )


@pytest.fixture()
def db_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """One isolated database, also used as the process default (no user data)."""

    path = tmp_path / "index" / "zhifan.sqlite3"
    init_database(path)
    monkeypatch.setattr(database, "get_default_database_path", lambda: path)
    _seed_source(path)
    return path


def _seed_source(db_path: Path) -> None:
    with database.get_connection(db_path) as conn:
        conn.execute(
            "INSERT INTO documents (id, title, file_name, file_path, page_count,"
            " status, created_at, updated_at, current_content_revision_id)"
            " VALUES (?,?,?,?,1,'ready',?,?,?)",
            (DOCUMENT_ID, "实验报告", "report.md", "/tmp/report.md", TIMESTAMP, TIMESTAMP, "rev-1"),
        )
        conn.execute(
            "INSERT INTO learning_units (id, document_id, title, summary,"
            " key_points_json, difficulties_json, source_refs_json,"
            " content_revision_id, status, created_at, updated_at)"
            " VALUES (?,?,?,?,'[]','[]','[{\"chunkId\":\"chunk-coach\"}]',?, 'active',?,?)",
            (UNIT_ID, DOCUMENT_ID, "图 3", "摘要", "rev-1", TIMESTAMP, TIMESTAMP),
        )
        conn.execute(
            "INSERT INTO chunks (id, document_id, page_start, page_end, section,"
            " content, token_count, created_at) VALUES (?,?,1,1,'图 3',?,10,?)",
            ("chunk-coach", DOCUMENT_ID, "图 3 展示因果链", TIMESTAMP),
        )
        options = [
            {"key": "A", "text": "甲导致乙"},
            {"key": "B", "text": "乙导致甲"},
        ]
        conn.execute(
            "INSERT INTO questions (id, learning_unit_id, type, interaction_mode,"
            " stem, answer, explanation, options_json, correct_answers_json,"
            " source_refs_json, difficulty, created_at)"
            " VALUES (?,?,?,?,?,?,?,?,?,'[]','L2',?)",
            (
                OTHER_QUESTION_ID,
                UNIT_ID,
                "single_choice",
                "single_choice",
                "另一个单元里换成丙和丁，因果方向是？",
                "甲导致乙",
                "按图 3 的方向迁移。",
                json.dumps(options, ensure_ascii=False),
                json.dumps(["A"]),
                TIMESTAMP,
            ),
        )
        conn.commit()


KEYLESS_PROVIDER = "coach-keyless"
PROVIDER_MODEL = "fixture-model"


def _provide(providers, *, provider_id: str, auth_mode: str) -> None:
    """One persisted provider (the registry is a projection of these rows)."""

    providers.create(
        ProviderDraft(
            id=provider_id,
            name=provider_id,
            kind="api_key",
            protocol="openai-compatible",
            base_url="http://127.0.0.1:9/v1",
            models=(ProviderModel(PROVIDER_MODEL, PROVIDER_MODEL, 512),),
            current_model_id=PROVIDER_MODEL,
            auth_mode=auth_mode,
        )
    )


def _configure(db_path: Path, *, provider: str | None = KEYLESS_PROVIDER):
    """One composition over the isolated database, with a scripted runtime.

    ``provider`` names the persisted provider the composition gets: a local
    keyless one by default (a run can authenticate); ``None`` leaves the agent with
    no provider at all; ``"api_key_no_credential"`` persists a remote provider whose
    credential is missing.
    """

    runtime = FakeRuntime(
        mode="script",
        script=(text(REVIEW_REPLY),),
        outcome=RuntimeOutcome(
            finish_reason=FinishReason.COMPLETED, final_response=REVIEW_REPLY
        ),
    )
    services = build_services(store=build_store(db_path), db_path=db_path)
    services.providers._secret_dir = db_path.parent / "provider-secrets"
    services.runtimes.register(runtime)
    if provider == KEYLESS_PROVIDER:
        _provide(services.providers, provider_id=KEYLESS_PROVIDER, auth_mode="local_no_key")
    elif provider is not None:
        _provide(services.providers, provider_id=provider, auth_mode="api_key")
    wiring.configure(services)
    return services


@pytest.fixture()
def services(db_path: Path):
    configured = _configure(db_path)
    yield configured
    wiring.reset()


@pytest.fixture()
def api() -> TestClient:
    app = FastAPI()
    app.include_router(coach_reviews_api.router, prefix="/api")
    app.include_router(agent_api.router, prefix="/api")
    return TestClient(app)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _thread(db_path: Path, *, key: str = "coach-thread", with_source: bool = True) -> dict:
    created = study_thread_service.create_thread(
        db_path=db_path,
        problem_statement="讲清图 3 的因果链",
        idempotency_key=key,
        source=(
            {"documentId": DOCUMENT_ID, "learningUnitId": UNIT_ID}
            if with_source
            else None
        ),
    )
    return created["bundle"]["thread"]


def _pack_and_submit(
    db_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    thread: dict,
    *,
    selected_key: str = "true",
    hint_used: bool = False,
) -> dict:
    monkeypatch.setattr(
        study_thread_service,
        "_pack_model_generation",
        lambda snapshot, *, focus_hint=None, retry_feedback=None, conversation_id=None: json.loads(
            json.dumps(RAW_PACK)
        ),
    )
    pack = study_thread_service.generate_structured_practice_pack(
        thread["id"], db_path=db_path
    )["pack"]
    item_id = str(pack["items"][0]["itemId"])
    submission = study_thread_service.submit_practice_pack_item(
        thread["id"],
        item_id,
        db_path=db_path,
        idempotency_key=f"submit-{item_id}",
        selected_key=selected_key,
        hint_used=hint_used,
    )
    return {"itemId": item_id, "submission": submission, "pack": pack}


def _thread_run(services, thread: dict, *, conversation_id: str | None = None) -> str:
    """One settled run in the thread's conversation (what a card belongs to)."""

    config = services.profiles.snapshot(KEYLESS_PROVIDER)
    runtime = services.runtimes.get("fake")
    record = services.runs.create_run(
        conversation_id=conversation_id or str(thread["conversationId"]),
        user_input="先讲讲图 3",
        runtime_kind="fake",
        config=config,
    )
    services.runs.start_run(record.id, adapter=runtime)
    return record.id


def _review(api: TestClient, thread: dict, **submission_ref) -> dict:
    return api.post(
        "/api/agent/coach-reviews",
        json={
            "threadId": thread["id"],
            "threadRevision": thread["revision"],
            "submissionRef": submission_ref,
        },
    )


def _count(db_path: Path, sql: str, params: tuple = ()) -> int:
    with database.get_connection(db_path) as conn:
        return int(conn.execute(sql, params).fetchone()[0])


def _messages(api: TestClient, conversation_id: str) -> list[dict]:
    response = api.get(f"/api/conversations/{conversation_id}/messages")
    assert response.status_code == 200, response.text
    return response.json()["messages"]


def _marker(services, run_id: str) -> dict:
    context = services.runs.get_run(run_id).context
    return dict(context["coachReview"])


# ---------------------------------------------------------------------------
# Practice pack item
# ---------------------------------------------------------------------------


def test_practice_item_review_carries_the_saved_facts(
    db_path: Path, services, api: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    thread = _thread(db_path)
    saved = _pack_and_submit(db_path, monkeypatch, thread)
    assert saved["submission"]["result"] == "wrong"

    response = _review(
        api, thread, kind="practice_pack_item", itemId=saved["itemId"]
    )
    assert response.status_code == 202, response.text
    body = response.json()
    assert body["reviewBasis"] == "judged"
    assert body["conversationId"] == thread["conversationId"]

    marker = _marker(services, body["runId"])
    text = marker["submissionText"]
    # Prompt, options, the answer given, the verdict and the hint fact.
    assert "图 3 中两个变量同时变化。" in text
    assert "true. 正确" in text and "false. 错误" in text
    assert "学习者已提交的作答：正确" in text
    assert "未通过（错误）" in text
    assert "作答前是否看过提示：否" in text
    # The next step is a question this thread may bind, not the one just answered.
    assert marker["recommendationKind"] == "practice_question"
    assert marker["practiceQuestionId"] == OTHER_QUESTION_ID
    assert marker["practiceQuestionId"] != saved["submission"]["questionId"]
    assert marker["reviewBasis"] == "judged"

    # The assistant message carries the same recommendation, and the transcript
    # does not repeat the submission dump.
    messages = _messages(api, thread["conversationId"])
    assistant = [m for m in messages if m["role"] == "assistant"]
    assert len(assistant) == 1
    assert assistant[0]["content"].strip() == REVIEW_REPLY
    [recommendation] = assistant[0]["recommendations"]
    assert recommendation["recommendationId"] == marker["recommendationId"]
    assert recommendation["threadId"] == thread["id"]
    assert recommendation["threadRevision"] == thread["revision"]
    assert recommendation["kind"] == "practice_question"
    assert recommendation["status"] == "available"
    assert marker["submissionText"] not in assistant[0]["content"]


def test_hint_after_a_correct_answer_is_still_judged(
    db_path: Path, services, api: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    thread = _thread(db_path)
    saved = _pack_and_submit(db_path, monkeypatch, thread, selected_key="false")
    assert saved["submission"]["result"] == "correct"

    response = _review(
        api, thread, kind="practice_pack_item", itemId=saved["itemId"]
    )
    assert response.status_code == 202, response.text
    marker = _marker(services, response.json()["runId"])
    assert "通过（正确）" in marker["submissionText"]
    assert marker["recommendationKind"] == "practice_question"


def test_short_answer_review_shows_the_saved_text_without_a_verdict(
    db_path: Path, services, api: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A short answer is stored, not judged — the review must say exactly that.

    The regression this pins: the review used to read only ``selectedLabel``/
    ``selectedKey`` (empty for a short answer, so the learner's own words were
    lost) and to render the receipt as ``judged`` with the reference labelled
    ``正确答案``. Nothing compared the text, so quoting either a pass or a fail is
    inventing a verdict, and the next-step copy claimed the answer had passed.

    It also proves the review is read-only: no weakness row, no card and no
    review schedule appears from reviewing, only from the submission the learner
    actually made (and that submission made none for a short answer).
    """

    thread = _thread(db_path)
    monkeypatch.setattr(
        study_thread_service,
        "_pack_model_generation",
        lambda snapshot, *, focus_hint=None, retry_feedback=None, conversation_id=None: json.loads(
            json.dumps(SHORT_ANSWER_PACK)
        ),
    )
    pack = study_thread_service.generate_structured_practice_pack(
        thread["id"], db_path=db_path
    )["pack"]
    short_item = next(item for item in pack["items"] if item["kind"] == "short_answer")
    learner_answer = "因为甲先发生、乙是结果，所以因果顺序不能颠倒。"
    saved = study_thread_service.submit_practice_pack_item(
        thread["id"],
        short_item["itemId"],
        db_path=db_path,
        idempotency_key=f"submit-{short_item['itemId']}",
        text=learner_answer,
    )
    assert saved["judged"] is False
    assert saved["result"] == "unknown"

    evidence_tables = (
        "weakness_items",
        "fsrs_cards",
        "fsrs_review_history",
        "review_schedules",
        "answer_attempts",
    )
    before = {table: _count(db_path, f"SELECT COUNT(*) FROM {table}") for table in evidence_tables}

    response = _review(
        api, thread, kind="practice_pack_item", itemId=short_item["itemId"]
    )
    assert response.status_code == 202, response.text
    body = response.json()
    assert body["reviewBasis"] == "not_judged_by_design"

    marker = _marker(services, body["runId"])
    submission_text = marker["submissionText"]
    assert f"学习者已提交的作答：{learner_answer}" in submission_text
    assert "没有自动判定" in submission_text
    assert "没有比较它" in submission_text
    assert "参考要点：" in submission_text
    assert SHORT_ANSWER_PACK["items"][1]["answer"] in submission_text
    assert "按题型不判定" in submission_text
    assert "通过（正确）" not in submission_text
    assert "未通过（错误）" not in submission_text
    assert "已经通过判定" not in str(marker["reason"])
    assert "开放讨论题或简答题" in str(marker["reason"])

    after = {table: _count(db_path, f"SELECT COUNT(*) FROM {table}") for table in evidence_tables}
    assert after == before
    assert after["weakness_items"] == 0
    assert after["fsrs_cards"] == 0
    assert after["fsrs_review_history"] == 0
    assert after["review_schedules"] == 0


def test_explain_step_when_no_other_question_can_be_bound(
    db_path: Path, services, api: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    thread = _thread(db_path)
    saved = _pack_and_submit(db_path, monkeypatch, thread)
    # Nothing left to bind: the unit's other question and the pack's second item
    # are gone, so only the question just answered remains.
    with database.get_connection(db_path) as conn:
        conn.execute(
            "DELETE FROM questions WHERE learning_unit_id = ? AND id <> ?",
            (UNIT_ID, saved["submission"]["questionId"]),
        )
        conn.commit()

    response = _review(
        api, thread, kind="practice_pack_item", itemId=saved["itemId"]
    )
    assert response.status_code == 202, response.text
    marker = _marker(services, response.json()["runId"])
    assert marker["recommendationKind"] == "explain_step"
    assert marker["practiceQuestionId"] is None
    # The prompt names the original question and the answer given, and nothing else.
    assert "图 3 中两个变量同时变化。" in marker["explainPrompt"]
    assert "正确" in marker["explainPrompt"]


# ---------------------------------------------------------------------------
# OpenUI observation
# ---------------------------------------------------------------------------


def _artifact(
    db_path: Path,
    services,
    thread: dict,
    *,
    bound: bool,
    question_id: str | None = None,
    document: list[dict] | None = None,
) -> dict:
    run_id = _thread_run(services, thread)
    return artifact_service.create_artifact(
        kind="openui",
        title="因果链判断",
        document=document if document is not None else [
            {
                "id": "q1",
                "component": "choice",
                "props": {"prompt": "因果方向", "options": ["甲导致乙", "乙导致甲"]},
            }
        ],
        raw="[]",
        sources=[],
        catalog_version=1,
        schema_version=1,
        run_id=run_id,
        practice_question_id=(
            question_id
            if question_id is not None
            else (None if not bound else _bound_question(db_path))
        ),
        db_path=db_path,
    )


def _open_discussion_question(db_path: Path) -> str:
    """One prompt whose type says nothing compares its answer (#518)."""

    with database.get_connection(db_path) as conn:
        conn.execute(
            "INSERT INTO questions (id, learning_unit_id, type, interaction_mode,"
            " stem, answer, explanation, options_json, correct_answers_json,"
            " source_refs_json, difficulty, created_at)"
            " VALUES (?,?,?,?,?,?,?,?,?,'[]','L2',?)",
            (
                "question-coach-open-discussion",
                UNIT_ID,
                "open_discussion",
                "text",
                "说说图 3 的因果链为什么只能是这个方向。",
                "箭头的方向就是因果方向。",
                "先看箭头，再看两段文字。",
                "[]",
                "[]",
                TIMESTAMP,
            ),
        )
        conn.commit()
    return "question-coach-open-discussion"


def _bound_question(db_path: Path) -> str:
    """One multiple-choice question the card may bind (its option set is frozen)."""

    with database.get_connection(db_path) as conn:
        conn.execute(
            "INSERT INTO questions (id, learning_unit_id, type, interaction_mode,"
            " stem, answer, explanation, options_json, correct_answers_json,"
            " source_refs_json, difficulty, created_at)"
            " VALUES (?,?,?,?,?,?,?,?,?,'[]','L2',?)",
            (
                "question-coach-card",
                UNIT_ID,
                "multiple_choice",
                "multiple_choice",
                "图 3 的因果方向是甲到乙。",
                "甲导致乙",
                "箭头从甲指向乙。",
                json.dumps(
                    [
                        {"key": "A", "text": "甲导致乙"},
                        {"key": "B", "text": "乙导致甲"},
                    ],
                    ensure_ascii=False,
                ),
                json.dumps(["A"]),
                TIMESTAMP,
            ),
        )
        conn.commit()
    return "question-coach-card"


def _single_choice_question(db_path: Path) -> str:
    """One single-choice question the card may bind."""

    with database.get_connection(db_path) as conn:
        conn.execute(
            "INSERT INTO questions (id, learning_unit_id, type, interaction_mode,"
            " stem, answer, explanation, options_json, correct_answers_json,"
            " source_refs_json, difficulty, created_at)"
            " VALUES (?,?,?,?,?,?,?,?,?,'[]','L2',?)",
            (
                "question-coach-single",
                UNIT_ID,
                "single_choice",
                "single_choice",
                "图 3 中甲导致乙是原因。",
                "甲导致乙",
                "箭头从甲指向乙。",
                json.dumps(
                    [
                        {"key": "A", "text": "甲导致乙"},
                        {"key": "B", "text": "乙导致甲"},
                    ],
                    ensure_ascii=False,
                ),
                json.dumps(["A"]),
                TIMESTAMP,
            ),
        )
        conn.commit()
    return "question-coach-single"


def _submit_card(
    db_path: Path,
    artifact: dict,
    *,
    answer: dict | None = None,
    hint_used: bool = False,
) -> dict:
    return artifact_service.submit_artifact_answer(
        artifact_id=artifact["artifactId"],
        expected_revision=artifact["revision"],
        component_id="q1",
        answer=answer or {"kind": "short-answer", "text": "我先看箭头的方向"},
        hint_used=hint_used,
        db_path=db_path,
    )


def test_openui_observation_of_an_open_discussion_question_is_not_judged_by_design(
    db_path: Path, services, api: TestClient
) -> None:
    """A declared "nothing compares this" is not a verdict that is still owed.

    The review basis says so in the response and in the marker, and the review adds
    no Attempt and no practice-scope schedule to the ones the submission made (it
    made none).
    """

    thread = _thread(db_path)
    artifact = _artifact(
        db_path,
        services,
        thread,
        bound=True,
        question_id=_open_discussion_question(db_path),
        document=[{"id": "q1", "component": "shortAnswer", "props": {"prompt": "因果方向"}}],
    )
    submitted = _submit_card(
        db_path, artifact, answer={"kind": "short-answer", "text": "因为箭头指向乙。"}
    )
    assert submitted["feedback"]["reviewPolicy"] == "not_counted"
    assert _count(db_path, "SELECT COUNT(*) FROM answer_attempts") == 0
    assert _count(db_path, "SELECT COUNT(*) FROM review_schedules") == 0

    response = _review(
        api,
        thread,
        kind="openui_observation",
        observationId=submitted["observation"]["id"],
        artifactId=artifact["artifactId"],
    )
    assert response.status_code == 202, response.text
    assert response.json()["reviewBasis"] == "not_judged_by_design"
    marker = _marker(services, response.json()["runId"])
    assert marker["reviewBasis"] == "not_judged_by_design"
    assert "开放讨论题" in marker["submissionText"]
    assert "按题型不判定" in marker["submissionText"]
    # Reading the answer and starting the review writes no verdict and schedules
    # nothing in the practice scope.
    assert _count(db_path, "SELECT COUNT(*) FROM answer_attempts") == 0
    assert _count(db_path, "SELECT COUNT(*) FROM review_schedules") == 0


def test_openui_observation_without_a_verdict_is_pending_judgement(
    db_path: Path, services, api: TestClient
) -> None:
    thread = _thread(db_path)
    artifact = _artifact(
        db_path,
        services,
        thread,
        bound=False,
        document=[{"id": "q1", "component": "shortAnswer", "props": {"prompt": "因果方向"}}],
    )
    submitted = _submit_card(db_path, artifact, hint_used=True)
    observation_id = submitted["observation"]["id"]

    response = _review(
        api,
        thread,
        kind="openui_observation",
        observationId=observation_id,
        artifactId=artifact["artifactId"],
    )
    assert response.status_code == 202, response.text
    assert response.json()["reviewBasis"] == "pending_judgement"
    marker = _marker(services, response.json()["runId"])
    assert marker["reviewBasis"] == "pending_judgement"
    # The card's own component prompt travels with the review: without it the model
    # would read an answer with no question.
    assert "因果方向" in marker["submissionText"]
    assert "我先看箭头的方向" in marker["submissionText"]
    assert "没有随作答保存的正式判定" in marker["submissionText"]
    assert "作答前是否看过提示：是" in marker["submissionText"]
    # No verdict exists, so the next step cannot be "another judged question" with
    # a claim about what the learner got wrong.
    assert marker["recommendationKind"] in ("practice_question", "explain_step")
    if marker["recommendationKind"] == "explain_step":
        assert "最不确定" in marker["explainPrompt"]


@pytest.mark.parametrize("shape", ["simple", "long", "two_questions", "hint", "bound"])
def test_openui_review_reads_only_unambiguous_unbound_card_material(
    db_path: Path, services, api: TestClient, shape: str
) -> None:
    thread = _thread(db_path)
    sql = (
        "users: 1, 2, 3; orders: (1, paid), (2, void)\n"
        "SELECT u.id, o.status FROM users u LEFT JOIN orders o -- filter here\n"
        "ON u.id=o.uid AND o.status='paid'"
    )
    options = ["2 行 (1,paid),(2,NULL)", "3 行 (1,paid),(2,NULL),(3,NULL)"]
    material = sql if shape != "long" else sql + "x" * 1000
    block = {"id": "data", "component": "markdown", "props": {"text": material}}
    choice = {"id": "q1", "component": "choice", "props": {"prompt": "选一个", "options": options}}
    blocks = [block, choice]
    if shape == "two_questions":
        blocks.append({"id": "q2", "component": "shortAnswer", "props": {"prompt": "为什么？"}})
    if shape == "hint":
        blocks[0] = {"id": "data", "component": "hint", "props": {"summary": "提示", "body": sql}}
    bound = shape == "bound"
    card = _artifact(db_path, services, thread, bound=bound, document=blocks)
    submitted = _submit_card(db_path, card, answer=(
        {"kind": "choice", "selectedOptionKeys": ["B"]} if bound
        else {"kind": "choice", "optionIndex": 0}
    ))
    # A FakeRuntime serves one run; the setup turn created the card.
    review_runtime = FakeRuntime(mode="script", script=(text(REVIEW_REPLY),))
    services.runtimes.register(review_runtime)
    response = _review(
        api, thread, kind="openui_observation",
        observationId=submitted["observation"]["id"], artifactId=card["artifactId"],
    )
    assert response.status_code == 202, response.text
    [request] = review_runtime.start_requests
    facts = request.context["coachReview"]["submissionText"]
    assert ("LEFT JOIN" in facts) == (shape == "simple")
    if shape == "simple":
        assert "卡片显示材料" in facts and "题面：选一个" in facts
        assert sql.splitlines()[0] in facts and "filter here\n> ON" in facts
    if shape == "long":
        assert "超出长度上限" in facts
    if bound:
        assert "图 3 的因果方向是甲到乙" in facts and "未通过（错误）" in facts
    else:
        assert response.json()["reviewBasis"] == "pending_judgement"
        assert "1. " + options[0] in facts and "学习者已提交的作答：选项 #1" in facts
        assert "作答前是否看过提示：否" in facts
        assert _count(db_path, "SELECT COUNT(*) FROM answer_attempts") == 0
        assert _count(db_path, "SELECT COUNT(*) FROM fsrs_cards") == 0


def test_openui_observation_with_a_committed_verdict_is_judged(
    db_path: Path, services, api: TestClient
) -> None:
    thread = _thread(db_path)
    artifact = _artifact(db_path, services, thread, bound=True)
    submitted = _submit_card(
        db_path,
        artifact,
        answer={"kind": "choice", "selectedOptionKeys": ["B"]},
    )
    assert submitted["feedback"]["judgement"]["source"] == "app_judged"
    assert submitted["feedback"]["judgement"]["result"] == "wrong"

    response = _review(
        api,
        thread,
        kind="openui_observation",
        observationId=submitted["observation"]["id"],
        artifactId=artifact["artifactId"],
    )
    assert response.status_code == 202, response.text
    assert response.json()["reviewBasis"] == "judged"
    marker = _marker(services, response.json()["runId"])
    assert marker["reviewBasis"] == "judged"
    # The review quotes the committed verdict, and the card's question is excluded
    # from the next step (it is the one just answered).
    assert "未通过（错误）" in marker["submissionText"]
    assert marker["practiceQuestionId"] != "question-coach-card"


def test_historical_single_choice_verdict_text_is_mismatch_and_storage_is_untouched(
    db_path: Path, services, api: TestClient
) -> None:
    """A frozen old Attempt still says "漏选"; the coach projection must not repeat it."""

    thread = _thread(db_path, key="coach-historical-choice")
    artifact = _artifact(
        db_path, services, thread, bound=True, question_id=_single_choice_question(db_path)
    )
    submitted = _submit_card(
        db_path, artifact, answer={"kind": "choice", "selectedOptionKeys": ["B"]}
    )
    assert submitted["feedback"]["judgement"]["result"] == "wrong"
    with database.get_connection(db_path) as conn:
        conn.execute(
            "UPDATE answer_attempts SET missing_points_json = ?, error_reason = ?"
            " WHERE question_id = ?",
            (
                json.dumps(["漏选了正确选项，并选了不属于正确选项的内容。"], ensure_ascii=False),
                "所选选项与本题的正确选项集合不一致。",
                "question-coach-single",
            ),
        )
        conn.commit()
        before = [
            dict(row)
            for row in conn.execute(
                "SELECT * FROM answer_attempts WHERE question_id = ? ORDER BY rowid",
                ("question-coach-single",),
            ).fetchall()
        ]
    assert "漏选" in str(before[0]["missing_points_json"])

    response = _review(
        api,
        thread,
        kind="openui_observation",
        observationId=submitted["observation"]["id"],
        artifactId=artifact["artifactId"],
    )
    assert response.status_code == 202, response.text
    marker = _marker(services, response.json()["runId"])
    text = marker["submissionText"]
    assert "选项不匹配" in text
    assert "漏选" not in text
    assert "学习者已提交的作答：" in text
    assert "系统判定：未通过（错误）" in text
    assert "教学归因边界：" in text

    with database.get_connection(db_path) as conn:
        after = [
            dict(row)
            for row in conn.execute(
                "SELECT * FROM answer_attempts WHERE question_id = ? ORDER BY rowid",
                ("question-coach-single",),
            ).fetchall()
        ]
    assert after == before


def test_practice_item_review_separates_raw_answer_verdict_and_attribution(
    db_path: Path, services, api: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    thread = _thread(db_path, key="coach-pack-boundary")
    saved = _pack_and_submit(db_path, monkeypatch, thread)

    response = _review(
        api, thread, kind="practice_pack_item", itemId=saved["itemId"]
    )
    assert response.status_code == 202, response.text
    marker = _marker(services, response.json()["runId"])
    text = marker["submissionText"]
    assert "学习者已提交的作答：正确" in text
    assert "系统判定：未通过（错误）" in text
    assert "教学归因边界：" in text
    assert "漏选" not in text


def test_openui_observation_from_another_thread_is_refused(
    db_path: Path, services, api: TestClient
) -> None:
    thread = _thread(db_path, key="coach-thread-a")
    other = _thread(db_path, key="coach-thread-b")
    artifact = _artifact(
        db_path,
        services,
        thread,
        bound=False,
        document=[{"id": "q1", "component": "shortAnswer", "props": {"prompt": "因果方向"}}],
    )
    submitted = _submit_card(db_path, artifact)

    response = _review(
        api,
        other,
        kind="openui_observation",
        observationId=submitted["observation"]["id"],
        artifactId=artifact["artifactId"],
    )
    assert response.status_code == 404, response.text
    detail = response.json()["detail"]
    assert detail["code"] == "RESOURCE_NOT_FOUND"
    assert detail["reason"] == "submission_not_in_thread"


# ---------------------------------------------------------------------------
# Refusals leave the saved answer alone
# ---------------------------------------------------------------------------


def _no_agent_writes(db_path: Path, *, before_runs: int, before_messages: int) -> None:
    assert _count(db_path, "SELECT COUNT(*) FROM agent_runs;") == before_runs
    assert _count(db_path, "SELECT COUNT(*) FROM messages;") == before_messages


def test_stale_thread_revision_writes_nothing(
    db_path: Path, services, api: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    thread = _thread(db_path)
    saved = _pack_and_submit(db_path, monkeypatch, thread)
    before_runs = _count(db_path, "SELECT COUNT(*) FROM agent_runs;")
    before_messages = _count(db_path, "SELECT COUNT(*) FROM messages;")
    study_thread_service.update_thread(
        thread["id"],
        db_path=db_path,
        idempotency_key="move-the-thread",
        expected_thread_revision=thread["revision"],
        title="改过的标题",
    )

    response = _review(
        api, thread, kind="practice_pack_item", itemId=saved["itemId"]
    )
    assert response.status_code == 409, response.text
    detail = response.json()["detail"]
    assert detail["code"] == "REVISION_CONFLICT"
    assert detail["reason"] == "thread_revision_stale"
    _no_agent_writes(db_path, before_runs=before_runs, before_messages=before_messages)

    # The saved answer is still readable, unchanged.
    resumed = study_thread_service.get_practice_pack(thread["id"], db_path=db_path)
    submission = resumed["submissions"][saved["itemId"]]
    assert submission["result"] == "wrong"
    assert submission["selectedKey"] == "true"


def test_submission_from_another_thread_writes_nothing(
    db_path: Path, services, api: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner = _thread(db_path, key="coach-owner")
    stranger = _thread(db_path, key="coach-stranger")
    saved = _pack_and_submit(db_path, monkeypatch, owner)
    before_runs = _count(db_path, "SELECT COUNT(*) FROM agent_runs;")
    before_messages = _count(db_path, "SELECT COUNT(*) FROM messages;")

    response = _review(
        api, stranger, kind="practice_pack_item", itemId=saved["itemId"]
    )
    assert response.status_code == 404, response.text
    assert response.json()["detail"]["reason"] == "submission_not_in_thread"
    _no_agent_writes(db_path, before_runs=before_runs, before_messages=before_messages)


def test_unknown_submission_ref_shape_is_a_422(db_path: Path, services, api: TestClient) -> None:
    thread = _thread(db_path)
    response = _review(api, thread, kind="openui_observation", observationId="obs-x")
    assert response.status_code == 422, response.text
    assert response.json()["detail"]["code"] == "INVALID_STUDY_THREAD_INPUT"


def test_busy_conversation_keeps_the_saved_answer(
    db_path: Path, api: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    thread = _thread(db_path)
    saved = _pack_and_submit(db_path, monkeypatch, thread)
    hanging = FakeRuntime(mode="hang")
    services = build_services(
        store=build_store(db_path), db_path=db_path
    )
    services.providers._secret_dir = db_path.parent / "provider-secrets"
    services.runtimes.register(hanging)
    _provide(services.providers, provider_id=KEYLESS_PROVIDER, auth_mode="local_no_key")
    wiring.configure(services)
    blocked = services.runs.create_run(
        conversation_id=str(thread["conversationId"]),
        user_input="上一问还没结束",
        runtime_kind="fake",
        config=services.profiles.snapshot(KEYLESS_PROVIDER),
    )
    services.runs.start_run(blocked.id, adapter=hanging)
    before_messages = _count(db_path, "SELECT COUNT(*) FROM messages;")

    response = _review(
        api, thread, kind="practice_pack_item", itemId=saved["itemId"]
    )
    assert response.status_code == 409, response.text
    detail = response.json()["detail"]
    assert detail["code"] == "CONVERSATION_BUSY"
    assert detail["runId"] == blocked.id
    assert _count(db_path, "SELECT COUNT(*) FROM messages;") == before_messages

    services.runs.cancel(blocked.id)
    resumed = study_thread_service.get_practice_pack(thread["id"], db_path=db_path)
    assert resumed["submissions"][saved["itemId"]]["result"] == "wrong"


def test_no_provider_configured_keeps_the_saved_answer(
    db_path: Path, api: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    thread = _thread(db_path)
    saved = _pack_and_submit(db_path, monkeypatch, thread)
    services = _configure(db_path, provider=None)
    before_runs = _count(db_path, "SELECT COUNT(*) FROM agent_runs;")

    response = _review(
        api, thread, kind="practice_pack_item", itemId=saved["itemId"]
    )
    assert response.status_code == 503, response.text
    detail = response.json()["detail"]
    assert detail["code"] == "MODEL_NOT_CONFIGURED"
    assert detail["reason"] == "no_profile"
    assert _count(db_path, "SELECT COUNT(*) FROM agent_runs;") == before_runs
    resumed = study_thread_service.get_practice_pack(thread["id"], db_path=db_path)
    assert resumed["submissions"][saved["itemId"]]["result"] == "wrong"


# ---------------------------------------------------------------------------
# Recommendation only after a completed run
# ---------------------------------------------------------------------------


def test_a_failed_review_leaves_no_recommendation(
    db_path: Path, api: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    thread = _thread(db_path)
    saved = _pack_and_submit(db_path, monkeypatch, thread)
    failing = FakeRuntime(
        mode="script",
        script=(text("这次没能给出点评。"),),
        outcome=RuntimeOutcome(
            finish_reason=FinishReason.ERROR,
            final_response="这次没能给出点评。",
            error_code="PROVIDER_UNAVAILABLE",
            error_message="provider said no",
        ),
    )
    services = build_services(store=build_store(db_path), db_path=db_path)
    services.providers._secret_dir = db_path.parent / "provider-secrets"
    services.runtimes.register(failing)
    _provide(services.providers, provider_id=KEYLESS_PROVIDER, auth_mode="local_no_key")
    wiring.configure(services)

    response = _review(
        api, thread, kind="practice_pack_item", itemId=saved["itemId"]
    )
    assert response.status_code == 202, response.text
    messages = _messages(api, thread["conversationId"])
    assistant = [m for m in messages if m["role"] == "assistant"]
    assert len(assistant) == 1
    assert "recommendations" not in assistant[0]
    # The learner's own saved answer is untouched by the failed review.
    resumed = study_thread_service.get_practice_pack(thread["id"], db_path=db_path)
    assert resumed["submissions"][saved["itemId"]]["result"] == "wrong"



def test_a_provider_without_a_usable_credential_writes_nothing(
    db_path: Path, api: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Selected-but-unusable is "no usable model", refused before any write.

    ``profiles.snapshot`` only validates shape; the DSH credential is delivered
    after the run and its message exist. A review command must not get that far, so
    it asks for the readiness judgement first. An ordinary run keeps its historical
    behaviour — this endpoint is the one that needs the earlier gate.
    """

    thread = _thread(db_path, key="coach-unready-provider")
    saved = _pack_and_submit(db_path, monkeypatch, thread)
    _configure(db_path, provider="coach-remote")
    before_runs = _count(db_path, "SELECT COUNT(*) FROM agent_runs;")
    before_messages = _count(db_path, "SELECT COUNT(*) FROM messages;")

    response = _review(
        api, thread, kind="practice_pack_item", itemId=saved["itemId"]
    )
    assert response.status_code == 503, response.text
    detail = response.json()["detail"]
    assert detail["code"] == "MODEL_NOT_CONFIGURED"
    assert detail["reason"] == "no_credential"
    assert detail["providerId"] == "coach-remote"
    _no_agent_writes(db_path, before_runs=before_runs, before_messages=before_messages)
    resumed = study_thread_service.get_practice_pack(thread["id"], db_path=db_path)
    assert resumed["submissions"][saved["itemId"]]["result"] == "wrong"

    # The ordinary run entry is unchanged: it still accepts the same provider.
    ordinary = api.post("/api/agent/runs", json={"input": "先讲讲图 3"})
    assert ordinary.status_code == 202, ordinary.text


def test_a_card_whose_observed_revision_is_gone_is_refused(
    db_path: Path, services, api: TestClient
) -> None:
    thread = _thread(db_path, key="coach-gone-revision")
    run_id = _thread_run(services, thread)
    artifact_id = "art_" + "a" * 32
    # Recreate the persisted state of a legacy card whose first revision is missing.
    with database.connection(db_path) as conn:
        insert_artifact(
            conn, artifact_id=artifact_id, kind="openui", title="因果链判断", renderer_kind="openui",
            schema_version=1, catalog_version=1, raw="[]", document_json="[]", sources_json="[]",
            ephemeral=False, revision=2, run_id=run_id, created_at=TIMESTAMP, updated_at=TIMESTAMP,
        )
    resource = {"kind": "openui", "id": artifact_id, "revision": "1"}
    activity = activity_service.start_activity(activity_kind="teaching", resources=[resource], db_path=db_path)
    saved = activity_service.record_observation(
        activity_id=activity["id"], resource=resource, source_type="app_observed",
        method="openui_submission", dedupe_key=f"openui:{artifact_id}:1:q1", observed_revision="1",
        body="我先看箭头的方向", details={"componentId": "q1"}, db_path=db_path,
    )
    assert artifact_service.get_artifact(artifact_id, db_path=db_path)["revision"] == 2
    with pytest.raises(artifact_service.ArtifactError, match="版本 1 不存在"):
        artifact_service.get_artifact(artifact_id, revision=1, db_path=db_path)

    response = _review(
        api,
        thread,
        kind="openui_observation",
        observationId=saved.observation["id"],
        artifactId=artifact_id,
    )
    assert response.status_code == 404, response.text
    assert response.json()["detail"]["reason"] == "submission_not_in_thread"


def test_plan_review_refuses_a_missing_thread(db_path: Path) -> None:
    with pytest.raises(StudyThreadError) as raised:
        study_thread_service.get_thread_bundle("no-such-thread", db_path=db_path)
    assert raised.value.code == "RESOURCE_NOT_FOUND"


def test_ordinary_run_can_reference_one_exact_openui_answer(db_path: Path, services, api: TestClient) -> None:
    from app.services.agent.prompt import build_prompt

    thread = _thread(db_path, with_source=False)
    query = {"studyThreadId": thread["id"]}
    doc = [
        {"id": "text", "component": "markdown", "props": {"text": "SQL-731: SELECT u.id FROM users u"}},
        {"id": "q1", "component": "choice", "props": {"prompt": "挑一项", "options": ["四行", "三行"]}},
    ]
    card = _artifact(db_path, services, thread, bound=False, document=doc)
    observed = _submit_card(db_path, card, answer={"kind": "choice", "optionIndex": 0})["observation"]["id"]
    ids = {"submissionArtifactId": card["artifactId"], "submissionObservationId": observed}
    services.runtimes.register(FakeRuntime(mode="script", script=(text("出卡"),)))
    other = _artifact(db_path, services, thread, bound=False, document=doc)
    other_observed = _submit_card(db_path, other, answer={"kind": "choice", "optionIndex": 0})["observation"]["id"]
    other_ids = {"submissionArtifactId": other["artifactId"], "submissionObservationId": other_observed}
    preview = api.get("/api/agent/learning-context", params={**query, **ids})
    assert preview.status_code == 200, preview.text
    view = preview.json()
    selected = view["thread"]["referencedSubmission"]
    assert selected["observationId"] == observed and selected["artifactId"] == card["artifactId"]
    assert selected["componentId"] == "q1" and selected["observedRevision"] == card["revision"]
    assert "SQL-731" in selected["text"] and "选项 #1" in selected["text"]
    assert view["thread"].get("submission") is None
    plain = api.get("/api/agent/learning-context", params=query).json()
    assert "referencedSubmission" not in plain["thread"] and "submissionFingerprint" not in plain["stamp"]
    runtime = FakeRuntime(mode="script", script=(text("收到"),))
    services.runtimes.register(runtime)
    wrong_thread = _thread(db_path, key="other-reference", with_source=False)
    foreign = api.get("/api/agent/learning-context", params={**ids, "studyThreadId": wrong_thread["id"]})
    missing = api.get("/api/agent/learning-context", params={**query, **ids, "submissionObservationId": "missing"})
    assert foreign.status_code == missing.status_code == 404
    assert foreign.json()["detail"] == missing.json()["detail"]
    assert api.get("/api/agent/learning-context", params=ids).status_code == 422
    assert api.get("/api/agent/learning-context", params={**query, "submissionArtifactId": card["artifactId"]}).status_code == 422
    mismatched = api.post("/api/agent/runs", json={"input": "比较一下", "context": {
        **query, **view["stamp"], **ids, "submissionArtifactId": other["artifactId"],
    }})
    assert mismatched.status_code == 404
    count = _count(db_path, "SELECT COUNT(*) FROM agent_runs")
    study_thread_service.update_thread(thread["id"], db_path=db_path, expected_thread_revision=thread["revision"],
                                       idempotency_key="advance-ref", next_action="自己再算")
    for stamp in (plain["stamp"], {**view["stamp"], "submissionFingerprint": "not-that-answer"}):
        refused = api.post("/api/agent/runs", json={"input": "比较一下", "context": {**query, **ids, **stamp}})
        assert refused.status_code == 409, refused.text
    swapped = api.post("/api/agent/runs", json={"input": "比较一下", "context": {**query, **other_ids, **view["stamp"]}})
    assert swapped.status_code == 409 and "submissionFingerprint" in swapped.json()["detail"]["staleFields"]
    assert _count(db_path, "SELECT COUNT(*) FROM agent_runs") == count
    assert not runtime.start_requests
    body = {"input": "我的 SQL 为什么少一行？", "teachingMode": "direct_answer", "context": {**query, **ids, **view["stamp"]}}
    result = api.post("/api/agent/runs", json=body)
    assert result.status_code == 202, result.text
    [request] = runtime.start_requests
    assert request.user_input == body["input"] and "coachReview" not in request.context
    assert request.context["teaching"]["mode"] == "direct_answer"
    assert selected["text"] in build_prompt(request)
    assert _count(db_path, "SELECT COUNT(*) FROM answer_attempts") == 0
    assert _count(db_path, "SELECT COUNT(*) FROM fsrs_cards") == 0


@pytest.mark.parametrize(("revision", "component"), [(None, "q1"), ("1", "missing"), ("2", "q1")])
def test_ordinary_reference_never_substitutes_latest_or_different_control(
    db_path: Path, services, api: TestClient, revision: str | None, component: str
) -> None:
    thread = _thread(db_path, with_source=False)
    card = _artifact(db_path, services, thread, bound=False)
    resource = {"kind": "openui", "id": card["artifactId"]}
    activity = activity_service.start_activity(activity_kind="teaching", resources=[resource], db_path=db_path)
    saved = activity_service.record_observation(
        activity_id=activity["id"], resource=resource, source_type="app_observed",
        method="openui_submission", dedupe_key="legacy-test", observed_revision=revision,
        body="测试回答", details={"componentId": component}, db_path=db_path,
    )
    result = api.get("/api/agent/learning-context", params={
        "studyThreadId": thread["id"], "submissionArtifactId": card["artifactId"],
        "submissionObservationId": saved.observation["id"],
    })
    assert result.status_code == 404 and "测试回答" not in result.text


def test_ordinary_reference_requires_linked_openui_receipt(
    db_path: Path, services, api: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The follow-up can fail after the observation commits; don't claim a linked response."""
    from app.services import artifact_followup_service

    thread = _thread(db_path, with_source=False)
    card = _artifact(
        db_path,
        services,
        thread,
        bound=False,
        document=[{"id": "q1", "component": "shortAnswer", "props": {"prompt": "因果方向"}}],
    )
    monkeypatch.setattr(artifact_followup_service, "record_practice_followup", lambda **_: {})
    observed = _submit_card(db_path, card)["observation"]["id"]
    assert _count(db_path, "SELECT COUNT(*) FROM review_session_responses") == 0
    with pytest.raises(learning_context.ContextNotFound):
        learning_context.resolve_learning_context(
            db_path=db_path, study_thread_id=thread["id"],
            submission_observation_id=observed, submission_artifact_id=card["artifactId"],
        )
