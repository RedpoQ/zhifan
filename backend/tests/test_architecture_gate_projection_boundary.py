"""Architecture Gate: a projection consumer never stitches its own structure.

`app/services/learning_workspace_projection.py` (#1160) is the one read-only
owner of what a workspace *is*: identity and revision, focus question, candidate
concepts and relations, the Objective / Activity / Evidence overlay, the record
summary. Its consumers are the sidebar summary (#1156), the Concept Map (#1158)
and the Agent context (#1161). Each of them may only *present* that projection.

The regression this rule exists for is the one that keeps coming back: a
consumer that finds the projection inconvenient and rebuilds a piece of it from
what happens to be at hand. The sidebar has the study thread's material units, so
`unit.keyPoints` is right there to turn into "learning nodes"; the Concept Map has
the same units, so `keyPoints` can be promoted into formal Concepts; the Agent has
direct access to the candidate and overlay owners, so it can read "just the
concepts" without the workspace revision they belong to. Each of those works
locally and produces a second, unrevisioned copy of the learning structure — one
that no longer agrees with the projection the user saw, and that the learner
reads as fact.

Two rules, each with its own scope:

* ``PROJECTION-CONSUMER-STRUCTURE`` — a frontend module that consumes the unified
  projection must not read source-material structure fields (``keyPoints``,
  ``difficulties``) or import the material API type to build its own nodes, and
  neither may any module on the Concept Map surface. Consumers are discovered by
  referencing ``LearningWorkspaceProjection``; the declaration below makes a
  rename or a dropped consumer a deliberate edit instead of a silent escape.
* ``PROJECTION-AGENT-BYPASS`` — no module under ``app/services/agent`` may reach
  the candidate / overlay / workspace read owners directly, or read the same
  source-material structure fields. The one bridge is
  ``agent/workspace_projection_context.py``, and it reaches the projection the
  way every reader must: ``read_learning_workspace_projection``.

Static limits, which this gate does not cover and must not be described as
covering: structure assembled after a further indirection (a helper that returns
`(unit as unknown as { keyPoints: string[] }).keyPoints`), fields read through a
spread or a computed key (``unit[field]``), and structure that never mentions the
source field by name because it was mapped earlier in another module. Scope is
decided by the declarations in this file, so a new consumer that is not declared
fails the equality test rather than running ungoverned.
"""

from __future__ import annotations

import ast
import re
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

RULE_CONSUMER = "PROJECTION-CONSUMER-STRUCTURE"
RULE_AGENT = "PROJECTION-AGENT-BYPASS"

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
FRONTEND_PREFIX = "frontend/src"
CONCEPT_MAP_PREFIXES = (
    "frontend/src/pages/ConceptMapPage.tsx",
    "frontend/src/components/study-thread/concept-map/",
)
FRONTEND_SUFFIXES = frozenset({".ts", ".tsx"})
PROJECTION_TYPE = "LearningWorkspaceProjection"
AGENT_PACKAGE = Path("app") / "services" / "agent"

CONSUMER_FIX = (
    "derive it from the unified LearningWorkspaceProjection "
    "(app/services/learning_workspace_projection.py, #1160): read the projection, "
    "do not rebuild learning structure from the material the consumer happens to hold"
)
AGENT_FIX = (
    "read the unified projection through "
    "app.services.learning_workspace_projection.read_learning_workspace_projection "
    "via agent/workspace_projection_context.resolve_for_thread (#1160/#1161)"
)

#: Source-material fields that describe the *document*, not the learning structure.
#: A chapter anchor is a locator; its key points are reading support, not Concepts.
SOURCE_STRUCTURE_TERMS = {
    "keyPoints": "reads the material unit's keyPoints",
    "difficulties": "reads the material unit's difficulties",
    "LearningUnitResponse": "imports the material API type",
}

#: Frontend modules that consume the unified projection, by repository path.
#:
#: Discovery is by reference to ``LearningWorkspaceProjection``, so this set has to
#: name what discovery finds. Both directions fail: an undeclared consumer would run
#: ungoverned, and a declaration that no longer exists means the rule now governs
#: nothing (someone renamed the reader, or stopped consuming the projection).
DECLARED_CONSUMERS = {
    # The transport contract itself: it declares the type and the reader. It is a
    # consumer of the domain owner's shape, and it must not stitch structure either.
    "frontend/src/lib/clients/study-threads.ts",
    "frontend/src/lib/study-thread/sidebar-workspace-summary.ts",
    "frontend/src/components/layout/SidebarWorkspaceSummary.tsx",
    "frontend/src/pages/ConceptMapPage.tsx",
}

