"""#718: a practice pack for a thread that names an Objective version, not a chapter.

Behaviour contract:

* a thread with no material but a sealed Objective version generates a pack from
  the version's own frozen words, and the pack states that target
  (``unitId: null`` + ``objectiveVersionId``) instead of a LearningUnit;
* the pack's Questions name no LearningUnit and no Objective version: they are
  practice instruments for the thread's target, not that version's sealed
  Instrument, so the version's Evidence ledger keeps reading what it declared;
* a submission is judged from the frozen options with zero model call, and a
  wrong answer schedules the Objective target's own card
  (``release:objective:<version>``) through the release owner (#577/#393);
* the cache identity is the sealed version, so a replay costs nothing and a new
  seal is a new pack;
* a thread that names neither target still answers ``thread_has_no_source_unit``.
"""

from __future__ import annotations

import json
from contextlib import closing
from pathlib import Path

import pytest

from app.services import (
    evidence_interpretation_service,
    fsrs_card_service,
    release_projection_service,
    study_thread_objective,
    study_thread_service,
)
from app.storage import database

FROZEN_TEXT = "三个必要条件：定义域、对应法则、值域。"

RAW_PACK = {
    "hint": "先回想函数定义的三条要求。",
    "items": [
        {
            "kind": "single_choice",
            "prompt": "函数定义必须同时满足哪一组要求？",
            "options": [
                {
                    "key": "A",
                    "label": "定义域、对应法则、值域",
                    "isCorrect": True,
                    "explanation": "三者缺一不可。",
                },
                {
                    "key": "B",
                    "label": "只要定义域非空即可",
                    "isCorrect": False,
                    "explanation": "缺少对应法则就无法确定取值。",
                },
            ],
            "noteTakeaway": "三条要求缺一不可。",
        },
        {
            "kind": "true_false",
            "prompt": "只要定义域非空，函数定义就完整。",
            "options": [
                {
                    "key": "true",
                    "label": "正确",
                    "isCorrect": False,
                    "explanation": "还要求对应法则与值域。",
                },
                {
                    "key": "false",
                    "label": "错误",
                    "isCorrect": True,
                    "explanation": "三条要求都要满足。",
                },
            ],
            "noteTakeaway": "定义域非空不等于定义完整。",
        },
    ],
}

CRITERION = {
    "type": "retrieval_text_set_v1",
    "responseMode": "text",
    "completion": "all_required",
    "requiredElements": [{"id": "r1", "acceptedTexts": [FROZEN_TEXT]}],
}


@pytest.fixture()
def db_path(tmp_path: Path) -> Path:
    path = tmp_path / "index" / "zhifan.sqlite3"
    database.init_database(path)
    return path


def _conn(db_path: Path):
    return closing(database.get_connection(db_path))


def _create_source_free_thread(db_path: Path, *, key: str = "thread-free") -> dict:
    return study_thread_service.create_thread(
        db_path=db_path,
        problem_statement="函数为什么需要这三条要求？",
        idempotency_key=key,
    )["bundle"]["thread"]


def _seal(db_path: Path, thread_id: str, *, key: str = "seal-1") -> str:
    sealed = study_thread_objective.seal_objective_version(
        thread_id,
        db_path=db_path,
        idempotency_key=key,
        action_text="回忆并写出",
        content_text="函数定义的三个必要条件",
        criterion=CRITERION,
    )
    return str(sealed["objectiveVersion"]["id"])


def _fake_generator(monkeypatch: pytest.MonkeyPatch, *, calls: list | None = None):
    def fake(snapshot, *, focus_hint=None, retry_feedback=None, conversation_id=None):
        if calls is not None:
            calls.append(dict(snapshot))
        return json.loads(json.dumps(RAW_PACK))

    monkeypatch.setattr(study_thread_service, "_pack_model_generation", fake)


