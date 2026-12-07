"""#537: two options with the same label - refused at the source, named at the fallback.

Two options that store the same label are one choice rendered twice: the learner
cannot say which one they meant, and nothing downstream can resolve it. The pack
validator is where a label enters the database, so the duplicate is refused there
(:func:`app.services.study_thread_pack_items.normalize_pack`), on the label as
stored (already stripped and truncated) and right beside the repeated-key rule.

Rows that predate that rule, or that were written by hand, still reach the answer
path. A typed answer to such a closed-choice row now abstains with a named reason
(``question_has_no_closed_option_set``) instead of the empty-reason ``unknown``
that told the learner nothing, and still scores nothing.

Two neighbouring semantics are *not* this rule and are pinned here as the guard:

* labels that differ only in whitespace are two distinguishable stored labels -
  they stay accepted at the source, and #530's named abstention judges the
  ambiguity when a typed answer has to resolve one of them;
* a ``true_false`` item's labels are forced to ``正确``/``错误`` by its keys, so a
  repeated raw label there is flattened, not refused.
"""

from __future__ import annotations

import copy
import json
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.models.choice_criterion import choice_criterion
from app.services.study_thread_common import StudyThreadError
from app.services.study_thread_pack_items import normalize_pack
from app.storage import database
from app.storage.repositories import get_question, insert_question

client = TestClient(app)

#: The one label a repeated pair stores, and the one a typed answer sends back.
LABEL = "甲导致乙"
STEM = "图 3 展示的因果方向是甲到乙。"

RAW_PACK = {
    "hint": "",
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
            "noteTakeaway": None,
        },
        {
            "kind": "single_choice",
            "prompt": STEM,
            "options": [
                {"key": "A", "label": LABEL, "isCorrect": True, "explanation": "图中箭头从甲指向乙。"},
                {"key": "B", "label": LABEL, "isCorrect": False, "explanation": "图中箭头方向相反。"},
            ],
            "noteTakeaway": None,
        },
    ],
}


def _normalize(raw: dict) -> dict:
    return normalize_pack(
        pack_id="practice-pack-537", thread_id="thread-537", unit_id="unit-537", raw=raw
    )


def _pack(
    *,
    single_labels: tuple[str, str] = (LABEL, "乙导致甲"),
    judgment_labels: tuple[str, str] = ("正确", "错误"),
) -> dict:
    """The fixture pack, with both items' labels set as the caller needs them."""

    raw = copy.deepcopy(RAW_PACK)
    for option, label in zip(raw["items"][1]["options"], single_labels):
        option["label"] = label
    for option, label in zip(raw["items"][0]["options"], judgment_labels):
        option["label"] = label
    return raw


# ---------------------------------------------------------------------------
# The source: normalize_pack is the only place a label enters the database
# ---------------------------------------------------------------------------


def test_two_options_with_the_same_stored_label_are_refused() -> None:
    with pytest.raises(StudyThreadError) as excinfo:
        _normalize(_pack(single_labels=(LABEL, LABEL)))

    error = excinfo.value
    assert error.code == "MODEL_GENERATION_FAILED"
    assert error.status == 503
    # The same shape as the neighbouring repeated-key rule: the model's own reply
    # broke a product rule, so the generation owner may retry it once with this
    # sentence as feedback.
    assert str(error) == "题包选项 label 不能重复。"


def test_labels_that_differ_only_in_whitespace_are_still_accepted() -> None:
    pack = _normalize(_pack(single_labels=(LABEL, "甲  导致乙")))

    # Two different stored labels: the row keeps both, and #530's ambiguity is
    # judged where a typed answer has to name one of them, not refused here.
    assert [option["label"] for option in pack["items"][1]["options"]] == [
        LABEL,
        "甲  导致乙",
    ]


def test_a_judgment_pair_is_not_refused_for_a_repeated_raw_label() -> None:
    pack = _normalize(_pack(judgment_labels=("正确", "正确")))

    # The keys force the pair, so the stored labels are the two visible answers.
    assert [option["label"] for option in pack["items"][0]["options"]] == ["正确", "错误"]


# ---------------------------------------------------------------------------
# The fallback: a row that already stores a repeated label abstains by name
# ---------------------------------------------------------------------------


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


