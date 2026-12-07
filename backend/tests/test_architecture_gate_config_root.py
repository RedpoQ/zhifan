"""G14: the per-user config root is resolved at call time, never bound by value.

``app.services.config_dir.CONFIG_DIR`` is the single resolution point for the
user's ``~/.zhifan`` directory: settings, Agent provider credentials and the
retired desktop config all hang off it. Because it is a module-level constant
computed at import, a module that copies it freezes the *real* path for the life
of the process. Test isolation rewrites ``config_dir.CONFIG_DIR`` to a temp root,
so a frozen copy quietly keeps writing the developer's real ``~/.zhifan`` --
which is how the backend suite wrote real provider credentials on 2026-12-06.

The rule, for every module except ``config_dir.py`` itself:

1. no ``from app.services.config_dir import CONFIG_DIR`` (absolute or relative,
   aliased or not) -- that binds the constant by value;
2. no star import of the same module -- ``*`` binds it too;
3. no **module-level** assignment whose value is ``<config_dir>.CONFIG_DIR`` --
   ``ROOT = config_dir.CONFIG_DIR`` freezes the same path under a second name.

Reading it at the point of use (``config_dir.CONFIG_DIR`` inside a function) is
the allowed form and is not flagged. Static limits: the gate parses with ``ast``
and does not follow runtime ``setattr``, ``globals()`` rewrites, ``getattr`` with
a computed name, or import strings assembled at run time.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from tests.architecture_gate_support import Violation, backend_root, iter_modules, parse

RULE = "G14"
OWNER = "app/services/config_dir.py"
OWNER_MODULE = "app.services.config_dir"
NAMES = frozenset({"CONFIG_DIR", "CONFIG_FILE"})
CONSTANT_IMPORTS = frozenset({"CONFIG_DIR"})
FIX = (
    "Read the config root through the module (config_dir.CONFIG_DIR) at the point "
    "of use; a by-value import or a module-level copy freezes the real ~/.zhifan path."
)


def _resolve(dotted: str, level: int, module: str | None) -> str:
    """Resolve ``from <level dots><module>`` to a dotted module name.

    ``from .config_dir import ...`` in ``app/services/probe.py`` resolves to
    ``app.services.config_dir``; two dots in ``app/services/agent/probe.py``
    resolve to the same module. Comparing the resolved name is exact, where a
    suffix match would also redden an unrelated ``app.services.other_config_dir``.
    """
    package = dotted.split(".")[:-1]
    keep = len(package) - (level - 1)
    if not 0 <= keep <= len(package):
        return ""
    parts = package[:keep]
    if module:
        parts.extend(module.split("."))
    return ".".join(parts)


def _aliases(dotted: str, tree: ast.Module) -> set[str]:
    """Local names that refer to the ``config_dir`` module itself.

    Three spellings bind the module, not its constant: ``import
    app.services.config_dir as cd``, ``from app.services import config_dir as
    cd``, and the relative ``from . import config_dir as cd`` (whose module is
    ``None`` in the AST, so the owning package has to be resolved first).
    """
    found = {"config_dir"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == OWNER_MODULE:
                    found.add(alias.asname or "config_dir")
        elif isinstance(node, ast.ImportFrom):
            base = node.module if node.level == 0 else _resolve(dotted, node.level, node.module)
            for alias in node.names:
                name = f"{base}.{alias.name}" if base else alias.name
                if name == OWNER_MODULE:
                    found.add(alias.asname or "config_dir")
    return found


def _is_frozen_copy(node: ast.expr, aliases: set[str]) -> bool:
    """``config_dir.CONFIG_DIR`` / ``config_dir.CONFIG_FILE`` (or an alias)."""
    return (
        isinstance(node, ast.Attribute)
        and node.attr in NAMES
        and isinstance(node.value, ast.Name)
        and node.value.id in aliases
    )


def detect_config_root_by_value(root: Path) -> list[Violation]:
    violations: list[Violation] = []
    for dotted, path in iter_modules(root):
        relative = path.relative_to(root).as_posix()
        if relative == OWNER:
            continue
        tree = parse(path)
        aliases = _aliases(dotted, tree)
        sites: list[tuple[int, str]] = []
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                target = OWNER_MODULE if node.level == 0 else _resolve(dotted, node.level, node.module)
                if target != OWNER_MODULE:
                    continue
                for alias in node.names:
                    if alias.name == "*":
                        sites.append(
                            (
                                node.lineno,
                                "star-imports app.services.config_dir, which binds CONFIG_DIR by "
                                f"value in the caller. {FIX}",
                            )
                        )
                    elif alias.name in CONSTANT_IMPORTS:
                        sites.append(
                            (
                                node.lineno,
                                f"imports {alias.name} by value from app.services.config_dir. {FIX}",
                            )
                        )
        # A module-level freeze: ``ROOT = config_dir.CONFIG_DIR`` outside a function.
        for node in tree.body:
            targets: list[ast.expr] = []
            value: ast.expr | None = None
            if isinstance(node, ast.Assign):
                targets, value = node.targets, node.value
            elif isinstance(node, ast.AnnAssign):
                targets, value = [node.target], node.value
            if value is None or not _is_frozen_copy(value, aliases):
                continue
            for target in targets:
                if isinstance(target, ast.Name):
                    sites.append(
                        (
                            node.lineno,
                            f"freezes config_dir.{value.attr} into the module-level name "
                            f"{target.id}. {FIX}",
                        )
                    )
        violations.extend(
            Violation(RULE, f"{relative}#{index}", relative, line, detail)
            for index, (line, detail) in enumerate(sorted(set(sites)), start=1)
        )
    return violations


def assert_config_root_is_resolved_late(root: Path) -> None:
    violations = detect_config_root_by_value(root)
    assert not violations, f"{RULE} failed:\n" + "\n".join(item.render() for item in violations)


def test_g14_config_root_is_resolved_late() -> None:
    assert_config_root_is_resolved_late(backend_root())


@pytest.mark.parametrize(
    ("where", "source"),
    [
        # The shape that leaked: desktop_config_service bound both constants at import.
        ("services/probe.py", "from app.services.config_dir import CONFIG_DIR\n"),
        ("services/probe.py", "from app.services.config_dir import CONFIG_DIR as root\n"),
        # The same binding spelled relative, from one and from two packages deep.
        ("services/probe.py", "from .config_dir import CONFIG_DIR as root\n"),
        ("services/agent/probe.py", "from ..config_dir import CONFIG_DIR\n"),
        # A star import binds every public name, CONFIG_DIR among them.
        ("services/probe.py", "from app.services.config_dir import *\n"),
        # Freezing the path under another name is the same defect, spelled differently.
        ("services/probe.py", "from app.services import config_dir\nROOT = config_dir.CONFIG_DIR\n"),
        ("services/probe.py", "import app.services.config_dir as cd\nCONFIG_FILE = cd.CONFIG_FILE\n"),
        ("services/probe.py", "from app.services import config_dir as c\nROOT: Path = c.CONFIG_DIR\n"),
    ],
)
def test_g14_rejects_by_value_bindings(tmp_path: Path, where: str, source: str) -> None:
    target = tmp_path / "app" / where
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(source, encoding="utf-8")
    with pytest.raises(AssertionError, match=r"G14 failed:[\s\S]+config_dir"):
        assert_config_root_is_resolved_late(tmp_path)


def test_g14_allows_the_owner_and_call_time_reads(tmp_path: Path) -> None:
    services = tmp_path / "app" / "services"
    (services / "agent").mkdir(parents=True)
    (tmp_path / OWNER).write_text(
        "from pathlib import Path\nCONFIG_DIR = Path.home() / '.zhifan'\nCONFIG_FILENAME = 'config.json'\n",
        encoding="utf-8",
    )
    (services / "probe.py").write_text(
        "from pathlib import Path\n"
        "from app.services import config_dir\n"
        "from app.services.config_dir import ensure_config_dir\n"
        "\n"
        "def save() -> Path:\n"
        "    ensure_config_dir(config_dir.CONFIG_DIR)\n"
        "    config_dir.config_file().write_text('{}')\n"
        "    local = config_dir.CONFIG_DIR\n"
        "    return local\n",
        encoding="utf-8",
    )
    # A relative import of a *different* module whose name merely ends in config_dir
    # must not be mistaken for the owner. This is the shape the suffix match
    # (``module.endswith("config_dir")``) flagged as a by-value binding; the resolved
    # name is ``app.services.other_config_dir``, which is not the owner.
    (services / "other_config_dir.py").write_text("CONFIG_DIR = 1\n", encoding="utf-8")
    (services / "agent" / "deep.py").write_text(
        "from ..other_config_dir import CONFIG_DIR\n"
        "VALUE = CONFIG_DIR\n",
        encoding="utf-8",
    )
    # The module itself may be reached relatively -- ``from . import config_dir as cd``
    # -- which the alias set has to see, or ``cd.CONFIG_DIR`` is read as an unknown name.
    (services / "relative.py").write_text(
        "from . import config_dir as cd\n", encoding="utf-8"
    )
    assert detect_config_root_by_value(tmp_path) == []


def test_g14_rejects_a_relative_module_alias_freeze(tmp_path: Path) -> None:
    """``from . import config_dir as cd`` then ``ROOT = cd.CONFIG_DIR`` is still a freeze."""
    services = tmp_path / "app" / "services"
    services.mkdir(parents=True)
    (services / "probe.py").write_text(
        "from . import config_dir as cd\nROOT = cd.CONFIG_DIR\n", encoding="utf-8"
    )
    violations = detect_config_root_by_value(tmp_path)
    assert [item.line for item in violations] == [2]