def test_a_source_free_thread_packs_its_objective_version(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The target is the sealed version, and its Questions stay unbound.

    The model is asked about the version's own frozen words, not a chapter. The
    persisted Questions name neither the Unit nor the version because they are
    practice instruments for the thread's target; binding them to the version
    would file model-written practice as that version's Evidence (#718 vs #719).
    """
    thread = _create_source_free_thread(db_path)
    version_id = _seal(db_path, thread["id"])
    calls: list = []
    _fake_generator(monkeypatch, calls=calls)

    generated = study_thread_service.generate_structured_practice_pack(
        thread["id"], db_path=db_path
    )

    assert generated["status"] == "applied"
    assert generated["unitId"] is None
    assert generated["objectiveVersionId"] == version_id
    pack = generated["pack"]
    assert pack["unitId"] is None
    assert pack["objectiveVersionId"] == version_id
    assert [item["kind"] for item in pack["items"]] == ["single_choice", "true_false"]
    assert "函数定义的三个必要条件" in calls[0]["sourceText"]
    assert FROZEN_TEXT not in json.dumps(calls[0], ensure_ascii=False)

    with _conn(db_path) as conn:
        rows = conn.execute(
            "SELECT id, learning_unit_id, objective_version_id FROM questions ORDER BY id;"
        ).fetchall()
    assert [row["id"] for row in rows] == [item["questionId"] for item in pack["items"]]
    assert all(row["learning_unit_id"] is None for row in rows)
    assert all(row["objective_version_id"] is None for row in rows)

    read = study_thread_service.get_practice_pack(thread["id"], db_path=db_path)
    assert read["status"] == "ready"
    assert read["unitId"] is None
    assert read["objectiveVersionId"] == version_id
    assert read["pack"]["packId"] == pack["packId"]

    replay = study_thread_service.generate_structured_practice_pack(
        thread["id"], db_path=db_path
    )
    assert replay["status"] == "already_applied"
    assert replay["pack"]["packId"] == pack["packId"]
    assert len(calls) == 1


def test_a_wrong_answer_schedules_the_objective_card(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """One wrong item becomes one Again rating on the version's own card.

    The version's Evidence ledger still reads nothing, because no Question binds
    the Attempt to the version; and one Attempt per client submission stays the
    pack's own rule.
    """
    thread = _create_source_free_thread(db_path)
    version_id = _seal(db_path, thread["id"])
    _fake_generator(monkeypatch)
    pack = study_thread_service.generate_structured_practice_pack(
        thread["id"], db_path=db_path
    )["pack"]
    item = pack["items"][0]

    submitted = study_thread_service.submit_practice_pack_item(
        thread["id"],
        item["itemId"],
        db_path=db_path,
        idempotency_key="answer-1",
        selected_key="B",
    )

    expected_card = release_projection_service.practice_card_id(
        objective_version_id=version_id
    )
    assert submitted["result"] == "wrong"
    assert submitted["unitId"] is None
    assert submitted["objectiveVersionId"] == version_id
    assert submitted["cardId"] == expected_card
    assert submitted["review"]["scheduled"] is True
    assert submitted["review"]["cardId"] == expected_card

    with _conn(db_path) as conn:
        card = conn.execute(
            "SELECT learning_unit_id, objective_version_id, due_at FROM fsrs_cards"
            " WHERE id = ?;",
            (expected_card,),
        ).fetchone()
    assert card is not None
    assert card["learning_unit_id"] is None
    assert card["objective_version_id"] == version_id
    assert card["due_at"]

    assert [
        review["rating"] for review in fsrs_card_service.list_reviews(
            expected_card, db_path=db_path
        )
    ] == [1]

    assert evidence_interpretation_service.read_evidence_ledger(
        db_path=db_path, objective_version_id=version_id
    ) == []

    with pytest.raises(study_thread_service.StudyThreadError) as excinfo:
        study_thread_service.submit_practice_pack_item(
            thread["id"],
            item["itemId"],
            db_path=db_path,
            idempotency_key="answer-2",
            selected_key="A",
        )
    assert excinfo.value.code == "PRACTICE_PACK_ITEM_ALREADY_SUBMITTED"


def test_a_new_seal_is_a_new_pack_identity(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A new seal is a new target, so it is a new pack; the older one stays read.

    Both packs' Questions coexist, which is why the count is four and not two.
    """
    thread = _create_source_free_thread(db_path)
    first_version = _seal(db_path, thread["id"], key="seal-1")
    calls: list = []
    _fake_generator(monkeypatch, calls=calls)
    first = study_thread_service.generate_structured_practice_pack(
        thread["id"], db_path=db_path
    )["pack"]

    second_version = _seal(db_path, thread["id"], key="seal-2")
    assert second_version != first_version
    second = study_thread_service.generate_structured_practice_pack(
        thread["id"], db_path=db_path
    )

    assert second["status"] == "applied"
    assert second["objectiveVersionId"] == second_version
    assert second["pack"]["packId"] != first["packId"]
    assert len(calls) == 2
    with _conn(db_path) as conn:
        count = conn.execute(
            "SELECT COUNT(*) FROM questions WHERE learning_unit_id IS NULL;"
        ).fetchone()[0]
    assert count == 4


def test_a_thread_with_neither_target_still_refuses_the_pack(db_path: Path) -> None:
    thread = _create_source_free_thread(db_path)
    with pytest.raises(study_thread_service.StudyThreadError) as excinfo:
        study_thread_service.generate_structured_practice_pack(
            thread["id"], db_path=db_path
        )
    assert excinfo.value.code == "INVALID_STUDY_THREAD_INPUT"
    assert excinfo.value.details["detail"] == "thread_has_no_source_unit"
    read = study_thread_service.get_practice_pack(thread["id"], db_path=db_path)
    assert read["status"] == "missing"
    assert read["reason"] == "thread_has_no_source_unit"
