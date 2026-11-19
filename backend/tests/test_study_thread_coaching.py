"""Model assistance for a thread can use a bounded draft and produces advisory text."""

from __future__ import annotations

import json

import pytest

from app.services import study_thread_coaching
from app.services.llm_client import LLMResponseError


class RecordingClient:
    def __init__(self, output: str) -> None:
        self.output = output
        self.sent: dict = {}

    def answer_with_context(self, *, question: str, context: str) -> str:
        self.sent = json.loads(context)
        return self.output


def test_generated_new_condition_uses_only_bounded_thread_fields(monkeypatch) -> None:
    client = RecordingClient("  换一张图，解释这次观察能支持什么结论。  ")
    monkeypatch.setattr(study_thread_coaching, "require_client", lambda: (client, "fixture"))
    bundle = {
        "thread": {"problemStatement": "讲清图表", "checkpointSummary": "已区分因果"},
        "artifactNoteState": {"status": "ready", "note": {"bodyMarkdown": "稿" * 9000}},
        "checkpoints": ["旧记录"],
    }
    prompt = study_thread_coaching.generate_challenge_prompt(bundle, focus_hint="图 3")
    assert prompt == "换一张图，解释这次观察能支持什么结论。"
    assert len(client.sent["draftExcerpt"]) == 2200
    assert client.sent["requestedFocus"] == "图 3"
    assert "旧记录" not in str(client.sent)


def test_commentary_returns_attributed_text_and_rejects_blank_reply(monkeypatch) -> None:
    client = RecordingClient("请给出支持结论的证据。")
    monkeypatch.setattr(study_thread_coaching, "require_client", lambda: (client, "fixture"))
    params = {"prompt_body": "讲清图 3", "answer_text": "图 3 中有相关趋势", "hint_used": True}
    assert study_thread_coaching.comment_on_response(**params) == (client.output, "fixture")
    assert client.sent == {"prompt": params["prompt_body"], "answer": params["answer_text"], "hintUsed": True}
    client.output = "  "
    with pytest.raises(LLMResponseError):
        study_thread_coaching.comment_on_response(**params)
