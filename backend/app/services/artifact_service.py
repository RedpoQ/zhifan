"""Teaching artifacts: create once, read after (contract §6).

What this module owns:

* the artifact identity — ``art_<32 hex>``, a domain-stable id. A file path,
  URL or paneId would not survive a restart and is not an id (§6.1);
* the artifact *envelope* — ``kind``, ``title``, ``rendererKind``,
  ``schemaVersion``, ``catalogVersion``, ``sources``, ``ephemeral``, ``runId``
  and the timestamps. ``schemaVersion`` / ``catalogVersion`` are written once at
  creation and echoed unchanged afterwards; a read never rewrites them, because
  the frontend decoder decides from those two numbers whether it can render the
  document at all (§6.2);
* the ``revision``. It starts at 1 and the only update is
  :func:`update_artifact`, which archives the previous envelope and advances the
  current revision atomically. Edits and append-only restores for every stored
  kind go through :mod:`app.services.artifact_revision_service`.

What it does **not** own: the component tree. ``document`` is opaque here — it is
stored verbatim and read back byte-identical; validity, whitelisting and
degradation belong to the frontend ``decodeOpenUIArtifact`` /
``validateOpenUIDocument`` (§6.1), and the interactive-html safety checks belong
to ``interactive_explainer_service``. Also not owned: the tool that produces
artifacts (W2) and the cleanup policy for ``ephemeral`` rows.

Artifact SQL lives in ``app/storage/artifact_repository.py``.
The API layer only validates input and
maps error codes, so it never imports ``app.storage`` (gate G10) and asks
:func:`default_db_path` instead.
"""
from __future__ import annotations

import json
import re
import sqlite3
import uuid
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, TypedDict

from app.models.choice_criterion import (
    ChoiceInstrument,
    choice_criterion,
    instrument_from_metadata,
    instrument_metadata,
)
from app.services import activity_service, artifact_followup_service
from app.services.artifact_revision_validation import submission_component_issue
from app.services.explainer_projection import wire_artifact_view
from app.services.hint_state_projection import openui_card_hint_state
from app.storage import database as storage_database
from app.storage.artifact_repository import (
    get_archived_revision,
    insert_artifact,
    refresh_explainer,
)
from app.storage.artifact_repository import get_artifact as _get_artifact_row
from app.storage.database import connection, readonly_connection
from app.storage.repositories import get_question

#: The domain error class this module raises, reused rather than redefined: a
#: teaching artifact is produced inside a learning activity, and the only frozen
#: code this slice can report is ``RESOURCE_NOT_FOUND`` (§1.5). Adding an
#: ``ArtifactError`` class here would be a second implementation of the same
#: thing, so the alias only names what the API layer catches.
ArtifactError = activity_service.ActivityError
OPENUI_SUBMISSION_METHOD = "openui_submission"

#: Domain kinds the service accepts. ``interactive_html`` is persisted with the
#: existing ``lesson`` kind (``artifacts.kind`` has ``CHECK (openui, lesson)``)
#: plus a ``renderer_kind`` of ``interactive_html``; the read projection maps it
#: back. The ``artifact.create`` tool keeps its own narrower scope (openui/lesson).
ARTIFACT_KINDS = ("openui", "lesson", "interactive_html")

#: The renderer that interprets a ``kind``. ``interactive_html`` is its own
#: renderer: a self-contained HTML/CSS/Vanilla JS explainer, not an OpenUI tree.
RENDERER_KINDS: Mapping[str, str] = {
    "openui": "openui",
    "lesson": "lesson",
    "interactive_html": "interactive_html",
}

#: What a domain ``kind`` is persisted as. ``interactive_html`` reuses ``lesson``
#: because the ``kind`` column is a closed set; ``renderer_kind`` carries the
#: distinction and therefore survives a restart read-back.
STORED_KINDS: Mapping[str, str] = {
    "openui": "openui",
    "lesson": "lesson",
    "interactive_html": "lesson",
}

