"""Every architecture gate module that exists must be collected and run.

A gate that `scripts/verify.sh` does not collect still passes in the full suite
and still counts as "implemented" in the review, but it does not run on the
`changed` targeted path, which is the path most changes take. That is how the
G11 line budget and the G13 model budget lost their teeth (#540).

So the collection itself is checked. `scripts/verify.sh` collects gates by path
convention and reports the result through `--list-arch-gates`; the gate contract
in `docs/ARCHITECTURE_GATE.md` says a rule is a module-level
`detect_<rule>(<root>: Path) -> list[Violation]` function. This module compares
those two sets and fails, naming the file, when they differ. It is itself a
`detect_*(root: Path) -> list[Violation]` module, so it is subject to the same
rule: no allowlist can exempt it.
"""

from __future__ import annotations

import ast
import subprocess
from pathlib import Path

from tests.architecture_gate_support import Violation, backend_root, parse

RULE = "GATE-COVERAGE"
VERIFY = Path("scripts") / "verify.sh"
CONTRACT_PREFIX = "detect_"
FIX = (
    "scripts/verify.sh collects gates from ARCH_GATE_PATTERNS; give the module a "
    "name a pattern matches (backend/tests/test_architecture_gate_*.py or "
    "backend/tests/test_model_budget_gate.py) or extend the patterns. Never list "
    "gates by hand."
)


def repo_root(root: Path) -> Path:
    """The repository root for a ``backend`` directory."""
    return root.parent if root.name == "backend" else root


def _last_name(node: ast.expr | None) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return ""


def _implements_contract(tree: ast.Module) -> bool:
    """A gate is a module-level ``detect_*(<root>: Path) -> list[Violation]``.

    The ``Path`` annotation is what tells a rule detector apart from a test
    helper that happens to start with ``detect_``.
    """
    for node in tree.body:
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        if not node.name.startswith(CONTRACT_PREFIX):
            continue
        arguments = node.args.posonlyargs + node.args.args
        if not arguments or _last_name(arguments[0].annotation) != "Path":
            continue
        returns = node.returns
        if (
            isinstance(returns, ast.Subscript)
            and _last_name(returns.value) == "list"
            and _last_name(returns.slice) == "Violation"
        ):
            return True
    return False


def gate_modules(root: Path) -> set[str]:
    """Gate modules, by the contract shape rather than by file name."""
    base = root / "tests"
    if not base.is_dir():
        return set()
    return {
        path.relative_to(root).as_posix()
        for path in sorted(base.glob("test_*.py"))
        if _implements_contract(parse(path))
    }


