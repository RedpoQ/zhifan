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
that no longer agrees with the projection the user saw.

Two rules, each with its own scope:

* ``PROJECTION-CONSUMER-STRUCTURE`` — the surfaces that present a workspace must
  not build learning structure out of source-material fields. Four surfaces are
  governed, each with the terms it may not read:

  - **unified projection consumer** (discovered by referencing
    ``LearningWorkspaceProjection``): no ``keyPoints`` / ``difficulties`` and no
    material API type;
  - **sidebar learning summary** (``components/layout/`` and
    ``lib/study-thread/``): no ``keyPoints`` / ``difficulties``. The material API
    type stays legal here: `SidebarThreadsSection.tsx` lists the document's own
    chapters, which is material display, not learning structure;
  - **Concept Map projection view** (``pages/ConceptMapPage.tsx`` and
    ``components/study-thread/concept-map/``): no ``keyPoints`` /
    ``difficulties`` and no material API type — everything comes from the
    projection;
  - **legacy material knowledge map** (``components/study-thread/knowledge-map/``):
    no ``keyPoints`` / ``difficulties``. It predates the projection and still
    builds ``kind: 'concept'`` nodes from unit key points; that is registered as
    debt in ``architecture_baseline.json`` (it may shrink, never grow).

  The discovered consumer set is declared twice: ``DECLARED_CONSUMERS`` must equal
  what discovery finds, so a rename or a dropped consumer is a deliberate edit
  instead of a silent escape.
* ``PROJECTION-AGENT-BYPASS`` — no module under ``app/services/agent`` may reach
  the candidate / overlay / workspace read owners as an import, or read the
  source-material structure fields. The one bridge is
  ``agent/workspace_projection_context.py``, and it must actually *call*
  ``read_learning_workspace_projection`` (checked through the AST, so a comment
  that merely names it proves nothing and a comment that names a forbidden owner
  cannot fail the gate).

