"""Architecture Gate: the projection keeps its semantics, on every end that shows it.

The unified Learning Workspace projection (#1160) is only trustworthy if three
things about it stay true as the code around it changes. This module owns those
three rules; the boundary module
(``test_architecture_gate_projection_boundary.py``) owns the "who may read what".

* ``PROJECTION-UNCONFIRMED-FACTS`` — a read-only projection never asserts a fact.
  Concepts and relations come from the candidate owner as *unconfirmed*
  candidates; the overlay states are derived, not judged. A projection module
  that emits a truthy ``confirmed``, a ``status`` of ``confirmed`` / ``validated``
  / ``mastered``, or ``writesFormalFacts: True`` has turned a candidate into
  something the learner reads as settled knowledge — the exact regression
  #1157/#1160 exist to prevent. ``confirmed=None`` / ``0`` / ``""`` is not a fact
  and is not reported. Passing the owner's own flag through
  (``value.get("confirmed") is True``) is allowed: a consumer cannot manufacture
  confirmation by copying it.
* ``PROJECTION-LEARNING-UNIT-ANCHOR`` — a LearningUnit stays a *chapter anchor*:
  the locator keys it is built from, bound to that unit's own revision. It is a
  locator, not a learning node, so a builder must not gain a semantic field
  (title, summary, status, mastery, keyPoints, difficulties, confirmation...).
  The check reads the keys the function actually **constructs** — dict literals
  and the constant tuple a ``for key in (...)`` loop indexes into a dict — so a
  docstring that happens to name a key neither satisfies nor fails the rule.
  The day an anchor carries a title it is a Concept by another name, and the
  sidebar/Map/Agent start describing a structure nobody projected.
* ``PROJECTION-STAMP`` — the three consumers (sidebar summary, Concept Map,
  Agent context) read identity from the same place: the projection's workspace
  revision and its stamp. The check is scoped to the anchor itself, not the file:
  the TypeScript consumers must read ``stamp`` and ``revision`` **inside** the
  declared function (destructuring and renaming count), and the Python bridge's
  ``stamp_fields`` must return both ``workspaceProjectionStamp`` and
  ``workspaceProjectionRevision`` in every dict it returns. A consumer that stops
  reading the stamp — or starts deriving its own digest — cannot be shown to
  describe the version the user previewed, which is what the stamp exists for.

Static limits: these are source-shape rules, and the doc records the same list.

* ``confirmed`` produced by an expression, ``setattr``/``**kwargs`` dictionaries,
  and a value computed from another column are invisible; only literal dict
  entries, ``dict(...)`` keywords and module-level ``NAME = "confirmed"`` /
  ``NAME: str = "confirmed"`` are seen.
* An anchor key built from a module-level list (rather than a literal tuple in
  the same function) is not constructed as far as the gate can tell.
* A stamp recomputed inside a helper that the consumer calls is invisible, and
  the TypeScript brace scan does not model template-literal interpolation.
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


@dataclass(frozen=True)
class AnchorBuilder:
    """One builder of LearningUnit anchors and the shape it must keep."""

    function: str
    required: frozenset[str]
    #: Whether the builder must bind the revision from the unit's own payload.
    binds_unit_revision: bool


#: The two builders of LearningUnit anchors. ``root`` for this detector is the
#: directory that contains ``app``.
#:
#: ``_mounts_payload`` mirrors the workspace mount: four locator keys fed from one
#: constant tuple. ``_add_learning_units`` builds the candidate projection's
#: locator (three keys) plus the source entry it is wrapped in, and must bind
#: ``revision`` from the unit itself — a hard-coded revision would claim a chapter
#: from one document revision while showing another.
ANCHOR_BUILDERS: dict[str, AnchorBuilder] = {
    "app/services/learning_workspace_projection.py": AnchorBuilder(
        function="_mounts_payload",
        required=frozenset(
            {"documentId", "learningUnitId", "chunkId", "contentRevisionId"}
        ),
        binds_unit_revision=False,
    ),
    "app/services/concept_candidate_projection.py": AnchorBuilder(
        function="_add_learning_units",
        required=frozenset({"documentId", "learningUnitId", "chunkIds"}),
        binds_unit_revision=True,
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
    "a LearningUnit is a chapter anchor: its locator keys "
    "(documentId/learningUnitId/chunkIds, or the workspace mount's "
    "documentId/learningUnitId/chunkId/contentRevisionId) bound to that unit's own "
    "revision; learning structure belongs to the unified projection (#1162)"
)
REVISION_SOURCE_FIX = (
    'bind revision from the unit itself (unit.get("revision")) instead of a '
    "constant, so an anchor cannot point at a different document revision; "
    + ANCHOR_FIX
)


@dataclass(frozen=True)
class StampConsumer:
    """One consumer of the projection's identity, and the anchor that must read it."""

    path: str
    kind: str
    anchor: str
    required_keys: tuple[str, ...] = ()