def _seed_unit(document_id: str = "doc-537") -> str:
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
            title="因果链与依赖方向",
            file_name="causal.md",
            file_path="/tmp/causal.md",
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
                    "content": "图 3 的箭头从甲指向乙，说明因果方向是甲导致乙。",
                    "token_count": 40,
                    "created_at": timestamp,
                },
            ],
        )
        conn.commit()

    units = generate_learning_units_for_document(document_id, db_path=db_path, chunks_per_unit=1)
    save_learning_units(document_id, units, db_path=db_path)
    return units[0].id


def _insert_choice_question(
    *,
    question_id: str,
    unit_id: str,
    options: list[tuple[str, str]],
    correct_keys: list[str],
) -> None:
    """Persist one choice row directly, i.e. without passing `normalize_pack`."""

    timestamp = datetime.now(UTC).isoformat(timespec="seconds")
    by_key = dict(options)
    with database.get_connection(_db_path()) as conn:
        insert_question(
            conn,
            id=question_id,
            learning_unit_id=unit_id,
            type="single_choice",
            interaction_mode="single_choice",
            stem=STEM,
            answer="\n".join(by_key[key] for key in correct_keys),
            explanation="图中箭头从甲指向乙。",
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


def _attempt_row(attempt_id: str) -> object:
    with closing(database.get_connection(_db_path())) as conn:
        return conn.execute(
            "SELECT * FROM answer_attempts WHERE id = ?", (attempt_id,)
        ).fetchone()


def _unit_cards(unit_id: str) -> list[object]:
    with closing(database.get_connection(_db_path())) as conn:
        return conn.execute(
            "SELECT * FROM fsrs_cards WHERE learning_unit_id = ?", (unit_id,)
        ).fetchall()


def test_a_row_that_already_stores_a_repeated_label_abstains_by_name() -> None:
    unit_id = _seed_unit()
    question_id = "question-537-repeated-label"
    _insert_choice_question(
        question_id=question_id,
        unit_id=unit_id,
        options=[("A", LABEL), ("B", LABEL), ("C", "两者无关")],
        correct_keys=["A"],
    )
    with closing(database.get_connection(_db_path())) as conn:
        # This is the row the #537 fallback exists for: its own options state no
        # closed answer space, so no criterion can be built from it.
        assert choice_criterion(get_question(conn, question_id)) is None

    response = client.post(f"/api/questions/{question_id}/answer", json={"answer": LABEL})

    assert response.status_code == 200
    body = response.json()
    # A named abstention, not the silent empty-reason `unknown`: the same reason
    # the key-selection path refuses this question with.
    assert body["result"] == "unknown"
    assert body["errorReason"] == "question_has_no_closed_option_set"
    assert body["observation"]["observationKind"] == "unknown"
    attempt = _attempt_row(body["attemptId"])
    assert attempt["error_reason"] == "question_has_no_closed_option_set"
    assert json.loads(attempt["evaluation_json"]) == {
        "interactionMode": "text",
        "criterionResult": "no_closed_option_set",
    }
    # Zero review: an abstention scores nothing, so it schedules nothing.
    assert _unit_cards(unit_id) == []


def test_a_legacy_row_without_options_keeps_the_silent_abstention() -> None:
    """No options at all is not the #537 case: that row never claimed an answer space.

    ``test_v02_learning_correctness`` pins the whole legacy contract (empty
    ``errorReason``, empty evaluation, nothing mutated). This is the guard that
    keeps the named reason above from spreading onto it: the two shapes both yield
    no criterion, and only the one that *declares* options gets a name.
    """

    unit_id = _seed_unit()
    question_id = "question-537-legacy-open"
    timestamp = datetime.now(UTC).isoformat(timespec="seconds")
    with database.get_connection(_db_path()) as conn:
        insert_question(
            conn,
            id=question_id,
            learning_unit_id=unit_id,
            type="single_choice",
            interaction_mode="single_choice",
            stem=STEM,
            answer=LABEL,
            explanation="图中箭头从甲指向乙。",
            options_json="[]",
            correct_answers_json='["secret"]',
            evaluation_json="{}",
            source_refs_json="[]",
            difficulty="L2",
            created_at=timestamp,
        )

    response = client.post(f"/api/questions/{question_id}/answer", json={"answer": LABEL})

    assert response.status_code == 200
    body = response.json()
    assert body["result"] == "unknown"
    assert body["errorReason"] == ""
    assert json.loads(_attempt_row(body["attemptId"])["evaluation_json"]) == {}
