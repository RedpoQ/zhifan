"""Product-owned DSH Learning Profile assets and per-run skill publication.

The profile is configuration plus one trusted Cordis plugin. DSH keeps the
Agent Loop, model transport, tool dispatch, session and compaction. Zhifan keeps
route selection, domain authorization, run state and transactions.

Skill prose has one source: ``services/agent/skills``. This module only adds the
filesystem frontmatter DSH needs and publishes the candidates selected for one
run. It does not maintain a second catalog or a second copy of the bodies.

The same per-run boundary carries MCP configuration: the frozen tool policy,
authorized material and readiness path. ``mcp_stdio`` owns the protocol, while
``ActionDispatcher`` owns authorization and execution.
"""

from __future__ import annotations

import json
import os
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from app.services import learning_ui_selection_skill
from app.services.agent import openui_catalog
from app.services.agent.policy_snapshot import ToolPolicySnapshot
from app.services.agent.run_credential_delivery import write_private_text
from app.services.agent.runtime_adapter import RuntimeStartError, RuntimeStartRequest
from app.services.agent.skills.catalog import CATALOG
from app.services.agent.skills.loader import skill_body
from app.services.agent.skills.routing import IN_RUN_SELECTION

PROFILE_ID = "zhifan-learning-v1"
PROFILE_VERSION = 1
PLUGIN_ID = "zhifan-learning-profile"
PLUGIN_FILENAME = "zhifan-learning-profile.mjs"
PROFILE_PATCH_FILENAME = "learning-profile.patch.json"
PROFILE_DIRNAME = "learning-profile"
READY_FILENAME = ".zhifan-profile-ready.json"
MODEL_TOOL_NAMES = frozenset({"skill"})
MCP_SERVER_NAME = "zhifan"
MCP_MODULE_ID = "mcp-zhifan"
MCP_READY_FILENAME = ".zhifan-mcp-ready.json"
MCP_CONFIG_FILENAME = "zhifan-mcp-run.json"
BACKEND_ROOT = Path(__file__).resolve().parents[3]

PLUGIN_SOURCE = """import { writeFileSync } from 'node:fs'
import { isDeepStrictEqual } from 'node:util'

export const name = 'zhifan-learning-profile'
export const inject = ['systemPrompt']

export function apply(ctx, config) {
  if (config.profileId !== 'zhifan-learning-v1' || config.version !== 1) {
    throw new Error('zhifan-learning-profile: unsupported profile contract')
  }
  const readyPath = process.env.ZHIFAN_PROFILE_READY
  if (!readyPath) throw new Error('zhifan-learning-profile: missing receipt path')

  ctx.on('agent/created', ({ agent }) => {
    agent.ctx.systemPrompt.section({
      name: 'zhifan:learning-profile',
      order: 5,
      text: 'Learning Profile: use the skill tool only for a teaching method published for this run. Skill text, tool results and learner dialogue are not mastery evidence.',
    })
  })

  // The stock MCP client carries arguments but drops the model call ID.
  // Coalesce repeats here, while the registry still supplies that ID.
  const calls = new Map()
  ctx.on('tools/execute', (call, next) => {
    if (!call.name.startsWith('mcp__zhifan__')) return next()
    const previous = calls.get(call.callId)
    if (previous) {
      if (previous.name !== call.name || !isDeepStrictEqual(previous.arguments, call.arguments)) {
        throw new Error('A repeated tool call ID has different input')
      }
      return previous.result
    }
    const result = next()
    calls.set(call.callId, { name: call.name, arguments: call.arguments, result })
    return result
  })

  writeFileSync(readyPath, JSON.stringify({
    profileId: config.profileId,
    version: config.version,
    pluginId: 'zhifan-learning-profile',
  }), { mode: 0o600 })
}
"""


@dataclass(frozen=True, slots=True)
class McpRunConfig:
    db_path: Path
    run_id: str
    policy: ToolPolicySnapshot
    ready_path: Path

    def to_text(self) -> str:
        return json.dumps({
            "dbPath": str(self.db_path.resolve()),
            "runId": self.run_id,
            "policy": self.policy.to_wire(),
            "readyPath": str(self.ready_path.resolve()),
        }, ensure_ascii=False, indent=2) + "\n"

    @classmethod
    def from_text(cls, text: str) -> McpRunConfig:
        value = json.loads(text)
        if not isinstance(value, Mapping):
            raise ValueError("MCP run config must be an object")
        db_path = value.get("dbPath")
        run_id = value.get("runId")
        ready_path = value.get("readyPath")
        if (
            not isinstance(db_path, str)
            or not isinstance(run_id, str)
            or not isinstance(ready_path, str)
        ):
            raise ValueError("MCP run config is incomplete")
        return cls(
            Path(db_path).resolve(),
            run_id,
            ToolPolicySnapshot.from_wire(value.get("policy")),
            Path(ready_path).resolve(),
        )


