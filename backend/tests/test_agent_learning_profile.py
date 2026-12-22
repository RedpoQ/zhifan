"""Learning Profile assets fail closed and reuse the product skill source."""

from __future__ import annotations

import json
import stat
from dataclasses import replace
from pathlib import Path

import pytest

from app.services.agent.dsh_launch import (
    DshRuntimeConfig,
    PatchInventory,
    RunResources,
    prepare_launch,
)
from app.services.agent.learning_profile import (
    MODEL_TOOL_NAMES,
    PLUGIN_ID,
    PROFILE_ID,
    PROFILE_VERSION,
    learning_profile_patch_text,
    materialize_learning_profile,
    publish_run_skills,
    published_run_skill_ids,
    run_skill_patch_text,
    validate_profile_receipt,
)
from app.services.agent.policy_snapshot import ToolPolicySnapshot
from app.services.agent.prompt import build_prompt
from app.services.agent.runtime_adapter import (
    RuntimeConfigSnapshot,
    RuntimeStartError,
    RuntimeStartRequest,
)
from app.services.agent.skills.loader import skill_body
from app.services.agent.skills.routing import IN_RUN_SELECTION
from app.services.learning_ui_selection_skill import (
    SKILL_ID as SELECTION_SKILL_ID,
    render_learning_ui_selection_guidance,
)


def request(candidates: list[str], versions: dict[str, str]) -> RuntimeStartRequest:
    return RuntimeStartRequest(
        run_id="run-profile",
        config=RuntimeConfigSnapshot(
            provider_profile_id="provider-a",
            provider="fake",
            model_id="fake-model",
            base_url="http://127.0.0.1/v1",
            credential_ref="secret://provider-a",
        ),
        user_input="teach me",
        context={"teaching": {"route": {
            "semanticSelection": IN_RUN_SELECTION,
            "candidates": candidates,
            "selected": None,
            "versions": versions,
        }}},
    )


def test_static_profile_has_one_plugin_and_one_model_tool() -> None:
    overlay = json.loads(learning_profile_patch_text(Path("/profile/plugin.mjs"), Path("/profile/skills")))
    by_id = {row.get("id"): row for row in overlay if "id" in row}
    inserted = overlay[0]["insert"]

    assert MODEL_TOOL_NAMES == frozenset({"skill"})
    assert [row["id"] for row in inserted] == [PLUGIN_ID]
    assert inserted[0]["config"] == {"profileId": PROFILE_ID, "version": PROFILE_VERSION}
    assert by_id["session-log-deepseek"]["config"]["enabled"] is False
    assert by_id["plugin-package-inventory-deepseek"]["config"]["enabled"] is False
    assert by_id["skill-office"]["disabled"] is True
    assert by_id["skill-filesystem"]["config"]["includeDefaultRoots"] is False
    assert by_id["skill-filesystem"]["config"]["watch"] is False
    assert by_id["tool-skill"]["disabled"] is False


def test_materialized_assets_are_private_and_the_plugin_owns_the_receipt(tmp_path: Path) -> None:
    assets = materialize_learning_profile(tmp_path / "profile")

    assert stat.S_IMODE(assets.root.stat().st_mode) == 0o700
    assert stat.S_IMODE(assets.plugin.stat().st_mode) == 0o600
    assert stat.S_IMODE(assets.patch.stat().st_mode) == 0o600
    assert assets.plugin.read_text(encoding="utf-8").startswith("import { writeFileSync }")
    assert json.loads(assets.patch.read_text(encoding="utf-8"))[0]["insert"][0]["id"] == PLUGIN_ID


def test_run_publication_reuses_bodies_and_excludes_non_candidates(tmp_path: Path) -> None:
    destination = tmp_path / "run-skills"

    selected = publish_run_skills(
        request(["retrieval-practice", "retrieval-practice"], {"retrieval-practice": "1"}),
        destination,
    )

    assert selected == (
        "retrieval-practice", "openui-card-catalog", SELECTION_SKILL_ID,
    )
    assert sorted(path.name for path in destination.iterdir()) == [
        f"{SELECTION_SKILL_ID}.md", "openui-card-catalog.md",
        "retrieval-practice.md",
    ]
    published = (destination / "retrieval-practice.md").read_text(encoding="utf-8")
    assert "name: retrieval-practice" in published
    assert skill_body("retrieval-practice") in published
    assert "learning-diagnosis" not in published
    catalog = (destination / "openui-card-catalog.md").read_text(encoding="utf-8")
    assert "交互卡 Catalog v2" in catalog


def test_a_run_without_the_card_tool_publishes_no_catalog(tmp_path: Path) -> None:
    destination = tmp_path / "run-skills"

    assert publish_run_skills(
        request(["retrieval-practice"], {"retrieval-practice": "1"}),
        destination, include_artifacts=False,
    ) == ("retrieval-practice",)
    assert [path.name for path in destination.iterdir()] == ["retrieval-practice.md"]


