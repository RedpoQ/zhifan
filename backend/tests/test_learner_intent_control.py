"""#992: learner intent control at the real prompt, runtime and tool boundary.

L1 cases pin colloquial help, negation, quoted old speech, change of mind,
mixed language, hint-only and pause on the deterministic control owner and the
rendered prompt. L2 drives the real run command, prompt builder, native runtime
adapter, SQLite store and tool policy with a scripted offline transport. No
real model or network provider participates; L3 remains NOT RUN.
"""

from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path
from typing import Any

import httpx
import pytest

from app.services.agent import prompt as prompt_owner
from app.services.agent.learning_context import LearningContext, MaterialContext
from app.services.agent.native_runtime import NativePythonRuntime
from app.services.agent.policy_snapshot import THREAD_PRACTICE_TOOL
from app.services.agent.provider_service import (
    CREDENTIAL_OK,
    CREDENTIAL_REF_PREFIX,
    CredentialResolution,
)
from app.services.agent.run_command import start_conversation_run
from app.services.agent.skills.routing import route_skill
from app.services.agent.teaching import COMPATIBLE_SKILLS, TeachingMode
from app.services.agent.teaching_decision import (
    Intervention,
    decide_from_learning_context,
    render_teaching_decision,
)
from app.services.agent.tools import build_default_catalog
from app.services.agent_store_sqlite import build_store
from app.storage import database as database_module
from tests.agent_support import default_profile, make_services

WRITE_TOOLS = {"artifact.create", "note.create", "note.patch"}
PRACTICE_WRITE_TOOLS = WRITE_TOOLS | {THREAD_PRACTICE_TOOL}


def _context() -> dict[str, object]:
    return {
        "goal": {"name": "部署网站", "deadline": "2026-12-31"},
        "thread": {"title": "部署网站", "problemStatement": "DNS 怎么工作"},
        "material": {
            "unitTitle": "DNS 入门",
            "excerpt": "域名通过 DNS 解析为 IP。",
        },
        "learningState": {
            "observed": {
                "recentAttempts": {
                    "items": [
                        {
                            "attemptId": f"attempt-{index}",
                            "questionId": f"q-{index}",
                            "threadId": "thread-1",
                            "result": "wrong",
                            "hintState": {"state": "unknown"},
                            "occurredAt": f"2026-01-01T00:0{index}:00+00:00",
                        }
                        for index in (1, 2, 3)
                    ]
                }
            }
        },
    }


def _decision(message: str):
    return decide_from_learning_context(_context(), learner_message=message)


def test_colloquial_help_hint_only_and_withholding_are_visible_in_prompt() -> None:
    cases = [
        (
            "这一步直接告诉我",
            "direct_answer",
            Intervention.EXPLANATION,
            True,
            False,
            "本轮先直接给出答案或建议",
        ),
        (
            "别直接告诉我答案，给个提示",
            "hint_only",
            Intervention.HINT,
            False,
            True,
            "本轮仅给提示",
        ),
        (
            "卡住了，给点提示",
            "hint_only",
            Intervention.HINT,
            False,
            True,
            "本轮仅给提示",
        ),
        (
            "give me a hint, 别直接告诉我答案",
            "hint_only",
            Intervention.HINT,
            False,
            True,
            "本轮仅给提示",
        ),
        (
            "先让我自己试试，算了，还是给个提示吧。",
            "hint_only",
            Intervention.HINT,
            False,
            True,
            "本轮仅给提示",
        ),
        (
            "先暂停一下，算了，还是给个提示吧。",
            "hint_only",
            Intervention.HINT,
            False,
            True,
            "本轮仅给提示",
        ),
        (
            "答案先捂着，写完再挑错",
            "self_attempt_first",
            Intervention.INDEPENDENT_ATTEMPT,
            False,
            True,
            "本轮干预：独立尝试",
        ),
    ]
    for message, intent, primary, answer_first, withheld, marker in cases:
        decision = _decision(message)
        assert decision.control.intent.value == intent, message
        assert decision.intervention.intervention is primary, message
        assert decision.control.answer_first is answer_first, message
        assert decision.intervention.withhold_answer is withheld, message
        assert decision.question is None, message
        rendered = render_teaching_decision(decision)
        assert marker in rendered, message
        prompt = prompt_owner.render_prompt(
            user_input=message, learning_context=_context()
        )
        assert prompt.count(message) == 1
        assert marker in prompt, message
        assert "只问这一个问题" not in prompt, message