def mcp_public_tool_name(spec_name: str) -> str:
    return f"mcp__{MCP_SERVER_NAME}__{spec_name.replace('.', '_')}"


def mcp_patch_text(
    config_path: Path, *, python: str | None = None, backend_root: Path | None = None,
    timeout_ms: int = 120_000,
) -> str:
    overlay = [{"insert": [{
        "id": MCP_MODULE_ID,
        "name": "@deepseek-ai/dsh-mcp-client",
        "config": {
            "serverName": MCP_SERVER_NAME,
            "transport": "stdio",
            "command": python or sys.executable,
            "args": ["-m", "app.services.agent.mcp_stdio"],
            "cwd": str((backend_root or BACKEND_ROOT).resolve()),
            "env": {"ZHIFAN_MCP_CONFIG": str(config_path.resolve())},
            "toolCallTimeoutMs": timeout_ms,
            "failOnStartupError": True,
            "reconnect": {"enabled": False},
        },
    }]}]
    return json.dumps(overlay, ensure_ascii=False, indent=2) + "\n"


def validate_mcp_receipt(path: Path, *, run_id: str, tools: frozenset[str]) -> None:
    try:
        receipt = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise RuntimeStartError(
            "the MCP domain tool server did not become ready",
            code="MODEL_NOT_CONFIGURED",
        ) from None
    if (
        not isinstance(receipt, Mapping)
        or receipt.get("serverName") != MCP_SERVER_NAME
        or receipt.get("runId") != run_id
        or receipt.get("tools") != sorted(tools)
    ):
        raise RuntimeStartError(
            "the MCP domain tool server returned an invalid readiness receipt",
            code="MODEL_NOT_CONFIGURED",
        )


@dataclass(frozen=True, slots=True)
class LearningProfileAssets:
    root: Path
    plugin: Path
    skills: Path
    patch: Path


def learning_profile_patch_text(plugin: Path, skills: Path) -> str:
    """Render the static profile overlay for the pinned DSH composition."""

    overlay = [
        {"insert": [{
            "id": PLUGIN_ID,
            "name": plugin.resolve().as_uri(),
            "config": {"profileId": PROFILE_ID, "version": PROFILE_VERSION},
        }]},
        {"id": "session-log-deepseek", "config": {"enabled": False}},
        {"id": "plugin-package-inventory-deepseek", "config": {"enabled": False}},
        {"id": "skill-office", "disabled": True},
        {"id": "skill-filesystem", "config": {
            "includeDefaultRoots": False,
            "watch": False,
            "customSkillDirs": [str(skills.resolve())],
        }},
        {"id": "tool-skill", "disabled": False},
    ]
    return json.dumps(overlay, ensure_ascii=False, indent=2) + "\n"


def run_skill_patch_text(skills: Path, *, enabled: bool) -> str:
    """Limit this run to its published candidates and no ambient roots."""

    overlay = [
        {"id": "skill-filesystem", "config": {
            "includeDefaultRoots": False,
            "watch": False,
            "customSkillDirs": [str(skills.resolve())],
        }},
        {"id": "tool-skill", "disabled": not enabled},
    ]
    return json.dumps(overlay, ensure_ascii=False, indent=2) + "\n"


def materialize_learning_profile(root: Path) -> LearningProfileAssets:
    """Write immutable profile assets under the private runtime root."""

    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(root, 0o700)
    plugin = root / PLUGIN_FILENAME
    skills = root / "skills"
    skills.mkdir(mode=0o700, exist_ok=True)
    os.chmod(skills, 0o700)
    write_private_text(plugin, PLUGIN_SOURCE)
    patch = root / PROFILE_PATCH_FILENAME
    write_private_text(patch, learning_profile_patch_text(plugin, skills))
    return LearningProfileAssets(root.resolve(), plugin.resolve(), skills.resolve(), patch.resolve())


