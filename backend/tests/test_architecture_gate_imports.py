"""Architecture Gate v1: import-boundary detectors for G1, G2, G6 and G10.

Static only: sources are parsed with the standard library ``ast``; nothing is
imported, executed, or connected to the application. Every detector is a pure
function over the tree rooted at ``root`` (the directory containing ``app``).

Static limits (see ``docs/ARCHITECTURE_GATE.md``): imports produced through
``importlib``/``__import__``/``exec``, code generated before commit, and
build-time rewriting are invisible here. Ancestor-package initialisation is not
modelled as a separate edge: ``from pkg import sub`` becomes an edge to
``pkg.sub`` when that module exists, otherwise to ``pkg``.

G6 reports one canonical cycle per strongly connected component (shortest,
then lexicographically smallest, rotated to start at its smallest module), so
the reported key is stable across unrelated edits.
"""

from __future__ import annotations

import ast
from collections import deque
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

G1 = "G1"
G2 = "G2"
G6 = "G6"
G10 = "G10"

G1_REMEDY = (
    "Storage is the leaf: return the value and let the service compose it, "
    "or move the shared type into app.models."
)
G2_REMEDY = (
    "Services must not know the wire: raise a domain error and let the API "
    "map it to a status code."
)
G10_REMEDY = (
    "The API may not reach past the services: ask a service for the data it "
    "needs."
)

STORAGE_PACKAGE = "app.storage"
SERVICES_PACKAGE = "app.services"
API_PACKAGE = "app.api"


# ---------------------------------------------------------------------------
# Static helpers
# ---------------------------------------------------------------------------


def _relative(path: Path, root: Path) -> str:
    return path.relative_to(root).as_posix()


def _module_name(path: Path, root: Path) -> str:
    parts = list(path.relative_to(root).with_suffix("").parts)
    if parts and parts[-1] == "__init__":
        parts.pop()
    return ".".join(parts)


def _is_package_file(path: Path) -> bool:
    return path.name == "__init__.py"


def _module_exists(root: Path, module: str) -> bool:
    if not module:
        return False
    base = root.joinpath(*module.split("."))
    return base.with_suffix(".py").is_file() or (base / "__init__.py").is_file()


def _resolve_relative(
    importer: Path, root: Path, level: int, module: str | None
) -> str | None:
    """Resolve ``from <..> module import ...`` to an absolute dotted module."""
    package = _module_name(importer, root)
    if not _is_package_file(importer):
        package = package.rpartition(".")[0]
    parts = package.split(".") if package else []
    keep = len(parts) - (level - 1)
    if keep < 0:
        return None
    base = ".".join(parts[:keep])
    if module:
        return f"{base}.{module}" if base else module
    return base or None


def _in_package(path: Path, root: Path, package: str) -> bool:
    rel = path.relative_to(root)
    return rel.parts[: len(package.split("."))] == tuple(package.split("."))


def _targets_from_node(
    node: ast.Import | ast.ImportFrom, source: Path, root: Path
) -> list[tuple[str, int]]:
    """Imported modules (not symbols) and their source lines for one import."""
    if isinstance(node, ast.Import):
        return [(alias.name, node.lineno) for alias in node.names]
    if node.level:
        base = _resolve_relative(source, root, node.level, node.module)
        if not base:
            return []
    else:
        base = node.module or ""
    submodules = [
        f"{base}.{alias.name}"
        for alias in node.names
        if alias.name != "*" and _module_exists(root, f"{base}.{alias.name}")
    ]
    if submodules:
        return [(module, node.lineno) for module in submodules]
    return [(base, node.lineno)] if base else []


def _all_imports(source: Path, root: Path) -> list[tuple[str, int]]:
    """Every import in the file, including imports inside functions."""
    targets: list[tuple[str, int]] = []
    for node in ast.walk(parse(source)):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            targets.extend(_targets_from_node(node, source, root))
    return targets


def _is_type_checking(test: ast.expr) -> bool:
    """``TYPE_CHECKING``, ``typing.TYPE_CHECKING``, ``typing_extensions.…``.

    The attribute form only counts on the ``typing`` modules; any other
    ``something.TYPE_CHECKING`` can hold ``True`` at run time, so its body
    still executes.
    """
    if isinstance(test, ast.Name):
        return test.id == "TYPE_CHECKING"
    if not isinstance(test, ast.Attribute) or test.attr != "TYPE_CHECKING":
        return False
    value = test.value
    return isinstance(value, ast.Name) and value.id in {
        "typing",
        "typing_extensions",
    }


