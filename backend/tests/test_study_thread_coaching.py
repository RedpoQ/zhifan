"""Model assistance for a thread can use a bounded draft and produces advisory text."""

from __future__ import annotations

import json

import pytest

from app.services import model_call_record, study_thread_coaching
from app.services.llm_client import LLMResponseError


def _question_reply(prompt: str) -> str:
    """The structured reply a model sends for a new-condition question (#782).

    ``status=question`` is what makes the reply a question at all: the caller
    persists the prompt only when the model declares it produced one.
    """

    return json.dumps(
        {"status": "question", "prompt": prompt, "basis": "explainer"},
        ensure_ascii=False,
    )


def _stub_pack_client(monkeypatch, client) -> None:
    """The pack asks ``client_for_attempt``: the seam that decides streaming (#1231)."""
    monkeypatch.setattr(
        study_thread_coaching, "client_for_attempt", lambda **_kwargs: (client, "fixture")
    )


class RecordingClient:
    def __init__(self, output: str) -> None:
        self.output = output
        self.question = ""
        self.sent: dict = {}

    def answer_with_context(self, *, question: str, context: str, **kwargs) -> str:
        self.question = question
        self.sent = json.loads(context)
        return self.output


def test_generated_new_condition_uses_only_bounded_thread_fields(monkeypatch) -> None:
    client = RecordingClient(_question_reply("  换一张图，解释这次观察能支持什么结论。  "))
    monkeypatch.setattr(
        study_thread_coaching, "require_client", lambda **_kwargs: (client, "fixture")
    )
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


def _recording_require_client(monkeypatch, client) -> list[str | None]:
    """Capture the upstream session the coaching call asks the client for."""
    seen: list[str | None] = []

    def _require_client(conversation_id: str | None = None):
        seen.append(conversation_id)
        return client, "fixture"

    monkeypatch.setattr(study_thread_coaching, "require_client", _require_client)
    return seen


def test_the_new_condition_question_follows_the_thread_conversation(monkeypatch) -> None:
    """#520: a direct call inside a conversation uses that conversation's session.

    The DSH run path pins the same conversation id, so this shares the run's one
    gateway session instead of opening a second one beside it.
    """
    client = RecordingClient(_question_reply("换一张图，解释这次观察能支持什么结论。"))
    seen = _recording_require_client(monkeypatch, client)

    study_thread_coaching.generate_challenge_prompt(
        {
            "thread": {
                "id": "thread-1",
                "conversationId": "conversation-42",
                "problemStatement": "讲清图表",
            }
        }
    )

    assert seen == ["conversation-42"]


def test_a_thread_without_a_conversation_keeps_the_process_wide_session(monkeypatch) -> None:
    client = RecordingClient(_question_reply("换一张图。"))
    seen = _recording_require_client(monkeypatch, client)

    study_thread_coaching.generate_challenge_prompt(
        {"thread": {"id": "thread-1", "conversationId": None, "problemStatement": "讲清图表"}}
    )

    assert seen == [None]


def test_commentary_returns_attributed_text_and_rejects_blank_reply(monkeypatch) -> None:
    client = RecordingClient("请给出支持结论的证据。")
    monkeypatch.setattr(
        study_thread_coaching, "require_client", lambda **_kwargs: (client, "fixture")
    )
    params = {"prompt_body": "讲清图 3", "answer_text": "图 3 中有相关趋势", "hint_used": True}
    assert study_thread_coaching.comment_on_response(**params) == (client.output, "fixture")
    assert client.sent == {"prompt": params["prompt_body"], "answer": params["answer_text"], "hintUsed": True}
    client.output = "  "
    with pytest.raises(LLMResponseError):
        study_thread_coaching.comment_on_response(**params)


