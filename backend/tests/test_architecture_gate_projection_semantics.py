"""Architecture Gate: the projection keeps its semantics, on every end that shows it.

The unified Learning Workspace projection (#1160) is only trustworthy if three
things about it stay true as the code around it changes. This module owns those
three rules; the boundary module
(``test_architecture_gate_projection_boundary.py``) owns the "who may read what".

* ``PROJECTION-UNCONFIRMED-FACTS`` — a read-only projection never asserts a fact.
  Concepts and relations come from the candidate owner as *unconfirmed*
  candidates; the overlay states are derived, not judged. A projection module
  that emits ``confirmed: True``, a ``status`` of ``confirmed`` / ``validated`` /
  ``mastered``, or ``writesFormalFacts: True`` has turned a candidate into
  something the learner reads as settled knowledge — the exact regression
  #1157/#1160 exist to prevent. Passing the owner's own flag through
  (``value.get("confirmed") is True``) is allowed: a consumer cannot manufacture
  confirmation by copying it.
* ``PROJECTION-LEARNING-UNIT-ANCHOR`` — a LearningUnit stays a *chapter anchor*:
  document id, unit id, chunk ids, content revision. It is a locator, not a
  learning node, so the two places that build anchors must keep exactly those
  keys and must not gain a semantic field (title, summary, status, mastery,
  keyPoints, difficulties, confirmation...). The day an anchor carries a title it
  is a Concept by another name, and the sidebar/Map/Agent start describing a
  structure nobody projected.
* ``PROJECTION-STAMP`` — the three consumers (sidebar summary, Concept Map,
  Agent context) read identity from the same place: the projection's workspace
  revision and its stamp. A consumer that stops reading the stamp — or starts
  deriving its own digest — cannot be shown to describe the version the user
  previewed, which is what the stamp exists for.

Static limits: these are source-shape rules. ``confirmed`` computed by an
expression, a semantic field assembled in another module and passed in, an anchor
key built by a loop over a module-level list, and a stamp recomputed from the
projection inside a helper outside the declared consumer files are all invisible
here. Scope is declared, not discovered, in two places (anchor builders, stamp
consumers), so a rename fails loudly instead of going quiet.
"""

from __future__ import annotations

import ast
import re
from dataclasses import dataclass
from pathlib import Path

import pytest

from tests.architecture_gate_support import (
    Violation,
    assert_no_unexpected,
    backend_root,
    iter_modules,
    load_baseline,
    parse,
)

RULE_FACTS = "PROJECTION-UNCONFIRMED-FACTS"
RULE_ANCHOR = "PROJECTION-LEARNING-UNIT-ANCHOR"
RULE_STAMP = "PROJECTION-STAMP"

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]

#: The key that makes a module a projection: only a read projection declares what
#: it does *not* write. Discovery by shape, so a new projection is governed without
#: being listed anywhere.
PROJECTION_MARKER = "writesFormalFacts"
FACTS_FIX = (
    "keep it a candidate: the projection transports the owner's status and never "
    "upgrades it (#1157/#1160)"
)
#: Status words that turn a derived entry into a settled fact.
CONFIRMED_STATUS_WORDS = frozenset({"confirmed", "validated", "mastered"})

#: The two builders of LearningUnit anchors, and the keys each must keep.
#:
#: ``root`` for this detector is the directory that contains ``app``.
ANCHOR_BUILDERS: dict[str, tuple[str, frozenset[str]]] = {
    "app/services/learning_workspace_projection.py": (
        "_mounts_payload",
        frozenset({"documentId", "learningUnitId", "chunkId", "contentRevisionId"}),
    ),
    "app/services/concept_candidate_projection.py": (
        "_add_learning_units",
        frozenset({"documentId", "learningUnitId", "chunkIds"}),
    ),
}
#: Fields that describe learning structure. An anchor carrying one of these is no
#: longer a chapter anchor.
ANCHOR_SEMANTIC_FIELDS = frozenset(
    {
        "title",
        "summary",
        "status",
        "state",
        "mastery",
        "confidence",
        "keyPoints",
        "difficulties",
        "proposedBy",
        "confirmed",
        "label",
        "description",
        "expression",
    }
)
ANCHOR_FIX = (
    "a LearningUnit is a chapter anchor (documentId/learningUnitId/chunkIds/"
    "contentRevisionId); learning structure belongs to the projection (#1162)"
)


