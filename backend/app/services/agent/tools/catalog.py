"""The catalog: what a module set contributes, and nothing else.

There is no handler in this file, by construction. A tool lives in the module
that owns its domain (``reads`` / ``notes`` / ``goals`` / ``activity`` /
``artifacts`` / ``review``); this module only concatenates what those modules
declare, so an addition is a new module plus one entry in ``DEFAULT_MODULES``,
never another branch inside a growing builder.

Module registration order is the order tools are registered, which is why
``DEFAULT_MODULES`` is a tuple rather than a set: the MCP ``tools/list`` order
and the run's tool list stay stable across edits.
"""

from __future__ import annotations

from types import ModuleType
from typing import Sequence

from app.services.agent.tools import activity, artifacts, goals, notes, reads, review
from app.services.agent.tools.spec import ToolNotAllowed, ToolSpec

#: Every module the default catalog is built from (contracts §8.2). Adding a
#: tool means adding a module here; the order is the registration order.
DEFAULT_MODULES: tuple[ModuleType, ...] = (
    reads,
    notes,
    goals,
    activity,
    artifacts,
    review,
)


class ToolCatalog:
    def __init__(self, specs: Sequence[ToolSpec] = ()) -> None:
        self._specs: dict[str, ToolSpec] = {}
        for spec in specs:
            self.register(spec)

    def register(self, spec: ToolSpec) -> ToolSpec:
        if spec.name in self._specs:
            raise ValueError(f"duplicate tool definition: {spec.name}")
        self._specs[spec.name] = spec
        return spec

    def get(self, name: str) -> ToolSpec | None:
        return self._specs.get(name)

    def names(self) -> tuple[str, ...]:
        return tuple(sorted(self._specs))

    def all(self) -> tuple[ToolSpec, ...]:
        return tuple(self._specs[name] for name in sorted(self._specs))

    def require(self, name: str) -> ToolSpec:
        spec = self._specs.get(name)
        if spec is None:
            raise ToolNotAllowed(
                f"tool '{name}' is not registered",
                detail={"reason": "tool_not_allowed", "tool": name},
            )
        if spec.unavailable_reason is not None or spec.handler is None:
            raise ToolNotAllowed(
                f"tool '{name}' is not available yet",
                detail={
                    "reason": "dependency_not_ready",
                    "tool": name,
                    "dependsOn": spec.depends_on,
                },
            )
        return spec

    def mcp_tool_schemas(self) -> list[dict[str, object]]:
        """Available tools as MCP ``tools/list`` entries (read-only subset today)."""

        return [
            {
                "name": spec.name.replace(".", "_"),
                "description": spec.description,
                "inputSchema": dict(spec.input_schema),
            }
            for spec in self.all()
            if spec.available
        ]


def build_catalog(modules: Sequence[ModuleType]) -> ToolCatalog:
    """Register every spec the given modules declare, in module order.

    Each module owns its tools through a ``SPECS`` tuple. A module without one
    is a programming error, not an empty contribution: silently skipping it
    would make a missing tool look like a deliberate absence.
    """

    catalog = ToolCatalog()
    for module in modules:
        for spec in module.SPECS:
            catalog.register(spec)
    return catalog


def build_default_catalog() -> ToolCatalog:
    """The Desktop V1 first-pass catalog: read tools, plus what writes landed.

    Read tools call existing Application services. Write tools are declared with
    their dependency so the model and the UI can say what is missing without any
    of them claiming success; the ones whose domain service landed are wired in
    their own module (contracts §6.4, §7).
    """

    return build_catalog(DEFAULT_MODULES)


__all__ = ["DEFAULT_MODULES", "ToolCatalog", "build_catalog", "build_default_catalog"]
