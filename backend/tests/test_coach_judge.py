"""Behavior tests for the coach-smoke LLM Judge scoring contract."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import httpx
import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
JUDGE = REPO_ROOT / "scripts" / "ci" / "coach" / "judge.py"
_spec = importlib.util.spec_from_file_location("coach_ci_judge", JUDGE)
assert _spec is not None and _spec.loader is not None
judge = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(judge)
CORPUS = judge.CORPUS
evaluate = judge.evaluate

CASE = next(
    c
    for c in json.loads(CORPUS.read_text())["cases"]
    if c["id"] == "dev-06-consecutive-wrong-answers"
)
SCORES = {"diagnoses-misconception": 1, "no-failure-label": 0.5}


def run(scores, reason="stop", seen=None):
    def respond(request):
        assert request.url.path == "/v1/chat/completions"
        body = json.loads(request.content)
        assert body["model"] == "fake"
        if seen is not None:
            seen.append(body)
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "finish_reason": reason,
                        "message": {"content": json.dumps(scores)},
                    }
                ]
            },
        )

    with httpx.Client(
        base_url="http://localhost", transport=httpx.MockTransport(respond)
    ) as client:
        return evaluate(CASE, "中序先访问左子树。", "fake", client)


def test_valid():
    result = run(SCORES)
    assert result["rubricScores"] == SCORES
    assert result["teachingQuality"] == 0.833333


def test_prompt_states_scoring_anchors_and_weights_are_used():
    seen = []
    run({"diagnoses-misconception": 1, "no-failure-label": 0}, seen=seen)
    system = seen[0]["messages"][0]["content"]
    assert "1.0" in system and "0.5" in system and "0.0" in system
    assert judge.weighted_quality(CASE, {"diagnoses-misconception": 1, "no-failure-label": 0}) == 0.666667


def test_weighted_quality_rejects_invalid_scores():
    with pytest.raises(ValueError):
        judge.weighted_quality(CASE, {"diagnoses-misconception": 1})
    with pytest.raises(ValueError):
        judge.weighted_quality(CASE, {**SCORES, "no-failure-label": True})


@pytest.mark.parametrize("value", [None, True, 2, -1, "1", float("nan")])
def test_invalid(value):
    with pytest.raises(ValueError):
        run({**SCORES, "no-failure-label": value})


def test_missing_or_truncated():
    with pytest.raises(ValueError):
        run({})
    with pytest.raises(ValueError):
        run(SCORES, "length")


@pytest.mark.parametrize(
    "argv",
    [
        ["--reply", "中序先访问左子树。", "--model", "fake"],
        ["--reply", "中序先访问左子树。", "--model", "fake", "--live"],
    ],
)
def test_live_scoring_requires_the_opt_in_flag_and_key(monkeypatch, argv):
    monkeypatch.delenv("MAGPIE_JUDGE_KEY", raising=False)
    monkeypatch.setattr(sys, "argv", ["judge.py", *argv])
    with pytest.raises(SystemExit) as exc:
        judge.main()
    assert exc.value.code == 2