@dataclass(frozen=True)
class StampConsumer:
    """One consumer of the projection's identity, and what it must keep reading."""

    anchor: str
    required: tuple[str, ...]


#: ``root`` for this detector is the repository root: the consumers span both ends.
STAMP_CONSUMERS: dict[str, StampConsumer] = {
    "frontend/src/lib/study-thread/sidebar-workspace-summary.ts": StampConsumer(
        anchor="buildSidebarWorkspaceSummary",
        required=("projection.stamp", "projection.workspace.revision"),
    ),
    "frontend/src/pages/ConceptMapPage.tsx": StampConsumer(
        anchor="displayedProjection",
        required=("projection.stamp", "projection.workspace.revision"),
    ),
    "backend/app/services/agent/workspace_projection_context.py": StampConsumer(
        anchor="def stamp_fields",
        required=(
            "workspaceProjectionStamp",
            "workspaceProjectionRevision",
            "PROJECTION_SOURCE",
        ),
    ),
}
#: A consumer that computes its own digest re-identifies the projection locally.
STAMP_FORBIDDEN = ("createHash", "sha256", "hashlib")
STAMP_FIX = (
    "read the identity from the unified projection (workspace revision + stamp) "
    "instead of dropping it or computing your own (#1160)"
)

_TS_LINE_COMMENT = re.compile(r"//[^\n]*")
_TS_BLOCK_COMMENT = re.compile(r"/\*.*?\*/", re.DOTALL)


def _blank(match: re.Match[str]) -> str:
    """Replace a comment with spaces so line numbers stay stable."""
    return "".join("\n" if char == "\n" else " " for char in match.group(0))


def strip_comments(text: str) -> str:
    return _TS_LINE_COMMENT.sub(_blank, _TS_BLOCK_COMMENT.sub(_blank, text))


def _relative(path: Path, root: Path) -> str:
    return (Path("backend") / path.relative_to(root)).as_posix()


def _enclosing_functions(tree: ast.Module) -> list[tuple[ast.AST, str]]:
    """``(node, enclosing function name)`` for every node, ``<module>`` at top level."""
    found: list[tuple[ast.AST, str]] = []

    def visit(node: ast.AST, function: str) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, ast.FunctionDef | ast.AsyncFunctionDef):
                found.append((child, child.name))
                visit(child, child.name)
            else:
                found.append((child, function))
                visit(child, function)

    visit(tree, "<module>")
    return found


def _dict_entries(node: ast.Dict) -> list[tuple[str, int, ast.expr]]:
    """``(field, line, value)`` for every string-keyed entry, line of the key."""
    entries: list[tuple[str, int, ast.expr]] = []
    for key, value in zip(node.keys, node.values, strict=True):
        if isinstance(key, ast.Constant) and isinstance(key.value, str):
            entries.append((key.value, key.lineno, value))
    return entries


def _is_false(node: ast.expr) -> bool:
    return isinstance(node, ast.Constant) and node.value is False


def _projection_modules(root: Path) -> list[tuple[str, Path]]:
    found: list[tuple[str, Path]] = []
    for _module, path in iter_modules(root):
        tree = parse(path)
        if any(
            isinstance(node, ast.Constant) and node.value == PROJECTION_MARKER
            for node in ast.walk(tree)
        ):
            found.append((_relative(path, root), path))
    return found