def _module_level_imports(source: Path, root: Path) -> list[tuple[str, int]]:
    """Imports that run when the module is imported.

    Function bodies and the guarded body of ``if TYPE_CHECKING:`` are excluded:
    neither runs at import time, and that block is the usual way to break a
    cycle that only exists for the type checker. The ``else`` branch does run,
    so it is still walked.
    """
    targets: list[tuple[str, int]] = []

    def visit(node: ast.AST) -> None:
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            targets.extend(_targets_from_node(node, source, root))
            return
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            return
        if isinstance(node, ast.If) and _is_type_checking(node.test):
            for statement in node.orelse:
                visit(statement)
            return
        for child in ast.iter_child_nodes(node):
            visit(child)

    visit(parse(source))
    return targets


def _matches(target: str, package: str) -> bool:
    return target == package or target.startswith(package + ".")


def _boundary_key(importer: str, target: str, occurrence: int) -> str:
    """Baseline key for the ``occurrence``-th import site of one relationship.

    The first site keeps the bare ``importer -> target`` key; later sites append
    ``#2``, ``#3``, ... so a new import cannot hide behind an existing baseline
    entry that only covers an earlier site.
    """
    if occurrence == 1:
        return f"{importer} -> {target}"
    return f"{importer} -> {target}#{occurrence}"


def _boundary_violations(
    root: Path, rule: str, *, importer_package: str, forbidden: str, remedy: str
) -> list[Violation]:
    """Imports that cross one boundary, keyed per import site.

    Sites of the same relationship are numbered in line order; the suffix only
    depends on their relative order, so moving lines, reformatting, or editing
    unrelated code does not churn keys.
    """
    sites: list[tuple[str, str, int]] = []
    for _, path in iter_modules(root):
        if not _in_package(path, root, importer_package):
            continue
        importer = _relative(path, root)
        for target, line in _all_imports(path, root):
            if _matches(target, forbidden):
                sites.append((importer, target, line))

    seen: dict[tuple[str, str], int] = {}
    violations: list[Violation] = []
    for importer, target, line in sorted(sites):
        pair = (importer, target)
        occurrence = seen.get(pair, 0) + 1
        seen[pair] = occurrence
        violations.append(
            Violation(
                rule=rule,
                key=_boundary_key(importer, target, occurrence),
                path=importer,
                line=line,
                detail=(
                    f"{importer} imports {target}: "
                    f"{importer_package} must not depend on {forbidden}. {remedy}"
                ),
            )
        )
    return sorted(violations, key=lambda item: (item.path, item.line, item.key))


# ---------------------------------------------------------------------------
# G1: app/storage must not depend on app/services
# ---------------------------------------------------------------------------


def detect_reverse_dependencies(root: Path) -> list[Violation]:
    """G1: imports of ``app.services`` from ``app/storage``."""
    return _boundary_violations(
        root,
        G1,
        importer_package=STORAGE_PACKAGE,
        forbidden=SERVICES_PACKAGE,
        remedy=G1_REMEDY,
    )


# ---------------------------------------------------------------------------
# G2: app/services must not depend on app/api
# ---------------------------------------------------------------------------


def detect_service_api_imports(root: Path) -> list[Violation]:
    """G2: imports of ``app.api`` from ``app.services``."""
    return _boundary_violations(
        root,
        G2,
        importer_package=SERVICES_PACKAGE,
        forbidden=API_PACKAGE,
        remedy=G2_REMEDY,
    )


# ---------------------------------------------------------------------------
# G10: app/api must not depend on app/storage
# ---------------------------------------------------------------------------


def detect_api_storage_imports(root: Path) -> list[Violation]:
    """G10: imports of ``app.storage`` from ``app.api``.

    Registering the current sites in the baseline keeps them from being
    rewritten in this phase while still making a *new* storage import in the
    API layer fail. It scopes only the import: bare SQL and transactions
    written inside a module that already carries a baselined import stay
    invisible here (see ``docs/ARCHITECTURE_GATE.md``).
    """
    return _boundary_violations(
        root,
        G10,
        importer_package=API_PACKAGE,
        forbidden=STORAGE_PACKAGE,
        remedy=G10_REMEDY,
    )


# ---------------------------------------------------------------------------
# G6: no import cycles inside app
# ---------------------------------------------------------------------------


