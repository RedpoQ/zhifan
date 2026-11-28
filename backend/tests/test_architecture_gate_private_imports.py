"""Architecture Gate G7: no cross-module imports of private app symbols.

Private means one leading underscore, excluding Python dunder names. The
source module, not the local alias, decides privacy. Package re-exports do not
make a private name public. Star imports from another app module fail closed.
"""

from __future__ import annotations

import ast
from collections import Counter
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

G7 = "G7"


def _module_name(path: Path, root: Path) -> str:
    parts = list(path.relative_to(root).with_suffix("").parts)
    if parts[-1] == "__init__":
        parts.pop()
    return ".".join(parts)


def _relative_source(source: Path, root: Path, level: int, module: str | None) -> str:
    package = _module_name(source, root)
    if source.name != "__init__.py":
        package = package.rpartition(".")[0]
    parts = package.split(".") if package else []
    keep = len(parts) - (level - 1)
    base = ".".join(parts[:keep])
    return f"{base}.{module}" if module and base else (module or base)


def _private(name: str) -> bool:
    return name.startswith("_") and not (name.startswith("__") and name.endswith("__"))


def _imported_private_names(node: ast.Import | ast.ImportFrom, target: str) -> list[str]:
    if isinstance(node, ast.Import):
        return [alias.name for alias in node.names if any(map(_private, alias.name.split(".")))]
    if any(alias.name == "*" for alias in node.names):
        return [f"{target}.*"]
    return [f"{target}.{alias.name}" for alias in node.names if _private(alias.name)]


def detect_private_imports(root: Path) -> list[Violation]:
    """Find private names imported from a different module inside ``app``."""
    sites: list[tuple[str, str, str, int]] = []
    for _, path in iter_modules(root):
        importer = _module_name(path, root)
        relative = path.relative_to(root).as_posix()
        for node in ast.walk(parse(path)):
            if not isinstance(node, (ast.Import, ast.ImportFrom)):
                continue
            if isinstance(node, ast.Import):
                targets = [alias.name for alias in node.names]
            else:
                target = (
                    _relative_source(path, root, node.level, node.module)
                    if node.level
                    else (node.module or "")
                )
                targets = [target]
            for target in targets:
                if target != "app" and not target.startswith("app."):
                    continue
                if target == importer:
                    continue
                for name in _imported_private_names(node, target):
                    sites.append((relative, target, name, node.lineno))

    occurrences: Counter[tuple[str, str]] = Counter()
    violations: list[Violation] = []
    for relative, target, name, line in sorted(sites):
        relationship = (relative, name)
        occurrences[relationship] += 1
        occurrence = occurrences[relationship]
        key = f"{relative} -> {name}"
        if occurrence > 1:
            key += f"#{occurrence}"
        violations.append(
            Violation(
                rule=G7,
                key=key,
                path=relative,
                line=line,
                detail=(
                    f"{relative} imports private symbol {name} from {target}; "
                    "expose a public API instead (a package re-export is still private)"
                ),
            )
        )
    return violations


def _tree(tmp_path: Path, files: dict[str, str]) -> Path:
    root = tmp_path / "tree"
    for relative, source in files.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source, encoding="utf-8", newline="\n")
    return root


def test_g7_real_repository_has_only_registered_debt() -> None:
    baseline = load_baseline()
    assert_no_unexpected(G7, detect_private_imports(backend_root()), baseline)
    assert {violation.key for violation in detect_private_imports(backend_root())} == set(baseline[G7])


def test_g7_absolute_and_relative_private_imports_fail(tmp_path: Path) -> None:
    root = _tree(
        tmp_path,
        {
            "app/__init__.py": "",
            "app/a.py": "from app.b import _secret\n",
            "app/b.py": "_secret = 1\n",
            "app/sub/__init__.py": "",
            "app/sub/c.py": "from ..b import _secret\n",
        },
    )

    violations = detect_private_imports(root)

    assert {violation.key for violation in violations} == {
        "app/a.py -> app.b._secret",
        "app/sub/c.py -> app.b._secret",
    }
    with pytest.raises(AssertionError, match="new violations"):
        assert_no_unexpected(G7, violations, {G7: {}})


def test_g7_private_package_reexport_still_fails(tmp_path: Path) -> None:
    root = _tree(
        tmp_path,
        {
            "app/__init__.py": "",
            "app/pkg/__init__.py": "from .b import _secret\n",
            "app/pkg/b.py": "_secret = 1\n",
            "app/user.py": "from app.pkg import _secret as public_name\n",
        },
    )

    violations = detect_private_imports(root)

    assert {violation.key for violation in violations} == {
        "app/pkg/__init__.py -> app.pkg.b._secret",
        "app/user.py -> app.pkg._secret",
    }


def test_g7_star_import_from_another_app_module_fails(tmp_path: Path) -> None:
    root = _tree(
        tmp_path,
        {
            "app/__init__.py": "",
            "app/a.py": "from app.b import *\n",
            "app/b.py": "__all__ = ['public']\npublic = 1\n",
        },
    )

    violations = detect_private_imports(root)

    assert [violation.key for violation in violations] == ["app/a.py -> app.b.*"]


def test_g7_private_submodule_import_fails(tmp_path: Path) -> None:
    root = _tree(
        tmp_path,
        {
            "app/__init__.py": "",
            "app/a.py": "import app._internal\n",
            "app/_internal.py": "",
        },
    )

    assert [violation.key for violation in detect_private_imports(root)] == [
        "app/a.py -> app._internal"
    ]


def test_g7_public_dunder_external_and_same_module_imports_pass(tmp_path: Path) -> None:
    root = _tree(
        tmp_path,
        {
            "app/__init__.py": "",
            "app/a.py": (
                "from app.b import public, __all__\n"
                "from app.b import public as _local\n"
                "from app.a import _own\n"
                "from external import _secret\n"
                "_own = 1\n"
            ),
            "app/b.py": "public = 1\n__all__ = ['public']\n",
        },
    )

    assert detect_private_imports(root) == []


def test_g7_private_import_inside_function_fails(tmp_path: Path) -> None:
    root = _tree(
        tmp_path,
        {
            "app/__init__.py": "",
            "app/a.py": "def load():\n    from app.b import _secret\n",
            "app/b.py": "_secret = 1\n",
        },
    )

    violations = detect_private_imports(root)

    assert violations[0].line == 2


def test_g7_baseline_only_shrinks(tmp_path: Path) -> None:
    root = _tree(
        tmp_path,
        {
            "app/__init__.py": "",
            "app/a.py": "from app.b import _secret\n",
            "app/b.py": "_secret = 1\n",
        },
    )
    key = "app/a.py -> app.b._secret"

    assert_no_unexpected(G7, detect_private_imports(root), {G7: {key: "debt"}})
    with pytest.raises(AssertionError, match="no longer detected"):
        assert_no_unexpected(G7, [], {G7: {key: "debt"}})


def test_g7_second_import_site_cannot_hide_in_baseline(tmp_path: Path) -> None:
    root = _tree(
        tmp_path,
        {
            "app/__init__.py": "",
            "app/a.py": "from app.b import _secret\nfrom app.b import _secret\n",
            "app/b.py": "_secret = 1\n",
        },
    )

    violations = detect_private_imports(root)

    assert [violation.key for violation in violations] == [
        "app/a.py -> app.b._secret",
        "app/a.py -> app.b._secret#2",
    ]
    with pytest.raises(AssertionError, match="new violations"):
        assert_no_unexpected(
            G7, violations, {G7: {"app/a.py -> app.b._secret": "debt"}}
        )