#: Backend owners an Agent module must not reach on its own. Reading either of these
#: skips the workspace revision binding the projection applies, which is how a run
#: ends up describing a workspace version the user never previewed.
AGENT_BYPASS_TARGETS = frozenset(
    {
        "concept_candidate_projection",
        "concept_overlay_projection",
        "learning_workspace_service",
        "build_concept_candidate_projection",
        "build_concept_overlay_projection",
        "read_workspace_concept_candidates",
        "read_workspace_concept_overlays",
    }
)
AGENT_STRUCTURE_KEYS = frozenset({"keyPoints", "key_points", "difficulties"})

_TS_LINE_COMMENT = re.compile(r"//[^\n]*")
_TS_BLOCK_COMMENT = re.compile(r"/\*.*?\*/", re.DOTALL)


def _blank(match: re.Match[str]) -> str:
    """Replace a comment with spaces so line numbers stay stable."""
    return "".join("\n" if char == "\n" else " " for char in match.group(0))


def strip_frontend_comments(text: str) -> str:
    """Frontend source without comments: a docstring may name what the rule forbids."""
    return _TS_LINE_COMMENT.sub(_blank, _TS_BLOCK_COMMENT.sub(_blank, text))


def _term_pattern(term: str) -> re.Pattern[str]:
    return re.compile(rf"\b{re.escape(term)}\b")


def _frontend_module_paths(root: Path) -> list[tuple[str, Path]]:
    """Every non-test frontend module, by repository-relative path."""
    base = root / FRONTEND_PREFIX
    if not base.is_dir():
        return []
    return [
        (path.relative_to(root).as_posix(), path)
        for path in sorted(base.rglob("*"))
        if path.is_file()
        and path.suffix in FRONTEND_SUFFIXES
        and not _is_test_module(path)
    ]


def _is_test_module(path: Path) -> bool:
    return ".test." in path.name or ".spec." in path.name


def discovered_consumers(root: Path) -> dict[str, str]:
    """Frontend modules that reference the unified projection, with their source."""
    found: dict[str, str] = {}
    for relative, path in _frontend_module_paths(root):
        source = strip_frontend_comments(path.read_text(encoding="utf-8"))
        if _term_pattern(PROJECTION_TYPE).search(source):
            found[relative] = source
    return found


def _governed_frontend_modules(root: Path) -> dict[str, str]:
    """Consumers plus the Concept Map surface, by repository-relative path."""
    governed = dict(discovered_consumers(root))
    for relative, path in _frontend_module_paths(root):
        if relative.startswith(CONCEPT_MAP_PREFIXES) and relative not in governed:
            governed[relative] = strip_frontend_comments(
                path.read_text(encoding="utf-8")
            )
    return governed


def detect_consumer_source_structure(root: Path) -> list[Violation]:
    """Sidebar / Concept Map modules that build structure from material fields.

    ``root`` is the repository root, as for G9: the rule spans frontend sources.
    """
    violations: list[Violation] = []
    seen: dict[str, int] = {}
    for relative, source in sorted(_governed_frontend_modules(root).items()):
        concept_map = relative.startswith(CONCEPT_MAP_PREFIXES)
        for line, text in enumerate(source.splitlines(), 1):
            for term, action in SOURCE_STRUCTURE_TERMS.items():
                if not _term_pattern(term).search(text):
                    continue
                surface = "Concept Map" if concept_map else "projection consumer"
                violations.append(
                    Violation(
                        rule=RULE_CONSUMER,
                        key=_key(f"{relative}:{term}", seen),
                        path=relative,
                        line=line,
                        detail=(
                            f"{relative}:{line} {action} ({term}) while building the "
                            f"{surface}; {CONSUMER_FIX}"
                        ),
                    )
                )
    return violations


def _key(base: str, seen: dict[str, int]) -> str:
    """Bare for the first site, ``#2``/``#3`` for later ones (gate key convention)."""
    count = seen.get(base, 0) + 1
    seen[base] = count
    return base if count == 1 else f"{base}#{count}"


def _agent_modules(root: Path) -> list[tuple[str, Path]]:
    """``(repository-relative path, path)`` for every module in the agent package."""
    found: list[tuple[str, Path]] = []
    for _module, path in iter_modules(root):
        relative = path.relative_to(root)
        if relative.is_relative_to(AGENT_PACKAGE):
            found.append(((Path("backend") / relative).as_posix(), path))
    return found


