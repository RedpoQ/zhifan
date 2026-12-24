"""#782: a thread with no material closes the loop through its own explanation.

The measured failure this file pins: a thread with no uploaded material and no
sealed Objective had a 955-character explanation, but

* the pack command refused with ``thread_has_no_source_unit`` — there was no
  target at all, so ordinary practice was unreachable;
* the challenge command sent only the problem statement and the draft, so the
  model answered "资料中没有足够依据……无法据此设计练习。" and that refusal
  sentence was stored as the active question;
* the workspace then drew a pending question in the centre and the coach bar.

What must hold instead: the explanation is the practice context (with its own
``materialScope`` marker, never dressed up as user material), only a model reply
that *declares* itself a question becomes one, and a stored refusal is not a
pending question anywhere. Ordinary practice produces no mastery evidence and no
release card, and a regenerated explanation makes a new pack identity.
"""
from __future__ import annotations

import json
from contextlib import closing
from pathlib import Path

import pytest

from app.services import (
    interactive_explainer_service as explainer,
    model_access,
    review_session_service,
    study_thread_coaching,
    study_thread_service,
)
from app.storage import database
from app.storage.study_thread_repository import (
    find_active_challenge,
    insert_challenge,
    update_challenge_state,
)

EXPLANATION = {
    "title": "DNS 在做什么",
    "summaryMarkdown": (
        "## DNS 在做什么\n\n这不是来自你的资料：DNS 把域名解析成 IP 地址，"
        "递归解析器逐级询问根、顶级域与权威服务器。"
    ),
    "complexity": "static_card",
    "steps": [
        {"label": "解析器", "text": "递归解析器替客户端逐级查询。", "page": None},
        {"label": "缓存", "text": "TTL 内重复查询命中缓存。", "page": None},
    ],
}

BALANCED_PACK = {
    "hint": "先回想 DNS 的分层查询。",
    "items": [
        {
            "kind": "true_false",
            "prompt": "递归解析器会替客户端逐级询问权威服务器。",
            "options": [
                {
                    "key": "true",
                    "label": "正确",
                    "isCorrect": True,
                    "explanation": "讲解里写明递归解析器逐级查询。",
                },
                {
                    "key": "false",
                    "label": "错误",
                    "isCorrect": False,
                    "explanation": "把递归当成了客户端自己查询。",
                },
            ],
        },
        {
            "kind": "single_choice",
            "prompt": "TTL 到期后同一次查询会先发生什么？",
            "options": [
                {
                    "key": "A",
                    "label": "重新向解析器查询",
                    "isCorrect": True,
                    "explanation": "缓存过期后必须重新解析。",
                },
                {
                    "key": "B",
                    "label": "继续使用旧缓存",
                    "isCorrect": False,
                    "explanation": "以为缓存永不过期。",
                },
                {
                    "key": "C",
                    "label": "直接读取本地文件",
                    "isCorrect": False,
                    "explanation": "把它当成本地 hosts 查找。",
                },
            ],
        },
    ],
}


class _ScriptedModel:
    """A model whose reply is one fixed string per call, in order."""

    def __init__(self, replies: list[str]) -> None:
        self.replies = list(replies)
        self.questions: list[str] = []
        self.contexts: list[dict] = []

    def answer_with_context(self, *, question: str, context: str, **kwargs) -> str:
        self.questions.append(question)
        try:
            self.contexts.append(json.loads(context))
        except ValueError:
            self.contexts.append({"raw": context})
        return self.replies.pop(0)


@pytest.fixture()
def db_path(tmp_path: Path) -> Path:
    path = tmp_path / "index" / "zhifan.sqlite3"
    database.init_database(path)
    return path


def _conn(db_path: Path):
    return closing(database.get_connection(db_path))


def _create_thread(db_path: Path, *, key: str = "thread-782") -> dict:
    return study_thread_service.create_thread(
        db_path=db_path,
        problem_statement="DNS 是什么？",
        idempotency_key=key,
    )["bundle"]["thread"]


def _generate_explanation(
    db_path: Path,
    thread_id: str,
    monkeypatch: pytest.MonkeyPatch,
    payload=None,
    *,
    regenerate: bool = False,
) -> dict:
    """Store the thread's own explanation through the explainer owner's path."""

    replies = [json.dumps(payload or EXPLANATION, ensure_ascii=False)]
    model = _ScriptedModel(replies)
    monkeypatch.setattr(
        model_access, "require_client", lambda **_kwargs: (model, "fake")
    )
    return explainer.get_or_generate_unit_explanation(
        study_thread_id=thread_id, db_path=db_path, regenerate=regenerate
    )


def _pack_generator(monkeypatch: pytest.MonkeyPatch, pack: dict | None = None):
    """Capture the snapshot the pack prompt is built from."""

    snapshots: list[dict] = []

    def fake(snapshot, *, focus_hint=None, retry_feedback=None, conversation_id=None):
        snapshots.append(dict(snapshot))
        return json.loads(json.dumps(pack or BALANCED_PACK))

    monkeypatch.setattr(study_thread_service, "_pack_model_generation", fake)
    return snapshots


def _edit_thread_note(
    db_path: Path, thread: dict, *, body: str, key: str
) -> None:
    from app.services import note_service

    note = note_service.get_note(thread["noteId"], db_path=db_path)
    note_service.update_note(
        thread["noteId"],
        expected_revision=note["revision"],
        body_markdown=body,
        idempotency_key=key,
        db_path=db_path,
    )


