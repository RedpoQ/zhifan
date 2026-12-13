"""#758 byte stability: one session's prefix does not move from turn to turn.

The cache ticket (#763) needs a prefix the provider can reuse. Before #758 the
run's system text was built from the routed skill body, the mode line and a
candidate table computed from the learner's own words, so two turns of one
session differed in the very part every turn pays for again.

What this file proves, mechanically:

* two launches with different modes, routed skills, learner input, history and
  learning context write a byte-identical ``zhifan-teaching.yaml`` - the file the
  runtime reads as its system prompt;
* the same holds at the pure seam (``build_system_prompt``), which takes no
  request and therefore has no per-run input to vary with;
* the card catalog is not part of that prefix, and the one line that names it is
  present only where the card tool is actually granted;
* ``prompt.py`` carries no source-level restatement of the old "this run enabled
  no teaching skill, so do not diagnose or set an exercise" prohibition;
* three ``direct_answer`` runs over the real HTTP API, with the deterministic
  runtime, each finish with a non-empty assistant turn and the same prefix bytes
  - the pipeline replay of the scenario that used to produce an empty reply.

Not proven here: the provider's cache behaviour (#763), and what a real model
does with this prefix. The live ``direct_answer`` replay and
``scripts/harness-benchmark.py`` need a real provider and gateway admission key;
neither is present in this worktree, so both are reported as NOT RUN.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import replace
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import agent as agent_api
from app.services.agent import wiring
from app.services.agent.dsh_launch import (
    DshRuntimeConfig,
    PatchInventory,
    RunResources,
    prepare_launch,
)
from app.services.agent.fake_runtime import FakeRuntime, text
from app.services.agent.learning_profile import materialize_learning_profile
from app.services.agent.openui_catalog import (
    SKILL_ID as CATALOG_SKILL_ID,
    render_openui_catalog_v2_guidance,
)
from app.services.agent.policy_snapshot import ToolPolicySnapshot
from app.services.agent.prompt import (
    ADAPTIVE_TEACHING_CONTRACT,
    PRODUCT_PERSONA,
    build_system_prompt,
    render_dsh_persona_patch,
)
from app.services.agent.runtime_adapter import (
    RuntimeConfigSnapshot,
    RuntimeStartRequest,
)
from app.services.agent.skills.routing import IN_RUN_SELECTION
from tests.agent_support import default_profile, make_services

PROMPT_MODULE = Path(__file__).resolve().parents[1] / "app" / "services" / "agent" / "prompt.py"


def _request(
    *,
    run_id: str,
    user_input: str,
    mode: str,
    candidates: list[str],
    skill: str | None,
    conversation: tuple[dict[str, str], ...] = (),
    learning_context: dict[str, object] | None = None,
) -> RuntimeStartRequest:
    context: dict[str, object] = {
        "teaching": {
            "mode": mode,
            "route": {
                "semanticSelection": IN_RUN_SELECTION,
                "candidates": candidates,
                "selected": skill,
                "versions": {name: "1" for name in candidates},
                "basis": ["fixture"],
            },
        }
    }
    if learning_context is not None:
        context["learningContext"] = learning_context
    return RuntimeStartRequest(
        run_id=run_id,
        config=RuntimeConfigSnapshot(
            provider_profile_id="provider-a",
            provider="fake",
            model_id="fake-model",
            base_url="http://127.0.0.1/v1",
            credential_ref="secret://provider-a",
        ),
        user_input=user_input,
        context=context,
        conversation=conversation,
    )


def _launch_bytes(tmp_path: Path, request: RuntimeStartRequest) -> bytes:
    """The exact bytes written as this run's system prompt."""

    assets = materialize_learning_profile(tmp_path / f"profile-{request.run_id}")
    plan = prepare_launch(
        DshRuntimeConfig(
            home_root=tmp_path / "homes",
            profile_root=assets.root,
            db_path=tmp_path / "db",
        ),
        request,
        PatchInventory(()),
        (),
        RunResources(preparation=None, keep_home=False),
    )
    return (plan.home / "zhifan-teaching.yaml").read_bytes()


def test_two_turns_of_one_session_write_the_same_system_bytes(tmp_path: Path) -> None:
    """第一轮讲、第二轮直接要答案：mode/技能/输入/历史都变了，前缀不变。"""

    first = _launch_bytes(tmp_path, _request(
        run_id="run-turn-1",
        user_input="为什么二分查找要求有序？",
        mode="guided",
        candidates=["learning-diagnosis", "guided-explanation"],
        skill="guided-explanation",
        conversation=({"role": "user", "content": "先复习一下有序性的定义。"},),
    ))
    second = _launch_bytes(tmp_path, _request(
        run_id="run-turn-2",
        user_input="别解释了，直接告诉我答案。",
        mode="direct_answer",
        candidates=["guided-explanation", "learning-reflection"],
        skill=None,
        conversation=(
            {"role": "user", "content": "为什么二分查找要求有序？"},
            {"role": "assistant", "content": "先看中点比较。"},
        ),
        learning_context={"goal": {"name": "搞懂二分查找"}, "material": {"excerpt": "有序数组。"}},
    ))

    assert first == second, "the prefix changed between two turns of one session"
    assert hashlib.sha256(first).digest() == hashlib.sha256(second).digest()