def _forbidden_import_sites(tree: ast.Module) -> list[tuple[int, str]]:
    """``(line, forbidden target)`` for every import that skips the unified projection.

    One statement reports its most specific target: the named symbol when the
    import names one, otherwise the module it comes from. ``from app.services import
    concept_candidate_projection`` is one bypass, not two.
    """
    sites: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                forbidden = _forbidden_target(alias.name)
                if forbidden is not None:
                    sites.append((node.lineno, forbidden))
        elif isinstance(node, ast.ImportFrom):
            named = [
                forbidden
                for forbidden in (_forbidden_target(alias.name) for alias in node.names)
                if forbidden is not None
            ]
            if named:
                sites.extend((node.lineno, forbidden) for forbidden in named)
                continue
            forbidden = _forbidden_target(node.module or "")
            if forbidden is not None:
                sites.append((node.lineno, forbidden))
    return sites


def _forbidden_target(target: str) -> str | None:
    for candidate in (target, *_split_dotted(target)):
        if candidate in AGENT_BYPASS_TARGETS:
            return candidate
    return None


def _split_dotted(target: str) -> list[str]:
    return target.split(".")


def detect_agent_projection_bypass(root: Path) -> list[Violation]:
    """Agent modules that read learning structure without the unified projection.

    ``root`` is the directory that contains ``app`` (``backend/``).
    """
    violations: list[Violation] = []
    seen: dict[str, int] = {}
    for relative, path in _agent_modules(root):
        tree = parse(path)
        for line, forbidden in _forbidden_import_sites(tree):
            violations.append(
                Violation(
                    rule=RULE_AGENT,
                    key=_key(f"{relative}:{forbidden}", seen),
                    path=relative,
                    line=line,
                    detail=(
                        f"{relative}:{line} imports {forbidden} instead of the unified "
                        f"projection; {AGENT_FIX}"
                    ),
                )
            )
        for node in ast.walk(tree):
            if not isinstance(node, ast.Constant) or not isinstance(node.value, str):
                continue
            if node.value not in AGENT_STRUCTURE_KEYS:
                continue
            violations.append(
                Violation(
                    rule=RULE_AGENT,
                    key=_key(f"{relative}:{node.value}", seen),
                    path=relative,
                    line=node.lineno,
                    detail=(
                        f"{relative}:{node.lineno} reads source-material field "
                        f"{node.value!r} to build learning structure; {AGENT_FIX}"
                    ),
                )
            )
    return sorted(violations, key=lambda item: (item.path, item.line))


def test_real_repository_consumers_take_structure_from_the_projection() -> None:
    violations = detect_consumer_source_structure(REPOSITORY_ROOT)

    assert load_baseline()[RULE_CONSUMER] == {}
    assert_no_unexpected(RULE_CONSUMER, violations, load_baseline())
    assert violations == []


def test_real_repository_agent_does_not_bypass_the_projection() -> None:
    violations = detect_agent_projection_bypass(backend_root())

    assert load_baseline()[RULE_AGENT] == {}
    assert_no_unexpected(RULE_AGENT, violations, load_baseline())
    assert violations == []


def test_the_governed_consumers_are_exactly_the_declared_ones() -> None:
    """Discovery has to find what the declaration names, in both directions."""
    discovered = set(discovered_consumers(REPOSITORY_ROOT))

    assert discovered == DECLARED_CONSUMERS, (
        "unified projection consumers changed. Discovered "
        f"{sorted(discovered)}, declared {sorted(DECLARED_CONSUMERS)}. Update "
        "DECLARED_CONSUMERS in the same change: it is what keeps this rule from "
        "going vacuous when a consumer is renamed or stops reading the projection."
    )


def test_the_agent_bridge_still_reads_the_projection_owner() -> None:
    """The bridge proves itself: it must read the owner, not re-derive structure."""
    bridge = (
        backend_root() / AGENT_PACKAGE / "workspace_projection_context.py"
    ).read_text(encoding="utf-8")

    assert "read_learning_workspace_projection" in bridge
    for owner in AGENT_BYPASS_TARGETS:
        assert owner not in bridge, f"the bridge must not reach {owner} directly"


# ---------------------------------------------------------------------------
# Synthetic trees: negative tests (a gate without one is not a gate)
# ---------------------------------------------------------------------------


def _repo_tree(tmp_path: Path, files: dict[str, str]) -> Path:
    root = tmp_path / "repo"
    for relative, source in files.items():
        target = root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(source, encoding="utf-8", newline="\n")
    return root