def _prompt_origin_ref(db_path: Path, prompt_id: str) -> str | None:
    with _conn(db_path) as conn:
        row = conn.execute(
            "SELECT origin_ref FROM review_session_prompts WHERE id = ?;", (prompt_id,)
        ).fetchone()
    return None if row is None else row["origin_ref"]


def _challenge_count(db_path: Path) -> int:
    with _conn(db_path) as conn:
        return conn.execute("SELECT COUNT(*) FROM study_thread_challenges;").fetchone()[0]


def _seed_legacy_model_challenge(db_path: Path, thread_id: str) -> str:
    """The row the pre-#782 build stored: a model prompt with no contract marker.

    Its body is the refusal sentence the measured run produced, and it is what
    the workspace used to draw as a pending question.
    """

    with _conn(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        session = review_session_service.create_session_in_tx(
            conn,
            scope_kind="concept",
            scope={"conceptId": f"thread-{thread_id}", "label": "DNS"},
            title="DNS 是什么？",
            timestamp="2026-01-01T00:00:00+00:00",
        )
        review_session_service.activate_session_in_tx(
            conn,
            str(session["id"]),
            expected_revision=int(session["revision"]),
            timestamp="2026-01-01T00:00:00+00:00",
        )
        prompt = review_session_service.record_prompt_in_tx(
            conn,
            str(session["id"]),
            interaction="text",
            body="资料中没有足够依据，无法据此设计练习。",
            origin="model",
            timestamp="2026-01-01T00:00:00+00:00",
        )
        insert_challenge(
            conn,
            id="thread-challenge-legacy",
            thread_id=thread_id,
            review_session_id=str(session["id"]),
            prompt_id=str(prompt["id"]),
            sequence=1,
            mode="model",
            target_source_json=None,
            state="active",
            created_at="2026-01-01T00:00:00+00:00",
            updated_at="2026-01-01T00:00:00+00:00",
        )
        conn.commit()
    return str(prompt["id"])


def test_a_no_material_thread_practises_its_explanation(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The explanation is the target: no chapter, no sealed Objective, still works."""

    thread = _create_thread(db_path)
    _generate_explanation(db_path, thread["id"], monkeypatch)
    snapshots = _pack_generator(monkeypatch)

    result = study_thread_service.generate_structured_practice_pack(
        thread["id"], db_path=db_path
    )

    assert result["status"] == "applied"
    assert result["unitId"] is None
    assert result["objectiveVersionId"] is None
    assert result["explainerArtifactId"]
    assert result["explainerRevision"] == 1
    [snapshot] = snapshots
    assert snapshot["sourceText"] == ""
    assert snapshot["explainer"]["materialScope"] == "none"
    assert "DNS 把域名解析成 IP 地址" in snapshot["explainer"]["summary"]
    assert snapshot["explainer"]["steps"]
    assert "DNS" in snapshot["task"]

    read = study_thread_service.get_practice_pack(thread["id"], db_path=db_path)
    assert read["status"] == "ready"
    assert read["explainerArtifactId"] == result["explainerArtifactId"]
    assert len(read["pack"]["items"]) == 2


def test_ordinary_practice_produces_no_mastery_evidence(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No release scope: no card identity, no schedule, nothing to rate later."""

    thread = _create_thread(db_path)
    _generate_explanation(db_path, thread["id"], monkeypatch)
    _pack_generator(monkeypatch)
    pack = study_thread_service.generate_structured_practice_pack(
        thread["id"], db_path=db_path
    )["pack"]

    item = pack["items"][1]
    wrong_key = next(
        option["key"] for option in item["options"] if option["key"] != "A"
    )
    receipt = study_thread_service.submit_practice_pack_item(
        thread["id"],
        item["itemId"],
        db_path=db_path,
        idempotency_key="pack-wrong",
        selected_keys=[wrong_key],
    )

    assert receipt["result"] == "wrong"
    assert receipt["cardId"] is None
    assert receipt["review"]["scheduled"] is False
    assert receipt["review"]["cardId"] is None
    assert receipt["unitId"] is None
    assert receipt["objectiveVersionId"] is None
    with _conn(db_path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM fsrs_cards;").fetchone()[0] == 0


def test_a_regenerated_explanation_is_a_new_pack_identity(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A new artifact revision retires the previous pack instead of reusing it."""

    thread = _create_thread(db_path)
    _generate_explanation(db_path, thread["id"], monkeypatch)
    _pack_generator(monkeypatch)
    first = study_thread_service.generate_structured_practice_pack(
        thread["id"], db_path=db_path
    )["pack"]

    regenerated = dict(EXPLANATION)
    regenerated["summaryMarkdown"] = (
        "## DNS 在做什么\n\n这不是来自你的资料：DNS 是分布式的域名到地址的映射服务。"
    )
    _generate_explanation(
        db_path, thread["id"], monkeypatch, regenerated, regenerate=True
    )

    _edit_thread_note(
        db_path,
        thread,
        body="【笔记】改笔记不能让旧题包重新出现。",
        key="note-after-v2",
    )

    stale = study_thread_service.get_practice_pack(thread["id"], db_path=db_path)
    assert stale["status"] == "missing"
    assert stale["reason"] == "not_generated"
    with _conn(db_path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM answer_attempts").fetchone()[0] == 0
    with pytest.raises(study_thread_service.StudyThreadError):
        study_thread_service.submit_practice_pack_item(
            thread["id"],
            first["items"][0]["itemId"],
            db_path=db_path,
            idempotency_key="submit-stale-a",
            selected_keys=["true"],
        )
    with _conn(db_path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM answer_attempts").fetchone()[0] == 0

    second = study_thread_service.generate_structured_practice_pack(
        thread["id"], db_path=db_path
    )
    assert second["status"] == "applied"
    assert second["explainerRevision"] == 2
    assert second["pack"]["packId"] != first["packId"]


def test_a_v2_pack_survives_a_later_note_edit_and_retires_pack_a(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Writing notes after pack B restores B and its answers, never pack A."""

    thread = _create_thread(db_path, key="thread-v2-pack-b")
    _generate_explanation(db_path, thread["id"], monkeypatch)
    _pack_generator(monkeypatch)
    first = study_thread_service.generate_structured_practice_pack(
        thread["id"], db_path=db_path
    )["pack"]

    regenerated = dict(EXPLANATION)
    regenerated["summaryMarkdown"] = (
        "## DNS 在做什么\n\n这不是来自你的资料：DNS 是分布式的域名到地址的映射服务。"
    )
    _generate_explanation(
        db_path, thread["id"], monkeypatch, regenerated, regenerate=True
    )
    second_response = study_thread_service.generate_structured_practice_pack(
        thread["id"], db_path=db_path
    )
    assert second_response["status"] == "applied"
    assert second_response["explainerRevision"] == 2
    second = second_response["pack"]
    assert second["packId"] != first["packId"]

    submitted = study_thread_service.submit_practice_pack_item(
        thread["id"],
        second["items"][0]["itemId"],
        db_path=db_path,
        idempotency_key="submit-b-first",
        selected_keys=["true"],
    )
    assert submitted["packId"] == second["packId"]

    _edit_thread_note(
        db_path,
        thread,
        body="【笔记】B 之后继续写笔记。",
        key="note-after-pack-b",
    )

    read = study_thread_service.get_practice_pack(thread["id"], db_path=db_path)
    assert read["status"] == "ready"
    assert read["explainerRevision"] == 2
    assert read["pack"]["packId"] == second["packId"]
    assert set(read["submissions"]) == {second["items"][0]["itemId"]}
    bundle = study_thread_service.get_thread_bundle(thread["id"], db_path=db_path)
    assert bundle["hasPracticePack"] is True
    assert bundle["explainerState"]["revision"] == 2

    with _conn(db_path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM answer_attempts").fetchone()[0] == 1
    with pytest.raises(study_thread_service.StudyThreadError):
        study_thread_service.submit_practice_pack_item(
            thread["id"],
            first["items"][0]["itemId"],
            db_path=db_path,
            idempotency_key="submit-stale-a-after-b",
            selected_keys=["true"],
        )
    with _conn(db_path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM answer_attempts").fetchone()[0] == 1


def test_explainer_recovery_keeps_each_threads_own_pack_identity(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Recovering after note drift reads only this thread's explanation version."""

    first_thread = _create_thread(db_path, key="thread-scope-one")
    second_thread = _create_thread(db_path, key="thread-scope-two")
    _generate_explanation(db_path, first_thread["id"], monkeypatch)
    _generate_explanation(db_path, second_thread["id"], monkeypatch)
    _pack_generator(monkeypatch)
    first_pack = study_thread_service.generate_structured_practice_pack(
        first_thread["id"], db_path=db_path
    )["pack"]
    second_pack = study_thread_service.generate_structured_practice_pack(
        second_thread["id"], db_path=db_path
    )["pack"]
    assert first_pack["packId"] != second_pack["packId"]

    regenerated = dict(EXPLANATION)
    regenerated["summaryMarkdown"] = (
        "## DNS 在做什么\n\n这不是来自你的资料：DNS 是分布式的域名到地址的映射服务。"
    )
    _generate_explanation(
        db_path, first_thread["id"], monkeypatch, regenerated, regenerate=True
    )
    _edit_thread_note(
        db_path, first_thread, body="【笔记】第一线程改笔记。", key="note-one"
    )
    _edit_thread_note(
        db_path, second_thread, body="【笔记】第二线程改笔记。", key="note-two"
    )

    first_read = study_thread_service.get_practice_pack(
        first_thread["id"], db_path=db_path
    )
    second_read = study_thread_service.get_practice_pack(
        second_thread["id"], db_path=db_path
    )
    assert first_read["status"] == "missing"
    assert first_read["reason"] == "not_generated"
    assert second_read["status"] == "ready"
    assert second_read["pack"]["packId"] == second_pack["packId"]


def test_a_missing_explainer_artifact_never_restores_a_committed_pack(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A receipt alone cannot prove a current explanation version exists."""

    from app.storage.study_thread_repository import insert_receipt

    thread = _create_thread(db_path, key="thread-missing-explainer")
    with _conn(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        insert_receipt(
            conn,
            idempotency_key="missing-explainer-receipt",
            thread_id=thread["id"],
            command=study_thread_service.PACK_COMMAND,
            request_fingerprint="0" * 64,
            result_json=json.dumps(
                {
                    "threadId": thread["id"],
                    "unitId": None,
                    "objectiveVersionId": None,
                    "contentRevisionId": "explainer:art_missing:r1",
                    "pack": {
                        "packId": "practice-pack-missing-artifact",
                        "threadId": thread["id"],
                        "unitId": None,
                        "objectiveVersionId": None,
                        "explainerArtifactId": "art_missing",
                        "explainerRevision": 1,
                        "items": [
                            {
                                "itemId": "pack-item-old",
                                "questionId": "pack-question-old",
                                "kind": "true_false",
                                "prompt": "旧题",
                                "options": [],
                            }
                        ],
                    },
                },
                ensure_ascii=False,
            ),
            created_at="2026-01-01T00:00:00+00:00",
        )
        conn.commit()
    _pack_generator(monkeypatch)

    read = study_thread_service.get_practice_pack(thread["id"], db_path=db_path)
    assert read["status"] == "missing"
    assert read["reason"] == "thread_has_no_source_unit"
    bundle = study_thread_service.get_thread_bundle(thread["id"], db_path=db_path)
    assert bundle["hasPracticePack"] is False
    with pytest.raises(study_thread_service.StudyThreadError):
        study_thread_service.submit_practice_pack_item(
            thread["id"],
            "pack-item-old",
            db_path=db_path,
            idempotency_key="submit-without-explainer",
            selected_keys=["true"],
        )
    with _conn(db_path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM answer_attempts").fetchone()[0] == 0


def test_an_unreadable_note_uses_the_explainer_version_fact(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A deleted note neither drops the same-version pack nor revives an old one."""

    from app.services import note_service

    thread = _create_thread(db_path, key="thread-note-unreadable")
    _generate_explanation(db_path, thread["id"], monkeypatch)
    _pack_generator(monkeypatch)
    first = study_thread_service.generate_structured_practice_pack(
        thread["id"], db_path=db_path
    )["pack"]
    note_service.soft_delete_note(thread["noteId"], db_path=db_path)

    same_version = study_thread_service.get_practice_pack(
        thread["id"], db_path=db_path
    )
    assert same_version["status"] == "ready"
    assert same_version["pack"]["packId"] == first["packId"]

    regenerated = dict(EXPLANATION)
    regenerated["summaryMarkdown"] = (
        "## DNS 在做什么\n\n这不是来自你的资料：DNS 是分布式的域名到地址的映射服务。"
    )
    _generate_explanation(
        db_path, thread["id"], monkeypatch, regenerated, regenerate=True
    )
    stale = study_thread_service.get_practice_pack(thread["id"], db_path=db_path)
    assert stale["status"] == "missing"
    assert stale["reason"] == "not_generated"
    with pytest.raises(study_thread_service.StudyThreadError):
        study_thread_service.submit_practice_pack_item(
            thread["id"],
            first["items"][0]["itemId"],
            db_path=db_path,
            idempotency_key="submit-old-version-deleted-note",
            selected_keys=["true"],
        )
    with _conn(db_path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM answer_attempts").fetchone()[0] == 0


@pytest.mark.parametrize("with_old_pack", [False, True])
@pytest.mark.parametrize(
    "changes, suffix",
    [
        (
            {"title": "光合作用", "problem_statement": "光合作用的原理是什么？"},
            "title-and-statement",
        ),
        ({"title": "光合作用"}, "title-only"),
        ({"problem_statement": "光合作用的原理是什么？"}, "statement-only"),
    ],
)
def test_a_topic_change_never_restores_the_previous_explanation_or_pack(
    db_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    with_old_pack: bool,
    changes: dict,
    suffix: str,
) -> None:
    """Only a note edit may recover the explanation; a new topic retires it."""

    thread = _create_thread(db_path, key=f"thread-topic-{with_old_pack}-{suffix}")
    _generate_explanation(db_path, thread["id"], monkeypatch)
    old_pack = None
    if with_old_pack:
        old_snapshots = _pack_generator(monkeypatch)
        old_pack = study_thread_service.generate_structured_practice_pack(
            thread["id"], db_path=db_path
        )["pack"]
        assert len(old_snapshots) == 1
        assert "DNS" in old_snapshots[0]["explainer"]["summary"]

    study_thread_service.update_thread(
        thread["id"],
        db_path=db_path,
        idempotency_key=f"topic-change-{with_old_pack}-{suffix}",
        expected_thread_revision=thread["revision"],
        **changes,
    )

    snapshots = _pack_generator(monkeypatch)
    bundle = study_thread_service.get_thread_bundle(thread["id"], db_path=db_path)
    assert bundle["explainerState"] is None
    assert bundle["explainerContext"] is None
    assert bundle["hasPracticePack"] is False
    read = study_thread_service.get_practice_pack(thread["id"], db_path=db_path)
    assert read["status"] == "missing"
    assert read["reason"] == "thread_has_no_source_unit"
    if old_pack is not None:
        with pytest.raises(study_thread_service.StudyThreadError):
            study_thread_service.submit_practice_pack_item(
                thread["id"],
                old_pack["items"][0]["itemId"],
                db_path=db_path,
                idempotency_key=f"submit-old-topic-{with_old_pack}-{suffix}",
                selected_keys=["true"],
            )
        with _conn(db_path) as conn:
            assert (
                conn.execute("SELECT COUNT(*) FROM answer_attempts").fetchone()[0]
                == 0
            )
    with pytest.raises(study_thread_service.StudyThreadError) as excinfo:
        study_thread_service.generate_structured_practice_pack(
            thread["id"], db_path=db_path
        )
    assert excinfo.value.details["detail"] == "thread_has_no_source_unit"
    assert snapshots == []


@pytest.mark.parametrize("with_old_pack", [False, True])
def test_a_source_change_never_restores_the_previous_explanation_or_pack(
    db_path: Path, monkeypatch: pytest.MonkeyPatch, with_old_pack: bool
) -> None:
    """Changing the thread's source retires the explanation even if topic stays."""

    thread = _create_thread(db_path, key=f"thread-source-{with_old_pack}")
    _generate_explanation(db_path, thread["id"], monkeypatch)
    old_pack = None
    if with_old_pack:
        old_snapshots = _pack_generator(monkeypatch)
        old_pack = study_thread_service.generate_structured_practice_pack(
            thread["id"], db_path=db_path
        )["pack"]
        assert len(old_snapshots) == 1
        assert "DNS" in old_snapshots[0]["explainer"]["summary"]

    study_thread_service.update_thread(
        thread["id"],
        db_path=db_path,
        idempotency_key=f"source-change-{with_old_pack}",
        expected_thread_revision=thread["revision"],
        source={"conversationId": thread["conversationId"]},
    )

    snapshots = _pack_generator(monkeypatch)
    bundle = study_thread_service.get_thread_bundle(thread["id"], db_path=db_path)
    assert bundle["explainerState"] is None
    assert bundle["explainerContext"] is None
    assert bundle["hasPracticePack"] is False
    read = study_thread_service.get_practice_pack(thread["id"], db_path=db_path)
    assert read["status"] == "missing"
    assert read["reason"] == "thread_has_no_source_unit"
    if old_pack is not None:
        with pytest.raises(study_thread_service.StudyThreadError):
            study_thread_service.submit_practice_pack_item(
                thread["id"],
                old_pack["items"][0]["itemId"],
                db_path=db_path,
                idempotency_key=f"submit-old-source-{with_old_pack}",
                selected_keys=["true"],
            )
        with _conn(db_path) as conn:
            assert (
                conn.execute("SELECT COUNT(*) FROM answer_attempts").fetchone()[0]
                == 0
            )
    with pytest.raises(study_thread_service.StudyThreadError) as excinfo:
        study_thread_service.generate_structured_practice_pack(
            thread["id"], db_path=db_path
        )
    assert excinfo.value.details["detail"] == "thread_has_no_source_unit"
    assert snapshots == []


def test_a_thread_without_material_or_explanation_still_refuses(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    thread = _create_thread(db_path)
    _pack_generator(monkeypatch)

    with pytest.raises(study_thread_service.StudyThreadError) as excinfo:
        study_thread_service.generate_structured_practice_pack(
            thread["id"], db_path=db_path
        )

    assert excinfo.value.details["detail"] == "thread_has_no_source_unit"
    read = study_thread_service.get_practice_pack(thread["id"], db_path=db_path)
    assert read["reason"] == "thread_has_no_source_unit"


def _stub_challenge_model(
    monkeypatch: pytest.MonkeyPatch, reply: str
) -> _ScriptedModel:
    model = _ScriptedModel([reply])
    monkeypatch.setattr(
        study_thread_coaching, "require_client", lambda **_kwargs: (model, "fake")
    )
    return model


def test_a_stated_refusal_is_not_stored_as_a_question(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``insufficient_basis`` is a finding: no challenge row, no pending question."""

    thread = _create_thread(db_path)
    _generate_explanation(db_path, thread["id"], monkeypatch)
    _stub_challenge_model(
        monkeypatch,
        json.dumps(
            {"status": "insufficient_basis", "reason": "只有题目，没有可依据的内容。"},
            ensure_ascii=False,
        ),
    )

    with pytest.raises(study_thread_service.StudyThreadError) as excinfo:
        study_thread_service.start_challenge(
            thread["id"],
            db_path=db_path,
            idempotency_key="refused-question",
            expected_thread_revision=thread["revision"],
            mode="model",
        )

    assert excinfo.value.code == "MODEL_GENERATION_FAILED"
    assert excinfo.value.details["reason"] == "insufficient_basis"
    assert _challenge_count(db_path) == 0
    bundle = study_thread_service.get_thread_bundle(thread["id"], db_path=db_path)
    assert bundle["activeChallenge"] is None


def test_a_declared_question_is_stored_with_its_contract_marker(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A declared question is persisted *with* the contract its prompt row records."""

    thread = _create_thread(db_path)
    _generate_explanation(db_path, thread["id"], monkeypatch)
    model = _stub_challenge_model(
        monkeypatch,
        json.dumps(
            {
                "status": "question",
                "prompt": "如果把 TTL 改成 0，用户的第一次查询会多出哪一步？",
                "basis": "explainer",
            },
            ensure_ascii=False,
        ),
    )

    result = study_thread_service.start_challenge(
        thread["id"],
        db_path=db_path,
        idempotency_key="structured-question",
        expected_thread_revision=thread["revision"],
        mode="model",
    )

    challenge = result["challenge"]
    assert challenge["state"] == "active"
    assert challenge["mode"] == "model"
    assert challenge["answerable"] is True
    assert challenge["promptBody"].startswith("如果把 TTL 改成 0")
    assert (
        _prompt_origin_ref(db_path, challenge["promptId"])
        == "practice-question:structured:v1"
    )
    [context] = model.contexts
    assert context["explainer"]["materialScope"] == "none"
    assert "DNS" in context["explainer"]["summary"]
    bundle = study_thread_service.get_thread_bundle(thread["id"], db_path=db_path)
    assert bundle["activeChallenge"]["id"] == challenge["id"]


def test_a_legacy_model_challenge_is_not_a_pending_question(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The pre-#782 refusal row is withheld by reads and retired by the next write."""

    thread = _create_thread(db_path)
    prompt_id = _seed_legacy_model_challenge(db_path, thread["id"])

    bundle = study_thread_service.get_thread_bundle(thread["id"], db_path=db_path)

    assert _challenge_count(db_path) == 1
    assert bundle["activeChallenge"] is None

    with pytest.raises(study_thread_service.StudyThreadError) as excinfo:
        study_thread_service.submit_challenge(
            thread["id"],
            prompt_id,
            db_path=db_path,
            idempotency_key="legacy-submit",
            answer_text="我的回答",
        )
    assert excinfo.value.code == "INVALID_CHALLENGE_TRANSITION"

    with _conn(db_path) as conn:
        assert find_active_challenge(conn, thread["id"]) is None


def test_starting_a_new_challenge_retires_the_legacy_one(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A dead legacy row must not block the learner's next real challenge."""

    thread = _create_thread(db_path)
    _generate_explanation(db_path, thread["id"], monkeypatch)
    _seed_legacy_model_challenge(db_path, thread["id"])

    result = study_thread_service.start_challenge(
        thread["id"],
        db_path=db_path,
        idempotency_key="manual-after-legacy",
        expected_thread_revision=thread["revision"],
        mode="manual",
        prompt_body="用你自己的话说明 DNS 递归查询的步骤。",
    )

    assert result["status"] == "applied"
    assert result["challenge"]["answerable"] is True
    with _conn(db_path) as conn:
        legacy = conn.execute(
            "SELECT state FROM study_thread_challenges"
            " WHERE id = 'thread-challenge-legacy';"
        ).fetchone()
    assert legacy["state"] == "abandoned"


def _single_choice_pack(*, correct_label: str, wrong_labels: tuple[str, ...]) -> dict:
    options = [
        {
            "key": "A",
            "label": correct_label,
            "isCorrect": True,
            "explanation": "讲解里写明了这一点。",
        }
    ]
    for index, label in enumerate(wrong_labels, start=1):
        options.append(
            {
                "key": chr(ord("A") + index),
                "label": label,
                "isCorrect": False,
                "explanation": "把它当成了另一种机制。",
            }
        )
    return {
        "hint": "",
        "items": [
            {
                "kind": "true_false",
                "prompt": "DNS 的解析结果可以在 TTL 内复用。",
                "options": [
                    {
                        "key": "true",
                        "label": "正确",
                        "isCorrect": True,
                        "explanation": "讲解里写明 TTL。",
                    },
                    {
                        "key": "false",
                        "label": "错误",
                        "isCorrect": False,
                        "explanation": "以为每次都要重查。",
                    },
                ],
            },
            {"kind": "single_choice", "prompt": "TTL 到期后会发生什么？", "options": options},
        ],
    }


def test_a_correct_option_that_matches_its_distractors_is_admitted() -> None:
    """The frozen pack carries the explainer identity it was generated from."""

    from app.services.study_thread_pack_items import normalize_pack

    frozen = normalize_pack(
        pack_id="practice-pack-balanced",
        thread_id="thread-1",
        unit_id=None,
        explainer_artifact_id="art_explained",
        explainer_revision=3,
        raw=_single_choice_pack(
            correct_label="重新向解析器查询",
            wrong_labels=("继续使用旧缓存", "直接读取本地文件"),
        ),
    )

    assert frozen["explainerArtifactId"] == "art_explained"
    assert frozen["explainerRevision"] == 3


def test_a_correct_option_that_stands_out_by_length_is_refused(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The tell this refuses: the answer is the only long, detailed option."""

    from app.services.study_thread_pack_items import normalize_pack

    with pytest.raises(study_thread_service.StudyThreadError) as excinfo:
        normalize_pack(
            pack_id="practice-pack-unbalanced",
            thread_id="thread-1",
            unit_id=None,
            raw=_single_choice_pack(
                correct_label="递归解析器会先问根服务器，再问顶级域，最后问权威服务器",
                wrong_labels=("继续用缓存", "看本地文件"),
            ),
        )

    assert "长度" in str(excinfo.value)


def test_the_retry_feedback_carries_the_violated_option_rule(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The model is told the rule it broke, and a twice-broken reply writes nothing."""

    thread = _create_thread(db_path)
    _generate_explanation(db_path, thread["id"], monkeypatch)
    replies = [_single_choice_pack(
        correct_label="递归解析器会先问根服务器，再问顶级域，最后问权威服务器",
        wrong_labels=("继续用缓存", "看本地文件"),
    )]
    feedbacks: list[str | None] = []

    def fake(snapshot, *, focus_hint=None, retry_feedback=None, conversation_id=None):
        feedbacks.append(retry_feedback)
        return json.loads(json.dumps(replies[0]))

    monkeypatch.setattr(study_thread_service, "_pack_model_generation", fake)

    with pytest.raises(study_thread_service.StudyThreadError) as excinfo:
        study_thread_service.generate_structured_practice_pack(
            thread["id"], db_path=db_path
        )

    assert excinfo.value.details["reason"] == "pack_rule_violation"
    assert feedbacks[0] is None
    assert "长度" in (feedbacks[1] or "")
    with _conn(db_path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM questions;").fetchone()[0] == 0


def test_closing_the_legacy_slot_keeps_the_write_once_rules(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Retiring a legacy row is a state move only: its prompt text is untouched."""

    thread = _create_thread(db_path)
    prompt_id = _seed_legacy_model_challenge(db_path, thread["id"])
    with _conn(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        challenge = conn.execute(
            "SELECT * FROM study_thread_challenges WHERE prompt_id = ?;", (prompt_id,)
        ).fetchone()
        assert update_challenge_state(
            conn,
            challenge_id=str(challenge["id"]),
            from_state="active",
            to_state="abandoned",
            updated_at="2026-01-02T00:00:00+00:00",
        ) == 1
        conn.commit()
    with _conn(db_path) as conn:
        body = conn.execute(
            "SELECT body FROM review_session_prompts WHERE id = ?;", (prompt_id,)
        ).fetchone()["body"]
    assert body == "资料中没有足够依据，无法据此设计练习。"


def test_the_pack_prompt_carries_the_explanation_and_the_option_rules(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The explanation travels beside the material, and the rules travel with it."""

    model = _ScriptedModel([json.dumps(BALANCED_PACK, ensure_ascii=False)])
    monkeypatch.setattr(
        study_thread_coaching, "client_for_attempt", lambda **_kwargs: (model, "fake")
    )
    explainer_payload = {
        "source": "explainer",
        "materialScope": "none",
        "title": "DNS 在做什么",
        "summary": "DNS 把域名解析成 IP 地址。",
        "steps": ["递归解析器逐级查询。"],
    }

    study_thread_coaching.generate_structured_pack(
        {
            "task": "DNS 是什么？",
            "sourceText": "",
            "noteDraft": "",
            "explainer": explainer_payload,
        }
    )

    [context] = model.contexts
    assert context["explainer"] == explainer_payload
    assert context["sourceText"] == ""
    question = model.questions[0]
    assert "materialScope" in question
    assert "不是用户资料" in question
    assert "真实会犯的具体误解" in question
    assert "长度" in question


def test_the_explanation_context_is_bounded() -> None:
    """A read stub: the owner's DTO is truncated before it reaches any prompt."""

    from app.services.study_thread_pack_target import (
        MAX_EXPLAINER_BLOCKS,
        MAX_EXPLAINER_SUMMARY_CHARS,
        read_explainer_context,
    )

    long_summary = "解" * (MAX_EXPLAINER_SUMMARY_CHARS + 500)
    envelope = {
        "artifact": {
            "artifactId": "art_long",
            "revision": 4,
            "document": {
                "title": "长讲解",
                "summaryMarkdown": long_summary,
                "materialScope": "none",
                "fallbackBlocks": [
                    {"kind": "text", "text": f"步骤 {index}"}
                    for index in range(MAX_EXPLAINER_BLOCKS + 3)
                ],
            },
        }
    }
    original = explainer.get_unit_explanation
    explainer.get_unit_explanation = lambda **_kwargs: envelope
    try:
        context = read_explainer_context(thread_id="thread-stub", db_path=None)
    finally:
        explainer.get_unit_explanation = original

    assert context is not None
    assert len(context.summary) == MAX_EXPLAINER_SUMMARY_CHARS
    assert len(context.blocks) == MAX_EXPLAINER_BLOCKS
    assert context.identity == "explainer:art_long:r4"
    assert context.material_scope == "none"


def test_a_material_thread_keeps_its_chapter_target_and_boundary(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The every-day path is untouched: a unit thread still practises its chapter.

    The explanation is context *beside* the chapter text, and it says it came from
    material — the third target never takes over a thread that has a real one.
    """

    from tests.test_study_thread_practice_pack import _seed_source

    source = _seed_source(db_path)
    thread = study_thread_service.create_thread(
        db_path=db_path,
        problem_statement="讲清图 3 的因果链",
        idempotency_key="thread-material",
        source=source,
    )["bundle"]["thread"]
    envelope = {
        "materialScope": "material",
        "artifact": {
            "artifactId": "art_unit",
            "revision": 2,
            "document": {
                "title": "图 3",
                "summaryMarkdown": "图 3 的箭头从甲指向乙。",
                "materialScope": "material",
                "fallbackBlocks": [{"kind": "text", "text": "甲先于乙。"}],
            },
        },
    }
    original = explainer.get_unit_explanation
    explainer.get_unit_explanation = lambda **_kwargs: envelope
    try:
        snapshots = _pack_generator(monkeypatch)
        result = study_thread_service.generate_structured_practice_pack(
            thread["id"], db_path=db_path
        )
    finally:
        explainer.get_unit_explanation = original

    assert result["unitId"] == "unit-1"
    assert result["explainerArtifactId"] is None
    [snapshot] = snapshots
    assert "图 3 展示因果链" in snapshot["sourceText"]
    assert snapshot["explainer"]["materialScope"] == "material"


def test_a_state_only_thread_change_keeps_the_explanation_and_its_pack(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#779 + #782 together: practising must not hide the explanation it uses.

    A challenge start is a state-only thread write, so the thread revision moves
    while its content does not. The explanation stays current and the committed
    pack keeps its identity instead of disappearing behind a new revision.
    """

    thread = _create_thread(db_path)
    _generate_explanation(db_path, thread["id"], monkeypatch)
    _pack_generator(monkeypatch)
    first = study_thread_service.generate_structured_practice_pack(
        thread["id"], db_path=db_path
    )["pack"]

    started = study_thread_service.start_challenge(
        thread["id"],
        db_path=db_path,
        idempotency_key="state-only-move",
        expected_thread_revision=thread["revision"],
        mode="manual",
        prompt_body="用你自己的话说明递归解析器做的事。",
    )

    assert started["thread"]["revision"] > thread["revision"]
    bundle = study_thread_service.get_thread_bundle(thread["id"], db_path=db_path)
    assert bundle["explainerState"]["status"] == "ready"
    replay = study_thread_service.generate_structured_practice_pack(
        thread["id"], db_path=db_path
    )
    assert replay["status"] == "already_applied"
    assert replay["pack"]["packId"] == first["packId"]


def test_no_material_four_item_pack_submits_all_kinds_and_restores_after_note_edit(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P0-1 / P0-2b: taking notes after Q1/Q2 must not block Q3/Q4 or hide the pack."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from app.api.study_threads import router
    from app.services import note_service

    monkeypatch.setattr(database, "get_default_database_path", lambda: db_path)
    four_item_pack = {
        "hint": "先回想 DNS 的分层查询。",
        "items": [
            *BALANCED_PACK["items"],
            {
                "kind": "multiple_choice",
                "prompt": "DNS 解析过程会涉及哪些服务器？",
                "options": [
                    {
                        "key": "A",
                        "label": "根域名服务器",
                        "isCorrect": True,
                        "explanation": "递归查询会从根服务器开始。",
                    },
                    {
                        "key": "B",
                        "label": "权威域名服务器",
                        "isCorrect": True,
                        "explanation": "最终由权威服务器给出映射。",
                    },
                    {
                        "key": "C",
                        "label": "本地打印机驱动",
                        "isCorrect": False,
                        "explanation": "打印机驱动不参与域名解析。",
                    },
                ],
            },
            {
                "kind": "short_answer",
                "prompt": "用一句话说明缓存 TTL 的作用。",
                "answer": "在 TTL 时间内复用解析结果，减少重复向上级服务器查询。",
            },
        ],
    }

    thread = _create_thread(db_path, key="thread-4-kinds")
    _generate_explanation(db_path, thread["id"], monkeypatch)
    _pack_generator(monkeypatch, pack=four_item_pack)

    app = FastAPI()
    app.include_router(router, prefix="/api")
    api = TestClient(app)

    generated = api.post(f"/api/study-threads/{thread['id']}/practice-pack", json={})
    assert generated.status_code == 200, generated.text
    items = generated.json()["pack"]["items"]
    assert [item["kind"] for item in items] == [
        "true_false",
        "single_choice",
        "multiple_choice",
        "short_answer",
    ]

    first = api.post(
        f"/api/study-threads/{thread['id']}/practice-pack/items/{items[0]['itemId']}/submit",
        json={"idempotencyKey": "p0-tf", "selectedKeys": ["true"]},
    )
    assert first.status_code == 200, first.text
    assert first.json()["result"] == "correct"

    second = api.post(
        f"/api/study-threads/{thread['id']}/practice-pack/items/{items[1]['itemId']}/submit",
        json={"idempotencyKey": "p0-sc", "selectedKeys": ["A"]},
    )
    assert second.status_code == 200, second.text
    assert second.json()["result"] == "correct"

    # Simulates clicking 「记入笔记」 in the UI, which mutates notes.body_markdown
    # and shifts the no-material explainer's draft content fingerprint.
    note = note_service.get_note(thread["noteId"], db_path=db_path)
    note_service.update_note(
        thread["noteId"],
        expected_revision=note["revision"],
        body_markdown="【练习复盘】递归解析器逐级查询。",
        idempotency_key="note-append-after-q2",
        db_path=db_path,
    )

    third = api.post(
        f"/api/study-threads/{thread['id']}/practice-pack/items/{items[2]['itemId']}/submit",
        json={"idempotencyKey": "p0-mc", "selectedKeys": ["A", "B"]},
    )
    assert third.status_code == 200, third.text
    assert third.json()["result"] == "correct"

    fourth = api.post(
        f"/api/study-threads/{thread['id']}/practice-pack/items/{items[3]['itemId']}/submit",
        json={"idempotencyKey": "p0-sa", "text": "在有效期内直接复用已解析的 IP。"},
    )
    assert fourth.status_code == 200, fourth.text
    assert fourth.json()["judged"] is False

    read_back = api.get(f"/api/study-threads/{thread['id']}/practice-pack")
    assert read_back.status_code == 200, read_back.text
    payload = read_back.json()
    assert payload["status"] == "ready"
    assert len(payload["pack"]["items"]) == 4
    assert set(payload["submissions"]) == {item["itemId"] for item in items}

    bundle_resp = api.get(f"/api/study-threads/{thread['id']}")
    assert bundle_resp.status_code == 200, bundle_resp.text
    assert bundle_resp.json()["hasPracticePack"] is True

    replayed = api.post(f"/api/study-threads/{thread['id']}/practice-pack", json={})
    assert replayed.status_code == 200, replayed.text
    assert replayed.json()["status"] == "already_applied"
    assert replayed.json()["pack"]["packId"] == generated.json()["pack"]["packId"]

    regenerated = api.post(
        f"/api/study-threads/{thread['id']}/practice-pack",
        json={"regenerate": True, "idempotencyKey": "regen-after-note"},
    )
    assert regenerated.status_code == 200, regenerated.text
    assert regenerated.json()["status"] == "applied"
    assert regenerated.json()["pack"]["packId"] != generated.json()["pack"]["packId"]
