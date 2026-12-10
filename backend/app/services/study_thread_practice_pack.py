"""Generate, select, read, and submit versions of a structured practice pack."""
from __future__ import annotations

import sqlite3
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from app.models.question_delivery import LearnerTextContractError
from app.services import (
    activity_service,
    fsrs_card_service,
    note_service,
    question_service,
    release_projection_service,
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
    normalize_pack,
    pack_learner_delivery,
    pack_to_questions,
    submit_pack_answer_in_tx,
)
from app.services.study_thread_receipts import (
    PRACTICE_PACK_RECEIPT_PREFIX,
    fingerprint_payload,
    replay_receipt,
    require_key,
    store_receipt,
)
from app.services.study_thread_scope import source_status
from app.storage.repositories import get_learning_unit
from app.storage.study_thread_repository import (
    find_active_pack_receipt,
    list_practice_pack_submission_receipts,
)

PACK_COMMAND = "generate_structured_practice_pack"
SUBMIT_ITEM_COMMAND = "submit_practice_pack_item"
MAX_PACK_SOURCE_CHARS = 6000
MAX_PACK_NOTE_CHARS = 2200


def pack_receipt_key(thread_id: str, fingerprint: str) -> str:
    return f"{PRACTICE_PACK_RECEIPT_PREFIX}{thread_id}:{fingerprint[:24]}"


def pack_content_fingerprint(
    *, thread_id: str, unit_id: str, content_revision_id: str
) -> str:
    """Cache identity: chapter identity + document revision, never the note.

    An ordinary note edit must not invalidate a committed pack (coordinator's
    cache contract); only a document reprocess (new ``contentRevisionId``) or a
    different chapter changes this key.
    """
    return fingerprint_payload(
        {
            "op": "structured_practice_pack",
            "threadId": thread_id,
            "unitId": unit_id,
            "contentRevisionId": content_revision_id,
        }
    )


def _pack_regenerate_fingerprint(
    *,
    thread_id: str,
    unit_id: str,
    content_revision_id: str,
    focus_hint: str | None,
) -> str:
    """Retry identity for an explicit ``regenerate=true`` request.

    Unlike the content cache this covers the client's ``idempotencyKey`` binding:
    the same key + same request replays the committed pack (no second model call,
    no second set of questions); the same key with a different hint/chapter is
    ``IDEMPOTENCY_CONFLICT``.
    """
    return fingerprint_payload(
        {
            "op": "regenerate_structured_practice_pack",
            "threadId": thread_id,
            "unitId": unit_id,
            "contentRevisionId": content_revision_id,
            "focusHint": focus_hint or "",
        }
    )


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
    status: str, *, thread_id: str, unit_id: str, pack: Mapping[str, Any]
) -> dict[str, Any]:
    """POST answer shape: ``status`` + the identity the client declares.

    The pack goes through :func:`pack_learner_delivery`, the same projection
    ``GET`` uses, so a generate response cannot leak the answer key a read of the
    same pack withholds (#524 F1).
    """
    return {
        "status": status,
        "threadId": thread_id,
        "unitId": unit_id,
        "pack": pack_learner_delivery(pack),
    }


def _thread_unit_text(conn: sqlite3.Connection, unit: sqlite3.Row) -> str:
    """The unit's own chunk text, bounded for a model prompt (read-only)."""
    refs = load_json(unit["source_refs_json"], [])
    ids: list[str] = []
    if isinstance(refs, list):
        for ref in refs:
            if isinstance(ref, Mapping) and ref.get("chunkId") is not None:
                chunk_id = str(ref["chunkId"])
                if chunk_id and chunk_id not in ids:
                    ids.append(chunk_id)
    if not ids:
        return ""
    placeholders = ", ".join("?" for _ in ids)
    rows = conn.execute(
        f"SELECT id, content FROM chunks WHERE document_id = ? AND id IN ({placeholders});",
        (str(unit["document_id"]), *ids),
    ).fetchall()
    by_id = {str(row["id"]): str(row["content"] or "") for row in rows}
    return "\n".join(by_id.get(chunk_id, "") for chunk_id in ids)[
        :MAX_PACK_SOURCE_CHARS
    ]