def test_commentary_prompt_allows_feedback_without_a_next_step_and_honors_stop(
    monkeypatch,
) -> None:
    """#744: the direct commentary request is the behavior contract itself.

    A review may stop at one verifiable point; it must not force the model to
    append a follow-up question, and an explicit learner stop is respected. The
    reply shape is plain prose, so a comment without any question or next step
    must be accepted as-is.
    """
    client = RecordingClient("你把第二步的边界条件写成了严格大于；原文是大于等于。")
    monkeypatch.setattr(
        study_thread_coaching, "require_client", lambda **_kwargs: (client, "fixture")
    )

    body, provider = study_thread_coaching.comment_on_response(
        prompt_body="比较 > 和 >= 的边界",
        answer_text="第二步用严格大于即可。",
        hint_used=False,
    )

    assert (body, provider) == (client.output, "fixture")
    assert "给出一个下一步追问" not in client.question
    assert "只指出一个" in client.question
    assert "到这里结束" in client.question
    assert "不强制" in client.question
    assert "讲完就停" in client.question
    assert "不要再安排下一步" in client.question
    assert "不宣告掌握或通过" in client.question


# 真实模型（opencode-go/deepseek-v4.1-flash，2026-12-04）会按自己的习惯返回
# {"title":…, "questions":[{kind, question, options}]}，而不是 items/prompt。
# 出题因此 503 MODEL_GENERATION_FAILED。形状不同不代表内容不可用：这些别名
# 指向同一份数据，所以解析器接受它们，而不是把整次出题判死。
def test_parse_structured_pack_accepts_questions_and_question_aliases() -> None:
    reply = json.dumps(
        {
            "title": "三次握手随堂练习",
            "questions": [
                {
                    "kind": "true_false",
                    "question": "三次握手同步的是双方初始序列号与收发能力。",
                    "options": [
                        {"key": "true", "label": "正确", "explanation": "资料原文。", "isCorrect": True},
                        {"key": "false", "label": "错误", "explanation": "与资料矛盾。", "isCorrect": False},
                    ],
                },
                {
                    "kind": "single_choice",
                    "question": "省掉第三次握手时，被动方无法确认什么？",
                    "options": [
                        {"key": "A", "label": "自己的 ISN 是否被确认", "explanation": "资料原文。", "isCorrect": True},
                        {"key": "B", "label": "网络是否可达", "explanation": "不是这一步的内容。", "isCorrect": False},
                    ],
                },
            ],
        },
        ensure_ascii=False,
    )

    parsed = study_thread_coaching.parse_structured_pack(reply)

    assert parsed["hint"] == ""
    assert [item["prompt"] for item in parsed["items"]] == [
        "三次握手同步的是双方初始序列号与收发能力。",
        "省掉第三次握手时，被动方无法确认什么？",
    ]
    assert parsed["items"][1]["options"][0]["key"] == "A"


def test_parse_structured_pack_accepts_multiple_correct_options() -> None:
    """A multiple choice keeps its own correct-count rule, not the single one."""

    reply = json.dumps(
        {
            "hint": "",
            "items": [
                {
                    "kind": "multiple_choice",
                    "prompt": "哪些步骤属于三次握手？",
                    "options": [
                        {"key": "A", "label": "SYN", "isCorrect": True, "explanation": "第一步。"},
                        {"key": "B", "label": "SYN-ACK", "isCorrect": True, "explanation": "第二步。"},
                        {"key": "C", "label": "断链", "isCorrect": False, "explanation": "不是握手。"},
                    ],
                }
            ],
        },
        ensure_ascii=False,
    )

    parsed = study_thread_coaching.parse_structured_pack(reply)

    [item] = parsed["items"]
    assert item["kind"] == "multiple_choice"
    assert [option["key"] for option in item["options"] if option["isCorrect"]] == [
        "A",
        "B",
    ]


