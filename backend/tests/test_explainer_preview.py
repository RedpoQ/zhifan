"""#1230: the first presentable block of an explainer, before the model ends.

The seam under test is the preview contract at the boundaries a learner's panel
actually reads: the block one attempt may show, the sink the streamed reply is
handed to, and the session route that hands the block over. The transport itself
(SSE framing, a provider that answers with one JSON body) is covered in
``tests/test_llm_client.py``; nothing here depends on how a reply arrives, only on
what may be shown from it.

Covered acceptance criteria:

* a first block that satisfies the presentable contract is offered while the
  model is still answering, and it only grows;
* unclosed structure, diagnostics and unverified citations never appear;
* a failed final validation never turns the preview into the stored explanation;
* cancel, restart and retry leave no stale preview behind;
* the preview is bounded in process memory and writes no row of its own.
"""

from __future__ import annotations

import json
import re
import threading
import time
from pathlib import Path

import pytest

from app.services import (
    explainer_preview,
    explainer_session_service as sessions,
    explainer_slots as slots,
    live_reply,
    model_access,
)
from app.storage import database, init_database

UNIT_ID = "doc-preview-rev1-lu-0001"
DOC_ID = "doc-preview"
UNIT_TITLE = "二分查找的边界"

FULL_RESPONSE = {
    "title": UNIT_TITLE,
    "summaryMarkdown": (
        "## 二分查找的边界\n\n"
        "二分查找每次都比较区间中点，按结果舍弃一半区间。\n\n"
        "因此查找次数与区间长度的对数成正比。"
    ),
    "complexity": "interactive",
    "textAlternative": "二分查找每次比较中点后舍弃一半区间。",
    "steps": [
        {"label": "取中点", "text": "计算当前区间的中点。", "page": 3},
        {"label": "比较", "text": "把目标值与中点比较。", "page": 3},
    ],
    "citations": [],
}


def _reply(payload: dict) -> str:
    return json.dumps(payload, ensure_ascii=False)


def _every_prefix(text: str) -> list[str]:
    return [text[:end] for end in range(1, len(text) + 1)]