def test_negation_quotes_old_speech_and_mixed_language_do_not_fire_stale_controls() -> None:
    negation = _decision("不是不做题，来一道")
    assert "no_practice" not in {item.value for item in negation.control.matched}
    assert negation.control.read_only is False
    assert negation.control.practice_allowed is True
    assert "本轮只读" not in render_teaching_decision(negation)

    double_negative = _decision("我不能不暂停")
    assert "pause_or_stop" not in {
        item.value for item in double_negative.control.matched
    }
    assert double_negative.control.read_only is False
    assert "本轮只读" not in render_teaching_decision(double_negative)

    not_quiz = _decision("我不想做题，只是想了解DNS")
    assert not_quiz.control.intent.value == "no_practice"
    assert "decline" not in {item.value for item in not_quiz.control.matched}

    quoted_pause = _decision("他说：“先暂停一下”，但我还想继续。")
    assert "pause_or_stop" not in {
        item.value for item in quoted_pause.control.matched
    }
    assert quoted_pause.control.read_only is False
    assert "本轮只读" not in render_teaching_decision(quoted_pause)

    old_speech = _decision("刚才说别直接告诉我答案，现在给个提示就行")
    assert old_speech.control.intent.value == "hint_only"
    assert "direct_answer" not in {
        item.value for item in old_speech.control.matched
    }

    old_negative = _decision("刚才说不做题，现在考我一道")
    assert "no_practice" not in {item.value for item in old_negative.control.matched}
    assert old_negative.control.practice_allowed is True
    assert "本轮只读" not in render_teaching_decision(old_negative)

    mixed_self_attempt = _decision("let me try first, no hints")
    assert mixed_self_attempt.control.intent.value == "self_attempt_first"
    assert "no_hints" in {item.value for item in mixed_self_attempt.control.matched}
    assert mixed_self_attempt.control.hints_allowed is False


def test_routing_separates_current_request_from_quoted_or_negated_words() -> None:
    quoted = route_skill(
        mode=TeachingMode.GUIDED.value,
        learner_request="他说：“直接告诉我答案”，但我想换个例子考我。",
        facts={},
        compatible=COMPATIBLE_SKILLS[TeachingMode.GUIDED],
    )
    assert quoted.selected == "retrieval-practice"

    negated = route_skill(
        mode=TeachingMode.GUIDED.value,
        learner_request="我不要你直接告诉我答案，换个例子考我。",
        facts={},
        compatible=COMPATIBLE_SKILLS[TeachingMode.GUIDED],
    )
    assert negated.selected == "retrieval-practice"

    old_speech = route_skill(
        mode=TeachingMode.GUIDED.value,
        learner_request="刚才说不做题，现在考我一道",
        facts={},
        compatible=COMPATIBLE_SKILLS[TeachingMode.GUIDED],
    )
    assert old_speech.selected == "retrieval-practice"

    colloquial_check = route_skill(
        mode=TeachingMode.GUIDED.value,
        learner_request="不是不做题，来一道",
        facts={},
        compatible=COMPATIBLE_SKILLS[TeachingMode.GUIDED],
    )
    assert colloquial_check.selected == "retrieval-practice"


def test_static_prefix_names_contexts_and_no_fixed_phrase_gate() -> None:
    prefix = prompt_owner.build_system_prompt()
    for marker in ("简单问答", "项目陪练", "思路检查", "不要求命中固定说法"):
        assert marker in prefix, marker
    assert (
        prompt_owner.ADAPTIVE_TEACHING_CONTRACT
        == prompt_owner.build_teaching_contract()
    )


class _OfflineCredentials:
    def resolve_credential(
        self, provider_id: str, *, base_url: str
    ) -> CredentialResolution:
        _ = provider_id, base_url
        return CredentialResolution(
            status=CREDENTIAL_OK, secret="sk-offline-992-not-a-real-key"
        )


