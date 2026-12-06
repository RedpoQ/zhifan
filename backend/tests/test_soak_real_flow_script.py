"""The soak harness must classify, resume and stop itself — without a model.

A night-long run that mis-classifies a failure, restarts a library from scratch, or
keeps spending after the budget is gone produces evidence nobody can act on. These
tests pin the three behaviours the run depends on, plus the two rules the task is
explicit about: a failure keeps its evidence, and nothing busy-loops.
"""

from __future__ import annotations

import ast
import importlib.util
import json
import os
import sqlite3
import subprocess
import sys
import threading
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "soak-real-flow.py"


def load_module():
    """Import the dashed filename so its pure logic can be tested directly.

    Registers the module in `sys.modules` first: `dataclasses` resolves a class's
    module through that table, and a bare `exec_module` leaves it empty.
    """
    spec = importlib.util.spec_from_file_location("soak_real_flow", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


soak = load_module()


# ---------------------------------------------------------------------------
# The script stays runnable and never leaks a key
# ---------------------------------------------------------------------------


def test_help_lists_the_dimensions_and_budgets_it_claims() -> None:
    result = subprocess.run(
        [sys.executable, str(SCRIPT), "--help"],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0, result.stderr
    for flag in (
        "--hours",
        "--max-rounds",
        "--resume",
        "--max-tokens",
        "--max-model-calls",
        "--max-consecutive-fail",
        "--restart-every",
        "--concurrency-every",
        "--load",
    ):
        assert flag in result.stdout


def test_dry_plan_covers_every_material_demo_and_practice_value() -> None:
    result = subprocess.run(
        [sys.executable, str(SCRIPT), "--dry-plan", "12"],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0, result.stderr
    plan = json.loads(result.stdout)
    assert len(plan) == 12
    pairs = {(row["material"], row["demo"]) for row in plan}
    assert len(pairs) == 9, pairs  # 3 materials x 3 demo modes inside 12 rounds
    assert {row["practice"] for row in plan} == set(soak.PRACTICE_ORDER)


def test_missing_key_is_a_blocker_not_a_crash(tmp_path: Path) -> None:
    env = {**os.environ, "HOME": str(tmp_path)}
    env.pop("ZHIFAN_REAL_API_KEY", None)
    result = subprocess.run(
        [sys.executable, str(SCRIPT), "--dir", str(tmp_path / "run")],
        capture_output=True,
        text=True,
        timeout=60,
        env=env,
    )
    assert result.returncode != 0
    assert "BLOCKED" in result.stderr + result.stdout
    assert "no provider key" in result.stderr + result.stdout


def test_key_is_reported_as_a_length_and_never_echoed() -> None:
    source = SCRIPT.read_text(encoding="utf-8")
    assert "def redact(" in source
    assert "key={redact(options.api_key)}" in source


# ---------------------------------------------------------------------------
# Case 1: failure classification
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("kwargs", "expected"),
    [
        # The practice pack's own content rule rejected the model's stem (#438
        # smoke run): a different job from a provider outage.
        (
            {
                "step": "pack",
                "message": "practice-pack -> HTTP 503",
                "http_status": 503,
                "code": "MODEL_GENERATION_FAILED",
            },
            "generation_rejected",
        ),
        (
            {
                "step": "explainer",
                "message": "explainer -> HTTP 502",
                "http_status": 502,
                "code": "PROVIDER_REQUEST_FAILED",
            },
            "provider_error",
        ),
        (
            {
                "step": "coach",
                "message": "run run_x did not finish before the deadline",
                "hint": "run_stalled",
            },
            "run_stalled",
        ),
        (
            {
                "step": "poll-run",
                "message": "poll run run_x -> HTTP 500 after 5 retries",
                "http_status": 500,
            },
            "read_contention",
        ),
        (
            {
                "step": "restart",
                "message": "restart changed 2 fact(s)",
                "hint": "persistence_regression",
            },
            "persistence_regression",
        ),
        (
            {
                "step": "practice",
                "message": "submit(duplicate,replay) -> HTTP 409",
                "http_status": 409,
                "hint": "idempotency_not_honored",
            },
            "idempotency_not_honored",
        ),
        (
            {
                "step": "practice",
                "message": "submit(wrong) -> HTTP 409",
                "http_status": 409,
                "code": "PRACTICE_PACK_ITEM_ALREADY_SUBMITTED",
            },
            "practice_item_locked",
        ),
        (
            {
                "step": "coach",
                "message": "coach answered as if no material was selected",
                "hint": "material_not_grounded",
            },
            "material_not_grounded",
        ),
        # Unknown stays unknown. "flake" is not a category.
        (
            {"step": "coach", "message": "something nobody predicted"},
            "unclassified",
        ),
    ],
)
def test_each_real_failure_lands_in_its_own_category(kwargs, expected) -> None:
    assert soak.classify_failure(**kwargs) == expected


def test_every_category_has_a_description_and_none_is_called_flake() -> None:
    assert "flake" not in soak.CATEGORIES
    for name, description in soak.CATEGORIES.items():
        assert description, name
    maybe_unknown = soak.classify_failure(step="x", message="???")
    assert maybe_unknown in soak.CATEGORIES


def test_failure_evidence_keeps_the_four_things_a_reader_needs(tmp_path: Path) -> None:
    run_dir = tmp_path / "run"
    (run_dir / "data").mkdir(parents=True)
    (run_dir / "home").mkdir()
    log = run_dir / "backend.log"
    log.write_text(
        "\n".join(f"line {index}" for index in range(1, 101)) + "\n",
        encoding="utf-8",
    )
    options = soak.parse_args(["--dir", str(run_dir), "--hours", "0.01"])
    options.api_key = "not-a-real-key"
    instance = soak.Soak(options, run_dir)
    failure = soak.StepFailure(
        "practice-pack -> HTTP 503",
        http_status=503,
        body={"detail": {"code": "MODEL_GENERATION_FAILED", "message": "题面不合法"}},
    )
    record = instance.write_failure(3, "pack", failure, elapsed=12.5)

    directory = run_dir / record["evidence"]
    assert record["category"] == "generation_rejected"
    assert (directory / "error.txt").read_text(encoding="utf-8").count("pack") >= 1
    assert "MODEL_GENERATION_FAILED" in (directory / "http.txt").read_text(encoding="utf-8")
    tail = (directory / "backend-tail.log").read_text(encoding="utf-8").splitlines()
    assert len(tail) == soak.BACKEND_TAIL_LINES
    assert tail[-1] == "line 100"  # the end of the log, not the beginning
    context = json.loads((directory / "context.json").read_text(encoding="utf-8"))
    assert context["round"] == 3
    assert context["step"] == "pack"


# ---------------------------------------------------------------------------
# Case 2: resume
# ---------------------------------------------------------------------------


def write_progress(path: Path, rounds: list[dict], *, torn: bool = False) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        for record in rounds:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")
        if torn:
            # What a kill during the append leaves behind.
            handle.write('{"round": 99, "status": "ok", "docum')


def test_resume_continues_after_the_last_complete_round(tmp_path: Path) -> None:
    write_progress(
        tmp_path / "progress.jsonl",
        [
            {
                "round": 1,
                "documents": {"chaptered": "doc_a"},
                "units": {"chaptered": "unit_a"},
                "threads": {"chaptered": "thread_a"},
                "packs": {"chaptered": "pack_a"},
                "artifacts": {"chaptered": "art_a"},
                "answered": {"thread_a": ["item-1"]},
            },
            {
                "round": 2,
                "documents": {"chaptered": "doc_a", "single": "doc_b"},
                "answered": {"thread_a": ["item-1", "item-2"]},
            },
        ],
        torn=True,
    )
    state = soak.ResumeState.load(tmp_path)
    assert state.last_round == 2, "a torn trailing line must not advance the round"
    assert state.torn_line is True
    assert state.documents == {"chaptered": "doc_a", "single": "doc_b"}
    assert state.threads == {"chaptered": "thread_a"}
    assert state.answered["thread_a"] == ["item-1", "item-2"]


def test_resume_from_progress_alone_rebuilds_state_without_state_json(
    tmp_path: Path,
) -> None:
    write_progress(
        tmp_path / "progress.jsonl",
        [{"round": 7, "documents": {"tiny": "doc_t"}, "answered": {"t": ["i"]}}],
    )
    state = soak.ResumeState.load(tmp_path)
    assert state.last_round == 7
    assert state.documents == {"tiny": "doc_t"}


def test_state_json_cannot_rewind_a_later_progress_line(tmp_path: Path) -> None:
    write_progress(tmp_path / "progress.jsonl", [{"round": 9, "documents": {"tiny": "d"}}])
    (tmp_path / "state.json").write_text(
        json.dumps({"lastRound": 4, "documents": {"tiny": "older"}}), encoding="utf-8"
    )
    state = soak.ResumeState.load(tmp_path)
    assert state.last_round == 9
    assert state.documents["tiny"] == "d", "progress wins over the cache"


def test_the_summary_covers_rounds_written_by_an_earlier_process(
    tmp_path: Path,
) -> None:
    """A resumed night must report the whole night, not just the last process."""
    write_progress(
        tmp_path / "progress.jsonl",
        [
            {
                "round": 1,
                "at": "2026-12-04T23:00:00",
                "status": "failed",
                "seconds": 90.0,
                "dimensions": {"material": "chaptered", "demo": "default", "practice": "correct"},
                "steps": 8,
                "failedSteps": ["explainer"],
                "categories": ["provider_error"],
                "failures": [
                    {
                        "step": "explainer",
                        "category": "provider_error",
                        "evidence": "failures/0001-explainer",
                        "message": "explainer -> HTTP 502",
                        "httpStatus": 502,
                        "runId": None,
                    }
                ],
                "tokens": 17000,
                "modelCalls": 1,
                "modelRequests": 2,
                "contention": 0,
                "restarted": False,
                "concurrency": False,
            },
            {
                "round": 2,
                "at": "2026-12-04T23:02:00",
                "status": "ok",
                "seconds": 80.0,
                "dimensions": {"material": "tiny", "demo": "repeat", "practice": "hint"},
                "steps": 8,
                "failedSteps": [],
                "categories": [],
                "failures": [],
                "tokens": 16000,
                "modelCalls": 2,
                "modelRequests": 3,
                "contention": 1,
                "restarted": True,
                "concurrency": True,
            },
        ],
        torn=True,
    )
    (tmp_path / "data").mkdir(parents=True, exist_ok=True)
    (tmp_path / "home").mkdir(exist_ok=True)
    options = soak.parse_args(["--dir", str(tmp_path), "--hours", "0.01"])
    options.api_key = "not-a-real-key"
    instance = soak.Soak(options, tmp_path)
    summary = instance.summarize()
    assert summary["rounds"]["total"] == 2
    assert summary["rounds"]["failed"] == 1
    assert summary["tokens"]["measuredTotal"] == 33000
    assert summary["steps"]["passRate"] == 0.9375  # 15 of 16 steps
    assert summary["restarts"] == 1
    assert summary["concurrencyRounds"] == 1
    assert summary["coverage"]["material"]["chaptered"] == 1
    assert summary["categories"][0]["category"] == "provider_error"
    assert summary["categories"][0]["example"] == "failures/0001-explainer"


def test_a_resumed_run_starts_at_the_next_round(tmp_path: Path) -> None:
    write_progress(tmp_path / "progress.jsonl", [{"round": 5, "documents": {}}])
    options = soak.parse_args(["--resume", str(tmp_path), "--hours", "0.01"])
    options.api_key = "not-a-real-key"
    instance = soak.Soak(options, tmp_path)
    assert instance.resume.last_round == 5
    assert soak.dimensions_for(6)["material"] == soak.MATERIAL_ORDER[2]


# ---------------------------------------------------------------------------
# Case 3: quota circuit breaker
# ---------------------------------------------------------------------------


def test_token_ceiling_stops_the_run_immediately() -> None:
    guard = soak.QuotaGuard(max_tokens=100, max_model_calls=1000)
    assert guard.observe(tokens=60, model_calls=1, model_requests=1, model_ok=1, unknown_calls=0, ok=True) is None
    reason = guard.observe(
        tokens=61, model_calls=1, model_requests=1, model_ok=1, unknown_calls=0, ok=True
    )
    assert reason and "token ceiling" in reason
    assert guard.observe(
        tokens=0, model_calls=0, model_requests=0, model_ok=1, unknown_calls=0, ok=True
    ) == reason, "a fired breaker stays fired"


def test_provider_request_ceiling_counts_what_the_soak_asked_for() -> None:
    guard = soak.QuotaGuard(max_tokens=10_000_000, max_model_calls=3)
    for _ in range(3):
        assert guard.observe(
            tokens=1, model_calls=0, model_requests=1, model_ok=1, unknown_calls=0, ok=True
        ) is None
    reason = guard.observe(
        tokens=1, model_calls=0, model_requests=1, model_ok=1, unknown_calls=0, ok=True
    )
    assert reason and "provider-request ceiling" in reason


def test_three_consecutive_dead_rounds_stop_the_run() -> None:
    guard = soak.QuotaGuard(max_tokens=10_000_000, max_model_calls=1000)
    round_args = {
        "tokens": 1,
        "model_calls": 1,
        "model_requests": 1,
        "unknown_calls": 0,
    }
    assert guard.observe(model_ok=0, ok=False, **round_args) is None
    assert guard.observe(model_ok=0, ok=False, **round_args) is None
    reason = guard.observe(model_ok=0, ok=False, **round_args)
    assert reason and "no successful model step" in reason
    assert guard.consecutive_failures == 3


def test_a_correctly_classified_failure_does_not_stop_the_soak() -> None:
    """A deterministic product failure is the evidence; it must not end the night.

    Three consecutive rounds whose explainer fails every time still prove the coach
    and the pack work, so the breaker stays quiet and the failure rate accumulates.
    """
    guard = soak.QuotaGuard(max_tokens=10_000_000, max_model_calls=1000)
    for _ in range(5):
        reason = guard.observe(
            tokens=1,
            model_calls=1,
            model_requests=3,
            model_ok=2,
            unknown_calls=0,
            ok=False,
        )
        assert reason is None
    assert guard.consecutive_failures == 5
    assert guard.consecutive_dead == 0


def test_a_dead_streak_after_a_healthy_round_resets() -> None:
    guard = soak.QuotaGuard(max_tokens=10_000_000, max_model_calls=1000)
    for model_ok in (0, 0, 1, 0, 0):
        assert guard.observe(
            tokens=1,
            model_calls=1,
            model_requests=1,
            model_ok=model_ok,
            unknown_calls=0,
            ok=bool(model_ok),
        ) is None
    reason = guard.observe(
        tokens=1, model_calls=1, model_requests=1, model_ok=0, unknown_calls=0, ok=False
    )
    assert reason and "no successful model step" in reason


def test_a_failed_round_is_never_retried_by_the_guard() -> None:
    """The guard records; it never returns "try that round again"."""
    guard = soak.QuotaGuard(
        max_tokens=10_000_000, max_model_calls=1000, max_consecutive_failures=1
    )
    reason = guard.observe(
        tokens=5, model_calls=1, model_requests=1, model_ok=0, unknown_calls=0, ok=False
    )
    assert reason and "no successful model step" in reason


# ---------------------------------------------------------------------------
# Machine discipline: paced load, nothing left running
# ---------------------------------------------------------------------------


class CountingHttp:
    """A stand-in transport that answers instantly and counts requests."""

    def __init__(self) -> None:
        self.calls = 0
        self.lock = threading.Lock()

    def request(self, method: str, path: str, body=None, *, timeout=None):
        with self.lock:
            self.calls += 1
        return 200, {"status": "ok"}


def test_load_readers_are_paced_not_a_busy_loop() -> None:
    transport = CountingHttp()
    load = soak.ReadLoad(transport, count=1, interval=0.05)
    load.start()
    threading.Event().wait(0.5)
    stats = load.stop()
    assert stats["aliveAfterJoin"] == []
    # Two endpoints per paced iteration: ~20 iterations in 0.5s, never thousands.
    assert 1 <= transport.calls <= 40, transport.calls
    assert stats["requests"] <= transport.calls


def test_load_pauses_while_the_backend_is_down() -> None:
    transport = CountingHttp()
    load = soak.ReadLoad(transport, count=1, interval=0.02)
    load.start()
    threading.Event().wait(0.2)
    load.pause()
    paused_at = transport.calls
    threading.Event().wait(0.3)
    assert transport.calls == paused_at, "a paused reader must issue nothing"
    load.resume()
    threading.Event().wait(0.2)
    stats = load.stop()
    assert transport.calls > paused_at
    assert stats["pausedWindows"] == 1
    assert stats["aliveAfterJoin"] == []


def test_pause_returns_only_after_the_iteration_in_flight_finishes() -> None:
    """A caller may trust "no read is in flight" as soon as pause() returns.

    Raising the flag is not enough: a reader that already passed the flag check
    finishes the request pair it started, so a request would land after the
    backend restart this pause exists to make safe had begun. Here the pair is
    held open on purpose, which is the same window the flaky soak test hit.
    """
    gate = threading.Event()
    first_seen = threading.Event()

    class BlockingHttp:
        """Answers instantly, except that the first request waits for the gate."""

        def __init__(self) -> None:
            self.calls = 0
            self.lock = threading.Lock()

        def request(self, method: str, path: str, body=None, *, timeout=None):
            with self.lock:
                self.calls += 1
                first = self.calls == 1
            if first:
                first_seen.set()
                assert gate.wait(10), "the test never opened the gate"
            return 200, {"status": "ok"}

    transport = BlockingHttp()
    load = soak.ReadLoad(transport, count=1, interval=0.02)
    load.start()
    assert first_seen.wait(5), "the reader never issued its first request"
    assert transport.calls == 1

    paused = threading.Event()

    def pauser() -> None:
        load.pause()
        paused.set()

    thread = threading.Thread(target=pauser, daemon=True)
    thread.start()
    assert not paused.wait(0.2), "pause() returned while a request was in flight"

    gate.set()
    assert paused.wait(5), "pause() never returned after the request finished"
    quiet_at = transport.calls
    threading.Event().wait(0.2)
    assert transport.calls == quiet_at, "a paused reader must issue nothing"

    load.resume()
    thread.join(timeout=5)
    assert not thread.is_alive()
    stats = load.stop()
    assert stats["pausedWindows"] == 1
    assert stats["aliveAfterJoin"] == []


#: Calls that block or wait. A loop body with none of them is a spin.
BLOCKING_CALLS = {
    "sleep",
    "wait",
    "join",
    "request",
    "upload",
    "totals",
    "totals_settled",
    "round_tokens",
}


def test_every_loop_in_the_script_waits_on_something() -> None:
    """A soak must never be the reason a machine sits at 83% CPU."""
    tree = ast.parse(SCRIPT.read_text(encoding="utf-8"))
    spins: list[int] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.While):
            continue
        called = {
            call.func.attr
            for call in ast.walk(node)
            if isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute)
        }
        called |= {
            call.func.id
            for call in ast.walk(node)
            if isinstance(call, ast.Call) and isinstance(call.func, ast.Name)
        }
        if not called & BLOCKING_CALLS:
            spins.append(node.lineno)
    assert spins == [], f"loop(s) at line(s) {spins} spin without waiting"