def test_parse_structured_pack_refuses_a_single_answer_multiple_choice() -> None:
    reply = json.dumps(
        {
            "hint": "",
            "items": [
                {
                    "kind": "multiple_choice",
                    "prompt": "哪些步骤属于三次握手？",
                    "options": [
                        {"key": "A", "label": "SYN", "isCorrect": True, "explanation": "第一步。"},
                        {"key": "B", "label": "断链", "isCorrect": False, "explanation": "不是握手。"},
                    ],
                }
            ],
        },
        ensure_ascii=False,
    )

    with pytest.raises(LLMResponseError) as excinfo:
        study_thread_coaching.parse_structured_pack(reply)

    assert "多选题至少需要两个正确答案" in str(excinfo.value)


def test_parse_structured_pack_accepts_a_short_answer_without_options() -> None:
    """The reference is the item's standard; there is no option set to judge."""

    reply = json.dumps(
        {
            "hint": "",
            "items": [
                {
                    "kind": "short_answer",
                    "prompt": "用自己的话说明三次握手为什么不安全。",
                    "answer": "没有证书校验时，中间人可以冒充双方。",
                    "noteTakeaway": "握手本身不提供身份验证。",
                }
            ],
        },
        ensure_ascii=False,
    )

    parsed = study_thread_coaching.parse_structured_pack(reply)

    [item] = parsed["items"]
    assert item == {
        "kind": "short_answer",
        "prompt": "用自己的话说明三次握手为什么不安全。",
        "answer": "没有证书校验时，中间人可以冒充双方。",
        "noteTakeaway": "握手本身不提供身份验证。",
    }
    assert "options" not in item


def test_parse_structured_pack_refuses_a_short_answer_without_reference() -> None:
    reply = json.dumps(
        {
            "hint": "",
            "items": [
                {
                    "kind": "short_answer",
                    "prompt": "用自己的话说明三次握手为什么不安全。",
                    "answer": "   ",
                }
            ],
        },
        ensure_ascii=False,
    )

    with pytest.raises(LLMResponseError) as excinfo:
        study_thread_coaching.parse_structured_pack(reply)

    assert "参考要点" in str(excinfo.value)


def test_the_pack_prompt_renders_the_composition_owners_bounds(monkeypatch) -> None:
    """One owner for kinds and item bounds: the prompt only renders them."""

    from app.services import study_thread_pack_items as pack_items

    client = RecordingClient(
        json.dumps(
            {
                "hint": "",
                "items": [
                    {
                        "kind": "true_false",
                        "prompt": "三次握手同步双方 ISN。",
                        "options": [
                            {"key": "true", "label": "正确", "explanation": "资料。", "isCorrect": True},
                            {"key": "false", "label": "错误", "explanation": "资料。", "isCorrect": False},
                        ],
                    },
                    {
                        "kind": "single_choice",
                        "prompt": "省掉第三次握手缺什么确认？",
                        "options": [
                            {"key": "A", "label": "自己的 ISN", "explanation": "资料。", "isCorrect": True},
                            {"key": "B", "label": "对端可达", "explanation": "资料。", "isCorrect": False},
                        ],
                    },
                ],
            },
            ensure_ascii=False,
        )
    )
    captured: dict[str, str] = {}

    def answer_with_context(*, question: str, context: str, **kwargs) -> str:
        captured["question"] = question
        return client.output

    client.answer_with_context = answer_with_context
    _stub_pack_client(monkeypatch, client)

    study_thread_coaching.generate_structured_pack(
        {"task": "理解三次握手", "sourceText": "资料正文", "noteDraft": ""}
    )

    question = captured["question"]
    assert f"{pack_items.MIN_PACK_ITEMS}~{pack_items.MAX_PACK_ITEMS} 道题" in question
    for kind in pack_items.PACK_KINDS:
        assert f'kind="{kind}"' in question