class TestPresentableBlock:
    """What a learner may see before the reply is complete."""

    def test_a_closed_summary_sentence_is_presented_before_the_reply_ends(self) -> None:
        partial = (
            '{"title": "二分查找的边界", "summaryMarkdown": "## 二分查找的边界\\n\\n'
            "二分查找每次都比较区间中点，按结果舍弃一半区间。"
        )

        block = explainer_preview.presentable_block(partial)

        assert block is not None
        assert block["title"] == "二分查找的边界"
        assert "按结果舍弃一半区间" in block["text"]
        assert block["complete"] is False

    def test_an_unfinished_sentence_is_not_presented(self) -> None:
        for partial in (
            '{"title": "二分查找的边界", "summaryMarkdown": "## 二分查找的边界\\n\\n二',
            '{"title": "二分查找的边界", "summaryMarkdown": "## 边界\\n\\n取中点比较',
            '{"title": "二分查找的边界", "summaryMarkdown": "## 边界\\n\\n取中点比较。\\n\\n还没写完',
        ):
            block = explainer_preview.presentable_block(partial)
            assert block is None or block["text"].endswith("。"), partial

    def test_an_incomplete_reply_is_never_presented_as_complete(self) -> None:
        text = _reply(FULL_RESPONSE)
        for prefix in _every_prefix(text):
            block = explainer_preview.presentable_block(prefix)
            if block is not None and block["complete"]:
                assert json.loads(prefix) == FULL_RESPONSE, prefix

    def test_a_code_fence_or_preamble_is_not_presented(self) -> None:
        for partial in (
            '```json\n{"title": "标题", "summaryMarkdown": "## 正文\\n\\n第一段。"',
            '好的，下面是讲解：\n{"title": "标题", "summaryMarkdown": "## 正文\\n\\n第一段。"',
        ):
            assert explainer_preview.presentable_block(partial) is None

    def test_an_unexpected_top_level_field_is_not_presented(self) -> None:
        for partial in (
            '{"title": "标题", "note": "日志：调用模型", "summaryMarkdown": "## 正文\\n\\n第一段。"',
            '{"title": "标题", "debug": {"retries": 1}, "summaryMarkdown": "## 正文\\n\\n第一段。"',
            '{"title": "标题", "prompt": "系统提示词", "summaryMarkdown": "## 正文\\n\\n第一段。"',
        ):
            assert explainer_preview.presentable_block(partial) is None

    def test_a_trailing_partial_field_never_reaches_the_visible_text(self) -> None:
        for tail in (
            ', "compl',
            ', "steps": [{"lab',
            ', "steps": [1',
            ', "textAlternative": "替代文',
        ):
            partial = (
                '{"title": "二分查找的边界", "summaryMarkdown": "## 边界\\n\\n取中点比较。"'
                + tail
            )
            block = explainer_preview.presentable_block(partial)
            assert block is not None, partial
            assert "compl" not in block["text"]
            assert "steps" not in block["text"]
            assert "textAlternative" not in block["text"]
            assert "替代文" not in block["text"]
            assert block["complete"] is False

    def test_a_citation_anchor_without_a_verified_source_is_removed(self) -> None:
        partial = (
            '{"title": "二分查找", "summaryMarkdown": '
            '"## 边界\\n\\n取中点比较 [原文 p.9] 之后缩小范围。"'
        )

        block = explainer_preview.presentable_block(partial)

        assert block is not None
        assert "[原文" not in block["text"]
        assert "取中点比较" in block["text"]

    def test_markup_in_the_partial_body_is_plain_text_only(self) -> None:
        partial = (
            '{"title": "二分查找", "summaryMarkdown": '
            '"## 边界\\n\\n<script>alert(1)</script>取中点 <b>加粗</b>。"}'
        )

        block = explainer_preview.presentable_block(partial)

        assert block is not None
        assert "<script" not in block["text"]
        assert "<b>" not in block["text"]
        assert "alert(1)" not in block["text"]
        assert "取中点" in block["text"]

    def test_an_unfinished_title_is_not_shown_at_all(self) -> None:
        """Half a title reads as a heading the reply does not have."""
        # The title's own quote never closes, so the scanner has no title at all.
        unfinished = '{"title": "二分查, "summaryMarkdown": "## 边界\\n\\n取正中点比较。"}'
        block = explainer_preview.presentable_block(unfinished)
        assert block is None or block["title"] == "", block

    def test_a_title_that_closed_is_shown(self) -> None:
        block = explainer_preview.presentable_block(
            '{"title": "二分查找", "summaryMarkdown": "## 边界\\n\\n取中点比较。'
        )

        assert block is not None
        assert block["title"] == "二分查找"

    def test_a_markdown_link_target_never_reaches_the_learner(self) -> None:
        """An unverified URL is the same false reference as an unverified page."""
        block = explainer_preview.presentable_block(
            '{"title": "T", "summaryMarkdown": '
            '"## 边界\\n\\n看[这里](https://evil.example/x)就懂了。"}'
        )

        assert block is not None
        assert "evil.example" not in str(block["text"])
        assert "这里" in str(block["text"])

    def test_a_still_open_markdown_link_is_not_presented(self) -> None:
        block = explainer_preview.presentable_block(
            '{"title": "T", "summaryMarkdown": "## 边界\\n\\n看[这里](https://evil.exa'
        )

        assert block is None or "evil" not in str(block["text"])

    def test_an_internal_diagnostic_marker_never_reaches_the_learner(self) -> None:
        for marker in (
            "fallbackRetryReason: provider",
            "demoFallbackReason: retry:x",
            "fallbackDiagnostic: text_alternative:missing",
        ):
            block = explainer_preview.presentable_block(
                '{"title": "T", "summaryMarkdown": "## 边界\\n\\n正文。'
                + marker
                + '。"}'
            )
            if block is not None:
                text = str(block["text"])
                assert "fallbackRetryReason" not in text
                assert "demoFallbackReason" not in text
                assert "fallbackDiagnostic" not in text

    def test_the_block_carries_no_field_but_the_presentable_three(self) -> None:
        block = explainer_preview.presentable_block(_reply(FULL_RESPONSE))

        assert block is not None
        assert set(block) == {"title", "text", "complete"}

    def test_the_preview_grows_and_never_rewrites_what_was_read(self) -> None:
        seen: list[str] = []
        for prefix in _every_prefix(_reply(FULL_RESPONSE)):
            block = explainer_preview.presentable_block(prefix)
            if block is not None and (not seen or block["text"] != seen[-1]):
                seen.append(block["text"])

        assert len(seen) >= 2, "a single late preview is not a preview"
        assert all(
            earlier in later for earlier, later in zip(seen, seen[1:])
        ), "a preview must only grow, never rewrite what the learner already read"

    def test_the_last_partial_preview_is_the_start_of_the_final_body(self) -> None:
        last = None
        for prefix in _every_prefix(_reply(FULL_RESPONSE)):
            block = explainer_preview.presentable_block(prefix)
            if block is not None:
                last = block

        assert last is not None
        final = explainer_preview.presentable_block(_reply(FULL_RESPONSE))
        assert final is not None and final["complete"] is True
        assert final["text"].startswith(last["text"])