def _pack_identity(conn: sqlite3.Connection, thread: sqlite3.Row) -> tuple[str, str]:
    """``(unit_id, content_revision_id)`` for a thread that may own a pack."""
    source = load_json(thread["source_json"], None)
    unit_id = None if source is None else source.get("learningUnitId")
    if unit_id is None:
        raise StudyThreadError(
            "INVALID_STUDY_THREAD_INPUT",
            "线程还没有绑定资料单元，不能使用结构化题包。",
            422,
            details={"detail": "thread_has_no_source_unit"},
        )
    status, detail = source_status(conn, source)
    if status != "ready":
        raise StudyThreadError(
            "INVALID_STUDY_THREAD_INPUT",
            "线程的资料定位已失效，请重新绑定原文后再使用题包。",
            422,
            details={"status": status, "detail": detail},
        )
    return str(unit_id), str(source.get("contentRevisionId") or "")


def read_pack_inputs(
    conn: sqlite3.Connection, thread: sqlite3.Row
) -> tuple[str, str, dict[str, Any] | None, str]:
    """``(unit_id, source_text, note, content_revision_id)`` for generation."""
    unit_id, revision = _pack_identity(conn, thread)
    unit = get_learning_unit(conn, unit_id)
    if unit is None:
        raise StudyThreadError("RESOURCE_NOT_FOUND", "学习单元不存在。", 404)
    source_text = _thread_unit_text(conn, unit)
    note = (
        None
        if thread["note_id"] is None
        else note_service.get_note_in_tx(conn, str(thread["note_id"]))
    )
    note_ready = (
        note is not None
        and note.get("deletedAt") is None
        and bool(str(note.get("bodyMarkdown") or "").strip())
    )
    if not source_text.strip() and not note_ready:
        raise StudyThreadError(
            "INVALID_STUDY_THREAD_INPUT",
            "该线程没有可用的原文或笔记，无法生成题包。",
            422,
        )
    return unit_id, source_text, note, revision


def _find_active_pack(
    conn: sqlite3.Connection, thread_id: str, unit_id: str, revision: str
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
        thread_id=thread_id, unit_id=unit_id, content_revision_id=revision
    )
    row = find_active_pack_receipt(
        conn,
        thread_id=thread_id,
        command=PACK_COMMAND,
        unit_id=unit_id,
        content_revision_id=revision,
        legacy_key=pack_receipt_key(thread_id, fingerprint),
        legacy_fingerprint=fingerprint,
    )
    if row is None:
        return None
    result = load_json(row["result_json"], None)
    if not isinstance(result, dict) or not isinstance(result.get("pack"), dict):
        return None
    return result["pack"]


def _load_current_pack(
    conn: sqlite3.Connection, thread: sqlite3.Row
) -> dict[str, Any]:
    """The committed pack for this thread's current chapter/document revision."""
    unit_id, revision = _pack_identity(conn, thread)
    pack = _find_active_pack(conn, str(thread["id"]), unit_id, revision)
    if pack is None:
        raise StudyThreadError(
            "RESOURCE_NOT_FOUND", "该线程还没有可用题包，请先生成。", 404
        )
    return pack


