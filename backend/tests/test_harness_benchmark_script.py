"""The harness benchmark driver's own arithmetic: what it reads and how it splits it.

A benchmark that quietly counts the wrong rows is worse than no benchmark, so the
parts that turn records into numbers are tested against fixed records here. The
six scenarios themselves need a real gateway and a real runtime; they stay a
manual run, per `docs/reports/HARNESS_BENCHMARK_V1_2026-12-09.md`.
"""

from __future__ import annotations

import importlib.util
import json
import sqlite3
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "harness-benchmark.py"


def _load():
    spec = importlib.util.spec_from_file_location("harness_benchmark", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    # ``@dataclass`` reads its own module out of ``sys.modules`` while it builds
    # the class, and this module imports the real-flow driver at import time.
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


BENCH = _load()


def _scenario(name: str, kind_windows: list[tuple[str, float, float]]):
    scenario = BENCH.Scenario(name, f"magpie-zhifan-bench-{name}", "some/model")
    for step_name, started, ended in kind_windows:
        step = BENCH.Step(step_name, "coach" if step_name.startswith("coach") else "direct")
        step.started, step.ended, step.ok = started, ended, True
        scenario.steps.append(step)
    return scenario


def _stamp(epoch: float) -> str:
    """The driver compares wall-clock text, so fixtures use its own formatter."""

    return BENCH._iso(epoch)


def _row(stamp: str, *, agent: str, tokens: int, cache: int = 0, status: int = 200, ms: int = 100):
    return {
        "t": f"{stamp}.1234567+08:00",
        "agent": agent,
        "in": tokens,
        "cache_read": cache,
        "status": status,
        "ms": ms,
        "session": "conversation-1",
        "stop": "stop",
        "up_parts": {"system": 10},
    }


def test_thread_from_reads_both_answer_shapes() -> None:
    bundle = {"status": "applied", "bundle": {"thread": {"id": "thread-1", "conversationId": "conversation-1"}}}
    assert BENCH.thread_from(bundle) == ("thread-1", "conversation-1")
    flat = {"threadId": "thread-2", "thread": {"conversationId": "conversation-2"}}
    assert BENCH.thread_from(flat) == ("thread-2", "conversation-2")
    assert BENCH.thread_from({}) == (None, None)


def test_summarise_splits_paths_by_its_own_step_windows() -> None:
    scenario = _scenario(
        "free",
        [("coach-1", 1_000.0, 1_100.0), ("pack", 1_200.0, 1_300.0)],
    )
    agent = scenario.agent
    rows = [
        _row(_stamp(1_005.0), agent=agent, tokens=1000, cache=500),   # inside coach-1
        _row(_stamp(1_050.0), agent=agent, tokens=2000, cache=1000),  # inside coach-1
        _row(_stamp(1_250.0), agent=agent, tokens=400, cache=0),      # inside pack
        _row(_stamp(1_005.0), agent="someone-else", tokens=99999),    # another agent
        _row(_stamp(9_000.0), agent=agent, tokens=54321),             # long after the run
    ]
    facts = BENCH.summarise(scenario, rows)
    assert facts["coach"]["requests"] == 2
    assert facts["coach"]["initialContext"] == 1000
    assert facts["coach"]["maxContext"] == 2000
    assert facts["coach"]["turnGrowthMedian"] == 1000
    assert facts["direct"]["requests"] == 1
    assert facts["allRequests"]["requests"] == 3
    assert facts["rowsReturnedByGateway"] == 5


def test_summarise_never_lets_another_agent_into_a_path() -> None:
    scenario = _scenario("skill", [("coach-1", 1_000.0, 1_100.0)])
    rows = [_row(_stamp(1_005.0), agent="zhifan", tokens=1000)]
    facts = BENCH.summarise(scenario, rows)
    assert facts["coach"]["requests"] == 0
    assert facts["allRequests"]["requests"] == 0


def test_cache_hit_rate_weighs_cache_against_prompt_tokens() -> None:
    scenario = _scenario("long", [("coach-1", 1_000.0, 1_100.0)])
    rows = [
        _row(_stamp(1_005.0), agent=scenario.agent, tokens=1000, cache=3000),
    ]
    facts = BENCH.summarise(scenario, rows)
    assert facts["coach"]["cacheHitRate"] == 0.75


def test_tool_facts_counts_only_settled_calls() -> None:
    scenario = BENCH.Scenario("artifact", "magpie-zhifan-bench-artifact", "some/model")
    scenario.tool_calls = [
        {"run": "run-1", "tool": "skill", "ok": True},
        {"run": "run-1", "tool": "note.create", "ok": True},
        {"run": "run-2", "tool": "artifact_create", "ok": False, "result": "boom"},
        {"run": "run-3", "tool": "artifact_create", "ok": None},  # proposed, never answered
    ]
    facts = BENCH.tool_facts(scenario)
    assert facts["calls"] == 3
    assert facts["ok"] == 2
    assert facts["successRate"] == round(2 / 3, 4)
    # the unsettled proposal is a call the run never answered, so it is not a
    # result: it stays out of the per-tool counts and out of the success rate.
    assert facts["byTool"] == {"artifact_create": 1, "note.create": 1, "skill": 1}
    assert facts["errors"] == [{"tool": "artifact_create", "result": "boom"}]


def test_answer_keys_reads_the_isolated_database_read_only(tmp_path: Path) -> None:
    index = tmp_path / "index"
    index.mkdir()
    db = index / "zhifan.sqlite3"
    connection = sqlite3.connect(db)
    connection.execute(
        "CREATE TABLE questions (id TEXT PRIMARY KEY, options_json TEXT, correct_answers_json TEXT);"
    )
    connection.execute(
        "INSERT INTO questions VALUES (?, ?, ?);",
        ("question-1", json.dumps([{"key": "A"}, {"key": "B"}]), json.dumps(["B"])),
    )
    connection.commit()
    connection.close()

    item = {"questionId": "question-1"}
    assert BENCH.answer_keys(tmp_path, item) == ("B", "A")
    # a question the driver cannot see is reported, never guessed
    assert BENCH.answer_keys(tmp_path, {"questionId": "missing"}) == (None, None)
    assert BENCH.answer_keys(tmp_path / "nowhere", item) == (None, None)
    # and reading left the file exactly as it was
    connection = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    assert connection.execute("SELECT COUNT(*) FROM questions;").fetchone()[0] == 1
    connection.close()


def test_persistence_facts_reports_missing_tables_instead_of_inventing_them(tmp_path: Path) -> None:
    assert BENCH.persistence_facts(tmp_path, None) == {"db": "missing"}

    index = tmp_path / "index"
    index.mkdir()
    connection = sqlite3.connect(index / "zhifan.sqlite3")
    connection.execute("CREATE TABLE agent_runs (id TEXT, state TEXT);")
    connection.execute("INSERT INTO agent_runs VALUES ('run-1', 'completed');")
    connection.commit()
    connection.close()

    facts = BENCH.persistence_facts(tmp_path, "thread-1")
    assert facts["agent_runs"] == 1
    assert facts["agentRunsByState"] == {"completed": 1}
    # tables this schema does not have are absent, not zero-read as if they existed
    assert "artifacts" not in facts
    assert "threadCheckpoints" not in facts


def test_markdown_names_every_path_it_measured() -> None:
    scenario = _scenario("free", [("coach-1", 1_000.0, 1_100.0), ("pack", 1_200.0, 1_300.0)])
    rows = [
        _row(_stamp(1_005.0), agent=scenario.agent, tokens=1000, cache=500, ms=120),
        _row(_stamp(1_250.0), agent=scenario.agent, tokens=400, ms=90),
    ]
    scenario.facts["probe"] = {"status": 200, "models": 62, "ms": 47}
    entry = scenario.as_dict()
    entry["gateway"] = BENCH.summarise(scenario, rows)
    entry["tools"] = BENCH.tool_facts(scenario)
    entry["gatewayNote"] = ""
    entry["persistence"] = {"db": "zhifan.sqlite3"}

    class Args:
        model = "some/model"
        gateway = "http://127.0.0.1:3425"

    report = BENCH._markdown([entry], Args(), 3211)
    assert "| free | coach | 1 |" in report
    assert "| free | direct | 1 |" in report
    assert "| free | 200 | 62 | 47ms |" in report


def test_scenarios_are_the_six_the_baseline_names() -> None:
    assert BENCH.SCENARIOS == ("free", "material", "skill", "artifact", "practice", "long")
    assert set(BENCH.SCENARIO_TITLES) == set(BENCH.SCENARIOS)


def test_one_identity_key_per_scenario() -> None:
    keys = {f"magpie-zhifan-bench-{name}" for name in BENCH.SCENARIOS}
    agents = {key[len("magpie-"):] for key in keys}
    assert agents == {f"zhifan-bench-{name}" for name in BENCH.SCENARIOS}
    # the product keeps its own identity: the benchmark never renames it
    assert "zhifan" not in agents


def test_help_documents_every_knob_a_run_needs() -> None:
    result = subprocess.run(
        [sys.executable, str(SCRIPT), "--help"],
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert result.returncode == 0, result.stderr
    for flag in (
        "--gateway", "--gateway-admission-key", "--api-key-prefix", "--model",
        "--fixture", "--dsh-bin", "--port", "--only", "--keep", "--timeout", "--out",
    ):
        assert flag in result.stdout
    for name in BENCH.SCENARIOS:
        assert name in result.stdout