class TestPreviewBuffer:
    """The buffer one attempt feeds from the reply's fragments."""

    def test_a_buffer_offers_nothing_before_a_block_is_ready(self) -> None:
        buffer = explainer_preview.PreviewBuffer()

        assert buffer.read() is None

        buffer.feed('{"title": "二分查找", "summaryMarkd')

        assert buffer.read() is None

    def test_a_buffer_publishes_the_first_presentable_block_once(self) -> None:
        buffer = explainer_preview.PreviewBuffer()
        first = '{"title": "二分查找", "summaryMarkdown": "## 边界\\n\\n取中点比较。"'

        buffer.feed(first)
        published = buffer.read()
        assert published is not None and published["complete"] is False

        buffer.feed(", ")

        assert buffer.read() == published, "an unchanged visible block is not new"

    def test_a_buffer_keeps_a_growing_block_and_bounds_it(self) -> None:
        buffer = explainer_preview.PreviewBuffer()

        buffer.feed('{"title": "二分查找", "summaryMarkdown": "## 边界\\n\\n取中点比较。')
        first = buffer.read()
        buffer.feed("再比较一次。")
        second = buffer.read()

        assert first is not None and second is not None
        assert second["text"].startswith(first["text"])
        assert len(buffer.raw()) <= explainer_preview.MAX_PREVIEW_CHARS

    def test_a_buffer_stays_bounded_under_a_flood(self) -> None:
        buffer = explainer_preview.PreviewBuffer()

        buffer.feed('{"title": "二分查找", "summaryMarkdown": "## 边界')
        for _ in range(2000):
            buffer.feed("取中点比较后缩小范围。")

        published = buffer.read()
        assert published is not None
        assert len(published["text"]) <= explainer_preview.MAX_PREVIEW_CHARS
        assert len(buffer.raw()) <= explainer_preview.MAX_PREVIEW_CHARS

    def test_the_bound_keeps_the_reply_head_so_a_nested_value_cannot_pass_as_the_body(
        self,
    ) -> None:
        """A tail window would start at a nested object's brace (#1230 review).

        Two fields are nested inside ``steps`` and carry their own ``title`` and
        ``summaryMarkdown``. If the retained text were the reply's tail, that
        nested object could be read as the document and its sentence presented as
        the explanation - a preview of something that is not the explanation.
        """
        payload = {
            "steps": [
                {
                    "title": "内层标题",
                    "summaryMarkdown": "## 内层正文\n\n这不是讲解正文。",
                }
            ],
            "title": "外层标题",
            "summaryMarkdown": "## 边界\n\n取中点比较后缩小范围。"
            + "再比较一次。" * 700,
        }
        text = json.dumps(payload, ensure_ascii=False)
        buffer = explainer_preview.PreviewBuffer()

        seen: list[str] = []
        for index in range(0, len(text), 7):
            buffer.feed(text[index : index + 7])
            block = buffer.read()
            if block is not None and (not seen or block["text"] != seen[-1]):
                seen.append(str(block["text"]))

        assert buffer.raw().startswith("{"), "the retained text is the reply's head"
        assert all(
            "这不是讲解正文" not in text_seen for text_seen in seen
        ), "a nested summary must never be presented as the body"
        assert "内层标题" not in [title for title in seen]
        assert all(
            earlier in later for earlier, later in zip(seen, seen[1:])
        ), "the preview only grows"

    def test_a_block_already_shown_survives_the_bound(self) -> None:
        buffer = explainer_preview.PreviewBuffer()
        buffer.feed(
            '{"title": "二分查找", "summaryMarkdown": "## 边界\n\n取中点比较。'
        )
        first = buffer.read()
        assert first is not None

        for _ in range(2000):
            buffer.feed("再比较一次。")

        assert buffer.read() == first or str(buffer.read()["text"]).startswith(
            str(first["text"])
        )
        assert buffer.read() == buffer.read(), "reading is stable"

    def test_a_reset_buffer_forgets_the_previous_reply(self) -> None:
        """A retry inside one session must not read the refused reply's sentence."""
        buffer = explainer_preview.PreviewBuffer()
        buffer.feed('{"title": "第一次", "summaryMarkdown": "## 第一次\\n\\n旧回复的句子。"')
        assert buffer.read() is not None

        buffer.reset()
        assert buffer.read() is None
        assert buffer.raw() == ""

        buffer.feed('{"title": "第二次", "summaryMarkdown": "## 第二次\\n\\n新回复的句子。"')
        block = buffer.read()
        assert block is not None
        assert block["text"] == "## 第二次\n\n新回复的句子。"
        assert "旧回复" not in str(block["text"])

    def test_the_wire_shape_is_the_title_and_the_text_only(self) -> None:
        buffer = explainer_preview.PreviewBuffer()
        buffer.feed('{"title": "二分查找", "summaryMarkdown": "## 边界\\n\\n取中点比较。"')

        assert buffer.wire() == {"title": "二分查找", "text": "## 边界\n\n取中点比较。"}

    def test_a_buffer_that_never_got_a_block_wires_to_none(self) -> None:
        buffer = explainer_preview.PreviewBuffer()
        buffer.feed('{"title": "二分查找"')

        assert buffer.wire() is None