def test_pack_kind_label_and_rule_tables_cover_the_admitted_kinds() -> None:
    """题型的准入清单与两张提示词查表必须是同一组 key。

    `PACK_KINDS` 是准入的唯一清单，`_PACK_KIND_LABELS` / `_PACK_KIND_RULES` 是提示词
    用的两张查表。新增一种题型时只改准入清单也能「通过」：出题提示词要么在拼装时
    `KeyError`，要么静默少一段说明——两种都不会让别的用例变红。所以这里直接比集合。
    """

    from app.services import study_thread_pack_items as pack_items

    admitted = set(pack_items.PACK_KINDS)
    assert set(study_thread_coaching._PACK_KIND_LABELS) == admitted
    assert set(study_thread_coaching._PACK_KIND_RULES) == admitted
    assert set(pack_items.JUDGED_PACK_KINDS) <= admitted
    for kind in admitted:
        assert study_thread_coaching._PACK_KIND_LABELS[kind].strip()
        assert study_thread_coaching._PACK_KIND_RULES[kind].strip()


def test_generated_pack_asks_for_a_literal_shape_example(monkeypatch) -> None:
    """提示词必须给出字面示例：只说 items/prompt 时模型会换成自己的形状。"""

    client = RecordingClient(
        json.dumps(
            {
                "hint": "先想 B 的确认清单。",
                "items": [
                    {
                        "kind": "true_false",
                        "prompt": "三次握手同步双方 ISN。",
                        "options": [
                            {"key": "true", "label": "正确", "explanation": "资料。", "isCorrect": True},
                            {"key": "false", "label": "错误", "explanation": "资料。", "isCorrect": False},
                        ],
                    },
                    {
                        "kind": "single_choice",
                        "prompt": "省掉第三次握手缺什么确认？",
                        "options": [
                            {"key": "A", "label": "自己的 ISN", "explanation": "资料。", "isCorrect": True},
                            {"key": "B", "label": "对端可达", "explanation": "资料。", "isCorrect": False},
                        ],
                    },
                ],
            },
            ensure_ascii=False,
        )
    )
    captured: dict[str, str] = {}

    def answer_with_context(*, question: str, context: str, **kwargs) -> str:
        captured["question"] = question
        captured["context"] = context
        return client.output

    client.answer_with_context = answer_with_context  # type: ignore[method-assign]
    _stub_pack_client(monkeypatch, client)

    study_thread_coaching.generate_structured_pack(
        {"task": "理解三次握手", "sourceText": "资料正文", "noteDraft": ""}
    )

    assert '"items"' in captured["question"]
    assert '"kind":"true_false"' in captured["question"].replace(" ", "")


def test_pack_retry_feedback_extends_the_requirements_not_the_context(monkeypatch) -> None:
    """#449: a rejected reply's rule travels back as an instruction.

    The context is declared to the model as study material rather than as an
    instruction, so feedback placed there would itself be ignored.
    """
    client = RecordingClient(
        json.dumps(
            {
                "hint": "先想确认清单。",
                "items": [
                    {
                        "kind": "true_false",
                        "prompt": "三次握手同步双方 ISN。",
                        "options": [
                            {"key": "true", "label": "正确", "explanation": "资料。", "isCorrect": True},
                            {"key": "false", "label": "错误", "explanation": "资料。", "isCorrect": False},
                        ],
                    }
                ],
            },
            ensure_ascii=False,
        )
    )
    prompts: list[str] = []

    def answer_with_context(*, question: str, context: str, **kwargs) -> str:
        prompts.append(question)
        client.sent = json.loads(context)
        return client.output

    client.answer_with_context = answer_with_context  # type: ignore[method-assign]
    _stub_pack_client(monkeypatch, client)
    snapshot = {"task": "理解三次握手", "sourceText": "资料正文", "noteDraft": ""}
    feedback = "上一次返回的题包违反了这条规则：题面必须自包含。"

    study_thread_coaching.generate_structured_pack(snapshot)
    study_thread_coaching.generate_structured_pack(snapshot, retry_feedback=feedback)

    first, retried = prompts
    assert feedback not in first
    assert feedback in retried
    # The retry only inserts the rule sentence; every other requirement stands.
    assert retried.replace(f"{feedback}\n", "") == first
    assert feedback not in str(client.sent.values())