#: ``root`` for this detector is the repository root: the consumers span both ends.
STAMP_CONSUMERS: tuple[StampConsumer, ...] = (
    StampConsumer(
        path="frontend/src/lib/study-thread/sidebar-workspace-summary.ts",
        kind="typescript",
        anchor="export function buildSidebarWorkspaceSummary",
    ),
    StampConsumer(
        path="frontend/src/pages/ConceptMapPage.tsx",
        kind="typescript",
        anchor="export function ConceptMapPage",
    ),
    StampConsumer(
        path="backend/app/services/agent/workspace_projection_context.py",
        kind="python",
        anchor="stamp_fields",
        required_keys=("workspaceProjectionStamp", "workspaceProjectionRevision"),
    ),
)
#: A consumer that computes its own digest re-identifies the projection locally.
STAMP_FORBIDDEN = ("createHash", "sha256", "hashlib")
STAMP_FIX = (
    "read the identity from the unified projection (workspace revision + stamp) "
    "inside the consumer that publishes it, instead of dropping it or computing "
    "your own (#1160)"
)
#: TypeScript forms that read the projection identity: a property access, or a
#: destructuring binding (``const { stamp, workspace } = projection``).
STAMP_MARKERS = ("stamp",)
REVISION_MARKERS = ("revision",)


def _relative(path: Path, root: Path) -> str:
    return (Path("backend") / path.relative_to(root)).as_posix()


def _key(base: str, seen: dict[str, int]) -> str:
    """Bare for the first site, ``#2``/``#3`` for later ones (gate key convention)."""
    count = seen.get(base, 0) + 1
    seen[base] = count
    return base if count == 1 else f"{base}#{count}"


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


def _dict_literal_keys(node: ast.Dict) -> list[tuple[str, int, ast.expr]]:
    """``(field, line, value)`` for every string-keyed entry, line of the key."""
    entries: list[tuple[str, int, ast.expr]] = []
    for key, value in zip(node.keys, node.values, strict=True):
        if isinstance(key, ast.Constant) and isinstance(key.value, str):
            entries.append((key.value, key.lineno, value))
    return entries


def _is_false(node: ast.expr) -> bool:
    return isinstance(node, ast.Constant) and node.value is False


def _is_truthy_constant(node: ast.expr) -> bool:
    """A literal that asserts something: ``True``, ``1``, ``"yes"``."""
    return isinstance(node, ast.Constant) and bool(node.value)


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


def _facts_entry(function: str, field_name: str, value: ast.expr) -> str | None:
    if field_name == "confirmed" and _is_truthy_constant(value):
        return (
            f"{function}() emits confirmed={value.value!r} for a candidate entry; "
            f"{FACTS_FIX}"
        )
    if (
        field_name == "status"
        and isinstance(value, ast.Constant)
        and isinstance(value.value, str)
        and value.value in CONFIRMED_STATUS_WORDS
    ):
        return (
            f"{function}() emits status={value.value!r}; candidates are unconfirmed; "
            f"{FACTS_FIX}"
        )
    if field_name == PROJECTION_MARKER and not _is_false(value):
        return (
            f"{function}() declares {PROJECTION_MARKER} not False; a read projection "
            f"writes no formal fact (#1160)"
        )
    return None


def _dict_call_keywords(node: ast.Call) -> list[tuple[str, int, ast.expr]]:
    """``(field, line, value)`` for ``dict(...)`` keyword entries."""
    if not isinstance(node.func, ast.Name) or node.func.id != "dict":
        return []
    return [
        (keyword.arg, keyword.value.lineno, keyword.value)
        for keyword in node.keywords
        if keyword.arg is not None
    ]