def _sse_text(text: str) -> str:
    chunks = [
        {
            "choices": [
                {
                    "index": 0,
                    "delta": {"content": text},
                    "finish_reason": None,
                }
            ]
        },
        {"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]},
        {
            "choices": [],
            "usage": {
                "prompt_tokens": 12,
                "completion_tokens": 4,
                "total_tokens": 16,
            },
        },
    ]
    return "".join(
        f"data: {json.dumps(chunk, ensure_ascii=False)}\n\n" for chunk in chunks
    ) + "data: [DONE]\n\n"


def _sse_tool_call(name: str, arguments: dict[str, Any]) -> str:
    args = json.dumps(arguments, ensure_ascii=False)
    chunks = [
        {
            "choices": [
                {
                    "index": 0,
                    "delta": {
                        "tool_calls": [
                            {
                                "index": 0,
                                "id": "call-992",
                                "type": "function",
                                "function": {
                                    "name": name,
                                    "arguments": args,
                                },
                            }
                        ]
                    },
                    "finish_reason": None,
                }
            ]
        },
        {
            "choices": [
                {
                    "index": 0,
                    "delta": {},
                    "finish_reason": "tool_calls",
                }
            ]
        },
        {
            "choices": [],
            "usage": {
                "prompt_tokens": 12,
                "completion_tokens": 4,
                "total_tokens": 16,
            },
        },
    ]
    return "".join(
        f"data: {json.dumps(chunk, ensure_ascii=False)}\n\n" for chunk in chunks
    ) + "data: [DONE]\n\n"


def _material_learning() -> LearningContext:
    return LearningContext(
        material=MaterialContext(
            document_id="doc-992",
            learning_unit_id="unit-992",
            content_revision_id="rev-992",
            document_title="DNS 入门",
            unit_title="域名解析",
            excerpt="域名通过 DNS 解析为 IP。",
            char_count=14,
            truncated=False,
            unit_status="RESOLVED",
            fingerprint="f" * 64,
        ),
        snapshot_at="2026-01-02T00:00:00+00:00",
    )


def _wait_terminal(services, run_id: str, timeout: float = 10.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        record = services.runs.get_run(run_id)
        if record.is_terminal():
            return record
        time.sleep(0.01)
    raise AssertionError(f"run {run_id} did not settle within {timeout}s")


def _start_native_run(
    tmp_path: Path,
    message: str,
    handler_body: str,
) -> tuple[Any, Any, list[dict[str, Any]], Any]:
    db_path = tmp_path / "index" / "zhifan.sqlite3"
    database_module.init_database(db_path)
    store = build_store(db_path)
    catalog = build_default_catalog()
    captured: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            content=handler_body.encode("utf-8"),
        )

    profile = default_profile(
        base_url="http://offline.invalid/v1",
        protocol="openai-compatible",
        credential_ref=f"{CREDENTIAL_REF_PREFIX}profile-test",
        capabilities=frozenset({"tools"}),
    )
    services, _store, _clock = make_services(
        store=store,
        db_path=db_path,
        profile=profile,
        catalog=catalog,
    )
    transport = httpx.MockTransport(handler)
    runtime = NativePythonRuntime(
        providers=_OfflineCredentials(),
        catalog=catalog,
        context=services.context,
        http_client=lambda timeout: httpx.Client(
            transport=transport, timeout=timeout
        ),
    )
    services.runtimes.register(runtime)
    record = start_conversation_run(
        services=services,
        adapter=runtime,
        conversation_id=None,
        user_input=message,
        teaching_mode="guided",
        learning=_material_learning(),
    )
    settled = _wait_terminal(services, record.id)
    bodies = [
        json.loads(request.content.decode("utf-8")) for request in captured
    ]
    return services, settled, bodies, record


@pytest.mark.parametrize(
    ("message", "reply", "expected_markers", "forbidden_markers"),
    [
        (
            "先暂停一下",
            "好，先暂停。需要时再继续。",
            ("本轮只读", "本轮停止推进：不追问、不出题"),
            ("只问这一个问题",),
        ),
        (
            "别直接告诉我答案，给个提示",
            "先看第一步的输入条件。",
            ("本轮干预：提示", "本轮仅给提示"),
            ("本轮先直接给出答案或建议",),
        ),
        (
            "这一步直接告诉我",
            "答案是先确定解析链路。",
            ("本轮干预：讲解", "本轮先直接给出答案或建议"),
            ("本轮干预：独立尝试",),
        ),
        (
            "答案先捂着，写完再挑错",
            "好，你先写，写完我再看。",
            ("本轮干预：独立尝试", "本轮先由学习者自己尝试"),
            ("本轮先直接给出答案或建议",),
        ),
        (
            "他说：“直接告诉我答案”，但我想自己试试。",
            "好，你自己先试。",
            ("本轮干预：独立尝试",),
            ("本轮先直接给出答案或建议",),
        ),
        (
            "先暂停一下，算了，还是给个提示吧。",
            "先看第一步的条件。",
            ("本轮干预：提示", "本轮仅给提示"),
            ("本轮只读",),
        ),
        (
            "刚才说不做题，现在考我一道",
            "好，来一道。",
            ("本轮干预：未预设",),
            ("本轮只读",),
        ),
        (
            "不是不做题，来一道",
            "好，来一道。",
            ("本轮干预：未预设",),
            ("本轮只读",),
        ),
        (
            "我不能不暂停",
            "好的，继续。",
            ("本轮干预：未预设",),
            ("本轮只读",),
        ),
    ],
)
def test_l2_visible_reply_and_prompt_control_through_real_run_entry(
    tmp_path: Path,
    message: str,
    reply: str,
    expected_markers: tuple[str, ...],
    forbidden_markers: tuple[str, ...],
) -> None:
    services, settled, bodies, record = _start_native_run(
        tmp_path, message, _sse_text(reply)
    )
    assert settled.state == "completed", settled.error_message
    assert bodies, "the native runtime sent no prompt"
    request_body = bodies[0]
    assert request_body["messages"][0]["content"] == prompt_owner.build_system_prompt()
    user_prompt = request_body["messages"][1]["content"]
    assert user_prompt.count(message) == 1
    for marker in expected_markers:
        assert marker in user_prompt, (message, marker)
    for marker in forbidden_markers:
        assert marker not in user_prompt, (message, marker)
    history = services.conversations.history_for_prompt(record.conversation_id)
    assistant = [row for row in history.messages if row["role"] == "assistant"]
    assert assistant
    assert assistant[-1]["content"] == reply
    tools = {
        item["function"]["name"] for item in request_body.get("tools", [])
    }
    if message in {"先暂停一下", "这一步直接告诉我"}:
        assert tools == {
            "document_read_unit",
            "attempt_search",
            "attempt_detail",
        }
        assert tools.isdisjoint(
            {name.replace(".", "_") for name in PRACTICE_WRITE_TOOLS}
        )


def test_l2_stop_turn_rejects_scripted_tool_action_and_writes_nothing(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "index" / "zhifan.sqlite3"
    database_module.init_database(db_path)
    store = build_store(db_path)
    catalog = build_default_catalog()
    captured: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            content=_sse_tool_call(
                "artifact_create",
                {
                    "title": "暂停时生成的题",
                    "blocks": [],
                    "practiceQuestion": {
                        "type": "open_discussion",
                        "stem": "不应该被创建的题",
                    },
                },
            ).encode("utf-8"),
        )

    profile = default_profile(
        base_url="http://offline.invalid/v1",
        protocol="openai-compatible",
        credential_ref=f"{CREDENTIAL_REF_PREFIX}profile-test",
        capabilities=frozenset({"tools"}),
    )
    services, _store, _clock = make_services(
        store=store,
        db_path=db_path,
        profile=profile,
        catalog=catalog,
    )
    transport = httpx.MockTransport(handler)
    runtime = NativePythonRuntime(
        providers=_OfflineCredentials(),
        catalog=catalog,
        context=services.context,
        http_client=lambda timeout: httpx.Client(
            transport=transport, timeout=timeout
        ),
    )
    services.runtimes.register(runtime)
    record = start_conversation_run(
        services=services,
        adapter=runtime,
        conversation_id=None,
        user_input="先暂停一下",
        teaching_mode="guided",
        learning=_material_learning(),
    )
    settled = _wait_terminal(services, record.id)
    assert settled.state == "failed"
    assert settled.error_code == "TOOL_NOT_ALLOWED"
    assert captured
    body = json.loads(captured[0].content.decode("utf-8"))
    exposed = {item["function"]["name"] for item in body.get("tools", [])}
    assert exposed == {
        "document_read_unit",
        "attempt_search",
        "attempt_detail",
    }
    assert exposed.isdisjoint(
        {name.replace(".", "_") for name in PRACTICE_WRITE_TOOLS}
    )
    events = list(store.list_events(record.id))
    tool_results = [event for event in events if str(event.type) == "tool_result"]
    assert tool_results
    assert any(
        event.payload.get("tool") == "artifact_create"
        and event.payload.get("ok") is False
        for event in tool_results
    )
    decisions = {
        decision["tool"]: decision
        for decision in settled.config["toolPolicy"]["decisions"]
    }
    for name in PRACTICE_WRITE_TOOLS:
        assert decisions[name]["allowed"] is False, name
    with sqlite3.connect(db_path) as conn:
        for table in ("artifacts", "questions", "notes"):
            count = conn.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0]
            assert count == 0, table
