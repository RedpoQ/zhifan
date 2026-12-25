"""The demo contract between the model and the trusted templates.

The model answers with declarative JSON only; this module owns what that JSON is
allowed to say. Three shapes exist and the model must pick one:

* ``steps`` — a paging panel (pure definitions, or a two-definition comparison);
* ``mechanism`` — participants + timed messages + per-participant state, i.e.
  content that actually has a process (时序 / 状态迁移 / 协议交互 / 逐行执行);
* ``param`` — a parameter family plus its ranges: the reader drags a
  coefficient and the curve, the vertex, the axis of symmetry, the discriminant
  and the roots are recomputed together. The model picks the family and the
  ranges *only*; every derived number is computed by
  :mod:`app.services.explainer_param_demo`, never by the model.

The judgement lives in ``DEMO_CONTRACT_PROMPT``, not in code: the shape is the
model's call, stated with a literal example so it has something concrete to
imitate.

Every bound is enforced here, before anything is rendered: participant ids are
also DOM id suffixes, ``states[].after`` must point at a real message index, and
``values`` keys must be known participants; a param answer must name a family we
can actually compute, must supply exactly that family's parameters, and every
range must be finite and ordered. A ``mechanism`` or ``param`` answer that
violates the contract is *degraded* (:func:`parse_demo` returns the ``steps``
shape plus a stable reason code) — the user's demo request is never turned into a
502; only a response with no usable steps at all is a hard invalid response, in
the service.

No imports from ``app.services``: this module is the shape and nothing else, so
it can be read (and tested) without the explainer service or a database.
"""
from __future__ import annotations

import math
import re
from collections.abc import Mapping
from typing import Any

#: The three demo shapes the model must choose between. ``steps`` is
#: the paging panel for pure definitions; ``mechanism`` is a message/state
#: diagram for content that actually has a process (时序 / 状态迁移 / 协议交互 /
#: 逐行执行); ``param`` is the slider-driven function family, where the model
#: names the family and the ranges and everything else is computed by us. The
#: judgement lives in the prompt; this module only enforces the bounded shape and
#: degrades an unrenderable demo to steps.
DEMO_SHAPE_STEPS = "steps"
DEMO_SHAPE_MECHANISM = "mechanism"
DEMO_SHAPE_PARAM = "param"
DEMO_SHAPE_PROCESS = "process"
DEMO_SHAPE_TRACE = "trace"
DEMO_SHAPE_RELATION = "relation"
DEMO_SHAPE_VECTOR = "vector"
DEMO_SHAPE_TREE = "tree"
DEMO_SHAPE_SVG = "svg"
DEMO_SHAPES = (
    DEMO_SHAPE_STEPS,
    DEMO_SHAPE_MECHANISM,
    DEMO_SHAPE_PARAM,
    DEMO_SHAPE_PROCESS,
    DEMO_SHAPE_TRACE,
    DEMO_SHAPE_RELATION,
    DEMO_SHAPE_VECTOR,
    DEMO_SHAPE_TREE,
    DEMO_SHAPE_SVG,
)
DEMO_HTML_SHAPES = (
    DEMO_SHAPE_MECHANISM,
    DEMO_SHAPE_PARAM,
    DEMO_SHAPE_PROCESS,
    DEMO_SHAPE_TRACE,
    DEMO_SHAPE_RELATION,
    DEMO_SHAPE_VECTOR,
    DEMO_SHAPE_TREE,
    DEMO_SHAPE_SVG,
)

#: The shape capabilities a stored row records. A row written by a build that
#: could only paging (1) or only paging + messages (2) carries no marker, so an
#: explicit "转为可交互演示" regenerates it once instead of serving the older
#: shape forever — which is exactly the complaint that prompted the marker.
DEMO_CAPABILITY_VERSION = 6

#: Mechanism bounds. Deliberately small: a diagram the user can follow, and a
#: template whose geometry is a pure function of the data.
_MIN_PARTICIPANTS = 2
_MAX_PARTICIPANTS = 5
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