def detect_unconfirmed_fact_projection(root: Path) -> list[Violation]:
    """Projection modules that assert a confirmed fact or claim to write facts."""
    violations: list[Violation] = []
    seen: dict[str, int] = {}
    for relative, path in _projection_modules(root):
        tree = parse(path)
        for node, function in _enclosing_functions(tree):
            entries: list[tuple[str, int, ast.expr]] = []
            if isinstance(node, ast.Dict):
                entries = _dict_literal_keys(node)
            elif isinstance(node, ast.Call):
                entries = _dict_call_keywords(node)
            for field_name, line, value in entries:
                detail = _facts_entry(function, field_name, value)
                if detail is None:
                    continue
                violations.append(
                    Violation(
                        rule=RULE_FACTS,
                        key=_key(f"{relative}:{function}:{field_name}", seen),
                        path=relative,
                        line=line,
                        detail=detail,
                    )
                )
            if isinstance(
                node, ast.Assign | ast.AnnAssign
            ) and _confirmed_status_constant(node):
                name = _assign_name(node)
                violations.append(
                    Violation(
                        rule=RULE_FACTS,
                        key=_key(f"{relative}:{function}:{name}", seen),
                        path=relative,
                        line=node.lineno,
                        detail=(
                            f"{function} declares confirmed status {name} in a "
                            f"read-only projection; {FACTS_FIX}"
                        ),
                    )
                )
    return sorted(violations, key=lambda item: (item.path, item.line))


def _assign_name(node: ast.Assign | ast.AnnAssign) -> str:
    targets = node.targets if isinstance(node, ast.Assign) else [node.target]
    for target in targets:
        if isinstance(target, ast.Name):
            return target.id
    return "<unknown>"


def _assign_value(node: ast.Assign | ast.AnnAssign) -> ast.expr | None:
    return node.value


def _confirmed_status_constant(node: ast.Assign | ast.AnnAssign) -> bool:
    if "STATUS" not in _assign_name(node):
        return False
    value = _assign_value(node)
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


def _constant_tuple_iterator(node: ast.For) -> str | None:
    """The loop target name when the loop iterates a literal tuple of strings."""
    if not isinstance(node.iter, ast.Tuple | ast.List):
        return None
    if not all(isinstance(item, ast.Constant) for item in node.iter.elts):
        return None
    if not isinstance(node.target, ast.Name):
        return None
    return node.target.id


def _indexes_a_dict(node: ast.stmt, name: str) -> bool:
    """Whether ``node`` assigns through ``<something>[name]``."""
    for child in ast.walk(node):
        if not isinstance(child, ast.Assign | ast.AnnAssign):
            continue
        targets = child.targets if isinstance(child, ast.Assign) else [child.target]
        for target in targets:
            if (
                isinstance(target, ast.Subscript)
                and isinstance(target.slice, ast.Name)
                and target.slice.id == name
            ):
                return True
    return False


def _constructed_keys(node: ast.AST) -> dict[str, int]:
    """The string keys this function actually builds, with the line of each.

    Two shapes are covered because the two anchor builders use them: a dict literal
    (``{"documentId": ..., ...}``) and ``for key in ("documentId", ...):
    mount[key] = ...``. A docstring or an unrelated constant that merely mentions a
    key name is not a constructed key.
    """
    keys: dict[str, int] = {}
    for child in ast.walk(node):
        if isinstance(child, ast.Dict):
            for key, line, _value in _dict_literal_keys(child):
                keys.setdefault(key, line)
        elif isinstance(child, ast.For):
            name = _constant_tuple_iterator(child)
            if name is None or not _indexes_a_dict(child, name):
                continue
            for item in child.iter.elts:
                if isinstance(item, ast.Constant) and isinstance(item.value, str):
                    keys.setdefault(item.value, item.lineno)
    return keys


def _binds_unit_revision(node: ast.AST) -> bool:
    """Whether the function reads ``revision`` off its input rather than a constant."""
    for child in ast.walk(node):
        if (
            isinstance(child, ast.Call)
            and isinstance(child.func, ast.Attribute)
            and child.func.attr == "get"
            and child.args
            and isinstance(child.args[0], ast.Constant)
            and child.args[0].value == "revision"
        ):
            return True
        if (
            isinstance(child, ast.Subscript)
            and isinstance(child.slice, ast.Constant)
            and child.slice.value == "revision"
        ):
            return True
    return False


