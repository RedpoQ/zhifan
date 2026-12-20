"""Architecture Gate: a learner-facing payload is enumerated, never spread.

A projection that builds its result with ``{**row, ...}`` inherits every column
the row happens to carry. That is how ``noteTakeaway`` — one sentence stating the
answer — reached the learner-facing pack read path in #524 while the function's
own docstring promised "nothing that answers the item". The field was not added
by the author; it arrived through the spread, so no test that checked the fields
the author had in mind could fail.

The rule: a function that builds a learner-facing payload must list its fields.
Adding a column to a table must not silently add a field to what a learner can
read. The failure is not "you used a spread" in general — spreads are fine for
copying internal structures — it is "this particular payload is a projection of
data the learner must not see in full".

Rule identity is ``LEARNER-PROJECTION``; it carries no numeric slot, so a new
architecture gate does not have to renumber this one.

What the gate does not cover: payloads assembled in another module and returned
by reference, fields removed after construction (``del``), and any projection
whose function is not named ``*_learner_delivery``. Naming is the contract here,
which is why the gate also fails when a learner read path stops using that name.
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

RULE = "LEARNER-PROJECTION"
SUFFIX = "learner_delivery"
FIX = (
    "list the delivered fields explicitly instead of spreading the row: a spread "
    "copies every column, including ones that answer the item (#524 noteTakeaway)"
)


def _spreads(node: ast.AST) -> list[tuple[int, str]]:
    """``(line, kind)`` for every mapping spread inside ``node``."""
    found: list[tuple[int, str]] = []
    for child in ast.walk(node):
        if isinstance(child, ast.Dict):
            for key in child.keys:
                if key is None:  # ``{**mapping}``
                    found.append((child.lineno, "dict-spread"))
        elif isinstance(child, ast.Call):
            function = child.func
            name = (
                function.id
                if isinstance(function, ast.Name)
                else function.attr
                if isinstance(function, ast.Attribute)
                else ""
            )
            if name == "dict" and any(
                keyword.arg is None for keyword in child.keywords
            ):
                found.append((child.lineno, "dict(**mapping)"))
    return found


def detect_learner_projection_spread(root: Path) -> list[Violation]:
    """Every ``*_learner_delivery`` that spreads a mapping into its result."""
    violations: list[Violation] = []
    for module, path in iter_modules(root):
        tree = parse(path)
        for node in ast.walk(tree):
            if not isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
                continue
            if not node.name.endswith(SUFFIX):
                continue
            for line, kind in _spreads(node):
                violations.append(
                    Violation(
                        rule=RULE,
                        key=f"{module}:{node.name}",
                        path=str(path.relative_to(root.parent)),
                        line=line,
                        detail=(
                            f"{node.name}() builds the learner payload with "
                            f"{kind}; {FIX}"
                        ),
                    )
                )
    return violations


def test_real_repository_enumerates_learner_payloads() -> None:
    violations = detect_learner_projection_spread(backend_root())

    assert load_baseline()[RULE] == {}
    assert_no_unexpected(RULE, violations, load_baseline())
    assert violations == []


#: The learner-facing projections this rule governs, by ``module:function``.
#:
#: The rule finds functions by name, so a rename silently removes a function from
#: its scope and the gate would go quiet while the spread came back. Comparing
#: the discovered set against this declaration makes a rename a deliberate edit
#: instead of a silent escape: adding, renaming or deleting one of these
#: functions fails the test until this set is updated to match.
DECLARED_LEARNER_PROJECTIONS = {
    "app.models.question_delivery:learner_delivery",
    # #546: the pack read path. Declared here in the same change that added it,
    # which is what the equality assertion is for — the rule now governs it.
    "app.services.study_thread_pack_items:pack_learner_delivery",
    "app.services.study_thread_pack_retest_variant:retest_variant_learner_delivery",
}


def _discovered_learner_projections() -> set[str]:
    found: set[str] = set()
    for module, path in iter_modules(backend_root()):
        for node in ast.walk(parse(path)):
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) and (
                node.name.endswith(SUFFIX)
            ):
                found.add(f"{module}:{node.name}")
    return found


def test_the_governed_projections_are_exactly_the_declared_ones() -> None:
    """A rename must update the declaration, not quietly leave the rule's scope.

    Both directions fail: a projection that appears without being declared (the
    rule would silently start governing new code) and a declaration that no
    longer exists (the rule would silently govern nothing).
    """
    discovered = _discovered_learner_projections()

    assert discovered == DECLARED_LEARNER_PROJECTIONS, (
        "learner-facing projections changed. Discovered "
        f"{sorted(discovered)}, declared {sorted(DECLARED_LEARNER_PROJECTIONS)}. "
        "Add or remove the entry in DECLARED_LEARNER_PROJECTIONS in the same "
        "change: this list is what keeps the rule from going vacuous after a "
        "rename."
    )


@pytest.mark.parametrize(
    "body",
    [
        "    return {**pack, 'items': []}",
        "    return dict(**pack)",
        "    items = []\n    return {'items': [{**item} for item in items]}",
    ],
)
def test_spread_in_a_learner_projection_is_a_violation(
    tmp_path: Path, body: str
) -> None:
    source = f"def pack_learner_delivery(pack):\n{body}\n"
    target = tmp_path / "app" / "services" / "pack.py"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(source, encoding="utf-8", newline="\n")

    violations = detect_learner_projection_spread(tmp_path)

    assert [v.key for v in violations] == [
        "app.services.pack:pack_learner_delivery"
    ], violations
    assert FIX in violations[0].detail


def test_enumerated_projection_is_not_a_violation(tmp_path: Path) -> None:
    source = (
        "def pack_learner_delivery(pack):\n"
        "    return {\n"
        "        'id': pack['id'],\n"
        "        'items': [{'id': item['id']} for item in pack['items']],\n"
        "    }\n"
    )
    target = tmp_path / "app" / "services" / "pack.py"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(source, encoding="utf-8", newline="\n")

    assert detect_learner_projection_spread(tmp_path) == []


def test_the_same_spread_outside_a_learner_projection_is_not_a_violation(
    tmp_path: Path,
) -> None:
    """Internal copies may spread; only the learner projection is governed."""
    source = "def copy_pack(pack):\n    return {**pack}\n"
    target = tmp_path / "app" / "services" / "pack.py"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(source, encoding="utf-8", newline="\n")

    assert detect_learner_projection_spread(tmp_path) == []
