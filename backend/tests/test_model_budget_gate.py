"""Architecture Gate rule G13: a model action's budget is declared once, in the registry.

Before #527 five answers to "how long may this model call run, and how many
completion tokens may it spend" coexisted: the client default (1200 / 30 s via
``DEEPSEEK_*``), ``model_access._MAX_TOKENS = 2400``, and three per-call pairs
written at the call site (6000/120, 8000/120, 4000/120). Two of them applied to
the *same* action depending on which client answered, so the budget a learner's
request got was a fact about wiring, not about the action. ``#518`` named the
call sites that declared nothing at all.

The owner is :mod:`app.services.model_budget`: one row per action, and
``LLMClient.answer_with_context`` requires that row as a keyword. This rule makes
the ownership机械可检:

1. every ``answer_with_context`` call passes ``budget=`` and its value comes from
   the registry module (imported name, or ``<registry>.<ACTION>``);
2. no numeric literal is handed to ``max_tokens=`` / ``timeout_seconds=`` at a
   call that passes ``budget=``, or written under a ``max_tokens`` /
   ``max_completion_tokens`` / ``timeout_seconds`` payload key anywhere in
   ``app`` except the registry;
3. no module-level constant whose name ends with ``MAX_TOKENS`` carries a numeric
   literal outside the registry (that name is a completion budget in this
   codebase, never anything else).

Why the rule needs all three: (1) alone would allow a per-site constant that is
fed into the registry-shaped argument, and (2)+(3) alone would miss a site that
simply declares nothing and inherits whatever the client was built with.

Known static limits (the gate must not be described as covering them):

* a value computed at runtime (``getattr(model_budget, name)``, a dict looked up
  by a variable, ``importlib``) is not resolved;
* a module-level ``X_TIMEOUT_SECONDS`` constant is not a violation by itself -- it
  can no longer reach a model call, because (1) requires the registry argument at
  every call site;
* the frontend half of an action's wait is checked by
  ``tests/test_model_budget_declaration.py`` (the generated file must match the
  registry), not here;
* code generated before commit, or rewritten at build time.
"""

from __future__ import annotations

import ast
from pathlib import Path


from tests.architecture_gate_support import (
    Violation,
    assert_no_unexpected,
    backend_root,
    iter_modules,
    load_baseline,
    parse,
)

RULE = "G13"

#: The one module allowed to hold a numeric budget.
REGISTRY = "app/services/model_budget.py"

#: The adapter method whose signature carries the declaration.
BUDGET_METHOD = "answer_with_context"

#: Keyword arguments that carry a budget at a call site.
BUDGET_KEYWORDS = frozenset({"max_tokens", "timeout_seconds"})

#: Payload keys that carry a budget inside a request body.
BUDGET_PAYLOAD_KEYS = frozenset({"max_tokens", "max_completion_tokens", "timeout_seconds"})


# ---------------------------------------------------------------------------
# Detector
# ---------------------------------------------------------------------------


def _registry_bindings(tree: ast.Module) -> tuple[set[str], set[str]]:
    """``(module aliases, imported names)`` that reach the registry's rows."""

    aliases: set[str] = set()
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and not node.level:
            module = node.module or ""
            if module == "app.services.model_budget":
                for alias in node.names:
                    names.add(alias.asname or alias.name)
            elif module == "app.services":
                for alias in node.names:
                    if alias.name == "model_budget":
                        aliases.add(alias.asname or alias.name)
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == "app.services.model_budget":
                    aliases.add(alias.asname or "app")
    return aliases, names


def _is_registry_value(node: ast.expr, aliases: set[str], names: set[str]) -> bool:
    """Does this expression name a row of the registry?"""

    if isinstance(node, ast.Name):
        return node.id in names
    if isinstance(node, ast.Attribute):
        parent = node.value
        if isinstance(parent, ast.Name):
            return parent.id in aliases
        if (
            isinstance(parent, ast.Attribute)
            and parent.attr == "model_budget"
            and isinstance(parent.value, ast.Name)
            and parent.value.id in aliases
        ):
            # ``import app`` then ``app.services.model_budget.X``.
            return True
    return False


def _numeric(node: ast.expr) -> bool:
    return isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool)


def _enclosing(tree: ast.Module, line: int) -> str:
    best = "<module>"
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            end = node.end_lineno or node.lineno
            if node.lineno <= line <= end:
                best = node.name
    return best