def generate_structured_practice_pack(
    thread_id: str,
    *,
    db_path: Path | str,
    focus_hint: str | None = None,
    regenerate: bool = False,
    idempotency_key: str | None = None,
    read_inputs: Callable[..., tuple[str, str, dict[str, Any] | None, str]] = read_pack_inputs,
    generate: Callable[..., dict[str, Any]] = generate_pack_from_model,
) -> dict[str, Any]:
    """Generate or read the thread's active structured practice pack.

    Two modes share one append-only receipt log and one active-version rule:

    * legacy ``regenerate=false`` (an empty ``{}`` POST included) is
      content-addressed by ``(thread, unit, document revision)``: the active pack
      replays without a model call, and an ordinary note edit never invalidates
      it. Only when no pack is active does it generate the first one.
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
        unit_id, revision = _pack_identity(conn, thread)
        fingerprint = pack_content_fingerprint(
            thread_id=identifier, unit_id=unit_id, content_revision_id=revision
        )
        if regenerating:
            assert key is not None
            request_fingerprint = _pack_regenerate_fingerprint(
                thread_id=identifier,
                unit_id=unit_id,
                content_revision_id=revision,
                focus_hint=focus,
            )
            replayed = replay_receipt(conn, key, request_fingerprint)
            if replayed is not None:
                return _pack_response(
                    ALREADY_APPLIED,
                    thread_id=identifier,
                    unit_id=unit_id,
                    pack=replayed["pack"],
                )
            pack_id = _pack_version_id(
                key=key, request_fingerprint=request_fingerprint
            )
        else:
            active = _find_active_pack(conn, identifier, unit_id, revision)
            if active is not None:
                return _pack_response(
                    ALREADY_APPLIED,
                    thread_id=identifier,
                    unit_id=unit_id,
                    pack=active,
                )
            pack_id = f"practice-pack-{fingerprint[:16]}"

        # Only a real miss reads the model inputs (unit text + note body) and
        # enforces that at least one of them is usable.
        _, source_text, note, _ = read_inputs(conn, thread)
        note_markdown = (
            ""
            if note is None or note.get("deletedAt") is not None
            else str(note.get("bodyMarkdown") or "")
        )
        snapshot = {
            "task": str(thread["problem_statement"] or "")[:1000],
            "sourceText": source_text[:MAX_PACK_SOURCE_CHARS],
            "noteDraft": note_markdown[:MAX_PACK_NOTE_CHARS],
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
            pack_id=pack_id, thread_id=identifier, unit_id=unit_id, raw=raw
        ),
        conversation_id=conversation_id,
    )
    questions = pack_to_questions(
        normalized, unit_id=unit_id, content_revision_id=revision
    )
    timestamp = now_iso()

    with writable_thread_connection(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        thread = require_thread(conn, identifier)
        # Scope recheck under the write lock: ``_pack_identity`` still rejects a
        # revision/chapter drift (409) without re-reading the model inputs, which
        # were already snapshotted for this generation.
        unit_id_now, revision_now = _pack_identity(conn, thread)
        fingerprint_now = pack_content_fingerprint(
            thread_id=identifier, unit_id=unit_id_now, content_revision_id=revision_now
        )
        if regenerating:
            assert key is not None
            request_fingerprint_now = _pack_regenerate_fingerprint(
                thread_id=identifier,
                unit_id=unit_id_now,
                content_revision_id=revision_now,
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
                    unit_id=unit_id_now,
                    pack=replayed["pack"],
                )
            receipt_key = key
        else:
            active = _find_active_pack(conn, identifier, unit_id_now, revision_now)
            if active is not None:
                return _pack_response(
                    ALREADY_APPLIED,
                    thread_id=identifier,
                    unit_id=unit_id_now,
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
            "unitId": unit_id_now,
            "contentRevisionId": revision_now,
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
        unit_id=unit_id_now,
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
        source = load_json(thread["source_json"], None)
        if source is None or (unit_id := source.get("learningUnitId")) is None:
            return {
                "threadId": identifier,
                "unitId": None,
                "status": "missing",
                "pack": None,
                "reason": "thread_has_no_source_unit",
                "submissions": {},
            }
        status, detail = source_status(conn, source)
        if status != "ready":
            return {
                "threadId": identifier,
                "unitId": str(unit_id),
                "status": "missing",
                "pack": None,
                "reason": f"source_{status}",
                "detail": detail,
                "submissions": {},
            }
        revision = str(source.get("contentRevisionId") or "")
        pack = _find_active_pack(conn, identifier, str(unit_id), revision)
        if pack is None:
            return {
                "threadId": identifier,
                "unitId": str(unit_id),
                "status": "missing",
                "pack": None,
                "reason": "not_generated",
                "submissions": {},
            }
        return {
            "threadId": identifier,
            "unitId": str(unit_id),
            "status": "ready",
            "pack": pack_learner_delivery(pack),
            "submissions": _pack_submissions(conn, identifier, pack),
        }


def _pack_submissions(
    conn: sqlite3.Connection, thread_id: str, pack: Mapping[str, Any]
) -> dict[str, dict[str, Any]]:
    item_ids = [str(item["itemId"]) for item in pack.get("items") or []]
    submissions: dict[str, dict[str, Any]] = {}
    for row in list_practice_pack_submission_receipts(
        conn, thread_id=thread_id, item_ids=item_ids
    ):
        result = load_json(row["result_json"], None)
        if isinstance(result, dict) and result.get("itemId") in item_ids:
            submissions[str(result["itemId"])] = result
    return submissions


def _find_pack_item(pack: Mapping[str, Any], item_id: str) -> dict[str, Any]:
    for item in pack.get("items") or []:
        if item.get("itemId") == item_id:
            return item
    raise StudyThreadError("RESOURCE_NOT_FOUND", "题包中没有这道题。", 404)


def _correct_pack_option(item: Mapping[str, Any]) -> dict[str, Any]:
    for option in item["options"]:
        if option["isCorrect"]:
            return option
    raise StudyThreadError("RESOURCE_NOT_FOUND", "题包题目缺少正确答案。", 404)


def _record_pack_observation_in_tx(
    conn: sqlite3.Connection,
    *,
    thread_id: str,
    item: Mapping[str, Any],
    selected_label: str,
    hint_used: bool,
    idempotency_key: str,
    timestamp: str,
) -> str | None:
    """Write one learning observation in the caller's transaction.

    Reuses the activity owner's in-connection entries so the observation, the
    Attempt/weakness and the FSRS schedule commit atomically with the receipt.
    """
    activity_id = f"activity-pack-{thread_id}"
    resource = {"kind": "practice", "id": str(item["questionId"])}
    if activity_service.get_activity_in_tx(conn, activity_id) is None:
        activity_service.start_activity_in_connection(
            conn,
            activity_kind="practice",
            title="随堂题包练习",
            resources=[resource],
            activity_id=activity_id,
            timestamp=timestamp,
        )
    write = activity_service.record_observation_in_connection(
        conn,
        activity_id=activity_id,
        resource=resource,
        source_type="app_observed",
        method="practice_pack_submission",
        dedupe_key=f"pack:{idempotency_key}",
        occurred_at=timestamp,
        hint_used=bool(hint_used),
        body=selected_label,
        details={
            "itemId": str(item["itemId"]),
            "questionId": str(item["questionId"]),
            "kind": str(item["kind"]),
            "prompt": str(item["prompt"])[:400],
        },
        timestamp=timestamp,
    )
    return str(write.observation.get("id") or "")


def _schedule_answer_in_tx(
    conn: sqlite3.Connection,
    *,
    unit_id: str,
    attempt_id: str,
    hint_used: bool,
    replayed: bool,
) -> dict[str, Any]:
    """Schedule this submission on the card its review target owns (#577).

    The pack answers through the release owner, exactly like the standard answer
    path and the study-thread challenge: the same Question therefore writes the
    same card wherever it is answered, and the result/hint -> rating rule (#393)
    is that owner's ``practice_rating``, not a second copy. The card id comes from
    ``release_projection_service.practice_card_id``; this module spells none.
    """
    release_projection_service.record_answer_for_release_in_connection(
        conn, attempt_id, hint_used=hint_used, review_card_id=None, replayed=replayed
    )
    card_id = release_projection_service.practice_card_id(learning_unit_id=unit_id)
    card = fsrs_card_service.get_card_in_connection(conn, card_id)
    if card is None:
        # The target is not reviewable right now (hidden or superseded unit);
        # the submission is still recorded, but nothing was scheduled.
        return {"cardId": card_id, "dueAt": None, "state": None, "scheduled": False}
    return {
        "cardId": card_id,
        "dueAt": card.get("due_at"),
        "state": card.get("state"),
        "scheduled": True,
    }


def submit_practice_pack_item(
    thread_id: str,
    item_id: str,
    *,
    db_path: Path | str,
    idempotency_key: str,
    selected_key: str | None = None,
    hint_used: bool = False,
) -> dict[str, Any]:
    """Submit one pack item and judge it from the persisted options.

    One ``BEGIN IMMEDIATE`` transaction commits the Attempt + (on wrong/hint)
    weakness, the learning observation, the FSRS rating and the command receipt
    together - a failure in any owner rolls everything back and a retry replays
    the committed receipt exactly once. A new key for an item that already has a
    committed receipt is rejected before any Attempt write.
    """
    identifier = require_id(thread_id, what="学习线程标识")
    item_identifier = require_id(item_id, what="题包题目标识")
    key = require_key(idempotency_key)
    selected = optional_text(
        selected_key,
        code="INVALID_RESPONSE",
        message="所选选项不能为空。",
        max_length=MAX_ID_LENGTH,
    )
    if selected is None:
        raise StudyThreadError(
            "INVALID_RESPONSE", "题包题目必须提交所选选项。", 422
        )
    hint = bool(hint_used)
    fingerprint = fingerprint_payload(
        {
            "op": "submit_practice_pack_item",
            "threadId": identifier,
            "itemId": item_identifier,
            "selectedKey": selected,
            "hintUsed": hint,
        }
    )
    timestamp = now_iso()

    with writable_thread_connection(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        replayed = replay_receipt(conn, key, fingerprint)
        if replayed is not None:
            return replayed
        thread = require_thread(conn, identifier)
        pack = _load_current_pack(conn, thread)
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
        option_map = {str(option["key"]): option for option in item["options"]}
        if selected not in option_map:
            raise StudyThreadError(
                "INVALID_RESPONSE", "所选选项不属于这道题声明的选项。", 422
            )
        correct = _correct_pack_option(item)

        answer_result = submit_pack_answer_in_tx(
            conn,
            item=item,
            selected_key=selected,
            hint_used=hint,
            idempotency_key=key,
            timestamp=timestamp,
        )
        if answer_result is None:
            raise StudyThreadError(
                "RESOURCE_NOT_FOUND", "题包关联的题目不存在。", 404
            )

        result = answer_result.result
        wrong_or_hint = result == "wrong" or hint
        observation_id = None
        review = None
        if wrong_or_hint:
            observation_id = _record_pack_observation_in_tx(
                conn,
                thread_id=identifier,
                item=item,
                selected_label=str(option_map[selected]["label"]),
                hint_used=hint,
                idempotency_key=key,
                timestamp=timestamp,
            )
            review = _schedule_answer_in_tx(
                conn,
                unit_id=str(pack["unitId"]),
                attempt_id=answer_result.attempt_id,
                hint_used=hint,
                replayed=answer_result.replayed,
            )

        result_payload = {
            "status": APPLIED,
            "itemId": str(item["itemId"]),
            "questionId": str(item["questionId"]),
            "unitId": str(pack["unitId"]),
            # The card this item's answer is filed under (#577): the unit's own
            # review target, never an id the pack invented for the item.
            "cardId": release_projection_service.practice_card_id(
                learning_unit_id=str(pack["unitId"])
            ),
            "result": result,
            "selectedKey": selected,
            "selectedLabel": str(option_map[selected]["label"]),
            "correctKey": str(correct["key"]),
            "correctLabel": str(correct["label"]),
            "correctExplanation": str(correct["explanation"]),
            "hintUsed": hint,
            "weaknessItemId": answer_result.weakness_item_id,
            "weaknessEvidence": answer_result.weakness_evidence,
            "observationId": observation_id,
            "noteTakeaway": item.get("noteTakeaway"),
            "wrongOrHint": wrong_or_hint,
            "review": review,
        }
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
