"""The one stable system prefix shared by the direct model paths (#763).

The coach prefix is already run-independent (#758): :func:`build_system_prompt`
depends on nothing a turn carries. The explainer, practice-pack and commentary
direct calls send those same bytes as their system message and keep every
per-turn instruction and datum in the user tail, so a provider cache can reuse
the prefix across turns. Direct calls grant no artifact tool, so the directory
line is the chat variant.
"""

from __future__ import annotations

from app.services.agent.prompt import build_system_prompt

DIRECT_SYSTEM_PREFIX = build_system_prompt(include_artifacts=False)


def direct_system_prefix() -> str:
    """The exact bytes every direct explainer, pack and commentary call sends."""

    return DIRECT_SYSTEM_PREFIX


__all__ = ["DIRECT_SYSTEM_PREFIX", "direct_system_prefix"]