def _app_graph(root: Path) -> tuple[dict[str, Path], dict[str, dict[str, int]]]:
    modules = {_module_name(path, root): path for _, path in iter_modules(root)}
    edges: dict[str, dict[str, int]] = {module: {} for module in modules}
    for module, path in modules.items():
        for target, line in _module_level_imports(path, root):
            if target in modules and target not in edges[module]:
                edges[module][target] = line
    return modules, edges


def _strongly_connected(edges: dict[str, dict[str, int]]) -> list[set[str]]:
    """Tarjan's algorithm, iterative to keep the gate safe on deep graphs."""
    index: dict[str, int] = {}
    low: dict[str, int] = {}
    on_stack: set[str] = set()
    stack: list[str] = []
    components: list[set[str]] = []
    counter = 0

    for start in sorted(edges):
        if start in index:
            continue
        work: list[tuple[str, int]] = [(start, 0)]
        while work:
            node, child_index = work[-1]
            if child_index == 0:
                index[node] = low[node] = counter
                counter += 1
                stack.append(node)
                on_stack.add(node)
            children = sorted(edges[node])
            if child_index < len(children):
                work[-1] = (node, child_index + 1)
                child = children[child_index]
                if child not in index:
                    work.append((child, 0))
                elif child in on_stack:
                    low[node] = min(low[node], index[child])
                continue
            work.pop()
            if work:
                parent = work[-1][0]
                low[parent] = min(low[parent], low[node])
            if low[node] == index[node]:
                component: set[str] = set()
                while True:
                    member = stack.pop()
                    on_stack.discard(member)
                    component.add(member)
                    if member == node:
                        break
                components.append(component)
    return components


def _normalize_cycle(cycle: list[str]) -> list[str]:
    pivot = cycle.index(min(cycle))
    return cycle[pivot:] + cycle[:pivot]


def _canonical_cycle(
    component: set[str], edges: dict[str, dict[str, int]]
) -> list[str] | None:
    """Shortest cycle inside one component, normalised to start at its minimum."""
    best: tuple[int, str, list[str]] | None = None
    for start in sorted(component):
        parents: dict[str, str | None] = {start: None}
        queue: deque[str] = deque([start])
        found: list[str] | None = None
        while queue and found is None:
            node = queue.popleft()
            for child in sorted(edges[node]):
                if child not in component:
                    continue
                if child == start:
                    path = [node]
                    parent = parents[node]
                    while parent is not None:
                        path.append(parent)
                        parent = parents[parent]
                    path.reverse()
                    found = path
                    break
                if child not in parents:
                    parents[child] = node
                    queue.append(child)
        if found is None:
            continue
        normalized = _normalize_cycle(found)
        key = " -> ".join(normalized + [normalized[0]])
        candidate = (len(normalized), key, normalized)
        if best is None or candidate[:2] < best[:2]:
            best = candidate
    return best[2] if best else None


def detect_import_cycles(root: Path) -> list[Violation]:
    """G6: import cycles between modules of the ``app`` package."""
    modules, edges = _app_graph(root)
    violations: list[Violation] = []
    for component in _strongly_connected(edges):
        if len(component) == 1:
            only = next(iter(component))
            if only not in edges[only]:
                continue
        cycle = _canonical_cycle(component, edges)
        if cycle is None:
            continue
        # Human-readable location: the import that opens the cycle.
        first, second = cycle[0], cycle[1] if len(cycle) > 1 else cycle[0]
        path = modules[first]
        violations.append(
            Violation(
                rule=G6,
                key=" -> ".join(cycle + [cycle[0]]),
                path=_relative(path, root),
                line=edges[first][second],
                detail="import cycle: " + " -> ".join(cycle + [cycle[0]]),
            )
        )
    return sorted(violations, key=lambda item: item.key)


# ---------------------------------------------------------------------------
# Gate tests against the real repository
# ---------------------------------------------------------------------------


def test_g1_storage_does_not_depend_on_services() -> None:
    violations = detect_reverse_dependencies(backend_root())
    assert_no_unexpected(G1, violations, load_baseline())

    baseline_keys = set(load_baseline()[G1])
    assert {violation.key for violation in violations} == baseline_keys
    # Keys are per import site: the first site of a relationship keeps the bare
    # "importer -> target" key and later sites get "#2", "#3", ..., so a new
    # import under an already exempted relationship shows up as a new key.
    # Nothing here pins a count: repairing a site together with its baseline
    # entry must keep the gate green.