def detect_unconfirmed_fact_projection(root: Path) -> list[Violation]:
    """Projection modules that assert a confirmed fact or claim to write facts."""
    violations: list[Violation] = []
    seen: dict[str, int] = {}
    for relative, path in _projection_modules(root):
        tree = parse(path)
        for node, function in _enclosing_functions(tree):
            if isinstance(node, ast.Dict):
                for field, line, value in _dict_entries(node):
                    detail = _facts_detail(relative, line, function, field, value)
                    if detail is None:
                        continue
                    violations.append(
                        Violation(
                            rule=RULE_FACTS,
                            key=_key(f"{relative}:{function}:{field}", seen),
                            path=relative,
                            line=line,
                            detail=detail,
                        )
                    )
            elif isinstance(node, ast.Assign) and _is_confirmed_status_constant(node):
                name = _assign_name(node)
                violations.append(
                    Violation(
                        rule=RULE_FACTS,
                        key=_key(f"{relative}:{function}:{name}", seen),
                        path=relative,
                        line=node.lineno,
                        detail=(
                            f"{relative}:{node.lineno} {function} declares confirmed "
                            f"status {name} in a read-only projection; {FACTS_FIX}"
                        ),
                    )
                )
    return sorted(violations, key=lambda item: (item.path, item.line))


def _key(base: str, seen: dict[str, int]) -> str:
    """Bare for the first site, ``#2``/``#3`` for later ones (gate key convention)."""
    count = seen.get(base, 0) + 1
    seen[base] = count
    return base if count == 1 else f"{base}#{count}"


def _facts_detail(
    relative: str, line: int, function: str, field: str, value: ast.expr
) -> str | None:
    if (
        field == "confirmed"
        and not _is_false(value)
        and isinstance(value, ast.Constant)
    ):
        return (
            f"{relative}:{line} {function}() emits confirmed={value.value!r} for a "
            f"candidate entry; {FACTS_FIX}"
        )
    if (
        field == "status"
        and isinstance(value, ast.Constant)
        and isinstance(value.value, str)
        and value.value in CONFIRMED_STATUS_WORDS
    ):
        return (
            f"{relative}:{line} {function}() emits status={value.value!r}; "
            f"candidates are unconfirmed; {FACTS_FIX}"
        )
    if field == PROJECTION_MARKER and not _is_false(value):
        return (
            f"{relative}:{line} {function}() declares {PROJECTION_MARKER} not False; "
            f"a read projection writes no formal fact (#1160)"
        )
    return None


def _assign_name(node: ast.Assign) -> str:
    for target in node.targets:
        if isinstance(target, ast.Name):
            return target.id
    return "<unknown>"


def _is_confirmed_status_constant(node: ast.Assign) -> bool:
    if "STATUS" not in _assign_name(node):
        return False
    value = node.value
    return (
        isinstance(value, ast.Constant)
        and isinstance(value.value, str)
        and value.value in CONFIRMED_STATUS_WORDS
    )


def _function(
    tree: ast.Module, name: str
) -> ast.FunctionDef | ast.AsyncFunctionDef | None:
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
            and node.name == name
        ):
            return node
    return None


def _constants(node: ast.AST) -> list[tuple[str, int]]:
    return [
        (child.value, child.lineno)
        for child in ast.walk(node)
        if isinstance(child, ast.Constant) and isinstance(child.value, str)
    ]


def detect_learning_unit_anchor_drift(root: Path) -> list[Violation]:
    """Anchor builders that lost an anchor key or gained a semantic field."""
    violations: list[Violation] = []
    seen: dict[str, int] = {}
    for relative, (function, required) in ANCHOR_BUILDERS.items():
        path = root / relative
        module = (Path("backend") / relative).as_posix()
        if not path.is_file():
            violations.append(
                Violation(
                    rule=RULE_ANCHOR,
                    key=_key(f"{module}:{function}", seen),
                    path=module,
                    line=1,
                    detail=(
                        f"{module} is gone, so its LearningUnit anchor builder "
                        f"{function}() cannot be checked; {ANCHOR_FIX}"
                    ),
                )
            )
            continue
        tree = parse(path)
        node = _function(tree, function)
        if node is None:
            violations.append(
                Violation(
                    rule=RULE_ANCHOR,
                    key=_key(f"{module}:{function}", seen),
                    path=module,
                    line=1,
                    detail=(
                        f"{module} no longer defines {function}(), so the anchor "
                        f"shape is ungoverned; {ANCHOR_FIX}"
                    ),
                )
            )
            continue
        constants = _constants(node)
        present = {value for value, _line in constants}
        for missing in sorted(required - present):
            violations.append(
                Violation(
                    rule=RULE_ANCHOR,
                    key=_key(f"{module}:{function}:{missing}", seen),
                    path=module,
                    line=node.lineno,
                    detail=(
                        f"{module}:{node.lineno} {function}() no longer builds the "
                        f"anchor key {missing!r}; {ANCHOR_FIX}"
                    ),
                )
            )
        for value, line in constants:
            if value not in ANCHOR_SEMANTIC_FIELDS:
                continue
            violations.append(
                Violation(
                    rule=RULE_ANCHOR,
                    key=_key(f"{module}:{function}:{value}", seen),
                    path=module,
                    line=line,
                    detail=(
                        f"{module}:{line} {function}() puts the learning field "
                        f"{value!r} on a LearningUnit anchor; {ANCHOR_FIX}"
                    ),
                )
            )
    return sorted(violations, key=lambda item: (item.path, item.line))


