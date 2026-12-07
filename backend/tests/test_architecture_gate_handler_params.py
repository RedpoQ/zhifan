"""G16: a tool handler does not restate an argument rule the schema owns.

#503 (PR #514) deleted ten argument checks from the tool handlers that could no
longer receive the input they guarded: the declared ``input_schema`` became the
one statement of a parameter's shape (#479, #484), enforced by
``validate_tool_arguments`` at every execution edge before the handler runs.
Seven copies went away; the reasoning lived in a commit message and in comments,
and comments do not fail a build. This gate is the machine check for the rule
``ARCHITECTURE_CONTRACT.md`` §5 states: the same business rule is not copied.

The rule, for ``app/services/agent/tools/*.py``: a *refusal* in a handler may not
restate a constraint the declared schema already enforces. What counts as a
restatement is a literal comparison of a tool argument (or of one of its keys)
against a literal bound — the same four schema keywords #503 kept re-deriving:

* ``additionalProperties`` — the payload is tested for keys at all: ``if
  arguments:``, ``"goalIds" in payload``, or a ``key not in WHITELIST`` scan whose
  result is refused;
* ``enum`` — ``kind not in ("openui", "lesson")``;
* ``maxLength`` / ``minLength`` — ``len(value) > N``, or a blank-after-``strip()``
  test (``minLength: 1`` accepts a string of spaces, so that one is *not*
  expressible and is allowlisted, not deleted);
* ``maximum`` / ``minimum`` — ``topK > 50``;
* ``pattern`` — a compiled regex ``fullmatch`` on an argument (the schema
  vocabulary has no ``pattern`` keyword; allowlisted, not deleted).

Only a check that *refuses* counts: an ``if`` whose body raises. Normalization
(the same literal arguments translated into an older catalog's field names,
``artifacts.normalize_artifact_arguments``) and defaulting are not copies of a
rule and are not flagged. Taint is one-hop static value flow from the
``arguments`` parameter — ``.get()``/subscript/``strip()``/``str()``/``int()``/
``dict()``/``require_argument`` — so a handler that routes an argument through an
unrelated helper and then bounds the result is out of scope and is the reviewer's
problem.

Rule identity is ``G16``; the allowlist is ``HANDLER_PARAM_EXCEPTIONS`` in this
module, one entry per surviving check with the reason the schema cannot express
it. A stale entry fails the gate, so the list can only shrink.

What the gate does not cover: the same rule restated outside the handler
directory (``app/services/agent/policy_snapshot.py`` decides tool authorization
from ``arguments`` and is reviewed as policy, not argument shape), runtime-built
comparisons (``getattr``, ``eval``, a bound assembled in a loop), and checks
applied to something other than the call's arguments.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass
from pathlib import Path

from tests.architecture_gate_support import Violation, backend_root, parse

RULE = "G16"
HANDLERS = Path("app") / "services" / "agent" / "tools"
PAYLOAD = "arguments"

FIX = (
    "delete the check: the rule belongs in the tool's input_schema "
    "(app/services/agent/tools/spec.py::validate_tool_arguments enforces it at "
    "every execution edge). If the schema vocabulary cannot express the rule, add "
    "an entry to HANDLER_PARAM_EXCEPTIONS stating why."
)

#: Coercions that keep a value "the caller's argument" for shape purposes.
_VALUE_CALLS = frozenset({"str", "int", "float", "dict", "list", "sorted"})
#: Methods whose result is still a value out of the payload.
_VALUE_METHODS = frozenset({"get", "strip", "lstrip", "rstrip", "keys", "values", "items"})
#: The one helper that takes ``(arguments, key)`` and returns the argument.
_ARGUMENT_HELPERS = frozenset({"require_argument"})
_PATTERN_METHODS = frozenset({"fullmatch", "match", "search"})
_COLLECTION_NODES = (ast.Tuple, ast.List, ast.Set)


@dataclass(frozen=True)
class HandlerParamException:
    """One handler check the declared schema cannot express, and why.

    ``category`` is the keyword the check would have been, so a stale entry is
    reported against the same axis the detector uses.
    """

    module: str
    function: str
    category: str
    why_schema_cannot: str

    def key(self) -> str:
        return f"{self.module} -> {self.function}"


#: The checks that stay in a handler because no ``input_schema`` can state them.
#: Each entry is one *category* at one site; a second category at the same site
#: needs its own entry, because the reasons differ.
HANDLER_PARAM_EXCEPTIONS: tuple[HandlerParamException, ...] = (
    HandlerParamException(
        module="app/services/agent/tools/spec.py",
        function="require_argument",
        category="minLength",
        why_schema_cannot=(
            "the rule is 'non-blank', not 'non-empty': minLength: 1 accepts a string "
            "of spaces, and the schema vocabulary has no pattern, so \" \" would reach "
            "the domain as a real id"
        ),
    ),
    HandlerParamException(
        module="app/services/agent/tools/activity.py",
        function="_activity_record_external",
        category="pattern",
        why_schema_cannot=(
            "occurredAt is a calendar day and the schema has no pattern keyword; an "
            "enum of every day would be a second calendar, and whether the day exists "
            "is the domain's question, not the gate's"
        ),
    ),
    HandlerParamException(
        module="app/services/agent/tools/artifacts.py",
        function="_artifact_practice_question",
        category="minLength",
        why_schema_cannot=(
            "the rule is 'non-blank after trimming', and minLength: 1 measures the raw "
            "string: a questionId of spaces would pass the gate and then address nothing"
        ),
    ),
    HandlerParamException(
        module="app/services/agent/tools/artifacts.py",
        function="_artifact_practice_question",
        category="maxLength",
        why_schema_cannot=(
            "the bound applies to the trimmed id that gets stored; maxLength would "
            "measure the untrimmed string, which is a different rule wearing the same "
            "name"
        ),
    ),
)


# ---------------------------------------------------------------------------
# Static value flow: which local names hold a tool argument
# ---------------------------------------------------------------------------


def _is_derived(node: ast.expr, names: set[str], depth: int = 0) -> bool:
    """Is ``node`` the payload, or a value taken out of it?"""
    if depth > 4:
        return False
    if isinstance(node, ast.Name):
        return node.id in names
    if isinstance(node, ast.Subscript):
        return _is_derived(node.value, names, depth + 1)
    if isinstance(node, ast.Attribute):
        return _is_derived(node.value, names, depth + 1)
    if isinstance(node, ast.BoolOp):
        return any(_is_derived(value, names, depth + 1) for value in node.values)
    if isinstance(node, ast.IfExp):
        return _is_derived(node.body, names, depth + 1) or _is_derived(
            node.orelse, names, depth + 1
        )
    if isinstance(node, ast.Call):
        function = node.func
        if isinstance(function, ast.Attribute) and function.attr in _VALUE_METHODS:
            return _is_derived(function.value, names, depth + 1)
        if isinstance(function, ast.Name):
            if function.id in _VALUE_CALLS:
                return any(_is_derived(argument, names, depth + 1) for argument in node.args)
            if function.id in _ARGUMENT_HELPERS:
                return bool(node.args) and _is_derived(node.args[0], names, depth + 1)
        return False
    return False


def _tainted(function: ast.AST, initial: set[str]) -> set[str]:
    """Local names assigned from the payload or from another tainted name."""
    names = set(initial)
    assignments = [
        node
        for node in ast.walk(function)
        if isinstance(node, (ast.Assign, ast.AnnAssign)) and node.value is not None
    ]
    for _ in range(4):
        added = False
        for node in assignments:
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            if not _is_derived(node.value, names):
                continue
            for target in targets:
                if isinstance(target, ast.Name) and target.id not in names:
                    names.add(target.id)
                    added = True
        if not added:
            break
    return names


def _containers(function: ast.AST) -> set[str]:
    """Names that hold the whole payload mapping (aliases included)."""
    names = {PAYLOAD} if _has_payload(function) else set()
    for node in ast.walk(function):
        if not isinstance(node, (ast.Assign, ast.AnnAssign)) or node.value is None:
            continue
        if not _is_whole_payload(node.value):
            continue
        targets = node.targets if isinstance(node, ast.Assign) else [node.target]
        names.update(target.id for target in targets if isinstance(target, ast.Name))
    return names


def _has_payload(function: ast.AST) -> bool:
    arguments = getattr(function, "args", None)
    if arguments is None:
        return False
    return any(argument.arg == PAYLOAD for argument in arguments.posonlyargs + arguments.args)


def _is_whole_payload(node: ast.expr) -> bool:
    if isinstance(node, ast.Name):
        return node.id == PAYLOAD
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
        return node.func.id == "dict" and any(
            isinstance(argument, ast.Name) and argument.id == PAYLOAD
            for argument in node.args
        )
    return False


# ---------------------------------------------------------------------------
# Module-level literal tables a check can refer to
# ---------------------------------------------------------------------------


def _module_tables(tree: ast.Module) -> tuple[dict[str, tuple[str, ...]], dict[str, float], set[str]]:
    """Module-level names bound to a string collection, a number, or a regex."""
    strings: dict[str, tuple[str, ...]] = {}
    numbers: dict[str, float] = {}
    patterns: set[str] = set()
    for node in tree.body:
        if not isinstance(node, (ast.Assign, ast.AnnAssign)) or node.value is None:
            continue
        targets = node.targets if isinstance(node, ast.Assign) else [node.target]
        names = [target.id for target in targets if isinstance(target, ast.Name)]
        if not names:
            continue
        literal = _string_collection(node.value)
        if literal is not None:
            for name in names:
                strings[name] = literal
            continue
        if isinstance(node.value, ast.Constant) and _is_number(node.value.value):
            for name in names:
                numbers[name] = float(node.value.value)
            continue
        call = node.value
        if (
            isinstance(call, ast.Call)
            and isinstance(call.func, ast.Name)
            and call.func.id == "frozenset"
            and call.args
        ):
            literal = _string_collection(call.args[0])
            if literal is not None:
                for name in names:
                    strings[name] = literal
                continue
        if (
            isinstance(call, ast.Call)
            and isinstance(call.func, ast.Attribute)
            and call.func.attr == "compile"
        ):
            patterns.update(names)
    return strings, numbers, patterns


def _string_collection(node: ast.expr) -> tuple[str, ...] | None:
    if not isinstance(node, _COLLECTION_NODES):
        return None
    values = [
        element.value
        for element in node.elts
        if isinstance(element, ast.Constant) and isinstance(element.value, str)
    ]
    return tuple(values) if values and len(values) == len(node.elts) else None


def _is_number(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


# ---------------------------------------------------------------------------
# The detector
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Context:
    module: str
    strings: dict[str, tuple[str, ...]]
    numbers: dict[str, float]
    patterns: set[str]


def _raises(body: list[ast.stmt]) -> bool:
    return any(
        isinstance(child, ast.Raise) for statement in body for child in ast.walk(statement)
    )


def _refusals(function: ast.AST) -> list[ast.If]:
    """``if`` statements whose body refuses the call."""
    return [
        node
        for node in ast.walk(function)
        if isinstance(node, ast.If) and _raises(node.body)
    ]


def _description(node: ast.expr) -> str:
    try:
        return ast.unparse(node)
    except AttributeError:  # pragma: no cover - Python < 3.9
        return ast.dump(node)


def detect_handler_param_restatement(root: Path) -> list[Violation]:
    """Handler checks that restate a constraint the declared schema owns."""
    base = root / HANDLERS
    if not base.is_dir():
        return [
            Violation(
                RULE,
                HANDLERS.as_posix(),
                HANDLERS.as_posix(),
                1,
                "the handler directory does not exist, so nothing is being scanned; "
                "update HANDLERS in this gate rather than letting it pass empty",
            )
        ]
    violations: list[Violation] = []
    for path in sorted(base.rglob("*.py")):
        tree = parse(path)
        relative = path.relative_to(root).as_posix()
        strings, numbers, patterns = _module_tables(tree)
        context = Context(relative, strings, numbers, patterns)
        for function in ast.walk(tree):
            if not isinstance(function, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            if not _has_payload(function):
                continue
            values = _tainted(function, {PAYLOAD})
            containers = _containers(function)
            for category, line, expression in _restatements(function, values, containers, context):
                violations.append(
                    Violation(
                        RULE,
                        f"{relative} -> {function.name}",
                        relative,
                        line,
                        f"{function.name} re-states the schema's {category} rule: "
                        f"{expression}; {FIX}",
                    )
                )
    return violations


def _restatements(
    function: ast.AST, values: set[str], containers: set[str], context: Context
) -> list[tuple[str, int, str]]:
    found: list[tuple[str, int, str]] = []
    for refusal in _refusals(function):
        found.extend(_in_test(refusal.test, values, containers, context))
    found.extend(_key_scans(function, values, context))
    return found


def _in_test(
    node: ast.expr, values: set[str], containers: set[str], context: Context
) -> list[tuple[str, int, str]]:
    """Every restatement inside one refusal condition."""
    found: list[tuple[str, int, str]] = []
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
        return _in_test(node.operand, values, containers, context)
    if isinstance(node, ast.BoolOp):
        for value in node.values:
            found.extend(_in_test(value, values, containers, context))
        return found
    if isinstance(node, ast.Name) and node.id in containers:
        found.append(
            (
                "additionalProperties",
                node.lineno,
                f"the call must carry no argument key at all ({node.id})",
            )
        )
        return found
    if isinstance(node, ast.Name) and node.id in values:
        found.append(("minLength", node.lineno, f"the value must not be empty ({node.id})"))
        return found
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
        if node.func.attr in ("strip", "lstrip", "rstrip") and _is_derived(node.func.value, values):
            found.append(("minLength", node.lineno, _description(node)))
            return found
        if node.func.attr in _PATTERN_METHODS and _is_regex(node.func.value, context):
            if any(_is_derived(argument, values) for argument in node.args):
                found.append(("pattern", node.lineno, _description(node)))
                return found
    if isinstance(node, ast.Compare):
        found.extend(_in_compare(node, values, containers, context))
    return found


def _in_compare(
    node: ast.Compare, values: set[str], containers: set[str], context: Context
) -> list[tuple[str, int, str]]:
    found: list[tuple[str, int, str]] = []
    operands = [node.left, *node.comparators]
    pairs = list(zip(node.ops, operands, operands[1:]))
    for operator, left, right in pairs:
        if isinstance(operator, (ast.In, ast.NotIn)):
            category = _membership_category(left, right, values, context)
        elif isinstance(operator, (ast.Lt, ast.LtE, ast.Gt, ast.GtE)):
            category = _bound_category(operator, left, right, values, containers, context)
        elif isinstance(operator, (ast.Eq, ast.NotEq)):
            category = _equality_category(left, right, values, context)
        else:
            category = None
        if category is not None:
            found.append((category, node.lineno, _description(node)))
    return found


def _membership_category(
    left: ast.expr, right: ast.expr, values: set[str], context: Context
) -> str | None:
    if isinstance(left, ast.Constant) and isinstance(left.value, str):
        if _is_derived(right, values):
            return "additionalProperties"
    for candidate, collection in ((left, right), (right, left)):
        if not _is_derived(candidate, values):
            continue
        if _is_string_collection(collection, context):
            return "enum"
    return None


def _bound_category(
    operator: ast.cmpop,
    left: ast.expr,
    right: ast.expr,
    values: set[str],
    containers: set[str],
    context: Context,
) -> str | None:
    """``x > N`` restates ``maximum``; ``x < N`` restates ``minimum``."""
    bound_keyword = "maximum" if isinstance(operator, (ast.Gt, ast.GtE)) else "minimum"
    for candidate, bound in ((left, right), (right, left)):
        if isinstance(candidate, ast.Call) and isinstance(candidate.func, ast.Name):
            if candidate.func.id == "len" and candidate.args:
                argument = candidate.args[0]
                if _is_name_in(argument, containers):
                    return "additionalProperties"
                if _is_derived(argument, values):
                    return "maxLength"
        if _is_derived(candidate, values) and _is_number_bound(bound, context):
            return bound_keyword
    return None


def _equality_category(
    left: ast.expr, right: ast.expr, values: set[str], context: Context
) -> str | None:
    for candidate, other in ((left, right), (right, left)):
        if isinstance(other, ast.Constant) and other.value == "":
            if isinstance(candidate, ast.Call) and isinstance(candidate.func, ast.Attribute):
                if candidate.func.attr == "strip" and _is_derived(candidate.func.value, values):
                    return "minLength"
        if isinstance(other, ast.Constant) and isinstance(other.value, str):
            if _is_derived(candidate, values):
                return "enum"
    return None


def _is_name_in(node: ast.expr, names: set[str]) -> bool:
    return isinstance(node, ast.Name) and node.id in names


def _is_string_collection(node: ast.expr, context: Context) -> bool:
    if _string_collection(node) is not None:
        return True
    return isinstance(node, ast.Name) and node.id in context.strings


def _is_regex(node: ast.expr, context: Context) -> bool:
    """A compiled pattern: ``re.compile(...)`` or a module name bound to one."""
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
        return node.func.attr == "compile"
    return isinstance(node, ast.Name) and node.id in context.patterns


def _is_number_bound(node: ast.expr, context: Context) -> bool:
    if isinstance(node, ast.Constant) and _is_number(node.value):
        return True
    return isinstance(node, ast.Name) and node.id in context.numbers


def _key_scans(function: ast.AST, values: set[str], context: Context) -> list[tuple[str, int, str]]:
    """``unknown = [key for key in patch if key not in KEYS]`` then refuse it.

    The whitelist scan is ``additionalProperties`` written as a set difference:
    ``NOTE_PATCH_KEYS`` was one of the copies #503 deleted.
    """
    refused = {
        refusal.test.id
        for refusal in _refusals(function)
        if isinstance(refusal.test, ast.Name)
    }
    if not refused:
        return []
    found: list[tuple[str, int, str]] = []
    for node in ast.walk(function):
        if not isinstance(node, (ast.Assign, ast.AnnAssign)) or node.value is None:
            continue
        targets = node.targets if isinstance(node, ast.Assign) else [node.target]
        if not any(isinstance(target, ast.Name) and target.id in refused for target in targets):
            continue
        for comprehension in ast.walk(node.value):
            if not isinstance(comprehension, (ast.ListComp, ast.SetComp, ast.GeneratorExp)):
                continue
            for generator in comprehension.generators:
                if not _is_derived(generator.iter, values):
                    continue
                scan = _name_in(generator.ifs, context)
                if scan is not None:
                    found.append(
                        (
                            "additionalProperties",
                            scan.lineno,
                            f"the accepted patch keys are the schema ({_description(scan)})",
                        )
                    )
    return found


def _name_in(nodes: list[ast.expr], context: Context) -> ast.Compare | None:
    for node in nodes:
        for child in ast.walk(node):
            if not isinstance(child, ast.Compare):
                continue
            operands = [child.left, *child.comparators]
            if any(
                isinstance(operator, (ast.In, ast.NotIn))
                and any(_is_string_collection(operand, context) for operand in operands)
                for operator in child.ops
            ):
                return child
    return None


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


def unexpected(
    violations: list[Violation],
    exceptions: tuple[HandlerParamException, ...] = HANDLER_PARAM_EXCEPTIONS,
) -> tuple[list[Violation], list[str]]:
    """New violations, and allowlist entries that no longer match anything."""
    allowed = {exception.key() for exception in exceptions}
    found = {violation.key for violation in violations}
    new = [violation for violation in violations if violation.key not in allowed]
    stale = sorted(allowed - found)
    return new, stale


def test_handlers_do_not_restate_argument_rules() -> None:
    violations = detect_handler_param_restatement(backend_root())
    new, stale = unexpected(violations)
    assert not new, "\n".join(violation.render() for violation in new)
    assert not stale, (
        "HANDLER_PARAM_EXCEPTIONS entries that no longer match a detected check "
        "(delete them, the list can only shrink):\n" + "\n".join(f"  {key}" for key in stale)
    )


def test_the_scan_reaches_the_handler_directory() -> None:
    """An empty scan would make the assertion above trivially true."""
    base = backend_root() / HANDLERS
    assert base.is_dir(), f"{HANDLERS} moved; update the gate instead of letting it pass"
    assert list(base.glob("*.py")), f"{HANDLERS} holds no module to scan"


def _handler_tree(tmp_path: Path, source: str) -> Path:
    """A repository root holding one handler module with ``source``."""
    base = tmp_path / HANDLERS
    base.mkdir(parents=True)
    (base / "demo.py").write_text(source, encoding="utf-8")
    return tmp_path


def _render(root: Path) -> str:
    return "\n".join(
        violation.render() for violation in detect_handler_param_restatement(root)
    )


HEAD = (
    "from typing import Mapping\n"
    "\n"
    "def handler(arguments: Mapping[str, object]) -> str:\n"
    "    title = arguments.get('title')\n"
)


def _line(source: str, needle: str) -> int:
    """The 1-based line of ``needle``, so a test cannot drift out of step."""
    for index, line in enumerate(source.splitlines(), start=1):
        if needle in line:
            return index
    raise AssertionError(f"{needle!r} is not in the synthetic source")


def test_an_argument_the_schema_does_not_declare_is_named(tmp_path: Path) -> None:
    """The acceptance shape: ``if "goalIds" in payload: raise``."""
    source = (
        HEAD
        + "    payload = arguments.get('patch') or {}\n"
        + "    if 'goalIds' in payload:\n"
        + "        raise ValueError('note.create takes no goal links')\n"
        + "    return str(title)\n"
    )
    rendered = _render(_handler_tree(tmp_path, source))

    assert f"demo.py:{_line(source, 'goalIds')}" in rendered, rendered
    assert "additionalProperties" in rendered, rendered
    assert "input_schema" in rendered, rendered


def test_a_call_that_must_carry_no_argument_is_named(tmp_path: Path) -> None:
    """``if arguments:`` is ``additionalProperties: false`` written by hand."""
    source = (
        "from typing import Mapping\n"
        "\n"
        "def handler(arguments: Mapping[str, object]) -> str:\n"
        "    if arguments:\n"
        "        raise ValueError('this tool takes no arguments')\n"
        "    return 'ok'\n"
    )
    rendered = _render(_handler_tree(tmp_path, source))

    assert f"demo.py:{_line(source, 'if arguments:')}" in rendered, rendered
    assert "additionalProperties" in rendered, rendered


def test_a_patch_key_whitelist_scan_is_named(tmp_path: Path) -> None:
    """The ``NOTE_PATCH_KEYS`` form #503 deleted."""
    source = (
        "from typing import Mapping\n"
        "\n"
        "NOTE_PATCH_KEYS = ('title', 'body')\n"
        "\n"
        "def handler(arguments: Mapping[str, object]) -> str:\n"
        "    patch = arguments.get('patch') or {}\n"
        "    unknown = sorted(str(key) for key in patch if key not in NOTE_PATCH_KEYS)\n"
        "    if unknown:\n"
        "        raise ValueError('unsupported key')\n"
        "    return 'ok'\n"
    )
    rendered = _render(_handler_tree(tmp_path, source))

    assert f"demo.py:{_line(source, 'NOTE_PATCH_KEYS)')}" in rendered, rendered
    assert "additionalProperties" in rendered, rendered