class TestLiveReply:
    """The per-attempt sink the model client is handed (#1230, reused by #1231)."""

    @pytest.fixture(autouse=True)
    def _clean(self) -> None:
        live_reply.registry.clear()
        yield
        live_reply.registry.clear()

    def test_a_sink_that_received_nothing_reads_none(self) -> None:
        live_reply.registry.open("exs_1")

        assert live_reply.registry.read("exs_1") is None

    def test_fragments_handed_to_the_sink_become_readable_text(self) -> None:
        sink = live_reply.registry.open("exs_1")

        sink('{"title": "二分查找", "summaryMarkdown": "## 边界\\n\\n取中点比较。"')

        assert live_reply.registry.read("exs_1") == {
            "title": "二分查找",
            "text": "## 边界\n\n取中点比较。",
        }

    def test_closing_an_attempt_forgets_it(self) -> None:
        sink = live_reply.registry.open("exs_1")
        sink('{"title": "T", "summaryMarkdown": "## 边界\\n\\n取中点比较。"')

        live_reply.registry.close("exs_1")

        assert live_reply.registry.read("exs_1") is None

    def test_reopening_a_retry_does_not_show_the_previous_reply(self) -> None:
        sink = live_reply.registry.open("exs_1")
        sink('{"title": "第一次", "summaryMarkdown": "## 第一次\\n\\n旧回复的句子。"')
        assert live_reply.registry.read("exs_1") is not None

        sink = live_reply.registry.open("exs_1")
        sink('{"title": "第二次", "summaryMarkdown": "## 第二次\\n\\n新回复的句子。"')

        assert live_reply.registry.read("exs_1") == {
            "title": "第二次",
            "text": "## 第二次\n\n新回复的句子。",
        }

    def test_an_action_can_bind_its_own_reader(self) -> None:
        """#1231: the sink carries fragments; what they mean is the action's choice."""
        class PackConsumer:
            """A practice pack's own reader, owing this module nothing."""

            def __init__(self) -> None:
                self.fragments: list[str] = []

            def feed(self, fragment: str) -> None:
                self.fragments.append(fragment)

            def wire(self) -> dict[str, str] | None:
                if not self.fragments:
                    return None
                return {"title": "题包", "text": "".join(self.fragments)}

        consumer = PackConsumer()
        sink = live_reply.registry.open("pack_1", consumer)

        sink('{"title": "题包", "problems": [')

        assert consumer.fragments == ['{"title": "题包", "problems": [']
        assert live_reply.registry.read("pack_1") == {
            "title": "题包",
            "text": '{"title": "题包", "problems": [',
        }

    def test_resetting_the_sink_empties_what_a_poller_reads(self) -> None:
        sink = live_reply.registry.open("exs_1")
        sink('{"title": "第一次", "summaryMarkdown": "## 第一次\\n\\n旧回复的句子。"')
        assert live_reply.registry.read("exs_1") is not None

        sink.reset()

        assert live_reply.registry.read("exs_1") is None

    def test_binding_with_no_reader_uses_the_explainer_rule(self) -> None:
        sink = live_reply.registry.open("exs_1")
        sink('{"title": "二分查找", "summaryMarkdown": "## 边界\\n\\n取中点比较。"')

        assert live_reply.registry.read("exs_1") is not None

    def test_the_registry_is_bounded(self) -> None:
        for index in range(live_reply.MAX_LIVE_ATTEMPTS + 5):
            live_reply.registry.open(f"exs_{index}")

        assert live_reply.registry.size() <= live_reply.MAX_LIVE_ATTEMPTS


