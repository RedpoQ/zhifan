"""The demo contract between the model and the trusted templates (#435).

The model answers with declarative JSON only; this module owns what that JSON is
allowed to say. Two shapes exist and the model must pick one:

* ``steps`` — a paging panel (pure definitions, or a two-definition comparison);
* ``mechanism`` — participants + timed messages + per-participant state, i.e.
  content that actually has a process (时序 / 状态迁移 / 协议交互 / 参数影响 /
  逐行执行). The judgement lives in ``DEMO_CONTRACT_PROMPT``, not in code: the
  shape is the model's call, stated with a literal example so it has something
  concrete to imitate.

Every bound is enforced here, before anything is rendered: participant ids are
also DOM id suffixes, ``states[].after`` must point at a real message index, and
``values`` keys must be known participants. A ``mechanism`` answer that violates
the contract is *degraded* (:func:`parse_demo` returns the ``steps`` shape plus a
stable reason code) — the user's demo request is never turned into a 502; only a
response with no usable steps at all is a hard invalid response, in the service.

No imports from ``app.services``: this module is the shape and nothing else, so
it can be read (and tested) without the explainer service or a database.
"""
from __future__ import annotations

import re
from typing import Any, Mapping

#: The two demo shapes the model must choose between (#435). ``steps`` is the
#: paging panel for pure definitions; ``mechanism`` is a message/state diagram
#: for content that actually has a process (时序 / 状态迁移 / 协议交互 / 参数影响 /
#: 逐行执行). The judgement lives in the prompt; this module only enforces the
#: bounded shape and degrades an unrenderable mechanism to steps.
DEMO_SHAPE_STEPS = "steps"
DEMO_SHAPE_MECHANISM = "mechanism"
DEMO_SHAPES = (DEMO_SHAPE_STEPS, DEMO_SHAPE_MECHANISM)

#: Mechanism bounds. Deliberately small: a diagram the user can follow, and a
#: template whose geometry is a pure function of the data.
_MIN_PARTICIPANTS = 2
_MAX_PARTICIPANTS = 4
_MIN_MESSAGES = 2
_MAX_MESSAGES = 8
_MAX_STATES = 8
_MAX_VERDICTS = 4
_PARTICIPANT_NAME_LENGTH = 24
_PARTICIPANT_SUB_LENGTH = 32
_MESSAGE_LABEL_LENGTH = 60
_MESSAGE_NOTE_LENGTH = 160
_STATE_VALUE_LENGTH = 20
_VERDICT_TEXT_LENGTH = 240
VERDICT_TONES = ("ok", "warn")
#: A participant id is also the DOM id suffix of its state row, so it is
#: restricted to characters that cannot leave the attribute or the selector.
_PARTICIPANT_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,16}$")


#: The shared demo contract (#435). The judgement — which shape the content
#: needs — belongs to the model, so it is stated in the prompt with a literal
#: example instead of being guessed in code. Both prompts carry it, because a
#: no-material explanation has exactly the same requirement.
DEMO_CONTRACT_PROMPT = (
    ' "demo": {"shape": "steps"} 或 '
    '{"shape": "mechanism", "participants": [...], "messages": [...], '
    '"states": [...], "verdicts": [...]}。'
    "demo 必须给出 shape（二选一）：内容涉及时序、状态迁移、协议交互、参数影响或逐行执行，必须用 mechanism；"
    "只是解释术语、或只是辨析两条定义，用 steps，不要为了凑图硬造参与者。"
    "complexity 为 static_card 时 demo.shape 用 steps。"
    "mechanism 示例（三次握手）："
    '{"shape": "mechanism",'
    ' "participants": [{"id": "client", "name": "客户端", "sub": "发起连接"}, '
    '{"id": "server", "name": "服务端", "sub": "被动打开"}],'
    ' "messages": [{"from": "client", "to": "server", "label": "SYN seq=x", '
    '"note": "客户端选初始序列号"}, '
    '{"from": "server", "to": "client", "label": "SYN+ACK seq=y ack=x+1"}, '
    '{"from": "client", "to": "server", "label": "ACK ack=y+1"}],'
    ' "states": [{"after": 1, "values": {"client": "SYN_SENT", "server": "SYN_RCVD"}}, '
    '{"after": 3, "values": {"client": "ESTABLISHED", "server": "ESTABLISHED"}}],'
    ' "verdicts": [{"after": 0, "text": "握手要同步初始序列号并确认双向可收发", "tone": "ok"}, '
    '{"after": 3, "text": "三步完成，双向通道才可用", "tone": "warn"}]}。'
    "mechanism 边界：participants 2..4 个（id 用字母、数字、下划线或短横线，<=16 个字符；name<=24；sub<=32）；"
    "messages 2..8 条（from/to 必须是参与者 id；label<=60；note<=160）；"
    "states 1..8 条（after 是「前 after 条报文之后」，取 1..报文条数；values 的键必须是参与者 id，值<=20 字）；"
    "verdicts 0..4 条（after 取 0..报文条数，0 是起点说明；text<=240；tone 只能是 ok 或 warn）。"
)