def _line_of(source: str, token: str) -> int:
    for line, text in enumerate(source.splitlines(), 1):
        if token in text:
            return line
    return 1


def detect_projection_stamp_divergence(root: Path) -> list[Violation]:
    """Consumers that stopped reading — or started recomputing — the identity."""
    violations: list[Violation] = []
    seen: dict[str, int] = {}
    for relative, consumer in STAMP_CONSUMERS.items():
        path = root / relative
        if not path.is_file():
            violations.append(
                Violation(
                    rule=RULE_STAMP,
                    key=_key(f"{relative}:missing", seen),
                    path=relative,
                    line=1,
                    detail=(
                        f"{relative} is gone, so its projection identity cannot be "
                        f"checked; {STAMP_FIX}"
                    ),
                )
            )
            continue
        source = strip_comments(path.read_text(encoding="utf-8"))
        anchor_line = _line_of(source, consumer.anchor)
        for token in consumer.required:
            if token in source:
                continue
            violations.append(
                Violation(
                    rule=RULE_STAMP,
                    key=_key(f"{relative}:{token}", seen),
                    path=relative,
                    line=anchor_line,
                    detail=(
                        f"{relative}:{anchor_line} {consumer.anchor} no longer reads "
                        f"{token} from the unified projection; {STAMP_FIX}"
                    ),
                )
            )
        for forbidden in STAMP_FORBIDDEN:
            for line, text in enumerate(source.splitlines(), 1):
                if forbidden not in text:
                    continue
                violations.append(
                    Violation(
                        rule=RULE_STAMP,
                        key=_key(f"{relative}:{line}:{forbidden}", seen),
                        path=relative,
                        line=line,
                        detail=(
                            f"{relative}:{line} recomputes the projection identity "
                            f"with {forbidden}; {STAMP_FIX}"
                        ),
                    )
                )
    return sorted(violations, key=lambda item: (item.path, item.line))


# ---------------------------------------------------------------------------
# Gate tests against the real repository
# ---------------------------------------------------------------------------


def test_real_repository_projection_asserts_no_fact() -> None:
    violations = detect_unconfirmed_fact_projection(backend_root())

    assert load_baseline()[RULE_FACTS] == {}
    assert_no_unexpected(RULE_FACTS, violations, load_baseline())
    assert violations == []


def test_real_repository_keeps_learning_units_as_anchors() -> None:
    violations = detect_learning_unit_anchor_drift(backend_root())

    assert load_baseline()[RULE_ANCHOR] == {}
    assert_no_unexpected(RULE_ANCHOR, violations, load_baseline())
    assert violations == []


def test_real_repository_consumers_share_one_identity() -> None:
    violations = detect_projection_stamp_divergence(REPOSITORY_ROOT)

    assert load_baseline()[RULE_STAMP] == {}
    assert_no_unexpected(RULE_STAMP, violations, load_baseline())
    assert violations == []


def test_the_projection_modules_are_discovered_by_shape() -> None:
    """An empty projection set would make the first rule vacuously true."""
    discovered = {relative for relative, _path in _projection_modules(backend_root())}

    assert {
        "backend/app/services/learning_workspace_projection.py",
        "backend/app/services/concept_candidate_projection.py",
        "backend/app/services/concept_overlay_projection.py",
        "backend/app/services/agent/workspace_projection_context.py",
    } <= discovered, sorted(discovered)