class FakeModel:
    """The scripted reply, handed to whatever sink the caller's wiring supplied.

    The scripted model sits at ``model_access.resolve`` - the one place that
    decides whether a reply may arrive as text - so the real
    ``client_for_attempt`` and the real session wiring run unchanged. What this
    double records is exactly the three facts the wiring is supposed to produce:
    whether a stream was asked for, which sink was handed over, and how many model
    calls one generation cost.
    """

    def __init__(self, payloads: list[dict]) -> None:
        self.payloads = list(payloads)
        self.calls: list[str] = []
        self.gates: list[threading.Event] = []
        self.streamed: list[bool] = []
        self.sinks: list[object] = []
        self.starts: list[object] = []

    def open_gate(self, attempt: int = 0) -> None:
        deadline = time.monotonic() + 20.0
        while time.monotonic() < deadline:
            if len(self.gates) > attempt:
                self.gates[attempt].set()
                return
            time.sleep(0.01)
        raise AssertionError(f"attempt {attempt} never started")

    def client(
        self, *, streaming: bool, on_fragment: object, on_reply_start: object = None
    ) -> "FakeModelClient":
        self.streamed.append(streaming)
        self.sinks.append(on_fragment)
        self.starts.append(on_reply_start)
        return FakeModelClient(
            self,
            on_fragment if streaming else None,
            on_reply_start,
        )