def test_an_enum_restatement_is_named(tmp_path: Path) -> None:
    source = (
        HEAD
        + "    kind = arguments.get('kind')\n"
        + "    if kind not in ('openui', 'lesson'):\n"
        + "        raise ValueError('unknown kind')\n"
        + "    return str(title)\n"
    )
    rendered = _render(_handler_tree(tmp_path, source))

    assert f"demo.py:{_line(source, 'not in (')}" in rendered, rendered
    assert "re-states the schema's enum rule" in rendered, rendered


def test_a_numeric_bound_restatement_is_named(tmp_path: Path) -> None:
    source = (
        "from typing import Mapping\n"
        "\n"
        "MAX_TOP_K = 50\n"
        "\n"
        "def handler(arguments: Mapping[str, object]) -> str:\n"
        "    top_k = arguments.get('topK') or 5\n"
        "    if top_k > MAX_TOP_K:\n"
        "        raise ValueError('too many results')\n"
        "    return str(top_k)\n"
    )
    rendered = _render(_handler_tree(tmp_path, source))

    assert f"demo.py:{_line(source, '> MAX_TOP_K')}" in rendered, rendered
    assert "maximum" in rendered, rendered


def test_a_length_restatement_is_named(tmp_path: Path) -> None:
    source = (
        HEAD
        + "    if len(str(title)) > 200:\n"
        + "        raise ValueError('title too long')\n"
        + "    return str(title)\n"
    )
    rendered = _render(_handler_tree(tmp_path, source))

    assert f"demo.py:{_line(source, 'len(str(title))')}" in rendered, rendered
    assert "maxLength" in rendered, rendered


