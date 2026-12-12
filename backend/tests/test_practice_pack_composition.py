"""The practice pack's composition contract after W4 opened the type mix.

The rule that used to be "one judgment plus one or two single choices" is now
"2–4 items of four kinds, as long as every item keeps a standard the app can
check". These tests pin the two halves of that sentence:

* **what is admitted** — a multiple-choice item needs at least two correct
  options and one wrong one, a short answer needs a frozen reference, and a pack
  of prose alone is refused because nothing in it measures anything;
* **what admission buys** — a multiple-choice submission is judged by the
  existing closed-option owner (no model call, no second rule), and a short
  answer is recorded as *unjudged*: no weakness, no review schedule, and the
  reference only appears in the receipt.

Every case here fails if the composition floor is loosened again, if
``short_answer`` starts producing a verdict, or if an unjudged item starts
scheduling a review.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.services import (
    fsrs_card_service,
    release_projection_service,
    study_thread_service,
)
from app.services.study_thread_common import StudyThreadError
from app.storage import database
from tests.test_study_thread_practice_pack import (
    _conn,
    _create_thread,
    _seed_source,
    db_path,
)

MULTIPLE_CHOICE_ITEM = {
    "kind": "multiple_choice",
    "prompt": "图 3 里哪些关系在原文中有依据？",
    "options": [
        {"key": "A", "label": "甲先于乙", "isCorrect": True, "explanation": "原文写甲先发生。"},
        {"key": "B", "label": "乙影响甲", "isCorrect": False, "explanation": "箭头方向相反。"},
        {"key": "C", "label": "两者有因果关系", "isCorrect": True, "explanation": "原文给出因果链。"},
        {"key": "D", "label": "两者完全无关", "isCorrect": False, "explanation": "原文给出关系。"},
    ],
    "noteTakeaway": "选择有依据的关系，不要选方向相反的。",
}

SHORT_ANSWER_ITEM = {
    "kind": "short_answer",
    "prompt": "用自己的话说明图 3 的因果链为什么不能颠倒。",
    "answer": "因为甲先发生，乙是结果；颠倒顺序就没有原文依据了。",
    "noteTakeaway": "因果链的顺序来自原文的先后关系。",
}

SINGLE_CHOICE_ITEM = {
    "kind": "single_choice",
    "prompt": "图 3 的箭头指向哪一边？",
    "options": [
        {"key": "A", "label": "从甲到乙", "isCorrect": True, "explanation": "箭头从甲出发。"},
        {"key": "B", "label": "从乙到甲", "isCorrect": False, "explanation": "箭头方向相反。"},
    ],
}


def _generate(
    db_path: Path,
    thread_id: str,
    monkeypatch: pytest.MonkeyPatch,
    items: list[dict],
) -> dict:
    pack = {"hint": "", "items": json.loads(json.dumps(items))}

    def fake(snapshot, *, focus_hint=None, retry_feedback=None, conversation_id=None):
        return pack

    monkeypatch.setattr(study_thread_service, "_pack_model_generation", fake)
    return study_thread_service.generate_structured_practice_pack(
        thread_id, db_path=db_path
    )


def _composition_refused(
    db_path: Path, monkeypatch: pytest.MonkeyPatch, items: list[dict]
) -> str:
    """The rule the pack broke, taken from the error the pack pipeline raises.

    The retry policy turns two identical violations into its own sentence, and
    carries the violated rule verbatim in ``details['rule']``; the rule text is
    what these cases are about.
    """
    source = _seed_source(db_path)
    thread = _create_thread(db_path, source=source)
    with pytest.raises(StudyThreadError) as excinfo:
        _generate(db_path, thread["id"], monkeypatch, items)
    assert excinfo.value.code == "MODEL_GENERATION_FAILED"
    return str(excinfo.value.details["rule"])


def test_multiple_choice_and_short_answer_are_admitted(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = _seed_source(db_path)
    thread = _create_thread(db_path, source=source)

    generated = _generate(
        db_path,
        thread["id"],
        monkeypatch,
        [SINGLE_CHOICE_ITEM, MULTIPLE_CHOICE_ITEM, SHORT_ANSWER_ITEM],
    )

    kinds = [item["kind"] for item in generated["pack"]["items"]]
    assert kinds == ["single_choice", "multiple_choice", "short_answer"]
    with _conn(db_path) as conn:
        rows = {
            row["id"]: row
            for row in conn.execute(
                "SELECT id, type, interaction_mode FROM questions"
            ).fetchall()
        }
        short_id = generated["pack"]["items"][2]["questionId"]
        multiple_id = generated["pack"]["items"][1]["questionId"]
        assert rows[multiple_id]["type"] == "multiple_choice"
        assert rows[multiple_id]["interaction_mode"] == "multiple_choice"
        assert rows[short_id]["type"] == "open_discussion"


def test_delivered_pack_withholds_short_answer_reference(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = _seed_source(db_path)
    thread = _create_thread(db_path, source=source)
    _generate(
        db_path, thread["id"], monkeypatch, [SINGLE_CHOICE_ITEM, SHORT_ANSWER_ITEM]
    )

    delivered = study_thread_service.get_practice_pack(thread["id"], db_path=db_path)
    serialized = json.dumps(delivered, ensure_ascii=False)

    assert SHORT_ANSWER_ITEM["answer"] not in serialized
    assert "answer" not in delivered["pack"]["items"][1]
    assert delivered["pack"]["items"][1]["options"] == []


def test_multiple_choice_is_judged_from_its_own_option_set(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = _seed_source(db_path)
    thread = _create_thread(db_path, source=source)
    _generate(db_path, thread["id"], monkeypatch, [MULTIPLE_CHOICE_ITEM, SINGLE_CHOICE_ITEM])
    item = study_thread_service.get_practice_pack(thread["id"], db_path=db_path)["pack"][
        "items"
    ][0]

    correct = study_thread_service.submit_practice_pack_item(
        thread["id"],
        item["itemId"],
        db_path=db_path,
        idempotency_key="mc-1",
        selected_keys=["C", "A"],
    )
    assert correct["result"] == "correct"
    assert correct["selectedKeys"] == ["C", "A"]
    assert correct["correctKeys"] == ["A", "C"]
    assert correct["correctLabel"] == "甲先于乙\n两者有因果关系"
    assert correct["selectedLabel"] == "两者有因果关系\n甲先于乙"
    assert correct["judged"] is True
    assert correct["review"] is None
    assert correct["weaknessItemId"] is None


def test_multiple_choice_missing_one_correct_option_is_wrong(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = _seed_source(db_path)
    thread = _create_thread(db_path, source=source)
    _generate(db_path, thread["id"], monkeypatch, [MULTIPLE_CHOICE_ITEM, SINGLE_CHOICE_ITEM])
    item = study_thread_service.get_practice_pack(thread["id"], db_path=db_path)["pack"][
        "items"
    ][0]

    wrong = study_thread_service.submit_practice_pack_item(
        thread["id"],
        item["itemId"],
        db_path=db_path,
        idempotency_key="mc-2",
        selected_keys=["A"],
    )

    assert wrong["result"] == "wrong"
    assert wrong["wrongOrHint"] is True
    assert wrong["weaknessItemId"]
    assert wrong["review"]["scheduled"] is True
    card = fsrs_card_service.get_card(
        release_projection_service.practice_card_id(learning_unit_id="unit-1"),
        db_path=db_path,
    )
    assert card is not None


def test_short_answer_is_recorded_without_a_verdict_or_schedule(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = _seed_source(db_path)
    thread = _create_thread(db_path, source=source)
    _generate(db_path, thread["id"], monkeypatch, [SINGLE_CHOICE_ITEM, SHORT_ANSWER_ITEM])
    item = study_thread_service.get_practice_pack(thread["id"], db_path=db_path)["pack"][
        "items"
    ][1]

    result = study_thread_service.submit_practice_pack_item(
        thread["id"],
        item["itemId"],
        db_path=db_path,
        idempotency_key="sa-1",
        text="因为甲先发生，乙是结果",
    )

    assert result["result"] == "unknown"
    assert result["judged"] is False
    assert result["answerText"] == "因为甲先发生，乙是结果"
    assert result["expectedAnswer"] == SHORT_ANSWER_ITEM["answer"]
    assert result["selectedKeys"] == []
    assert result["correctKeys"] == []
    assert result["wrongOrHint"] is False
    assert result["review"] is None
    assert result["weaknessItemId"] is None
    with _conn(db_path) as conn:
        assert (
            conn.execute("SELECT COUNT(*) FROM weakness_items").fetchone()[0] == 0
        )
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM fsrs_cards WHERE learning_unit_id = 'unit-1'"
            ).fetchone()[0]
            == 0
        )


def test_a_hint_on_a_short_answer_stays_a_hint(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Shown hint, no hint-dependency evidence: nothing was measured to assist."""
    source = _seed_source(db_path)
    thread = _create_thread(db_path, source=source)
    _generate(db_path, thread["id"], monkeypatch, [SINGLE_CHOICE_ITEM, SHORT_ANSWER_ITEM])
    item = study_thread_service.get_practice_pack(thread["id"], db_path=db_path)["pack"][
        "items"
    ][1]

    result = study_thread_service.submit_practice_pack_item(
        thread["id"],
        item["itemId"],
        db_path=db_path,
        idempotency_key="sa-hint",
        text="因为甲先发生，乙是结果",
        hint_used=True,
    )

    assert result["hintUsed"] is True
    assert result["weaknessItemId"] is None
    with _conn(db_path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM weakness_items").fetchone()[0] == 0


def test_short_answer_rejects_an_option_selection(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = _seed_source(db_path)
    thread = _create_thread(db_path, source=source)
    _generate(db_path, thread["id"], monkeypatch, [SINGLE_CHOICE_ITEM, SHORT_ANSWER_ITEM])
    item = study_thread_service.get_practice_pack(thread["id"], db_path=db_path)["pack"][
        "items"
    ][1]

    with pytest.raises(StudyThreadError) as excinfo:
        study_thread_service.submit_practice_pack_item(
            thread["id"],
            item["itemId"],
            db_path=db_path,
            idempotency_key="sa-2",
            selected_keys=["A"],
        )
    assert excinfo.value.code == "INVALID_RESPONSE"


def test_practice_pack_api_carries_both_submission_shapes_and_reads_them_back(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The HTTP contract accepts the new shapes and the GET returns them as saved.

    ``SubmitPracticePackItemRequest`` is the boundary for both submissions: a
    multiple choice sends ``selectedKeys``, a short answer sends ``text``. The
    persisted readback is the evidence that the receipt, not a client-side guess,
    is what the UI and the coach review read.
    """

    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from app.api.study_threads import router

    monkeypatch.setattr(database, "get_default_database_path", lambda: db_path)
    source = _seed_source(db_path)
    thread = _create_thread(db_path, source=source)
    monkeypatch.setattr(
        study_thread_service,
        "_pack_model_generation",
        lambda snapshot, *, focus_hint=None, retry_feedback=None, conversation_id=None: {
            "hint": "",
            "items": json.loads(
                json.dumps([MULTIPLE_CHOICE_ITEM, SHORT_ANSWER_ITEM])
            ),
        },
    )

    app = FastAPI()
    app.include_router(router, prefix="/api")
    api = TestClient(app)

    generated = api.post(f"/api/study-threads/{thread['id']}/practice-pack", json={})
    assert generated.status_code == 200, generated.text
    items = generated.json()["pack"]["items"]
    multiple = next(item for item in items if item["kind"] == "multiple_choice")
    short = next(item for item in items if item["kind"] == "short_answer")

    judged = api.post(
        f"/api/study-threads/{thread['id']}/practice-pack/items/{multiple['itemId']}/submit",
        json={"idempotencyKey": "http-mc", "selectedKeys": ["C", "A"]},
    )
    assert judged.status_code == 200, judged.text
    judged_body = judged.json()
    assert judged_body["result"] == "correct"
    assert judged_body["judged"] is True
    assert judged_body["selectedKeys"] == ["C", "A"]
    assert judged_body["correctKeys"] == ["A", "C"]

    learner_text = "因为甲先发生，乙是结果。"
    unjudged = api.post(
        f"/api/study-threads/{thread['id']}/practice-pack/items/{short['itemId']}/submit",
        json={"idempotencyKey": "http-sa", "text": learner_text},
    )
    assert unjudged.status_code == 200, unjudged.text
    unjudged_body = unjudged.json()
    assert unjudged_body["result"] == "unknown"
    assert unjudged_body["judged"] is False
    assert unjudged_body["answerText"] == learner_text
    assert unjudged_body["weaknessItemId"] is None
    assert unjudged_body["review"] is None

    fetched = api.get(f"/api/study-threads/{thread['id']}/practice-pack")
    assert fetched.status_code == 200, fetched.text
    submissions = fetched.json()["submissions"]
    assert submissions[multiple["itemId"]] == judged_body
    assert submissions[short["itemId"]] == unjudged_body


def test_practice_pack_api_refuses_two_shapes_for_one_item(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """One submission is one shape: keys or text, never both (a 422, not a guess)."""

    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from app.api.study_threads import router

    monkeypatch.setattr(database, "get_default_database_path", lambda: db_path)
    source = _seed_source(db_path)
    thread = _create_thread(db_path, source=source)
    monkeypatch.setattr(
        study_thread_service,
        "_pack_model_generation",
        lambda snapshot, *, focus_hint=None, retry_feedback=None, conversation_id=None: {
            "hint": "",
            "items": json.loads(
                json.dumps([MULTIPLE_CHOICE_ITEM, SHORT_ANSWER_ITEM])
            ),
        },
    )

    app = FastAPI()
    app.include_router(router, prefix="/api")
    api = TestClient(app)
    pack = api.post(
        f"/api/study-threads/{thread['id']}/practice-pack", json={}
    ).json()["pack"]
    multiple = next(item for item in pack["items"] if item["kind"] == "multiple_choice")
    short = next(item for item in pack["items"] if item["kind"] == "short_answer")

    both_shapes = api.post(
        f"/api/study-threads/{thread['id']}/practice-pack/items/{multiple['itemId']}/submit",
        json={"idempotencyKey": "http-both", "selectedKeys": ["A"], "text": "甲"},
    )
    assert both_shapes.status_code == 422, both_shapes.text

    text_on_closed = api.post(
        f"/api/study-threads/{thread['id']}/practice-pack/items/{multiple['itemId']}/submit",
        json={"idempotencyKey": "http-text-on-closed", "text": "甲"},
    )
    assert text_on_closed.status_code == 422, text_on_closed.text

    keys_on_short = api.post(
        f"/api/study-threads/{thread['id']}/practice-pack/items/{short['itemId']}/submit",
        json={"idempotencyKey": "http-keys-on-short", "selectedKeys": ["A"]},
    )
    assert keys_on_short.status_code == 422, keys_on_short.text

    wrong_shape = api.post(
        f"/api/study-threads/{thread['id']}/practice-pack/items/{multiple['itemId']}/submit",
        json={"idempotencyKey": "http-wrong-shape", "selectedKeys": "A"},
    )
    assert wrong_shape.status_code == 422, wrong_shape.text

    too_long = api.post(
        f"/api/study-threads/{thread['id']}/practice-pack/items/{short['itemId']}/submit",
        json={
            "idempotencyKey": "http-too-long",
            "text": "字" * (study_thread_service.MAX_ANSWER_LENGTH + 1),
        },
    )
    assert too_long.status_code == 422, too_long.text


def test_composition_floor_refuses_a_pack_with_nothing_judged(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    second = dict(SHORT_ANSWER_ITEM, prompt="换一种说法复述图 3 的结论。")

    message = _composition_refused(
        db_path, monkeypatch, [SHORT_ANSWER_ITEM, second]
    )

    assert "至少要包含 1 道" in message


def test_composition_floor_refuses_a_single_item(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    message = _composition_refused(db_path, monkeypatch, [SINGLE_CHOICE_ITEM])

    assert "2～4" in message


def test_composition_floor_refuses_two_judgments(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    second = dict(
        MULTIPLE_CHOICE_ITEM,
        kind="true_false",
        options=[
            {"key": "true", "label": "正确", "isCorrect": True, "explanation": "示例"},
            {"key": "false", "label": "错误", "isCorrect": False, "explanation": "示例"},
        ],
    )
    first = dict(
        second,
        prompt="图 3 的箭头从乙指向甲。",
    )

    message = _composition_refused(db_path, monkeypatch, [first, second])

    assert "最多包含 1 道判断题" in message


def test_composition_floor_refuses_a_multiple_choice_with_one_answer(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    only_one_correct = json.loads(json.dumps(MULTIPLE_CHOICE_ITEM))
    only_one_correct["options"][2]["isCorrect"] = False

    message = _composition_refused(
        db_path, monkeypatch, [SINGLE_CHOICE_ITEM, only_one_correct]
    )

    assert "多选题至少需要两个正确答案" in message


def test_composition_floor_refuses_a_short_answer_without_reference(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    no_reference = dict(SHORT_ANSWER_ITEM, answer="")

    message = _composition_refused(
        db_path, monkeypatch, [SINGLE_CHOICE_ITEM, no_reference]
    )

    assert "参考要点" in message