class FakeModelClient:
    """One client handed to a call; emits fragments only when it was asked to."""

    def __init__(self, model: FakeModel, sink: object, start: object = None) -> None:
        self._model = model
        self._sink = sink
        self._start = start

    def answer_with_context(
        self, *, question, context, budget, system=None
    ) -> str:
        del question, context, system
        from app.services import model_budget

        assert budget is model_budget.EXPLAINER, "the budget is the registry row"
        model = self._model
        index = len(model.calls)
        model.calls.append("explainer")
        gate = threading.Event()
        model.gates.append(gate)
        if self._start is not None:
            self._start()
        payload = model.payloads[min(index, len(model.payloads) - 1)]
        text = json.dumps(payload, ensure_ascii=False)
        if self._sink is None:
            return text
        step = max(1, len(text) // 8)
        for start in range(0, len(text), step):
            self._sink(text[start : start + step])
        assert gate.wait(20), "the test never released this reply"
        return text


def _script_model(
    monkeypatch: pytest.MonkeyPatch, payloads: list[dict]
) -> FakeModel:
    """Wire the scripted model into the one place the transport shape is decided."""
    model = FakeModel(payloads)

    def resolve(
        *,
        services=None,
        conversation_id=None,
        streaming=False,
        on_fragment=None,
    ):
        """Mirror production: the reset seam is the sink's own ``reset`` (#1230)."""
        del services, conversation_id
        return model_access.ModelAccess(
            ready=True,
            client=model.client(
                streaming=streaming,
                on_fragment=on_fragment,
                on_reply_start=getattr(on_fragment, "reset", None),
            ),
            provenance="fake",
        )

    monkeypatch.setattr(model_access, "resolve", resolve)
    return model





@pytest.fixture()
def db_path(tmp_path: Path) -> Path:
    path = tmp_path / "data" / "index" / "zhifan.sqlite3"
    init_database(path)
    with database.connection(path) as conn:
        conn.execute(
            "INSERT INTO documents (id, title, file_name, file_path, page_count,"
            " status, created_at, updated_at, current_content_revision_id)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (DOC_ID, "资料", "资料.md", "/tmp/资料.md", 5, "ready", "t", "t", "rev1"),
        )
        conn.execute(
            "INSERT INTO learning_units (id, document_id, title, summary,"
            " key_points_json, difficulties_json, source_refs_json,"
            " content_revision_id, status, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                UNIT_ID,
                DOC_ID,
                UNIT_TITLE,
                "在有序数组里反复取中点并缩小范围。",
                json.dumps(["取中点比较"], ensure_ascii=False),
                json.dumps([], ensure_ascii=False),
                json.dumps(
                    [{"page": 3, "excerpt": "取中点", "chunkId": "chunk-1"}],
                    ensure_ascii=False,
                ),
                "rev1",
                "active",
                "t",
                "t",
            ),
        )
        conn.execute(
            "INSERT INTO chunks (id, document_id, page_start, page_end, section,"
            " content, token_count, created_at) VALUES (?, ?, 3, 3, ?, ?, 20, 't')",
            ("chunk-1", DOC_ID, UNIT_TITLE, "比较中点后缩小到左半或右半。"),
        )
    return path