def test_g2_services_do_not_depend_on_api() -> None:
    violations = detect_service_api_imports(backend_root())
    assert load_baseline()[G2] == {}
    assert_no_unexpected(G2, violations, load_baseline())
    assert violations == []


def test_g10_api_does_not_depend_on_storage() -> None:
    violations = detect_api_storage_imports(backend_root())
    assert_no_unexpected(G10, violations, load_baseline())
    # The baseline is the register in ARCHITECTURE_CONTRACT.md §4.1: six API
    # modules, fourteen import sites. It may only shrink: a module that is fully
    # migrated must drop its entries, and a new import site in an already
    # baselined module shows up as a "#N" key instead of hiding behind them.
    assert {violation.key for violation in violations} == set(load_baseline()[G10])


def test_g6_app_has_no_import_cycles() -> None:
    violations = detect_import_cycles(backend_root())
    assert load_baseline()[G6] == {}
    assert_no_unexpected(G6, violations, load_baseline())
    assert violations == []


# ---------------------------------------------------------------------------
# Synthetic trees: negative tests (a gate without one is not a gate)
# ---------------------------------------------------------------------------


def _write_tree(root: Path, files: dict[str, str]) -> Path:
    for relative, source in files.items():
        target = root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(source, encoding="utf-8", newline="\n")
    return root


def _package_tree(tmp_path: Path, files: dict[str, str]) -> Path:
    base = tmp_path / "tree"
    skeletons = {
        "app/__init__.py": "",
        "app/storage/__init__.py": "",
        "app/services/__init__.py": "",
        "app/api/__init__.py": "",
    }
    return _write_tree(base, {**skeletons, **files})


def test_g1_detects_absolute_service_import(tmp_path: Path) -> None:
    root = _package_tree(
        tmp_path, {"app/storage/bad.py": "from app.services.x import y\n"}
    )

    violations = detect_reverse_dependencies(root)

    assert [violation.key for violation in violations] == [
        "app/storage/bad.py -> app.services.x"
    ]
    assert violations[0].line == 1
    assert violations[0].rule == G1


def test_g1_detects_relative_service_import(tmp_path: Path) -> None:
    root = _package_tree(
        tmp_path, {"app/storage/rel.py": "from ..services.x import y\n"}
    )

    violations = detect_reverse_dependencies(root)

    assert [violation.key for violation in violations] == [
        "app/storage/rel.py -> app.services.x"
    ]


def test_g1_detects_plain_and_from_service_package_imports(tmp_path: Path) -> None:
    root = _package_tree(
        tmp_path,
        {
            "app/services/x.py": "",
            "app/storage/plain.py": "import app.services.x\n",
            "app/storage/package.py": "from app.services.x import y\n",
            "app/storage/submodule.py": "from app.services import x\n",
        },
    )

    keys = {violation.key for violation in detect_reverse_dependencies(root)}

    assert keys == {
        "app/storage/plain.py -> app.services.x",
        "app/storage/package.py -> app.services.x",
        "app/storage/submodule.py -> app.services.x",
    }


def test_g1_detects_service_import_inside_a_function(tmp_path: Path) -> None:
    source = (
        "def load():\n"
        "    from app.services.question_delivery import learner_delivery\n"
        "    return learner_delivery\n"
    )
    root = _package_tree(tmp_path, {"app/storage/deferred.py": source})

    violations = detect_reverse_dependencies(root)

    assert [violation.key for violation in violations] == [
        "app/storage/deferred.py -> app.services.question_delivery"
    ]
    assert violations[0].line == 2


def test_g2_detects_service_importing_api(tmp_path: Path) -> None:
    root = _package_tree(
        tmp_path, {"app/services/bad.py": "from app.api.x import y\n"}
    )

    violations = detect_service_api_imports(root)

    assert [violation.key for violation in violations] == [
        "app/services/bad.py -> app.api.x"
    ]


def test_g10_detects_api_importing_storage(tmp_path: Path) -> None:
    root = _package_tree(
        tmp_path, {"app/api/routes.py": "from app.storage import database\n"}
    )

    violations = detect_api_storage_imports(root)

    assert [violation.key for violation in violations] == [
        "app/api/routes.py -> app.storage"
    ]
    assert violations[0].rule == G10


