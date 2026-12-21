"""BA-4: a thread-bound run adopts the newest note instead of going stale.

What these tests fix (and what they must keep refusing):

* the artifact note is auto-saved while the preview is on screen, and the thread
  revision advances whenever a checkpoint is recorded. A **forward** move of
  ``noteRevision``/``threadRevision`` is adopted: the run sends the latest note,
  and the exact bytes it sends are the ones the prompt renders (no later
  truncation);
* everything else is still refused before any write: a note bound to another
  note id, another thread, a **backwards or non-integer** revision, and every
  identity field (goal intent version, content revision, material fingerprint)
  stay ``STALE_CONTEXT``;
* a selection that is not the thread's own binding (foreign document/unit/note)
  is still ``REVISION_CONFLICT`` (``ContextScopeMismatch``);
* the note window is 2 400 characters: head 800 + exact omission count + tail
  1 600, so a draft's conclusion is not cut off.

The thread owner is faked at the agreed seam
(``study_thread_source.configure_reader``); the note body comes from the real
note owner, so the excerpt really is the current revision.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from app.services import activity_service, note_service
from app.services.agent import learning_context, prompt, study_thread_source
from app.storage.database import init_database

THREAD_ID = "thr-sync"
NOTE_ID = "note-sync"
CONVERSATION_ID = "conv-sync"


class _OwnerError(ValueError):
    def __init__(self, code: str, message: str, status: int = 404) -> None:
        self.code = code
        self.status = status
        super().__init__(message)


class _ThreadOwner:
    """Deterministic stand-in for ``study_thread_service.get_thread_bundle``."""

    def __init__(self) -> None:
        self.bundle: dict | None = None
        self.reads = 0

    def __call__(self, thread_id: str, *, db_path: Path | str, now: str | None = None) -> dict:
        self.reads += 1
        if self.bundle is None or thread_id != self.bundle["thread"]["id"]:
            raise _OwnerError("RESOURCE_NOT_FOUND", "学习线程不存在。", 404)
        return self.bundle


def _bundle(
    *,
    revision: int = 3,
    note_id: str | None = NOTE_ID,
    checkpoints: tuple[dict, ...] = (),
    document_id: str = "doc-1",
    unit_id: str = "unit-1",
    objective_version_id: str | None = None,
) -> dict:
    source = {
        "documentId": document_id,
        "learningUnitId": unit_id,
        "chunkId": "chunk-1",
        "contentRevisionId": "rev-1",
    }
    return {
        "thread": {
            "id": THREAD_ID,
            "title": "实验报告汇报",
            "problemStatement": "讲清温度与反应速率的因果链",
            "revision": revision,
            "updatedAt": "2026-11-18T09:00:00+00:00",
            "createdAt": "2026-11-17T08:00:00+00:00",
            "checkpointSummary": "已修正因果表述",
            "nextAction": "用图 3 再讲一次",
            "sourceRef": source,
            "noteId": note_id,
            "conversationId": CONVERSATION_ID,
            "reviewSessionId": None,
            "objectiveVersionId": objective_version_id,
        },
        "artifactNoteState": {"status": "ready", "note": None},
        "sourceState": {"status": "ready", "source": source},
        "checkpoints": list(checkpoints),
        "activeChallenge": None,
        "schedule": None,
    }


def _checkpoint(entry_id: str, quote: str, created_at: str) -> dict:
    return {
        "id": entry_id,
        "sequence": 1,
        "entryKind": "correction",
        "learnerQuote": quote,
        "evidenceQuote": None,
        "checkpointSummary": None,
        "nextAction": None,
        "source": None,
        "noteId": NOTE_ID,
        "noteRevision": 1,
        "createdAt": created_at,
    }


@pytest.fixture()
def owner(monkeypatch: pytest.MonkeyPatch) -> _ThreadOwner:
    reader = _ThreadOwner()
    study_thread_source.configure_reader(reader)
    # The material owner would need a parsed document; it is not what this file
    # tests, so the bound unit reads as a fixed, readable excerpt.
    monkeypatch.setattr(
        learning_context.document_reading,
        "read_learning_unit",
        lambda document_id, unit_id, *, db_path: {
            "documentId": document_id,
            "learningUnitId": unit_id,
            "contentRevisionId": "rev-1",
            "documentTitle": "实验报告",
            "unitTitle": "结果与讨论",
            "status": "RESOLVED",
            "blocks": [{"id": "b1", "text": "MAT 温度升高使速率上升。", "sources": []}],
            "limitations": [],
        },
    )
    yield reader
    study_thread_source.reset_reader()


def _db(tmp_path: Path, *, body: str = "第一段讲稿。") -> Path:
    db_path = tmp_path / "thread-sync.sqlite3"
    init_database(db_path)
    note_service.create_note(
        db_path=db_path, note_id=NOTE_ID, title="汇报讲稿", body_markdown=body
    )
    return db_path


def _resolve(db_path: Path, **kwargs):
    return learning_context.resolve_learning_context(
        db_path=db_path, study_thread_id=THREAD_ID, **kwargs
    )


def _save_note(db_path: Path, body: str, *, expected_revision: int, key: str) -> None:
    note_service.update_note(
        NOTE_ID,
        expected_revision=expected_revision,
        body_markdown=body,
        db_path=db_path,
        idempotency_key=key,
    )


# ---------------------------------------------------------------------------
# Forward drift is adopted
# ---------------------------------------------------------------------------


def test_auto_saved_note_revision_is_adopted_and_the_newest_body_is_sent(
    tmp_path: Path, owner: _ThreadOwner
) -> None:
    owner.bundle = _bundle()
    db_path = _db(tmp_path)
    preview = _resolve(db_path)

    _save_note(db_path, "第二段讲稿，补上了结论。", expected_revision=1, key="auto-save-1")
    run = _resolve(db_path, snapshot_at=str(preview.stamp()["snapshotAt"]))

    # No refusal: the thread's own content moved forward.
    learning_context.require_same_context(preview.stamp(), run)

    # ...and the text the run sends is the newest revision, not the previewed one.
    assert run.stamp()["noteRevision"] == 2
    assert "第二段讲稿，补上了结论。" in prompt.render_context_sections(run._model_view())
    assert "第一段讲稿。" not in prompt.render_context_sections(run._model_view())
    assert run.stamp()["noteFingerprint"] == run.thread.note.fingerprint


def test_new_checkpoint_advancing_the_thread_revision_is_adopted(
    tmp_path: Path, owner: _ThreadOwner
) -> None:
    owner.bundle = _bundle(checkpoints=(_checkpoint("cp-1", "旧的原话", "2026-11-17T09:00:00+00:00"),))
    db_path = _db(tmp_path)
    preview = _resolve(db_path)

    owner.bundle = _bundle(
        revision=4,
        checkpoints=(
            _checkpoint("cp-1", "旧的原话", "2026-11-17T09:00:00+00:00"),
            _checkpoint("cp-2", "新补充的原话", "2026-11-18T09:00:00+00:00"),
        ),
    )
    run = _resolve(db_path, snapshot_at=str(preview.stamp()["snapshotAt"]))

    learning_context.require_same_context(preview.stamp(), run)
    assert run.stamp()["threadRevision"] == 4
    rendered = prompt.render_context_sections(run._model_view())
    assert "新补充的原话" in rendered
    assert "旧的原话" in rendered


def test_note_revision_advance_without_a_body_change_is_still_adopted(
    tmp_path: Path, owner: _ThreadOwner
) -> None:
    owner.bundle = _bundle()
    db_path = _db(tmp_path)
    preview = _resolve(db_path)
    # Same text, new revision: the digest cannot change, only the revision does.
    _save_note(db_path, "第一段讲稿。", expected_revision=1, key="noop-save")
    run = _resolve(db_path, snapshot_at=str(preview.stamp()["snapshotAt"]))

    learning_context.require_same_context(preview.stamp(), run)
    assert run.stamp()["noteRevision"] == 2


def test_adopted_drift_reports_which_revisions_moved(
    tmp_path: Path, owner: _ThreadOwner
) -> None:
    owner.bundle = _bundle()
    db_path = _db(tmp_path)
    preview = _resolve(db_path)
    _save_note(db_path, "改过的讲稿。", expected_revision=1, key="drift-report")
    run = _resolve(db_path, snapshot_at=str(preview.stamp()["snapshotAt"]))

    assert learning_context._adopted_thread_drift(preview.stamp(), run.stamp()) is True
    assert (
        learning_context._adopted_thread_drift(run.stamp(), preview.stamp()) is False
    )


# ---------------------------------------------------------------------------
# Everything else still refuses
# ---------------------------------------------------------------------------


def test_backwards_revision_is_not_drift_and_is_refused(
    tmp_path: Path, owner: _ThreadOwner
) -> None:
    owner.bundle = _bundle()
    db_path = _db(tmp_path)
    run = _resolve(db_path)
    fabricated = run.stamp() | {"threadRevision": run.stamp()["threadRevision"] + 2}

    with pytest.raises(learning_context.ContextUnavailable) as raised:
        learning_context.require_same_context(fabricated, run)
    assert raised.value.code == "STALE_CONTEXT"
    assert "threadRevision" in raised.value.detail["staleFields"]


@pytest.mark.parametrize("bad_revision", ["3", 3.0, True, -1])
def test_non_integer_revision_is_an_invalid_version_not_drift(
    tmp_path: Path, owner: _ThreadOwner, bad_revision: object
) -> None:
    owner.bundle = _bundle()
    db_path = _db(tmp_path)
    run = _resolve(db_path)
    stamp = run.stamp() | {"noteRevision": bad_revision}

    with pytest.raises(learning_context.ContextUnavailable) as raised:
        learning_context.require_same_context(stamp, run)
    assert "noteRevision" in raised.value.detail["staleFields"]


@pytest.mark.parametrize("bad_revision", [1.0, True])
def test_same_value_float_or_bool_revision_is_refused(
    tmp_path: Path, owner: _ThreadOwner, bad_revision: object
) -> None:
    """``1.0 == 1`` and ``True == 1`` in Python, but neither is a revision."""

    owner.bundle = _bundle()
    db_path = _db(tmp_path)
    run = _resolve(db_path)
    # The values are *equal* to the current revisions: only a type-aware
    # comparison can tell that the owner never wrote them.
    assert run.stamp()["noteRevision"] == 1
    assert run.stamp()["threadRevision"] == 3

    for field, value in (
        ("noteRevision", bad_revision),
        ("threadRevision", 3.0 if not isinstance(bad_revision, bool) else bad_revision),
    ):
        stamp = run.stamp() | {field: value}
        with pytest.raises(learning_context.ContextUnavailable) as raised:
            learning_context.require_same_context(stamp, run)
        assert raised.value.code == "STALE_CONTEXT"
        assert field in raised.value.detail["staleFields"]


def test_revision_equality_is_type_aware() -> None:
    assert learning_context._same_revision(1, 1) is True
    assert learning_context._same_revision(None, None) is True
    assert learning_context._same_revision(None, 1) is False
    assert learning_context._same_revision(1, None) is False
    assert learning_context._same_revision(1.0, 1) is False
    assert learning_context._same_revision(1, 1.0) is False
    assert learning_context._same_revision(True, 1) is False
    assert learning_context._same_revision("1", 1) is False
    assert learning_context._same_revision(2, 1) is False


def test_a_different_thread_is_never_adopted(
    tmp_path: Path, owner: _ThreadOwner
) -> None:
    owner.bundle = _bundle()
    db_path = _db(tmp_path)
    run = _resolve(db_path)
    stamp = run.stamp() | {"studyThreadId": "thr-other", "noteRevision": 9}

    with pytest.raises(learning_context.ContextUnavailable) as raised:
        learning_context.require_same_context(stamp, run)
    assert "studyThreadId" in raised.value.detail["staleFields"]


def test_goal_drift_on_a_thread_run_is_still_refused(
    tmp_path: Path, owner: _ThreadOwner
) -> None:
    owner.bundle = _bundle()
    db_path = _db(tmp_path)
    run = _resolve(db_path)
    stamp = run.stamp() | {"goalIntentVersionNo": 99, "noteRevision": 2}

    with pytest.raises(learning_context.ContextUnavailable) as raised:
        learning_context.require_same_context(stamp, run)
    stale = raised.value.detail["staleFields"]
    assert "goalIntentVersionNo" in stale
    # The actionable list names the tolerated field too, so "look again" is
    # truthful about what changed.
    assert "noteRevision" in stale


def test_material_drift_on_a_thread_run_is_still_refused(
    tmp_path: Path, owner: _ThreadOwner
) -> None:
    owner.bundle = _bundle()
    db_path = _db(tmp_path)
    run = _resolve(db_path)
    stamp = run.stamp() | {"materialFingerprint": "other"}

    with pytest.raises(learning_context.ContextUnavailable) as raised:
        learning_context.require_same_context(stamp, run)
    assert "materialFingerprint" in raised.value.detail["staleFields"]


def test_foreign_document_on_a_thread_is_a_scope_mismatch(
    tmp_path: Path, owner: _ThreadOwner
) -> None:
    owner.bundle = _bundle()
    db_path = _db(tmp_path)

    with pytest.raises(learning_context.ContextScopeMismatch) as raised:
        _resolve(db_path, document_id="doc-other", learning_unit_id="unit-other")
    assert raised.value.code == "REVISION_CONFLICT"
    assert raised.value.detail["mismatchedFields"] == ["documentId", "learningUnitId"]


def test_foreign_note_on_a_thread_is_a_scope_mismatch(
    tmp_path: Path, owner: _ThreadOwner
) -> None:
    owner.bundle = _bundle()
    db_path = _db(tmp_path)

    with pytest.raises(learning_context.ContextScopeMismatch) as raised:
        _resolve(db_path, note_id="note-other")
    assert raised.value.detail["mismatchedFields"] == ["noteId"]


def test_a_context_without_a_thread_keeps_the_strict_rule(
    tmp_path: Path, owner: _ThreadOwner
) -> None:
    owner.bundle = _bundle()
    db_path = _db(tmp_path)
    preview = _resolve(db_path)
    _save_note(db_path, "改过的讲稿。", expected_revision=1, key="strict-no-thread")
    run = _resolve(db_path, snapshot_at=str(preview.stamp()["snapshotAt"]))
    # The stamp no longer names the thread: nothing may be adopted silently.
    detached = {key: value for key, value in preview.stamp().items() if key != "studyThreadId"}
    detached["studyThreadId"] = None

    with pytest.raises(learning_context.ContextUnavailable) as raised:
        learning_context.require_same_context(detached, run)
    assert "studyThreadId" in raised.value.detail["staleFields"]


# ---------------------------------------------------------------------------
# The note window: head 800 + exact omission count + tail 1 600
# ---------------------------------------------------------------------------


def test_note_window_keeps_head_and_tail_and_names_the_omitted_count(
    tmp_path: Path, owner: _ThreadOwner
) -> None:
    owner.bundle = _bundle()
    body = "开" * 900 + "中" * 700 + "尾" * 1_400  # 3 000 characters, over the budget
    context = _resolve(_db(tmp_path, body=body))
    note = context.thread.note

    assert learning_context.MAX_THREAD_NOTE_CHARS == 2_400
    assert learning_context.THREAD_NOTE_HEAD_CHARS == 800
    assert learning_context.THREAD_NOTE_TAIL_CHARS == 1_600
    assert note.truncated is True
    assert note.head_chars == 800
    assert note.tail_chars == 1_600
    assert note.omitted_chars == 600
    assert note.excerpt.startswith(body[:800])
    assert note.excerpt.endswith(body[-1_600:])
    mark = learning_context.THREAD_NOTE_TRUNCATION_MARK.format(omitted=600)
    assert mark in note.excerpt
    assert "600" in mark
    assert note.fingerprint == learning_context.fingerprint(note.excerpt)
    wire = note.to_wire()
    assert wire["limitChars"] == 2_400
    assert wire["omittedChars"] == 600


def test_the_windowed_note_reaches_the_prompt_verbatim(
    tmp_path: Path, owner: _ThreadOwner
) -> None:
    owner.bundle = _bundle()
    body = "开" * 900 + "中" * 700 + "尾" * 1_400
    context = _resolve(_db(tmp_path, body=body))
    note = context.thread.note

    rendered = prompt.render_prompt(
        user_input="继续", learning_context=context._model_view()
    )

    # The full window is in the prompt: head, the honest omission notice and the
    # tail. Nothing after this point may cut it again.
    assert note.excerpt in rendered
    assert rendered.count(note.excerpt) == 1
    assert body[:800] in rendered
    assert body[-1_600:] in rendered
    assert "此处省略 600 字" in rendered
    assert prompt.SECTION_THREAD in rendered


def test_a_note_inside_the_budget_is_not_truncated(
    tmp_path: Path, owner: _ThreadOwner
) -> None:
    owner.bundle = _bundle()
    body = "稿" * learning_context.MAX_THREAD_NOTE_CHARS
    note = _resolve(_db(tmp_path, body=body)).thread.note

    assert note.truncated is False
    assert note.excerpt == body
    assert note.head_chars == learning_context.MAX_THREAD_NOTE_CHARS
    assert note.tail_chars == 0
    assert note.omitted_chars == 0
    assert note.to_wire()["omittedChars"] == 0


def test_the_material_budget_is_unchanged(tmp_path: Path, owner: _ThreadOwner) -> None:
    """BA-4 raised the *note* budget; the material excerpt keeps its own bound."""

    assert learning_context.MAX_MATERIAL_CHARS == 1_200
    assert "headChars" not in learning_context.MaterialContext(
        document_id="doc",
        learning_unit_id="unit",
        content_revision_id=None,
        document_title="",
        unit_title="",
        excerpt="x",
        char_count=1,
        truncated=False,
        unit_status="RESOLVED",
    ).to_wire()


def test_preview_and_send_are_identical_without_drift(
    tmp_path: Path, owner: _ThreadOwner
) -> None:
    owner.bundle = _bundle()
    db_path = _db(tmp_path)
    preview = _resolve(db_path)
    run = _resolve(db_path, snapshot_at=str(preview.stamp()["snapshotAt"]))

    learning_context.require_same_context(preview.stamp(), run)
    assert preview.to_wire() == run.to_wire()


def _record_observation(
    db_path: Path,
    *,
    activity_id: str,
    resource_id: str,
    body: str,
    occurred_at: str,
    key: str,
    observed_revision: str | None = None,
    details: dict | None = None,
    supersedes_id: str | None = None,
) -> dict:
    resource = {"kind": "practice", "id": resource_id}
    try:
        activity_service.get_activity(activity_id, db_path=db_path)
    except activity_service.ActivityError:
        activity_service.start_activity(
            activity_kind="practice",
            resources=[resource],
            activity_id=activity_id,
            started_at=occurred_at,
            db_path=db_path,
        )
    write = activity_service.record_observation(
        activity_id=activity_id,
        resource=resource,
        source_type="app_observed",
        method="practice_pack_submission",
        dedupe_key=key,
        occurred_at=occurred_at,
        observed_revision=observed_revision,
        body=body,
        details=details or {},
        supersedes_id=supersedes_id,
        db_path=db_path,
    )
    return write.observation


def test_recent_observations_stay_inside_thread_objective_and_revision(
    tmp_path: Path, owner: _ThreadOwner
) -> None:
    owner.bundle = _bundle(objective_version_id="ov-1")
    db_path = _db(tmp_path)
    current = _record_observation(
        db_path,
        activity_id=f"activity-pack-{THREAD_ID}",
        resource_id="q-current",
        body="当前修订的观察",
        occurred_at="2026-11-18T10:00:00+00:00",
        observed_revision="rev-1",
        details={"objectiveVersionId": "ov-1"},
        key="obs-current",
    )
    correction = _record_observation(
        db_path,
        activity_id=f"activity-pack-{THREAD_ID}",
        resource_id="q-current",
        body="修正后的观察",
        occurred_at="2026-11-18T10:05:00+00:00",
        observed_revision="rev-1",
        details={"objectiveVersionId": "ov-1"},
        supersedes_id=current["id"],
        key="obs-correction",
    )
    _record_observation(
        db_path,
        activity_id=f"activity-pack-{THREAD_ID}",
        resource_id="q-old-revision",
        body="旧修订的观察",
        occurred_at="2026-11-18T10:06:00+00:00",
        observed_revision="rev-0",
        details={"objectiveVersionId": "ov-1"},
        key="obs-old-revision",
    )
    _record_observation(
        db_path,
        activity_id=f"activity-pack-{THREAD_ID}",
        resource_id="q-other-objective",
        body="另一个目标版本的观察",
        occurred_at="2026-11-18T10:07:00+00:00",
        observed_revision="rev-1",
        details={"objectiveVersionId": "ov-2"},
        key="obs-other-objective",
    )
    _record_observation(
        db_path,
        activity_id="activity-pack-thr-other",
        resource_id="q-other-thread",
        body="另一个线程的观察",
        occurred_at="2026-11-18T10:08:00+00:00",
        observed_revision="rev-1",
        details={"objectiveVersionId": "ov-1"},
        key="obs-other-thread",
    )

    context = _resolve(db_path)
    recent = context.to_wire()["recentObservations"]

    assert recent["state"] == "records"
    ids = [item["id"] for item in recent["items"]]
    assert ids == [correction["id"], current["id"]]
    newest = recent["items"][0]
    assert newest["sourceType"] == "app_observed"
    assert newest["method"] == "practice_pack_submission"
    assert newest["occurredAt"] == "2026-11-18T10:05:00+00:00"
    assert newest["supersedesId"] == current["id"]
    assert len(newest["stamp"]) == 64
    assert recent["scope"] == {
        "studyThreadId": THREAD_ID,
        "objectiveVersionId": "ov-1",
        "contentRevisionId": "rev-1",
        "learningUnitId": "unit-1",
        "documentId": "doc-1",
    }
    assert recent["missingDimensions"] == []
    assert context.stamp()["contextFingerprint"] == prompt.context_fingerprint(
        context._model_view()
    )
    rendered = prompt.render_context_sections(context._model_view())
    assert prompt.SECTION_RECENT_OBSERVATIONS in rendered
    assert "修正后的观察" in rendered
    assert correction["id"] in rendered
    assert "不是证据" in rendered


def test_recent_observations_are_bounded_and_report_omitted(
    tmp_path: Path, owner: _ThreadOwner
) -> None:
    owner.bundle = _bundle(objective_version_id="ov-1")
    db_path = _db(tmp_path)
    for index in range(7):
        _record_observation(
            db_path,
            activity_id=f"activity-pack-{THREAD_ID}",
            resource_id=f"q-{index}",
            body=f"观察 {index}",
            occurred_at=f"2026-11-18T10:0{index}:00+00:00",
            observed_revision="rev-1",
            details={"objectiveVersionId": "ov-1"},
            key=f"obs-bounded-{index}",
        )

    recent = _resolve(db_path).recent_observations

    assert recent["state"] == "records"
    assert len(recent["items"]) == learning_context.MAX_RECENT_OBSERVATIONS
    assert recent["omitted"] == 2
    assert recent["count"] == 7
    assert recent["items"][0]["body"] == "观察 6"


def test_a_new_observation_changes_the_context_fingerprint_and_stamp(
    tmp_path: Path, owner: _ThreadOwner
) -> None:
    owner.bundle = _bundle(objective_version_id="ov-1")
    db_path = _db(tmp_path)
    first = _resolve(db_path)

    assert first.recent_observations["state"] == "no_records"

    _record_observation(
        db_path,
        activity_id=f"activity-pack-{THREAD_ID}",
        resource_id="q-new",
        body="新提交的观察",
        occurred_at="2026-11-18T11:00:00+00:00",
        observed_revision="rev-1",
        details={"objectiveVersionId": "ov-1"},
        key="obs-new",
    )
    second = _resolve(db_path, snapshot_at=str(first.stamp()["snapshotAt"]))

    assert second.stamp()["contextFingerprint"] != first.stamp()["contextFingerprint"]
    with pytest.raises(learning_context.ContextUnavailable) as raised:
        learning_context.require_same_context(first.stamp(), second)
    assert raised.value.detail["staleFields"] == ["contextFingerprint"]