def _violations(path: Path, root: Path) -> list[Violation]:
    relative = path.relative_to(root).as_posix()
    if relative == REGISTRY:
        return []

    tree = parse(path)
    aliases, names = _registry_bindings(tree)
    found: list[tuple[int, str, str]] = []

    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        function = None
        if isinstance(node.func, ast.Attribute):
            function = node.func.attr
        elif isinstance(node.func, ast.Name):
            function = node.func.id

        keywords = {keyword.arg: keyword.value for keyword in node.keywords if keyword.arg}

        if function == BUDGET_METHOD:
            budget = keywords.get("budget")
            if budget is None:
                found.append(
                    (
                        node.lineno,
                        "missing",
                        f"{relative}:{node.lineno} calls {BUDGET_METHOD}() without budget=; "
                        "declare the action in app/services/model_budget.py and pass that row",
                    )
                )
            elif not _is_registry_value(budget, aliases, names):
                found.append(
                    (
                        node.lineno,
                        "foreign",
                        f"{relative}:{node.lineno} passes a value that is not a "
                        "app/services/model_budget.py row to budget=",
                    )
                )

        # Only a model action can carry a budget, and after the single-owner change
        # that is exactly the call which passes ``budget=``. A runtime adapter
        # closing a subprocess with ``timeout_seconds=5.0`` is not a model call and
        # is not this rule's business.
        if "budget" in keywords:
            for name, value in keywords.items():
                if name in BUDGET_KEYWORDS and _numeric(value):
                    found.append(
                        (
                            node.lineno,
                            f"literal-{name}",
                            f"{relative}:{node.lineno} writes {name}={ast.unparse(value)} at the "
                            "call site; take it from app/services/model_budget.py",
                        )
                    )

        for key, value in _payload_entries(node):
            if key in BUDGET_PAYLOAD_KEYS and _numeric(value):
                found.append(
                    (
                        node.lineno,
                        f"payload-{key}",
                        f"{relative}:{node.lineno} writes a literal {key} into a request "
                        "payload; take it from app/services/model_budget.py",
                    )
                )

    for node in tree.body:
        targets: list[ast.expr] = []
        value: ast.expr | None = None
        if isinstance(node, ast.Assign):
            targets, value = list(node.targets), node.value
        elif isinstance(node, ast.AnnAssign):
            targets, value = [node.target], node.value
        if value is None:
            continue
        for target in targets:
            if (
                isinstance(target, ast.Name)
                and target.id.endswith("MAX_TOKENS")
                and _numeric(value)
            ):
                found.append(
                    (
                        node.lineno,
                        f"constant-{target.id}",
                        f"{relative}:{node.lineno} declares {target.id} = "
                        f"{ast.unparse(value)}; completion budgets live in "
                        "app/services/model_budget.py",
                    )
                )

    found.sort(key=lambda item: (item[0], item[1]))
    seen: dict[str, int] = {}
    violations: list[Violation] = []
    for line, tag, detail in found:
        function = _enclosing(tree, line)
        base = f"{relative} -> {function}"
        count = seen.get(base, 0) + 1
        seen[base] = count
        key = base if count == 1 else f"{base}#{count}"
        violations.append(
            Violation(rule=RULE, key=key, path=relative, line=line, detail=detail)
        )
    return violations


def _payload_entries(node: ast.Call) -> list[tuple[str, ast.expr]]:
    """``(key, value)`` for every literal-keyed dict handed to this call."""

    entries: list[tuple[str, ast.expr]] = []
    for argument in [*node.args, *(keyword.value for keyword in node.keywords)]:
        if not isinstance(argument, ast.Dict):
            continue
        for key, value in zip(argument.keys, argument.values):
            if isinstance(key, ast.Constant) and isinstance(key.value, str):
                entries.append((key.value, value))
    return entries


def detect_model_budget_sites(root: Path) -> list[Violation]:
    """Every call site under ``root/app`` that carries its own budget."""

    violations: list[Violation] = []
    for _module, path in iter_modules(root):
        violations.extend(_violations(path, root))
    return sorted(violations, key=lambda item: (item.path, item.line))


# ---------------------------------------------------------------------------
# Gate tests against the real repository
# ---------------------------------------------------------------------------


def test_no_model_call_declares_its_own_budget() -> None:
    violations = detect_model_budget_sites(backend_root())

    assert load_baseline()[RULE] == {}
    assert_no_unexpected(RULE, violations, load_baseline())
    assert violations == []


def _files_with_model_calls(root: Path) -> set[str]:
    callers: set[str] = set()
    for _module, path in iter_modules(root):
        for node in ast.walk(parse(path)):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == BUDGET_METHOD
            ):
                callers.add(path.relative_to(root).as_posix())
    return callers


def test_detector_sees_every_model_call_site_at_all() -> None:
    """Anti-vacuous guard: the scan really reaches the eight model call sites."""

    root = backend_root()

    # Eight call sites go through the adapter: explainer, question generation, the
    # practice pack, the challenge prompt, response commentary, grounded AI
    # tasks, document Q&A and learning-title compression. ``llm_client`` only defines the protocol.
    assert _files_with_model_calls(root) == {
        "app/services/ai_learning_service.py",
        "app/services/explainer_model_call.py",
        "app/services/question_answering.py",
        "app/services/question_llm_service.py",
        "app/services/study_thread_coaching.py",
        "app/services/study_thread_title_service.py",
    }