def test_g10_detects_api_importing_a_storage_submodule(tmp_path: Path) -> None:
    root = _package_tree(
        tmp_path,
        {
            "app/storage/repositories.py": "",
            "app/api/routes.py": "from app.storage.repositories import get_document\n",
        },
    )

    violations = detect_api_storage_imports(root)

    assert [violation.key for violation in violations] == [
        "app/api/routes.py -> app.storage.repositories"
    ]


def test_g10_flags_a_second_site_in_a_baselined_module(tmp_path: Path) -> None:
    root = _package_tree(
        tmp_path,
        {
            "app/storage/repositories.py": "",
            "app/api/routes.py": (
                "from app.storage import database\n"
                "from app.storage.repositories import get_document\n"
            ),
        },
    )

    baseline = _baseline_for(G10, "app/api/routes.py -> app.storage")

    with pytest.raises(AssertionError, match=r"imports app\.storage\.repositories"):
        assert_no_unexpected(G10, detect_api_storage_imports(root), baseline)


TWO_SITES = "from app.services.x import y\nfrom app.services.x import z\n"


def _baseline_for(rule: str, *keys: str) -> dict[str, dict[str, str]]:
    return {rule: {key: "synthetic exemption" for key in keys}}


def test_g1_flags_a_second_import_site_of_an_exempted_relationship(
    tmp_path: Path,
) -> None:
    """One baseline entry must not cover a second site of the same pair."""
    root = _package_tree(tmp_path, {"app/storage/two.py": TWO_SITES})

    violations = detect_reverse_dependencies(root)

    assert [violation.key for violation in violations] == [
        "app/storage/two.py -> app.services.x",
        "app/storage/two.py -> app.services.x#2",
    ]
    assert [violation.line for violation in violations] == [1, 2]
    # The old granularity would have passed here: both sites collapsed into the
    # single exempted key.
    with pytest.raises(AssertionError, match="new violations"):
        assert_no_unexpected(
            G1,
            violations,
            _baseline_for(G1, "app/storage/two.py -> app.services.x"),
        )


def test_g1_flags_a_third_site_beyond_a_two_entry_baseline(
    tmp_path: Path,
) -> None:
    """The reported hole: a new import under a twice-exempted relationship."""
    root = _package_tree(
        tmp_path,
        {
            "app/storage/three.py": (
                "from app.services.x import y\n"
                "from app.services.x import z\n"
                "from app.services.x import w\n"
            )
        },
    )

    violations = detect_reverse_dependencies(root)

    assert [violation.key for violation in violations] == [
        "app/storage/three.py -> app.services.x",
        "app/storage/three.py -> app.services.x#2",
        "app/storage/three.py -> app.services.x#3",
    ]
    # The rendered message carries path:line, not the key; the extra #3 key is
    # asserted above and is what makes the gate fail here.
    with pytest.raises(AssertionError, match="new violations"):
        assert_no_unexpected(
            G1,
            violations,
            _baseline_for(
                G1,
                "app/storage/three.py -> app.services.x",
                "app/storage/three.py -> app.services.x#2",
            ),
        )


def test_g1_accepts_a_numbered_entry_for_the_second_site(tmp_path: Path) -> None:
    root = _package_tree(tmp_path, {"app/storage/two.py": TWO_SITES})

    violations = detect_reverse_dependencies(root)

    assert_no_unexpected(
        G1,
        violations,
        _baseline_for(
            G1,
            "app/storage/two.py -> app.services.x",
            "app/storage/two.py -> app.services.x#2",
        ),
    )


def test_g1_reports_a_stale_entry_after_the_second_site_is_removed(
    tmp_path: Path,
) -> None:
    root = _package_tree(
        tmp_path, {"app/storage/two.py": "from app.services.x import y\n"}
    )

    violations = detect_reverse_dependencies(root)

    assert [violation.key for violation in violations] == [
        "app/storage/two.py -> app.services.x"
    ]
    with pytest.raises(AssertionError, match="no longer detected"):
        assert_no_unexpected(
            G1,
            violations,
            _baseline_for(
                G1,
                "app/storage/two.py -> app.services.x",
                "app/storage/two.py -> app.services.x#2",
            ),
        )


