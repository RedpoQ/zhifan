"""Study Thread V1 on the Agent side: preview, stamp and run scope.

What these tests prove (the acceptance statements of
``docs/architecture/STUDY_THREAD_V1_HANDOFF.md`` §「Agent 与工作室接线」):

* the bounded thread context (task + one note revision + recent learning history)
  is *one* projection, read read-only from the thread owner's bundle, and the
  preview, the stamp and the prompt are computed from it - "所见即所发";
* a changed note revision, a new checkpoint or a changed thread revision is
  ``STALE_CONTEXT`` (409) and is refused **before** any conversation, run or
  message is written;
* a selection that belongs to another thread (or a foreign conversation) is a
  ``REVISION_CONFLICT`` (409), also before anything is written;
* the conversation is server-managed: a run on a thread writes into the thread's
  bound conversation without the client having to name it;
* a missing/deleted note or an unlocatable source is *named*, and the learning
  history stays readable (recovery), instead of looking like "nothing recorded".

The thread owner is faked at the agreed seam
(``study_thread_source.configure_reader``); the note body still comes from the
real note owner, so the excerpt really is the current revision.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import agent as agent_api
from app.services import note_service
from app.services.agent import learning_context, prompt, study_thread_source
from app.services.agent import wiring
from app.services.agent.fake_runtime import FakeRuntime
from app.services.agent.runtime_adapter import RUN_STATE_ORDER, FinishReason, RuntimeOutcome
from app.storage.database import init_database
from tests.agent_support import default_profile, make_services
from tests.support.database_bytes import checkpointed_bytes

CONVERSATION_ID = "conv-thread-1"


class _OwnerError(ValueError):
    """The thread owner's typed error shape (``code`` + ``status``)."""

    def __init__(self, code: str, message: str, status: int = 404) -> None:
        self.code = code
        self.status = status
        super().__init__(message)


class _ThreadOwner:
    """Deterministic stand-in for ``study_thread_service.get_thread_bundle``."""

    def __init__(self) -> None:
        self.bundles: dict[str, dict] = {}
        self.reads = 0

    def add(self, bundle: dict) -> dict:
        self.bundles[bundle["thread"]["id"]] = bundle
        return bundle

    def __call__(self, thread_id: str, *, db_path: Path | str, now: str | None = None) -> dict:
        self.reads += 1
        bundle = self.bundles.get(thread_id)
        if bundle is None:
            raise _OwnerError("RESOURCE_NOT_FOUND", "学习线程不存在。", 404)
        return bundle