def test_a_pattern_restatement_is_named(tmp_path: Path) -> None:
    source = (
        "import re\n"
        "from typing import Mapping\n"
        "\n"
        "DAY = re.compile(r'[0-9]{4}-[0-9]{2}-[0-9]{2}')\n"
        "\n"
        "def handler(arguments: Mapping[str, object]) -> str:\n"
        "    day = arguments.get('occurredAt')\n"
        "    if not DAY.fullmatch(str(day)):\n"
        "        raise ValueError('not a calendar day')\n"
        "    return str(day)\n"
    )
    rendered = _render(_handler_tree(tmp_path, source))

    assert f"demo.py:{_line(source, 'DAY.fullmatch')}" in rendered, rendered
    assert "pattern" in rendered, rendered


def test_normalizing_the_arguments_is_not_a_restatement(tmp_path: Path) -> None:
    """Translating old field names and defaulting a value copy nothing."""
    source = (
        "from typing import Mapping\n"
        "\n"
        "def handler(arguments: Mapping[str, object]) -> str:\n"
        "    payload = dict(arguments)\n"
        "    blocks = payload.get('blocks') or []\n"
        "    for index, entry in enumerate(blocks, start=1):\n"
        "        if not isinstance(entry.get('id'), str) or not str(entry.get('id')).strip():\n"
        "            entry['id'] = f'el_{index}'\n"
        "        if entry.get('step') is None:\n"
        "            entry['step'] = 1\n"
        "    return str(len(blocks))\n"
    )

    assert _render(_handler_tree(tmp_path, source)) == ""


def test_an_allowlisted_check_is_the_only_kind_that_passes() -> None:
    allowed = HandlerParamException(
        module=(HANDLERS / "demo.py").as_posix(),
        function="handler",
        category="minLength",
        why_schema_cannot="in this synthetic tree, minLength measures the raw string",
    )
    violation = Violation(
        RULE, f"{(HANDLERS / 'demo.py').as_posix()} -> handler", "demo.py", 5, "x"
    )

    assert unexpected([violation], (allowed,)) == ([], [])
    new, stale = unexpected([violation], ())
    assert new and not stale


def test_an_allowlist_entry_that_no_longer_matches_fails() -> None:
    """The allowlist can only shrink: a deleted check must delete its entry."""
    stale_entry = HandlerParamException(
        module=(HANDLERS / "gone.py").as_posix(),
        function="handler",
        category="enum",
        why_schema_cannot="nothing else matches this",
    )

    new, stale = unexpected([], (stale_entry,))

    assert not new
    assert stale == [f"{(HANDLERS / 'gone.py').as_posix()} -> handler"]
