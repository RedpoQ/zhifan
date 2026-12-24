"""#1231: the first answerable question of a pack, before the pack is published.

The seam under test is the preview contract at the boundaries a learner's pane
actually reads: the one item a half-written reply may already offer, the sink the
streamed reply is handed to, and the session route that answers with the block.
The transport itself (SSE framing, a provider that answers with one JSON body) is
covered by ``tests/test_llm_client.py``; nothing here depends on how a reply
arrives, only on what may be shown from it.

Covered acceptance criteria:

* the preview shows the first question and its options, and never the answer key,
  an option rationale, the takeaway, the hint or an internal diagnostic;
* reading a preview creates no Attempt, weakness or FSRS card - it is not an
  answerable item, so there is nothing to submit;
* a full-pack validation failure, a cancel and a restart withdraw the preview;
* a retry never glues the refused reply's question to the retry's;
* the preview lives in the process for as long as the attempt runs and is
  bounded, so a reader that never finishes cannot grow it without limit.
"""

from __future__ import annotations

import json
import time
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.study_threads import router
from app.services import (
    live_reply,
    model_access,
    practice_pack_session_service as sessions,
    study_thread_coaching,
    study_thread_service,
)
from app.services.llm_client import DeepSeekClient
from app.services.practice_pack_preview import (
    MAX_PREVIEW_CHARS,
    PracticePackPreview,
)
from app.storage import database, init_database

THREAD_KEY = "thread-preview-1231"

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
                    "explanation": "图中两者确实不是同时变化。",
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
                {
                    "key": "B",
                    "label": "乙导致甲",
                    "isCorrect": False,
                    "explanation": "箭头方向相反。",
                },
            ],
            "noteTakeaway": "因果方向是甲到乙。",
        },
    ],
}

#: One valid item, and a pack the composition owner refuses: a pack needs two.
SINGLE_ITEM_PACK = {"hint": "", "items": [RAW_PACK["items"][0]]}

SHORT_ANSWER_PACK = {
    "hint": "",
    "items": [
        {
            "kind": "short_answer",
            "prompt": "用自己的话说明图 3 的因果链。",
            "answer": "甲先变化，乙随后变化。",
            "noteTakeaway": "先甲后乙。",
        },
        {
            "kind": "single_choice",
            "prompt": "图 3 展示的因果方向是？",
            "options": [
                {"key": "A", "label": "甲导致乙", "isCorrect": True,
                 "explanation": "箭头从甲指向乙。"},
                {"key": "B", "label": "乙导致甲", "isCorrect": False,
                 "explanation": "箭头方向相反。"},
            ],
        },
    ],
}

SECRET_TEXTS = (
    "两个变量是先后关系。",  # noteTakeaway of item 1
    "图中两者确实不是同时变化。",  # option explanation
    "先回想图 3 的因果链。",  # hint
    "箭头从甲指向乙。",
)


def _documents_only(db_path: Path) -> None:
    init_database(db_path)
    with database.connection(db_path) as conn:
        conn.execute(
            "INSERT INTO documents (id, title, file_name, file_path, page_count,"
            " status, created_at, updated_at, current_content_revision_id)"
            " VALUES ('doc-1','实验报告','report.md','/tmp/report.md',1,'ready',"
            "'t','t','rev-1')"
        )
        conn.execute(
            "INSERT INTO learning_units (id, document_id, title, summary,"
            " key_points_json, difficulties_json, source_refs_json,"
            " content_revision_id, status, created_at, updated_at)"
            " VALUES ('unit-1','doc-1','图 3','摘要','[]','[]',"
            '\'[{"chunkId":"chunk-1"}]\',\'rev-1\',\'active\',\'t\',\'t\')'
        )
        conn.execute(
            "INSERT INTO chunks (id, document_id, page_start, page_end, section,"
            " content, token_count, created_at)"
            " VALUES ('chunk-1','doc-1',1,1,'图 3','图 3 展示因果链',10,'t')"
        )


def _thread(db_path: Path) -> dict:
    created = study_thread_service.create_thread(
        db_path=db_path,
        problem_statement="讲清图 3 的因果链",
        idempotency_key=THREAD_KEY,
        source={
            "documentId": "doc-1",
            "learningUnitId": "unit-1",
            "chunkId": "chunk-1",
        },
    )
    return created["bundle"]["thread"]