def detect_learning_unit_anchor_drift(root: Path) -> list[Violation]:
    """Anchor builders that lost an anchor key or gained a semantic field."""
    violations: list[Violation] = []
    seen: dict[str, int] = {}
    for relative, builder in ANCHOR_BUILDERS.items():
        path = root / relative
        module = (Path("backend") / relative).as_posix()
        if not path.is_file():
            violations.append(
                Violation(
                    rule=RULE_ANCHOR,
                    key=_key(f"{module}:{builder.function}", seen),
                    path=module,
                    line=1,
                    detail=(
                        f"{module} is gone, so its LearningUnit anchor builder "
                        f"{builder.function}() cannot be checked; {ANCHOR_FIX}"
                    ),
                )
            )
            continue
        tree = parse(path)
        node = _function(tree, builder.function)
        if node is None:
            violations.append(
                Violation(
                    rule=RULE_ANCHOR,
                    key=_key(f"{module}:{builder.function}", seen),
                    path=module,
                    line=1,
                    detail=(
                        f"{module} no longer defines {builder.function}(), so the "
                        f"anchor shape is ungoverned; {ANCHOR_FIX}"
                    ),
                )
            )
            continue
        constructed = _constructed_keys(node)
        for missing in sorted(builder.required - set(constructed)):
            violations.append(
                Violation(
                    rule=RULE_ANCHOR,
                    key=_key(f"{module}:{builder.function}:{missing}", seen),
                    path=module,
                    line=node.lineno,
                    detail=(
                        f"{builder.function}() no longer builds the anchor key "
                        f"{missing!r}; {ANCHOR_FIX}"
                    ),
                )
            )
        for semantic in sorted(ANCHOR_SEMANTIC_FIELDS & set(constructed)):
            violations.append(
                Violation(
                    rule=RULE_ANCHOR,
                    key=_key(f"{module}:{builder.function}:{semantic}", seen),
                    path=module,
                    line=constructed[semantic],
                    detail=(
                        f"{builder.function}() puts the learning field {semantic!r} "
                        f"on a LearningUnit anchor; {ANCHOR_FIX}"
                    ),
                )
            )
        if builder.binds_unit_revision and not _binds_unit_revision(node):
            violations.append(
                Violation(
                    rule=RULE_ANCHOR,
                    key=_key(f"{module}:{builder.function}:revision", seen),
                    path=module,
                    line=node.lineno,
                    detail=f"{builder.function}() no longer binds the unit's revision; "
                    f"{REVISION_SOURCE_FIX}",
                )
            )
    return sorted(violations, key=lambda item: (item.path, item.line))


def _strip_typescript_comments(text: str) -> str:
    """Remove comments, keep string literals and line numbers."""
    kept: list[str] = []
    index = 0
    length = len(text)
    while index < length:
        char = text[index]
        following = text[index + 1] if index + 1 < length else ""
        if char in "'\"`":
            quote = char
            kept.append(char)
            index += 1
            while index < length:
                current = text[index]
                kept.append(current)
                if current == "\\" and index + 1 < length:
                    kept.append(text[index + 1])
                    index += 2
                    continue
                index += 1
                if current == quote:
                    break
            continue
        if char == "/" and following == "/":
            while index < length and text[index] != "\n":
                kept.append(" ")
                index += 1
            continue
        if char == "/" and following == "*":
            kept.append("  ")
            index += 2
            while index < length and not (
                text[index] == "*" and index + 1 < length and text[index + 1] == "/"
            ):
                kept.append("\n" if text[index] == "\n" else " ")
                index += 1
            kept.append("  ")
            index += 2
            continue
        kept.append(char)
        index += 1
    return "".join(kept)


def _body_opening(source: str, offset: int) -> int:
    """The body brace: the first ``{`` at paren depth 0 after the anchor.

    ``export function ConceptMapPage({ projection })`` opens a destructuring pattern
    inside the parameter list; the body starts at the next brace outside parentheses.
    """
    depth = 0
    for position in range(offset, len(source)):
        character = source[position]
        if character == "(":
            depth += 1
        elif character == ")":
            depth -= 1
        elif character == "{" and depth == 0:
            return position
    return -1


def _function_body(source: str, anchor: str) -> tuple[int, str] | None:
    """``(anchor line, body)`` for the function the anchor declaration starts.

    The body ends at the brace that closes the declaration's opening brace. The scan
    counts braces only; a template literal with ``${...}`` can close it early, which
    is one of this rule's declared limits.
    """
    offset = source.find(anchor)
    if offset < 0:
        return None
    line = source.count("\n", 0, offset) + 1
    opening = _body_opening(source, offset)
    if opening < 0:
        return None
    depth = 0
    for position in range(opening, len(source)):
        character = source[position]
        if character == "{":
            depth += 1
        elif character == "}":
            depth -= 1
            if depth == 0:
                return line, source[opening : position + 1]
    return None


def _reads_token(body: str, name: str) -> bool:
    """A property read (``.name``) or a binding of ``name`` (destructuring)."""
    token = re.escape(name)
    if re.search(rf"\.{token}\b", body):
        return True
    return re.search(rf"(?:\{{|,|\()\s*{token}\s*(?:[,}}:=\s])", body) is not None


