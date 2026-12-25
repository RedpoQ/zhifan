"""The agent tool layer, as modules (contracts §8).

Each module owns one domain's tools and exposes them as a ``SPECS`` tuple:
``reads`` (read-only handlers), ``notes``, ``goals``, ``activity``, ``artifacts``,
``review``. ``catalog`` turns a module tuple into a ``ToolCatalog``; this package
re-exports the contract types and the default builder, nothing more.

Adding a tool is adding a module plus one entry in ``catalog.DEFAULT_MODULES``
(contracts §8.2) — not another branch in a shared builder. The loading, manifest
and trust model for third-party modules are out of scope here.
"""

from app.services.agent.tools.catalog import ToolCatalog, build_default_catalog
from app.services.agent.tools.spec import (
    ArgumentRefusal,
    CommittedEvent,
    CommittedEventBuilder,
    ProposalPlan,
    ToolContext,
    ToolGroup,
    ToolHandler,
    ToolNotAllowed,
    ToolResourceNotFound,
    ToolResult,
    ToolRisk,
    ToolSpec,
    WriteTarget,
    domain_refusal_detail,
    require_authorized_thread,
    require_authorized_unit,
    validate_tool_arguments,
)

__all__ = [
    "ArgumentRefusal",
    "CommittedEvent",
    "CommittedEventBuilder",
    "ProposalPlan",
    "ToolCatalog",
    "ToolContext",
    "ToolGroup",
    "ToolHandler",
    "ToolNotAllowed",
    "ToolResourceNotFound",
    "ToolResult",
    "ToolRisk",
    "ToolSpec",
    "WriteTarget",
    "build_default_catalog",
    "domain_refusal_detail",
    "require_authorized_thread",
    "require_authorized_unit",
    "validate_tool_arguments",
]