def _counts(db_path: Path) -> dict[str, int]:
    tables = (
        "questions",
        "answer_attempts",
        "weakness_items",
        "fsrs_cards",
        "fsrs_review_history",
    )
    with database.readonly_connection(db_path) as conn:
        return {
            table: conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            for table in tables
        }


class StreamingPackModel:
    """A model client that hands its reply over in fragments, as a stream would.

    The sink comes from :func:`app.services.live_reply.running`, exactly the way
    ``model_access.client_for_attempt`` finds it, so a test that receives a sink
    proves the attempt bound one on the thread that made the call.
    """

    def __init__(
        self,
        replies: list[object],
        *,
        delay: float = 0.004,
        chunk: int = 12,
    ) -> None:
        self.replies = list(replies)
        self.delay = delay
        self.chunk = chunk
        self.calls: list[str] = []
        self.sinks: list[object] = []

    def answer_with_context(
        self, *, question: str, context: str, budget: object, system: str | None = None
    ) -> str:
        del question, context, system
        self.calls.append(str(getattr(budget, "action", "")))
        live = live_reply.running()
        self.sinks.append(live)
        reply = self.replies.pop(0) if self.replies else self.replies[-1]
        if isinstance(reply, BaseException):
            raise reply
        text = reply if isinstance(reply, str) else json.dumps(reply, ensure_ascii=False)
        if live is not None:
            live.reset()
            for index in range(0, len(text), self.chunk):
                live(text[index : index + self.chunk])
                time.sleep(self.delay)
        return text


def _stub_model(monkeypatch: pytest.MonkeyPatch, model: StreamingPackModel) -> None:
    """Replace the one seam the pack attempt asks for its client."""

    monkeypatch.setattr(
        study_thread_coaching,
        "client_for_attempt",
        lambda **_kwargs: (model, "fake"),
    )


def _wait_preview(
    thread_id: str, db_path: Path, *, timeout: float = 20.0
) -> dict | None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        latest = sessions.read_latest(thread_id, db_path=db_path)
        if latest is None:
            return None
        state = latest["state"]
        block = sessions.read_preview(
            str(latest["sessionId"]), db_path=db_path
        )["preview"]
        if block is not None:
            return block
        if state != "running":
            return None
        time.sleep(0.005)
    raise AssertionError("no preview appeared before the deadline")


def _wait_settled(thread_id: str, db_path: Path, *, timeout: float = 30.0) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        latest = sessions.read_latest(thread_id, db_path=db_path)
        if latest is not None and latest["state"] != "running":
            return latest
        time.sleep(0.01)
    raise AssertionError("session did not settle before the deadline")


def _drain(*, timeout: float = 30.0) -> None:
    deadline = time.monotonic() + timeout
    while sessions.in_flight_count() and time.monotonic() < deadline:
        time.sleep(0.01)


@pytest.fixture(autouse=True)
def _clean_state() -> None:
    _drain()
    live_reply.registry.clear()
    yield
    _drain()
    live_reply.registry.clear()


@pytest.fixture()
def db_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "index" / "zhifan.sqlite3"
    monkeypatch.setattr(database, "get_default_database_path", lambda: path)
    _documents_only(path)
    return path


