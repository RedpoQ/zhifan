"""The budget table has one owner, and the frontend's copy must be derived from it.

Rule G13 (``tests/test_model_budget_gate.py``) keeps the *call sites* honest: a
model call passes ``app.services.model_budget``'s row and nothing else. This file
keeps the *declaration* honest, in the four ways that can silently rot:

1. the committed frontend table still matches what the registry produces;
2. every registry row is reachable by name (the generator and the gate both key
   on ``Budget.action``) and the row's own numbers are the ones the action sends;
3. a route whose backend budget is longer than the transport default has a
   frontend window covering it -- the #149 R-02 failure is a frontend that gives
   up while the backend still runs;
4. the measured relationships the product depends on are still true: the
   practice pack's window covers two full attempts, and question generation (the
   action #522 fixed) still exceeds the generic budget that truncated it.

Nothing here is a style rule. Each assertion names the failure it prevents.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

from app.services import model_budget

ROOT = Path(__file__).resolve().parents[2]
GENERATOR = ROOT / "backend" / "scripts" / "generate_model_budgets.py"
GENERATED = ROOT / "frontend" / "src" / "lib" / "model-budgets.generated.ts"

#: The frontend transport's hard timeout for a request that declares no
#: ``timeoutMs`` (``docs/DESKTOP_IPC_PROTOCOL.md`` §5). A backend budget longer
#: than this on a route without a declared window is the #149 R-02 bug.
TRANSPORT_DEFAULT_MS = 60_000


def _generator():
    """Import the dashed script so its renderer can be compared, not copied."""

    spec = importlib.util.spec_from_file_location("generate_model_budgets", GENERATOR)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_generated_frontend_table_matches_the_registry() -> None:
    generator = _generator()

    assert GENERATED.is_file(), (
        f"{GENERATED} is missing; run python3 backend/scripts/generate_model_budgets.py"
    )
    assert GENERATED.read_text(encoding="utf-8") == generator.render(), (
        "the committed frontend budget table is stale; "
        "run python3 backend/scripts/generate_model_budgets.py"
    )


def test_generator_writes_the_file_the_frontend_imports() -> None:
    generator = _generator()

    assert generator.TARGET == GENERATED
    assert "不要手改" in generator.render(), "the header must say the file is generated"


def test_registry_rows_are_unique_and_complete() -> None:
    actions = [row.action for row in model_budget.ACTIONS]

    assert len(actions) == len(set(actions)), actions
    assert model_budget.BY_ACTION == {row.action: row for row in model_budget.ACTIONS}
    assert set(model_budget.BY_ACTION) == {
        "explainer",
        "question_generation",
        "practice_pack",
        "challenge_prompt",
        "response_commentary",
        "ai_learning_tasks",
        "document_answer",
        "chat_probe",
    }


@pytest.mark.parametrize("row", model_budget.ACTIONS, ids=lambda row: row.action)
def test_every_row_declares_a_positive_budget_timeout_and_cites_evidence(row) -> None:
    assert row.max_tokens >= 1
    assert row.timeout_seconds > 0
    assert row.attempts >= 1
    assert row.evidence.strip(), f"{row.action}: a number without a measurement is a guess"
    assert row.request_seconds == row.timeout_seconds * row.attempts


def test_no_model_action_outlives_a_route_that_declares_no_window() -> None:
    """Only actions with a generated frontend window may exceed the IPC default."""

    windowed = {"explainer", "question_generation", "practice_pack"}

    for row in model_budget.ACTIONS:
        if row.action in windowed:
            continue
        assert row.request_seconds * 1000 <= TRANSPORT_DEFAULT_MS, (
            f"{row.action} requests {row.request_seconds * 1000:.0f} ms but has no "
            "declared frontend window; the transport would give up at "
            f"{TRANSPORT_DEFAULT_MS} ms while the backend still runs (#149 R-02)"
        )


def test_practice_pack_window_covers_both_attempts() -> None:
    pack = model_budget.PRACTICE_PACK

    assert pack.attempts == 2, "the retry is part of the declaration, not a caller knob"
    assert pack.request_seconds * 1000 == 240_000


def test_question_generation_still_exceeds_the_budget_that_truncated_it() -> None:
    """#522: 2400 stopped the reply at 1272 characters, mid-string."""

    budget = model_budget.QUESTION_GENERATION

    assert budget.max_tokens >= 6000
    assert budget.timeout_seconds >= 60
    assert budget.max_tokens > 2400


def test_declared_timeouts_are_whole_seconds_the_generator_can_print() -> None:
    """The generated file is read by a human; ``120.0`` there would be noise."""

    for row in model_budget.ACTIONS:
        assert float(row.timeout_seconds).is_integer(), row.action