def _returned_dicts(node: ast.AST) -> list[tuple[int, set[str]]]:
    found: list[tuple[int, set[str]]] = []
    for child in ast.walk(node):
        if isinstance(child, ast.Return) and isinstance(child.value, ast.Dict):
            keys = {
                key.value
                for key in child.value.keys
                if isinstance(key, ast.Constant) and isinstance(key.value, str)
            }
            found.append((child.lineno, keys))
    return found


def detect_projection_stamp_divergence(root: Path) -> list[Violation]:
    """Consumers whose own anchor stopped reading — or recomputed — the identity."""
    violations: list[Violation] = []
    seen: dict[str, int] = {}
    for consumer in STAMP_CONSUMERS:
        path = root / consumer.path
        if not path.is_file():
            violations.append(
                Violation(
                    rule=RULE_STAMP,
                    key=_key(f"{consumer.path}:missing", seen),
                    path=consumer.path,
                    line=1,
                    detail=(
                        f"the consumer is gone, so its projection identity cannot be "
                        f"checked; {STAMP_FIX}"
                    ),
                )
            )
            continue
        source = path.read_text(encoding="utf-8")
        if consumer.kind == "typescript":
            violations.extend(_typescript_stamp_violations(consumer, source, seen))
        else:
            violations.extend(_python_stamp_violations(consumer, source, seen))
        stripped = _strip_typescript_comments(source)
        for forbidden in STAMP_FORBIDDEN:
            for line, text in enumerate(stripped.splitlines(), 1):
                if forbidden not in text:
                    continue
                violations.append(
                    Violation(
                        rule=RULE_STAMP,
                        key=_key(f"{consumer.path}:{forbidden}", seen),
                        path=consumer.path,
                        line=line,
                        detail=(
                            f"recomputes the projection identity with {forbidden}; "
                            f"{STAMP_FIX}"
                        ),
                    )
                )
    return sorted(violations, key=lambda item: (item.path, item.line))


def _typescript_stamp_violations(
    consumer: StampConsumer, source: str, seen: dict[str, int]
) -> list[Violation]:
    stripped = _strip_typescript_comments(source)
    span = _function_body(stripped, consumer.anchor)
    if span is None:
        return [
            Violation(
                rule=RULE_STAMP,
                key=_key(f"{consumer.path}:{consumer.anchor}", seen),
                path=consumer.path,
                line=1,
                detail=(
                    f"the anchor {consumer.anchor!r} is gone, so nothing reads the "
                    f"projection identity; {STAMP_FIX}"
                ),
            )
        ]
    line, body = span
    violations: list[Violation] = []
    for name, markers in (
        ("stamp", STAMP_MARKERS),
        ("revision", REVISION_MARKERS),
    ):
        if any(_reads_token(body, marker) for marker in markers):
            continue
        violations.append(
            Violation(
                rule=RULE_STAMP,
                key=_key(f"{consumer.path}:{consumer.anchor}:{name}", seen),
                path=consumer.path,
                line=line,
                detail=(
                    f"{consumer.anchor} no longer reads {name} from the unified "
                    f"projection; {STAMP_FIX}"
                ),
            )
        )
    return violations


