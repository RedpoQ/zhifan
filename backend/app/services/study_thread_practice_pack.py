"""Generate, select, read, and submit versions of a structured practice pack."""
from __future__ import annotations

import os
import sqlite3
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from app.models.hint_state import HINT_STATE_SHOWN
from app.models.question_delivery import LearnerTextContractError
from app.services import question_service
from app.services.hint_state_projection import (
    hint_fingerprint_fields,
    practice_pack_hint_state,
)
from app.services.study_thread_common import (
    ALREADY_APPLIED,
    APPLIED,
    MAX_ID_LENGTH,
    MAX_SUMMARY_LENGTH,
    StudyThreadError,
    load_json,
    now_iso,
    optional_text,
    readable_thread_connection,
    require_id,
    require_thread,
    writable_thread_connection,
)

# The model call itself (attempt + feedback retry) lives in its own module; the
# names are re-exported here because this service owns the pack command that
# ``study_thread_service`` imports them for.
from app.services.study_thread_pack_generation import (
    generate_compliant_pack,
    generate_pack_from_model,
)
from app.services.study_thread_pack_items import (
    PACK_KIND_SHORT_ANSWER,
    normalize_pack,
    pack_learner_delivery,
    pack_to_questions,
    submit_pack_answer_in_tx,
)
from app.services.study_thread_pack_submission import (
    answered_text,
    record_observation_in_tx,
    schedule_answer_in_tx,
    submission_facts,
    submission_receipt,
)
from app.services.study_thread_pack_target import (
    MAX_PACK_SOURCE_CHARS,
    PackTarget,
    objective_version_is_sealed,
    read_explainer_context,
    read_pack_inputs,
    require_pack_target,
    resolve_pack_target,
)
from app.services.study_thread_receipts import (
    PRACTICE_PACK_RECEIPT_PREFIX,
    fingerprint_payload,
    replay_receipt,
    require_key,
    store_receipt,
)
from app.services.study_thread_scope import source_status
from app.storage.study_thread_repository import (
    find_active_pack_receipt,
    latest_thread_command_receipt,
    list_practice_pack_submission_receipts,
)

PACK_COMMAND = "generate_structured_practice_pack"
SUBMIT_ITEM_COMMAND = "submit_practice_pack_item"
MAX_PACK_NOTE_CHARS = 2200


def pack_receipt_key(thread_id: str, fingerprint: str) -> str:
    return f"{PRACTICE_PACK_RECEIPT_PREFIX}{thread_id}:{fingerprint[:24]}"


def pack_content_fingerprint(
    *,
    thread_id: str,
    unit_id: str | None,
    content_revision_id: str,
    objective_version_id: str | None = None,
) -> str:
    """Cache identity: target identity + its revision, never the note.

    An ordinary note edit must not invalidate a committed pack (coordinator's
    cache contract); only a document reprocess (new ``contentRevisionId``) or a
    different chapter changes this key. An Objective pack is keyed by the sealed
    version instead, so sealing a new version makes a new identity.

    The Objective key joins the payload only when there is one: a Unit pack's
    payload therefore stays byte-identical to the pre-#718 one, so a receipt that
    was committed before this change keeps its exact identity and a replay is
    ``ALREADY_APPLIED``, never ``IDEMPOTENCY_CONFLICT`` (#724 review).
    """
    payload: dict[str, Any] = {
        "op": "structured_practice_pack",
        "threadId": thread_id,
        "unitId": unit_id,
        "contentRevisionId": content_revision_id,
    }
    if objective_version_id is not None:
        payload["objectiveVersionId"] = objective_version_id
    return fingerprint_payload(payload)


def _pack_regenerate_fingerprint(
    *,
    thread_id: str,
    target: PackTarget,
    focus_hint: str | None,
) -> str:
    """Retry identity for an explicit ``regenerate=true`` request.

    Unlike the content cache this covers the client's ``idempotencyKey`` binding:
    the same key + same request replays the committed pack (no second model call,
    no second set of questions); the same key with a different hint/chapter is
    ``IDEMPOTENCY_CONFLICT``.

    Like :func:`pack_content_fingerprint`, the Objective key joins the payload
    only for an Objective target, so a ``regenerate=true`` receipt committed
    before #718 keeps its identity and replays instead of conflicting.
    """
    payload: dict[str, Any] = {
        "op": "regenerate_structured_practice_pack",
        "threadId": thread_id,
        "unitId": target.unit_id,
        "contentRevisionId": target.content_revision_id,
        "focusHint": focus_hint or "",
    }
    if target.objective_version_id is not None:
        payload["objectiveVersionId"] = target.objective_version_id
    return fingerprint_payload(payload)