@pytest.fixture()
def api(db_path: Path, monkeypatch: pytest.MonkeyPatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from app.api.router import api_router
    from app.main import model_unavailable_handler
    from app.storage import database as storage_database

    monkeypatch.setattr(
        storage_database, "get_default_data_dir", lambda: db_path.parent.parent
    )
    monkeypatch.setattr(storage_database, "get_default_database_path", lambda: db_path)
    app = FastAPI()
    app.include_router(api_router)
    app.add_exception_handler(model_access.ModelUnavailable, model_unavailable_handler)
    return TestClient(app)


def _artifacts(db_path: Path) -> list[tuple]:
    with database.readonly_connection(db_path) as conn:
        return [
            tuple(row)
            for row in conn.execute(
                "SELECT id, revision, document_json FROM artifacts ORDER BY id"
            ).fetchall()
        ]


def _drain(*, timeout: float = 30.0) -> None:
    deadline = time.monotonic() + timeout
    while slots.in_flight_count() and time.monotonic() < deadline:
        time.sleep(0.01)


@pytest.fixture(autouse=True)
def _clean_state() -> None:
    live_reply.registry.clear()
    _drain()
    yield
    _drain()
    live_reply.registry.clear()


def _wait_preview(api, session_id: str, *, timeout: float = 20.0) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        body = api.get(f"/api/artifacts/explainers/sessions/{session_id}/preview").json()
        if body.get("preview"):
            return body
        time.sleep(0.01)
    raise AssertionError("no preview block was offered while the model was answering")


def test_the_panel_reads_a_first_block_while_the_model_is_still_answering(
    api, db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    model = _script_model(monkeypatch, [FULL_RESPONSE])

    before = _artifacts(db_path)
    started = api.post(
        "/api/artifacts/explainers/sessions", json={"learningUnitId": UNIT_ID}
    )
    assert started.status_code == 200, started.text
    session_id = started.json()["sessionId"]

    body = _wait_preview(api, session_id)
    written = _artifacts(db_path)
    model.open_gate()

    assert body["state"] == "running", "the attempt is still generating"
    assert body["preview"]["title"] == UNIT_TITLE
    assert "按结果舍弃一半区间" in body["preview"]["text"]
    assert written == before, "a preview must not write the artifact"

    _drain()

    settled = api.get(f"/api/artifacts/explainers/sessions/{session_id}").json()
    assert settled["state"] == "completed", settled
    assert api.get(
        f"/api/artifacts/explainers/sessions/{session_id}/preview"
    ).json()["preview"] is None, "the published revision replaces the preview"
    published = api.get(f"/api/artifacts/explainers?learningUnitId={UNIT_ID}")
    assert published.status_code == 200, published.text
    assert "按结果舍弃一半区间" in json.dumps(published.json(), ensure_ascii=False)


def test_a_retry_inside_one_session_never_shows_the_first_reply(
    api, db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The second model call answers a different question; its preview is its own.

    The explainer retries inside one session when a reply is unusable (here: a
    ``complexity`` the contract does not declare, so the shorter prompt is asked
    instead). Both replies travel through the same session's sink, so a sink that
    is not emptied per call would leave the refused reply's sentence in front of
    the retry's - a preview of text that was never published, glued to text that is
    about to be.
    """
    refused = dict(
        FULL_RESPONSE,
        complexity="not-a-complexity",
        summaryMarkdown="## 第一次答复\n\n第一次答复的句子。",
    )
    accepted = dict(
        FULL_RESPONSE,
        summaryMarkdown="## 第二次答复\n\n第二次答复的句子。",
    )
    model = _script_model(monkeypatch, [refused, accepted])

    started = api.post(
        "/api/artifacts/explainers/sessions", json={"learningUnitId": UNIT_ID}
    )
    session_id = started.json()["sessionId"]

    first_block = _wait_preview(api, session_id)["preview"]
    assert "第一次答复的句子" in first_block["text"]
    model.open_gate(0)

    second_block = _wait_preview_second(
        api, session_id, forbidden="第一次答复的句子"
    )
    assert "第二次答复的句子" in second_block["text"]
    assert "第一次答复的句子" not in second_block["text"], (
        "the refused reply's sentence must not survive into the retry's preview"
    )
    model.open_gate(1)
    _drain()

    settled = api.get(f"/api/artifacts/explainers/sessions/{session_id}").json()
    assert settled["state"] == "completed", settled
    published = json.dumps(
        api.get(f"/api/artifacts/explainers?learningUnitId={UNIT_ID}").json(),
        ensure_ascii=False,
    )
    assert "第二次答复的句子" in published


def _wait_preview_second(api, session_id: str, *, forbidden: str, timeout: float = 20.0):
    """The first preview that no longer carries ``forbidden``."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        body = api.get(f"/api/artifacts/explainers/sessions/{session_id}/preview").json()
        preview = body.get("preview")
        if preview and forbidden not in preview["text"]:
            return preview
        time.sleep(0.01)
    raise AssertionError("the retry's own preview never replaced the refused one")


def test_the_synchronous_route_keeps_the_plain_protocol(
    api, db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Nobody polls a synchronous request, so its reply must not arrive as text."""
    model = _script_model(monkeypatch, [FULL_RESPONSE])

    response = api.post(
        "/api/artifacts/explainers", json={"learningUnitId": UNIT_ID}
    )

    assert response.status_code == 200, response.text
    assert response.json()["status"] == "generated"
    assert model.streamed == [False], "no attempt means no streaming client"
    assert model.sinks == [None]


def test_a_reply_that_fails_final_validation_never_publishes_the_preview(
    api, db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    invalid = dict(FULL_RESPONSE, complexity="not-a-complexity")
    model = _script_model(monkeypatch, [invalid])

    before = _artifacts(db_path)
    started = api.post(
        "/api/artifacts/explainers/sessions", json={"learningUnitId": UNIT_ID}
    )
    session_id = started.json()["sessionId"]

    first = _wait_preview(api, session_id)["preview"]
    assert "按结果舍弃一半区间" in first["text"]
    model.open_gate(0)

    # The refused reply earned exactly one retry with the shorter prompt; the
    # retry re-opens the sink, so the learner never reads the refused sentences
    # beside the failure.
    second = _wait_preview(api, session_id)["preview"]
    assert "按结果舍弃一半区间" in second["text"]
    model.open_gate(1)
    _drain()

    settled = api.get(f"/api/artifacts/explainers/sessions/{session_id}").json()
    assert settled["state"] == "failed", settled
    assert settled["artifactRevision"] is None
    assert api.get(
        f"/api/artifacts/explainers/sessions/{session_id}/preview"
    ).json()["preview"] is None, "a failed attempt keeps no preview"
    assert _artifacts(db_path) == before, "a failed validation must publish nothing"


def test_a_cancelled_attempt_leaves_no_preview_and_no_new_revision(
    api, db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    model = _script_model(monkeypatch, [FULL_RESPONSE])

    before = _artifacts(db_path)
    started = api.post(
        "/api/artifacts/explainers/sessions", json={"learningUnitId": UNIT_ID}
    )
    session_id = started.json()["sessionId"]
    _wait_preview(api, session_id)

    cancelled = api.post(f"/api/artifacts/explainers/sessions/{session_id}/cancel")
    dropped = api.get(
        f"/api/artifacts/explainers/sessions/{session_id}/preview"
    ).json()["preview"]
    model.open_gate()

    assert cancelled.json()["state"] == "cancelled"
    assert dropped is None, "a cancel drops the preview immediately"

    _drain()
    assert _artifacts(db_path) == before


def test_a_restart_drops_the_preview_of_an_unfinished_attempt(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with database.connection(db_path) as conn:
        claimed = sessions.claim(
            learning_unit_id=UNIT_ID,
            study_thread_id=None,
            force_interactive=False,
            regenerate=False,
            db_path=db_path,
            conn=conn,
        )
    assert claimed.session is not None
    session_id = str(claimed.session["id"])
    sink = live_reply.registry.open(session_id)
    sink('{"title": "二分查找", "summaryMarkdown": "## 边界\\n\\n上次的开头。"}')
    assert live_reply.registry.read(session_id) is not None

    interrupted = sessions.interrupt_unfinished_after_restart(db_path=db_path)

    assert session_id in interrupted
    assert live_reply.registry.read(session_id) is None
    assert sessions.read_preview(session_id, db_path=db_path)["preview"] is None


def test_an_unknown_session_has_no_preview(api) -> None:
    response = api.get("/api/artifacts/explainers/sessions/exs_unknown/preview")

    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "RESOURCE_NOT_FOUND"


def test_a_preview_is_plain_text_without_internal_fields(
    api, db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    body = dict(
        FULL_RESPONSE,
        summaryMarkdown="## 边界\n\n取中点比较 [原文 p.3] 之后缩小范围。",
    )
    model = _script_model(monkeypatch, [body])

    started = api.post(
        "/api/artifacts/explainers/sessions", json={"learningUnitId": UNIT_ID}
    )
    session_id = started.json()["sessionId"]

    preview = _wait_preview(api, session_id)["preview"]
    model.open_gate()

    assert set(preview) == {"title", "text"}
    assert "[原文" not in preview["text"]
    assert not re.search(r"<[a-zA-Z/]", preview["text"])
    assert "chunkId" not in preview["text"]

    _drain()