#: An artifact is created at revision 1; later slices may add an update path.
FIRST_REVISION = 1

#: Ids are ``art_`` + 32 hex. Anything longer cannot be a stored id.
MAX_IDENTIFIER_LENGTH = 200


class ArtifactView(TypedDict):
    """The wire shape of contract §6.2 (camelCase, everything the decoder reads)."""

    artifactId: str
    kind: str
    title: str
    rendererKind: str
    schemaVersion: int
    catalogVersion: int
    raw: str
    document: Any
    sources: list[Any]
    ephemeral: bool
    revision: int
    runId: str | None
    practiceQuestionId: str | None
    #: 0019: the verified option binding a submission may name, or ``None``.
    #: Options + interaction mode only - never the correct key set.
    practiceChoice: dict[str, Any] | None
    createdAt: str
    updatedAt: str


def default_db_path() -> Path:
    """Resolve the active database path for callers that may not import storage.

    The API layer is forbidden from importing ``app.storage`` (gate G10), so it
    asks the application layer instead. The attribute is read at call time so
    tests can monkeypatch the storage module.
    """
    return storage_database.get_default_database_path()


def create_artifact(
    *,
    kind: str,
    title: str,
    document: Any,
    raw: str,
    sources: Sequence[Any],
    catalog_version: int,
    schema_version: int,
    run_id: str | None = None,
    ephemeral: bool = False,
    practice_question_id: str | None = None,
    artifact_id: str | None = None,
    db_path: Path | str,
    conn: sqlite3.Connection | None = None,
) -> ArtifactView:
    """Persist one artifact and return the row as it was stored.

    The view is built from the row that was just written, not from the
    arguments, so "what the client reads back is what the store holds" is
    checked on every creation instead of being assumed.

    ``conn`` is the caller's open write transaction (``AgentStore.
    write_transaction``). ``artifact.create`` passes it so the card commits in
    the same transaction as its action receipt and its ``artifact_ready`` event:
    a second connection would either block on the write lock or land a card that
    nothing recorded. Without ``conn`` this function opens and commits its own
    connection, which is what every non-agent caller (and the explainer route)
    needs. The caller that passes ``conn`` owns the commit.
    """
    artifact_kind = _require_kind(kind)
    artifact_title = _require_title(title)
    artifact_raw = _require_raw(raw)
    document_json = _serialize_document(document)
    sources_json = _serialize_sources(sources)
    schema = _require_version(schema_version, field="schemaVersion")
    catalog = _require_version(catalog_version, field="catalogVersion")
    ephemeral_flag = _require_flag(ephemeral)
    artifact_run_id = _optional_text(run_id)
    practice_binding = _optional_text(practice_question_id)

    identifier = (
        _require_artifact_id(artifact_id)
        if artifact_id is not None
        else f"art_{uuid.uuid4().hex}"
    )
    timestamp = _now()

    def _write(conn: sqlite3.Connection) -> ArtifactView:
        # The option binding is derived from the stored Question, never from the
        # request: a card cannot declare an option set the question does not have.
        practice_choice_json = _practice_choice_metadata(conn, practice_binding)
        insert_artifact(
            conn,
            artifact_id=identifier,
            kind=STORED_KINDS[artifact_kind],
            title=artifact_title,
            renderer_kind=RENDERER_KINDS[artifact_kind],
            schema_version=schema,
            catalog_version=catalog,
            raw=artifact_raw,
            document_json=document_json,
            sources_json=sources_json,
            ephemeral=ephemeral_flag,
            revision=FIRST_REVISION,
            run_id=artifact_run_id,
            created_at=timestamp,
            updated_at=timestamp,
            practice_question_id=practice_binding,
            practice_choice_json=practice_choice_json,
        )
        row = _get_artifact_row(conn, identifier)
        if row is None:  # pragma: no cover - the insert above either worked or raised
            raise RuntimeError("artifact row was not readable after insert")
        return _view(row)

    if conn is not None:
        return _write(conn)
    with connection(Path(db_path)) as own:
        return _write(own)