def _bounded_text(value: Any, limit: int) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("text")
    return value.strip()[:limit]


class MechanismInvalid(Exception):
    """A mechanism demo the trusted template cannot draw, with a stable code.

    ``code`` names the offending field group (``participants`` / ``messages`` /
    ``states`` / ``verdicts``) so the degrade reason is greppable in the log and
    in the response body instead of being a sentence the model wrote.
    """

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _parse_participants(demo: Mapping[str, Any]) -> list[dict[str, str]]:
    participants = demo.get("participants")
    if not isinstance(participants, list) or not (
        _MIN_PARTICIPANTS <= len(participants) <= _MAX_PARTICIPANTS
    ):
        raise MechanismInvalid("participants")
    clean: list[dict[str, str]] = []
    for item in participants:
        if not isinstance(item, Mapping):
            raise MechanismInvalid("participants")
        participant_id = item.get("id")
        if not isinstance(participant_id, str) or not _PARTICIPANT_ID_RE.match(participant_id):
            raise MechanismInvalid("participants")
        try:
            name = _bounded_text(item.get("name"), _PARTICIPANT_NAME_LENGTH)
        except ValueError as exc:
            raise MechanismInvalid("participants") from exc
        entry = {"id": participant_id, "name": name}
        sub = item.get("sub")
        if sub is not None:
            if not isinstance(sub, str):
                raise MechanismInvalid("participants")
            if sub.strip():
                entry["sub"] = sub.strip()[:_PARTICIPANT_SUB_LENGTH]
        clean.append(entry)
    if len({entry["id"] for entry in clean}) != len(clean):
        raise MechanismInvalid("participants")
    return clean


def _parse_messages(
    demo: Mapping[str, Any], participant_ids: set[str]
) -> list[dict[str, str]]:
    messages = demo.get("messages")
    if not isinstance(messages, list) or not (
        _MIN_MESSAGES <= len(messages) <= _MAX_MESSAGES
    ):
        raise MechanismInvalid("messages")
    clean: list[dict[str, str]] = []
    for item in messages:
        if not isinstance(item, Mapping):
            raise MechanismInvalid("messages")
        sender = item.get("from")
        recipient = item.get("to")
        if sender not in participant_ids or recipient not in participant_ids:
            raise MechanismInvalid("messages")
        try:
            label = _bounded_text(item.get("label"), _MESSAGE_LABEL_LENGTH)
        except ValueError as exc:
            raise MechanismInvalid("messages") from exc
        entry = {"from": sender, "to": recipient, "label": label}
        note = item.get("note")
        if note is not None:
            if not isinstance(note, str):
                raise MechanismInvalid("messages")
            if note.strip():
                entry["note"] = note.strip()[:_MESSAGE_NOTE_LENGTH]
        clean.append(entry)
    return clean