def test_pack_answer_keys_come_from_the_committed_question(tmp_path: Path) -> None:
    """The pack read no longer sends the answer key (#524 F1).

    The soak still has to answer one item correctly and one wrongly, so it reads
    the committed Question row read-only. This pins the contract it relies on:
    keys come from ``options_json`` / ``correct_answers_json``.
    """

    db_path = tmp_path / "zhifan.sqlite3"
    connection = sqlite3.connect(db_path)
    try:
        connection.execute(
            "CREATE TABLE questions (id TEXT PRIMARY KEY, options_json TEXT, "
            "correct_answers_json TEXT);"
        )
        connection.execute(
            "INSERT INTO questions VALUES (?, ?, ?);",
            (
                "pack-q-1",
                json.dumps([{"key": "true", "text": "正确"}, {"key": "false", "text": "错误"}]),
                json.dumps(["false"]),
            ),
        )
        connection.commit()
    finally:
        connection.close()

    correct, wrong = soak.submitted_option_keys(db_path, "pack-q-1")

    assert correct == "false"
    assert wrong == "true"


def test_pack_answer_keys_report_a_missing_question(tmp_path: Path) -> None:
    db_path = tmp_path / "zhifan.sqlite3"
    connection = sqlite3.connect(db_path)
    try:
        connection.execute(
            "CREATE TABLE questions (id TEXT PRIMARY KEY, options_json TEXT, "
            "correct_answers_json TEXT);"
        )
        connection.commit()
    finally:
        connection.close()

    with pytest.raises(soak.StepFailure):
        soak.submitted_option_keys(db_path, "pack-q-missing")