@pytest.mark.parametrize(
    "source",
    [
        # Same sites, pushed down by blank lines, comments and other code.
        (
            "# leading comment\n"
            "\n"
            "VALUE = 1\n"
            "\n"
            "from app.services.x import y\n"
            "\n"
            "\n"
            "def helper():\n"
            "    return VALUE\n"
            "\n"
            "from app.services.x import z\n"
        ),
        # Same two sites in the opposite source order.
        "from app.services.x import z\nfrom app.services.x import y\n",
    ],
)
def test_g1_site_numbering_does_not_churn_on_line_movement(
    tmp_path: Path, source: str
) -> None:
    root = _package_tree(tmp_path, {"app/storage/two.py": source})

    violations = detect_reverse_dependencies(root)

    assert {violation.key for violation in violations} == {
        "app/storage/two.py -> app.services.x",
        "app/storage/two.py -> app.services.x#2",
    }
    assert_no_unexpected(
        G1,
        violations,
        _baseline_for(
            G1,
            "app/storage/two.py -> app.services.x",
            "app/storage/two.py -> app.services.x#2",
        ),
    )


def test_g1_numbering_survives_deleting_unrelated_code(tmp_path: Path) -> None:
    source = (
        "from app.services.x import y\n"
        "\n"
        "\n"
        "def unused_helper(value):\n"
        "    return value\n"
    )
    root = _package_tree(tmp_path, {"app/storage/one.py": source})

    violations = detect_reverse_dependencies(root)

    # Removing the helper is unrelated to the boundary: the key stays bare and
    # the one baseline entry still matches.
    (root / "app/storage/one.py").write_text(
        "from app.services.x import y\n", encoding="utf-8", newline="\n"
    )

    assert [violation.key for violation in detect_reverse_dependencies(root)] == [
        "app/storage/one.py -> app.services.x"
    ]
    assert_no_unexpected(
        G1,
        violations,
        _baseline_for(G1, "app/storage/one.py -> app.services.x"),
    )


def test_g2_numbers_repeated_sites_too(tmp_path: Path) -> None:
    """G2 shares the boundary detector, so the suffix rule applies there as well."""
    root = _package_tree(
        tmp_path,
        {
            "app/services/two.py": (
                "from app.api.x import y\n"
                "from app.api.x import z\n"
            )
        },
    )

    violations = detect_service_api_imports(root)

    assert [violation.key for violation in violations] == [
        "app/services/two.py -> app.api.x",
        "app/services/two.py -> app.api.x#2",
    ]


def test_g6_detects_a_two_module_cycle(tmp_path: Path) -> None:
    root = _package_tree(
        tmp_path,
        {
            "app/a.py": "import app.b\n",
            "app/b.py": "from app import a\n",
        },
    )

    violations = detect_import_cycles(root)

    assert [violation.key for violation in violations] == ["app.a -> app.b -> app.a"]
    assert violations[0].path == "app/a.py"
    assert violations[0].line == 1


def test_g6_detects_a_self_import_cycle(tmp_path: Path) -> None:
    root = _package_tree(tmp_path, {"app/a.py": "import app.a\n"})

    violations = detect_import_cycles(root)

    assert [violation.key for violation in violations] == ["app.a -> app.a"]


# ---------------------------------------------------------------------------
# Synthetic trees: false-positive guards
# ---------------------------------------------------------------------------


def test_g1_ignores_same_package_and_prefix_lookalikes(tmp_path: Path) -> None:
    root = _package_tree(
        tmp_path,
        {
            "app/storage/y.py": "",
            "app/storage/ok.py": (
                "import app.storage.y\n"
                "from app.storage import y\n"
                "import app.services_extra\n"
                "from app.servicesx import y\n"
                "from . import y\n"
            ),
            "app/services_extra.py": "",
        },
    )

    assert detect_reverse_dependencies(root) == []
    assert detect_service_api_imports(root) == []


def test_g1_ignores_mentions_in_comments_and_strings(tmp_path: Path) -> None:
    source = (
        '"""Docstring mentioning app.services.question_delivery."""\n'
        "# from app.services.question_delivery import learner_delivery\n"
        "NOTE = 'import app.services.question_delivery'\n"
        "OTHER = b'from app.services.x import y'\n"
    )
    root = _package_tree(tmp_path, {"app/storage/quiet.py": source})

    assert detect_reverse_dependencies(root) == []


def test_g6_ignores_an_acyclic_tree(tmp_path: Path) -> None:
    root = _package_tree(
        tmp_path,
        {
            "app/a.py": "import app.b\n",
            "app/b.py": "from app.c import thing\n",
            "app/c.py": "thing = 1\n",
        },
    )

    assert detect_import_cycles(root) == []