def _parse_states(
    demo: Mapping[str, Any], participant_ids: set[str], message_count: int
) -> list[dict[str, Any]]:
    """``states[].after = k`` means "after the first k messages"; k is bounded."""
    states = demo.get("states")
    if not isinstance(states, list) or not (1 <= len(states) <= _MAX_STATES):
        raise MechanismInvalid("states")
    clean: list[dict[str, Any]] = []
    for item in states:
        if not isinstance(item, Mapping):
            raise MechanismInvalid("states")
        after = item.get("after")
        if (
            isinstance(after, bool)
            or not isinstance(after, int)
            or not (1 <= after <= message_count)
        ):
            raise MechanismInvalid("states")
        values = item.get("values")
        if not isinstance(values, Mapping):
            raise MechanismInvalid("states")
        clean_values: dict[str, str] = {}
        for key, value in values.items():
            if key not in participant_ids:
                raise MechanismInvalid("states")
            try:
                clean_values[key] = _bounded_text(value, _STATE_VALUE_LENGTH)
            except ValueError as exc:
                raise MechanismInvalid("states") from exc
        clean.append({"after": after, "values": clean_values})
    clean.sort(key=lambda entry: entry["after"])
    return clean


def _parse_verdicts(demo: Mapping[str, Any], message_count: int) -> list[dict[str, Any]]:
    """Optional one-line judgements; ``after = 0`` is the starting statement."""
    verdicts = demo.get("verdicts")
    if verdicts is None:
        return []
    if not isinstance(verdicts, list) or len(verdicts) > _MAX_VERDICTS:
        raise MechanismInvalid("verdicts")
    clean: list[dict[str, Any]] = []
    for item in verdicts:
        if not isinstance(item, Mapping):
            raise MechanismInvalid("verdicts")
        after = item.get("after")
        if (
            isinstance(after, bool)
            or not isinstance(after, int)
            or not (0 <= after <= message_count)
        ):
            raise MechanismInvalid("verdicts")
        try:
            text = _bounded_text(item.get("text"), _VERDICT_TEXT_LENGTH)
        except ValueError as exc:
            raise MechanismInvalid("verdicts") from exc
        tone = item.get("tone")
        if tone not in VERDICT_TONES:
            raise MechanismInvalid("verdicts")
        clean.append({"after": after, "text": text, "tone": tone})
    clean.sort(key=lambda entry: entry["after"])
    return clean


def parse_mechanism_demo(demo: Mapping[str, Any]) -> dict[str, Any]:
    """The validated mechanism demo, or ``MechanismInvalid`` with a code.

    Every bound is checked here, before the template sees the data: the SVG is a
    pure function of this shape, so an out-of-range ``after`` or an unknown
    participant id cannot reach the renderer at all.
    """
    participants = _parse_participants(demo)
    participant_ids = {participant["id"] for participant in participants}
    messages = _parse_messages(demo, participant_ids)
    return {
        "participants": participants,
        "messages": messages,
        "states": _parse_states(demo, participant_ids, len(messages)),
        "verdicts": _parse_verdicts(demo, len(messages)),
    }


def parse_demo(raw_demo: Any) -> tuple[dict[str, Any] | None, str, str | None]:
    """``(demo, shape, fallback_reason)`` for one model response.

    A missing or unknown ``shape`` is the steps panel: that is what every
    explainer stored before #435 is, so an older model answer keeps working. A
    ``mechanism`` answer the template cannot draw **degrades** to steps with a
    reason instead of failing the user's request; only a response with no usable
    steps at all stays an ``INVALID_MODEL_RESPONSE``.
    """
    shape = raw_demo.get("shape") if isinstance(raw_demo, Mapping) else None
    if shape != DEMO_SHAPE_MECHANISM:
        return None, DEMO_SHAPE_STEPS, None
    try:
        return parse_mechanism_demo(raw_demo), DEMO_SHAPE_MECHANISM, None
    except MechanismInvalid as exc:
        return None, DEMO_SHAPE_STEPS, f"mechanism:{exc.code}"