def update_artifact(
    *,
    artifact_id: str,
    title: str | None,
    document: Any,
    raw: str,
    sources: Sequence[Mapping[str, Any]] | None = None,
    expected_revision: int | None = None,
    db_path: Path | str,
) -> ArtifactView:
    """Publish a new explainer revision under the existing public artifact ID.

    ``expected_revision`` is the compare-and-set token: the caller names the
    revision it read (``ArtifactView["revision"]``), and the refresh is applied
    only while the stored row still carries it. A mismatch is
    ``REVISION_CONFLICT`` (409) naming both numbers, which is the same code
    ``submit_artifact_answer`` already raises for a stale revision, so a second
    writer cannot publish an envelope the first one never saw. ``None`` means
    "refresh whatever is current" and is kept for callers that hold no
    expectation.

    Two writes race for the same row: SQLite's ``BEGIN IMMEDIATE`` serialises
    them, so the loser reads the winner's revision inside its own transaction
    and gets the 409 instead of overwriting it.
    """
    with connection(Path(db_path)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        return publish_revision_in_transaction(
            conn,
            artifact_id=artifact_id,
            title=title,
            document=document,
            raw=raw,
            sources=sources,
            expected_revision=expected_revision,
        )


def publish_revision_in_transaction(
    conn: sqlite3.Connection,
    *,
    artifact_id: str,
    title: str | None,
    document: Any,
    raw: str,
    sources: Sequence[Mapping[str, Any]] | None = None,
    expected_revision: int | None = None,
) -> ArtifactView:
    """Advance one revision inside a transaction somebody else will commit.

    This is :func:`update_artifact` with the transaction supplied by the caller,
    for a caller that has a second fact to write in the same unit of work. It
    performs the same checks in the same order - the row must exist, its renderer
    must be registered, ``expected_revision`` must still match, and a lost CAS is
    ``REVISION_CONFLICT`` - because a second copy of that ordering would be a
    second answer to "may this publish land".

    SQLite has one write lock, so the alternative (a caller opening its own
    connection while another transaction is open) would deadlock; the caller
    that passes ``conn`` owns the commit and, on refusal, the rollback.
    """
    identifier = readable_identifier(artifact_id)
    document_json = _serialize_document(document)
    artifact_raw = _require_raw(raw)
    artifact_title = _require_title(title) if title is not None else None
    sources_json = _serialize_sources(sources) if sources is not None else None
    expected = (
        None if expected_revision is None else _require_revision(expected_revision)
    )

    existing = _get_artifact_row(conn, identifier) if identifier else None
    if existing is None:
        raise ArtifactError("RESOURCE_NOT_FOUND", "交互内容不存在。", 404)
    if existing["renderer_kind"] not in RENDERER_KINDS.values():
        raise ValueError("update_artifact 只接受已登记的工件类型。")
    if expected is not None and int(existing["revision"]) != expected:
        raise _revision_conflict(expected, int(existing["revision"]))
    try:
        advanced = refresh_explainer(
            conn,
            artifact_id=existing["id"],
            revision=int(existing["revision"]),
            title=artifact_title,
            document_json=document_json,
            raw=artifact_raw,
            sources_json=sources_json,
            updated_at=_now(),
        )
    except sqlite3.IntegrityError as exc:
        current = _get_artifact_row(conn, existing["id"])
        raise _revision_conflict(
            expected if expected is not None else int(existing["revision"]),
            int(current["revision"]) if current is not None else None,
        ) from exc
    if not advanced:
        current = _get_artifact_row(conn, existing["id"])
        raise _revision_conflict(
            expected if expected is not None else int(existing["revision"]),
            int(current["revision"]) if current is not None else None,
        )
    row = _get_artifact_row(conn, existing["id"])
    if row is None:  # pragma: no cover - the update above either worked or raised
        raise RuntimeError("artifact row was not readable after update")
    return _view(row)


def _revision_conflict(expected: int, current: int | None) -> ArtifactError:
    """The frozen ``REVISION_CONFLICT`` (409), the code ``submit_artifact_answer`` already uses.

    ``ArtifactError`` is the activity domain error and carries no ``details``
    mapping, so the message names both revisions instead of inventing a payload
    field for one caller.
    """
    return ArtifactError(
        "REVISION_CONFLICT",
        f"交互内容已在别处更新（当前 revision {current}，期望 {expected}），请重新读取后再保存。",
        409,
    )


def get_artifact(
    artifact_id: str, *, revision: int | None = None, db_path: Path | str
) -> ArtifactView:
    """Read the current artifact or an exact saved revision."""
    identifier = readable_identifier(artifact_id)
    with readonly_connection(Path(db_path)) as conn:
        conn.execute("BEGIN")
        row = None if identifier is None else _get_artifact_row(conn, identifier)
        if row is not None and revision is not None and revision != row["revision"]:
            row = get_archived_revision(conn, row["id"], revision)
    if row is None:
        message = "交互内容不存在。" if revision is None else f"交互内容的版本 {revision} 不存在。"
        raise ArtifactError("RESOURCE_NOT_FOUND", message, 404)
    return _view(row)


def get_artifact_view(
    artifact_id: str, *, revision: int | None = None, db_path: Path | str
) -> dict[str, Any]:
    """GET read projection: explainer rows get the safe document DTO."""
    return project_artifact_view(
        get_artifact(artifact_id, revision=revision, db_path=db_path)
    )


def project_artifact_view(view: Mapping[str, Any]) -> dict[str, Any]:
    """Project an already-read artifact view through the same GET DTO.

    Callers that just wrote a revision use this instead of re-reading the row,
    so a concurrent writer cannot change what their 200 response describes.
    """
    return wire_artifact_view(view)


def submit_artifact_answer(
    *,
    artifact_id: str,
    expected_revision: int,
    component_id: str,
    answer: Mapping[str, Any],
    hint_used: bool | None = None,
    submitted_at: str | None = None,
    db_path: Path | str,
) -> dict[str, Any]:
    """Persist one learner submission on an OpenUI artifact as an ``app_observed`` row."""

    artifact = get_artifact(artifact_id, db_path=db_path)
    if expected_revision != artifact["revision"]:
        raise ArtifactError("REVISION_CONFLICT", "交互内容版本已变化。", 409)

    clean_component = (component_id or "").strip()
    if not clean_component:
        raise ArtifactError("INVALID_OBSERVATION", "组件标识不能为空。", 422)

    answer_kind = answer.get("kind") if isinstance(answer, Mapping) else None
    component_issue = submission_component_issue(
        kind=str(artifact["kind"]),
        document=artifact["document"],
        component_id=clean_component,
        answer_kind=answer_kind,
    )
    if component_issue is not None:
        raise ArtifactError("INVALID_OBSERVATION", component_issue, 422)
    selected_keys: tuple[str, ...] | None = None
    if answer_kind == "short-answer":
        raw_answer = answer.get("text")
        if not isinstance(raw_answer, str) or not raw_answer.strip():
            raise ArtifactError("INVALID_OBSERVATION", "回答内容不能为空。", 422)
        body_text = raw_answer.strip()
    elif answer_kind == "choice":
        # A choice submission can only name options of the binding this card was
        # created with. Its free-text field is *not* a selection: an arbitrary
        # string cannot become part of a closed set, so it is neither judged nor
        # kept as the observation's body. The body states what this server
        # resolved instead (option texts for named keys, ``选项 #n`` otherwise).
        selected_keys = _selected_option_keys(answer, artifact=artifact)
        selected_indices = _selected_option_indices(answer)
        if selected_keys is None and selected_indices is None:
            raise ArtifactError(
                "INVALID_OBSERVATION", "选择作答需要提供选项 key 或选项下标。", 422
            )
        body_text = _choice_body_text(
            artifact=artifact,
            selected_keys=selected_keys,
            selected_indices=selected_indices,
        )
    else:
        raise ArtifactError("INVALID_OBSERVATION", "不支持的回答类型。", 422)

    activity_id = f"activity-openui-{artifact_id}-r{expected_revision}"
    resource = {
        "kind": "openui",
        "id": artifact_id,
        "revision": str(expected_revision),
    }
    try:
        activity = activity_service.get_activity(activity_id, db_path=db_path)
    except activity_service.ActivityError as exc:
        if exc.code != "RESOURCE_NOT_FOUND":
            raise
        try:
            activity = activity_service.start_activity(
                activity_kind="teaching",
                title=artifact["title"],
                resources=[resource],
                activity_id=activity_id,
                db_path=db_path,
            )
        except activity_service.ActivityError as race_exc:
            if race_exc.code != "IDEMPOTENCY_CONFLICT":
                raise
            activity = activity_service.get_activity(activity_id, db_path=db_path)

    write = activity_service.record_observation(
        activity_id=activity["id"],
        resource=resource,
        source_type="app_observed",
        method=OPENUI_SUBMISSION_METHOD,
        dedupe_key=f"openui:{artifact_id}:{expected_revision}:{clean_component}",
        occurred_at=submitted_at,
        observed_revision=str(expected_revision),
        hint_used=hint_used,
        body=body_text,
        details={
            "componentId": clean_component,
            # A choice answer's free text is a client claim, not a fact: the
            # resolved body above is what this server stands behind.
            "answer": {
                key: value
                for key, value in dict(answer).items()
                if not (answer_kind == "choice" and key == "text")
            },
        },
        db_path=db_path,
    )

    # The observation above is the fact that must survive; the follow-up below
    # only calls the existing owners (answer service for the verdict and the
    # weakness row, review-session service for the schedule). It never writes
    # their state directly and never fails the submission: a refusal is reported
    # in ``feedback.notes`` so the client can say what did not happen.
    feedback = artifact_followup_service.record_practice_followup(
        artifact=artifact,
        component_id=clean_component,
        answer_kind=str(answer_kind),
        answer_text=body_text,
        selected_option_keys=selected_keys,
        hint_used=hint_used,
        observation_id=str(write.observation.get("id") or ""),
        revision=int(expected_revision),
        db_path=db_path,
    )
    observation = {
        **write.observation,
        "hintState": openui_card_hint_state(
            write.observation,
            artifact_id=artifact_id,
            revision=int(expected_revision),
            component_id=clean_component,
            observation_id=str(write.observation.get("id") or ""),
        ),
    }
    return {
        "status": write.status,
        "observation": observation,
        "activityId": activity["id"],
        "feedback": feedback,
    }


# ---------------------------------------------------------------------------
# Stored row -> wire view
# ---------------------------------------------------------------------------


def _view(row: Mapping[str, Any]) -> ArtifactView:
    stored_choice = row.get("practice_choice_json")
    stored_kind = row["kind"]
    renderer_kind = row["renderer_kind"]
    # ``interactive_html`` is persisted as ``lesson`` + its own renderer; the
    # wire view speaks the domain kind, not the storage workaround.
    view_kind = "interactive_html" if renderer_kind == "interactive_html" else stored_kind
    return ArtifactView(
        artifactId=row["id"],
        kind=view_kind,
        title=row["title"],
        rendererKind=renderer_kind,
        schemaVersion=int(row["schema_version"]),
        catalogVersion=int(row["catalog_version"]),
        raw=row["raw"],
        document=json.loads(row["document_json"]),
        sources=json.loads(row["sources_json"]),
        ephemeral=bool(row["ephemeral"]),
        revision=int(row["revision"]),
        runId=row["run_id"],
        practiceQuestionId=row["practice_question_id"],
        practiceChoice=_stored_choice_metadata(stored_choice),
        createdAt=row["created_at"],
        updatedAt=row["updated_at"],
    )


def _stored_choice_metadata(value: object) -> dict[str, Any] | None:
    """The stored binding as read back, or ``None`` when it is not usable.

    The column is written by this service only, but a read never trusts shape: a
    row that does not parse is reported as "no verified option set" instead of
    being handed to a client or a criterion as if it were an instrument.
    """
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = json.loads(value)
    except (TypeError, ValueError):
        return None
    instrument = instrument_from_metadata(parsed)
    if instrument is None:
        return None
    return instrument_metadata(instrument)


def _practice_choice_metadata(conn: Any, question_id: str | None) -> str | None:
    """Derive the verified option binding of a bound card from its question.

    Only the question's declared options and interaction mode are stored - never
    the correct keys. Only a question with a *usable criterion* gets a binding (a
    readable option list whose answer set can be judged); a text question, a
    missing question or a malformed legacy row stores ``None``. The card stays a
    valid card, it just has no verified option set to judge selections against.
    """
    if not question_id:
        return None
    question_row = get_question(conn, question_id)
    if question_row is None:
        return None
    criterion = choice_criterion(question_row)
    if criterion is None:
        return None
    return json.dumps(instrument_metadata(criterion.instrument), ensure_ascii=False)


def _practice_choice_instrument(artifact: Mapping[str, Any]) -> ChoiceInstrument | None:
    return instrument_from_metadata(artifact.get("practiceChoice"))


def _selected_option_keys(
    answer: Mapping[str, Any], *, artifact: Mapping[str, Any]
) -> tuple[str, ...] | None:
    """The selected option keys, or ``None`` when the submission names none.

    Keys are only meaningful against the card's stored binding, so a submission
    that names keys on a card without one is refused: the server has no option set
    to check them against, and accepting them would let the client define the
    criterion.
    """
    raw = answer.get("selectedOptionKeys")
    if raw is None:
        return None
    if not isinstance(raw, list) or not raw:
        raise ArtifactError("INVALID_OBSERVATION", "选项 key 必须是非空数组。", 422)
    if any(not isinstance(item, str) or not item.strip() for item in raw):
        raise ArtifactError("INVALID_OBSERVATION", "选项 key 必须是非空字符串。", 422)
    keys = tuple(item.strip() for item in raw)
    if len(set(keys)) != len(keys):
        raise ArtifactError("INVALID_OBSERVATION", "选项 key 不能重复。", 422)
    instrument = _practice_choice_instrument(artifact)
    if instrument is None:
        raise ArtifactError(
            "INVALID_OBSERVATION", "这张卡片没有可验证的选项绑定，不能按选项 key 判定。", 422
        )
    if not set(keys) <= instrument.keys:
        raise ArtifactError(
            "INVALID_OBSERVATION", "选项 key 不属于这张卡片绑定的题目选项。", 422
        )
    if instrument.allows_multiple:
        if not keys:
            raise ArtifactError("INVALID_OBSERVATION", "多选至少需要一个选项。", 422)
    elif len(keys) != 1:
        raise ArtifactError(
            "INVALID_OBSERVATION", "这道题只允许选择一个选项。", 422
        )
    return keys


def _selected_option_indices(answer: Mapping[str, Any]) -> tuple[int, ...] | None:
    """Selected indices, kept as display/record data only.

    ``optionIndex`` is the pre-multi-select shape and is read as a one-element
    selection so a legacy client keeps working. Indices are never resolved to
    question keys: the server did not render this list, so the mapping would be a
    guess (``choice_criterion`` explains why only keys can be judged).
    """
    raw = answer.get("optionIndices")
    if raw is None:
        single = answer.get("optionIndex")
        if single is None:
            return None
        raw = [single]
    if not isinstance(raw, list) or not raw:
        raise ArtifactError("INVALID_OBSERVATION", "选项下标必须是非空数组。", 422)
    indices: list[int] = []
    for item in raw:
        if isinstance(item, bool) or not isinstance(item, int) or item < 0:
            raise ArtifactError("INVALID_OBSERVATION", "选项下标无效。", 422)
        indices.append(item)
    if len(set(indices)) != len(indices):
        raise ArtifactError("INVALID_OBSERVATION", "选项下标不能重复。", 422)
    return tuple(indices)


def _choice_body_text(
    *,
    artifact: Mapping[str, Any],
    selected_keys: tuple[str, ...] | None,
    selected_indices: tuple[int, ...] | None,
) -> str:
    """What the observation states the learner picked, resolved server-side."""
    instrument = _practice_choice_instrument(artifact)
    if selected_keys is not None and instrument is not None:
        selected = set(selected_keys)
        return "\n".join(
            option.text for option in instrument.options if option.key in selected
        )
    if selected_indices is not None:
        return "、".join(f"选项 #{index + 1}" for index in selected_indices)
    return ""


# ---------------------------------------------------------------------------
# Validation: shape only, never the component tree
# ---------------------------------------------------------------------------


def _require_kind(value: object) -> str:
    if not isinstance(value, str) or value not in ARTIFACT_KINDS:
        raise ValueError(f"kind 必须是 {'/'.join(ARTIFACT_KINDS)} 之一，收到 {value!r}。")
    return value


_ARTIFACT_ID_PATTERN = re.compile(r"^art_[0-9a-f]{32}$")


def _require_artifact_id(value: object) -> str:
    """A caller-supplied id must be the domain id shape (``art_<32 hex>``)."""
    if not isinstance(value, str) or not _ARTIFACT_ID_PATTERN.fullmatch(value):
        raise ValueError(f"artifact_id 必须是 art_<32 位十六进制>，收到 {value!r}。")
    return value


def _require_title(value: object) -> str:
    if not isinstance(value, str):
        raise ValueError("title 必须是字符串。")
    title = value.strip()
    if not title:
        raise ValueError("title 不能为空。")
    return title


def _require_raw(value: object) -> str:
    if not isinstance(value, str):
        raise ValueError("raw 必须是字符串。")
    return value


def _require_version(value: object, *, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"{field} 必须是从 1 开始的整数，收到 {value!r}。")
    return value


def _require_revision(value: object) -> int:
    """A compare-and-set token is a stored revision: an integer from 1 upwards."""
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"expected_revision 必须是从 1 开始的整数，收到 {value!r}。")
    return value