@pytest.fixture(autouse=True)
def _material_reader(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every thread here is bound to a readable``doc-1/unit-1`` (the real reader
    would need a parsed document; the material owner is not what this file tests).
    """

    def fake_reading(document_id: str, unit_id: str, *, db_path):  # noqa: ANN001
        return {
            "documentId": document_id,
            "learningUnitId": unit_id,
            "contentRevisionId": "rev-1",
            "documentTitle": "实验报告",
            "unitTitle": "结果与讨论",
            "status": "RESOLVED",
            "blocks": [
                {"id": "b1", "text": "MAT-THREAD-1 温度升高使速率上升。", "sources": []}
            ],
            "limitations": [],
        }

    monkeypatch.setattr(
        learning_context.document_reading, "read_learning_unit", fake_reading
    )


@pytest.fixture()
def owner() -> _ThreadOwner:
    reader = _ThreadOwner()
    study_thread_source.configure_reader(reader)
    yield reader
    study_thread_source.reset_reader()


def _checkpoint(
    entry_id: str = "cp-1",
    *,
    created_at: str = "2026-11-17T09:00:00+00:00",
    kind: str = "correction",
    quote: str = "我说成因为温度升高所以反应更快",
    evidence: str | None = "图 3：温度—速率曲线",
    summary: str | None = "把因果方向改正",
    next_action: str | None = "用图 3 再讲一次",
) -> dict:
    return {
        "id": entry_id,
        "sequence": 1,
        "entryKind": kind,
        "learnerQuote": quote,
        "source": {
            "documentId": "doc-1",
            "learningUnitId": "unit-1",
            "contentRevisionId": "rev-1",
        },
        "evidenceQuote": evidence,
        "checkpointSummary": summary,
        "nextAction": next_action,
        "noteId": "note-1",
        "noteRevision": 1,
        "reviewSessionId": None,
        "promptId": None,
        "responseId": None,
        "createdAt": created_at,
    }


def _bundle(
    *,
    thread_id: str = "thr-1",
    revision: int = 3,
    conversation_id: str | None = CONVERSATION_ID,
    note_id: str | None = "note-1",
    note_status: str = "ready",
    source_status: str | None = "ready",
    source: dict | None = None,
    checkpoints: tuple[dict, ...] = (),
    title: str = "实验报告汇报",
    problem_statement: str = "讲清温度与反应速率的因果链",
    checkpoint_summary: str = "已修正因果表述",
    next_action: str = "用图 3 再讲一次",
) -> dict:
    text = source if source is not None else {
        "documentId": "doc-1",
        "learningUnitId": "unit-1",
        "chunkId": "chunk-1",
        "contentRevisionId": "rev-1",
    }
    status = source_status if source_status is not None else (
        "ready" if text else "none"
    )
    return {
        "thread": {
            "id": thread_id,
            "title": title,
            "problemStatement": problem_statement,
            "revision": revision,
            "updatedAt": "2026-11-18T09:00:00+00:00",
            "createdAt": "2026-11-17T08:00:00+00:00",
            "checkpointSummary": checkpoint_summary,
            "nextAction": next_action,
            "sourceRef": text,
            "noteId": note_id,
            "conversationId": conversation_id,
            "reviewSessionId": None,
        },
        "artifactNoteState": {"status": note_status, "note": None},
        "sourceState": {"status": status, "source": text if status != "none" else None},
        "checkpoints": list(checkpoints),
        "activeChallenge": None,
        "schedule": None,
    }


def _db(
    tmp_path: Path, *, body: str = "第一段讲稿。", note_id: str | None = "note-1"
) -> Path:
    db_path = tmp_path / "thread.sqlite3"
    init_database(db_path)
    if note_id is not None:
        note_service.create_note(
            db_path=db_path, note_id=note_id, title="汇报讲稿", body_markdown=body
        )
    return db_path


def _resolve(db_path: Path, **kwargs):
    return learning_context.resolve_learning_context(db_path=db_path, **kwargs)


# ---------------------------------------------------------------------------
# Projection: task + bounded note + recent learning history
# ---------------------------------------------------------------------------


def test_thread_projection_carries_task_note_and_history(
    tmp_path: Path, owner: _ThreadOwner
) -> None:
    owner.add(_bundle(checkpoints=(_checkpoint(),)))

    context = _resolve(_db(tmp_path), study_thread_id="thr-1")
    wire = context.to_wire()
    thread = wire["thread"]

    assert thread["id"] == "thr-1"
    assert thread["title"] == "实验报告汇报"
    assert thread["problemStatement"] == "讲清温度与反应速率的因果链"
    assert thread["checkpointSummary"] == "已修正因果表述"
    assert thread["nextAction"] == "用图 3 再讲一次"
    assert thread["conversationId"] == CONVERSATION_ID
    assert thread["sourceState"] == "ready"
    assert thread["source"]["contentRevisionId"] == "rev-1"
    assert thread["noteState"] == "ready"
    assert thread["note"]["noteId"] == "note-1"
    assert thread["note"]["revision"] == 1
    assert thread["note"]["excerpt"] == "第一段讲稿。"
    assert thread["note"]["fingerprint"] == learning_context.fingerprint("第一段讲稿。")
    [entry] = thread["checkpoints"]
    assert entry["entryKind"] == "correction"
    assert entry["learnerQuote"] == "我说成因为温度升高所以反应更快"
    assert entry["evidenceQuote"] == "图 3：温度—速率曲线"
    assert entry["source"]["contentRevisionId"] == "rev-1"
    assert wire["stamp"]["studyThreadId"] == "thr-1"
    assert wire["stamp"]["threadRevision"] == 3
    assert wire["stamp"]["noteId"] == "note-1"
    assert wire["stamp"]["noteRevision"] == 1
    assert wire["stamp"]["noteFingerprint"] == thread["note"]["fingerprint"]


def test_preview_and_run_build_the_same_text(
    tmp_path: Path, owner: _ThreadOwner
) -> None:
    owner.add(_bundle(checkpoints=(_checkpoint(),)))
    db_path = _db(tmp_path)

    preview = _resolve(db_path, study_thread_id="thr-1")
    run = _resolve(
        db_path,
        study_thread_id="thr-1",
        snapshot_at=str(preview.stamp()["snapshotAt"]),
    )

    assert preview.to_wire() == run.to_wire()
    assert preview.stamp() == run.stamp()
    assert prompt.render_context_sections(
        preview._model_view()
    ) == prompt.render_context_sections(run._model_view())
    learning_context.require_same_context(preview.stamp(), run)


def test_note_excerpt_is_bounded_and_says_so(tmp_path: Path, owner: _ThreadOwner) -> None:
    owner.add(_bundle())
    # 3 000 characters, over the 2 400 budget (BA-4: head 800 + tail 1 600).
    body = "讲" * 900 + "稿" * 700 + "尾" * 1_400

    context = _resolve(_db(tmp_path, body=body), study_thread_id="thr-1")
    note = context.thread.note

    assert note.truncated is True
    assert learning_context.MAX_THREAD_NOTE_CHARS == 2_400
    assert note.head_chars == learning_context.THREAD_NOTE_HEAD_CHARS == 800
    assert note.tail_chars == learning_context.THREAD_NOTE_TAIL_CHARS == 1_600
    assert note.omitted_chars == 600
    # Head and tail are kept: a draft's conclusion lives at its end.
    assert note.excerpt.startswith(body[:800])
    assert note.excerpt.endswith(body[-1_600:])
    mark = learning_context.THREAD_NOTE_TRUNCATION_MARK.format(omitted=600)
    assert mark in note.excerpt
    assert len(note.excerpt) <= learning_context.MAX_THREAD_NOTE_CHARS + len(mark)
    # The fingerprint covers the characters that are actually sent.
    assert note.fingerprint == learning_context.fingerprint(note.excerpt)


def test_history_window_is_bounded_with_an_honest_omitted_count(
    tmp_path: Path, owner: _ThreadOwner
) -> None:
    entries = tuple(
        _checkpoint(
            f"cp-{index}",
            created_at=f"2026-11-17T0{index}:00:00+00:00",
            quote=f"原话 {index}",
        )
        for index in range(1, 7)
    )
    owner.add(_bundle(checkpoints=entries))

    thread = _resolve(_db(tmp_path), study_thread_id="thr-1").thread

    limit = learning_context.MAX_THREAD_CHECKPOINTS
    assert len(thread.checkpoints) == limit
    assert thread.omitted_checkpoints == len(entries) - limit
    # Newest first, stable by id: the six stamps are ordered, the last four kept.
    assert [entry.id for entry in thread.checkpoints] == [
        "cp-6",
        "cp-5",
        "cp-4",
        "cp-3",
    ]


def test_quotes_and_problem_statement_are_bounded(
    tmp_path: Path, owner: _ThreadOwner
) -> None:
    long_quote = "很久以前" * 200
    owner.add(
        _bundle(
            problem_statement="题目" * 500,
            checkpoints=(_checkpoint(quote=long_quote),),
        )
    )

    thread = _resolve(_db(tmp_path), study_thread_id="thr-1").thread

    assert thread.problem_statement.endswith(
        learning_context.THREAD_PROBLEM_TRUNCATION_MARK
    )
    assert len(thread.problem_statement) <= learning_context.MAX_THREAD_PROBLEM_CHARS + len(
        learning_context.THREAD_PROBLEM_TRUNCATION_MARK
    )
    quote = thread.checkpoints[0].learner_quote
    assert quote.endswith(learning_context.THREAD_QUOTE_TRUNCATION_MARK)
    assert len(quote) <= learning_context.MAX_THREAD_QUOTE_CHARS + len(
        learning_context.THREAD_QUOTE_TRUNCATION_MARK
    )


def test_projection_is_read_only(tmp_path: Path, owner: _ThreadOwner) -> None:
    owner.add(_bundle(checkpoints=(_checkpoint(),)))
    db_path = _db(tmp_path)
    before = (db_path.read_bytes(), db_path.stat().st_mtime_ns)

    _resolve(
        db_path,
        study_thread_id="thr-1",
        snapshot_at="2026-11-18T09:00:00+00:00",
    )

    assert (db_path.read_bytes(), db_path.stat().st_mtime_ns) == before
    # One bundle read per request: the preview is one read, not a re-read per field.
    assert owner.reads == 1


# ---------------------------------------------------------------------------
# Staleness: the thread's own forward drift is adopted (BA-4)
#
# The thread is server-managed: the artifact note is auto-saved while the user
# reads the preview, and the thread revision advances whenever a checkpoint is
# recorded. A *forward* move is adopted (the run sends the newest note) instead
# of refusing every normal edit. A backwards/invalid revision, another thread,
# or a changed goal/material identity is still refused.
# ---------------------------------------------------------------------------


def test_auto_saved_note_revision_is_adopted(tmp_path: Path, owner: _ThreadOwner) -> None:
    owner.add(_bundle())
    db_path = _db(tmp_path)
    preview = _resolve(db_path, study_thread_id="thr-1")

    note_service.update_note(
        "note-1",
        expected_revision=1,
        body_markdown="改过的讲稿。",
        db_path=db_path,
        idempotency_key="note-edit-1",
    )
    run = _resolve(
        db_path,
        study_thread_id="thr-1",
        snapshot_at=str(preview.stamp()["snapshotAt"]),
    )

    # No STALE_CONTEXT: the newest revision is what the user is writing into.
    learning_context.require_same_context(preview.stamp(), run)
    assert run.stamp()["noteRevision"] == 2
    assert "改过的讲稿。" in prompt.render_context_sections(run._model_view())


def test_new_checkpoint_is_adopted(tmp_path: Path, owner: _ThreadOwner) -> None:
    bundle = owner.add(_bundle(checkpoints=(_checkpoint(),)))
    db_path = _db(tmp_path)
    preview = _resolve(db_path, study_thread_id="thr-1")

    bundle["thread"]["revision"] = 4
    bundle["checkpoints"].append(
        _checkpoint("cp-2", created_at="2026-11-18T09:00:00+00:00", quote="新补充的原话")
    )
    run = _resolve(
        db_path,
        study_thread_id="thr-1",
        snapshot_at=str(preview.stamp()["snapshotAt"]),
    )

    learning_context.require_same_context(preview.stamp(), run)
    assert run.stamp()["threadRevision"] == 4
    assert "新补充的原话" in prompt.render_context_sections(run._model_view())
    assert "新补充的原话" not in prompt.render_context_sections(preview._model_view())


def test_a_backwards_thread_revision_is_still_stale(
    tmp_path: Path, owner: _ThreadOwner
) -> None:
    """Not drift: a stamp naming a revision the owner never wrote."""

    owner.add(_bundle())
    db_path = _db(tmp_path)
    run = _resolve(db_path, study_thread_id="thr-1")
    fabricated = run.stamp() | {"threadRevision": run.stamp()["threadRevision"] + 1}

    with pytest.raises(learning_context.ContextUnavailable) as raised:
        learning_context.require_same_context(fabricated, run)
    assert raised.value.code == "STALE_CONTEXT"
    assert "threadRevision" in raised.value.detail["staleFields"]


def test_deleted_note_keeps_the_history_readable(
    tmp_path: Path, owner: _ThreadOwner
) -> None:
    owner.add(
        _bundle(note_status="deleted", checkpoints=(_checkpoint(),))
    )
    db_path = _db(tmp_path)
    note_service.soft_delete_note("note-1", db_path=db_path)

    thread = _resolve(db_path, study_thread_id="thr-1").thread

    assert thread.note_state == "deleted"
    assert thread.note.excerpt is None
    assert thread.note.fingerprint is None
    assert [entry.learner_quote for entry in thread.checkpoints] == [
        "我说成因为温度升高所以反应更快"
    ]
    rendered = prompt.render_context_sections(
        _resolve(db_path, study_thread_id="thr-1")._model_view()
    )
    assert "当前作品：已删除" in rendered
    assert "作品节选" not in rendered


def test_missing_note_is_named_and_not_silently_empty(
    tmp_path: Path, owner: _ThreadOwner
) -> None:
    owner.add(_bundle(note_status="ready"))

    thread = _resolve(_db(tmp_path, note_id=None), study_thread_id="thr-1").thread

    assert thread.note_state == "missing"
    assert thread.note.excerpt is None


def test_absent_note_pointer_reports_none(tmp_path: Path, owner: _ThreadOwner) -> None:
    owner.add(_bundle(note_id=None))

    thread = _resolve(_db(tmp_path), study_thread_id="thr-1").thread

    assert thread.note_id is None
    assert thread.note_state == "none"
    assert thread.note is None


# ---------------------------------------------------------------------------
# Scope: the thread's binding is the run's scope (pre-write refusals)
# ---------------------------------------------------------------------------


def test_scope_mismatch_is_a_conflict_naming_the_field(
    tmp_path: Path, owner: _ThreadOwner
) -> None:
    owner.add(_bundle())

    with pytest.raises(learning_context.ContextScopeMismatch) as raised:
        _resolve(
            _db(tmp_path),
            study_thread_id="thr-1",
            document_id="doc-other",
            learning_unit_id="unit-1",
        )

    assert raised.value.code == "REVISION_CONFLICT"
    assert raised.value.detail["mismatchedFields"] == ["documentId"]
    assert raised.value.detail["studyThreadId"] == "thr-1"
    assert raised.value.detail["threadRevision"] == 3


def test_foreign_note_id_is_a_scope_mismatch(
    tmp_path: Path, owner: _ThreadOwner
) -> None:
    owner.add(_bundle())

    with pytest.raises(learning_context.ContextScopeMismatch) as raised:
        _resolve(_db(tmp_path), study_thread_id="thr-1", note_id="note-other")

    assert raised.value.detail["mismatchedFields"] == ["noteId"]


def test_thread_binding_is_adopted_when_the_client_names_no_ids(
    tmp_path: Path, owner: _ThreadOwner, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner.add(_bundle())
    seen: dict[str, object] = {}

    def fake_reading(document_id: str, unit_id: str, *, db_path):  # noqa: ANN001
        seen.update({"documentId": document_id, "unitId": unit_id})
        return {
            "documentId": document_id,
            "learningUnitId": unit_id,
            "contentRevisionId": "rev-1",
            "documentTitle": "实验报告",
            "unitTitle": "结果与讨论",
            "status": "RESOLVED",
            "blocks": [{"id": "b1", "text": "MAT-THREAD-1 温度升高使速率上升。", "sources": []}],
            "limitations": [],
        }

    monkeypatch.setattr(learning_context.document_reading, "read_learning_unit", fake_reading)

    context = _resolve(_db(tmp_path), study_thread_id="thr-1")

    assert seen == {"documentId": "doc-1", "unitId": "unit-1"}
    assert context.material is not None
    assert "MAT-THREAD-1" in context.material.excerpt
    assert context.stamp()["documentId"] == "doc-1"


def test_unlocatable_source_sends_no_material_but_keeps_the_history(
    tmp_path: Path, owner: _ThreadOwner, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner.add(_bundle(source_status="unlocatable", checkpoints=(_checkpoint(),)))

    def exploding_reading(*_args, **_kwargs):  # noqa: ANN001
        raise AssertionError("an unlocatable source must not be read as material")

    monkeypatch.setattr(
        learning_context.document_reading, "read_learning_unit", exploding_reading
    )

    context = _resolve(_db(tmp_path), study_thread_id="thr-1")

    assert context.material is None
    assert context.thread.source_state == "unlocatable"
    assert context.thread.checkpoints[0].learner_quote
    rendered = prompt.render_context_sections(context._model_view())
    assert "原文定位已失效" in rendered


# ---------------------------------------------------------------------------
# The read seam itself
# ---------------------------------------------------------------------------


def test_thread_not_found_is_a_404_not_a_silent_empty_preview(
    tmp_path: Path, owner: _ThreadOwner
) -> None:
    with pytest.raises(learning_context.ContextNotFound):
        _resolve(_db(tmp_path), study_thread_id="thr-missing")


def test_unavailable_thread_owner_is_a_typed_503(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The real default reader is used here (no fake): point it at a module that
    # is not installed, which is exactly the "service not merged yet" state.
    monkeypatch.setattr(
        study_thread_source, "THREAD_MODULE", "app.services.study_thread_service_absent"
    )

    with pytest.raises(learning_context.ContextSourceUnavailable) as raised:
        _resolve(_db(tmp_path), study_thread_id="thr-1")

    assert raised.value.code == "SOURCE_UNAVAILABLE"
    assert raised.value.detail["reason"] == "study_thread_owner_unavailable"


def test_real_thread_owner_feeds_the_preview_and_its_stamp(
    tmp_path: Path,
) -> None:
    """The agreed read interface, exercised against the real owner (no fake).

    This is the integration half of the contract in
    ``docs/architecture/STUDY_THREAD_AGENT_READ_CONTRACT.md``: the owner's nested
    ``{status, note}`` / ``{status, source}`` bundle is what the projection must
    read, and a confirmed checkpoint really does invalidate a preview.
    """

    from app.services import study_thread_service

    study_thread_source.reset_reader()
    db_path = _db(tmp_path)
    created = study_thread_service.create_thread(
        problem_statement="讲清实验结论的因果链",
        db_path=db_path,
        idempotency_key="thread-create-1",
        title="实验报告汇报",
        note_id="note-1",
    )
    thread_id = created["bundle"]["thread"]["id"]

    context = _resolve(db_path, study_thread_id=thread_id)
    thread = context.to_wire()["thread"]

    assert thread["id"] == thread_id
    assert thread["conversationId"] == created["bundle"]["thread"]["conversationId"]
    assert thread["sourceState"] == "none"
    assert thread["noteState"] == "ready"
    assert thread["note"]["revision"] == 1
    assert thread["note"]["excerpt"] == "第一段讲稿。"
    assert context.stamp()["threadRevision"] == 1

    study_thread_service.append_checkpoint(
        thread_id,
        db_path=db_path,
        idempotency_key="checkpoint-1",
        expected_thread_revision=1,
        entry_kind="correction",
        learner_quote="我先把温度当成原因",
        evidence_quote="图 3：温度—速率曲线",
        checkpoint_summary="已改正因果方向",
        next_action="用图 3 再讲一次",
    )
    after = _resolve(
        db_path,
        study_thread_id=thread_id,
        snapshot_at=str(context.stamp()["snapshotAt"]),
    )

    # BA-4: a confirmed checkpoint advances the thread's own revision forward,
    # and that is adopted (the run sees the newest checkpoint) instead of being
    # refused as stale. Identity fields stay strict.
    learning_context.require_same_context(context.stamp(), after)
    assert after.stamp()["threadRevision"] == context.stamp()["threadRevision"] + 1
    assert after.thread.checkpoints[0].learner_quote == "我先把温度当成原因"
    assert after.thread.checkpoint_summary == "已改正因果方向"
    assert after.thread.next_action == "用图 3 再讲一次"
    assert "我先把温度当成原因" in prompt.render_context_sections(
        after._model_view()
    )


def test_malformed_bundle_is_refused(tmp_path: Path) -> None:
    study_thread_source.configure_reader(
        lambda _thread_id, *, db_path, now=None: {"oops": 1}
    )
    try:
        with pytest.raises(learning_context.ContextSourceUnavailable):
            _resolve(_db(tmp_path), study_thread_id="thr-1")
    finally:
        study_thread_source.reset_reader()


# ---------------------------------------------------------------------------
# Prompt: the thread is data, ordered before the question
# ---------------------------------------------------------------------------


def test_prompt_orders_thread_before_question_and_marks_records_as_records(
    tmp_path: Path, owner: _ThreadOwner
) -> None:
    owner.add(_bundle(checkpoints=(_checkpoint(),)))
    context = _resolve(_db(tmp_path), study_thread_id="thr-1")

    rendered = prompt.render_prompt(
        user_input="这段讲稿怎么样", learning_context=context._model_view()
    )

    assert prompt.DATA_NOTICE in rendered
    assert prompt.SECTION_THREAD in rendered
    assert prompt.THREAD_NOTICE in rendered
    assert rendered.index(prompt.SECTION_THREAD) < rendered.index(prompt.SECTION_QUESTION)
    assert "课题：实验报告汇报" in rendered
    assert "下一步：用图 3 再讲一次" in rendered
    assert "学习者原话：我说成因为温度升高所以反应更快" in rendered
    assert "依据：图 3：温度—速率曲线" in rendered
    assert "用户逐条确认" in rendered
    assert rendered.endswith(f"{prompt.SECTION_QUESTION}\n这段讲稿怎么样")


def test_thread_without_goal_or_material_is_not_the_empty_context_note(
    tmp_path: Path, owner: _ThreadOwner
) -> None:
    owner.add(_bundle(source_status="none", source=None, note_id=None))

    context = _resolve(_db(tmp_path), study_thread_id="thr-1")
    rendered = prompt.render_prompt(user_input="继续", learning_context=context._model_view())

    assert prompt.NO_CONTEXT_NOTE not in rendered
    assert prompt.THREAD_NOTICE in rendered


def test_context_fingerprint_binds_the_thread_text(
    tmp_path: Path, owner: _ThreadOwner
) -> None:
    bundle = owner.add(_bundle(checkpoints=(_checkpoint(),)))
    db_path = _db(tmp_path)
    first = _resolve(db_path, study_thread_id="thr-1")

    bundle["thread"]["nextAction"] = "换一个下一步"
    second = _resolve(db_path, study_thread_id="thr-1")

    assert first.stamp()["contextFingerprint"] != second.stamp()["contextFingerprint"]
    assert "换一个下一步" not in prompt.render_context_sections(first._model_view())


def test_thread_wire_is_json_serializable(tmp_path: Path, owner: _ThreadOwner) -> None:
    owner.add(_bundle(checkpoints=(_checkpoint(),)))

    wire = _resolve(_db(tmp_path), study_thread_id="thr-1").to_wire()

    assert set(wire) == {
        "goal",
        "material",
        "selection",
        "thread",
        "learningState",
        "recentObservations",
        "recall",
        "personalFacts",
        "workspaceProjection",
        "stamp",
    }
    json.dumps(wire, ensure_ascii=False)


# ---------------------------------------------------------------------------
# API: server-managed conversation, pre-write refusals, preview parity
# ---------------------------------------------------------------------------


def _client() -> TestClient:
    app = FastAPI()
    app.include_router(agent_api.router, prefix="/api")
    return TestClient(app)


@pytest.fixture(autouse=True)
def _reset_wiring():
    wiring.reset()
    yield
    wiring.reset()


def _wire(*, db_path: Path, runtime: FakeRuntime | None = None):
    services, store, clock = make_services(
        runtime=runtime or FakeRuntime(),
        profile=default_profile(),
        db_path=db_path,
    )
    wiring.configure(services)
    return services, store, clock


def _nothing_written(store) -> bool:
    return (
        store.list_runs_in_states(frozenset(RUN_STATE_ORDER)) == []
        and store._conversations == {}  # the memory store has no public list
    )


def test_run_on_thread_writes_into_the_bound_conversation(
    tmp_path: Path, owner: _ThreadOwner
) -> None:
    runtime = FakeRuntime(
        outcome=RuntimeOutcome(
            finish_reason=FinishReason.COMPLETED, final_response="好的"
        )
    )
    services, store, _clock = _wire(db_path=_db(tmp_path), runtime=runtime)
    conversation = services.conversations.create(title="线程对话")
    bundle = owner.add(_bundle(conversation_id=conversation.id))
    client = _client()
    stamp = client.get(
        "/api/agent/learning-context", params={"studyThreadId": "thr-1"}
    ).json()["stamp"]

    created = client.post(
        "/api/agent/runs",
        json={
            "input": "看我这段讲稿",
            "context": {"studyThreadId": "thr-1", **stamp},
        },
    )

    assert created.status_code == 202, created.text
    body = created.json()
    assert body["conversationId"] == conversation.id
    assert body["learningContext"]["thread"]["id"] == "thr-1"
    messages = services.conversations.list_messages(conversation.id).to_wire()["messages"]
    assert messages[0]["content"] == "看我这段讲稿"
    assert messages[0]["refs"][0]["studyThreadId"] == "thr-1"
    assert messages[0]["refs"][0]["threadRevision"] == bundle["thread"]["revision"]


def test_preview_endpoint_matches_what_the_run_sends(
    tmp_path: Path, owner: _ThreadOwner
) -> None:
    services, _store, _clock = _wire(db_path=_db(tmp_path))
    conversation = services.conversations.create(title="线程对话")
    owner.add(_bundle(conversation_id=conversation.id, checkpoints=(_checkpoint(),)))
    client = _client()

    preview_response = client.get(
        "/api/agent/learning-context", params={"studyThreadId": "thr-1"}
    )
    assert preview_response.status_code == 200
    preview = preview_response.json()
    assert preview["thread"]["note"]["excerpt"] == "第一段讲稿。"
    assert preview["stamp"]["threadRevision"] == 3

    created = client.post(
        "/api/agent/runs",
        json={"input": "继续", "context": {"studyThreadId": "thr-1", **preview["stamp"]}},
    )

    assert created.status_code == 202, created.text
    sent = created.json()["learningContext"]
    assert sent["thread"] == preview["thread"]
    assert sent["stamp"] == preview["stamp"]


def test_run_refuses_a_foreign_conversation_before_writing(
    tmp_path: Path, owner: _ThreadOwner
) -> None:
    owner.add(_bundle())
    db_path = _db(tmp_path)
    services, store, _clock = _wire(db_path=db_path)
    foreign = services.conversations.create(title="别的对话")
    before = checkpointed_bytes(db_path)
    client = _client()

    response = client.post(
        "/api/agent/runs",
        json={
            "input": "继续",
            "conversationId": foreign.id,
            # Deliberately not a real preview stamp: naming another conversation
            # is refused first, because no re-preview could fix it.
            "context": {
                "studyThreadId": "thr-1",
                "threadRevision": 3,
                "contextFingerprint": "x",
                "snapshotAt": "2026-11-18T09:00:00+00:00",
            },
        },
    )

    assert response.status_code == 409, response.text
    detail = response.json()["detail"]
    assert detail["code"] == "REVISION_CONFLICT"
    assert detail["mismatchedFields"] == ["conversationId"]
    assert store.list_runs_in_states(frozenset(RUN_STATE_ORDER)) == []
    assert services.conversations.list_messages(foreign.id).to_wire()["messages"] == []
    assert checkpointed_bytes(db_path) == before


def test_scope_mismatch_on_a_run_creates_nothing(
    tmp_path: Path, owner: _ThreadOwner
) -> None:
    owner.add(_bundle())
    db_path = _db(tmp_path)
    _services, store, _clock = _wire(db_path=db_path)
    client = _client()
    preview = client.get(
        "/api/agent/learning-context", params={"studyThreadId": "thr-1"}
    ).json()
    before = checkpointed_bytes(db_path)

    response = client.post(
        "/api/agent/runs",
        json={
            "input": "继续",
            "context": {
                # The stamp first, then the ids the client is trying to point at
                # another document/unit: the selection must be the thread's.
                **preview["stamp"],
                "studyThreadId": "thr-1",
                "documentId": "doc-other",
                "learningUnitId": "unit-other",
            },
        },
    )

    assert response.status_code == 409, response.text
    assert response.json()["detail"]["code"] == "REVISION_CONFLICT"
    assert _nothing_written(store)
    assert checkpointed_bytes(db_path) == before


def test_forward_note_drift_on_a_run_sends_the_latest_note(
    tmp_path: Path, owner: _ThreadOwner
) -> None:
    """The auto-save happens between the preview and the send; the run adopts it."""

    db_path = _db(tmp_path)
    services, store, _clock = _wire(db_path=db_path)
    conversation = services.conversations.create(title="线程对话")
    owner.add(_bundle(conversation_id=conversation.id))
    client = _client()
    stamp = client.get(
        "/api/agent/learning-context", params={"studyThreadId": "thr-1"}
    ).json()["stamp"]
    note_service.update_note(
        "note-1",
        expected_revision=1,
        body_markdown="新的讲稿。",
        db_path=db_path,
        idempotency_key="note-edit-2",
    )

    response = client.post(
        "/api/agent/runs",
        json={"input": "继续", "context": {"studyThreadId": "thr-1", **stamp}},
    )

    assert response.status_code == 202, response.text
    sent = response.json()["learningContext"]
    assert sent["thread"]["note"]["revision"] == 2
    assert sent["thread"]["note"]["excerpt"] == "新的讲稿。"
    assert sent["stamp"]["noteRevision"] == 2
    assert store.list_runs_in_states(frozenset(RUN_STATE_ORDER)) != []


def test_stale_preview_on_a_run_creates_nothing(
    tmp_path: Path, owner: _ThreadOwner
) -> None:
    """A fabricated (backwards) revision is not drift: nothing is written."""

    owner.add(_bundle())
    db_path = _db(tmp_path)
    _wire(db_path=db_path)
    client = _client()
    stamp = client.get(
        "/api/agent/learning-context", params={"studyThreadId": "thr-1"}
    ).json()["stamp"]
    stamp["threadRevision"] = int(stamp["threadRevision"]) + 1
    before = checkpointed_bytes(db_path)

    response = client.post(
        "/api/agent/runs",
        json={"input": "继续", "context": {"studyThreadId": "thr-1", **stamp}},
    )

    assert response.status_code == 409, response.text
    detail = response.json()["detail"]
    assert detail["code"] == "STALE_CONTEXT"
    assert "threadRevision" in detail["staleFields"]
    services = wiring.peek_services()
    assert services is not None
    assert services.store.list_runs_in_states(frozenset(RUN_STATE_ORDER)) == []
    assert checkpointed_bytes(db_path) == before


def test_old_selection_preview_stamp_is_refused_after_switching_thread(
    tmp_path: Path, owner: _ThreadOwner
) -> None:
    """A selection preview confirmed under one thread never rides another thread."""

    owner.add(_bundle(thread_id="thr-1"))
    owner.add(
        _bundle(
            thread_id="thr-2",
            revision=7,
            conversation_id="conv-thread-2",
            source_status="none",
            source={},
        )
    )
    db_path = _db(tmp_path)
    runtime = FakeRuntime()
    _services, store, _clock = _wire(db_path=db_path, runtime=runtime)
    client = _client()
    selection = {
        "selectionDocumentId": "doc-1",
        "selectionLearningUnitId": "unit-1",
        "selectionContentRevisionId": "rev-1",
        "selectionBlockId": "b1",
        "selectionCharStart": 0,
        "selectionCharEnd": 4,
        "selectionQuote": "MAT-",
    }
    preview = client.get(
        "/api/agent/learning-context",
        params={"studyThreadId": "thr-1", **selection},
    )
    assert preview.status_code == 200, preview.text
    preview_body = preview.json()
    assert preview_body["selection"]["quote"] == "MAT-"
    before = checkpointed_bytes(db_path)

    switched = client.post(
        "/api/agent/runs",
        json={
            "input": "这里什么意思？",
            "context": {
                **preview_body["stamp"],
                "studyThreadId": "thr-2",
                "selection": {
                    "documentId": "doc-1",
                    "learningUnitId": "unit-1",
                    "contentRevisionId": "rev-1",
                    "blockId": "b1",
                    "charStart": 0,
                    "charEnd": 4,
                    "quote": "MAT-",
                },
            },
        },
    )
    assert switched.status_code == 409, switched.text
    detail = switched.json()["detail"]
    assert detail["code"] == "REVISION_CONFLICT"
    assert "documentId" in detail["mismatchedFields"]
    assert runtime.start_requests == []
    assert _nothing_written(store)
    assert checkpointed_bytes(db_path) == before


def test_selection_from_another_thread_is_refused_by_thread_binding_not_stamp_ids(
    tmp_path: Path, owner: _ThreadOwner
) -> None:
    """A bound thread checks the selection against its own source, not top-level ids."""

    owner.add(_bundle(thread_id="thr-1", conversation_id="conv-thread-1"))
    owner.add(
        _bundle(
            thread_id="thr-2",
            revision=7,
            conversation_id="conv-thread-2",
            source={
                "documentId": "doc-2",
                "learningUnitId": "unit-2",
                "chunkId": "chunk-2",
                "contentRevisionId": "rev-1",
            },
        )
    )
    db_path = _db(tmp_path)
    runtime = FakeRuntime()
    _services, store, _clock = _wire(db_path=db_path, runtime=runtime)
    client = _client()
    selection = {
        "selectionDocumentId": "doc-1",
        "selectionLearningUnitId": "unit-1",
        "selectionContentRevisionId": "rev-1",
        "selectionBlockId": "b1",
        "selectionCharStart": 0,
        "selectionCharEnd": 4,
        "selectionQuote": "MAT-",
    }
    preview = client.get(
        "/api/agent/learning-context",
        params={"studyThreadId": "thr-1", **selection},
    )
    assert preview.status_code == 200, preview.text
    preview_body = preview.json()
    assert preview_body["selection"]["quote"] == "MAT-"
    before = checkpointed_bytes(db_path)

    context = {
        key: value
        for key, value in preview_body["stamp"].items()
        if key not in {"documentId", "learningUnitId", "contentRevisionId"}
    }
    context["studyThreadId"] = "thr-2"
    context["selection"] = {
        "documentId": "doc-1",
        "learningUnitId": "unit-1",
        "contentRevisionId": "rev-1",
        "blockId": "b1",
        "charStart": 0,
        "charEnd": 4,
        "quote": "MAT-",
    }
    switched = client.post(
        "/api/agent/runs",
        json={
            "input": "这里什么意思？",
            "context": context,
        },
    )
    assert switched.status_code == 409, switched.text
    detail = switched.json()["detail"]
    assert detail["code"] == "REVISION_CONFLICT"
    assert detail["mismatchedFields"] == [
        "selection.documentId",
        "selection.learningUnitId",
    ]
    assert runtime.start_requests == []
    assert _nothing_written(store)
    assert checkpointed_bytes(db_path) == before


def test_same_value_float_revision_is_refused_on_a_run(
    tmp_path: Path, owner: _ThreadOwner
) -> None:
    """``1.0`` is not revision ``1``: a real run refuses it and writes nothing."""

    owner.add(_bundle())
    db_path = _db(tmp_path)
    _wire(db_path=db_path)
    client = _client()
    stamp = client.get(
        "/api/agent/learning-context", params={"studyThreadId": "thr-1"}
    ).json()["stamp"]
    stamp["noteRevision"] = 1.0
    stamp["threadRevision"] = 3.0
    before = checkpointed_bytes(db_path)

    response = client.post(
        "/api/agent/runs",
        json={"input": "继续", "context": {"studyThreadId": "thr-1", **stamp}},
    )

    assert response.status_code == 409, response.text
    detail = response.json()["detail"]
    assert detail["code"] == "STALE_CONTEXT"
    assert "noteRevision" in detail["staleFields"]
    assert "threadRevision" in detail["staleFields"]
    services = wiring.peek_services()
    assert services is not None
    assert services.store.list_runs_in_states(frozenset(RUN_STATE_ORDER)) == []
    assert checkpointed_bytes(db_path) == before


def test_run_without_thread_revision_is_a_validation_error(
    tmp_path: Path, owner: _ThreadOwner
) -> None:
    owner.add(_bundle())
    _services, store, _clock = _wire(db_path=_db(tmp_path))
    client = _client()

    response = client.post(
        "/api/agent/runs",
        json={
            "input": "继续",
            "context": {
                "studyThreadId": "thr-1",
                "contextFingerprint": "x",
                "snapshotAt": "2026-11-18T09:00:00+00:00",
            },
        },
    )

    assert response.status_code == 422
    assert response.json()["detail"]["details"]["missingFields"] == ["threadRevision"]
    assert _nothing_written(store)


def test_preview_of_an_unknown_thread_is_404(tmp_path: Path, owner: _ThreadOwner) -> None:
    _wire(db_path=_db(tmp_path))
    client = _client()

    response = client.get(
        "/api/agent/learning-context", params={"studyThreadId": "thr-missing"}
    )

    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "RESOURCE_NOT_FOUND"


def test_preview_is_read_only(tmp_path: Path, owner: _ThreadOwner) -> None:
    owner.add(_bundle(checkpoints=(_checkpoint(),)))
    _services, store, _clock = _wire(db_path=_db(tmp_path))
    client = _client()

    response = client.get(
        "/api/agent/learning-context", params={"studyThreadId": "thr-1"}
    )

    assert response.status_code == 200
    assert _nothing_written(store)


def test_run_accepts_matching_central_workbench_and_renders_it_in_prompt(
    tmp_path: Path, owner: _ThreadOwner
) -> None:
    runtime = FakeRuntime(
        outcome=RuntimeOutcome(
            finish_reason=FinishReason.COMPLETED, final_response="收到"
        )
    )
    services, _store, _clock = _wire(db_path=_db(tmp_path), runtime=runtime)
    conversation = services.conversations.create(title="线程对话")
    owner.add(_bundle(conversation_id=conversation.id))
    client = _client()
    stamp = client.get(
        "/api/agent/learning-context", params={"studyThreadId": "thr-1"}
    ).json()["stamp"]

    created = client.post(
        "/api/agent/runs",
        json={
            "input": "当前这一步是什么意思？",
            "context": {
                "studyThreadId": "thr-1",
                **stamp,
                "centralWorkbench": {
                    "threadId": "thr-1",
                    "tab": "explainer",
                    "artifact": {
                        "artifactId": "art_central_1",
                        "revision": 2,
                        "title": "二分查找演示",
                        "kind": "interactive_html",
                        "summary": "每次折半缩小范围。",
                        "currentStep": {
                            "step": 2,
                            "total": 4,
                            "label": "比较中点",
                            "text": "目标小于中点，保留左半段。",
                            "page": 3,
                        },
                    },
                },
            },
        },
    )

    assert created.status_code == 202, created.text
    run_id = created.json()["runId"]
    record = _store.get_run(run_id)
    assert record is not None
    assert record.context["centralWorkbench"]["threadId"] == "thr-1"
    assert record.context["centralWorkbench"]["artifact"]["artifactId"] == "art_central_1"
    rendered = prompt.render_prompt(
        user_input="当前这一步是什么意思？",
        central_workbench=record.context["centralWorkbench"],
    )
    assert "二分查找演示" in rendered
    assert "art_central_1" in rendered
    assert "当前可视化步骤：2/4 · 比较中点" in rendered
    assert "目标小于中点，保留左半段。" in rendered


def test_run_rejects_mismatched_central_workbench_thread_before_writing(
    tmp_path: Path, owner: _ThreadOwner
) -> None:
    services, store, _clock = _wire(db_path=_db(tmp_path))
    conversation = services.conversations.create(title="线程对话")
    owner.add(_bundle(conversation_id=conversation.id))
    client = _client()
    stamp = client.get(
        "/api/agent/learning-context", params={"studyThreadId": "thr-1"}
    ).json()["stamp"]

    response = client.post(
        "/api/agent/runs",
        json={
            "input": "现在看的是什么？",
            "context": {
                "studyThreadId": "thr-1",
                **stamp,
                "centralWorkbench": {
                    "threadId": "thr-other",
                    "tab": "explainer",
                    "artifact": None,
                },
            },
        },
    )

    assert response.status_code == 422, response.text
    assert store.list_runs_in_states(frozenset(RUN_STATE_ORDER)) == []
