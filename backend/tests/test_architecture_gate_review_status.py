"""G4: ``review_tasks`` status derivation lives only in the Review services.

Contract: [`docs/ARCHITECTURE_GATE.md`](../../docs/ARCHITECTURE_GATE.md) and
`ARCHITECTURE_CONTRACT.md` §4.6.1 / §5.1. The detector is static: it parses
sources with ``ast``, never imports or executes the application.

Detection semantics (a status derivation is a conditional choice among
``review_tasks`` lifecycle values):

* **status value** — one of the four ``review_tasks`` statuses from the schema
  ``CHECK`` constraint: ``pending`` / ``in_progress`` / ``awaiting_validation`` /
  ``validated``, either as a string literal or as a reference whose final name is
  that value uppercased (``PENDING``, ``review_task_service.VALIDATED``), so the
  two spelling styles the repository already uses are equivalent.
* **derivation shape** — a construct that *produces* a status value under a
  runtime condition: an ``if``/``elif``/``else`` branch or ``match``/``case``
  body whose ``return`` or assignment value contains a status value (nested
  inside a call argument counts), a ternary (``IfExp``) with a status value in
  either arm, or a dict literal whose values are status values (a transition
  table).
* **review relevance** — the enclosing function (module body for module-level
  code, nested functions excluded) must contain at least two *different* status
  values. One lone literal is a constant a caller writes, not a derivation.

What does **not** count, on purpose:

* a status literal passed as an argument of a bare call statement
  (``insert_weakness_item(..., review_status="pending")``) — that is a domain
  event constant, not a derivation;
* guards that only *test* the current status (``if status not in (...)`` /
  ``status == "validated"``) and then raise, roll back or log;
* projections that map ``status`` onto **non**-status vocabulary
  (``legacy_review_adapter._verification`` maps it to ``verified_this_round``);
* status values inside SQL strings (G3 owns the plain SQL boundary);
* ``"pending"`` used by another domain (a credential slot, a generated question
  id, a goal task state) — it is not a ``review_tasks`` status.

Static limits the gate does not cover: a status computed by a helper that
receives no condition, a table held in a module-level constant read from a
different function, values produced through ``getattr``/``exec``/config, and a
detection that a human would recognise from a renamed variable (``state``).
"""
from __future__ import annotations

import ast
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

RULE = "G4"

STATUS_VALUES = frozenset(
    {"pending", "in_progress", "awaiting_validation", "validated"}
)
STATUS_CONSTANT_NAMES = frozenset(value.upper() for value in STATUS_VALUES)

#: Modules that own `review_tasks` state (ARCHITECTURE_CONTRACT §2, §4.6.1):
#: the Review domain owner, the E2 validation transition, and the source-bound
#: recall shape. Derivation is allowed here and nowhere else.
REVIEW_SERVICE_MODULES = frozenset(
    {
        "app/services/recall_service.py",
        "app/services/review_task_service.py",
        "app/services/review_validation_service.py",
    }
)

_MODULE_SCOPE = "<module>"
_DEFINITIONS = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)


# ---------------------------------------------------------------------------
# Static helpers
# ---------------------------------------------------------------------------