def test_the_stamp_consumers_are_the_three_declared_ends() -> None:
    ends = {Path(relative).name for relative in STAMP_CONSUMERS}

    assert ends == {
        "sidebar-workspace-summary.ts",
        "ConceptMapPage.tsx",
        "workspace_projection_context.py",
    }


# ---------------------------------------------------------------------------
# Synthetic trees: negative tests (a gate without one is not a gate)
# ---------------------------------------------------------------------------


def _backend_tree(tmp_path: Path, files: dict[str, str]) -> Path:
    root = tmp_path / "backend"
    for relative, source in files.items():
        target = root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(source, encoding="utf-8", newline="\n")
    return root


def _repo_tree(tmp_path: Path, files: dict[str, str]) -> Path:
    root = tmp_path / "repo"
    for relative, source in files.items():
        target = root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(source, encoding="utf-8", newline="\n")
    return root


_PROJECTION_HEADER = (
    "def build(concept):\n"
    "    return {\n"
    '        "readOnly": True,\n'
    '        "writesFormalFacts": False,\n'
)


def _projection_module(body: str) -> str:
    return _PROJECTION_HEADER + body + "    }\n"


@pytest.mark.parametrize(
    ("body", "field"),
    [
        ('        "concepts": [{"confirmed": True}],\n', "confirmed"),
        ('        "relations": [{"status": "confirmed"}],\n', "status"),
        ('        "relations": [{"status": "validated"}],\n', "status"),
        ('        "writesFormalFacts": True,\n', "writesFormalFacts"),
    ],
)
def test_a_projection_asserting_a_fact_is_named(
    tmp_path: Path, body: str, field: str
) -> None:
    root = _backend_tree(
        tmp_path, {"app/services/projection.py": _projection_module(body)}
    )

    violations = detect_unconfirmed_fact_projection(root)

    assert [violation.key for violation in violations] == [
        f"backend/app/services/projection.py:build:{field}"
    ], violations
    assert violations[0].path == "backend/app/services/projection.py"
    assert violations[0].line == 5
    assert (
        FACTS_FIX in violations[0].detail or "read projection" in violations[0].detail
    )


def test_a_projection_transporting_the_owner_status_is_not_a_violation(
    tmp_path: Path,
) -> None:
    """Copying the owner's own flag cannot manufacture a confirmation."""
    root = _backend_tree(
        tmp_path,
        {
            "app/services/projection.py": _projection_module(
                '        "concepts": [\n'
                '            {"confirmed": value.get("confirmed") is True}\n'
                "        ],\n"
                '        "statusBasis": {"basis": None},\n'
            )
        },
    )

    assert detect_unconfirmed_fact_projection(root) == []


def test_a_confirmed_status_constant_in_a_projection_is_named(tmp_path: Path) -> None:
    root = _backend_tree(
        tmp_path,
        {
            "app/services/projection.py": 'STATUS_CONFIRMED = "confirmed"\n'
            + _projection_module('        "concepts": [],\n')
        },
    )

    violations = detect_unconfirmed_fact_projection(root)

    assert [violation.key for violation in violations] == [
        "backend/app/services/projection.py:<module>:STATUS_CONFIRMED"
    ], violations
    assert violations[0].line == 1
    assert "<module>" in violations[0].detail


def test_the_facts_rule_only_governs_projection_modules(tmp_path: Path) -> None:
    """The action ledger owns its own confirmed status; it is not a projection."""
    root = _backend_tree(
        tmp_path,
        {
            "app/services/agent/action_ledger.py": (
                'CONFIRMED_STATUS = "confirmed"\n'
                "\n"
                "def record():\n"
                '    return {"confirmed": True}\n'
            )
        },
    )

    assert detect_unconfirmed_fact_projection(root) == []