Static limits: structure assembled after a further indirection (a helper that
returns ``(unit as unknown as { keyPoints: string[] }).keyPoints``), fields read
through a computed key (``unit[field]``), and a value renamed in another module
before it is consumed are all invisible here. Frontend matching is a word-boundary
text scan with comments removed; string literals are kept, so a URL or a message
cannot swallow the code after it on the same line. The governed surfaces and the
consumer declaration are what keep the rule from going quiet: an undeclared
consumer fails the equality test, and a new file under a governed prefix is
covered without being listed.
"""

from __future__ import annotations

import ast
import re
from dataclasses import dataclass
from pathlib import Path

import pytest

from tests.architecture_gate_support import (
    Violation,
    assert_no_unexpected,
    backend_root,
    iter_modules,
    load_baseline,
    parse,
    string_constants,
)

RULE_CONSUMER = "PROJECTION-CONSUMER-STRUCTURE"
RULE_AGENT = "PROJECTION-AGENT-BYPASS"

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
FRONTEND_PREFIX = "frontend/src"
FRONTEND_SUFFIXES = frozenset({".ts", ".tsx"})
PROJECTION_TYPE = "LearningWorkspaceProjection"
AGENT_PACKAGE = Path("app") / "services" / "agent"
BRIDGE_MODULE = "app/services/agent/workspace_projection_context.py"
PROJECTION_READER = "read_learning_workspace_projection"

CONSUMER_FIX = (
    "derive it from the unified LearningWorkspaceProjection "
    "(app/services/learning_workspace_projection.py, #1160): read the projection, "
    "do not rebuild learning structure from the material the surface happens to hold"
)
AGENT_FIX = (
    "read the unified projection through "
    "app.services.learning_workspace_projection.read_learning_workspace_projection "
    "via agent/workspace_projection_context.resolve_for_thread (#1160/#1161)"
)

#: Source-material fields that describe the *document*, not the learning structure.
#: A chapter anchor is a locator; its key points are reading support, not Concepts.
STRUCTURE_TERMS = frozenset({"keyPoints", "difficulties"})
#: The material API type is a bypass only where the surface must see nothing but
#: the projection. Material *display* (the sidebar chapter list) may keep it.
MATERIAL_TYPE_TERM = "LearningUnitResponse"
MATERIAL_TERMS = STRUCTURE_TERMS | {MATERIAL_TYPE_TERM}
TERM_ACTIONS = {
    "keyPoints": "reads the material unit's keyPoints",
    "difficulties": "reads the material unit's difficulties",
    MATERIAL_TYPE_TERM: "imports the material API type",
}

SIDEBAR_PREFIXES = (
    "frontend/src/components/layout/",
    "frontend/src/lib/study-thread/",
)
CONCEPT_MAP_PROJECTION_PREFIXES = (
    "frontend/src/pages/ConceptMapPage.tsx",
    "frontend/src/components/study-thread/concept-map/",
)
CONCEPT_MAP_LEGACY_PREFIXES = ("frontend/src/components/study-thread/knowledge-map/",)
#: Every Concept Map surface. The legacy knowledge map is part of it: it draws
#: concepts, it just predates the projection.
CONCEPT_MAP_PREFIXES = CONCEPT_MAP_PROJECTION_PREFIXES + CONCEPT_MAP_LEGACY_PREFIXES
CONSUMER_SURFACE = "unified projection consumer"


@dataclass(frozen=True)
class Surface:
    """One governed surface: a prefix set (empty for discovery) and its terms."""

    name: str
    prefixes: tuple[str, ...]
    terms: frozenset[str]


GOVERNED_SURFACES = (
    Surface(CONSUMER_SURFACE, (), MATERIAL_TERMS),
    Surface("sidebar learning summary", SIDEBAR_PREFIXES, STRUCTURE_TERMS),
    Surface(
        "Concept Map projection view", CONCEPT_MAP_PROJECTION_PREFIXES, MATERIAL_TERMS
    ),
    Surface(
        "legacy material knowledge map", CONCEPT_MAP_LEGACY_PREFIXES, STRUCTURE_TERMS
    ),
)

#: Frontend modules that consume the unified projection, by repository path.
#:
#: Discovery is by reference to ``LearningWorkspaceProjection``, so this set has to
#: name what discovery finds. Both directions fail: an undeclared consumer would run
#: ungoverned, and a declaration that no longer exists means the rule now governs
#: nothing (someone renamed the reader, or stopped consuming the projection).
DECLARED_CONSUMERS = {
    # The transport contract itself: it declares the type and the reader.
    "frontend/src/lib/clients/study-threads.ts",
    "frontend/src/lib/study-thread/sidebar-workspace-summary.ts",
    "frontend/src/components/layout/SidebarWorkspaceSummary.tsx",
    "frontend/src/pages/ConceptMapPage.tsx",
}

#: The registered debt of the consumer rule: the legacy knowledge map still turns
#: material key points into ``kind: 'concept'`` nodes. Keys are ``path:term`` so a
#: line move does not churn the entry; a second site in the same file appends ``#2``.
KNOWLEDGE_MAP_DEBT = "legacy material knowledge map, migrate to unified projection"
DECLARED_CONSUMER_DEBT = {
    "frontend/src/components/study-thread/knowledge-map/map-layout.ts:keyPoints": (
        KNOWLEDGE_MAP_DEBT
    ),
    "frontend/src/components/study-thread/knowledge-map/map-layout.ts:difficulties": (
        KNOWLEDGE_MAP_DEBT
    ),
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


def strip_frontend_comments(text: str) -> str:
    """Remove comments while keeping string literals and line numbers.

    A naive ``//``-to-end-of-line strip cuts a line after a URL
    (``const u = 'https://x'; unit.keyPoints``) and hides real code. This walks the
    source instead: inside a quoted string nothing is a comment, and every removed
    character is replaced by a space so reported lines still match the file.
    """
    kept: list[str] = []
    index = 0
    length = len(text)
    while index < length:
        char = text[index]
        following = text[index + 1] if index + 1 < length else ""
        if char in "'\"`":
            quote = char
            kept.append(char)
            index += 1
            while index < length:
                current = text[index]
                kept.append(current)
                if current == "\\" and index + 1 < length:
                    kept.append(text[index + 1])
                    index += 2
                    continue
                index += 1
                if current == quote:
                    break
            continue
        if char == "/" and following == "/":
            while index < length and text[index] != "\n":
                kept.append(" ")
                index += 1
            continue
        if char == "/" and following == "*":
            kept.append("  ")
            index += 2
            while index < length and not (
                text[index] == "*" and index + 1 < length and text[index + 1] == "/"
            ):
                kept.append("\n" if text[index] == "\n" else " ")
                index += 1
            kept.append("  ")
            index += 2
            continue
        kept.append(char)
        index += 1
    return "".join(kept)


def _term_pattern(term: str) -> re.Pattern[str]:
    return re.compile(rf"\b{re.escape(term)}\b")


def _key(base: str, seen: dict[str, int]) -> str:
    """Bare for the first site, ``#2``/``#3`` for later ones (gate key convention)."""
    count = seen.get(base, 0) + 1
    seen[base] = count
    return base if count == 1 else f"{base}#{count}"