def test_pack_generation_asks_for_its_own_budget(monkeypatch) -> None:
    """#449 CLI run: a real pack call hit the client default and 503'd.

    The pack is one structured answer for three questions with an explanation on
    every option. With the generic 30 s timeout / small completion budget the
    gateway answered nothing in time and the user saw
    ``MODEL_GENERATION_FAILED (details.reason=LLMRequestError)``. The call
    carries its action's row (``model_budget.PRACTICE_PACK``), which is where the
    room is declared since #527 -- not a pair of numbers at the call site.
    """
    from app.services import model_budget
    from app.services import study_thread_coaching as coaching

    seen: dict = {}

    class _Client:
        def answer_with_context(self, *, question: str, context: str, **kwargs) -> str:
            seen.update(kwargs)
            return '{"hint": "", "items": []}'

    monkeypatch.setattr(coaching, "client_for_attempt", lambda **_kwargs: (_Client(), "test"))

    try:
        coaching.generate_structured_pack(
            {
                "task": "三次握手",
                "sourceText": "材料",
                "noteDraft": "",
                "requestedFocus": None,
            },
            focus_hint=None,
        )
    except Exception:  # noqa: BLE001 - the budget is captured before parsing
        pass

    assert seen.get("budget") is model_budget.PRACTICE_PACK
    assert model_budget.PRACTICE_PACK.max_tokens >= 4000
    assert model_budget.PRACTICE_PACK.timeout_seconds >= 120


CORRECTION_CONTEXT = {
    "consecutiveWrong": 1,
    "transferBindable": True,
    "itemId": "question-transfer-demo-item",
    "questionId": "question-transfer-demo",
}


def _correction_transfer_reply(prompt: str) -> str:
    return json.dumps(
        {
            "status": "correction",
            "cause": "把最长的边当成了直角边。",
            "correction": "先确认 10 是斜边，再验证 6² + 8² = 10²。",
            "approach": "direct",
            "transfer": {
                "kind": "single_choice",
                "prompt": prompt,
                "options": [
                    {
                        "key": "A",
                        "label": "锐角三角形",
                        "isCorrect": True,
                        "explanation": "7² < 5² + 6²，最大角是锐角。",
                    },
                    {
                        "key": "B",
                        "label": "直角三角形",
                        "isCorrect": False,
                        "explanation": "7² ≠ 5² + 6²，不满足勾股定理。",
                    },
                ],
            },
        },
        ensure_ascii=False,
    )


def test_correction_prompt_states_the_transfer_admission_rules(monkeypatch) -> None:
    client = RecordingClient(_correction_transfer_reply("三边为 5、6、7 时，判断它是什么三角形。"))
    monkeypatch.setattr(
        study_thread_coaching, "require_client", lambda **_kwargs: (client, "fixture")
    )

    body, provider = study_thread_coaching.comment_on_response(
        prompt_body="三边为 6、8、10 的三角形是什么形状？",
        answer_text="直角三角形。",
        hint_used=False,
        correction=CORRECTION_CONTEXT,
    )

    assert provider == "fixture"
    assert json.loads(body)["transfer"]["questionId"] == "question-transfer-demo"
    assert "请选择/下列/选项/哪一项" in client.question
    assert "选项 key 用 A/B/C/D" in client.question
    assert client.question.count("且恰好一个 isCorrect=true") == 2
    assert "至少两个 isCorrect=true" in client.question
    assert "不超过 600 字" in client.question
    assert "不超过 900 字" in client.question


def test_banned_transfer_stem_is_rejected_with_its_own_position(monkeypatch) -> None:
    banned = "三边为 5、6、7，下列关于它形状的选项正确的是："
    client = RecordingClient(_correction_transfer_reply(banned))
    monkeypatch.setattr(
        study_thread_coaching, "require_client", lambda **_kwargs: (client, "fixture")
    )

    with pytest.raises(LLMResponseError) as excinfo:
        study_thread_coaching.comment_on_response(
            prompt_body="三边为 6、8、10 的三角形是什么形状？",
            answer_text="直角三角形。",
            hint_used=False,
            correction=CORRECTION_CONTEXT,
        )

    assert excinfo.value.position == model_call_record.POSITION_CORRECTION_TRANSFER
    assert excinfo.value.rule == model_call_record.RULE_TRANSFER_STEM_NOT_INDEPENDENT
    assert "自包含" in str(excinfo.value)