# ---------------------------------------------------------------------------
# Synthetic trees: negative tests (a gate without one is not a gate)
# ---------------------------------------------------------------------------


def _app_tree(tmp_path: Path, files: dict[str, str]) -> Path:
    skeletons = {
        "app/__init__.py": "",
        "app/services/__init__.py": "",
        "app/services/model_budget.py": "EXPLAINER = object()\n",
    }
    root = tmp_path / "tree"
    for relative, source in {**skeletons, **files}.items():
        target = root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(source, encoding="utf-8", newline="\n")
    return root


def test_g13_detects_a_call_that_declares_nothing(tmp_path: Path) -> None:
    root = _app_tree(
        tmp_path,
        {
            "app/services/x.py": (
                "def ask(client, question, context):\n"
                "    return client.answer_with_context(question=question, context=context)\n"
            )
        },
    )

    violations = detect_model_budget_sites(root)

    assert [violation.key for violation in violations] == ["app/services/x.py -> ask"]
    assert violations[0].rule == RULE
    assert violations[0].line == 2
    assert "without budget=" in violations[0].detail


def test_g13_detects_a_budget_that_is_not_the_registry(tmp_path: Path) -> None:
    root = _app_tree(
        tmp_path,
        {
            "app/services/y.py": (
                "OWN = 900\n"
                "\n"
                "\n"
                "def ask(client, question, context):\n"
                "    return client.answer_with_context(\n"
                "        question=question, context=context, budget=OWN\n"
                "    )\n"
            )
        },
    )

    keys = [violation.key for violation in detect_model_budget_sites(root)]

    assert keys == ["app/services/y.py -> ask"]
    assert "not a app/services/model_budget.py row" in detect_model_budget_sites(root)[0].detail


def test_g13_detects_literals_at_a_call_site(tmp_path: Path) -> None:
    root = _app_tree(
        tmp_path,
        {
            "app/services/z.py": (
                "from app.services import model_budget\n"
                "\n"
                "\n"
                "def ask(client, question, context):\n"
                "    return client.answer_with_context(\n"
                "        question=question, context=context, budget=model_budget.EXPLAINER,\n"
                "        max_tokens=6000, timeout_seconds=120.0,\n"
                "    )\n"
            )
        },
    )

    keys = [violation.key for violation in detect_model_budget_sites(root)]

    assert keys == [
        "app/services/z.py -> ask",
        "app/services/z.py -> ask#2",
    ]


def test_g13_detects_a_literal_payload_budget(tmp_path: Path) -> None:
    root = _app_tree(
        tmp_path,
        {
            "app/services/probe.py": (
                "def probe(client, url):\n"
                "    return client.post(url, json={\"max_tokens\": 1})\n"
            )
        },
    )

    keys = [violation.key for violation in detect_model_budget_sites(root)]

    assert keys == ["app/services/probe.py -> probe"]


def test_g13_detects_a_module_level_budget_constant(tmp_path: Path) -> None:
    root = _app_tree(
        tmp_path,
        {
            "app/services/w.py": (
                "_MAX_TOKENS = 2400\n"
                "\n"
                "\n"
                "def ask(client, question, context):\n"
                "    from app.services import model_budget\n"
                "    return client.answer_with_context(\n"
                "        question=question, context=context, budget=model_budget.EXPLAINER\n"
                "    )\n"
            )
        },
    )

    keys = [violation.key for violation in detect_model_budget_sites(root)]

    assert keys == ["app/services/w.py -> <module>"]


def test_g13_spares_the_registry_itself(tmp_path: Path) -> None:
    root = _app_tree(
        tmp_path,
        {
            "app/services/model_budget.py": (
                "_MAX_TOKENS_NAME = 1\n"
                "EXPLAINER = {'max_tokens': 6000, 'timeout_seconds': 120.0}\n"
            )
        },
    )

    assert detect_model_budget_sites(root) == []


def test_g13_accepts_the_registry_row_as_the_argument(tmp_path: Path) -> None:
    root = _app_tree(
        tmp_path,
        {
            "app/services/ok.py": (
                "from app.services import model_budget\n"
                "\n"
                "\n"
                "def ask(client, question, context):\n"
                "    return client.answer_with_context(\n"
                "        question=question, context=context, budget=model_budget.EXPLAINER\n"
                "    )\n"
            ),
            "app/services/ok2.py": (
                "from app.services.model_budget import EXPLAINER\n"
                "\n"
                "\n"
                "def ask(client, question, context):\n"
                "    return client.answer_with_context(\n"
                "        question=question, context=context, budget=EXPLAINER\n"
                "    )\n"
            ),
        },
    )

    assert detect_model_budget_sites(root) == []