def _is_test_module(path: Path) -> bool:
    return ".test." in path.name or ".spec." in path.name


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


def discovered_consumers(root: Path) -> dict[str, str]:
    """Frontend modules that reference the unified projection, with their source."""
    found: dict[str, str] = {}
    for relative, path in _frontend_module_paths(root):
        source = strip_frontend_comments(path.read_text(encoding="utf-8"))
        if _term_pattern(PROJECTION_TYPE).search(source):
            found[relative] = source
    return found


@dataclass(frozen=True)
class GovernedModule:
    """One governed file: its comment-free source, surface name and forbidden terms."""

    source: str
    surface: str
    terms: frozenset[str]


def governed_modules(root: Path) -> dict[str, GovernedModule]:
    """Every frontend module a surface governs, with the union of its terms."""
    discovered = discovered_consumers(root)
    rows: dict[str, tuple[str, str, frozenset[str]]] = {
        relative: (source, CONSUMER_SURFACE, MATERIAL_TERMS)
        for relative, source in discovered.items()
    }
    for relative, path in _frontend_module_paths(root):
        for surface in GOVERNED_SURFACES:
            if not surface.prefixes or not relative.startswith(surface.prefixes):
                continue
            if relative in rows:
                source, _name, terms = rows[relative]
                rows[relative] = (source, surface.name, terms | surface.terms)
            else:
                source = strip_frontend_comments(path.read_text(encoding="utf-8"))
                rows[relative] = (source, surface.name, surface.terms)
    return {
        relative: GovernedModule(source, name, terms)
        for relative, (source, name, terms) in rows.items()
    }


def detect_consumer_source_structure(root: Path) -> list[Violation]:
    """Sidebar / Concept Map / consumer modules that build structure from material.

    ``root`` is the repository root, as for G9: the rule spans frontend sources.
    """
    violations: list[Violation] = []
    seen: dict[str, int] = {}
    for relative, governed in sorted(governed_modules(root).items()):
        for line, text in enumerate(governed.source.splitlines(), 1):
            for term in sorted(governed.terms):
                if not _term_pattern(term).search(text):
                    continue
                violations.append(
                    Violation(
                        rule=RULE_CONSUMER,
                        key=_key(f"{relative}:{term}", seen),
                        path=relative,
                        line=line,
                        detail=(
                            f"{TERM_ACTIONS[term]} ({term}) while building the "
                            f"{governed.surface}; {CONSUMER_FIX}"
                        ),
                    )
                )
    return violations


def _forbidden_target(target: str) -> str | None:
    for candidate in (target, *target.split(".")):
        if candidate in AGENT_BYPASS_TARGETS:
            return candidate
    return None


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


def _called_names(tree: ast.Module) -> set[str]:
    """Names of every function called here (``Call`` func, Name or Attribute)."""
    names: set[str] = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        function = node.func
        if isinstance(function, ast.Attribute):
            names.add(function.attr)
        elif isinstance(function, ast.Name):
            names.add(function.id)
    return names


def _definition_line(tree: ast.Module, name: str) -> int:
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
            and node.name == name
        ):
            return node.lineno
    return 1


