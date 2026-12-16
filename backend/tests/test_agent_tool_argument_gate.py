"""The declared ``input_schema`` is a gate at execution time (#479).

What #479 fixed: the sixteen tool schemas were a declaration the execution path
never read. A 201-character note title travelled to the domain, ``topK=1000`` was
clamped by the retriever and answered as a success, and an extra key on a scoped
read came back as ``outside_read_scope`` — three different ways for a wrong
argument to be reported as something other than a wrong argument.

These tests keep the schema and the gate in step in both directions:

* every declared constraint class is refused, with the field at fault named
  (the negative cases);
* every tool accepts a legal call (the positive cases), so the gate cannot start
  refusing work the tool can do;
* every keyword a schema declares is one the gate enforces, so a schema cannot
  promise a constraint nothing checks;
* the object schemas without a property whitelist are exactly the ones whose
  payload belongs to another owner, so a new bare ``object`` cannot slip in.
"""

from __future__ import annotations

from typing import Mapping

import pytest

from app.services.agent.tools import (
    ToolNotAllowed,
    build_default_catalog,
    validate_tool_arguments,
)
from app.services.agent.tools.spec import (
    SCHEMA_ANNOTATIONS,
    SCHEMA_KEYWORDS,
    SCHEMA_TYPES,
    ArgumentRefusal,
    ToolSpec,
)

#: One legal call per registered tool. The table is asserted to cover the whole
#: catalog: a new tool without a positive case fails the coverage test below, so
#: "legal calls still work" cannot be forgotten.
VALID_ARGUMENTS: dict[str, dict[str, object]] = {
    "activity.record_external": {"verbatim": "读了 45 分钟", "occurredAt": "2026-11-04"},
    "attempt.detail": {"attemptId": "attempt-1"},
    "attempt.search": {
        "since": "2026-01-01T00:00:00+00:00",
        "until": "2026-01-02T00:00:00+00:00",
        "keyword": "二分",
        "threadId": "thread-1",
        "documentId": "doc-1",
        "learningUnitId": "unit-1",
        "limit": 10,
        "offset": 0,
    },
    "artifact.create": {
        "title": "二分查找",
        "blocks": [{"id": "el_1", "component": "hint", "props": {"summary": "s"}}],
        "kind": "openui",
    },
    "document.chunk_sources": {
        "documentId": "doc-1",
        "contentRevisionId": "rev-1",
        "chunkId": "chunk-1",
    },
    "document.list": {},
    "document.read_unit": {"documentId": "doc-1", "unitId": "unit-1"},
    "document.search": {"query": "binary", "documentId": "doc-1", "topK": 20},
    "goal.create": {"intent": "通过考试", "title": "期末", "targetDate": "2026-12-31"},
    "note.create": {"title": "标题", "body": "正文"},
    "note.link": {"fromNoteId": "note-a", "toNoteId": "note-b"},
    "note.patch": {
        "noteId": "note-a",
        "expectedRevision": 1,
        "patch": {"title": "新标题", "body": "新正文"},
    },
    "plan.apply": {"goalId": "goal-a", "proposalId": "plan_revision_a"},
    "plan.propose": {
        "goalId": "goal-a",
        "tasks": [
            {
                "title": "读第一章",
                "description": "",
                "phaseId": "phase-a",
                "capabilityId": "cap-a",
                "dueOn": "2026-11-04",
                "estimatedMinutes": 45,
                "sortOrder": -1,
            }
        ],
    },
    "review.queue": {"documentId": "doc-1"},
    "review.record_attempt": {"reviewScopeId": "scope-1", "answer": "因为…", "hintUsed": False},
    "review.task": {"reviewTaskId": "task-1"},
    "study_thread.suggest_practice": {},
}

#: Object schemas that declare no property whitelist, and the owner of the shape
#: each one carries. A bare ``object`` is either a gap or a hand-off; naming the
#: owner keeps that decision made once instead of argued again per review.
BARE_OBJECT_SCHEMAS = {
    ("artifact.create", "blocks[]"): (
        "the block envelope is the frontend decoder's contract "
        "(decodeOpenUIArtifact); duplicating the catalog here would fork it"
    ),
    ("artifact.create", "sources[]"): (
        "opaque source references stored verbatim by artifact_service"
    ),
}


def _spec(catalog, name: str) -> ToolSpec:
    spec = catalog.get(name)
    assert spec is not None, name
    return spec


def _refusal(spec: ToolSpec, arguments: Mapping[str, object]) -> ArgumentRefusal:
    with pytest.raises(ToolNotAllowed) as excinfo:
        validate_tool_arguments(spec, arguments)
    error = excinfo.value
    detail = error.detail
    assert detail["reason"] == "invalid_arguments"
    assert error.code == "MODEL_CAPABILITY_UNSUPPORTED"
    # No fabricated domain code: nothing in the domain refused this call.
    assert "domainCode" not in detail
    assert detail["fix"].strip()
    assert detail["message"] in str(error)
    return ArgumentRefusal(
        field=str(detail["field"]),
        message=str(detail["message"]),
        fix=str(detail["fix"]),
        rule=str(detail["rule"]),
    )