def collected_modules(root: Path) -> tuple[set[str], list[Violation]]:
    """What ``scripts/verify.sh`` says it collects, plus any collection failure."""
    repo = repo_root(root)
    script = repo / VERIFY
    name = VERIFY.as_posix()
    if not script.is_file():
        return set(), [
            Violation(RULE, name, name, 1, "does not exist, so no gate is collected")
        ]
    try:
        completed = subprocess.run(
            ["bash", str(script), "--list-arch-gates"],
            cwd=repo,
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError as error:  # bash itself is missing
        return set(), [Violation(RULE, name, name, 1, f"cannot run --list-arch-gates: {error}")]
    if completed.returncode != 0:
        detail = completed.stderr.strip() or completed.stdout.strip()
        return set(), [
            Violation(RULE, name, name, 1, f"--list-arch-gates exited {completed.returncode}: {detail}")
        ]
    return {line.strip() for line in completed.stdout.splitlines() if line.strip()}, []


def detect_gate_collection(root: Path) -> list[Violation]:
    """Gate modules the script does not collect, and collected non-gates."""
    collected, violations = collected_modules(root)
    gates = gate_modules(root)
    for relative in sorted(gates - collected):
        violations.append(
            Violation(
                RULE,
                relative,
                relative,
                1,
                f"implements the gate contract but {VERIFY.as_posix()} does not collect it; {FIX}",
            )
        )
    for relative in sorted(collected - gates):
        if not (root / relative).is_file():
            detail = f"is collected by {VERIFY.as_posix()} but backend/{relative} does not exist"
        else:
            detail = (
                f"is collected by {VERIFY.as_posix()} but declares no module-level "
                f"{CONTRACT_PREFIX}<rule>(root), so it is not a gate module; {FIX}"
            )
        violations.append(Violation(RULE, relative, relative, 1, detail))
    return violations


def test_every_gate_module_is_collected() -> None:
    violations = detect_gate_collection(backend_root())
    assert not violations, "\n".join(violation.render() for violation in violations)


def test_the_real_repository_has_gates_to_collect() -> None:
    """An empty collection would make the equality above trivially true."""
    gates = gate_modules(backend_root())
    assert gates, "no gate module found under backend/tests; the contract check is misreading the tree"


def _fake_repo(tmp_path: Path, *, listed: list[str], modules: dict[str, str]) -> Path:
    root = tmp_path / "repo"
    (root / "scripts").mkdir(parents=True)
    prints = "".join(f"  printf '%s\\n' {name}\n" for name in listed)
    (root / "scripts" / "verify.sh").write_text(
        "#!/usr/bin/env bash\n"
        "set -uo pipefail\n"
        'if [ "${1:-}" != --list-arch-gates ]; then exit 2; fi\n' + prints + "exit 0\n",
        encoding="utf-8",
    )
    tests = root / "backend" / "tests"
    tests.mkdir(parents=True)
    for path, source in modules.items():
        (tests / path).write_text(source, encoding="utf-8")
    return root / "backend"


GATE_SOURCE = "def detect_alpha(root: Path) -> list[Violation]:\n    return []\n"


def test_a_gate_the_script_does_not_collect_is_named(tmp_path: Path) -> None:
    root = _fake_repo(
        tmp_path,
        listed=["tests/test_architecture_gate_alpha.py"],
        modules={
            "test_architecture_gate_alpha.py": GATE_SOURCE,
            "test_architecture_gate_beta.py": GATE_SOURCE.replace("alpha", "beta"),
        },
    )

    rendered = [violation.render() for violation in detect_gate_collection(root)]

    assert any("tests/test_architecture_gate_beta.py" in line for line in rendered), rendered
    assert not any("alpha.py" in line for line in rendered), rendered


def test_a_collected_path_that_is_not_a_gate_module_is_named(tmp_path: Path) -> None:
    root = _fake_repo(
        tmp_path,
        listed=["tests/test_architecture_gate_alpha.py", "tests/test_health.py"],
        modules={
            "test_architecture_gate_alpha.py": GATE_SOURCE,
            "test_health.py": "def detect_lookalike():\n    return []\n",
        },
    )

    rendered = [violation.render() for violation in detect_gate_collection(root)]

    assert any("tests/test_health.py" in line for line in rendered), rendered
    assert not any("alpha.py" in line for line in rendered), rendered


def test_a_collected_path_that_does_not_exist_is_named(tmp_path: Path) -> None:
    root = _fake_repo(
        tmp_path,
        listed=["tests/test_architecture_gate_alpha.py", "tests/test_model_budget_gate.py"],
        modules={"test_architecture_gate_alpha.py": GATE_SOURCE},
    )

    rendered = [violation.render() for violation in detect_gate_collection(root)]

    assert any("tests/test_model_budget_gate.py" in line for line in rendered), rendered
    assert not any("alpha.py" in line for line in rendered), rendered


def test_a_missing_verify_script_is_a_failure_not_a_pass(tmp_path: Path) -> None:
    root = tmp_path / "repo" / "backend"
    (root / "tests").mkdir(parents=True)
    (root / "tests" / "test_architecture_gate_alpha.py").write_text(GATE_SOURCE, encoding="utf-8")

    rendered = [violation.render() for violation in detect_gate_collection(root)]

    assert any("scripts/verify.sh" in line for line in rendered), rendered


def test_only_the_contract_shape_counts_as_a_gate(tmp_path: Path) -> None:
    """A helper named ``detect_*`` without the contract shape is not a gate."""
    root = _fake_repo(
        tmp_path,
        listed=["tests/test_architecture_gate_alpha.py"],
        modules={
            "test_architecture_gate_alpha.py": GATE_SOURCE,
            "test_contract_lookalike.py": (
                "def detect_without_root() -> list[Violation]:\n    return []\n\n"
                "def detect_unannotated(root):\n    return []\n\n"
                "def _detect_private(root: Path) -> list[Violation]:\n    return []\n"
            ),
        },
    )

    assert gate_modules(root) == {"tests/test_architecture_gate_alpha.py"}
    assert detect_gate_collection(root) == []