SIDEBAR_SUMMARY = "frontend/src/lib/study-thread/sidebar-workspace-summary.ts"
CONCEPT_MAP_CANVAS = (
    "frontend/src/components/study-thread/concept-map/ConceptMapCanvas.tsx"
)
CONCEPT_MAP_PAGE = "frontend/src/pages/ConceptMapPage.tsx"
AGENT_CONTEXT = "backend/app/services/agent/learning_context.py"
AGENT_PROMPT = "backend/app/services/agent/prompt.py"
AGENT_TEACHING = "backend/app/services/agent/adaptive_teaching.py"


def _consumer_source(body: str) -> str:
    return (
        "import type { LearningWorkspaceProjection } from "
        "'@/lib/clients/study-threads'\n"
        "\n"
        "export function buildSidebarWorkspaceSummary(\n"
        "  projection: LearningWorkspaceProjection,\n"
        f"): string {{\n{body}\n}}\n"
    )


def test_a_sidebar_summary_stitching_key_points_is_named(tmp_path: Path) -> None:
    root = _repo_tree(
        tmp_path,
        {
            SIDEBAR_SUMMARY: _consumer_source(
                "  const nodes = projection.workspace.mounts.learningUnits\n"
                "    .flatMap((unit) => unit.keyPoints.map((point) => ({\n"
                "      label: point,\n"
                "    })))\n"
                "  return String(nodes.length)",
            )
        },
    )

    violations = detect_consumer_source_structure(root)

    assert [violation.key for violation in violations] == [
        "frontend/src/lib/study-thread/sidebar-workspace-summary.ts:keyPoints"
    ], violations
    assert (
        violations[0].path
        == "frontend/src/lib/study-thread/sidebar-workspace-summary.ts"
    )
    assert violations[0].line == 7
    assert "keyPoints" in violations[0].detail
    assert CONSUMER_FIX in violations[0].detail


def test_a_concept_map_building_formal_concepts_from_key_points_is_named(
    tmp_path: Path,
) -> None:
    root = _repo_tree(
        tmp_path,
        {
            "frontend/src/components/study-thread/concept-map/ConceptMapCanvas.tsx": (
                "export function conceptsFrom(units: LearningUnit[]) {\n"
                "  return units.flatMap((unit) => unit.keyPoints)\n"
                "}\n"
            )
        },
    )

    violations = detect_consumer_source_structure(root)

    assert [violation.key for violation in violations] == [
        "frontend/src/components/study-thread/concept-map/ConceptMapCanvas.tsx:keyPoints"
    ], violations
    assert violations[0].line == 2
    assert "Concept Map" in violations[0].detail
    assert CONSUMER_FIX in violations[0].detail


def test_a_concept_map_importing_the_material_api_type_is_named(tmp_path: Path) -> None:
    root = _repo_tree(
        tmp_path,
        {
            "frontend/src/pages/ConceptMapPage.tsx": (
                "import type { LearningUnitResponse } from '@/lib/api-types'\n"
                "\n"
                "export const page = (unit) => unit.title\n"
            )
        },
    )

    violations = detect_consumer_source_structure(root)

    assert [violation.key for violation in violations] == [
        "frontend/src/pages/ConceptMapPage.tsx:LearningUnitResponse"
    ], violations
    assert violations[0].line == 1


def test_the_same_field_outside_a_projection_consumer_is_out_of_scope(
    tmp_path: Path,
) -> None:
    """Reading the document's key points while reading the document is not a bypass."""
    root = _repo_tree(
        tmp_path,
        {
            "frontend/src/pages/AnalysisPage.tsx": (
                "import type { LearningUnitResponse } from '@/lib/api-types'\n"
                "\n"
                "export const points = (unit: LearningUnitResponse) => unit.keyPoints\n"
            )
        },
    )

    assert detect_consumer_source_structure(root) == []


def test_a_comment_naming_the_forbidden_field_is_not_a_violation(
    tmp_path: Path,
) -> None:
    """The sidebar summary documents the rule; documenting it must stay legal."""
    root = _repo_tree(
        tmp_path,
        {
            "frontend/src/lib/study-thread/sidebar-workspace-summary.ts": (
                "/**\n"
                " * 不从资料单元的 keyPoints / difficulties 自行拼学习结构。\n"
                " */\n" + _consumer_source("  return projection.stamp")
            )
        },
    )

    assert detect_consumer_source_structure(root) == []


def _agent_module(body: str) -> str:
    return "from __future__ import annotations\n\n" + body


def _backend_tree(tmp_path: Path, files: dict[str, str]) -> Path:
    root = tmp_path / "backend"
    for relative, source in files.items():
        target = root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(source, encoding="utf-8", newline="\n")
    return root