class TestThePreviewRule:
    """What a half-written pack reply may already offer a learner."""

    def test_the_first_question_and_its_option_labels_are_presentable(self) -> None:
        buffer = PracticePackPreview()

        buffer.feed(json.dumps(RAW_PACK, ensure_ascii=False))

        assert buffer.wire() == {
            "kind": "true_false",
            "prompt": "图 3 中两个变量同时变化。",
            "options": [
                {"key": "true", "label": "正确"},
                {"key": "false", "label": "错误"},
            ],
        }

    def test_the_answer_key_rationale_takeaway_and_hint_never_appear(self) -> None:
        buffer = PracticePackPreview()

        buffer.feed(json.dumps(RAW_PACK, ensure_ascii=False))

        rendered = json.dumps(buffer.wire(), ensure_ascii=False)
        for secret in SECRET_TEXTS:
            assert secret not in rendered
        for field in (
            "isCorrect",
            "explanation",
            "noteTakeaway",
            "hint",
            "answer",
            "correctAnswers",
            "correctExplanation",
            "sourceRefs",
            "itemId",
            "questionId",
        ):
            assert field not in rendered

    def test_an_undeclared_item_field_never_reaches_the_preview(self) -> None:
        reply = {
            "hint": "",
            "items": [
                {
                    **RAW_PACK["items"][0],
                    "validation": {"rule": "internal"},
                    "debugTrace": "内部诊断",
                },
                RAW_PACK["items"][1],
            ],
        }
        buffer = PracticePackPreview()

        buffer.feed(json.dumps(reply, ensure_ascii=False))

        rendered = json.dumps(buffer.wire(), ensure_ascii=False)
        assert "internal" not in rendered
        assert "内部诊断" not in rendered

    def test_a_short_answer_preview_carries_no_reference_answer(self) -> None:
        buffer = PracticePackPreview()

        buffer.feed(json.dumps(SHORT_ANSWER_PACK, ensure_ascii=False))

        assert buffer.wire() == {
            "kind": "short_answer",
            "prompt": "用自己的话说明图 3 的因果链。",
            "options": [],
        }

    def test_an_unfinished_question_is_not_previewed(self) -> None:
        text = json.dumps(RAW_PACK, ensure_ascii=False)
        cut = text.index("图中两者确实不是同时变化") + 4
        buffer = PracticePackPreview()

        buffer.feed(text[:cut])

        assert buffer.wire() is None

    def test_the_first_question_is_readable_before_the_pack_ends(self) -> None:
        first_item = json.dumps(RAW_PACK["items"][0], ensure_ascii=False)
        prefix = (
            '{"hint": "", "items": ['
            + first_item
            + ', {"kind": "single_choice", "prompt": "第二题还没写完'
        )
        buffer = PracticePackPreview()

        buffer.feed(prefix)

        block = buffer.wire()
        assert block is not None
        assert block["prompt"] == "图 3 中两个变量同时变化。"

    def test_the_first_question_never_changes_once_it_is_readable(self) -> None:
        text = json.dumps(RAW_PACK, ensure_ascii=False)
        buffer = PracticePackPreview()
        for index in range(0, len(text), 9):
            buffer.feed(text[index : index + 9])
            block = buffer.wire()
            if block is not None:
                assert block["prompt"] == "图 3 中两个变量同时变化。"
                break
        buffer.feed(text[-(len(text) % 9 or 9):])
        assert buffer.wire()["prompt"] == "图 3 中两个变量同时变化。"

    def test_a_question_that_breaks_the_admission_rule_is_not_previewed(self) -> None:
        broken = {
            "hint": "",
            "items": [
                {
                    "kind": "single_choice",
                    "prompt": "请选择图 3 展示的方向。",
                    "options": [
                        {"key": "A", "label": "甲导致乙", "isCorrect": True,
                         "explanation": "箭头同向。"},
                        {"key": "B", "label": "乙导致甲", "isCorrect": False,
                         "explanation": "箭头反向。"},
                    ],
                },
                RAW_PACK["items"][1],
            ],
        }
        buffer = PracticePackPreview()

        buffer.feed(json.dumps(broken, ensure_ascii=False))

        assert buffer.wire() is None

    def test_resetting_the_buffer_forgets_the_refused_reply(self) -> None:
        buffer = PracticePackPreview()
        buffer.feed(json.dumps(SINGLE_ITEM_PACK, ensure_ascii=False))
        assert buffer.wire() is not None

        changed = {
            "hint": "",
            "items": [{**RAW_PACK["items"][0], "prompt": "重试之后换了一道题。"}],
        }
        buffer.reset()
        assert buffer.wire() is None
        buffer.feed(json.dumps(changed, ensure_ascii=False))

        assert buffer.wire()["prompt"] == "重试之后换了一道题。"

    def test_the_reader_keeps_at_most_the_declared_bound(self) -> None:
        buffer = PracticePackPreview()

        for _ in range(400):
            buffer.feed("x" * 100)

        assert len(buffer.raw()) <= MAX_PREVIEW_CHARS


@pytest.fixture()
def app(db_path: Path) -> FastAPI:
    application = FastAPI()
    application.include_router(router, prefix="/api")
    return application


@pytest.fixture()
def api(app: FastAPI) -> TestClient:
    return TestClient(app)


def _start(api: TestClient, thread_id: str) -> dict:
    response = api.post(
        f"/api/study-threads/{thread_id}/practice-pack/sessions", json={}
    )
    assert response.status_code == 200, response.text
    return response.json()


