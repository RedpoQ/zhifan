"""W3 #10: a generated pack normalizes into one frozen, unique-label shape.

The property plan named "the existing ``test_study_thread_pack*`` module" as this
property's home. There is no such file:

    git log --all --diff-filter=A --name-only -- 'backend/tests/*pack*'

lists ``test_pack_card_identity_migration``, ``test_practice_pack_delivery``,
``test_study_thread_practice_pack`` and ``test_windows_portable_packaging_contract``
- no ``test_study_thread_pack*`` name has ever existed. ``test_study_thread_practice_pack``
is the pack *delivery* integration module: it drives generation, receipts, submit
and FSRS through the database and never calls ``normalize_pack`` directly. So the
property lives in its own ``test_study_thread_pack*`` module, next to the pack
domain the plan points at, rather than in the #537 option-label regression module
that happened to own the label rule this property also exercises.

The generator is one fixed seed, no new dependency: the suite already runs plain
pytest, and a seeded loop is reproducible. There is no shrinking, so every failure
message carries the seed and the whole case.
"""

from __future__ import annotations

import copy
import random

from app.services.study_thread_common import StudyThreadError
from app.services.study_thread_pack_items import (
    MAX_PACK_OPTION_LABEL_CHARS,
    normalize_pack,
)

PROPERTY_SEED = 20261211

LABEL_POOL = (
    "甲导致乙",
    "乙导致甲",
    "两个变量同时变化",
    "两个变量是先后关系",
    "依赖方向从外层指向内层",
    "答案 正确",
    "答案  正确",
    "图 3 的箭头从甲指向乙",
)

PROMPT_POOL = (
    "图 3 展示的因果方向是甲到乙。",
    "依赖方向只能从外层指向内层。",
    "两个变量在同一时刻发生变化。",
    "适配层被删除后领域层仍然可以编译。",
)


def _fail(property_name: str, case: object) -> None:
    raise AssertionError(
        f"property {property_name} violated · seed={PROPERTY_SEED} · case={case!r}"
    )


def _generated_pack(rng: random.Random, case_index: int) -> dict:
    """1 judgment item plus 1-2 single-choice items, labels drawn at random."""

    hint = rng.choice(("", "抓住一句核心：依赖方向只能从外层指向内层。"))
    labels = rng.sample(LABEL_POOL, 4)
    items = [
        {
            "kind": "true_false",
            "prompt": rng.choice(PROMPT_POOL),
            "options": [
                {
                    "key": "true",
                    "label": rng.choice(labels),
                    "isCorrect": True,
                    "explanation": "与资料一致。",
                },
                {
                    "key": "false",
                    "label": rng.choice(labels),
                    "isCorrect": False,
                    "explanation": "与资料的结论相反。",
                },
            ],
            "noteTakeaway": rng.choice((None, "两件事有先后关系，不是同时发生。")),
        }
    ]
    for _ in range(rng.randint(1, 2)):
        size = rng.randint(2, 4)
        option_labels = rng.sample(labels, size)
        options = [
            {
                "key": chr(ord("A") + index),
                "label": label,
                "isCorrect": index == 0,
                "explanation": "图中箭头给出了方向。",
            }
            for index, label in enumerate(option_labels)
        ]
        items.append(
            {
                "kind": "single_choice",
                "prompt": rng.choice(PROMPT_POOL),
                "options": options,
                "noteTakeaway": None,
            }
        )
    return {
        "packId": f"practice-pack-prop-{case_index}",
        "threadId": f"thread-prop-{case_index}",
        "unitId": f"unit-prop-{case_index}",
        "hint": hint,
        "items": items,
    }


def _generated_packs(count: int = 24) -> list[dict]:
    rng = random.Random(PROPERTY_SEED)
    return [_generated_pack(rng, case_index) for case_index in range(1, count + 1)]


def _normalize_generated(pack: dict) -> dict:
    return normalize_pack(
        pack_id=pack["packId"],
        thread_id=pack["threadId"],
        unit_id=pack["unitId"],
        raw=pack,
    )


def _raw_pack(*, single_labels: tuple[str, str] = ("甲导致乙", "乙导致甲")) -> dict:
    """The smallest pack ``normalize_pack`` accepts: one judgment + one choice."""

    return {
        "hint": " 先回想图 3 的因果链。 ",
        "items": [
            {
                "kind": "true_false",
                "prompt": "图 3 中两个变量同时变化。",
                "options": [
                    {
                        "key": "true",
                        "label": "正确",
                        "isCorrect": False,
                        "explanation": "两个变量是先后关系，不是同时变化。",
                    },
                    {
                        "key": "false",
                        "label": "错误",
                        "isCorrect": True,
                        "explanation": "图中两个变量确实不是同时变化。",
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
                        "label": single_labels[0],
                        "isCorrect": True,
                        "explanation": "图中箭头从甲指向乙。",
                    },
                    {
                        "key": "B",
                        "label": single_labels[1],
                        "isCorrect": False,
                        "explanation": "箭头方向相反。",
                    },
                ],
                "noteTakeaway": None,
            },
        ],
    }