def test_g6_ignores_deferred_imports_inside_functions(tmp_path: Path) -> None:
    root = _package_tree(
        tmp_path,
        {
            "app/a.py": "def load():\n    import app.b\n    return app.b\n",
            "app/b.py": "import app.a\n",
        },
    )

    # Module-level graph only: a's edge to b is deferred, so there is no cycle
    # at import time.
    assert detect_import_cycles(root) == []


def test_g6_ignores_type_checking_imports(tmp_path: Path) -> None:
    root = _package_tree(
        tmp_path,
        {
            "app/a.py": (
                "from typing import TYPE_CHECKING\n"
                "\n"
                "if TYPE_CHECKING:\n"
                "    import app.b\n"
            ),
            "app/b.py": "import app.a\n",
            "app/c.py": (
                "import typing\n"
                "\n"
                "if typing.TYPE_CHECKING:\n"
                "    import app.d\n"
            ),
            "app/d.py": "import app.c\n",
        },
    )

    # A guarded import never runs, so neither pair is an import-time cycle.
    assert detect_import_cycles(root) == []


def test_g6_ignores_typing_extensions_type_checking(tmp_path: Path) -> None:
    root = _package_tree(
        tmp_path,
        {
            "app/a.py": (
                "import typing_extensions\n"
                "\n"
                "if typing_extensions.TYPE_CHECKING:\n"
                "    import app.b\n"
            ),
            "app/b.py": "import app.a\n",
        },
    )

    assert detect_import_cycles(root) == []


@pytest.mark.parametrize(
    "branch",
    [
        "elif True:\n    import app.b\n",
        "else:\n    import app.b\n",
    ],
)
def test_g6_walks_every_branch_after_a_type_checking_guard(
    tmp_path: Path, branch: str
) -> None:
    # One tree per branch: the detector reports a single canonical cycle per
    # strongly connected component, so two edges into `a` collapse to one.
    source = "import typing\n\nif typing.TYPE_CHECKING:\n    pass\n" + branch
    root = _package_tree(
        tmp_path,
        {"app/a.py": source, "app/b.py": "import app.a\n"},
    )

    # Only the guarded body never runs; `elif` and `else` both do.
    assert [violation.key for violation in detect_import_cycles(root)] == [
        "app.a -> app.b -> app.a"
    ]


def test_g6_walks_the_else_branch_of_a_type_checking_guard(
    tmp_path: Path,
) -> None:
    root = _package_tree(
        tmp_path,
        {
            "app/a.py": (
                "from typing import TYPE_CHECKING\n"
                "\n"
                "if TYPE_CHECKING:\n"
                "    pass\n"
                "else:\n"
                "    from app.b import B\n"
            ),
            "app/b.py": "from app.a import A\n",
        },
    )

    # The else branch runs at import time, so this cycle is real.
    assert [violation.key for violation in detect_import_cycles(root)] == [
        "app.a -> app.b -> app.a"
    ]


def test_g6_does_not_trust_a_lookalike_type_checking_attribute(
    tmp_path: Path,
) -> None:
    root = _package_tree(
        tmp_path,
        {
            "app/a.py": (
                "class Flags:\n"
                "    TYPE_CHECKING = True\n"
                "\n"
                "flags = Flags()\n"
                "\n"
                "if flags.TYPE_CHECKING:\n"
                "    import app.b\n"
            ),
            "app/b.py": "import app.a\n",
        },
    )

    # Only typing.TYPE_CHECKING means "never runs"; this attribute is True.
    assert [violation.key for violation in detect_import_cycles(root)] == [
        "app.a -> app.b -> app.a"
    ]


def test_a_boundary_violation_says_how_to_fix_it(tmp_path: Path) -> None:
    """W1 acceptance: the message names the remedy, not only the violated rule."""
    root = _package_tree(
        tmp_path,
        {
            "app/storage/leak.py": "from app.services.x import y\n",
            "app/services/leak.py": "from app.api.y import z\n",
            "app/api/leak.py": "from app.storage.z import w\n",
        },
    )

    details = {
        violation.rule: violation.detail
        for violation in (
            *detect_reverse_dependencies(root),
            *detect_service_api_imports(root),
            *detect_api_storage_imports(root),
        )
    }

    assert G1_REMEDY in details[G1]
    assert G2_REMEDY in details[G2]
    assert G10_REMEDY in details[G10]