class TestThePreviewRoute:
    """The session route a pane polls while the pack is being generated."""

    def test_the_running_attempt_answers_with_the_first_question(
        self,
        api: TestClient,
        db_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        thread = _thread(db_path)
        model = StreamingPackModel([RAW_PACK], delay=0.006)
        _stub_model(monkeypatch, model)

        started = _start(api, thread["id"])

        preview = _wait_preview(thread["id"], db_path)
        assert preview is not None
        assert preview["kind"] == "true_false"
        assert preview["prompt"] == "图 3 中两个变量同时变化。"
        assert preview["options"] == [
            {"key": "true", "label": "正确"},
            {"key": "false", "label": "错误"},
        ]
        route = api.get(
            f"/api/study-threads/{thread['id']}/practice-pack/sessions/"
            f"{started['sessionId']}/preview"
        )
        assert route.status_code == 200, route.text
        body = route.json()
        assert body["state"] == "running"
        assert body["preview"] == preview
        rendered = json.dumps(body["preview"], ensure_ascii=False)
        for secret in SECRET_TEXTS:
            assert secret not in rendered

        settled = _wait_settled(thread["id"], db_path)
        assert settled["state"] == "completed"

    def test_reading_a_preview_creates_no_attempt_weakness_or_card(
        self,
        api: TestClient,
        db_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        thread = _thread(db_path)
        model = StreamingPackModel([RAW_PACK], delay=0.006)
        _stub_model(monkeypatch, model)
        before = _counts(db_path)

        started = _start(api, thread["id"])
        _wait_preview(thread["id"], db_path)

        for _ in range(3):
            api.get(
                f"/api/study-threads/{thread['id']}/practice-pack/sessions/"
                f"{started['sessionId']}/preview"
            )
        assert _counts(db_path) == before
        assert model.sinks and model.sinks[0] is not None

        # A preview carries no identity, so there is nothing to submit against it.
        response = api.post(
            f"/api/study-threads/{thread['id']}/practice-pack/items/"
            f"{started['sessionId']}-item-1/submit",
            json={"idempotencyKey": "submit-preview", "selectedKeys": ["true"]},
        )
        assert response.status_code == 404, response.text
        assert _counts(db_path)["answer_attempts"] == before["answer_attempts"]
        assert _counts(db_path)["weakness_items"] == before["weakness_items"]
        _wait_settled(thread["id"], db_path)

    def test_truncated_pack_retries_before_publishing(
        self, api: TestClient, db_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        thread = _thread(db_path)
        prompts = []

        def respond(request: httpx.Request) -> httpx.Response:
            prompts.append(json.loads(request.content)["messages"][-1]["content"])
            content = json.dumps(RAW_PACK, ensure_ascii=False)
            first = len(prompts) == 1
            return httpx.Response(200, json={"choices": [{
                "message": {"content": content[:-25] if first else content},
                "finish_reason": "length" if first else "stop",
            }]})

        client = DeepSeekClient(
            api_key="test",
            http_client_factory=lambda **kw: httpx.Client(transport=httpx.MockTransport(respond), **kw),
        )
        monkeypatch.setattr(study_thread_coaching, "client_for_attempt", lambda **kw: (client, "test"))
        _start(api, thread["id"])
        settled = _wait_settled(thread["id"], db_path)
        assert settled["state"] == "completed"
        assert settled["packId"]
        assert len(prompts) == 2
        assert prompts[1] != prompts[0]

    def test_a_failed_pack_validation_withdraws_the_preview(
        self,
        api: TestClient,
        db_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        thread = _thread(db_path)
        before = _counts(db_path)
        model = StreamingPackModel(
            [SINGLE_ITEM_PACK, SINGLE_ITEM_PACK], delay=0.002
        )
        _stub_model(monkeypatch, model)

        started = _start(api, thread["id"])
        _wait_preview(thread["id"], db_path)

        settled = _wait_settled(thread["id"], db_path)
        assert settled["state"] == "failed"
        assert settled["errorCode"] == "MODEL_GENERATION_FAILED"
        body = api.get(
            f"/api/study-threads/{thread['id']}/practice-pack/sessions/"
            f"{started['sessionId']}/preview"
        ).json()
        assert body["preview"] is None
        assert body["state"] == "failed"
        assert _counts(db_path) == before

    def test_a_cancel_withdraws_the_preview(
        self,
        api: TestClient,
        db_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        thread = _thread(db_path)
        model = StreamingPackModel([RAW_PACK], delay=0.02)
        _stub_model(monkeypatch, model)

        started = _start(api, thread["id"])
        _wait_preview(thread["id"], db_path)
        cancelled = api.post(
            f"/api/study-threads/{thread['id']}/practice-pack/sessions/"
            f"{started['sessionId']}/cancel"
        )
        assert cancelled.status_code == 200, cancelled.text

        body = api.get(
            f"/api/study-threads/{thread['id']}/practice-pack/sessions/"
            f"{started['sessionId']}/preview"
        ).json()
        assert body["state"] == "cancelled"
        assert body["preview"] is None
        _drain()

    def test_the_preview_route_is_scoped_to_its_own_thread(
        self,
        api: TestClient,
        db_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        thread = _thread(db_path)
        other = study_thread_service.create_thread(
            db_path=db_path,
            problem_statement="另一个线程",
            idempotency_key="thread-preview-other",
            source={
                "documentId": "doc-1",
                "learningUnitId": "unit-1",
                "chunkId": "chunk-1",
            },
        )["bundle"]["thread"]
        model = StreamingPackModel([RAW_PACK], delay=0.02)
        _stub_model(monkeypatch, model)
        started = _start(api, thread["id"])

        response = api.get(
            f"/api/study-threads/{other['id']}/practice-pack/sessions/"
            f"{started['sessionId']}/preview"
        )

        assert response.status_code == 404, response.text
        _wait_settled(thread["id"], db_path)

    def test_a_reloaded_pane_never_restores_a_preview(
        self,
        api: TestClient,
        db_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        thread = _thread(db_path)
        model = StreamingPackModel([RAW_PACK], delay=0.02)
        _stub_model(monkeypatch, model)
        _start(api, thread["id"])
        _wait_preview(thread["id"], db_path)

        latest = api.get(
            f"/api/study-threads/{thread['id']}/practice-pack/sessions"
        ).json()

        assert "preview" not in latest, (
            "a refresh reads the session, not a half-written reply"
        )
        _wait_settled(thread["id"], db_path)


class TestTheStreamingSeam:
    """One seam answers "may this attempt's reply arrive as text"."""

    def test_the_async_worker_binds_one_sink_for_the_whole_attempt(
        self,
        db_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        thread = _thread(db_path)
        retried = {
            "hint": "",
            "items": [
                {**RAW_PACK["items"][0], "prompt": "重试之后的判断题面。"},
                RAW_PACK["items"][1],
            ],
        }
        model = StreamingPackModel([SINGLE_ITEM_PACK, retried], delay=0.002)
        _stub_model(monkeypatch, model)

        started = sessions.start_async(thread_id=thread["id"], db_path=db_path)

        assert started["state"] == "running"
        settled = _wait_settled(thread["id"], db_path)
        assert settled["state"] == "completed", settled
        assert len(model.calls) == 2, "the rule feedback retry is the pipeline's own"
        assert len(model.sinks) == 2
        assert model.sinks[0] is not None
        assert model.sinks[0] is model.sinks[1], (
            "one attempt keeps one sink for both model calls"
        )

    def test_the_legacy_synchronous_request_keeps_the_plain_protocol(
        self,
        api: TestClient,
        db_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """The old POST is untouched: no attempt, so no sink and no stream (#1231)."""
        thread = _thread(db_path)
        model = StreamingPackModel([RAW_PACK], delay=0.002)
        _stub_model(monkeypatch, model)
        before = _counts(db_path)

        response = api.post(
            f"/api/study-threads/{thread['id']}/practice-pack", json={}
        )

        assert response.status_code == 200, response.text
        assert response.json()["status"] == "applied"
        assert len(model.calls) == 1
        assert model.sinks == [None], (
            "a request nobody polls must not ask for a streamed reply"
        )
        assert _counts(db_path)["answer_attempts"] == before["answer_attempts"]

    def test_the_seam_keeps_the_plain_protocol_when_no_attempt_is_bound(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        seen: dict[str, object] = {}

        def _require_client(**kwargs: object):
            seen.update(kwargs)
            raise model_access.ModelUnavailable("no_profile", "没有可用的模型。")

        monkeypatch.setattr(model_access, "require_client", _require_client)

        with pytest.raises(model_access.ModelUnavailable):
            model_access.client_for_attempt(conversation_id=None)

        assert seen.get("streaming") is False
        assert seen.get("on_fragment") is None