def _normalize(raw: dict) -> dict:
    return normalize_pack(
        pack_id="practice-pack-w3-10",
        thread_id="thread-w3-10",
        unit_id="unit-w3-10",
        raw=raw,
    )


def test_a_normalized_pack_stores_unique_labels_and_stable_ids() -> None:
    """Success means unique keys and labels, ids derived from the pack id only."""

    for pack in _generated_packs():
        frozen = _normalize_generated(pack)

        identity = (frozen["packId"], frozen["threadId"], frozen["unitId"])
        if identity != (pack["packId"], pack["threadId"], pack["unitId"]):
            _fail("identity is kept", {"pack": pack, "frozen": frozen})
        if frozen["hint"] != pack["hint"].strip():
            _fail("the hint is frozen stripped", {"pack": pack, "frozen": frozen})

        kinds = [item["kind"] for item in frozen["items"]]
        if kinds[0] != "true_false" or kinds[1:] not in (["single_choice"], ["single_choice"] * 2):
            _fail("one judgment item, then one or two single-choice items", {"frozen": frozen})

        for position, item in enumerate(frozen["items"], start=1):
            if item["itemId"] != f"{pack['packId']}-item-{position}":
                _fail("item ids come from the pack id", {"frozen": frozen})
            if item["questionId"] != f"{pack['packId']}-q-{position}":
                _fail("question ids come from the pack id", {"frozen": frozen})
            keys = [option["key"] for option in item["options"]]
            labels = [option["label"] for option in item["options"]]
            if len(set(keys)) != len(keys):
                _fail("option keys are unique", {"item": item})
            if len(set(labels)) != len(labels):
                _fail("stored labels are unique", {"item": item})
            if sum(1 for option in item["options"] if option["isCorrect"]) != 1:
                _fail("exactly one option is correct", {"item": item})
            if item["kind"] == "true_false":
                if sorted(keys) != ["false", "true"]:
                    _fail("a judgment item keeps true/false keys", {"item": item})
                by_key = {option["key"]: option["label"] for option in item["options"]}
                if by_key != {"true": "正确", "false": "错误"}:
                    _fail("a judgment label is forced by its key", {"item": item})


def test_normalizing_its_own_output_keeps_ids_and_labels() -> None:
    """``normalize_pack`` is idempotent: replaying a frozen pack changes nothing."""

    for pack in _generated_packs(count=12):
        frozen = _normalize_generated(pack)
        replayed = normalize_pack(
            pack_id=frozen["packId"],
            thread_id=frozen["threadId"],
            unit_id=frozen["unitId"],
            raw=copy.deepcopy(frozen),
        )
        if replayed != frozen:
            _fail("a frozen pack normalizes to itself", {"pack": pack, "replayed": replayed})


def test_labels_that_collide_only_after_truncation_are_refused() -> None:
    """The label rule reads the label as stored, i.e. after truncation."""

    boundary = MAX_PACK_OPTION_LABEL_CHARS
    shared = "甲" * boundary
    try:
        _normalize(_raw_pack(single_labels=(shared + "乙", shared + "丙")))
    except StudyThreadError as error:
        if "label 不能重复" not in str(error):
            _fail("a truncation collision is refused by name", {"message": str(error)})
    else:
        _fail(
            "labels that collide only after truncation are refused",
            {"boundary": boundary, "labels": [shared + "乙", shared + "丙"]},
        )

    almost = "甲" * (boundary - 1)
    frozen = _normalize(_raw_pack(single_labels=(almost + "乙", almost + "丙")))
    stored = [option["label"] for option in frozen["items"][1]["options"]]
    if len(set(stored)) != 2:
        _fail("labels that differ inside the bound stay distinct", {"stored": stored})
    if any(len(label) > boundary for label in stored):
        _fail("a stored label is never longer than the bound", {"stored": stored})


def test_choice_wording_rule_and_validation_name_every_rejected_term() -> None:
    from app.models.question_delivery import CHOICE_LANGUAGE_TERMS
    from app.services import study_thread_prompt_rules

    raw = _raw_pack()
    raw["items"][1]["prompt"] = "关于 TCP 的建连与关闭，哪些说法成立？"
    try:
        _normalize(raw)
    except StudyThreadError as error:
        message = str(error)
    else:
        raise AssertionError("a stem with choice wording must be refused")
    for term in CHOICE_LANGUAGE_TERMS:
        assert term in message
        assert term in study_thread_prompt_rules.INDEPENDENT_STEM_RULE