def test_correction_rejections_carry_their_stop_position(monkeypatch) -> None:
    cases = [
        (
            {"status": "correction", "cause": "", "correction": "x", "approach": "direct", "transfer": None},
            model_call_record.POSITION_CORRECTION_CAUSE,
            model_call_record.RULE_CORRECTION_CAUSE_INVALID,
        ),
        (
            {"status": "correction", "cause": "x", "correction": "x", "approach": "contrast", "transfer": None},
            model_call_record.POSITION_CORRECTION_APPROACH,
            model_call_record.RULE_CORRECTION_APPROACH_MISMATCH,
        ),
        (
            {"status": "correction", "cause": "x", "correction": "x", "approach": "direct", "transfer": None},
            model_call_record.POSITION_CORRECTION_TRANSFER,
            model_call_record.RULE_TRANSFER_MISSING,
        ),
    ]
    for payload, position, rule in cases:
        client = RecordingClient(json.dumps(payload, ensure_ascii=False))
        monkeypatch.setattr(
            study_thread_coaching,
            "require_client",
            lambda **_kwargs: (client, "fixture"),
        )
        with pytest.raises(LLMResponseError) as excinfo:
            study_thread_coaching.comment_on_response(
                prompt_body="三边为 6、8、10 的三角形是什么形状？",
                answer_text="直角三角形。",
                hint_used=False,
                correction=CORRECTION_CONTEXT,
            )
        assert excinfo.value.position == position
        assert excinfo.value.rule == rule


def test_transfer_admission_rules_are_distinguishable(monkeypatch) -> None:
    two_correct = {
        "status": "correction",
        "cause": "漏了前提。",
        "correction": "先确认前提。",
        "approach": "direct",
        "transfer": {
            "kind": "single_choice",
            "prompt": "三边为 5、6、7 时，它是什么三角形？",
            "options": [
                {"key": "A", "label": "锐角三角形", "isCorrect": True, "explanation": "5²+6²>7²。"},
                {"key": "B", "label": "直角三角形", "isCorrect": True, "explanation": "错误标注。"},
            ],
        },
    }
    duplicate_key = {
        "status": "correction",
        "cause": "漏了前提。",
        "correction": "先确认前提。",
        "approach": "direct",
        "transfer": {
            "kind": "single_choice",
            "prompt": "三边为 5、6、7 时，它是什么三角形？",
            "options": [
                {"key": "A", "label": "锐角三角形", "isCorrect": True, "explanation": "5²+6²>7²。"},
                {"key": "A", "label": "直角三角形", "isCorrect": False, "explanation": "重复的 key。"},
            ],
        },
    }
    cases = [
        (two_correct, model_call_record.RULE_TRANSFER_SINGLE_CHOICE_CORRECT_COUNT),
        (duplicate_key, model_call_record.RULE_TRANSFER_OPTION_KEY_DUPLICATE),
    ]
    seen = set()
    for payload, rule in cases:
        client = RecordingClient(json.dumps(payload, ensure_ascii=False))
        monkeypatch.setattr(
            study_thread_coaching,
            "require_client",
            lambda **_kwargs: (client, "fixture"),
        )
        with pytest.raises(LLMResponseError) as excinfo:
            study_thread_coaching.comment_on_response(
                prompt_body="三边为 6、8、10 的三角形是什么形状？",
                answer_text="直角三角形。",
                hint_used=False,
                correction=CORRECTION_CONTEXT,
            )
        assert excinfo.value.position == model_call_record.POSITION_CORRECTION_TRANSFER
        assert excinfo.value.rule == rule
        seen.add(excinfo.value.rule)
    assert len(seen) == 2
