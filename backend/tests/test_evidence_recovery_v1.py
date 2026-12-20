from __future__ import annotations

import pytest
from fastapi import HTTPException

from app.api.agent_context_request import central_workbench
from app.services.agent.central_workbench import render_central_workbench_section
from app.services.study_thread_continuity import derive_read_only_recovery_projection


def _valid_practice_context() -> dict[str, object]:
    return {
        "centralWorkbench": {
            "threadId": "thread-1",
            "tab": "challenge",
            "artifact": None,
            "practiceItem": {
                "itemId": "pack-item-1",
                "kind": "true_false",
                "prompt": "二叉树中某个结点的左右子结点互换后，得到的仍是同一棵二叉树。",
                "visibleOptions": [
                    {"key": "true", "label": "正确"},
                    {"key": "false", "label": "错误"},
                ],
                "attemptCount": 0,
                "hintViewed": False,
            },
        }
    }


def test_central_workbench_practice_item_enabled_by_default(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("ZHIFAN_EVIDENCE_RECOVERY_V1", raising=False)
    parsed = central_workbench(_valid_practice_context(), expected_thread_id="thread-1")
    assert parsed is not None
    assert parsed["practiceItem"] is not None
    assert parsed["practiceItem"]["itemId"] == "pack-item-1"
    rendered = render_central_workbench_section(parsed)
    assert "防剧透保护隐藏" in rendered
    assert "当前中央没有可读取的工件" not in rendered


def test_central_workbench_option_a_hides_stem_at_zero_attempts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("ZHIFAN_EVIDENCE_RECOVERY_V1", raising=False)
    parsed = central_workbench(_valid_practice_context(), expected_thread_id="thread-1")
    assert parsed is not None
    assert parsed["practiceItem"]["itemId"] == "pack-item-1"
    assert parsed["practiceItem"]["prompt"] is None
    assert parsed["practiceItem"]["visibleOptions"] == []
    rendered = render_central_workbench_section(parsed)
    assert "防剧透保护隐藏" in rendered
    assert "二叉树中某个结点的左右子结点互换后" not in rendered


def test_central_workbench_exposes_stem_after_first_attempt(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("ZHIFAN_EVIDENCE_RECOVERY_V1", raising=False)
    ctx = _valid_practice_context()
    ctx["centralWorkbench"]["practiceItem"]["attemptCount"] = 1
    parsed = central_workbench(ctx, expected_thread_id="thread-1")
    assert parsed is not None
    assert parsed["practiceItem"]["prompt"] is not None
    rendered = render_central_workbench_section(parsed)
    assert "二叉树中某个结点的左右子结点互换后" in rendered
    assert "true: 正确 | false: 错误" in rendered
    assert "精准复盘错因" in rendered


def test_central_workbench_exposes_stem_when_reveal_requested(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("ZHIFAN_EVIDENCE_RECOVERY_V1", raising=False)
    ctx = _valid_practice_context()
    ctx["centralWorkbench"]["practiceItem"]["revealRequested"] = True
    parsed = central_workbench(ctx, expected_thread_id="thread-1")
    assert parsed is not None
    assert parsed["practiceItem"]["prompt"] is not None
    assert parsed["practiceItem"]["revealRequested"] is True
    rendered = render_central_workbench_section(parsed)
    assert "二叉树中某个结点的左右子结点互换后" in rendered
    assert "教练已讲 · 需回看 / 非独立掌握" in rendered
    assert "请直接讲清正确答案" in rendered


@pytest.mark.parametrize(
    "forbidden_key,forbidden_value",
    [
        ("correctKey", "false"),
        ("correctKeys", ["false"]),
        ("expectedAnswer", "错误"),
        ("noteTakeaway", "左右子结点有次序"),
        ("correctExplanation", "互换后是另一棵树"),
        ("isCorrect", True),
    ],
)
def test_central_workbench_rejects_protected_answer_fields(
    monkeypatch: pytest.MonkeyPatch,
    forbidden_key: str,
    forbidden_value: object,
) -> None:
    monkeypatch.delenv("ZHIFAN_EVIDENCE_RECOVERY_V1", raising=False)
    ctx = _valid_practice_context()
    ctx["centralWorkbench"]["practiceItem"][forbidden_key] = forbidden_value
    with pytest.raises(HTTPException) as exc_info:
        central_workbench(ctx, expected_thread_id="thread-1")
    assert exc_info.value.status_code == 422


def test_central_workbench_rejects_is_correct_inside_visible_options(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("ZHIFAN_EVIDENCE_RECOVERY_V1", raising=False)
    ctx = _valid_practice_context()
    ctx["centralWorkbench"]["practiceItem"]["visibleOptions"][0]["isCorrect"] = False
    with pytest.raises(HTTPException) as exc_info:
        central_workbench(ctx, expected_thread_id="thread-1")
    assert exc_info.value.status_code == 422


def test_derive_read_only_recovery_projection_respects_flag_and_manual_override(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    empty_thread = {
        "title": "数据结构的二叉树",
        "problem_statement": "数据结构的二叉树",
        "checkpoint_summary": None,
        "next_action": None,
    }
    monkeypatch.delenv("ZHIFAN_EVIDENCE_RECOVERY_V1", raising=False)
    off = derive_read_only_recovery_projection(
        empty_thread, unfinished_practice_item_id="item-2"
    )
    assert off["derived"] is False
    assert off["checkpointSummary"] is None
    assert off["nextAction"] is None

    monkeypatch.setenv("ZHIFAN_EVIDENCE_RECOVERY_V1", "1")
    on = derive_read_only_recovery_projection(
        empty_thread, unfinished_practice_item_id="item-2"
    )
    assert on["derived"] is True
    assert "item-2" in on["nextAction"]
    assert on["targetTab"] == "challenge"

    manual_thread = {
        "title": "子网掩码课题",
        "problem_statement": "子网掩码怎么算",
        "checkpoint_summary": "已完成 /24 判断",
        "next_action": "练习 /26 边界",
    }
    manual = derive_read_only_recovery_projection(
        manual_thread, unfinished_practice_item_id="item-9"
    )
    assert manual["derived"] is False
    assert manual["checkpointSummary"] == "已完成 /24 判断"
    assert manual["nextAction"] == "练习 /26 边界"