def test_an_anchor_learning_a_semantic_field_is_named(tmp_path: Path) -> None:
    root = _backend_tree(
        tmp_path,
        {
            "app/services/learning_workspace_projection.py": (
                "def _mounts_payload(value):\n"
                "    mount = {}\n"
                "    for key in (\n"
                '        "documentId",\n'
                '        "learningUnitId",\n'
                '        "chunkId",\n'
                '        "contentRevisionId",\n'
                '        "title",\n'
                "    ):\n"
                "        mount[key] = value.get(key)\n"
                "    return mount\n"
            ),
            "app/services/concept_candidate_projection.py": (
                "def _add_learning_units(units):\n"
                "    locator = {\n"
                '        "documentId": None,\n'
                '        "learningUnitId": None,\n'
                '        "chunkIds": [],\n'
                "    }\n"
                "    return locator\n"
            ),
        },
    )

    violations = detect_learning_unit_anchor_drift(root)

    assert [violation.key for violation in violations] == [
        "backend/app/services/learning_workspace_projection.py:_mounts_payload:title"
    ], violations
    assert violations[0].line == 8
    assert ANCHOR_FIX in violations[0].detail


def test_an_anchor_that_lost_a_key_is_named(tmp_path: Path) -> None:
    root = _backend_tree(
        tmp_path,
        {
            "app/services/learning_workspace_projection.py": (
                "def _mounts_payload(value):\n"
                '    return {"documentId": None, "learningUnitId": None}\n'
            ),
            "app/services/concept_candidate_projection.py": (
                "def _add_learning_units(units):\n"
                '    return {"documentId": None, "learningUnitId": None}\n'
            ),
        },
    )

    keys = [violation.key for violation in detect_learning_unit_anchor_drift(root)]

    assert keys == [
        "backend/app/services/concept_candidate_projection.py:_add_learning_units:chunkIds",
        "backend/app/services/learning_workspace_projection.py:_mounts_payload:chunkId",
        "backend/app/services/learning_workspace_projection.py:_mounts_payload:"
        "contentRevisionId",
    ], keys


def test_a_renamed_anchor_builder_fails_instead_of_going_quiet(tmp_path: Path) -> None:
    root = _backend_tree(
        tmp_path,
        {
            "app/services/learning_workspace_projection.py": (
                "def _mounts(value):\n    return {}\n"
            ),
            "app/services/concept_candidate_projection.py": (
                "def _add_units(units):\n    return {}\n"
            ),
        },
    )

    rendered = [
        violation.render() for violation in detect_learning_unit_anchor_drift(root)
    ]

    assert len(rendered) == 2, rendered
    assert all("no longer defines" in line for line in rendered), rendered


def _stamp_repo(tmp_path: Path, files: dict[str, str]) -> Path:
    defaults = {
        "frontend/src/lib/study-thread/sidebar-workspace-summary.ts": (
            "export function buildSidebarWorkspaceSummary(projection) {\n"
            "  return { stamp: projection.stamp,\n"
            "    revision: projection.workspace.revision }\n"
            "}\n"
        ),
        "frontend/src/pages/ConceptMapPage.tsx": (
            "export function ConceptMapPage() {\n"
            "  const displayedProjection = {\n"
            "    stamp: projection.stamp,\n"
            "    revision: projection.workspace.revision,\n"
            "  }\n"
            "  return displayedProjection\n"
            "}\n"
        ),
        "backend/app/services/agent/workspace_projection_context.py": (
            "def stamp_fields(projection):\n"
            "    return {\n"
            '        "workspaceProjectionStamp": projection.get("stamp"),\n'
            '        "workspaceProjectionRevision": projection.get("revision"),\n'
            '        "source": PROJECTION_SOURCE,\n'
            "    }\n"
        ),
    }
    return _repo_tree(tmp_path, {**defaults, **files})


def test_a_consumer_that_dropped_the_stamp_is_named(tmp_path: Path) -> None:
    root = _stamp_repo(
        tmp_path,
        {
            "frontend/src/lib/study-thread/sidebar-workspace-summary.ts": (
                "export function buildSidebarWorkspaceSummary(projection) {\n"
                "  return { name: projection.workspace.title }\n"
                "}\n"
            )
        },
    )

    violations = detect_projection_stamp_divergence(root)

    assert [violation.key for violation in violations] == [
        "frontend/src/lib/study-thread/sidebar-workspace-summary.ts:projection.stamp",
        "frontend/src/lib/study-thread/sidebar-workspace-summary.ts:"
        "projection.workspace.revision",
    ], violations
    assert all(violation.line == 1 for violation in violations)
    assert all(
        "buildSidebarWorkspaceSummary" in violation.detail for violation in violations
    )
    assert all(STAMP_FIX in violation.detail for violation in violations)


