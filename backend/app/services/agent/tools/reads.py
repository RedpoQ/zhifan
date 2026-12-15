"""Read-only tools: every handler delegates to an owning Application service.

Nothing here writes, and nothing here may: a read tool is what the MCP stdio
path exposes, and that path has no dispatcher in front of it to check a grant.
Each handler calls one public service function with the context's ``db_path``
and returns its result unchanged — no SQL, no file paths, no private helpers.
"""

from __future__ import annotations

from collections.abc import Mapping

from app.services import document_query_service
from app.services.agent.learning_context import MAX_MATERIAL_CHARS
from app.services.agent.policy_snapshot import UNIT_READ_TOOL, ToolPolicyReason
from app.services.agent.tools.spec import (
    ToolContext,
    ToolGroup,
    ToolNotAllowed,
    ToolResourceNotFound,
    ToolResult,
    ToolRisk,
    ToolSpec,
    require_argument,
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
)

__all__ = ["SPECS"]