def _agent_modules(root: Path) -> list[tuple[str, Path]]:
    """``(repository-relative path, path)`` for every module in the agent package."""
    found: list[tuple[str, Path]] = []
    for _module, path in iter_modules(root):
        relative = path.relative_to(root)
        if relative.is_relative_to(AGENT_PACKAGE):
            found.append(((Path("backend") / relative).as_posix(), path))
    return found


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
                        f"imports {forbidden} instead of the unified projection; "
                        f"{AGENT_FIX}"
                    ),
                )
            )
        # String constants, not the raw source: a docstring that explains the rule
        # ("never read key_points here") must not fail it.
        for value, line in string_constants(tree):
            if value not in AGENT_STRUCTURE_KEYS:
                continue
            violations.append(
                Violation(
                    rule=RULE_AGENT,
                    key=_key(f"{relative}:{value}", seen),
                    path=relative,
                    line=line,
                    detail=(
                        f"reads source-material field {value!r} to build learning "
                        f"structure; {AGENT_FIX}"
                    ),
                )
            )
    bridge = root / BRIDGE_MODULE
    bridge_path = (Path("backend") / BRIDGE_MODULE).as_posix()
    if not bridge.is_file():
        violations.append(
            Violation(
                rule=RULE_AGENT,
                key=_key(f"{bridge_path}:missing", seen),
                path=bridge_path,
                line=1,
                detail=(
                    f"the Agent bridge module is gone, so no run reads the unified "
                    f"projection; {AGENT_FIX}"
                ),
            )
        )
    else:
        bridge_tree = parse(bridge)
        if PROJECTION_READER not in _called_names(bridge_tree):
            violations.append(
                Violation(
                    rule=RULE_AGENT,
                    key=_key(f"{bridge_path}:{PROJECTION_READER}", seen),
                    path=bridge_path,
                    line=_definition_line(bridge_tree, "_read_projection"),
                    detail=(
                        f"the Agent bridge no longer calls {PROJECTION_READER}(...), "
                        f"so every Agent path would bypass the owner; {AGENT_FIX}"
                    ),
                )
            )
    return sorted(violations, key=lambda item: (item.path, item.line))


def test_real_repository_consumers_take_structure_from_the_projection() -> None:
    violations = detect_consumer_source_structure(REPOSITORY_ROOT)
    baseline = load_baseline()

    assert_no_unexpected(RULE_CONSUMER, violations, baseline)
    assert baseline[RULE_CONSUMER] == DECLARED_CONSUMER_DEBT
    assert {violation.key for violation in violations} == set(DECLARED_CONSUMER_DEBT)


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


def test_the_sidebar_and_concept_map_surfaces_are_governed() -> None:
    """The prefix surfaces cover real files, so the rule is not only discovery."""
    governed = governed_modules(REPOSITORY_ROOT)
    surfaces = {governed[path].surface for path in governed}

    assert "sidebar learning summary" in surfaces
    assert "Concept Map projection view" in surfaces
    assert "legacy material knowledge map" in surfaces


def test_the_sidebar_surface_may_display_material_units() -> None:
    """Listing the document's chapters is material display, not learning structure."""
    governed = governed_modules(REPOSITORY_ROOT)
    sidebar = governed["frontend/src/components/layout/SidebarThreadsSection.tsx"]

    assert sidebar.surface == "sidebar learning summary"
    assert MATERIAL_TYPE_TERM not in sidebar.terms
    assert sidebar.terms >= STRUCTURE_TERMS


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
KNOWLEDGE_MAP = "frontend/src/components/study-thread/knowledge-map/map-layout.ts"
SIDEBAR_PANEL = "frontend/src/components/layout/SidebarChapterPanel.tsx"
AGENT_CONTEXT = "backend/app/services/agent/learning_context.py"
AGENT_PROMPT = "backend/app/services/agent/prompt.py"
AGENT_TEACHING = "backend/app/services/agent/adaptive_teaching.py"
BRIDGE = "backend/app/services/agent/workspace_projection_context.py"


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
                "  return String(nodes.length)"
            )
        },
    )

    violations = detect_consumer_source_structure(root)

    assert [violation.key for violation in violations] == [
        f"{SIDEBAR_SUMMARY}:keyPoints"
    ]
    assert violations[0].path == SIDEBAR_SUMMARY
    assert violations[0].line == 7
    assert "keyPoints" in violations[0].detail
    assert CONSUMER_FIX in violations[0].detail
    assert "sidebar learning summary" in violations[0].detail


def test_a_layout_module_that_never_mentions_the_projection_is_still_named(
    tmp_path: Path,
) -> None:
    """Discovery alone would miss it: the sidebar surface is covered by prefix."""
    root = _repo_tree(
        tmp_path,
        {
            SIDEBAR_PANEL: (
                "export function SidebarChapterPanel({ units }) {\n"
                "  return units.map((unit) => set(unit.keyPoints))\n"
                "}\n"
            )
        },
    )

    violations = detect_consumer_source_structure(root)

    assert [violation.key for violation in violations] == [f"{SIDEBAR_PANEL}:keyPoints"]
    assert violations[0].path == SIDEBAR_PANEL
    assert violations[0].line == 2