def test_empty_route_disables_the_model_tool(tmp_path: Path) -> None:
    destination = tmp_path / "run-skills"
    assert publish_run_skills(request([], {}), destination, include_artifacts=False) == ()
    overlay = json.loads(run_skill_patch_text(destination, enabled=False))
    assert overlay[1] == {"id": "tool-skill", "disabled": True}


def test_the_catalog_alone_keeps_the_model_tool_on(tmp_path: Path) -> None:
    """A run with no routed skill still needs the skill tool to load the catalog."""

    destination = tmp_path / "run-skills"
    assert publish_run_skills(request([], {}), destination) == (
        "openui-card-catalog", SELECTION_SKILL_ID,
    )
    overlay = json.loads(run_skill_patch_text(destination, enabled=True))
    assert overlay[1] == {"id": "tool-skill", "disabled": False}


def test_selection_skill_is_published_into_the_run_directory(
    tmp_path: Path,
) -> None:
    destination = tmp_path / "run-skills"
    run = request([], {})
    selected = publish_run_skills(run, destination)
    assert SELECTION_SKILL_ID in selected
    assert SELECTION_SKILL_ID in published_run_skill_ids(run)
    path = destination / f"{SELECTION_SKILL_ID}.md"
    assert path.is_file()
    text = path.read_text(encoding="utf-8")
    assert f"name: {SELECTION_SKILL_ID}\n" in text
    assert render_learning_ui_selection_guidance() in text


@pytest.mark.parametrize(
    ("candidates", "versions"),
    [
        (["not-a-skill"], {"not-a-skill": "1"}),
        (["retrieval-practice"], {"retrieval-practice": "99"}),
        (["retrieval-practice"], {}),
    ],
)
def test_untrusted_or_stale_route_is_refused(
    tmp_path: Path, candidates: list[str], versions: dict[str, str],
) -> None:
    with pytest.raises(RuntimeStartError) as excinfo:
        publish_run_skills(request(candidates, versions), tmp_path / "run-skills")
    assert excinfo.value.code == "MODEL_NOT_CONFIGURED"


def test_activation_receipt_must_match_the_product_contract(tmp_path: Path) -> None:
    receipt = tmp_path / "ready.json"
    receipt.write_text(json.dumps({
        "profileId": PROFILE_ID,
        "version": PROFILE_VERSION,
        "pluginId": PLUGIN_ID,
    }), encoding="utf-8")
    validate_profile_receipt(receipt)

    receipt.write_text(json.dumps({
        "profileId": PROFILE_ID,
        "version": 99,
        "pluginId": PLUGIN_ID,
    }), encoding="utf-8")
    with pytest.raises(RuntimeStartError):
        validate_profile_receipt(receipt)


@pytest.mark.parametrize("with_artifacts", [False, True], ids=["chat", "with-card-tool"])
def test_dsh_publishes_learner_turn_control_with_optional_guidance(tmp_path, with_artifacts):
    """Inspect the actual launch inputs, not a scripted model's answer (#153)."""
    run = replace(
        request(["guided-explanation"], {"guided-explanation": "1"}),
        user_input="只讲一下这个概念，别出题，讲完就停。",
        tool_policy=ToolPolicySnapshot(
            frozenset({"artifact.create"} if with_artifacts else ()), (), "test", "dsh",
        ),
    )
    assets = materialize_learning_profile(tmp_path / "profile")
    plan = prepare_launch(
        DshRuntimeConfig(home_root=tmp_path / "homes", profile_root=assets.root, db_path=tmp_path / "db"),
        run, PatchInventory(()), (), RunResources(preparation=None, keep_home=False),
    )
    persona = (plan.home / "zhifan-teaching.yaml").read_text(encoding="utf-8")
    guided = (plan.home / "skills/guided-explanation.md").read_text(encoding="utf-8")

    # User text belongs in the user turn. The trusted guidance is unconditional
    # in availability, conditional in meaning; it never filters out a capability.
    assert run.user_input not in persona
    assert "本轮明确要求优先" in persona
    assert "不布置练习" in persona and "不追加追问或下一步建议" in persona
    assert "仅在学员愿意继续时邀请回应" in guided
    prompt = build_prompt(run, published_skills=plan.published_skills)
    assert ("openui-card-catalog" in persona) is False
    assert ("openui-card-catalog" in prompt) is with_artifacts
    assert (SELECTION_SKILL_ID in persona) is False
    assert (SELECTION_SKILL_ID in prompt) is with_artifacts
    assert "`guided-explanation`" in prompt
    assert ("bindSliderId" in persona) is False
    assert (plan.home / "skills" / "openui-card-catalog.md").exists() is with_artifacts
    assert (
        plan.home / "skills" / f"{SELECTION_SKILL_ID}.md"
    ).exists() is with_artifacts
    assert "skill" in plan.allowed_model_tools
    assert "用户要求练习时" in persona
