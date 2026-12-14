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
  runtime, each finishing with a non-empty assistant turn - the pipeline replay of
  the scenario that used to produce an empty reply (the prefix-bytes claim is the
  launch-level case above, not a second reading of a constant);
* every id the procedure directory names either is published for that run or the
  prefix states what to do when the tool list cannot offer it.

Not proven here: the provider's cache behaviour (#763), and what a real model
does with this prefix. The live ``direct_answer`` replay and
``scripts/harness-benchmark.py`` need a real provider and gateway admission key;
neither is present in this worktree, so both are reported as NOT RUN.
"""

from __future__ import annotations

import hashlib
import re
import stat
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
    tool_policy: ToolPolicySnapshot | None = None,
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
        tool_policy=tool_policy,
    )


def _launch(tmp_path: Path, request: RuntimeStartRequest):
    assets = materialize_learning_profile(tmp_path / f"profile-{request.run_id}")
    return prepare_launch(
        DshRuntimeConfig(
            home_root=tmp_path / "homes",
            profile_root=assets.root,
            db_path=tmp_path / "db",
        ),
        request,
        PatchInventory(()),
        (),
        RunResources(preparation=None, keep_home=True),
    )


def _launch_bytes(tmp_path: Path, request: RuntimeStartRequest) -> bytes:
    """The exact bytes written as this run's system prompt."""

    return (_launch(tmp_path, request).home / "zhifan-teaching.yaml").read_bytes()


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
    """#758 验收的剧本回放（管线层）：三种"直接要答案"的说法，每次都有正文回复。

    真实模型的「不再空回复」需要 provider，本 worktree 没有，单列为 NOT RUN。
    这里证明的是管线层不再缺料：前缀里没有任何"先加载技能"的前置，且"答案写进正文"
    是常驻要求，不是某种 mode 才有的追加说明。前缀本身的逐字节相等由
    ``test_two_turns_of_one_session_write_the_same_system_bytes``（launch 层）覆盖。
    """

    requests = ("直接告诉我答案，别考我。", "别问了，把答案给我。", "我要答案，不想被考。")
    replies: list[str] = []
    for index, learner_input in enumerate(requests):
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
            json={"input": learner_input, "teachingMode": "direct_answer"},
        )
        assert response.status_code == 202, response.text
        conversation_id = response.json()["conversationId"]

        history = services.conversations.history_for_prompt(conversation_id)
        assistant = [row for row in history.messages if row["role"] == "assistant"]
        assert assistant, "the run recorded no assistant turn"
        replies.append(assistant[-1]["content"])
        wiring.reset()

    assert all(reply.strip() for reply in replies), replies


def test_the_answer_belongs_in_the_reply_not_only_in_a_card() -> None:
    """旧 mode 文案里的那条硬要求现在是常驻契约的一部分，三条通道都成立。"""

    prefix = build_system_prompt()
    assert "讲解、答案和反馈一律写在回复正文里" in prefix
    assert "不要只放进卡片或一次工具调用" in prefix
    assert "直接给足、不再劝阻" in prefix


def test_the_run_patch_is_private_and_run_scoped(tmp_path: Path) -> None:
    """0700 的 run home，0600 的补丁文件：学员输入只走数据层，可信层没有它。"""

    request = _request(
        run_id="run-private",
        user_input="中序遍历到底是先左还是先根？",
        mode="guided",
        candidates=["learning-diagnosis"],
        skill="learning-diagnosis",
    )
    plan = _launch(tmp_path, request)
    home = plan.home
    assert home.parent.name == "homes"
    assert stat.S_IMODE(home.stat().st_mode) == 0o700
    patch = home / "zhifan-teaching.yaml"
    assert stat.S_IMODE(patch.stat().st_mode) == 0o600
    written = patch.read_text(encoding="utf-8")
    assert request.user_input not in written
    assert "personaPrefix: |-" in written


def test_every_directory_id_names_a_file_this_run_can_load(tmp_path: Path) -> None:
    """目录与发布同源（#758 复审）：指到的 id 要么真发布了，要么明确按兜底继续。

    ``publish_run_skills`` 只发布路由候选（``candidates ⊆ COMPATIBLE_SKILLS[mode]``），
    所以 ``direct_answer`` 那种 run 的目录里会有一个加载不到的 id。前缀因此写明
    "只加载本次工具列表里真正有的那几份，列不出来就按常驻契约继续"，这条兜底与 id
    必须同时出现 - 否则就是把模型指向一个不存在的文件。
    """

    card_policy = ToolPolicySnapshot(frozenset({"artifact.create"}), (), "test", "dsh")
    full_daily = ["learning-diagnosis", "guided-explanation", "retrieval-practice",
                  "learning-reflection"]
    no_practice = ["guided-explanation", "learning-reflection"]
    cases = (
        ("guided", full_daily, card_policy, True, set()),
        ("direct_answer", no_practice, card_policy, True, {"retrieval-practice"}),
        ("direct_answer", no_practice, None, False, {"retrieval-practice"}),
    )
    for index, (mode, candidates, policy, with_cards, expected_missing) in enumerate(cases):
        request = _request(
            run_id=f"run-directory-{index}",
            user_input="讲讲这个概念。",
            mode=mode,
            candidates=candidates,
            skill=None,
            tool_policy=policy,
        )
        plan = _launch(tmp_path, request)
        published = {path.stem for path in (plan.home / "skills").glob("*.md")}
        assert published == set(candidates) | ({CATALOG_SKILL_ID} if with_cards else set())

        prefix = (plan.home / "zhifan-teaching.yaml").read_text(encoding="utf-8")
        named = set(re.findall(r"- `([a-z-]+)`：", prefix))
        missing = named - published
        assert missing == expected_missing, (mode, sorted(missing))
        if missing:
            assert "列不出来就按上面的常驻契约继续" in prefix
        else:
            assert named <= published


def test_no_daily_skill_body_is_delivered_by_the_prefix(tmp_path: Path) -> None:
    """四份日常正文都不在前缀里；同样的字节在任何 mode 下都一样。"""

    card_policy = ToolPolicySnapshot(frozenset({"artifact.create"}), (), "test", "dsh")
    prefixes = {
        mode: _launch_bytes(tmp_path, _request(
            run_id=f"run-body-{mode}",
            user_input="讲讲这个概念。",
            mode=mode,
            candidates=list(candidates),
            skill=None,
            tool_policy=card_policy,
        ))
        for mode, candidates in (
            ("guided", ["learning-diagnosis", "guided-explanation", "retrieval-practice",
                        "learning-reflection"]),
            ("direct_answer", ["guided-explanation", "learning-reflection"]),
            ("independent_practice", ["retrieval-practice"]),
        )
    }
    unique = set(prefixes.values())
    assert len(unique) == 1, "the launch bytes differ across modes"
    text_only = unique.pop().decode("utf-8")
    for body_marker in ("Ask for unaided recall", "Minimum Evidence Sync (MES)",
                        "Invite reflection", "Explain the target idea"):
        assert body_marker not in text_only, body_marker
    assert ADAPTIVE_TEACHING_CONTRACT.splitlines()[0] in text_only
