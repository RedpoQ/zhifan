"""G12 keeps explicit Agent subprocess environments behind child_env."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from tests.architecture_gate_support import Violation, backend_root, iter_modules, parse

RULE = "G12"
AGENT_PACKAGE = "app/services/agent"
OWNER = f"{AGENT_PACKAGE}/child_env.py"
SPAWNERS = {
    "subprocess": {"Popen", "run", "call", "check_call", "check_output"},
    "asyncio": {"create_subprocess_exec", "create_subprocess_shell"},
}
FIX = "Use app.services.agent.child_env.child_environment(overrides) for the subprocess env."
SCOPES = (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)


def _spelling(node: ast.expr) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
        return f"{node.value.id}.{node.attr}"
    return ""


def detect_child_env(root: Path) -> list[Violation]:
    violations = []
    for _, path in iter_modules(root, package=AGENT_PACKAGE):
        relative = path.relative_to(root).as_posix()
        if relative == OWNER:
            continue
        tree = parse(path)
        nodes = list(ast.walk(tree))
        parents = {child: node for node in nodes for child in ast.iter_child_nodes(node)}

        def scope(node: ast.AST) -> ast.AST:
            while not isinstance(node, SCOPES):
                node = parents[node]
            return node

        spawners = {f"{module}.{name}" for module, names in SPAWNERS.items() for name in names}
        owners = set()
        environments = {"os.environ"}
        assignments: dict[tuple[ast.AST, str], list[ast.Assign | ast.AnnAssign]] = {}
        for node in nodes:
            if isinstance(node, ast.Import):
                for alias in node.names:
                    prefix = alias.asname or alias.name
                    spawners.update(f"{prefix}.{name}" for name in SPAWNERS.get(alias.name, ()))
                    if alias.name == "os":
                        environments.add(f"{prefix}.environ")
            elif isinstance(node, ast.ImportFrom):
                for alias in node.names:
                    name = alias.asname or alias.name
                    if not node.level and alias.name in SPAWNERS.get(node.module, ()):
                        spawners.add(name)
                    if not node.level and node.module == "os" and alias.name == "environ":
                        environments.add(name)
                    if alias.name == "child_environment" and (node.level, node.module) in {
                        (0, "app.services.agent.child_env"),
                        (1, "child_env"),
                    }:
                        owners.add(name)
            elif isinstance(node, (ast.Assign, ast.AnnAssign)):
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                for target in targets:
                    if isinstance(target, ast.Name):
                        assignments.setdefault((scope(node), target.id), []).append(node)

        sites: list[tuple[int, str]] = []
        for node in nodes:
            if not isinstance(node, ast.Call):
                continue
            if _spelling(node.func) in spawners:
                for keyword in node.keywords:
                    if keyword.arg != "env":
                        continue
                    value = keyword.value
                    if isinstance(value, ast.Constant) and value.value is None:
                        continue
                    if isinstance(value, ast.Name):
                        bindings = assignments.get((scope(node), value.id), [])
                        if len(bindings) == 1 and bindings[0].lineno < node.lineno:
                            value = bindings[0].value
                    if not (isinstance(value, ast.Call) and _spelling(value.func) in owners):
                        sites.append((keyword.lineno, FIX))
            if isinstance(node.func, ast.Attribute) and node.func.attr == "update" and any(
                _spelling(arg) in environments for arg in node.args
            ):
                detail = f"Do not copy the parent environment with .update(os.environ). {FIX}"
                sites.append((node.lineno, detail))
        violations.extend(
            Violation(RULE, f"{relative}#{index}", relative, line, detail)
            for index, (line, detail) in enumerate(sorted(sites), start=1)
        )
    return violations


def assert_agent_subprocesses_use_child_env(root: Path) -> None:
    violations = detect_child_env(root)
    assert not violations, f"{RULE} failed:\n" + "\n".join(item.render() for item in violations)


def test_g12_agent_subprocesses_use_child_env() -> None:
    assert_agent_subprocesses_use_child_env(backend_root())


@pytest.mark.parametrize("source", [
    'import subprocess\nsubprocess.run(launch, env={"DSH_HOME": str(home)})',
    # The production probe before #252 passed its own mapping via a local name.
    'import subprocess\nenvironment = {"DSH_HOME": str(home), "DSH_TELEMETRY_DISABLED": "1"}\nsubprocess.run(launch, env=environment)',
    'from subprocess import Popen as spawn\nfrom .child_env import child_environment\nimport os as system\nenvironment = child_environment()\nenvironment.update(system.environ)\nspawn(launch, env=environment)',
])
def test_g12_rejects_manual_environments(tmp_path: Path, source: str) -> None:
    agent = tmp_path / AGENT_PACKAGE
    agent.mkdir(parents=True)
    (agent / "probe.py").write_text(source, encoding="utf-8")
    with pytest.raises(AssertionError, match=r"G12 failed:[\s\S]+child_environment\(overrides\)"):
        assert_agent_subprocesses_use_child_env(tmp_path)


def test_g12_allows_the_owner_and_its_callers(tmp_path: Path) -> None:
    agent = tmp_path / AGENT_PACKAGE
    agent.mkdir(parents=True)
    (tmp_path / OWNER).write_text("import subprocess\nsubprocess.run(launch, env={})", encoding="utf-8")
    (agent / "probe.py").write_text(
        "from .child_env import child_environment as build\n"
        "from asyncio import create_subprocess_exec as spawn\n"
        "def probe():\n"
        "    environment = build({'DSH_HOME': str(home)})\n"
        "    spawn(*launch, env=environment)\n"
        "    spawn(*launch, env=build())\n"
        "    spawn(*launch)\n",
        encoding="utf-8",
    )
    assert detect_child_env(tmp_path) == []