#: The shared demo contract. The judgement — which shape the content
#: needs — belongs to the model, so it is stated in the prompt with a literal
#: example instead of being guessed in code. Both prompts carry it, because a
#: no-material explanation has exactly the same requirement.
DEMO_CONTRACT_PROMPT = (
    ' "demo": {"shape": "steps"} 或 '
    '{"shape": "mechanism", "participants": [...], "messages": [...], '
    '"states": [...], "verdicts": [...]} 或 '
    '{"shape": "param", "family": "quadratic", "params": [...], '
    '"readouts": [...], "domain": {...}}。'
    "demo 必须给出 shape（三选一）：数学、函数、几何或物理量随参数变化，要让读者拖参数看图像和派生量一起变，必须用 param；"
    "内容涉及时序、状态迁移、协议交互或逐行执行，必须用 mechanism；"
    "只是解释术语、或只是辨析两条定义，用 steps，不要为了凑图硬造参与者。"
    "complexity 为 static_card 时 demo.shape 用 steps。"
    "param 示例（二次函数顶点式 y = a(x−h)² + k。只给 family 和参数范围，不要自己算顶点、对称轴、判别式或根，它们由页面按公式实时算）："
    '{"shape": "param", "family": "quadratic",'
    ' "params": [{"id": "a", "label": "a", "min": -3, "max": 3, "step": 0.1, "value": 1},'
    ' {"id": "h", "label": "h", "min": -5, "max": 5, "step": 0.1, "value": 0},'
    ' {"id": "k", "label": "k", "min": -5, "max": 5, "step": 0.1, "value": 0}],'
    ' "readouts": ["vertex", "axis", "discriminant", "roots", "yIntercept"],'
    ' "domain": {"xMin": -8, "xMax": 8, "yMin": -8, "yMax": 8}}。'
    "param 边界：family 目前只支持 quadratic；params 2..4 个，quadratic 必须正好给 id 为 a、h、k 的三项"
    "（id 小写字母开头、<=8 个字符；label<=12）；min<max，step 在 0.01..100 之间，value 在 [min,max] 内；"
    "readouts 从 vertex、axis、roots、discriminant、yIntercept 里选 1..5 个；"
    "domain 的 xMin<xMax、yMin<yMax，四个值都<=1000。"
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
    "mechanism 边界：participants 2..5 个（id 用字母、数字、下划线或短横线，<=16 个字符；name<=24；sub<=32）；"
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


#: Param bounds. Small on purpose: a reader can follow three sliders, and
#: the arithmetic for a family is ours, so a family we cannot compute is refused
#: rather than guessed.
_MIN_PARAMS = 2
_MAX_PARAMS = 4
_PARAM_LABEL_LENGTH = 12
_PARAM_MAGNITUDE = 1000.0
_PARAM_STEP_LIMIT = 100.0
#: A step below this rounds to ``0`` in the rendered ``input[type=range]``.
_MIN_PARAM_STEP = 0.01
_PARAM_ID_RE = re.compile(r"^[a-z][a-z0-9_]{0,7}$")

#: Every readout the param page can show, in the order it is shown when the model
#: does not choose. Which ones exist is fixed here so a typo cannot remove one.
PARAM_READOUTS = ("vertex", "axis", "discriminant", "roots", "yIntercept")

#: The parameters each family is computed from, in drawing order. A family that
#: is not here has no implementation, so naming it is an invalid demo.
FAMILY_PARAM_IDS: Mapping[str, tuple[str, ...]] = {"quadratic": ("a", "h", "k")}
DEFAULT_PARAM_DOMAIN = {"xMin": -8.0, "xMax": 8.0, "yMin": -8.0, "yMax": 8.0}


class ParamInvalid(Exception):
    """A param demo the trusted template cannot draw, with a stable code.

    ``code`` names the offending field group (``family`` / ``params`` /
    ``readouts`` / ``domain``), so a degraded page says ``param:params`` in the
    log and in the response instead of a sentence the model wrote.
    """

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _param_number(value: Any, code: str, limit: float = _PARAM_MAGNITUDE) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ParamInvalid(code)
    number = float(value)
    if not math.isfinite(number) or abs(number) > limit:
        raise ParamInvalid(code)
    return number


def _parse_family(demo: Mapping[str, Any]) -> str:
    family = demo.get("family")
    if not isinstance(family, str) or family not in FAMILY_PARAM_IDS:
        raise ParamInvalid("family")
    return family


def _parse_params(demo: Mapping[str, Any], family: str) -> list[dict[str, Any]]:
    """Exactly the family's parameters, in the family's order.

    Order is the family's, not the model's: the same answer must produce the same
    bytes, and the sliders must always read a, h, k.
    """
    raw = demo.get("params")
    if not isinstance(raw, list) or not (_MIN_PARAMS <= len(raw) <= _MAX_PARAMS):
        raise ParamInvalid("params")
    by_id: dict[str, dict[str, Any]] = {}
    for item in raw:
        if not isinstance(item, Mapping):
            raise ParamInvalid("params")
        param_id = item.get("id")
        if not isinstance(param_id, str) or not _PARAM_ID_RE.match(param_id):
            raise ParamInvalid("params")
        if param_id in by_id:
            raise ParamInvalid("params")
        low = _param_number(item.get("min"), "params")
        high = _param_number(item.get("max"), "params")
        step = _param_number(item.get("step"), "params", limit=_PARAM_STEP_LIMIT)
        value = _param_number(item.get("value"), "params")
        # The page renders a slider from these three strings, so a step finer
        # than the 2 decimals a reading shows would round to 0 and break the
        # control. The bound is the template's, not a preference.
        if not (low < high) or not (_MIN_PARAM_STEP <= step) or not (low <= value <= high):
            raise ParamInvalid("params")
        label = item.get("label", param_id)
        if not isinstance(label, str) or not label.strip():
            raise ParamInvalid("params")
        by_id[param_id] = {
            "id": param_id,
            "label": label.strip()[:_PARAM_LABEL_LENGTH],
            "min": low,
            "max": high,
            "step": step,
            "value": value,
        }
    required = FAMILY_PARAM_IDS[family]
    if set(by_id) != set(required):
        raise ParamInvalid("params")
    return [by_id[param_id] for param_id in required]


def _parse_readouts(demo: Mapping[str, Any]) -> list[str]:
    raw = demo.get("readouts")
    if raw is None:
        return list(PARAM_READOUTS)
    if not isinstance(raw, list) or not (1 <= len(raw) <= len(PARAM_READOUTS)):
        raise ParamInvalid("readouts")
    chosen: list[str] = []
    for key in raw:
        if key not in PARAM_READOUTS or key in chosen:
            raise ParamInvalid("readouts")
        chosen.append(key)
    return chosen


def _parse_domain(demo: Mapping[str, Any]) -> dict[str, float]:
    raw = demo.get("domain")
    if raw is None:
        return dict(DEFAULT_PARAM_DOMAIN)
    if not isinstance(raw, Mapping):
        raise ParamInvalid("domain")
    domain = {key: _param_number(raw.get(key), "domain") for key in DEFAULT_PARAM_DOMAIN}
    if not (domain["xMin"] < domain["xMax"]) or not (domain["yMin"] < domain["yMax"]):
        raise ParamInvalid("domain")
    return domain


def _require_representative_start(family: str, params: list[dict[str, Any]]) -> None:
    """The page must open on a real member of the family, not on its degenerate one.

    ``a = 0`` stays a legal *slider position*: the frozen script says "这不是二次
    函数" there, and dragging across zero is the point of the control. But a page
    whose first paint is already degenerate teaches nothing, so the model's
    default must be a genuine quadratic.
    """
    if family != "quadratic":  # pragma: no cover - one implemented family
        return
    for param in params:
        if param["id"] == "a" and abs(param["value"]) <= 1e-9:
            raise ParamInvalid("params")


def parse_param_demo(demo: Mapping[str, Any]) -> dict[str, Any]:
    """The validated param demo, or ``ParamInvalid`` with a code.

    The renderer's geometry and the derived numbers are pure functions of this
    shape, so an uncomputable family or a reversed range cannot reach the
    template at all. The *values* the page starts with come from here, the ones
    it shows while dragging are recomputed in the browser.
    """
    family = _parse_family(demo)
    params = _parse_params(demo, family)
    _require_representative_start(family, params)
    return {
        "family": family,
        "params": params,
        "readouts": _parse_readouts(demo),
        "domain": _parse_domain(demo),
    }


def parse_demo(raw_demo: Any) -> tuple[dict[str, Any] | None, str, str | None]:
    """``(demo, shape, fallback_reason)`` for one model response.

    A missing or unknown ``shape`` is the steps panel: that is what every
    explainer stored before shape versioning existed is, so an older model answer
    keeps working. A
    ``mechanism`` or ``param`` answer the template cannot draw **degrades** to
    steps with a reason instead of failing the user's request; only a response
    with no usable steps at all stays an ``INVALID_MODEL_RESPONSE``. A shape
    that names one of the generic scene kinds (or anything else) in the demo
    slot is recorded as ``demo:unknown-shape`` rather than silently stepping.
    """
    if raw_demo is not None and not isinstance(raw_demo, Mapping):
        return None, DEMO_SHAPE_STEPS, "demo:unknown-shape"
    shape = raw_demo.get("shape") if isinstance(raw_demo, Mapping) else None
    if shape == DEMO_SHAPE_MECHANISM:
        try:
            return parse_mechanism_demo(raw_demo), DEMO_SHAPE_MECHANISM, None
        except MechanismInvalid as exc:
            return None, DEMO_SHAPE_STEPS, f"mechanism:{exc.code}"
    if shape == DEMO_SHAPE_PARAM:
        try:
            return parse_param_demo(raw_demo), DEMO_SHAPE_PARAM, None
        except ParamInvalid as exc:
            return None, DEMO_SHAPE_STEPS, f"param:{exc.code}"
    if shape is None or shape == DEMO_SHAPE_STEPS:
        return None, DEMO_SHAPE_STEPS, None
    return None, DEMO_SHAPE_STEPS, "demo:unknown-shape"


def validate_data_demo(data: Mapping[str, Any]) -> None:
    """The demo a stored data node declares must still satisfy the contract.

    This is the second gate: the iframe reads its numbers out of that node, so a
    node that no longer parses would draw a figure nobody validated.
    """
    shape = data.get("shape")
    demo = data.get("demo")
    if not isinstance(demo, Mapping):
        raise ValueError(f"explainer-data 缺少 {shape} 的 demo。")
    try:
        if shape == DEMO_SHAPE_MECHANISM:
            parse_mechanism_demo(demo)
        else:
            parse_param_demo(demo)
    except (MechanismInvalid, ParamInvalid) as exc:
        raise ValueError(f"explainer-data 的 {shape} 演示不合法：{exc.code}") from exc


def read_demo_fields(document: Any) -> dict[str, Any]:
    """What a stored document records about its demo, tolerant of older rows.

    ``shape`` is ``None`` for a row stored before shape versioning existed (no
    ``demoShape``) and ``version`` is ``None`` for a row stored before the
    capability marker
    existed; both are what makes an explicit request regenerate such a row once
    rather than serving its old shape forever.
    """
    fields: dict[str, Any] = {
        "shape": None,
        "family": None,
        "version": None,
        "fallbackReason": None,
    }
    if not isinstance(document, Mapping):
        return fields
    shape = document.get("demoShape")
    fields["shape"] = shape if shape in DEMO_SHAPES else None
    family = document.get("demoFamily")
    if isinstance(family, str) and family in FAMILY_PARAM_IDS:
        fields["family"] = family
    version = document.get("demoShapeVersion")
    if isinstance(version, int) and not isinstance(version, bool):
        fields["version"] = version
    reason = document.get("demoFallbackReason")
    if isinstance(reason, str) and reason:
        fields["fallbackReason"] = reason
    return fields


def validate_demo_fields(
    document: Mapping[str, Any], *, complexity: str, has_html: bool
) -> dict[str, Any]:
    """Strict version of :func:`read_demo_fields`, for persistence.

    A shape the renderer cannot draw, a family without its implementation, a
    version that is not a positive integer, or a message/parameter demo on a row
    with no iframe are all refused before the row is written — a stored row must
    never claim an interactivity it does not have.
    """
    shape = document.get("demoShape")
    if shape is not None and shape not in DEMO_SHAPES:
        raise ValueError("demoShape 必须是已知的演示形态。")
    family = document.get("demoFamily")
    if family is not None and (family not in FAMILY_PARAM_IDS or shape != DEMO_SHAPE_PARAM):
        raise ValueError("demoFamily 只能随 param 演示出现，且必须是已实现的 family。")
    if shape == DEMO_SHAPE_PARAM and family is None:
        raise ValueError("param 演示必须记录 family。")
    version = document.get("demoShapeVersion")
    if version is not None and (
        isinstance(version, bool) or not isinstance(version, int) or version < 1
    ):
        raise ValueError("demoShapeVersion 必须是正整数。")
    reason = document.get("demoFallbackReason")
    if reason is not None and (not isinstance(reason, str) or not reason):
        raise ValueError("demoFallbackReason 必须是非空字符串。")
    if shape in DEMO_HTML_SHAPES and (complexity != "interactive" or not has_html):
        raise ValueError(f"{shape} 演示必须是 interactive 且带 html。")
    return read_demo_fields(document)