def test_a_consumer_computing_its_own_stamp_is_named(tmp_path: Path) -> None:
    root = _stamp_repo(
        tmp_path,
        {
            "backend/app/services/agent/workspace_projection_context.py": (
                "import hashlib\n"
                "\n"
                "def stamp_fields(projection):\n"
                "    return {\n"
                '        "workspaceProjectionStamp": projection.get("stamp"),\n'
                '        "workspaceProjectionRevision": projection.get("revision"),\n'
                '        "source": PROJECTION_SOURCE,\n'
                "    }\n"
            )
        },
    )

    violations = detect_projection_stamp_divergence(root)

    assert [violation.key for violation in violations] == [
        "backend/app/services/agent/workspace_projection_context.py:1:hashlib"
    ], violations
    assert violations[0].line == 1


def test_the_three_consistent_consumers_are_not_violations(tmp_path: Path) -> None:
    assert detect_projection_stamp_divergence(_stamp_repo(tmp_path, {})) == []


def test_a_comment_mentioning_the_stamp_does_not_satisfy_the_rule(
    tmp_path: Path,
) -> None:
    """Comments are stripped: prose about the identity does not count as reading it."""
    root = _stamp_repo(
        tmp_path,
        {
            "frontend/src/pages/ConceptMapPage.tsx": (
                "// projection.stamp and projection.workspace.revision are read "
                "elsewhere\n"
                "export function ConceptMapPage() {\n"
                "  const displayedProjection = {\n"
                "    conceptId: projection.concepts[0].id,\n"
                "  }\n"
                "  return displayedProjection\n"
                "}\n"
            )
        },
    )

    keys = [violation.key for violation in detect_projection_stamp_divergence(root)]

    assert keys == [
        "frontend/src/pages/ConceptMapPage.tsx:projection.stamp",
        "frontend/src/pages/ConceptMapPage.tsx:projection.workspace.revision",
    ], keys


@pytest.mark.parametrize("rule", [RULE_FACTS, RULE_ANCHOR, RULE_STAMP])
def test_every_violation_names_a_file_a_line_and_a_fix(
    tmp_path: Path, rule: str
) -> None:
    """Criterion: a failure must say where the semantics broke and how to fix it."""
    if rule == RULE_FACTS:
        root = _backend_tree(
            tmp_path,
            {
                "app/services/projection.py": _projection_module(
                    '        "relations": [{"status": "confirmed"}],\n'
                )
            },
        )
        violations = detect_unconfirmed_fact_projection(root)
    elif rule == RULE_ANCHOR:
        root = _backend_tree(
            tmp_path,
            {
                "app/services/learning_workspace_projection.py": (
                    "def _mounts_payload(value):\n"
                    '    return {"documentId": None, "learningUnitId": None,'
                    ' "chunkId": None, "contentRevisionId": None,'
                    ' "mastery": None}\n'
                ),
                "app/services/concept_candidate_projection.py": (
                    "def _add_learning_units(units):\n"
                    '    return {"documentId": None, "learningUnitId": None,'
                    ' "chunkIds": []}\n'
                ),
            },
        )
        violations = detect_learning_unit_anchor_drift(root)
    else:
        root = _stamp_repo(
            tmp_path,
            {
                "frontend/src/pages/ConceptMapPage.tsx": (
                    "export function ConceptMapPage() {\n"
                    "  const displayedProjection = { stamp: projection.stamp }\n"
                    "  return displayedProjection\n"
                    "}\n"
                )
            },
        )
        violations = detect_projection_stamp_divergence(root)

    assert violations, "the fixture must produce a violation"
    violation = violations[0]
    assert violation.rule == rule
    assert violation.path
    assert violation.line >= 1
    assert violation.key.startswith(violation.path)
    assert violation.detail.startswith(f"{violation.path}:")
    assert any(
        fix in violation.detail
        for fix in (FACTS_FIX, ANCHOR_FIX, STAMP_FIX, "read projection")
    )