def status_value(node: ast.AST) -> str | None:
    """The ``review_tasks`` status one node denotes, if it denotes one."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value if node.value in STATUS_VALUES else None
    if isinstance(node, ast.Name) and node.id in STATUS_CONSTANT_NAMES:
        return node.id.lower()
    if isinstance(node, ast.Attribute) and node.attr in STATUS_CONSTANT_NAMES:
        return node.attr.lower()
    return None


def produced_statuses(node: ast.AST) -> set[str]:
    """Status values an expression can yield.

    Nested ternaries are skipped: they report themselves, so one expression
    never produces two violations for the same conditional.
    """
    found: set[str] = set()
    stack: list[ast.AST] = [node]
    while stack:
        current = stack.pop()
        if isinstance(current, ast.IfExp):
            continue
        value = status_value(current)
        if value is not None:
            found.add(value)
            continue
        if isinstance(current, _DEFINITIONS):
            continue
        stack.extend(ast.iter_child_nodes(current))
    return found


def _branch_values(body: list[ast.stmt]) -> set[str]:
    """Statuses produced by ``return`` / assignment statements directly in a branch."""
    found: set[str] = set()
    for statement in body:
        if isinstance(statement, (ast.Return, ast.Assign, ast.AnnAssign)):
            value = getattr(statement, "value", None)
            if value is not None:
                found |= produced_statuses(value)
    return found


def construct_statuses(node: ast.AST) -> set[str]:
    """Statuses one conditional construct (or table) produces per branch."""
    if isinstance(node, ast.IfExp):
        return produced_statuses(node.body) | produced_statuses(node.orelse)
    if isinstance(node, ast.If):
        return _branch_values(node.body) | _branch_values(node.orelse)
    if isinstance(node, ast.Match):
        found: set[str] = set()
        for case in node.cases:
            found |= _branch_values(case.body)
        return found
    if isinstance(node, ast.Dict):
        found = set()
        for value in node.values:
            found |= produced_statuses(value)
        return found
    return set()


def scope_statuses(node: ast.AST) -> set[str]:
    """Every status value mentioned in one function/module body.

    Nested function definitions are excluded: they are their own scope.
    """
    found: set[str] = set()
    body = node.body if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef)) else []
    stack: list[ast.AST] = list(body)
    while stack:
        current = stack.pop()
        if isinstance(current, _DEFINITIONS):
            continue
        value = status_value(current)
        if value is not None:
            found.add(value)
            continue
        stack.extend(ast.iter_child_nodes(current))
    return found


def _constructs(tree: ast.Module) -> list[tuple[ast.AST, ast.AST]]:
    """``(scope node, construct)`` for every conditional."""
    found: list[tuple[ast.AST, ast.AST]] = []

    def visit(node: ast.AST, scope_node: ast.AST) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                visit(child, child)
                continue
            if isinstance(child, (ast.If, ast.IfExp, ast.Match, ast.Dict)):
                found.append((scope_node, child))
            visit(child, scope_node)

    visit(tree, tree)
    return found


def _scope_statuses_by_node(tree: ast.Module) -> dict[ast.AST, set[str]]:
    """Status values keyed by the actual scope node, never a reusable name."""
    scopes: dict[ast.AST, set[str]] = {tree: scope_statuses(tree)}
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            scopes[node] = scope_statuses(node)
    return scopes


def _scope_labels(tree: ast.Module) -> dict[ast.AST, str]:
    """Stable qualified labels for diagnostics, disambiguating repeated names."""
    labels: dict[ast.AST, str] = {tree: _MODULE_SCOPE}
    occurrences: dict[tuple[tuple[str, ...], str, str], int] = {}

    def visit(node: ast.AST, parents: tuple[str, ...]) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, ast.ClassDef):
                key = (parents, "class", child.name)
                occurrences[key] = occurrences.get(key, 0) + 1
                count = occurrences[key]
                segment = child.name if count == 1 else f"{child.name}#{count}"
                visit(child, (*parents, segment))
            elif isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                key = (parents, "function", child.name)
                occurrences[key] = occurrences.get(key, 0) + 1
                count = occurrences[key]
                segment = child.name if count == 1 else f"{child.name}#{count}"
                labels[child] = ".".join((*parents, segment))
                visit(child, (*parents, segment))
            else:
                visit(child, parents)

    visit(tree, ())
    return labels


def _kind(node: ast.AST) -> str:
    if isinstance(node, ast.IfExp):
        return "ternary"
    if isinstance(node, ast.If):
        return "branch"
    if isinstance(node, ast.Match):
        return "match"
    return "table"


def detect_review_status_derivation(root: Path) -> list[Violation]:
    """Every module outside the Review services that derives a task status."""
    violations: list[Violation] = []
    for _module, path in iter_modules(root):
        relative = path.relative_to(root).as_posix()
        if relative in REVIEW_SERVICE_MODULES:
            continue
        tree = parse(path)
        statuses_by_node = _scope_statuses_by_node(tree)
        labels = _scope_labels(tree)
        seen_sites: set[tuple[ast.AST, int]] = set()
        per_scope_count: dict[ast.AST, int] = {}
        for scope_node, construct in sorted(
            _constructs(tree), key=lambda item: (item[1].lineno, labels[item[0]])
        ):
            produced = construct_statuses(construct)
            if not produced:
                continue
            if len(statuses_by_node.get(scope_node, set())) < 2:
                continue
            site = (scope_node, construct.lineno)
            if site in seen_sites:
                continue
            seen_sites.add(site)
            ordinal = per_scope_count.get(scope_node, 0)
            per_scope_count[scope_node] = ordinal + 1
            scope = labels[scope_node]
            suffix = "" if ordinal == 0 else f"#{ordinal + 1}"
            kinds = _kind(construct)
            violations.append(
                Violation(
                    rule=RULE,
                    key=f"{relative} -> {scope}{suffix}",
                    path=relative,
                    line=construct.lineno,
                    detail=(
                        f"{scope} derives a review_tasks status in a {kinds} "
                        f"({', '.join(sorted(produced))})"
                    ),
                )
            )
    return sorted(violations, key=lambda item: (item.path, item.line))


# ---------------------------------------------------------------------------
# Synthetic trees: the gate must fail on an injected violation.
# ---------------------------------------------------------------------------


def _write_tree(tmp_path: Path, files: dict[str, str]) -> Path:
    for relative, source in files.items():
        target = tmp_path / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(source, encoding="utf-8", newline="\n")
    return tmp_path


def _detect_one(tmp_path: Path, relative: str, source: str) -> list[Violation]:
    return detect_review_status_derivation(_write_tree(tmp_path, {relative: source}))


# ---------------------------------------------------------------------------
# Gate tests against the real repository
# ---------------------------------------------------------------------------


def test_real_repository_derives_review_status_only_in_review_services() -> None:
    violations = detect_review_status_derivation(backend_root())

    assert load_baseline()[RULE] == {}
    assert_no_unexpected(RULE, violations, load_baseline())
    assert violations == []


def test_detector_sees_the_derivations_the_service_exclusion_spares() -> None:
    """Anti-vacuous guard: the owner modules WOULD be violations."""
    root = backend_root()
    tree = parse(root / "app" / "services" / "review_validation_service.py")
    scopes = _scope_statuses_by_node(tree)
    labels = _scope_labels(tree)
    detected = [
        (labels[scope], _kind(construct), construct.lineno)
        for scope, construct in _constructs(tree)
        if construct_statuses(construct) and len(scopes.get(scope, set())) >= 2
    ]

    detected_shapes = {(scope, kind) for scope, kind, _line in detected}
    assert ("_submission_status", "branch") in detected_shapes
    assert ("_submission_status", "ternary") in detected_shapes
    # The exclusion, not the shape, keeps the repository green.
    assert detect_review_status_derivation(root) == []


def test_same_named_functions_keep_independent_status_sets(tmp_path: Path) -> None:
    source = (
        "class Qualified:\n"
        "    def step(self, status):\n"
        "        if status == 'pending':\n"
        "            return 'in_progress'\n"
        "        return 'validated'\n"
        "\n"
        "class Unqualified:\n"
        "    def step(self, status):\n"
        "        if status == 'pending':\n"
        "            return None\n"
        "        return status\n"
    )

    violations = _detect_one(tmp_path, "app/services/copied.py", source)

    assert len(violations) == 1
    assert violations[0].key == "app/services/copied.py -> Qualified.step"


def test_violation_keys_survive_unrelated_line_movement(tmp_path: Path) -> None:
    source = (
        "def choose(status):\n"
        "    if status == 'pending':\n"
        "        return 'in_progress'\n"
        "    return 'validated'\n"
    )
    first = _detect_one(tmp_path, "app/services/copy.py", source)
    shifted = _detect_one(tmp_path, "app/services/copy.py", "\n\n" + source)

    assert [violation.key for violation in first] == [violation.key for violation in shifted]
    assert [violation.line + 2 for violation in first] == [violation.line for violation in shifted]


def test_review_service_exclusions_exist_in_the_repository() -> None:
    """A renamed owner module must not silently drop its exclusion."""
    root = backend_root()

    missing = [
        module
        for module in sorted(REVIEW_SERVICE_MODULES)
        if not (root / module).is_file()
    ]

    assert missing == []


def test_the_same_source_outside_the_owner_module_is_a_violation(
    tmp_path: Path,
) -> None:
    """A copied derivation is caught; the owner module alone is spared."""
    root = backend_root()
    source = (root / "app" / "services" / "review_task_service.py").read_text(
        encoding="utf-8"
    )
    tree = _write_tree(tmp_path, {"app/services/reconcile_copy.py": source})

    violations = detect_review_status_derivation(tree)

    assert [violation.path for violation in violations] == [
        "app/services/reconcile_copy.py"
    ]
    assert "reconcile_decision" in violations[0].key
    assert detect_review_status_derivation(root) == []


# ---------------------------------------------------------------------------
# Negative tests: injected derivations must be detected.
# ---------------------------------------------------------------------------


def test_ternary_is_detected(tmp_path: Path) -> None:
    violations = _detect_one(
        tmp_path,
        "app/services/printer.py",
        "VALIDATED = 'validated'\n"
        "PENDING = 'pending'\n"
        "\n"
        "\n"
        "def badge(status):\n"
        "    return VALIDATED if status == VALIDATED else PENDING\n",
    )

    assert [violation.key for violation in violations] == [
        "app/services/printer.py -> badge"
    ]
    assert violations[0].rule == RULE
    assert violations[0].line == 6
    assert violations[0].path == "app/services/printer.py"
    assert "ternary" in violations[0].detail


def test_if_elif_chain_is_detected(tmp_path: Path) -> None:
    source = (
        "def next_status(status):\n"
        "    if status == 'pending':\n"
        "        return 'in_progress'\n"
        "    if status == 'in_progress':\n"
        "        return 'awaiting_validation'\n"
        "    return 'validated'\n"
    )

    violations = _detect_one(tmp_path, "app/api/tasks.py", source)

    assert [violation.line for violation in violations] == [2, 4]
    assert [violation.key for violation in violations] == [
        "app/api/tasks.py -> next_status",
        "app/api/tasks.py -> next_status#2",
    ]


def test_match_case_is_detected(tmp_path: Path) -> None:
    source = (
        "def label(status):\n"
        "    match status:\n"
        "        case 'pending':\n"
        "            return 'in_progress'\n"
        "        case _:\n"
        "            return 'validated'\n"
    )

    violations = _detect_one(tmp_path, "app/services/legacy.py", source)

    assert [violation.line for violation in violations] == [2]
    assert "match" in violations[0].detail


def test_transition_table_is_detected(tmp_path: Path) -> None:
    source = (
        "NEXT = {\n"
        "    'pending': 'in_progress',\n"
        "    'in_progress': 'awaiting_validation',\n"
        "}\n"
    )

    violations = _detect_one(tmp_path, "app/storage/printer.py", source)

    assert [violation.key for violation in violations] == [
        "app/storage/printer.py -> <module>"
    ]
    assert "table" in violations[0].detail


def test_status_constant_references_are_detected(tmp_path: Path) -> None:
    source = (
        "from app.services.review_task_service import PENDING, VALIDATED\n"
        "\n"
        "\n"
        "def step(status):\n"
        "    if status == VALIDATED:\n"
        "        return PENDING\n"
        "    return status\n"
    )

    violations = _detect_one(tmp_path, "app/api/summary.py", source)

    assert [violation.line for violation in violations] == [5]
    assert "pending" in violations[0].detail


def test_several_modules_are_reported_in_a_stable_order(tmp_path: Path) -> None:
    root = _write_tree(
        tmp_path,
        {
            "app/services/z.py": (
                "def step(status):\n"
                "    return 'validated' if status == 'pending' else 'pending'\n"
            ),
            "app/api/a.py": (
                "def step(status):\n"
                "    return 'in_progress' if status == 'pending' else 'awaiting_validation'\n"
            ),
        },
    )

    violations = detect_review_status_derivation(root)

    assert [violation.path for violation in violations] == [
        "app/api/a.py",
        "app/services/z.py",
    ]


# ---------------------------------------------------------------------------
# False-positive tests: allowed shapes stay green.
# ---------------------------------------------------------------------------


def test_derivation_inside_review_services_is_not_detected(tmp_path: Path) -> None:
    source = (
        "def next_status(status):\n"
        "    if status == 'pending':\n"
        "        return 'awaiting_validation'\n"
        "    return 'validated'\n"
    )

    violations = _detect_one(
        tmp_path, "app/services/review_validation_service.py", source
    )

    assert violations == []


def test_a_single_constant_status_argument_is_not_detected(tmp_path: Path) -> None:
    source = (
        "def record(conn, status):\n"
        "    if status == 'closed':\n"
        "        insert_weakness_item(conn, review_status='pending')\n"
        "    else:\n"
        "        update_weakness_review_status(conn, review_status='pending')\n"
    )

    violations = _detect_one(tmp_path, "app/services/answer_service.py", source)

    assert violations == []


def test_a_status_guard_is_not_a_derivation(tmp_path: Path) -> None:
    source = (
        "def start(status):\n"
        "    if status not in ('pending', 'in_progress'):\n"
        "        raise ValueError(status)\n"
        "    if status == 'validated':\n"
        "        return None\n"
        "    return status\n"
    )

    violations = _detect_one(tmp_path, "app/api/guard.py", source)

    assert violations == []


def test_a_projection_onto_other_vocabulary_is_not_detected(tmp_path: Path) -> None:
    source = (
        "def round_status(status):\n"
        "    if status == 'validated':\n"
        "        return 'verified_this_round'\n"
        "    if status == 'awaiting_validation':\n"
        "        return 'awaiting_this_round_check'\n"
        "    return 'not_checked_this_round'\n"
    )

    violations = _detect_one(tmp_path, "app/services/legacy_review_adapter.py", source)

    assert violations == []


def test_a_single_literal_in_a_branch_is_not_relevance(tmp_path: Path) -> None:
    """One status value is a constant write, not a lifecycle choice."""
    source = (
        "def credential(draft):\n"
        "    ref = 'pending' if draft.credential else ''\n"
        "    return ref\n"
    )

    violations = _detect_one(tmp_path, "app/services/agent/provider_service.py", source)

    assert violations == []


def test_a_different_domains_status_table_is_not_detected(tmp_path: Path) -> None:
    source = (
        "TASK_TRANSITIONS = {\n"
        "    'todo': frozenset({'in_progress', 'done'}),\n"
        "    'in_progress': frozenset({'done'}),\n"
        "}\n"
    )

    violations = _detect_one(tmp_path, "app/services/goal_intent_service.py", source)

    assert violations == []


def test_a_status_value_in_sql_is_not_detected(tmp_path: Path) -> None:
    source = (
        "SQL = \"\"\"\n"
        "SELECT * FROM review_tasks\n"
        "ORDER BY CASE status WHEN 'in_progress' THEN 0 WHEN 'validated' THEN 3 END\n"
        "\"\"\"\n"
    )

    violations = _detect_one(tmp_path, "app/storage/repositories.py", source)

    assert violations == []


@pytest.mark.parametrize(
    "relative",
    ["app/models/status.py", "app/services/notes.py", "__init__.py"],
)
def test_modules_without_derivations_have_no_violations(
    tmp_path: Path, relative: str
) -> None:
    violations = _detect_one(tmp_path, relative, "VALUE = 1\n")

    assert violations == []


def test_scanned_tree_must_contain_an_app_package(tmp_path: Path) -> None:
    root = _write_tree(
        tmp_path,
        {
            "app/__init__.py": "",
            "tests/test_status.py": (
                "def step(status):\n"
                "    return 'validated' if status == 'pending' else 'pending'\n"
            ),
        },
    )

    assert iter_modules(root)
    assert detect_review_status_derivation(root) == []
