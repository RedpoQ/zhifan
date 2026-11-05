"""The only tool definition registry.

Rules encoded here:

* one definition per tool: name, risk, JSON Schema, handler, and the dependency
  it needs. The future MCP server and the run service both read this registry,
  so the model-facing tool list cannot drift from the executable one;
* handlers only call public Application services (no SQL, no file paths, no
  private helpers). Write handlers are *not* wired to a domain writer yet, so
  they are registered as unavailable and refuse with an explicit error instead
  of pretending to save;
* an unavailable tool stays visible with a stated reason, which is what lets the
  UI say "笔记功能尚未就绪" rather than "已完成".
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Callable, Mapping, Sequence

from app.services import document_query_service
from app.services.agent.run_service import AgentError


class ToolGroup(StrEnum):
    QUERY = "query"
    WORKSPACE = "workspace"
    NOTE = "note"
    GOAL = "goal"
    ACTIVITY = "activity"
    REVIEW = "review"
    ARTIFACT = "artifact"


class ToolRisk(StrEnum):
    READ = "read"
    PROPOSE = "propose"
    WRITE = "write"


class ToolResourceNotFound(AgentError):
    """The requested domain object does not exist (frozen RESOURCE_NOT_FOUND)."""

    code = "RESOURCE_NOT_FOUND"


class ToolNotAllowed(AgentError):
    """The tool is unknown, out of scope, or its dependency has not landed.

    No new error code is invented: the frozen set has no "tool" code, and this
    failure is exactly "the runtime cannot perform this capability".
    """

    code = "MODEL_CAPABILITY_UNSUPPORTED"


@dataclass(frozen=True, slots=True)
class ToolContext:
    db_path: Path | str


@dataclass(frozen=True, slots=True)
class ToolResult:
    """What a successful tool call returns.

    A write result must carry the real persisted ids and revisions; a read
    result carries data and no ids. An empty ``resource_ids`` on a write is a
    bug, not a style choice.
    """

    payload: Mapping[str, object] = field(default_factory=dict)
    resource_ids: tuple[str, ...] = ()
    revisions: Mapping[str, int] = field(default_factory=dict)


ToolHandler = Callable[[ToolContext, Mapping[str, object]], ToolResult]


@dataclass(frozen=True, slots=True)
class ToolSpec:
    name: str
    group: ToolGroup
    risk: ToolRisk
    description: str
    input_schema: Mapping[str, object]
    handler: ToolHandler | None
    requires_grant: bool = False
    depends_on: str | None = None
    unavailable_reason: str | None = None

    @property
    def available(self) -> bool:
        return self.handler is not None and self.unavailable_reason is None

    def public_view(self) -> dict[str, object]:
        return {
            "name": self.name,
            "group": str(self.group),
            "risk": str(self.risk),
            "description": self.description,
            "inputSchema": dict(self.input_schema),
            "requiresGrant": self.requires_grant,
            "available": self.available,
            "unavailableReason": self.unavailable_reason,
            "dependsOn": self.depends_on,
        }


def _require(arguments: Mapping[str, object], key: str) -> str:
    value = arguments.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ToolNotAllowed(
            f"argument '{key}' is required",
            detail={"reason": "invalid_arguments", "argument": key},
        )
    return value


def _optional_int(arguments: Mapping[str, object], key: str) -> int | None:
    value = arguments.get(key)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ToolNotAllowed(
            f"argument '{key}' must be a positive integer",
            detail={"reason": "invalid_arguments", "argument": key},
        )
    return value


# ---------------------------------------------------------------------------
# Handlers (read-only; each delegates to the owning service)
# ---------------------------------------------------------------------------


def _document_list(context: ToolContext, arguments: Mapping[str, object]) -> ToolResult:
    documents = document_query_service.list_documents(db_path=context.db_path)
    return ToolResult(payload={"documents": documents, "total": len(documents)})


def _document_read_unit(context: ToolContext, arguments: Mapping[str, object]) -> ToolResult:
    unit = document_query_service.read_unit(
        _require(arguments, "documentId"),
        _require(arguments, "unitId"),
        db_path=context.db_path,
    )
    return ToolResult(payload={"unit": unit})


def _document_chunk_sources(
    context: ToolContext, arguments: Mapping[str, object]
) -> ToolResult:
    sources = document_query_service.chunk_sources(
        _require(arguments, "documentId"),
        _require(arguments, "contentRevisionId"),
        _require(arguments, "chunkId"),
        db_path=context.db_path,
    )
    return ToolResult(payload={"sources": sources})


def _document_search(context: ToolContext, arguments: Mapping[str, object]) -> ToolResult:
    query = _require(arguments, "query")
    document_id = arguments.get("documentId")
    top_k = _optional_int(arguments, "topK") or 5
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
        _require(arguments, "documentId"), db_path=context.db_path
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
        _require(arguments, "reviewTaskId"), db_path=context.db_path
    )
    if task is None:
        raise ToolResourceNotFound(
            "review task not found", detail={"reason": "not_found"}
        )
    return ToolResult(payload={"task": task.model_dump()})


_READ_SCHEMA: Mapping[str, object] = {
    "type": "object",
    "additionalProperties": False,
    "properties": {},
}


def _unavailable(name: str, depends_on: str, reason: str) -> ToolHandler:
    def handler(context: ToolContext, arguments: Mapping[str, object]) -> ToolResult:
        raise ToolNotAllowed(
            f"{name} is not available yet: {reason}",
            detail={"reason": "dependency_not_ready", "tool": name, "dependsOn": depends_on},
        )

    return handler


# Write tools are declared (so the model-facing list is honest and stable) but
# have no writer until the owning domain lands. They refuse; they never claim a
# save.
_WRITE_TOOLS: tuple[tuple[str, ToolGroup, str, str, Mapping[str, object]], ...] = (
    (
        "note.create",
        ToolGroup.NOTE,
        "W4-01",
        "Create a note from an explicitly requested title and body.",
        {
            "type": "object",
            "additionalProperties": False,
            "required": ["title", "body"],
            "properties": {
                "title": {"type": "string", "maxLength": 200},
                "body": {"type": "string"},
                "goalIds": {"type": "array", "items": {"type": "string"}},
            },
        },
    ),
    (
        "note.patch",
        ToolGroup.NOTE,
        "W4-01",
        "Apply a targeted edit to one note revision.",
        {
            "type": "object",
            "additionalProperties": False,
            "required": ["noteId", "expectedRevision", "patch"],
            "properties": {
                "noteId": {"type": "string"},
                "expectedRevision": {"type": "integer", "minimum": 1},
                "patch": {"type": "object"},
            },
        },
    ),
    (
        "note.link",
        ToolGroup.NOTE,
        "W4-04",
        "Create a link between two notes.",
        {
            "type": "object",
            "additionalProperties": False,
            "required": ["fromNoteId", "toNoteId"],
            "properties": {
                "fromNoteId": {"type": "string"},
                "toNoteId": {"type": "string"},
            },
        },
    ),
    (
        "goal.create",
        ToolGroup.GOAL,
        "W5-01",
        "Create a product goal with the intent the user stated.",
        {
            "type": "object",
            "additionalProperties": False,
            "required": ["intent"],
            "properties": {
                "intent": {"type": "string"},
                "title": {"type": "string"},
                "targetDate": {"type": "string"},
            },
        },
    ),
    (
        "plan.propose",
        ToolGroup.GOAL,
        "W5-03",
        "Propose a plan version for the user to accept; writes nothing.",
        {
            "type": "object",
            "additionalProperties": False,
            "required": ["goalId", "tasks"],
            "properties": {
                "goalId": {"type": "string"},
                "tasks": {"type": "array", "items": {"type": "object"}},
            },
        },
    ),
    (
        "plan.apply",
        ToolGroup.GOAL,
        "W5-03",
        "Apply one accepted plan proposal.",
        {
            "type": "object",
            "additionalProperties": False,
            "required": ["goalId", "proposalId", "expectedRevision"],
            "properties": {
                "goalId": {"type": "string"},
                "proposalId": {"type": "string"},
                "expectedRevision": {"type": "integer", "minimum": 1},
            },
        },
    ),
    (
        "activity.record_external",
        ToolGroup.ACTIVITY,
        "W1-02",
        "Record learning done outside the app, attributed to user_report.",
        {
            "type": "object",
            "additionalProperties": False,
            "required": ["verbatim", "occurredAt"],
            "properties": {
                "verbatim": {"type": "string"},
                "occurredAt": {"type": "string"},
                "durationMinutes": {"type": "integer", "minimum": 1},
            },
        },
    ),
    (
        "artifact.create",
        ToolGroup.ARTIFACT,
        "W3-06",
        "Create a teaching artifact opened in a new central view.",
        {
            "type": "object",
            "additionalProperties": False,
            "required": ["title", "blocks"],
            "properties": {
                "title": {"type": "string"},
                "blocks": {"type": "array", "items": {"type": "object"}},
            },
        },
    ),
    (
        "review.record_attempt",
        ToolGroup.REVIEW,
        "W6-02",
        "Record one review attempt for a review scope.",
        {
            "type": "object",
            "additionalProperties": False,
            "required": ["reviewScopeId", "answer"],
            "properties": {
                "reviewScopeId": {"type": "string"},
                "answer": {"type": "string"},
                "hintUsed": {"type": "boolean"},
            },
        },
    ),
)


class ToolCatalog:
    def __init__(self, specs: Sequence[ToolSpec] = ()) -> None:
        self._specs: dict[str, ToolSpec] = {}
        for spec in specs:
            self.register(spec)

    def register(self, spec: ToolSpec) -> ToolSpec:
        if spec.name in self._specs:
            raise ValueError(f"duplicate tool definition: {spec.name}")
        self._specs[spec.name] = spec
        return spec

    def get(self, name: str) -> ToolSpec | None:
        return self._specs.get(name)

    def names(self) -> tuple[str, ...]:
        return tuple(sorted(self._specs))

    def all(self) -> tuple[ToolSpec, ...]:
        return tuple(self._specs[name] for name in sorted(self._specs))

    def require(self, name: str) -> ToolSpec:
        spec = self._specs.get(name)
        if spec is None:
            raise ToolNotAllowed(
                f"tool '{name}' is not registered",
                detail={"reason": "tool_not_allowed", "tool": name},
            )
        if spec.unavailable_reason is not None or spec.handler is None:
            raise ToolNotAllowed(
                f"tool '{name}' is not available yet",
                detail={
                    "reason": "dependency_not_ready",
                    "tool": name,
                    "dependsOn": spec.depends_on,
                },
            )
        return spec

    def mcp_tool_schemas(self) -> list[dict[str, object]]:
        """Available tools as MCP ``tools/list`` entries (read-only subset today)."""

        return [
            {
                "name": spec.name.replace(".", "_"),
                "description": spec.description,
                "inputSchema": dict(spec.input_schema),
            }
            for spec in self.all()
            if spec.available
        ]


def build_default_catalog() -> ToolCatalog:
    """The Desktop V1 first-pass catalog.

    Read tools call existing Application services. Write tools are declared with
    their dependency so the model and the UI can say what is missing without any
    of them claiming success.
    """

    catalog = ToolCatalog()
    catalog.register(
        ToolSpec(
            name="document.list",
            group=ToolGroup.QUERY,
            risk=ToolRisk.READ,
            description="List the user's documents with status and chunk counts.",
            input_schema=dict(_READ_SCHEMA),
            handler=_document_list,
        )
    )
    catalog.register(
        ToolSpec(
            name="document.read_unit",
            group=ToolGroup.QUERY,
            risk=ToolRisk.READ,
            description="Read one learning unit body with its source blocks.",
            input_schema={
                "type": "object",
                "additionalProperties": False,
                "required": ["documentId", "unitId"],
                "properties": {
                    "documentId": {"type": "string"},
                    "unitId": {"type": "string"},
                },
            },
            handler=_document_read_unit,
        )
    )
    catalog.register(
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
        )
    )
    catalog.register(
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
                    "topK": {"type": "integer", "minimum": 1, "maximum": 20},
                },
            },
            handler=_document_search,
        )
    )
    catalog.register(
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
        )
    )
    catalog.register(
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
        )
    )

    for name, group, depends_on, description, schema in _WRITE_TOOLS:
        catalog.register(
            ToolSpec(
                name=name,
                group=group,
                risk=ToolRisk.PROPOSE
                if name.endswith(".propose") or name.endswith(".patch")
                else ToolRisk.WRITE,
                description=description,
                input_schema=schema,
                handler=_unavailable(name, depends_on, "the agent write path is not wired yet"),
                requires_grant=not name.endswith(".propose"),
                depends_on=depends_on,
                # The domain service may already exist (note_service, activity_service);
                # what is missing is this agent-side write path. Saying "W4 has not
                # landed" after W4 landed would be a false statement to the model.
                unavailable_reason=(
                    f"the agent write path is not wired yet (slice {depends_on})"
                ),
            )
        )
    return catalog


__all__ = [
    "ToolCatalog",
    "ToolResourceNotFound",
    "ToolContext",
    "ToolGroup",
    "ToolNotAllowed",
    "ToolResult",
    "ToolRisk",
    "ToolSpec",
    "build_default_catalog",
]