def test_a_study_thread_library_module_reading_difficulties_is_named(
    tmp_path: Path,
) -> None:
    root = _repo_tree(
        tmp_path,
        {
            "frontend/src/lib/study-thread/derived-nodes.ts": (
                "export const nodes = (unit) => unit.difficulties\n"
            )
        },
    )

    violations = detect_consumer_source_structure(root)

    assert [violation.key for violation in violations] == [
        "frontend/src/lib/study-thread/derived-nodes.ts:difficulties"
    ]
    assert "sidebar learning summary" in violations[0].detail


def test_a_legacy_knowledge_map_is_part_of_the_concept_map_surface(
    tmp_path: Path,
) -> None:
    root = _repo_tree(
        tmp_path,
        {
            KNOWLEDGE_MAP: (
                "export function layoutKnowledgeMap(units) {\n"
                "  return units.flatMap((unit) => unit.keyPoints)\n"
                "}\n"
            )
        },
    )

    violations = detect_consumer_source_structure(root)

    assert [violation.key for violation in violations] == [f"{KNOWLEDGE_MAP}:keyPoints"]
    assert "legacy material knowledge map" in violations[0].detail


def test_a_concept_map_building_formal_concepts_from_key_points_is_named(
    tmp_path: Path,
) -> None:
    root = _repo_tree(
        tmp_path,
        {
            CONCEPT_MAP_CANVAS: (
                "export function conceptsFrom(units: LearningUnit[]) {\n"
                "  return units.flatMap((unit) => unit.keyPoints)\n"
                "}\n"
            )
        },
    )

    violations = detect_consumer_source_structure(root)

    assert [violation.key for violation in violations] == [
        f"{CONCEPT_MAP_CANVAS}:keyPoints"
    ]
    assert violations[0].line == 2
    assert "Concept Map projection view" in violations[0].detail
    assert CONSUMER_FIX in violations[0].detail


def test_a_concept_map_importing_the_material_api_type_is_named(tmp_path: Path) -> None:
    root = _repo_tree(
        tmp_path,
        {
            CONCEPT_MAP_PAGE: (
                "import type { LearningUnitResponse } from '@/lib/api-types'\n"
                "\n"
                "export const page = (unit) => unit.title\n"
            )
        },
    )

    violations = detect_consumer_source_structure(root)

    assert [violation.key for violation in violations] == [
        f"{CONCEPT_MAP_PAGE}:LearningUnitResponse"
    ]
    assert violations[0].line == 1


def test_the_sidebar_may_import_the_material_type(tmp_path: Path) -> None:
    """SidebarThreadsSection lists material chapters; that is not a bypass."""
    root = _repo_tree(
        tmp_path,
        {
            SIDEBAR_PANEL: (
                "import type { LearningUnitResponse } from '@/lib/api-types'\n"
                "\n"
                "export const rows = (units: LearningUnitResponse[]) => units.length\n"
            )
        },
    )

    assert detect_consumer_source_structure(root) == []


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
            SIDEBAR_SUMMARY: (
                "/**\n"
                " * 不从资料单元的 keyPoints / difficulties 自行拼学习结构。\n"
                " */\n" + _consumer_source("  return projection.stamp")
            )
        },
    )

    assert detect_consumer_source_structure(root) == []


def test_a_string_literal_does_not_swallow_the_rest_of_the_line(tmp_path: Path) -> None:
    """A URL before the field is a string, not the start of a comment."""
    root = _repo_tree(
        tmp_path,
        {
            SIDEBAR_PANEL: (
                "export function panel(unit) {\n"
                "  const docs = 'https://example.test/units' // see the chapter list\n"
                "  return { docs, points: unit.keyPoints }\n"
                "}\n"
            )
        },
    )

    keys = [violation.key for violation in detect_consumer_source_structure(root)]

    assert keys == [f"{SIDEBAR_PANEL}:keyPoints"], keys


def _agent_module(body: str) -> str:
    return "from __future__ import annotations\n\n" + body


def _bridge_source(body: str) -> str:
    return _agent_module(
        "def _read_projection(thread_id: str, *, db_path: str):\n"
        "    from app.services import learning_workspace_projection\n"
        "\n"
        f"{body}"
    )