def _require_flag(value: object) -> bool:
    if not isinstance(value, bool):
        raise ValueError("ephemeral 必须是布尔值。")
    return value


def _optional_text(value: object) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError("run_id 必须是字符串或 None。")
    text = value.strip()
    return text or None


def _serialize_document(document: object) -> str:
    """Store the component tree verbatim; only serializability is checked here."""
    try:
        return json.dumps(document, ensure_ascii=False)
    except (TypeError, ValueError) as exc:
        raise ValueError("document 无法序列化为 JSON。") from exc


def _serialize_sources(sources: object) -> str:
    if isinstance(sources, (str, bytes)) or not isinstance(sources, Sequence):
        raise ValueError("sources 必须是数组。")
    for candidate in sources:
        if not isinstance(candidate, Mapping):
            raise ValueError("sources 的每一项都必须是对象。")
    try:
        return json.dumps(list(sources), ensure_ascii=False)
    except (TypeError, ValueError) as exc:
        raise ValueError("sources 无法序列化为 JSON。") from exc


def readable_identifier(value: object) -> str | None:
    """A stored id is ``art_<hex>``; anything else cannot match a row.

    Shared by every artifact read/write entry so a path like ``<id>@1`` (an
    archive key, not a public id) is rejected uniformly instead of matching a
    saved row on one endpoint only.
    """
    if not isinstance(value, str):
        return None
    identifier = value.strip()
    if not identifier or "@" in identifier or len(identifier) > MAX_IDENTIFIER_LENGTH:
        return None
    return identifier


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")
