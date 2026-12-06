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
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import app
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
            "cardId": "pack-card-practice-pack-523fixture-q-1",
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
            "cardId": "pack-card-practice-pack-523fixture-q-2",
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
            "cardId": "pack-card-practice-pack-523fixture-q-3",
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


def _unit_cards(unit_id: str) -> list[object]:
    with closing(database.get_connection(_db_path())) as conn:
        return conn.execute("SELECT * FROM fsrs_cards WHERE learning_unit_id = ?", (unit_id,)).fetchall()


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
    # The typed answer named one declared option, so the closed-option owner's
    # own feedback describes it: the correct option was missed and an incorrect
    # one was named - the same words the practice card receives.
    assert body["missingPoints"] == ["漏选了正确选项，并选了不属于正确选项的内容。"]
    assert body["errorReason"] == "所选选项与本题的正确选项集合不一致。"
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