def _pack_version_id(*, key: str, request_fingerprint: str) -> str:
    """Identity of one appended pack version: command key **and** payload.

    A ``regenerate=true`` version is a client command, not a content cache: two
    requests for the same chapter with the same ``focusHint`` but different
    ``idempotencyKey`` are two versions and must get two disjoint id sets. Had
    the id come from the bare ``request_fingerprint`` (which deliberately excludes
    the key), the second version would re-use the first one's item/question/card
    ids and its Question insert would hit the primary key of the live pack.

    Derived values are stable per ``(key, payload)``, so a retry cannot invent a
    third identity, and the legacy ``regenerate=false`` id (``fingerprint``) is
    untouched, keeping already-persisted packs and receipts valid.
    """
    return "practice-pack-" + fingerprint_payload(
        {
            "op": "structured_practice_pack_version",
            "key": key,
            "requestFingerprint": request_fingerprint,
        }
    )[:16]


def _pack_response(
    status: str, *, thread_id: str, target: PackTarget, pack: Mapping[str, Any]
) -> dict[str, Any]:
    """POST answer shape: ``status`` + the identity the client declares.

    The pack goes through :func:`pack_learner_delivery`, the same projection
    ``GET`` uses, so a generate response cannot leak the answer key a read of the
    same pack withholds (#524 F1). ``unitId``/``objectiveVersionId`` state which
    of the two targets this pack belongs to; exactly one of them is set.
    """
    return {
        "status": status,
        "threadId": thread_id,
        "unitId": target.unit_id,
        "objectiveVersionId": target.objective_version_id,
        "explainerArtifactId": (
            None if target.explainer is None else target.explainer.artifact_id
        ),
        "explainerRevision": (
            None if target.explainer is None else target.explainer.revision
        ),
        "pack": pack_learner_delivery(pack),
    }


def _find_active_pack(
    conn: sqlite3.Connection, thread_id: str, target: PackTarget
) -> dict[str, Any] | None:
    """The single active pack version for the resolved scope, or ``None``.

    The scope filter and the "latest" choice happen in storage, before any row
    limit: a thread with many receipts from other chapters/revisions cannot hide
    the active pack, and the order is the append-only ``rowid`` (not wall-clock
    ``created_at``). Both ``GET`` and pack submission resolve through this
    function, so they read the same version. Regeneration appends a new receipt;
    a failed generation writes nothing, so the previous pack stays active.
    Append-only receipts mean the old pack's questions and Attempt/FSRS history
    are never rewritten.
    """
    fingerprint = pack_content_fingerprint(
        thread_id=thread_id,
        unit_id=target.unit_id,
        objective_version_id=target.objective_version_id,
        content_revision_id=target.content_revision_id,
    )
    if target.is_explainer:
        return _find_active_explainer_pack(conn, thread_id, target)
    row = find_active_pack_receipt(
        conn,
        thread_id=thread_id,
        command=PACK_COMMAND,
        unit_id=target.unit_id or "",
        objective_version_id=target.objective_version_id or "",
        content_revision_id=target.content_revision_id,
        legacy_key=pack_receipt_key(thread_id, fingerprint),
        legacy_fingerprint=fingerprint,
    )
    if row is None:
        return None
    result = load_json(row["result_json"], None)
    if not isinstance(result, dict) or not isinstance(result.get("pack"), dict):
        return None
    return result["pack"]


def _find_active_explainer_pack(
    conn: sqlite3.Connection, thread_id: str, target: PackTarget
) -> dict[str, Any] | None:
    """The active pack of the *current* explanation revision (#782).

    An explainer pack names no chapter and no sealed version, so its receipt
    records neither identity field and the scope query above can never match it.
    Its identity is the explainer's own: the newest pack receipt of this thread is
    the active pack only while it was generated from the artifact revision the
    thread has now. Regenerating the explanation therefore retires the previous
    pack's questions instead of serving them against a new explanation.
    """

    row = latest_thread_command_receipt(conn, thread_id, PACK_COMMAND)
    if row is None:
        return None
    result = load_json(row["result_json"], None)
    if not isinstance(result, dict) or not isinstance(result.get("pack"), dict):
        return None
    if str(result.get("contentRevisionId") or "") != target.content_revision_id:
        return None
    return result["pack"]