def _python_stamp_violations(
    consumer: StampConsumer, source: str, seen: dict[str, int]
) -> list[Violation]:
    tree = ast.parse(source, filename=consumer.path)
    node = _function(tree, consumer.anchor)
    if node is None:
        return [
            Violation(
                rule=RULE_STAMP,
                key=_key(f"{consumer.path}:{consumer.anchor}", seen),
                path=consumer.path,
                line=1,
                detail=(
                    f"the anchor {consumer.anchor}() is gone, so nothing publishes "
                    f"the projection identity; {STAMP_FIX}"
                ),
            )
        ]
    returned = _returned_dicts(node)
    violations: list[Violation] = []
    for required in consumer.required_keys:
        missing_at = next(
            (line for line, keys in returned if required not in keys),
            node.lineno if returned else node.lineno,
        )
        if all(required in keys for _line, keys in returned) and returned:
            continue
        violations.append(
            Violation(
                rule=RULE_STAMP,
                key=_key(f"{consumer.path}:{consumer.anchor}:{required}", seen),
                path=consumer.path,
                line=missing_at,
                detail=(
                    f"{consumer.anchor}() no longer returns {required} in every "
                    f"dict it publishes; {STAMP_FIX}"
                ),
            )
        )
    return violations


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
    assert {Path(consumer.path).name for consumer in STAMP_CONSUMERS} == {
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
        ('        "concepts": [dict(confirmed=True)],\n', "confirmed"),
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


@pytest.mark.parametrize(
    "body",
    [
        '        "concepts": [{"confirmed": value.get("confirmed") is True}],\n',
        '        "concepts": [{"confirmed": None}],\n',
        '        "concepts": [{"confirmed": 0}],\n',
        '        "concepts": [{"confirmed": ""}],\n',
        '        "statusBasis": {"basis": None},\n',
    ],
)
def test_a_projection_that_asserts_nothing_is_not_a_violation(
    tmp_path: Path, body: str
) -> None:
    """Copying the owner's own flag, or a falsy literal, cannot make a fact."""
    root = _backend_tree(
        tmp_path, {"app/services/projection.py": _projection_module(body)}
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


def test_an_annotated_confirmed_status_constant_is_named(tmp_path: Path) -> None:
    root = _backend_tree(
        tmp_path,
        {
            "app/services/projection.py": 'STATUS_CONFIRMED: str = "confirmed"\n'
            + _projection_module('        "concepts": [],\n')
        },
    )

    violations = detect_unconfirmed_fact_projection(root)

    assert [violation.key for violation in violations] == [
        "backend/app/services/projection.py:<module>:STATUS_CONFIRMED"
    ], violations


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


_MOUNTS_BUILDER = (
    "def _mounts_payload(value):\n"
    "    mount = {}\n"
    "    for key in (\n"
    '        "documentId",\n'
    '        "learningUnitId",\n'
    '        "chunkId",\n'
    '        "contentRevisionId",\n'
    "    ):\n"
    "        mount[key] = value.get(key)\n"
    "    return mount\n"
)
_UNIT_BUILDER = (
    "def _add_learning_units(units):\n"
    "    for unit in units:\n"
    '        revision = _require_revision(unit.get("revision"))\n'
    "        locator = {\n"
    '            "documentId": None,\n'
    '            "learningUnitId": None,\n'
    '            "chunkIds": [],\n'
    "        }\n"
    "        yield {\n"
    '            "sourceType": "learning_unit",\n'
    '            "revision": revision,\n'
    '            "locator": locator,\n'
    "        }\n"
)
_MOUNTS_WITH_MASTERY = _MOUNTS_BUILDER.replace(
    '        "contentRevisionId",\n',
    '        "contentRevisionId",\n        "mastery",\n',
)
_ANCHOR_FILES = {
    "app/services/learning_workspace_projection.py": _MOUNTS_BUILDER,
    "app/services/concept_candidate_projection.py": _UNIT_BUILDER,
}


def test_the_anchor_builders_as_written_are_not_violations(tmp_path: Path) -> None:
    assert (
        detect_learning_unit_anchor_drift(_backend_tree(tmp_path, _ANCHOR_FILES)) == []
    )


def test_an_anchor_learning_a_semantic_field_is_named(tmp_path: Path) -> None:
    root = _backend_tree(
        tmp_path,
        {
            "app/services/learning_workspace_projection.py": _MOUNTS_BUILDER.replace(
                '        "contentRevisionId",\n',
                '        "contentRevisionId",\n        "title",\n',
            ),
            "app/services/concept_candidate_projection.py": _UNIT_BUILDER,
        },
    )

    violations = detect_learning_unit_anchor_drift(root)

    assert [violation.key for violation in violations] == [
        "backend/app/services/learning_workspace_projection.py:_mounts_payload:title"
    ], violations
    assert "title" in violations[0].detail
    assert ANCHOR_FIX in violations[0].detail


def test_a_docstring_naming_a_semantic_field_is_not_the_field(tmp_path: Path) -> None:
    """Only constructed keys count: prose about a title must not fail the rule."""
    root = _backend_tree(
        tmp_path,
        {
            "app/services/learning_workspace_projection.py": (
                '"""Mirrors the mount; never add "title" to an anchor."""\n'
                + _MOUNTS_BUILDER
            ),
            "app/services/concept_candidate_projection.py": _UNIT_BUILDER,
        },
    )

    assert detect_learning_unit_anchor_drift(root) == []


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
                '    revision = _require_revision(units.get("revision"))\n'
                '    return {"documentId": None, "learningUnitId": None}\n'
            ),
        },
    )

    keys = [violation.key for violation in detect_learning_unit_anchor_drift(root)]

    assert keys == [
        "backend/app/services/concept_candidate_projection.py:_add_learning_units:"
        "chunkIds",
        "backend/app/services/learning_workspace_projection.py:_mounts_payload:chunkId",
        "backend/app/services/learning_workspace_projection.py:_mounts_payload:"
        "contentRevisionId",
    ], keys


