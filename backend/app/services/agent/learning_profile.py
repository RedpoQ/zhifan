"""Product-owned DSH Learning Profile assets and per-run skill publication.

The profile is configuration plus one trusted Cordis plugin. DSH keeps the
Agent Loop, model transport, tool dispatch, session and compaction. Zhifan keeps
route selection, domain authorization, run state and transactions.

Skill prose has one source: ``services/agent/skills``. This module only adds the
filesystem frontmatter DSH needs and publishes the candidates selected for one
run. It does not maintain a second catalog or a second copy of the bodies.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping

from app.services.agent.runtime_adapter import RuntimeStartError, RuntimeStartRequest
from app.services.agent.run_credential_delivery import write_private_text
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

PLUGIN_SOURCE = """import { writeFileSync } from 'node:fs'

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

  writeFileSync(readyPath, JSON.stringify({
    profileId: config.profileId,
    version: config.version,
    pluginId: 'zhifan-learning-profile',
  }), { mode: 0o600 })
}
"""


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


def publish_run_skills(request: RuntimeStartRequest, directory: Path) -> tuple[str, ...]:
    """Publish only the server-routed candidates, preserving their exact versions."""

    teaching = request.context.get("teaching")
    route = teaching.get("route") if isinstance(teaching, Mapping) else None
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

    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(directory, 0o700)
    for skill_id in selected:
        spec = CATALOG[skill_id]
        text = (
            f"---\nname: {spec.id}\ndescription: {spec.summary}\n---\n"
            f"{skill_body(skill_id)}\n"
        )
        write_private_text(directory / f"{spec.id}.md", text)
    return tuple(selected)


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
    "learning_profile_patch_text",
    "materialize_learning_profile",
    "publish_run_skills",
    "run_skill_patch_text",
    "validate_profile_receipt",
]
