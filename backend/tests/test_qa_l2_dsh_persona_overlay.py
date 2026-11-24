"""QA-COACH-EVAL-02 · L2 DSH 可信层：per-run ``personaPrefix`` overlay。

协议方向（协调方 2026-11-24）：DSH 每次 Run 起新进程，启动前写一个**私有**
personaPrefix overlay，内容只允许：产品 persona + 有效 mode + 确定性选中 Skill 的
受控正文。用户输入、资料、历史、交互卡（artifact_create）指引一律留在
``session/prompt``（不可信数据层）。

因此证据必须分两层读，不能只看 user turn 或只看 flag：

* **launch 层**：``--patch`` 实际文件内容（fixture 在启动瞬间读字节落盘）；
* **user turn 层**：``session/prompt`` 的 contentBlocks。

本文件先钉住"捕获层真的拿到了字节"（当前分支成立），再把上面那条协议写成
feature-detect 的契约用例：overlay 里还没有选中 Skill 正文时，用例**skip** 并写明
"协议已定、生产未实现"，绝不伪装成通过。真实 DSH 二进制在本环境未发现，
真实二进制验收单列为 NOT RUN。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from app.services.agent.prompt import (
    PRODUCT_PERSONA,
    SECTION_QUESTION,
    STRUCTURED_TEACHING_GUIDANCE,
    render_openui_catalog_v2_guidance,
)
from app.services.agent.runtime_assembly import persona_patch_text
from app.services.agent.skills.loader import skill_body
from app.services.agent.teaching import mode_instruction, TeachingMode
from tests.support.dsh_capture import (
    patch_snapshots,
    persona_overlay_texts,
    prompt_texts,
)
from tests.support import runtime_fixtures as fx

INPUT = fx.INPUT
LEARNING_CONTEXT = fx.LEARNING_CONTEXT
_dsh_prompt = fx.dsh_logs
_dsh_runtime = fx.dsh_runtime
_snapshot = fx.snapshot
_start_run = fx.start_run
from app.services.agent.tools import build_default_catalog
from app.storage import init_database

SELECTED_SKILL = "learning-diagnosis"
SELECTED_BODY = skill_body(SELECTED_SKILL)
MODE = TeachingMode.GUIDED

PENDING_REASON = (
    "协议方向已定、生产未实现（本轮后端将给出只读 SHA）：DSH 目前仍用启动期静态 persona "
    "patch + user turn 契约；per-run personaPrefix overlay（persona + mode + 选中 Skill 正文）"
    "尚未落地。实现后本用例会真正执行。"
)

#: What must never enter the trusted overlay: learner data, material, history,
#: and the interactive-card guidance (it is a capability, not the trust layer).
FORBIDDEN_IN_OVERLAY = (
    "我不太懂二叉树的中序遍历",                        # the learner's words
    "中序遍历：左子树 → 根 → 右子树。",               # the selected material
    "先复习一下遍历的定义。",                          # prior transcript
    "artifact_create",
    "交互卡 Catalog v2",
    "输出与交互工作区要求",
    SECTION_QUESTION,
)


def _run_dsh(tmp_path: Path):
    db_path = tmp_path / "index" / "zhifan.sqlite3"
    init_database(db_path)
    catalog = build_default_catalog()
    prompt_log, call_log = _dsh_prompt(tmp_path)
    runtime, _ = _dsh_runtime(tmp_path, prompt_log=prompt_log, call_log=call_log)
    config = _snapshot("https://api.example.invalid", protocol="dsh-adapter",
                       provider="deepseek-official")
    _, record, settled = _start_run(runtime, db_path=db_path, config=config, catalog=catalog)
    assert settled.state == "completed", settled
    return prompt_log


def _overlay_implemented(log: Path) -> bool:
    """A per-run overlay exists once the selected body reaches the patch layer."""

    return any(SELECTED_BODY in overlay for overlay in persona_overlay_texts(log))


def test_launch_capture_reads_the_actual_patch_bytes(tmp_path: Path) -> None:
    """捕获层自证：launch 时读到的补丁字节就是产品写出的静态补丁。"""

    log = _run_dsh(tmp_path)
    snapshots = patch_snapshots(log)
    assert len(snapshots) == 1, snapshots
    texts = [patch["text"] for patch in snapshots[0]]
    # Version strategy: 2 patches = static assembly only (pre-overlay build);
    # 3 = convergence + static persona + this run's teaching overlay.
    assert 2 <= len(texts) <= 3, texts
    assert texts[1] == persona_patch_text()
    overlays = persona_overlay_texts(log)
    assert overlays[0] == PRODUCT_PERSONA
    if len(texts) == 2:
        assert overlays == [PRODUCT_PERSONA]
    # And the user turn is the only place per-run teaching text lives today.
    user_turn = "\n".join(prompt_texts(log))
    assert INPUT in user_turn
    assert LEARNING_CONTEXT["material"]["excerpt"] in user_turn


def test_per_run_persona_overlay_carries_persona_mode_and_selected_skill_only(
    tmp_path: Path,
) -> None:
    """可信层 = persona + 有效 mode + 选中 Skill 正文；其余全部留在数据层。"""

    log = _run_dsh(tmp_path)
    if not _overlay_implemented(log):
        pytest.skip(PENDING_REASON)

    overlays = persona_overlay_texts(log)
    assert overlays, "no personaPrefix patch was captured"
    overlay = overlays[-1]

    assert overlay.startswith(PRODUCT_PERSONA), "product persona must stay first"
    assert f"Mode ({MODE.value})" in overlay
    assert mode_instruction(MODE) in overlay
    assert SELECTED_BODY in overlay
    # Exactly one skill body, and it is the routed one.
    for other in ("guided-explanation", "retrieval-practice", "learning-reflection"):
        assert skill_body(other) not in overlay, other

    for forbidden in FORBIDDEN_IN_OVERLAY:
        assert forbidden not in overlay, f"trusted overlay leaked: {forbidden!r}"

    # The data layer keeps the data and the question, and no teaching contract.
    user_turn = "\n".join(prompt_texts(log))
    assert SECTION_QUESTION in user_turn
    assert INPUT in user_turn
    assert PRODUCT_PERSONA not in user_turn
    assert SELECTED_BODY not in user_turn
    assert mode_instruction(MODE) not in user_turn
    assert STRUCTURED_TEACHING_GUIDANCE not in user_turn
    assert render_openui_catalog_v2_guidance() not in user_turn


def test_persona_overlay_is_private_and_run_scoped(tmp_path: Path) -> None:
    """overlay 必须是每 Run 的私有文件，不能复用启动期那份静态补丁。"""

    log = _run_dsh(tmp_path)
    if not _overlay_implemented(log):
        pytest.skip(PENDING_REASON)

    snapshots = patch_snapshots(log)
    assert len(snapshots) == 1
    persona_patches = [patch for patch in snapshots[0]
                       if "personaPrefix: |-" in (patch.get("text") or "")]
    # Two overlays can declare personaPrefix: the static startup persona and this
    # run's overlay. The run-scoped one is the one under the run's home.
    run_scoped = [patch for patch in persona_patches
                  if Path(patch["path"]).parent.parent.name == "homes"]
    assert len(run_scoped) == 1, [patch["path"] for patch in persona_patches]
    path = Path(run_scoped[0]["path"])
    # Run-scoped, not the static assembly artifact: the overlay lives inside this
    # run's private DSH home, under the homes root. Two shipped names are legal
    # (a renamed ``persona.patch.yml`` or a dedicated ``zhifan-teaching.yaml``).
    assert path.name in {"persona.patch.yml", "zhifan-teaching.yaml"}, path
    assert path.parent.parent.name == "homes", path
    assert path.exists() is False or (path.stat().st_mode & 0o777) & 0o077 == 0, path