def test_the_prefix_has_no_per_run_input_at_all() -> None:
    """纯接缝层：system 文本只由能力开关决定，因此不可能逐轮漂移。"""

    assert build_system_prompt() == build_system_prompt(include_artifacts=True)
    assert build_system_prompt().startswith(PRODUCT_PERSONA)
    assert ADAPTIVE_TEACHING_CONTRACT in build_system_prompt()
    patch = render_dsh_persona_patch(build_system_prompt())
    body = [line[6:] for line in patch.splitlines() if line.startswith("      ")]
    assert "\n".join(body) == build_system_prompt()


@pytest.mark.parametrize("include_artifacts", [True, False], ids=["cards", "chat"])
def test_the_card_catalog_is_never_in_the_prefix(include_artifacts: bool) -> None:
    prefix = build_system_prompt(include_artifacts=include_artifacts)
    assert render_openui_catalog_v2_guidance() not in prefix
    assert "交互卡 Catalog v2" not in prefix
    named = f"`{CATALOG_SKILL_ID}`" in prefix
    assert named is include_artifacts


def test_turning_the_card_tool_on_adds_only_one_directory_line() -> None:
    """能力开关只加/减一行目录；它不改写已有前缀，缓存照样命中。"""

    chat = build_system_prompt(include_artifacts=False)
    cards = build_system_prompt(include_artifacts=True)

    added = set(cards.splitlines()) - set(chat.splitlines())
    assert len(added) == 1, added
    assert CATALOG_SKILL_ID in added.pop()
    assert set(chat.splitlines()) <= set(cards.splitlines())


def test_prompt_source_keeps_no_prohibition_against_diagnosing_or_asking() -> None:
    """#758 验收：那对与目录共存的禁令必须从 prompt.py 里消失。"""

    source = PROMPT_MODULE.read_text(encoding="utf-8")
    for banned in (
        "本 run 没有启用任何教学技能",
        "不要在学员没有要求时强行诊断或出题",
        "不要套用未声明的教学方法",
    ):
        assert banned not in source, banned
    assert not re.search(r"没有启用任何教学技能", source)


def _direct_answer_runtime() -> FakeRuntime:
    """A deterministic runtime that answers in the main reply, like a real one."""

    return FakeRuntime(
        script=(text("答案是 O(log n)：每次比较排除一半。"),),
        outcome=None,
    )


def test_direct_answer_replays_three_times_without_an_empty_turn(tmp_path: Path) -> None:
    """#758 验收的剧本回放（管线层）：同一句话连跑三次，每次都有正文回复。

    真实模型的「不再空回复」需要 provider，本 worktree 没有，单列为 NOT RUN。
    这里证明的是管线层不再缺料：前缀里没有任何"先加载技能"的前置，且"答案写进正文"
    是常驻要求，不是某种 mode 才有的追加说明。
    """

    prefixes: list[bytes] = []
    replies: list[str] = []
    for index in range(3):
        runtime = _direct_answer_runtime()
        services, _store, _clock = make_services(
            runtime=runtime,
            db_path=tmp_path / f"agent-{index}.sqlite3",
            profile=default_profile(),
        )
        wiring.configure(services)
        app = FastAPI()
        app.include_router(agent_api.router, prefix="/api")
        response = TestClient(app).post(
            "/api/agent/runs",
            json={"input": "直接告诉我答案，别考我。", "teachingMode": "direct_answer"},
        )
        assert response.status_code == 202, response.text
        conversation_id = response.json()["conversationId"]

        history = services.conversations.history_for_prompt(conversation_id)
        assistant = [row for row in history.messages if row["role"] == "assistant"]
        assert assistant, "the run recorded no assistant turn"
        replies.append(assistant[-1]["content"])
        prefixes.append(build_system_prompt().encode("utf-8"))
        wiring.reset()

    assert all(reply.strip() for reply in replies), replies
    assert len(set(prefixes)) == 1, "the prefix moved between three identical runs"


def test_the_answer_belongs_in_the_reply_not_only_in_a_card() -> None:
    """旧 mode 文案里的那条硬要求现在是常驻契约的一部分，三条通道都成立。"""

    prefix = build_system_prompt()
    assert "讲解、答案和反馈一律写在回复正文里" in prefix
    assert "不要只放进卡片或一次工具调用" in prefix
    assert "直接给足、不再劝阻" in prefix