def _load_current_pack(
    conn: sqlite3.Connection, thread: sqlite3.Row
) -> tuple[PackTarget, dict[str, Any]]:
    """``(target, pack)`` for this thread's current chapter revision / version."""
    target = require_pack_target(conn, thread)
    pack = _find_active_pack(conn, str(thread["id"]), target)
    if pack is None:
        raise StudyThreadError(
            "RESOURCE_NOT_FOUND", "该线程还没有可用题包，请先生成。", 404
        )
    return target, pack


def generate_structured_practice_pack(
    thread_id: str,
    *,
    db_path: Path | str,
    focus_hint: str | None = None,
    regenerate: bool = False,
    idempotency_key: str | None = None,
    read_inputs: Callable[
        ..., tuple[PackTarget, str, dict[str, Any] | None]
    ] = read_pack_inputs,
    generate: Callable[..., dict[str, Any]] = generate_pack_from_model,
) -> dict[str, Any]:
    """Generate or read the thread's active structured practice pack.

    Two modes share one append-only receipt log and one active-version rule:

    * legacy ``regenerate=false`` (an empty ``{}`` POST included) is
      content-addressed by ``(thread, target)`` — a Unit plus its document
      revision, or a sealed Objective version (#718): the active pack replays
      without a model call, and an ordinary note edit never invalidates it. Only
      when no pack is active does it generate the first one.
    * ``regenerate=true`` requires a client ``idempotencyKey`` and appends a new
      pack version, keeping the previous pack's questions and Attempt/FSRS rows
      untouched. A retry with the same key replays the committed pack (no second
      model call, no duplicate questions); a different payload under the same key
      is ``IDEMPOTENCY_CONFLICT``. A failed generation writes nothing, so the
      previous pack stays active. The new version's pack/item/question/card ids
      are derived from ``(key, request fingerprint)`` — see
      :func:`_pack_version_id` — so two distinct keys never collide with the
      live pack's Question primary keys.

    ``GET`` (``get_practice_pack``) and pack submission resolve the same active
    version through :func:`_find_active_pack`; GET never generates or writes.

    The scope is rechecked under the write lock, before anything is inserted: a
    thread whose chapter/revision/version moved during the model call is
    ``RESOURCE_CHANGED`` (409), and the model inputs snapshotted above are not
    read again for that check.
    """
    identifier = require_id(thread_id, what="学习线程标识")
    focus = optional_text(
        focus_hint,
        code="INVALID_STUDY_THREAD_INPUT",
        message="出题提示不能为空。",
        max_length=MAX_SUMMARY_LENGTH,
    )
    regenerating = bool(regenerate)
    key = require_key(idempotency_key) if regenerating else None

    with readable_thread_connection(db_path) as conn:
        thread = require_thread(conn, identifier)
        # A cache hit or retry uses the stored source pointer and receipt. Only
        # a miss below opens the chapter text and note body.
        target = require_pack_target(conn, thread)
        fingerprint = pack_content_fingerprint(
            thread_id=identifier,
            unit_id=target.unit_id,
            objective_version_id=target.objective_version_id,
            content_revision_id=target.content_revision_id,
        )
        if regenerating:
            assert key is not None
            request_fingerprint = _pack_regenerate_fingerprint(
                thread_id=identifier,
                target=target,
                focus_hint=focus,
            )
            replayed = replay_receipt(conn, key, request_fingerprint)
            if replayed is not None:
                return _pack_response(
                    ALREADY_APPLIED,
                    thread_id=identifier,
                    target=target,
                    pack=replayed["pack"],
                )
            pack_id = _pack_version_id(
                key=key, request_fingerprint=request_fingerprint
            )
        else:
            active = _find_active_pack(conn, identifier, target)
            if active is not None:
                return _pack_response(
                    ALREADY_APPLIED,
                    thread_id=identifier,
                    target=target,
                    pack=active,
                )
            pack_id = f"practice-pack-{fingerprint[:16]}"

        _, source_text, note = read_inputs(conn, thread)
        explainer = target.explainer or read_explainer_context(
            thread_id=identifier, db_path=db_path
        )
        note_markdown = (
            ""
            if note is None or note.get("deletedAt") is not None
            else str(note.get("bodyMarkdown") or "")
        )
        snapshot = {
            "task": str(thread["problem_statement"] or "")[:1000],
            "sourceText": source_text[:MAX_PACK_SOURCE_CHARS],
            "noteDraft": note_markdown[:MAX_PACK_NOTE_CHARS],
            "explainer": None if explainer is None else explainer.prompt_payload(),
        }
        # The pack belongs to this thread, so its model calls follow the thread's
        # conversation (#520). Read from the same row snapshot as the inputs; a
        # thread without one keeps the process-wide id.
        conversation_id = thread["conversation_id"]

    # One model call, plus one feedback retry when the reply breaks a pack rule
    # (#449); both attempts go through ``generate``, so both are accounted the
    # same way. A reply that breaks a rule twice raises its own reason here.
    normalized = generate_compliant_pack(
        snapshot,
        focus_hint=focus,
        generate=generate,
        validate=lambda raw: normalize_pack(
            pack_id=pack_id,
            thread_id=identifier,
            unit_id=target.unit_id,
            objective_version_id=target.objective_version_id,
            explainer_artifact_id=(
                None if target.explainer is None else target.explainer.artifact_id
            ),
            explainer_revision=(
                0 if target.explainer is None else target.explainer.revision
            ),
            raw=raw,
        ),
        conversation_id=conversation_id,
    )
    questions = pack_to_questions(
        normalized,
        unit_id=target.unit_id,
        content_revision_id=(
            None
            if target.is_explainer
            else (target.content_revision_id or None)
        ),
    )
    timestamp = now_iso()

    with writable_thread_connection(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        thread = require_thread(conn, identifier)
        target_now = require_pack_target(conn, thread)
        fingerprint_now = pack_content_fingerprint(
            thread_id=identifier,
            unit_id=target_now.unit_id,
            objective_version_id=target_now.objective_version_id,
            content_revision_id=target_now.content_revision_id,
        )
        if regenerating:
            assert key is not None
            request_fingerprint_now = _pack_regenerate_fingerprint(
                thread_id=identifier,
                target=target_now,
                focus_hint=focus,
            )
            if request_fingerprint_now != request_fingerprint:
                raise StudyThreadError(
                    "RESOURCE_CHANGED",
                    "资料版本或章节已变化，请重新生成题包。",
                    409,
                )
            replayed = replay_receipt(conn, key, request_fingerprint_now)
            if replayed is not None:
                return _pack_response(
                    ALREADY_APPLIED,
                    thread_id=identifier,
                    target=target_now,
                    pack=replayed["pack"],
                )
            receipt_key = key
        else:
            active = _find_active_pack(conn, identifier, target_now)
            if active is not None:
                return _pack_response(
                    ALREADY_APPLIED,
                    thread_id=identifier,
                    target=target_now,
                    pack=active,
                )
            if fingerprint_now != fingerprint:
                raise StudyThreadError(
                    "RESOURCE_CHANGED",
                    "资料版本或章节已变化，请重新生成题包。",
                    409,
                )
            receipt_key = pack_receipt_key(identifier, fingerprint_now)
            request_fingerprint_now = fingerprint_now
        try:
            question_service.save_questions_in_connection(conn, questions)
        except (LearnerTextContractError, ValueError) as exc:
            raise StudyThreadError(
                "MODEL_GENERATION_FAILED",
                "模型返回的题面无法形成可判题的契约，请重新生成。",
                503,
            ) from exc
        result = {
            "pack": normalized,
            "threadId": identifier,
            "unitId": target_now.unit_id,
            "objectiveVersionId": target_now.objective_version_id,
            "contentRevisionId": target_now.content_revision_id,
        }
        store_receipt(
            conn,
            key=receipt_key,
            thread_id=identifier,
            command=PACK_COMMAND,
            fingerprint=request_fingerprint_now,
            result=result,
            timestamp=timestamp,
        )
        conn.commit()
    return _pack_response(
        APPLIED,
        thread_id=identifier,
        target=target_now,
        pack=normalized,
    )


def get_practice_pack(thread_id: str, *, db_path: Path | str) -> dict[str, Any]:
    """Pure read of the committed pack. Never generates, writes or calls a model.

    The delivered pack is the pre-submit projection
    (:func:`pack_learner_delivery`): a read never answers the items it lists. The
    committed receipt keeps the frozen options, which submission reads through
    :func:`_load_current_pack`.
    """
    identifier = require_id(thread_id, what="学习线程标识")
    with readable_thread_connection(db_path) as conn:
        thread = require_thread(conn, identifier)
        target = resolve_pack_target(conn, thread)
        if target is None:
            return {
                "threadId": identifier,
                "unitId": None,
                "objectiveVersionId": None,
                "explainerArtifactId": None,
                "explainerRevision": None,
                "status": "missing",
                "pack": None,
                "reason": "thread_has_no_source_unit",
                "submissions": {},
            }
        if target.is_explainer:
            return _pack_read(conn, identifier, target)
        if target.objective_version_id is not None:
            if not objective_version_is_sealed(conn, target.objective_version_id):
                return {
                    "threadId": identifier,
                    "unitId": None,
                    "objectiveVersionId": target.objective_version_id,
                    "explainerArtifactId": None,
                    "explainerRevision": None,
                    "status": "missing",
                    "pack": None,
                    "reason": "objective_version_unavailable",
                    "submissions": {},
                }
            return _pack_read(conn, identifier, target)
        status, detail = source_status(conn, load_json(thread["source_json"], None))
        if status != "ready":
            return {
                "threadId": identifier,
                "unitId": target.unit_id,
                "objectiveVersionId": None,
                "explainerArtifactId": None,
                "explainerRevision": None,
                "status": "missing",
                "pack": None,
                "reason": f"source_{status}",
                "detail": detail,
                "submissions": {},
            }
        return _pack_read(conn, identifier, target)


def _pack_read(
    conn: sqlite3.Connection, thread_id: str, target: PackTarget
) -> dict[str, Any]:
    """The read answer for a resolved target: a delivered pack or "not generated".

    A sealed Objective target has no document revision to go stale and no chapter
    text to lose, so its only unusable state is a version that is no longer a
    sealed row; :func:`get_practice_pack` answers that before reading a pack. The
    explainer target's liveness is its own artifact revision (#782), which the
    active-pack lookup compares.
    """
    pack = _find_active_pack(conn, thread_id, target)
    identity = {
        "threadId": thread_id,
        "unitId": target.unit_id,
        "objectiveVersionId": target.objective_version_id,
        "explainerArtifactId": (
            None if target.explainer is None else target.explainer.artifact_id
        ),
        "explainerRevision": (
            None if target.explainer is None else target.explainer.revision
        ),
    }
    if pack is None:
        return {**identity, "status": "missing", "pack": None,
                "reason": "not_generated", "submissions": {}}
    return {
        **identity,
        "status": "ready",
        "pack": pack_learner_delivery(pack),
        "submissions": _pack_submissions(conn, thread_id, pack),
    }


def _pack_submissions(
    conn: sqlite3.Connection, thread_id: str, pack: Mapping[str, Any]
) -> dict[str, dict[str, Any]]:
    item_ids = [str(item["itemId"]) for item in pack.get("items") or []]
    submissions: dict[str, dict[str, Any]] = {}
    pack_id = str(pack.get("packId") or "") or None
    for row in list_practice_pack_submission_receipts(
        conn, thread_id=thread_id, item_ids=item_ids
    ):
        result = load_json(row["result_json"], None)
        if isinstance(result, dict) and result.get("itemId") in item_ids:
            item_id = str(result["itemId"])
            enriched = {
                **result,
                "hintState": practice_pack_hint_state(
                    result,
                    thread_id=thread_id,
                    item_id=item_id,
                    pack_id=pack_id,
                ),
            }
            submissions[item_id] = enriched
    return submissions


def _find_pack_item(pack: Mapping[str, Any], item_id: str) -> dict[str, Any]:
    for item in pack.get("items") or []:
        if item.get("itemId") == item_id:
            return item
    raise StudyThreadError("RESOURCE_NOT_FOUND", "题包中没有这道题。", 404)


def _pack_group_hint_shown(
    conn: sqlite3.Connection, thread_id: str, pack: Mapping[str, Any]
) -> bool:
    item_ids = [str(item["itemId"]) for item in pack.get("items") or []]
    pack_id = str(pack.get("packId") or "") or None
    for row in list_practice_pack_submission_receipts(
        conn, thread_id=thread_id, item_ids=item_ids
    ):
        result = load_json(row["result_json"], None)
        if not isinstance(result, dict):
            continue
        state = practice_pack_hint_state(
            result,
            thread_id=thread_id,
            item_id=str(result.get("itemId") or ""),
            pack_id=pack_id,
        )
        if state["state"] == HINT_STATE_SHOWN:
            return True
    return False


def submit_practice_pack_item(
    thread_id: str,
    item_id: str,
    *,
    db_path: Path | str,
    idempotency_key: str,
    selected_key: str | None = None,
    selected_keys: list[str] | None = None,
    text: str | None = None,
    hint_used: bool | None = None,
) -> dict[str, Any]:
    """Submit one pack item and judge it with its own frozen standard.

    One ``BEGIN IMMEDIATE`` transaction commits the Attempt + (on wrong/hint)
    weakness, the learning observation, the FSRS rating and the command receipt
    together - a failure in any owner rolls everything back and a retry replays
    the committed receipt exactly once. A new key for an item that already has a
    committed receipt is rejected before any Attempt write.

    A closed item arrives as option keys (``selectedKey`` is the single-choice
    spelling kept for existing clients); a short answer arrives as ``text`` and
    is recorded as unjudged.
    """
    identifier = require_id(thread_id, what="学习线程标识")
    item_identifier = require_id(item_id, what="题包题目标识")
    key = require_key(idempotency_key)
    single = optional_text(
        selected_key,
        code="INVALID_RESPONSE",
        message="所选选项不能为空。",
        max_length=MAX_ID_LENGTH,
    )
    requested_keys = [
        str(value).strip() for value in (selected_keys or []) if str(value).strip()
    ]
    if single is not None and requested_keys:
        raise StudyThreadError(
            "INVALID_RESPONSE", "所选选项只接受一种提交形状。", 422
        )
    keys = [single] if single is not None else requested_keys
    answer_text = (text or "").strip()
    if not keys and not answer_text:
        raise StudyThreadError(
            "INVALID_RESPONSE", "题包题目必须提交所选选项或作答文本。", 422
        )
    fingerprint = fingerprint_payload(
        {
            "op": "submit_practice_pack_item",
            "threadId": identifier,
            "itemId": item_identifier,
            "selectedKey": single,
            "selectedKeys": requested_keys,
            "text": answer_text,
            **hint_fingerprint_fields(hint_used),
        }
    )
    timestamp = now_iso()

    with writable_thread_connection(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        replayed = replay_receipt(conn, key, fingerprint)
        if replayed is not None:
            return replayed
        thread = require_thread(conn, identifier)
        target, pack = _load_current_pack(conn, thread)
        item = _find_pack_item(pack, item_identifier)
        if list_practice_pack_submission_receipts(
            conn, thread_id=identifier, item_ids=[item_identifier]
        ):
            raise StudyThreadError(
                "PRACTICE_PACK_ITEM_ALREADY_SUBMITTED",
                "这道题已经提交过，请重新读取题包。",
                409,
                details={"threadId": identifier, "itemId": item_identifier},
            )
        is_short_answer = str(item["kind"]) == PACK_KIND_SHORT_ANSWER
        if is_short_answer:
            if keys:
                raise StudyThreadError(
                    "INVALID_RESPONSE", "这道题需要作答文本，不提交选项。", 422
                )
            if not answer_text:
                raise StudyThreadError(
                    "INVALID_RESPONSE", "这道题需要作答文本。", 422
                )
            selected: list[dict[str, Any]] = []
            correct: list[dict[str, Any]] = []
        else:
            if answer_text:
                raise StudyThreadError(
                    "INVALID_RESPONSE", "这道题是选择题，不提交作答文本。", 422
                )
            selected, correct = submission_facts(item, selected_keys=keys)
        effective_hint_used: bool | None = (
            True if _pack_group_hint_shown(conn, identifier, pack) else hint_used
        )
        hint = effective_hint_used is True
        answer_result = submit_pack_answer_in_tx(
            conn,
            item=item,
            selected_keys=tuple(str(option["key"]) for option in selected),
            text=answer_text,
            hint_used=effective_hint_used,
            sync_weakness=not is_short_answer,
            idempotency_key=key,
            timestamp=timestamp,
        )
        if answer_result is None:
            raise StudyThreadError(
                "RESOURCE_NOT_FOUND", "题包关联的题目不存在。", 404
            )

        result = answer_result.result
        wrong_or_hint = (result == "wrong" or hint) and not is_short_answer
        record_all_observations = (
            os.environ.get("ZHIFAN_EVIDENCE_RECOVERY_V1", "").strip().lower()
            in {"1", "true", "on"}
        )
        observation_id = None
        review = None
        if wrong_or_hint or record_all_observations:
            observation_id = record_observation_in_tx(
                conn,
                thread_id=identifier,
                item=item,
                selected_label=answered_text(item, selected=selected, text=answer_text),
                hint_used=effective_hint_used,
                idempotency_key=key,
                timestamp=timestamp,
            )
        if wrong_or_hint:
            review = schedule_answer_in_tx(
                conn,
                unit_id=target.unit_id,
                objective_version_id=target.objective_version_id,
                attempt_id=answer_result.attempt_id,
                hint_used=hint,
                replayed=answer_result.replayed,
            )

        result_payload = submission_receipt(
            item=item,
            thread_id=identifier,
            pack_id=str(pack.get("packId") or "") or None,
            unit_id=target.unit_id,
            objective_version_id=target.objective_version_id,
            selected=selected,
            correct=correct,
            answer_text=answer_text,
            result=result,
            hint_used=effective_hint_used,
            weakness_item_id=answer_result.weakness_item_id,
            weakness_evidence=answer_result.weakness_evidence,
            observation_id=observation_id,
            attempt_id=answer_result.attempt_id,
            review=review,
        )
        store_receipt(
            conn,
            key=key,
            thread_id=identifier,
            command=SUBMIT_ITEM_COMMAND,
            fingerprint=fingerprint,
            result=result_payload,
            timestamp=timestamp,
        )
        conn.commit()
    return result_payload


COACH_REVEAL_COMMAND = "record_practice_pack_coach_reveal"
COACH_REVEAL_TAG = "coach_revealed_needs_review"


def record_practice_pack_coach_reveal(
    thread_id: str,
    item_id: str,
    *,
    db_path: Path | str,
    idempotency_key: str,
) -> dict[str, Any]:
    """Record a non-mastery observation when the learner asks for a reveal."""
    if (
        os.environ.get("ZHIFAN_EVIDENCE_RECOVERY_V1", "").strip().lower()
        not in {"1", "true", "on"}
    ):
        raise StudyThreadError(
            "FEATURE_DISABLED",
            "该实验开关未开启。",
            404,
        )
    identifier = require_id(thread_id, what="学习线程标识")
    item_identifier = require_id(item_id, what="题包题目标识")
    key = require_key(idempotency_key)
    fingerprint = fingerprint_payload(
        {
            "op": COACH_REVEAL_COMMAND,
            "threadId": identifier,
            "itemId": item_identifier,
        }
    )
    timestamp = now_iso()

    with writable_thread_connection(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        replayed = replay_receipt(conn, key, fingerprint)
        if replayed is not None:
            return replayed
        thread = require_thread(conn, identifier)
        _target, pack = _load_current_pack(conn, thread)
        item = _find_pack_item(pack, item_identifier)
        observation_id = record_observation_in_tx(
            conn,
            thread_id=identifier,
            item=item,
            selected_label="学习者请求教练直接讲解（未独立作答）",
            hint_used=True,
            idempotency_key=key,
            timestamp=timestamp,
            method="practice_pack_coach_reveal",
            extra_details={
                "tag": COACH_REVEAL_TAG,
                "assistance": "assisted",
                "answerExposure": "exposed",
                "independentMastery": False,
            },
        )
        result_payload: dict[str, Any] = {
            "status": APPLIED,
            "threadId": identifier,
            "itemId": item_identifier,
            "packId": str(pack.get("packId") or "") or None,
            "observationId": observation_id,
            "tag": COACH_REVEAL_TAG,
            "tagLabel": "教练已讲 · 需回看",
            "independentMastery": False,
        }
        store_receipt(
            conn,
            key=key,
            thread_id=identifier,
            command=COACH_REVEAL_COMMAND,
            fingerprint=fingerprint,
            result=result_payload,
            timestamp=timestamp,
        )
        conn.commit()
    return result_payload
