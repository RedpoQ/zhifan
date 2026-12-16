"""Read-only tools: every handler delegates to an owning Application service.

Nothing here writes, and nothing here may: a read tool is what the MCP stdio
path exposes, and that path has no dispatcher in front of it to check a grant.
Each handler calls one public service function with the context's ``db_path``
and returns its result unchanged — no SQL, no file paths, no private helpers.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime

from app.services import document_query_service
from app.services.agent import attempt_history
from app.services.agent.learning_context import MAX_MATERIAL_CHARS
from app.services.agent.policy_snapshot import (
    ATTEMPT_DETAIL_TOOL,
    ATTEMPT_SEARCH_TOOL,
    UNIT_READ_TOOL,
    ToolPolicyReason,
)
from app.services.agent.tools.spec import (
    ToolContext,
    ToolGroup,
    ToolNotAllowed,
    ToolResourceNotFound,
    ToolResult,
    ToolRisk,
    ToolSpec,
    require_argument,
    require_authorized_thread,
    require_authorized_unit,
)
from app.services.local_retrieval import MAX_TOP_K

_READ_SCHEMA: Mapping[str, object] = {
    "type": "object",
    "additionalProperties": False,
    "properties": {},
}


def _document_list(context: ToolContext, arguments: Mapping[str, object]) -> ToolResult:
    documents = document_query_service.list_documents(db_path=context.db_path)
    return ToolResult(payload={"documents": documents, "total": len(documents)})


def _document_read_unit(context: ToolContext, arguments: Mapping[str, object]) -> ToolResult:
    requested = arguments.get("segment")
    segment = (
        requested
        if isinstance(requested, int) and not isinstance(requested, bool)
        else 1
    )
    material = context.authorized_material
    if material is not None:
        unit = document_query_service.read_unit(
            material.document_id,
            material.learning_unit_id,
            segment=segment,
            char_budget=MAX_MATERIAL_CHARS,
            db_path=context.db_path,
        )
        if (
            material.content_revision_id
            and unit.get("segment") is not None
            and unit.get("contentRevisionId") != material.content_revision_id
        ):
            raise ToolNotAllowed(
                "the authorized learning unit revision changed; "
                "start a new run to read it",
                detail={"reason": ToolPolicyReason.OUTSIDE_READ_SCOPE.value},
            )
        return ToolResult(payload={"unit": unit})
    unit = document_query_service.read_unit(
        require_argument(arguments, "documentId"),
        require_argument(arguments, "unitId"),
        segment=segment,
        char_budget=MAX_MATERIAL_CHARS,
        db_path=context.db_path,
    )
    return ToolResult(payload={"unit": unit})


def _document_chunk_sources(
    context: ToolContext, arguments: Mapping[str, object]
) -> ToolResult:
    sources = document_query_service.chunk_sources(
        require_argument(arguments, "documentId"),
        require_argument(arguments, "contentRevisionId"),
        require_argument(arguments, "chunkId"),
        db_path=context.db_path,
    )
    return ToolResult(payload={"sources": sources})


def _document_search(context: ToolContext, arguments: Mapping[str, object]) -> ToolResult:
    query = require_argument(arguments, "query")
    document_id = arguments.get("documentId")
    # ``topK`` is declared as an integer in ``[1, MAX_TOP_K]`` and the execution
    # gate enforces that bound (#484); the default is all this layer adds.
    top_k = int(arguments.get("topK") or 5)
    hits = document_query_service.search(
        query,
        db_path=context.db_path,
        document_id=document_id if isinstance(document_id, str) else None,
        top_k=top_k,
    )
    return ToolResult(payload={"results": hits, "total": len(hits)})


def _review_queue(context: ToolContext, arguments: Mapping[str, object]) -> ToolResult:
    # Imported here: review_task_service itself imports storage primitives and
    # is only needed when this tool is actually called.
    from app.services.review_task_service import list_review_tasks_for_document

    tasks = list_review_tasks_for_document(
        require_argument(arguments, "documentId"), db_path=context.db_path
    )
    return ToolResult(
        payload={
            "tasks": [task.model_dump() for task in tasks],
            "total": len(tasks),
        }
    )


def _review_task(context: ToolContext, arguments: Mapping[str, object]) -> ToolResult:
    from app.services.review_task_service import get_review_task_by_id

    task = get_review_task_by_id(
        require_argument(arguments, "reviewTaskId"), db_path=context.db_path
    )
    if task is None:
        raise ToolResourceNotFound(
            "review task not found", detail={"reason": "not_found"}
        )
    return ToolResult(payload={"task": task.model_dump()})


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _outside_scope() -> ToolNotAllowed:
    return ToolNotAllowed(
        "the requested learning record is outside this run's authorized read scope",
        detail={"reason": ToolPolicyReason.OUTSIDE_READ_SCOPE.value},
    )


def _history_filters(
    context: ToolContext, arguments: Mapping[str, object]
) -> dict[str, str | None]:
    scope = context.read_scope
    if not scope.is_global and not scope.is_local:
        raise _outside_scope()
    since = attempt_history.mapping_text(arguments, "since")
    until = attempt_history.mapping_text(arguments, "until")
    keyword = attempt_history.mapping_text(arguments, "keyword")
    requested_thread = attempt_history.mapping_text(arguments, "threadId")
    requested_document = attempt_history.mapping_text(arguments, "documentId")
    requested_unit = attempt_history.mapping_text(arguments, "learningUnitId")
    restrict_thread = None
    restrict_document = None
    restrict_unit = None
    restrict_revision = None
    if scope.is_global:
        if requested_thread is not None:
            require_authorized_thread(context, requested_thread)
        if requested_document is not None and requested_unit is not None:
            require_authorized_unit(context, requested_document, requested_unit)
        return {
            "since": since,
            "until": until,
            "keyword": keyword,
            "thread_id": requested_thread,
            "document_id": requested_document,
            "learning_unit_id": requested_unit,
            "content_revision_id": None,
        }
    if scope.document_id is not None and scope.learning_unit_id is not None:
        if requested_document is not None:
            require_authorized_unit(
                context,
                requested_document,
                requested_unit or scope.learning_unit_id,
            )
        if requested_unit is not None:
            require_authorized_unit(
                context,
                requested_document or scope.document_id,
                requested_unit,
            )
        current_revision = attempt_history.read_unit_revision(
            db_path=context.db_path,
            document_id=scope.document_id,
            learning_unit_id=scope.learning_unit_id,
        )
        if current_revision is None:
            raise _outside_scope()
        require_authorized_unit(
            context,
            scope.document_id,
            scope.learning_unit_id,
            content_revision_id=current_revision,
        )
        restrict_document = scope.document_id
        restrict_unit = scope.learning_unit_id
        restrict_revision = current_revision
    elif requested_document is not None or requested_unit is not None:
        require_authorized_unit(
            context, requested_document or "", requested_unit or ""
        )
    if scope.thread_id is not None:
        if requested_thread is not None:
            require_authorized_thread(context, requested_thread)
        current_thread_revision = attempt_history.read_thread_revision(
            db_path=context.db_path, thread_id=scope.thread_id
        )
        if current_thread_revision is None:
            raise _outside_scope()
        require_authorized_thread(
            context, scope.thread_id, revision=current_thread_revision
        )
        restrict_thread = scope.thread_id
    elif requested_thread is not None:
        require_authorized_thread(context, requested_thread)
    return {
        "since": since,
        "until": until,
        "keyword": keyword,
        "thread_id": restrict_thread or requested_thread,
        "document_id": restrict_document or requested_document,
        "learning_unit_id": restrict_unit or requested_unit,
        "content_revision_id": restrict_revision,
    }


def _attempt_search(
    context: ToolContext, arguments: Mapping[str, object]
) -> ToolResult:
    filters = _history_filters(context, arguments)
    limit = arguments.get("limit", attempt_history.DEFAULT_HISTORY_LIMIT)
    offset = arguments.get("offset", 0)
    payload = attempt_history.search_attempt_history(
        db_path=context.db_path,
        as_of=_now(),
        since=filters["since"],
        until=filters["until"],
        keyword=filters["keyword"],
        thread_id=filters["thread_id"],
        document_id=filters["document_id"],
        learning_unit_id=filters["learning_unit_id"],
        content_revision_id=filters["content_revision_id"],
        limit=(
            int(limit)
            if isinstance(limit, int)
            else attempt_history.DEFAULT_HISTORY_LIMIT
        ),
        offset=int(offset) if isinstance(offset, int) else 0,
    )
    return ToolResult(payload=payload)


def _authorize_attempt_locator(
    context: ToolContext, locator: Mapping[str, object]
) -> None:
    scope = context.read_scope
    document_id = "" if locator["documentId"] is None else str(locator["documentId"])
    unit_id = (
        "" if locator["learningUnitId"] is None else str(locator["learningUnitId"])
    )
    if scope.is_global:
        require_authorized_unit(context, document_id, unit_id)
        return
    if not scope.is_local:
        raise _outside_scope()
    thread_id = locator["threadId"]
    if scope.thread_id is not None and thread_id == scope.thread_id:
        revision = locator["threadRevision"]
        if revision is None:
            raise _outside_scope()
        require_authorized_thread(context, str(thread_id), revision=int(revision))
        return
    revision_id = (
        ""
        if locator["contentRevisionId"] is None
        else str(locator["contentRevisionId"])
    )
    require_authorized_unit(
        context,
        document_id,
        unit_id,
        content_revision_id=revision_id,
    )


def _attempt_detail(
    context: ToolContext, arguments: Mapping[str, object]
) -> ToolResult:
    attempt_id = require_argument(arguments, "attemptId")
    locator = attempt_history.read_attempt_locator(
        db_path=context.db_path, attempt_id=attempt_id
    )
    if locator is None:
        raise ToolResourceNotFound(
            "answer attempt not found", detail={"reason": "not_found"}
        )
    _authorize_attempt_locator(context, locator)
    item = attempt_history.read_attempt_detail(
        db_path=context.db_path, attempt_id=attempt_id, as_of=_now()
    )
    if item is None:
        raise ToolResourceNotFound(
            "answer attempt not found", detail={"reason": "not_found"}
        )
    return ToolResult(payload={"attempt": item})


#: Registered in this order; ``catalog.DEFAULT_MODULES`` decides when this
#: module runs, and the tuple decides what it contributes.
SPECS: tuple[ToolSpec, ...] = (
    ToolSpec(
        name="document.list",
        group=ToolGroup.QUERY,
        risk=ToolRisk.READ,
        description="List the user's documents with status and chunk counts.",
        input_schema=dict(_READ_SCHEMA),
        handler=_document_list,
    ),
    ToolSpec(
        name=UNIT_READ_TOOL,
        group=ToolGroup.QUERY,
        risk=ToolRisk.READ,
        description=(
            "Read one learning unit as an outline plus one segment bounded by the"
            " material character budget; pass `segment` to read the next one."
            " Outline entries list every section title in order and exact body ranges."
        ),
        input_schema={
            "type": "object",
            "additionalProperties": False,
            "required": ["documentId", "unitId"],
            "properties": {
                "documentId": {"type": "string"},
                "unitId": {"type": "string"},
                "segment": {"type": "integer", "minimum": 1},
            },
        },
        handler=_document_read_unit,
    ),
    ToolSpec(
        name="document.chunk_sources",
        group=ToolGroup.QUERY,
        risk=ToolRisk.READ,
        description="Locate the verifiable source range of one chunk.",
        input_schema={
            "type": "object",
            "additionalProperties": False,
            "required": ["documentId", "contentRevisionId", "chunkId"],
            "properties": {
                "documentId": {"type": "string"},
                "contentRevisionId": {"type": "string"},
                "chunkId": {"type": "string"},
            },
        },
        handler=_document_chunk_sources,
    ),
    ToolSpec(
        name="document.search",
        group=ToolGroup.QUERY,
        risk=ToolRisk.READ,
        description="Search document chunks with the local full-text index.",
        input_schema={
            "type": "object",
            "additionalProperties": False,
            "required": ["query"],
            "properties": {
                "query": {"type": "string", "minLength": 1},
                "documentId": {"type": "string"},
                # The same bound the retriever clamps to: a larger ``topK`` is
                # refused as ``invalid_arguments`` instead of coming back as a
                # smaller hit list the caller cannot tell from "no more hits"
                # (#479).
                "topK": {"type": "integer", "minimum": 1, "maximum": MAX_TOP_K},
            },
        },
        handler=_document_search,
    ),
    ToolSpec(
        name="review.queue",
        group=ToolGroup.REVIEW,
        risk=ToolRisk.READ,
        description="Read the review task projection for one document.",
        input_schema={
            "type": "object",
            "additionalProperties": False,
            "required": ["documentId"],
            "properties": {"documentId": {"type": "string"}},
        },
        handler=_review_queue,
    ),
    ToolSpec(
        name="review.task",
        group=ToolGroup.REVIEW,
        risk=ToolRisk.READ,
        description="Read one review task with its latest validation feedback.",
        input_schema={
            "type": "object",
            "additionalProperties": False,
            "required": ["reviewTaskId"],
            "properties": {"reviewTaskId": {"type": "string"}},
        },
        handler=_review_task,
    ),
    ToolSpec(
        name=ATTEMPT_SEARCH_TOOL,
        group=ToolGroup.QUERY,
        risk=ToolRisk.READ,
        description=(
            "Search the learner's answer-attempt history with optional time,"
            " keyword, thread, document or learning-unit filters. Returns a"
            " bounded page of summaries whose attemptId can be passed to"
            " attempt.detail to read the original record."
        ),
        input_schema={
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "since": {"type": "string", "minLength": 1},
                "until": {"type": "string", "minLength": 1},
                "keyword": {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": attempt_history.MAX_HISTORY_KEYWORD_CHARS,
                },
                "threadId": {"type": "string", "minLength": 1},
                "documentId": {"type": "string", "minLength": 1},
                "learningUnitId": {"type": "string", "minLength": 1},
                "limit": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": attempt_history.MAX_HISTORY_PAGE_SIZE,
                    "default": attempt_history.DEFAULT_HISTORY_LIMIT,
                },
                "offset": {
                    "type": "integer",
                    "minimum": 0,
                    "maximum": 10000,
                    "default": 0,
                },
            },
        },
        handler=_attempt_search,
    ),
    ToolSpec(
        name=ATTEMPT_DETAIL_TOOL,
        group=ToolGroup.QUERY,
        risk=ToolRisk.READ,
        description=(
            "Read one answer attempt: stem, the learner's actual answer,"
            " verdict wording, three-way hint state, time, thread and unit,"
            " truncation and missing markers. Never returns standard answers."
        ),
        input_schema={
            "type": "object",
            "additionalProperties": False,
            "required": ["attemptId"],
            "properties": {"attemptId": {"type": "string", "minLength": 1}},
        },
        handler=_attempt_detail,
    ),
)

__all__ = ["SPECS"]
