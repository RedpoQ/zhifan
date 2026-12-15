"""#523: a closed-choice question delivered as text must be judged, not abstained.

The learner entry (`GET /learning-units/{id}/questions`) delivers every question
as text with no options.  A question whose whole answer space is its stored
option set was therefore answered into a silent `unknown`: the Attempt said
nothing, no review card appeared, and the learner saw a submission that never
counted.  These tests pin the one closed answer that a typed answer can settle -
the text of exactly one declared option - and the named abstention when it names
none.

The fixture pack is the de-identified model output recorded in
`wt-b7/.logs/b7/evidence/21-pack.json`; it is written through the real service
entry (`study_thread_pack_items.pack_to_questions` -> `question_service`), so the
rows these tests answer are shaped exactly like the ones a practice pack stores.
"""

from __future__ import annotations

import json
import random
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.models.choice_criterion import (
    OPTION_MISMATCH_POINT,
    OPTION_MISMATCH_REASON,
    choice_criterion,
    judge_choice_selection,
    judge_typed_option_text,
    normalize_option_text,
)
from app.services import question_service
from app.services.answer_service import is_locally_judgeable_question
from app.services.study_thread_pack_items import pack_to_questions
from app.storage import database
from app.storage.repositories import get_question, insert_question

client = TestClient(app)

#: What the learner is told when a typed answer names no declared option.
ABSTENTION_REASON = (
    "本题的答案是一个选项，作答需要与某个选项的完整文字一致；"
    "这次作答没有对上任何选项，因此不判定、不进入复习。"
)

CORRECT_LABEL = "领域层仍能编译并跑测试"
WRONG_LABEL = "领域层编译失败，但适配层的测试仍能全部通过"
FREE_TEXT = "我觉得删掉适配层以后领域层还能跑起来就算对了"

PACK = {
    "packId": "practice-pack-523fixture",
    "threadId": "thread-523fixture",
    "unitId": "filled-at-write-time",
    "hint": "抓住一句核心：依赖方向只能从外层指向内层。",
    "items": [
        {
            "itemId": "practice-pack-523fixture-item-1",
            "questionId": "practice-pack-523fixture-q-1",
            "kind": "true_false",
            "prompt": (
                "在分层架构中，依赖方向只能从外层指向内层，"
                "内层业务规则不应反过来调用数据库或 HTTP 框架。"
            ),
            "options": [
                {"key": "true", "label": "正确", "isCorrect": True, "explanation": "与资料一致。"},
                {"key": "false", "label": "错误", "isCorrect": False, "explanation": "与资料的结论相反。"},
            ],
            "noteTakeaway": None,
        },
        {
            "itemId": "practice-pack-523fixture-item-2",
            "questionId": "practice-pack-523fixture-q-2",
            "kind": "single_choice",
            "prompt": "要检验业务规则有没有漏到外层，可以采用的判据是：删掉适配层之后，观察领域层出现什么结果。",
            "options": [
                {"key": "A", "label": CORRECT_LABEL, "isCorrect": True, "explanation": "资料给出的判据。"},
                {"key": "B", "label": WRONG_LABEL, "isCorrect": False, "explanation": "适配层被删掉后其测试无从谈起。"},
                {"key": "C", "label": "应用层能自动补上被删掉的适配层代码", "isCorrect": False, "explanation": "资料没有这种说法。"},
            ],
            "noteTakeaway": None,
        },
        {
            "itemId": "practice-pack-523fixture-item-3",
            "questionId": "practice-pack-523fixture-q-3",
            "kind": "single_choice",
            "prompt": (
                "资料中提到的最容易犯的错，是把业务判断写在适配层。"
                "这种做法的主要隐患是什么？"
            ),
            "options": [
                {
                    "key": "A",
                    "label": "同一个判断出现第二次时，两份实现会开始不一致",
                    "isCorrect": True,
                    "explanation": "资料明确说明。",
                },
                {
                    "key": "B",
                    "label": "领域层会因此无法脱离框架单独测试",
                    "isCorrect": False,
                    "explanation": "这是依赖方向被反向造成的后果。",
                },
                {
                    "key": "C",
                    "label": "应用层将无法决定事务边界与失败清理顺序",
                    "isCorrect": False,
                    "explanation": "这是应用层职责，与题干无关。",
                },
            ],
            "noteTakeaway": None,
        },
    ],
}