def test_an_agent_module_reading_the_candidate_owner_is_named(tmp_path: Path) -> None:
    root = _backend_tree(
        tmp_path,
        {
            "app/services/agent/learning_context.py": _agent_module(
                "from app.services import concept_candidate_projection\n"
                "\n"
                "def concepts(thread_id: str):\n"
                "    return "
                "concept_candidate_projection.build_concept_candidate_projection\n"
            )
        },
    )

    violations = detect_agent_projection_bypass(root)

    assert [violation.key for violation in violations] == [
        "backend/app/services/agent/learning_context.py:concept_candidate_projection"
    ], violations
    assert violations[0].line == 3
    assert violations[0].path == AGENT_CONTEXT
    assert AGENT_FIX in violations[0].detail


def test_an_agent_module_reading_the_overlay_reader_is_named(tmp_path: Path) -> None:
    root = _backend_tree(
        tmp_path,
        {
            "app/services/agent/prompt.py": _agent_module(
                "from app.services.learning_workspace_service import (\n"
                "    read_workspace_concept_overlays,\n"
                ")\n"
                "\n"
                "def overlays(thread_id: str, *, db_path: str):\n"
                "    return read_workspace_concept_overlays(\n"
                "        thread_id, db_path=db_path\n"
                "    )\n"
            )
        },
    )

    keys = [violation.key for violation in detect_agent_projection_bypass(root)]

    assert keys == [
        "backend/app/services/agent/prompt.py:read_workspace_concept_overlays"
    ], keys


def test_an_agent_module_promoting_key_points_to_structure_is_named(
    tmp_path: Path,
) -> None:
    root = _backend_tree(
        tmp_path,
        {
            "app/services/agent/learning_context.py": _agent_module(
                "def material_concepts(unit: dict):\n"
                "    return [{'label': point} for point in unit.get('keyPoints', [])]\n"
            )
        },
    )

    violations = detect_agent_projection_bypass(root)

    assert [violation.key for violation in violations] == [
        "backend/app/services/agent/learning_context.py:keyPoints"
    ], violations
    assert violations[0].line == 4


def test_the_bridge_reading_the_projection_owner_is_not_a_violation(
    tmp_path: Path,
) -> None:
    root = _backend_tree(
        tmp_path,
        {
            "app/services/agent/workspace_projection_context.py": _agent_module(
                "def _read_projection(thread_id: str, *, db_path: str):\n"
                "    from app.services import learning_workspace_projection\n"
                "\n"
                "    return "
                "learning_workspace_projection.read_learning_workspace_projection(\n"
                "        thread_id, db_path=db_path\n"
                "    )\n"
            )
        },
    )

    assert detect_agent_projection_bypass(root) == []


def test_the_bypass_rule_does_not_apply_outside_the_agent_package(
    tmp_path: Path,
) -> None:
    """The API edge and the projector itself legitimately name these owners."""
    root = _backend_tree(
        tmp_path,
        {
            "app/api/study_threads.py": _agent_module(
                "from app.services import learning_workspace_service\n"
                "\n"
                "def candidates(thread_id: str, *, db_path: str):\n"
                "    return "
                "learning_workspace_service.read_workspace_concept_candidates(\n"
                "        thread_id, db_path=db_path\n"
                "    )\n"
            )
        },
    )

    assert detect_agent_projection_bypass(root) == []


@pytest.mark.parametrize("rule", [RULE_CONSUMER, RULE_AGENT])
def test_every_violation_names_a_file_a_line_a_symbol_and_a_fix(
    tmp_path: Path, rule: str
) -> None:
    """Criterion: a failure must say where the bypass is and what to do about it."""
    if rule == RULE_CONSUMER:
        root = _repo_tree(
            tmp_path,
            {
                "frontend/src/lib/study-thread/sidebar-workspace-summary.ts": (
                    _consumer_source("  return projection.workspace.keyPoints.join()")
                )
            },
        )
        violations = detect_consumer_source_structure(root)
    else:
        root = _backend_tree(
            tmp_path,
            {
                "app/services/agent/adaptive_teaching.py": _agent_module(
                    "from app.services import concept_overlay_projection\n"
                )
            },
        )
        violations = detect_agent_projection_bypass(root)

    assert violations, "the fixture must produce a violation"
    violation = violations[0]
    assert violation.path.endswith(
        "sidebar-workspace-summary.ts"
        if rule == RULE_CONSUMER
        else "agent/adaptive_teaching.py"
    )
    assert violation.line >= 1
    assert violation.rule == rule
    assert (
        "keyPoints" in violation.detail
        or "concept_overlay_projection" in violation.detail
    )
    assert (CONSUMER_FIX if rule == RULE_CONSUMER else AGENT_FIX) in violation.detail