def test_an_anchor_that_hard_codes_the_revision_is_named(tmp_path: Path) -> None:
    """A constant revision points the chapter at a document version it never had."""
    root = _backend_tree(
        tmp_path,
        {
            "app/services/learning_workspace_projection.py": _MOUNTS_BUILDER,
            "app/services/concept_candidate_projection.py": _UNIT_BUILDER.replace(
                '        revision = _require_revision(unit.get("revision"))\n',
                "        revision = 1\n",
            ),
        },
    )

    violations = detect_learning_unit_anchor_drift(root)

    assert [violation.key for violation in violations] == [
        "backend/app/services/concept_candidate_projection.py:"
        "_add_learning_units:revision"
    ], violations
    assert REVISION_SOURCE_FIX in violations[0].detail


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


_SIDEBAR_STAMP = (
    "export function buildSidebarWorkspaceSummary(projection) {\n"
    "  return { stamp: projection.stamp,\n"
    "    revision: projection.workspace.revision }\n"
    "}\n"
)
_CONCEPT_MAP_STAMP = (
    "export function ConceptMapPage() {\n"
    "  const displayedProjection = {\n"
    "    stamp: projection.stamp,\n"
    "    revision: projection.workspace.revision,\n"
    "  }\n"
    "  return displayedProjection\n"
    "}\n"
)
_BRIDGE_STAMP = (
    "def stamp_fields(projection):\n"
    "    if projection is None:\n"
    "        return {\n"
    '            "workspaceProjectionRevision": None,\n'
    '            "workspaceProjectionStamp": None,\n'
    "        }\n"
    "    return {\n"
    '        "workspaceProjectionRevision": projection.get("revision"),\n'
    '        "workspaceProjectionStamp": projection.get("stamp"),\n'
    "    }\n"
)
_STAMP_DEFAULTS = {
    "frontend/src/lib/study-thread/sidebar-workspace-summary.ts": _SIDEBAR_STAMP,
    "frontend/src/pages/ConceptMapPage.tsx": _CONCEPT_MAP_STAMP,
    "backend/app/services/agent/workspace_projection_context.py": _BRIDGE_STAMP,
}


def _stamp_repo(tmp_path: Path, files: dict[str, str]) -> Path:
    return _repo_tree(tmp_path, {**_STAMP_DEFAULTS, **files})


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
        "frontend/src/lib/study-thread/sidebar-workspace-summary.ts:"
        "export function buildSidebarWorkspaceSummary:stamp",
        "frontend/src/lib/study-thread/sidebar-workspace-summary.ts:"
        "export function buildSidebarWorkspaceSummary:revision",
    ], violations
    assert all(violation.line == 1 for violation in violations)
    assert all(STAMP_FIX in violation.detail for violation in violations)


def test_a_stamp_read_outside_the_anchor_function_does_not_count(
    tmp_path: Path,
) -> None:
    """Another function reading the stamp does not publish it from this one."""
    root = _stamp_repo(
        tmp_path,
        {
            "frontend/src/pages/ConceptMapPage.tsx": (
                "function elsewhere(projection) {\n"
                "  return { stamp: projection.stamp,\n"
                "    revision: projection.workspace.revision }\n"
                "}\n"
                "\n"
                "export function ConceptMapPage() {\n"
                "  return { title: 'map' }\n"
                "}\n"
            )
        },
    )

    keys = [violation.key for violation in detect_projection_stamp_divergence(root)]

    assert keys == [
        "frontend/src/pages/ConceptMapPage.tsx:export function ConceptMapPage:stamp",
        "frontend/src/pages/ConceptMapPage.tsx:export function ConceptMapPage:revision",
    ], keys


def test_a_destructured_stamp_inside_the_anchor_counts(tmp_path: Path) -> None:
    """Destructuring and renaming are accepted as long as the anchor reads it."""
    root = _stamp_repo(
        tmp_path,
        {
            "frontend/src/pages/ConceptMapPage.tsx": (
                "export function ConceptMapPage({ projection }) {\n"
                "  const { stamp, workspace } = projection\n"
                "  return { stamp, revision: workspace.revision }\n"
                "}\n"
            )
        },
    )

    assert detect_projection_stamp_divergence(root) == []