# ---------------------------------------------------------------------------
# Positive: the gate does not refuse a legal call
# ---------------------------------------------------------------------------


def test_every_registered_tool_has_a_legal_call_that_passes_the_gate() -> None:
    catalog = build_default_catalog()
    assert set(VALID_ARGUMENTS) == set(catalog.names())

    for name in catalog.names():
        validate_tool_arguments(_spec(catalog, name), VALID_ARGUMENTS[name])


def test_the_gate_accepts_the_whole_declared_range() -> None:
    catalog = build_default_catalog()
    search = _spec(catalog, "document.search")
    note = _spec(catalog, "note.create")
    patch = _spec(catalog, "note.patch")

    validate_tool_arguments(search, {"query": "x", "topK": 1})
    validate_tool_arguments(search, {"query": "x", "topK": 20})
    validate_tool_arguments(note, {"title": "长" * 200, "body": ""})
    # An empty patch object is refused by ``minProperties``; one key is enough.
    validate_tool_arguments(
        patch, {"noteId": "note-a", "expectedRevision": 1, "patch": {"body": ""}}
    )


def test_a_tool_that_takes_no_argument_refuses_every_key() -> None:
    catalog = build_default_catalog()
    for name in ("document.list", "study_thread.suggest_practice"):
        spec = _spec(catalog, name)
        validate_tool_arguments(spec, {})
        refusal = _refusal(spec, {"queueId": "q"})
        assert refusal.rule == "additionalProperties"
        assert refusal.field == "queueId"


# ---------------------------------------------------------------------------
# Negative: one case per constraint class, and each names the field
# ---------------------------------------------------------------------------

CONSTRAINT_REFUSALS = (
    pytest.param(
        "document.search", {"query": "binary", "topK": "5"}, "topK", "type", id="type"
    ),
    pytest.param(
        "artifact.create",
        {"title": "t", "blocks": [], "kind": "interactive_html"},
        "kind",
        "enum",
        id="enum",
    ),
    pytest.param(
        "document.search", {"query": ""}, "query", "minLength", id="min-length"
    ),
    pytest.param(
        "note.create", {"title": "长" * 201, "body": ""}, "title", "maxLength",
        id="max-length",
    ),
    pytest.param(
        "activity.record_external",
        {"verbatim": "x", "occurredAt": "2026-11-04", "durationMinutes": 0},
        "durationMinutes",
        "minimum",
        id="minimum",
    ),
    pytest.param(
        "document.search", {"query": "x", "topK": 1000}, "topK", "maximum", id="maximum"
    ),
    pytest.param(
        "note.patch", {"noteId": "note-a", "expectedRevision": 1}, "patch", "required",
        id="required",
    ),
    pytest.param(
        "note.patch", {"noteId": "note-a", "expectedRevision": 0, "patch": {"title": "t"}},
        "expectedRevision",
        "minimum",
        id="nested-minimum",
    ),
    pytest.param(
        "note.patch", {"noteId": "note-a", "expectedRevision": 1, "patch": {}},
        "patch",
        "minProperties",
        id="min-properties",
    ),
    pytest.param(
        "note.patch",
        {"noteId": "note-a", "expectedRevision": 1, "patch": {"revision": 2}},
        "patch.revision",
        "additionalProperties",
        id="nested-additional-properties",
    ),
    pytest.param(
        "note.patch",
        {"noteId": "note-a", "expectedRevision": 1, "patch": {"title": 7}},
        "patch.title",
        "type",
        id="nested-type",
    ),
    pytest.param(
        "document.read_unit", {"documentId": "doc-1", "unitId": "unit-1", "offset": 2},
        "offset",
        "additionalProperties",
        id="additional-properties",
    ),
    pytest.param(
        "goal.create", {"intent": "通过考试"}, "title", "required", id="goal-title-required"
    ),
    pytest.param(
        "goal.create",
        {"title": "期末", "intent": "通过考试", "kind": "habit"},
        "kind",
        "enum",
        id="goal-kind-enum",
    ),
    pytest.param(
        "plan.apply",
        {"goalId": "goal-a", "proposalId": "plan_revision_a", "expectedRevision": 1},
        "expectedRevision",
        "additionalProperties",
        id="plan-apply-no-expected-revision",
    ),
    pytest.param(
        "plan.propose", {"goalId": "goal-a", "tasks": []}, "tasks", "minItems",
        id="min-items",
    ),
    pytest.param(
        "artifact.create",
        {
            "title": "二分查找",
            "blocks": [],
            "practiceQuestion": {
                "type": "single_choice",
                "stem": "哪个是 O(log n)？",
                "options": [{"key": str(index), "text": f"选项 {index}"} for index in range(9)],
                "correctKeys": ["0"],
            },
        },
        "practiceQuestion.options",
        "maxItems",
        id="max-items",
    ),
    pytest.param(
        "plan.propose", {"goalId": "goal-a", "tasks": ["读第一章"]}, "tasks[0]", "type",
        id="items-type",
    ),
    pytest.param(
        "plan.propose",
        {"goalId": "goal-a", "tasks": [{"title": "读", "owner": "me"}]},
        "tasks[0].owner",
        "additionalProperties",
        id="items-additional-properties",
    ),
    pytest.param(
        "plan.propose",
        {"goalId": "goal-a", "tasks": [{"estimatedMinutes": 30}]},
        "tasks[0].title",
        "required",
        id="items-required",
    ),
    pytest.param(
        "plan.propose",
        {"goalId": "goal-a", "tasks": [{"title": "读", "dueOn": 20261104}]},
        "tasks[0].dueOn",
        "type",
        id="items-nested-type",
    ),
)