@pytest.fixture(autouse=True)
def _patch_paths(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.storage import init_database as init_db

    data_dir = tmp_path / "data"
    db_path = data_dir / "index" / "zhifan.sqlite3"
    monkeypatch.setattr(database, "get_default_data_dir", lambda: data_dir)
    monkeypatch.setattr(database, "get_default_database_path", lambda: db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    init_db(db_path)


def _db_path() -> Path:
    return database.get_default_database_path()


def _seed_unit(document_id: str = "doc-523") -> str:
    from app.services.learning_unit_service import (
        generate_learning_units_for_document,
        save_learning_units,
    )
    from app.storage import insert_chunks, insert_document

    timestamp = datetime.now(UTC).isoformat(timespec="seconds")
    db_path = _db_path()
    with database.get_connection(db_path) as conn:
        insert_document(
            conn,
            id=document_id,
            title="分层架构与依赖方向",
            file_name="layers.md",
            file_path="/tmp/layers.md",
            page_count=1,
            status="ready",
            created_at=timestamp,
            updated_at=timestamp,
        )
        insert_chunks(
            conn,
            [
                {
                    "id": f"{document_id}-chunk-0001",
                    "document_id": document_id,
                    "page_start": 1,
                    "page_end": 1,
                    "section": "",
                    "content": (
                        "分层架构的价值在于依赖方向只能从外层指向内层，"
                        "内层业务规则不应反过来调用数据库或框架。"
                        "判断规则有没有漏到外层，删掉适配层后领域层还能编译并跑测试就说明方向是对的。"
                    ),
                    "token_count": 80,
                    "created_at": timestamp,
                },
            ],
        )
        conn.commit()

    units = generate_learning_units_for_document(document_id, db_path=db_path, chunks_per_unit=1)
    save_learning_units(document_id, units, db_path=db_path)
    return units[0].id


def _seed_practice_pack(document_id: str = "doc-523") -> tuple[str, dict[str, str]]:
    """Write the fixture pack through the real pack -> question entry."""

    unit_id = _seed_unit(document_id)
    pack = {**PACK, "unitId": unit_id}
    questions = pack_to_questions(pack, unit_id=unit_id, content_revision_id=None)
    question_service.save_questions(questions, db_path=_db_path())
    return unit_id, {item["kind"] + f"-{index + 1}": item["questionId"] for index, item in enumerate(pack["items"])}


def _attempt_row(attempt_id: str) -> object:
    with closing(database.get_connection(_db_path())) as conn:
        return conn.execute("SELECT * FROM answer_attempts WHERE id = ?", (attempt_id,)).fetchone()


def _attempt_rows(question_id: str) -> list[object]:
    with closing(database.get_connection(_db_path())) as conn:
        return conn.execute(
            "SELECT * FROM answer_attempts WHERE question_id = ?", (question_id,)
        ).fetchall()


def _unit_cards(unit_id: str) -> list[object]:
    with closing(database.get_connection(_db_path())) as conn:
        return conn.execute("SELECT * FROM fsrs_cards WHERE learning_unit_id = ?", (unit_id,)).fetchall()


def _card_snapshots(unit_id: str) -> list[dict[str, object]]:
    return [dict(card) for card in _unit_cards(unit_id)]


def _review_history(card_id: str) -> list[object]:
    with closing(database.get_connection(_db_path())) as conn:
        return conn.execute(
            "SELECT * FROM fsrs_review_history WHERE card_id = ?", (card_id,)
        ).fetchall()


def _insert_choice_question(
    *,
    question_id: str,
    unit_id: str,
    question_type: str,
    options: list[tuple[str, str]],
    correct_keys: list[str],
    stem: str,
) -> None:
    """Persist one choice row the answer entry judges without any model call."""

    timestamp = datetime.now(UTC).isoformat(timespec="seconds")
    by_key = dict(options)
    with database.get_connection(_db_path()) as conn:
        insert_question(
            conn,
            id=question_id,
            learning_unit_id=unit_id,
            type=question_type,
            interaction_mode=question_type,
            stem=stem,
            answer="\n".join(by_key[key] for key in correct_keys),
            explanation="资料给出的判据。",
            options_json=json.dumps(
                [{"key": key, "text": text} for key, text in options],
                ensure_ascii=False,
            ),
            correct_answers_json=json.dumps(correct_keys, ensure_ascii=False),
            evaluation_json="{}",
            source_refs_json="[]",
            difficulty="L2",
            created_at=timestamp,
        )
        conn.commit()


def test_practice_pack_choice_question_judges_the_exact_correct_option_text() -> None:
    unit_id, questions = _seed_practice_pack("doc-523-correct")

    listed = client.get(f"/api/learning-units/{unit_id}/questions")
    assert listed.status_code == 200
    delivered = {item["id"]: item for item in listed.json()["questions"]}
    assert delivered[questions["single_choice-2"]]["interactionMode"] == "text"
    assert delivered[questions["single_choice-2"]]["options"] == []
    assert CORRECT_LABEL not in listed.text

    response = client.post(
        f"/api/questions/{questions['single_choice-2']}/answer",
        json={"answer": CORRECT_LABEL},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["result"] == "correct"
    assert body["observation"]["observationKind"] == "performance"
    assert body["observation"]["performanceResult"] == "correct"
    assert body["observation"]["scorerRan"] is True
    evaluation = json.loads(_attempt_row(body["attemptId"])["evaluation_json"])
    assert evaluation["criterion"] == "closed_option_set_v1"
    assert evaluation["selectedCount"] == 1 and evaluation["missingCount"] == 0

    cards = _unit_cards(unit_id)
    assert len(cards) == 1
    assert cards[0]["due_at"]


def test_practice_pack_choice_question_judges_a_different_declared_option_as_wrong() -> None:
    unit_id, questions = _seed_practice_pack("doc-523-wrong")

    response = client.post(
        f"/api/questions/{questions['single_choice-2']}/answer",
        json={"answer": WRONG_LABEL},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["result"] == "wrong"
    # The typed answer named one declared option on a single-choice question, so
    # the closed-option owner reports a plain option mismatch - never the
    # multi-select "missed part of the correct set" wording.
    assert body["missingPoints"] == [OPTION_MISMATCH_POINT]
    assert body["errorReason"] == OPTION_MISMATCH_REASON
    assert "漏选" not in json.dumps(body, ensure_ascii=False)
    assert body["weaknessItemId"]
    cards = _unit_cards(unit_id)
    assert len(cards) == 1
    with closing(database.get_connection(_db_path())) as conn:
        ratings = conn.execute(
            "SELECT rating FROM fsrs_review_history WHERE card_id = ?", (cards[0]["id"],)
        ).fetchall()
    assert [row["rating"] for row in ratings] == [1]


def test_practice_pack_true_false_item_is_judged_by_its_label_pair() -> None:
    unit_id, questions = _seed_practice_pack("doc-523-true-false")

    correct = client.post(f"/api/questions/{questions['true_false-1']}/answer", json={"answer": "正确"})
    wrong = client.post(f"/api/questions/{questions['true_false-1']}/answer", json={"answer": "错误"})

    assert correct.status_code == 200 and correct.json()["result"] == "correct"
    assert wrong.status_code == 200 and wrong.json()["result"] == "wrong"


def test_true_false_pack_wrong_answer_reports_option_mismatch_not_missing() -> None:
    unit_id, questions = _seed_practice_pack("doc-796-judgment")
    question_id = questions["true_false-1"]

    response = client.post(
        f"/api/questions/{question_id}/answer",
        json={"answer": "错误"},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["result"] == "wrong"
    assert body["missingPoints"] == [OPTION_MISMATCH_POINT]
    assert body["errorReason"] == OPTION_MISMATCH_REASON
    assert "漏选" not in json.dumps(body, ensure_ascii=False)
    row = _attempt_row(body["attemptId"])
    assert json.loads(row["missing_points_json"]) == [OPTION_MISMATCH_POINT]
    with closing(database.get_connection(_db_path())) as conn:
        weakness = conn.execute(
            "SELECT missing_point, error_reason FROM weakness_items WHERE attempt_id = ?",
            (body["attemptId"],),
        ).fetchone()
    assert weakness is not None
    assert weakness["missing_point"] == OPTION_MISMATCH_POINT
    assert weakness["error_reason"] == OPTION_MISMATCH_REASON


def test_choice_question_that_names_no_option_abstains_with_a_named_reason() -> None:
    unit_id, questions = _seed_practice_pack("doc-523-named-abstention")

    response = client.post(
        f"/api/questions/{questions['single_choice-2']}/answer",
        json={"answer": FREE_TEXT},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["result"] == "unknown"
    # A named abstention, not the silent empty unknown: the learner is told why
    # this answer cannot be judged here, and the Attempt keeps the same reason.
    assert body["errorReason"] == ABSTENTION_REASON
    assert body["observation"]["observationKind"] == "unknown"
    assert body["observation"]["scorerRan"] is True
    assert _attempt_row(body["attemptId"])["error_reason"] == ABSTENTION_REASON
    assert _unit_cards(unit_id) == []


def test_closed_choice_row_is_locally_judgeable_so_its_own_card_can_be_answered() -> None:
    _, questions = _seed_practice_pack("doc-523-judgeable")

    with closing(database.get_connection(_db_path())) as conn:
        row = get_question(conn, questions["single_choice-2"])

    assert is_locally_judgeable_question(row) is True


#: One correct option and one wrong option whose texts differ only in the
#: whitespace the typed-answer comparison normalizes away. Which of the two a
#: typed answer names is undecidable, so it must not be scored either way.
AMBIGUOUS_OPTIONS = [("A", "答案 正确"), ("B", "答案  正确")]
AMBIGUOUS_STEM = "删掉适配层之后，领域层仍能编译并跑测试，说明依赖方向是对的。"


@pytest.mark.parametrize(
    ("ordered", "suffix"),
    [
        (AMBIGUOUS_OPTIONS, "correct-option-first"),
        (list(reversed(AMBIGUOUS_OPTIONS)), "correct-option-second"),
    ],
    ids=["correct-option-first", "correct-option-second"],
)
def test_ambiguous_option_text_abstains_in_either_declaration_order(
    ordered: list[tuple[str, str]], suffix: str
) -> None:
    unit_id = _seed_unit(f"doc-523-ambiguous-{suffix}")
    question_id = f"question-523-ambiguous-{suffix}"
    _insert_choice_question(
        question_id=question_id,
        unit_id=unit_id,
        question_type="single_choice",
        options=ordered,
        correct_keys=["A"],
        stem=AMBIGUOUS_STEM,
    )

    response = client.post(f"/api/questions/{question_id}/answer", json={"answer": "答案 正确"})

    assert response.status_code == 200
    body = response.json()
    # Two options reduce to the same text, so the typed answer names no single
    # option: the named abstention, not a verdict decided by declaration order.
    assert body["result"] == "unknown"
    assert body["errorReason"] == ABSTENTION_REASON
    assert body["observation"]["observationKind"] == "unknown"
    assert _attempt_row(body["attemptId"])["error_reason"] == ABSTENTION_REASON
    assert _unit_cards(unit_id) == []

    # The same question is still a closed option set: a selection expressed in
    # its own option keys is judged, so the abstention is about the ambiguous
    # text and not about the question.
    with closing(database.get_connection(_db_path())) as conn:
        criterion = choice_criterion(get_question(conn, question_id))
    assert criterion is not None
    assert judge_choice_selection(criterion, ["A"]).result == "correct"
    assert judge_choice_selection(criterion, ["B"]).result == "wrong"


MULTI_SELECT_STEM = "删掉适配层之后会出现的结果，包含在资料给出的判据里的有。"
MULTI_SELECT_OPTIONS = [
    ("A", "领域层仍能编译并跑测试"),
    ("B", "领域层编译失败，但适配层的测试仍能全部通过"),
    ("C", "应用层能自动补上被删掉的适配层代码"),
]


def test_multi_select_typed_answer_is_judged_from_one_option_per_line() -> None:
    unit_id = _seed_unit("doc-523-multi")
    question_id = "question-523-multi"
    _insert_choice_question(
        question_id=question_id,
        unit_id=unit_id,
        question_type="multiple_choice",
        options=MULTI_SELECT_OPTIONS,
        correct_keys=["A", "C"],
        stem=MULTI_SELECT_STEM,
    )

    listed = client.get(f"/api/learning-units/{unit_id}/questions")
    delivered = {item["id"]: item for item in listed.json()["questions"]}
    assert delivered[question_id]["interactionMode"] == "text"
    assert delivered[question_id]["options"] == []

    response = client.post(
        f"/api/questions/{question_id}/answer",
        json={"answer": "\n".join(["应用层能自动补上被删掉的适配层代码", "领域层仍能编译并跑测试"])},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["result"] == "correct"
    evaluation = json.loads(_attempt_row(body["attemptId"])["evaluation_json"])
    assert evaluation["interactionMode"] == "text"
    assert evaluation["selectedCount"] == 2 and evaluation["missingCount"] == 0
    assert len(_unit_cards(unit_id)) == 1


def test_multi_select_typed_answer_naming_extra_or_both_shapes_is_wrong() -> None:
    for suffix, answer_text, expected_point in (
        (
            "extra",
            "\n".join(
                [
                    "领域层仍能编译并跑测试",
                    "应用层能自动补上被删掉的适配层代码",
                    "领域层编译失败，但适配层的测试仍能全部通过",
                ]
            ),
            "所选选项中包含不属于正确选项的内容。",
        ),
        (
            "both",
            "领域层编译失败，但适配层的测试仍能全部通过",
            "漏选了正确选项，并选了不属于正确选项的内容。",
        ),
    ):
        unit_id = _seed_unit(f"doc-796-multi-{suffix}")
        question_id = f"question-796-multi-{suffix}"
        _insert_choice_question(
            question_id=question_id,
            unit_id=unit_id,
            question_type="multiple_choice",
            options=MULTI_SELECT_OPTIONS,
            correct_keys=["A", "C"],
            stem=MULTI_SELECT_STEM,
        )

        response = client.post(
            f"/api/questions/{question_id}/answer",
            json={"answer": answer_text},
        )

        assert response.status_code == 200
        body = response.json()
        assert body["result"] == "wrong"
        assert body["missingPoints"] == [expected_point]


def test_multi_select_typed_answer_naming_one_of_two_correct_options_is_wrong() -> None:
    unit_id = _seed_unit("doc-523-multi-partial")
    question_id = "question-523-multi-partial"
    _insert_choice_question(
        question_id=question_id,
        unit_id=unit_id,
        question_type="multiple_choice",
        options=MULTI_SELECT_OPTIONS,
        correct_keys=["A", "C"],
        stem=MULTI_SELECT_STEM,
    )

    response = client.post(
        f"/api/questions/{question_id}/answer",
        json={"answer": "领域层仍能编译并跑测试"},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["result"] == "wrong"
    assert body["missingPoints"] == ["漏选了正确选项中的一部分。"]
    assert len(_unit_cards(unit_id)) == 1


def test_identical_submission_with_the_same_key_writes_no_second_attempt_or_review() -> None:
    unit_id, questions = _seed_practice_pack("doc-523-replay")
    question_id = questions["single_choice-2"]
    submission = {"answer": CORRECT_LABEL, "idempotencyKey": "#523-replay-key"}

    first = client.post(f"/api/questions/{question_id}/answer", json=submission)

    assert first.status_code == 200
    after_first = _card_snapshots(unit_id)
    assert len(after_first) == 1
    assert len(_review_history(after_first[0]["id"])) == 1

    second = client.post(f"/api/questions/{question_id}/answer", json=submission)

    assert second.status_code == 200
    assert second.json()["attemptId"] == first.json()["attemptId"]
    assert second.json()["result"] == first.json()["result"]
    # The retry replays the committed Attempt: no second row, and the review
    # schedule the first submission produced is untouched.
    assert len(_attempt_rows(question_id)) == 1
    assert _card_snapshots(unit_id) == after_first
    assert len(_review_history(after_first[0]["id"])) == 1


def test_a_choice_option_label_never_becomes_the_binary_judgment_standard() -> None:
    unit_id = _seed_unit("doc-523-judgment")
    timestamp = datetime.now(UTC).isoformat(timespec="seconds")
    with database.get_connection(_db_path()) as conn:
        insert_question(
            conn,
            id="question-523-judgment",
            learning_unit_id=unit_id,
            type="judgment",
            interaction_mode="judgment",
            stem='命题：依赖方向只能从外层指向内层是分层架构的核心价值。请只输入“正确”或“错误”。',
            answer="正确",
            explanation="资料把依赖方向视为分层架构的核心价值。",
            options_json=json.dumps(
                [
                    {"key": "A", "text": "这句话是对的"},
                    {"key": "B", "text": "这句话是错的"},
                ],
                ensure_ascii=False,
            ),
            correct_answers_json='["正确"]',
            evaluation_json="{}",
            source_refs_json="[]",
            difficulty="L2",
            created_at=timestamp,
        )
        conn.commit()

    binary = client.post("/api/questions/question-523-judgment/answer", json={"answer": "正确"})
    label = client.post("/api/questions/question-523-judgment/answer", json={"answer": "这句话是对的"})

    assert binary.status_code == 200 and binary.json()["result"] == "correct"
    # The visible binary criterion stays the only standard for a judgment row.
    assert label.status_code == 200
    assert label.json()["result"] == "wrong"



PROPERTY_SEED = 20261211

ORDER_INDEPENDENCE_SEED = PROPERTY_SEED + 2

OPTION_TEXT_POOL = (
    "领域层仍能编译并跑测试",
    "适配层被删掉后其测试无从谈起",
    "应用层能自动补上被删掉的适配层代码",
    "依赖方向从外层指向内层",
    "答案 正确",
    "答案  正确",
    "先有依赖 才有分层",
)

FOREIGN_LINES = (
    "我觉得删掉适配层以后领域层还能跑起来就算对了",
    "这行不是任何选项",
)


def _fail(property_name: str, case: object, *, seed: int = PROPERTY_SEED) -> None:
    """Raise with the seed that reproduces *case*, not the module default."""

    raise AssertionError(
        f"property {property_name} violated · seed={seed} · case={case!r}"
    )


def _choice_row(
    options: list[tuple[str, str]], correct_keys: list[str], question_type: str
) -> dict:
    """A persisted-question row as ``choice_criterion`` reads it."""

    return {
        "type": question_type,
        "options_json": json.dumps(
            [{"key": key, "text": text} for key, text in options], ensure_ascii=False
        ),
        "correct_answers_json": json.dumps(correct_keys, ensure_ascii=False),
    }


def _choice_cases(count: int = 60) -> list[dict]:
    rng = random.Random(PROPERTY_SEED)
    cases = []
    for case_index in range(1, count + 1):
        size = rng.randint(2, 4)
        texts = rng.sample(OPTION_TEXT_POOL, size)
        options = [(chr(ord("A") + index), text) for index, text in enumerate(texts)]
        question_type = rng.choice(("single_choice", "single_choice", "multiple_choice"))
        if question_type == "multiple_choice":
            correct = rng.sample([key for key, _ in options], rng.randint(1, size - 1))
        else:
            correct = [rng.choice(options)[0]]
        typed_subset = rng.sample(texts, rng.randint(1, size))
        shared = next(
            (
                text
                for text in texts
                if sum(
                    1
                    for other in texts
                    if normalize_option_text(other) == normalize_option_text(text)
                )
                > 1
            ),
            None,
        )
        if shared is not None and case_index % 2 == 0:
            question_type = "single_choice"
            correct = [next(key for key, text in options if text == shared)]
            typed_subset = [normalize_option_text(shared)]
        cases.append(
            {
                "caseIndex": case_index,
                "options": options,
                "correctKeys": correct,
                "questionType": question_type,
                "typed": "\n".join(typed_subset),
            }
        )
    return cases


def _verdict_shape(verdict) -> tuple | None:
    if verdict is None:
        return None
    return (
        verdict.result,
        verdict.missing_points,
        verdict.error_reason,
        json.dumps(verdict.evaluation, sort_keys=True, ensure_ascii=False),
    )


def _unambiguous_texts(options: list[tuple[str, str]]) -> set[str]:
    """Normalized texts that exactly one declared option claims (test-owned oracle)."""

    counts: dict[str, int] = {}
    for _, text in options:
        normalized = normalize_option_text(text)
        counts[normalized] = counts.get(normalized, 0) + 1
    return {text for text, count in counts.items() if count == 1}


def test_judging_a_typed_answer_ignores_option_order() -> None:
    """Permuting the declared options changes neither verdict nor reason.

    The two whitespace-differing texts are part of the domain: whichever order
    they are declared in, the text they share names no single option, so the
    verdict stays the abstention in both.
    """

    rng = random.Random(ORDER_INDEPENDENCE_SEED)
    for case in _choice_cases():
        options = case["options"]
        criterion = choice_criterion(
            _choice_row(options, case["correctKeys"], case["questionType"])
        )
        if criterion is None:
            _fail("a generated case is a usable criterion", case, seed=ORDER_INDEPENDENCE_SEED)

        shuffled = list(options)
        rng.shuffle(shuffled)
        permuted = choice_criterion(
            _choice_row(shuffled, case["correctKeys"], case["questionType"])
        )
        if permuted is None:
            _fail(
                "permuted case is a usable criterion",
                {**case, "permuted": shuffled},
                seed=ORDER_INDEPENDENCE_SEED,
            )

        for typed in (case["typed"], "\n".join(text for _, text in options)):
            first = judge_typed_option_text(criterion, typed)
            second = judge_typed_option_text(permuted, typed)
            if _verdict_shape(first) != _verdict_shape(second):
                _fail(
                    "option order does not decide the verdict",
                    {**case, "typed": typed, "first": first, "second": second},
                    seed=ORDER_INDEPENDENCE_SEED,
                )

            reversed_order = choice_criterion(
                _choice_row(
                    list(reversed(options)), case["correctKeys"], case["questionType"]
                )
            )
            if reversed_order is None:
                _fail("reversed case is a usable criterion", {**case}, seed=ORDER_INDEPENDENCE_SEED)
            reversed_verdict = judge_typed_option_text(reversed_order, typed)
            if _verdict_shape(first) != _verdict_shape(reversed_verdict):
                _fail(
                    "reversing the declared option order does not decide the verdict",
                    {
                        **case,
                        "typed": typed,
                        "first": first,
                        "reversed": reversed_verdict,
                    },
                    seed=ORDER_INDEPENDENCE_SEED,
                )

            named = {
                normalize_option_text(line)
                for line in typed.splitlines()
                if normalize_option_text(line)
            }
            resolvable = named and named <= _unambiguous_texts(options)
            if (first is not None) != bool(resolvable):
                _fail(
                    "only text naming one declared option is judged",
                    {**case, "typed": typed, "verdict": first, "named": named},
                    seed=ORDER_INDEPENDENCE_SEED,
                )

        selection = rng.sample([key for key, _ in options], rng.randint(1, len(options)))
        direct = judge_choice_selection(criterion, selection)
        permuted_direct = judge_choice_selection(permuted, selection)
        if _verdict_shape(direct) != _verdict_shape(permuted_direct):
            _fail(
                "option order does not decide a key selection",
                {**case, "selection": selection},
                seed=ORDER_INDEPENDENCE_SEED,
            )


def test_a_line_that_names_no_option_is_never_read_as_one() -> None:
    """One foreign line makes the whole answer abstain; no line is rounded up."""

    for case in _choice_cases(count=30):
        criterion = choice_criterion(
            _choice_row(case["options"], case["correctKeys"], case["questionType"])
        )
        if criterion is None:
            _fail("a generated case is a usable criterion", case)
        option_text = case["options"][0][1]

        attempts = [
            case["typed"] + "\n" + FOREIGN_LINES[0],
            FOREIGN_LINES[0],
            FOREIGN_LINES[1],
            option_text + "。",
            option_text[:-1] if len(option_text) > 1 else option_text + "x",
            "  " + option_text + " 尾随",
        ]
        for typed in attempts:
            if judge_typed_option_text(criterion, typed) is not None:
                _fail(
                    "text naming no declared option abstains",
                    {**case, "typed": typed},
                )


def test_adding_an_unambiguous_option_does_not_change_a_verdict() -> None:
    """A new option with its own text leaves every existing verdict alone."""

    for case in _choice_cases(count=30):
        options = case["options"]
        criterion = choice_criterion(
            _choice_row(options, case["correctKeys"], case["questionType"])
        )
        if criterion is None:
            _fail("a generated case is a usable criterion", case)
        normalized = {normalize_option_text(text) for _, text in options}
        candidates = [
            text
            for text in OPTION_TEXT_POOL
            if normalize_option_text(text) not in normalized
        ]
        if not candidates:
            continue
        extended_options = options + [("Z", candidates[0])]
        extended = choice_criterion(
            _choice_row(extended_options, case["correctKeys"], case["questionType"])
        )
        if extended is None:
            _fail("the extended case is a usable criterion", {**case, "added": candidates[0]})

        for typed in (case["typed"], "\n".join(text for _, text in options)):
            before = judge_typed_option_text(criterion, typed)
            after = judge_typed_option_text(extended, typed)
            if _verdict_shape(before) != _verdict_shape(after):
                _fail(
                    "an added unambiguous option changes nothing",
                    {**case, "typed": typed, "before": before, "after": after},
                )