#: A compliant bridge, so a fixture that is about imports does not also report the
#: missing bridge. The anti-vacuity check has its own fixtures below.
COMPLIANT_BRIDGE = _bridge_source(
    "    return learning_workspace_projection.read_learning_workspace_projection(\n"
    "        thread_id, db_path=db_path\n"
    "    )\n"
)


def _backend_tree(
    tmp_path: Path, files: dict[str, str], *, bridge: str | None = COMPLIANT_BRIDGE
) -> Path:
    root = tmp_path / "backend"
    payload = dict(files)
    if bridge is not None:
        payload.setdefault(BRIDGE_MODULE, bridge)
    for relative, source in payload.items():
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
        f"{AGENT_CONTEXT}:concept_candidate_projection"
    ]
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

    assert keys == [f"{AGENT_PROMPT}:read_workspace_concept_overlays"], keys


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

    assert [violation.key for violation in violations] == [f"{AGENT_CONTEXT}:keyPoints"]
    assert violations[0].line == 4


def test_the_bridge_reading_the_projection_owner_is_not_a_violation(
    tmp_path: Path,
) -> None:
    root = _backend_tree(
        tmp_path,
        {
            "app/services/agent/prompt.py": _agent_module(
                "def prompt():\n    return ''\n"
            )
        },
    )

    assert detect_agent_projection_bypass(root) == []


def test_a_bridge_that_stopped_calling_the_owner_is_named(tmp_path: Path) -> None:
    """A comment naming the reader cannot stand in for the call."""
    root = _backend_tree(
        tmp_path,
        {
            BRIDGE_MODULE: _bridge_source(
                "    # read_learning_workspace_projection(thread_id, db_path=db_path)\n"
                "    return {}\n"
            )
        },
    )

    violations = detect_agent_projection_bypass(root)

    assert [violation.key for violation in violations] == [
        f"{BRIDGE}:read_learning_workspace_projection"
    ]
    assert violations[0].path == BRIDGE
    assert PROJECTION_READER in violations[0].detail


def test_a_missing_bridge_module_is_named(tmp_path: Path) -> None:
    root = _backend_tree(
        tmp_path,
        {
            "app/services/agent/prompt.py": _agent_module(
                "def prompt():\n    return ''\n"
            )
        },
        bridge=None,
    )

    keys = [violation.key for violation in detect_agent_projection_bypass(root)]

    assert keys == [f"{BRIDGE}:missing"], keys


def test_a_comment_about_a_forbidden_owner_is_not_a_violation(tmp_path: Path) -> None:
    """The ban is on imports and on reads, not on prose explaining the ban."""
    root = _backend_tree(
        tmp_path,
        {
            "app/services/agent/learning_context.py": _agent_module(
                '"""Agent context. Never import concept_candidate_projection or\n'
                "concept_overlay_projection here, and never read keyPoints.\n"
                '"""\n'
                "def context():\n"
                "    # concept_candidate_projection is off limits in this package\n"
                "    return {}\n"
            ),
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
            ),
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
                SIDEBAR_SUMMARY: _consumer_source(
                    "  return projection.workspace.keyPoints.join()"
                )
            },
        )
        violations = detect_consumer_source_structure(root)
        fix, symbol = CONSUMER_FIX, "keyPoints"
    else:
        root = _backend_tree(
            tmp_path,
            {
                "app/services/agent/adaptive_teaching.py": _agent_module(
                    "from app.services import concept_overlay_projection\n"
                ),
            },
        )
        violations = detect_agent_projection_bypass(root)
        fix, symbol = AGENT_FIX, "concept_overlay_projection"

    assert violations, "the fixture must produce a violation"
    violation = next(
        item for item in violations if symbol in item.detail or symbol in item.key
    )
    assert violation.rule == rule
    assert violation.path.endswith(
        SIDEBAR_SUMMARY if rule == RULE_CONSUMER else "agent/adaptive_teaching.py"
    )
    assert violation.line >= 1
    assert violation.key.startswith(violation.path)
    assert symbol in f"{violation.key} {violation.detail}"
    assert fix in violation.detail
    # The rendered line carries the location; the detail does not repeat it.
    assert not violation.detail.startswith(f"{violation.path}:")
    assert violation.render().startswith(f"{violation.path}:{violation.line} ")