def test_a_comment_mentioning_the_stamp_inside_the_anchor_is_named(
    tmp_path: Path,
) -> None:
    """Comments are stripped: naming the fields in prose publishes nothing."""
    root = _stamp_repo(
        tmp_path,
        {
            "frontend/src/lib/study-thread/sidebar-workspace-summary.ts": (
                "export function buildSidebarWorkspaceSummary(projection) {\n"
                "  // TODO: return projection.stamp and projection.workspace.revision\n"
                "  return { name: projection.workspace.title }\n"
                "}\n"
            )
        },
    )

    keys = [violation.key for violation in detect_projection_stamp_divergence(root)]

    assert keys == [
        "frontend/src/lib/study-thread/sidebar-workspace-summary.ts:"
        "export function buildSidebarWorkspaceSummary:stamp",
        "frontend/src/lib/study-thread/sidebar-workspace-summary.ts:"
        "export function buildSidebarWorkspaceSummary:revision",
    ], keys


def test_a_consumer_computing_its_own_stamp_is_named(tmp_path: Path) -> None:
    root = _stamp_repo(
        tmp_path,
        {
            "backend/app/services/agent/workspace_projection_context.py": (
                "import hashlib\n\n" + _BRIDGE_STAMP
            )
        },
    )

    violations = detect_projection_stamp_divergence(root)

    assert [violation.key for violation in violations] == [
        "backend/app/services/agent/workspace_projection_context.py:hashlib"
    ], violations
    assert violations[0].line == 1


def test_a_bridge_main_return_missing_the_stamp_is_named(tmp_path: Path) -> None:
    """Keeping the key only in the fallback still publishes an unidentified copy."""
    root = _stamp_repo(
        tmp_path,
        {
            "backend/app/services/agent/workspace_projection_context.py": (
                "def stamp_fields(projection):\n"
                "    if projection is None:\n"
                "        return {\n"
                '            "workspaceProjectionRevision": None,\n'
                '            "workspaceProjectionStamp": None,\n'
                "        }\n"
                "    return {\n"
                '        "workspaceProjectionRevision": projection.get("revision"),\n'
                "    }\n"
            )
        },
    )

    violations = detect_projection_stamp_divergence(root)

    assert [violation.key for violation in violations] == [
        "backend/app/services/agent/workspace_projection_context.py:stamp_fields:"
        "workspaceProjectionStamp"
    ], violations
    assert violations[0].line == 7


def test_a_bridge_comment_naming_the_stamp_is_named(tmp_path: Path) -> None:
    root = _stamp_repo(
        tmp_path,
        {
            "backend/app/services/agent/workspace_projection_context.py": (
                "def stamp_fields(projection):\n"
                "    # workspaceProjectionStamp should come from the projection\n"
                "    return {\n"
                '        "workspaceProjectionRevision": projection.get("revision"),\n'
                "    }\n"
            )
        },
    )

    keys = [violation.key for violation in detect_projection_stamp_divergence(root)]

    assert keys == [
        "backend/app/services/agent/workspace_projection_context.py:stamp_fields:"
        "workspaceProjectionStamp"
    ], keys


def test_the_three_consistent_consumers_are_not_violations(tmp_path: Path) -> None:
    assert detect_projection_stamp_divergence(_stamp_repo(tmp_path, {})) == []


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
                    '        "concepts": [{"confirmed": True}],\n'
                )
            },
        )
        violations = detect_unconfirmed_fact_projection(root)
        fix, symbol = FACTS_FIX, "confirmed"
    elif rule == RULE_ANCHOR:
        root = _backend_tree(
            tmp_path,
            {
                "app/services/learning_workspace_projection.py": _MOUNTS_WITH_MASTERY,
                "app/services/concept_candidate_projection.py": _UNIT_BUILDER,
            },
        )
        violations = detect_learning_unit_anchor_drift(root)
        fix, symbol = ANCHOR_FIX, "mastery"
    else:
        root = _stamp_repo(
            tmp_path,
            {
                "frontend/src/pages/ConceptMapPage.tsx": (
                    "export function ConceptMapPage() {\n"
                    "  return { title: map.title }\n"
                    "}\n"
                )
            },
        )
        violations = detect_projection_stamp_divergence(root)
        fix, symbol = STAMP_FIX, "stamp"

    assert violations, "the fixture must produce a violation"
    violation = next(item for item in violations if symbol in item.key)
    assert violation.rule == rule
    assert violation.path
    assert violation.line >= 1
    assert violation.key.startswith(violation.path)
    assert symbol in f"{violation.key} {violation.detail}"
    assert fix in violation.detail
    # The rendered line carries the location; the detail does not repeat it.
    assert not violation.detail.startswith(f"{violation.path}:")
    assert violation.render().startswith(f"{violation.path}:{violation.line} ")