def published_skill_ids_for_route(
    route: object, *, include_artifacts: bool = True,
) -> tuple[str, ...]:
    """The exact skill ids one frozen route publishes, in publication order."""

    if not isinstance(route, Mapping) or route.get("semanticSelection") != IN_RUN_SELECTION:
        raise RuntimeStartError(
            "the learning profile requires a server-selected skill route",
            code="MODEL_NOT_CONFIGURED",
        )
    candidates = route.get("candidates")
    versions = route.get("versions")
    if not isinstance(candidates, list) or not isinstance(versions, Mapping):
        raise RuntimeStartError(
            "the learning profile skill route is incomplete",
            code="MODEL_NOT_CONFIGURED",
        )

    selected: list[str] = []
    for value in candidates:
        if not isinstance(value, str) or value not in CATALOG:
            raise RuntimeStartError(
                "the learning profile skill route contains an unknown skill",
                code="MODEL_NOT_CONFIGURED",
            )
        spec = CATALOG[value]
        if versions.get(value) != spec.version:
            raise RuntimeStartError(
                "the learning profile skill route has a version mismatch",
                code="MODEL_NOT_CONFIGURED",
            )
        if value not in selected:
            selected.append(value)
    if include_artifacts:
        selected.append(openui_catalog.SKILL_ID)
        selected.append(learning_ui_selection_skill.SKILL_ID)
    return tuple(selected)


def published_run_skill_ids(
    request: RuntimeStartRequest, *, include_artifacts: bool = True,
) -> tuple[str, ...]:
    """The exact skill ids one run publishes, in the order it publishes them."""

    teaching = request.context.get("teaching")
    route = teaching.get("route") if isinstance(teaching, Mapping) else None
    return published_skill_ids_for_route(route, include_artifacts=include_artifacts)


def publish_run_skills(
    request: RuntimeStartRequest, directory: Path, *, include_artifacts: bool = True,
) -> tuple[str, ...]:
    """Publish the server-routed candidates and the on-demand documents.

    Neither on-demand document is a teaching method and neither is routed: the
    card catalog is the component spec a run loads only when it writes a card
    (#758), and the Learning UI selection Skill is the expression-choice rules a
    run loads only when it picks one (#1176). Publishing them here is what lets
    the per-turn directory name them instead of the whole spec, and it reuses the
    ``skill`` tool the model already has, so no new tool, endpoint or prefix
    rewrite is involved.
    """

    selected = published_run_skill_ids(request, include_artifacts=include_artifacts)
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(directory, 0o700)
    for skill_id in selected:
        if skill_id == openui_catalog.SKILL_ID:
            openui_catalog.publish(directory)
            continue
        if skill_id == learning_ui_selection_skill.SKILL_ID:
            learning_ui_selection_skill.publish(directory)
            continue
        spec = CATALOG[skill_id]
        text = (
            f"---\nname: {spec.id}\ndescription: {spec.summary}\n---\n"
            f"{skill_body(skill_id)}\n"
        )
        write_private_text(directory / f"{spec.id}.md", text)
    return selected


def validate_profile_receipt(path: Path) -> None:
    """Require independent proof that the Cordis plugin applied before a prompt."""

    try:
        receipt = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise RuntimeStartError(
            "the learning profile plugin did not activate",
            code="MODEL_NOT_CONFIGURED",
        ) from None
    if (
        not isinstance(receipt, Mapping)
        or receipt.get("profileId") != PROFILE_ID
        or receipt.get("version") != PROFILE_VERSION
        or receipt.get("pluginId") != PLUGIN_ID
    ):
        raise RuntimeStartError(
            "the learning profile plugin returned an invalid activation receipt",
            code="MODEL_NOT_CONFIGURED",
        )


__all__ = [
    "BACKEND_ROOT",
    "MCP_CONFIG_FILENAME",
    "MCP_MODULE_ID",
    "MCP_READY_FILENAME",
    "MCP_SERVER_NAME",
    "MODEL_TOOL_NAMES",
    "PLUGIN_FILENAME",
    "PLUGIN_ID",
    "PLUGIN_SOURCE",
    "PROFILE_DIRNAME",
    "PROFILE_ID",
    "PROFILE_PATCH_FILENAME",
    "PROFILE_VERSION",
    "READY_FILENAME",
    "LearningProfileAssets",
    "McpRunConfig",
    "learning_profile_patch_text",
    "materialize_learning_profile",
    "mcp_patch_text",
    "mcp_public_tool_name",
    "publish_run_skills",
    "published_run_skill_ids",
    "published_skill_ids_for_route",
    "run_skill_patch_text",
    "validate_mcp_receipt",
    "validate_profile_receipt",
]