@pytest.mark.parametrize(("tool", "arguments", "field", "rule"), CONSTRAINT_REFUSALS)
def test_a_declared_constraint_is_refused_with_the_field_at_fault(
    tool: str, arguments: dict[str, object], field: str, rule: str,
) -> None:
    catalog = build_default_catalog()
    refusal = _refusal(_spec(catalog, tool), arguments)
    assert (refusal.field, refusal.rule) == (field, rule)
    # The model reads the message and the next step, so both must name the field.
    assert field.split(".")[-1].split("[")[0] in refusal.message
    assert field in refusal.fix


def test_a_boolean_is_not_an_integer() -> None:
    """JSON ``true`` is not a number, even though Python's ``bool`` is an ``int``."""

    catalog = build_default_catalog()
    refusal = _refusal(_spec(catalog, "document.search"), {"query": "x", "topK": True})
    assert (refusal.field, refusal.rule) == ("topK", "type")


def test_only_the_first_violation_is_reported() -> None:
    catalog = build_default_catalog()
    refusal = _refusal(_spec(catalog, "document.search"), {"query": 5, "topK": 1000})
    assert refusal.field == "query"


# ---------------------------------------------------------------------------
# The gate and the declarations cannot drift
# ---------------------------------------------------------------------------


def _keywords(schema: Mapping[str, object]) -> set[str]:
    names: set[str] = set()
    for key, value in schema.items():
        names.add(str(key))
        if key == "properties" and isinstance(value, Mapping):
            for nested in value.values():
                if isinstance(nested, Mapping):
                    names |= _keywords(nested)
        elif key == "items" and isinstance(value, Mapping):
            names |= _keywords(value)
    return names


def _bare_objects(schema: Mapping[str, object], path: str, tool: str) -> list[tuple[str, str]]:
    """Object schemas that accept any key, with the path they sit at."""

    found: list[tuple[str, str]] = []
    if schema.get("type") == "object" and schema.get("additionalProperties") is not False:
        found.append((tool, path))
    properties = schema.get("properties")
    if isinstance(properties, Mapping):
        for key, nested in properties.items():
            if isinstance(nested, Mapping):
                found += _bare_objects(nested, f"{key}[]" if nested.get("type") == "array" else str(key), tool)
    items = schema.get("items")
    if isinstance(items, Mapping):
        found += _bare_objects(items, path, tool)
    return found


def test_every_declared_schema_keyword_is_one_the_gate_enforces() -> None:
    """A keyword the gate ignores would be a constraint nothing checks."""

    catalog = build_default_catalog()
    unknown: dict[str, set[str]] = {}
    for spec in catalog.all():
        unsupported = _keywords(spec.input_schema) - SCHEMA_KEYWORDS - SCHEMA_ANNOTATIONS
        if unsupported:
            unknown[spec.name] = unsupported
    assert unknown == {}

    for spec in catalog.all():
        declared = spec.input_schema.get("type")
        if declared is not None:
            assert declared in SCHEMA_TYPES


def test_the_object_schemas_without_a_whitelist_are_the_known_hand_offs() -> None:
    """A new bare ``object`` is a gap unless its owner is named here (#479)."""

    catalog = build_default_catalog()
    found: set[tuple[str, str]] = set()
    for spec in catalog.all():
        found |= set(_bare_objects(spec.input_schema, "arguments", spec.name))
    assert found == set(BARE_OBJECT_SCHEMAS)


def test_the_top_k_bound_is_the_retrievers_own_bound() -> None:
    """The declared ``maximum`` and the clamp downstream are one number."""

    from app.services.local_retrieval import MAX_TOP_K

    catalog = build_default_catalog()
    schema = _spec(catalog, "document.search").input_schema
    properties = schema["properties"]
    assert isinstance(properties, Mapping)
    top_k = properties["topK"]
    assert isinstance(top_k, Mapping)
    assert top_k["maximum"] == MAX_TOP_K
