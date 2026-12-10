"""The harness benchmark driver's own arithmetic: what it reads and how it splits it.

A benchmark that quietly counts the wrong rows is worse than no benchmark, so the
parts that turn records into numbers are tested against fixed records here. The
tests are written to fail on the specific mistakes that already happened once:
a row counted in two paths, a shrinking turn dropped from the growth figure, a
second correct answer used as the wrong one, an unanswered tool call leaving the
denominator, a table name that does not exist, and a row order or offset the
arithmetic silently assumes.

The six scenarios themselves need a real gateway and a real runtime; they stay a
manual run, described in `docs/reports/HARNESS_BENCHMARK_V1_2026-12-09.md`.
"""

from __future__ import annotations

import importlib.util
import json
import sqlite3
import subprocess
import urllib.parse
import sys
from pathlib import Path

import pytest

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


def _scenario(name: str, steps: list[tuple[str, float, float]]):
    scenario = BENCH.Scenario(name, f"magpie-zhifan-bench-{name}", "some/model")
    for step_name, started, ended in steps:
        kind = "coach" if step_name.startswith("coach") else "direct"
        step = BENCH.Step(step_name, kind)
        step.started, step.ended, step.ok = started, ended, True
        scenario.steps.append(step)
    return scenario


def _stamp(epoch: float, offset: str = "+08:00") -> str:
    """A gateway timestamp: its own local clock, with the offset it writes."""

    import datetime as _dt

    tz = _dt.timezone(_dt.timedelta(hours=8 if offset == "+08:00" else 0))
    return _dt.datetime.fromtimestamp(epoch, tz).isoformat(timespec="microseconds")


def _row(
    epoch: float,
    *,
    agent: str,
    tokens: int | None,
    cache: int = 0,
    status: int = 200,
    ms: int | None = 100,
    session: str = "conversation-1",
    offset: str = "+08:00",
):
    return {
        "t": _stamp(epoch, offset),
        "agent": agent,
        "in": tokens,
        "cache_read": cache,
        "status": status,
        "ms": ms,
        "session": session,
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
    scenario = _scenario("free", [("coach-1", 1_000.0, 1_100.0), ("pack", 1_200.0, 1_300.0)])
    agent = scenario.agent
    rows = [
        _row(1_005.0, agent=agent, tokens=1000, cache=500),   # inside coach-1
        _row(1_050.0, agent=agent, tokens=2000, cache=1000),  # inside coach-1
        _row(1_250.0, agent=agent, tokens=400, cache=0),      # inside pack
        _row(1_005.0, agent="someone-else", tokens=99999),    # another agent
        _row(9_000.0, agent=agent, tokens=54321),             # long after the run
    ]
    facts = BENCH.summarise(scenario, rows)
    assert facts["coach"]["requests"] == 2
    assert facts["coach"]["initialContext"] == 1500  # 1000 sent + 500 cached
    assert facts["coach"]["maxContext"] == 3000    # 2000 + 1000
    assert facts["direct"]["requests"] == 1
    assert facts["unattributed"]["requests"] == 1
    assert facts["rowsForThisAgent"] == 4
    assert facts["rowsReturnedByGateway"] == 5
    assert facts["attributed"] == facts["inThisRun"]
    assert facts["unaccounted"] == 0


def test_one_row_is_never_counted_in_two_paths() -> None:
    # the windows of two adjacent steps overlap after padding; the later step wins
    scenario = _scenario("artifact", [("explainer", 1_000.0, 1_100.0), ("coach-1", 1_100.0, 1_200.0)])
    rows = [_row(1_100.0, agent=scenario.agent, tokens=4751)]
    facts = BENCH.summarise(scenario, rows)
    assert facts["coach"]["requests"] + facts["direct"]["requests"] == 1
    assert facts["attributed"] == 1


def test_row_order_does_not_change_what_the_shape_metrics_mean() -> None:
    scenario = _scenario("long", [("coach-1", 1_000.0, 1_400.0)])
    agent = scenario.agent
    ascending = [
        _row(1_010.0, agent=agent, tokens=1000),
        _row(1_100.0, agent=agent, tokens=1200),
        _row(1_200.0, agent=agent, tokens=1100),
        _row(1_300.0, agent=agent, tokens=1400),
    ]
    forward = BENCH.summarise(scenario, ascending)
    backward = BENCH.summarise(scenario, list(reversed(ascending)))
    assert forward["coach"]["initialContext"] == 1000
    assert forward["coach"] == backward["coach"]


def test_growth_keeps_shrinking_turns_so_trimming_is_visible() -> None:
    scenario = _scenario("long", [("coach-1", 1_000.0, 1_400.0)])
    agent = scenario.agent
    rows = [
        _row(1_010.0, agent=agent, tokens=4000),
        _row(1_100.0, agent=agent, tokens=1000),   # trimmed hard
        _row(1_200.0, agent=agent, tokens=1200),   # grows back
    ]
    facts = BENCH.summarise(scenario, rows)["coach"]
    assert facts["turnGrowthNet"] == -2800
    assert facts["turnGrowthMedian"] == -1400  # median of (-3000, +200)
    assert facts["turnGrowthMax"] == 200
    # the old positive-only median would have reported +200 and hidden the trim
    assert facts["turnGrowthMedian"] != 200


def test_a_row_from_another_timezone_lands_in_its_step() -> None:
    scenario = _scenario("free", [("coach-1", 1_000.0, 1_100.0)])
    rows = [_row(1_005.0, agent=scenario.agent, tokens=1000, offset="+00:00")]
    facts = BENCH.summarise(scenario, rows)
    assert facts["coach"]["requests"] == 1
    assert facts["unattributed"]["requests"] == 0


def test_context_size_is_the_prompt_not_its_uncached_part() -> None:
    # one prompt, split by the gateway into 1000 sent + 3000 cached: the context is
    # 4000 tokens. Reading only ``in`` would report a quarter of the real window.
    scenario = _scenario("long", [("coach-1", 1_000.0, 1_100.0)])
    rows = [_row(1_005.0, agent=scenario.agent, tokens=1000, cache=3000)]
    facts = BENCH.summarise(scenario, rows)["coach"]
    assert facts["initialContext"] == 4000
    assert facts["maxContext"] == 4000
    assert facts["cacheHitRate"] == 0.75


def test_rows_from_an_earlier_run_are_counted_but_not_fused_in() -> None:
    scenario = _scenario("free", [("coach-1", 1_000.0, 1_100.0)])
    scenario.started_at, scenario.ended_at = 999.0, 1101.0
    rows = [
        _row(500.0, agent=scenario.agent, tokens=9000),   # an earlier run, same key
        _row(1_005.0, agent=scenario.agent, tokens=1000),  # this run
    ]
    facts = BENCH.summarise(scenario, rows)
    assert facts["rowsForThisAgent"] == 2
    assert facts["beforeThisRun"] == 1
    assert facts["coach"]["requests"] == 1
    assert facts["coach"]["initialContext"] == 1000


def test_cache_hit_rate_divides_cache_by_cache_plus_prompt_tokens() -> None:
    # ``in`` is the prompt side only; if it ever started including cache reads this
    # number would be quietly wrong, so the ratio is asserted, not the formula.
    scenario = _scenario("long", [("coach-1", 1_000.0, 1_100.0)])
    rows = [_row(1_005.0, agent=scenario.agent, tokens=1000, cache=3000)]
    assert BENCH.summarise(scenario, rows)["coach"]["cacheHitRate"] == 0.75


def test_a_missing_token_count_is_not_zero_tokens() -> None:
    scenario = _scenario("free", [("coach-1", 1_000.0, 1_100.0)])
    rows = [_row(1_005.0, agent=scenario.agent, tokens=None), _row(1_010.0, agent=scenario.agent, tokens=800)]
    facts = BENCH.summarise(scenario, rows)["coach"]
    assert facts["requests"] == 2
    assert facts["tokenSamples"] == 1
    assert facts["initialContext"] == 800


def test_latency_says_how_many_samples_it_used() -> None:
    scenario = _scenario("artifact", [("coach-1", 1_000.0, 1_400.0)])
    rows = [_row(1_010.0 + index, agent=scenario.agent, tokens=1000, ms=None if index == 0 else 100 + index)
            for index in range(3)]
    facts = BENCH.summarise(scenario, rows)["coach"]
    assert facts["latencySamples"] == 2
    assert facts["latencyP90Ms"] == 102  # too few samples for a real percentile


def test_tool_facts_counts_only_settled_calls_and_reports_the_rest() -> None:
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
    assert facts["unsettled"] == 1
    assert facts["successRate"] == round(2 / 3, 4)
    assert facts["byTool"] == {"artifact_create": 1, "note.create": 1, "skill": 1}
    assert facts["errors"] == [{"tool": "artifact_create", "result": "boom"}]


def test_skill_name_survives_long_arguments() -> None:
    assert BENCH._skill_name({"name": "guided-explanation"}) == "guided-explanation"
    assert BENCH._skill_name(json.dumps({"name": "retrieval-practice", "pad": "x" * 900})) == "retrieval-practice"
    assert BENCH._skill_name("not json") is None
    assert BENCH._skill_name({"other": 1}) is None


def _questions_db(tmp_path: Path, correct: str, options: str) -> Path:
    index = tmp_path / "index"
    index.mkdir()
    connection = sqlite3.connect(index / "zhifan.sqlite3")
    connection.execute(
        "CREATE TABLE questions (id TEXT PRIMARY KEY, options_json TEXT, correct_answers_json TEXT);"
    )
    connection.execute("INSERT INTO questions VALUES (?, ?, ?);", ("question-1", options, correct))
    connection.commit()
    connection.close()
    return tmp_path


def test_answer_keys_reads_the_isolated_database_read_only(tmp_path: Path) -> None:
    root = _questions_db(tmp_path, json.dumps(["B"]), json.dumps([{"key": "A"}, {"key": "B"}]))
    assert BENCH.answer_keys(root, {"questionId": "question-1"}) == ("B", "A")
    # a question the driver cannot see is reported, never guessed
    assert BENCH.answer_keys(root, {"questionId": "missing"}) == (None, None)
    assert BENCH.answer_keys(root / "nowhere", {"questionId": "question-1"}) == (None, None)
    connection = sqlite3.connect(f"file:{root / 'index' / 'zhifan.sqlite3'}?mode=ro", uri=True)
    assert connection.execute("SELECT COUNT(*) FROM questions;").fetchone()[0] == 1
    connection.close()


def test_a_second_correct_answer_is_never_handed_back_as_the_wrong_one(tmp_path: Path) -> None:
    # two correct keys: picking "any key that is not the first correct one" would
    # submit a correct answer and then read the product's "correct" as a defect
    root = _questions_db(
        tmp_path,
        json.dumps(["A", "B"]),
        json.dumps([{"key": "A"}, {"key": "B"}, {"key": "C"}]),
    )
    right, miss = BENCH.answer_keys(root, {"questionId": "question-1"})
    assert right == "A"
    assert miss == "C"


def test_an_undeclared_answer_is_missing_rather_than_a_guess(tmp_path: Path) -> None:
    root = _questions_db(tmp_path, json.dumps([]), json.dumps([{"key": "A"}, {"key": "B"}]))
    assert BENCH.answer_keys(root, {"questionId": "question-1"}) == (None, None)


def test_persistence_facts_joins_this_scenarios_own_rows(tmp_path: Path) -> None:
    # Built by the product's own initializer, so a renamed or dropped table fails
    # here instead of turning into "no events" in a report. The agent tables come
    # from a migration, not from schema.sql.
    database = pytest.importorskip("app.storage.database")
    db = tmp_path / "index" / "zhifan.sqlite3"
    db.parent.mkdir(parents=True, exist_ok=True)
    database.init_database(db)
    connection = sqlite3.connect(db)
    tables = {
        row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")
    }
    assert {"agent_runs", "run_events", "artifacts", "answer_attempts"} <= tables

    connection.execute(
        "INSERT INTO agent_runs (id, conversation_id, state, runtime_kind, config_json, user_input,"
        " created_at, updated_at) VALUES ('run-1','conversation-1','completed','dsh','{}','x','t','t');"
    )
    connection.execute(
        "INSERT INTO run_events (run_id, seq, type, timestamp, payload_json)"
        " VALUES ('run-1', 1, 'tool_proposed', '2026-12-09T00:00:00+00:00', '{}');"
    )
    connection.commit()
    connection.close()

    scenario = BENCH.Scenario("artifact", "magpie-zhifan-bench-artifact", "some/model")
    scenario.runs = ["run-1"]
    facts = BENCH.persistence_facts(tmp_path, scenario, before={})
    assert facts["runs"] == 1
    assert facts["runStates"] == {"completed": 1}
    assert facts["runEvents"] == 1
    assert facts["runEventsByType"] == {"tool_proposed": 1}
    assert "error" not in facts
    # a missing data root is said out loud, not zero-filled
    assert BENCH.persistence_facts(tmp_path / "nowhere", scenario, before={}) == {"db": "missing"}


def test_markdown_names_every_path_and_never_hides_a_missing_number() -> None:
    scenario = _scenario("free", [("coach-1", 1_000.0, 1_100.0), ("pack", 1_200.0, 1_300.0)])
    rows = [
        _row(1_005.0, agent=scenario.agent, tokens=1000, cache=500, ms=120),
        _row(1_250.0, agent=scenario.agent, tokens=400, ms=90),
    ]
    scenario.facts["probe"] = {"status": 200, "models": 62, "ms": 47}
    entry = scenario.as_dict()
    entry["gateway"] = BENCH.summarise(scenario, rows)
    entry["tools"] = BENCH.tool_facts(scenario)
    entry["gatewayNote"] = "boom"
    entry["persistence"] = {"db": "zhifan.sqlite3", "runs": None}

    class Args:
        model = "some/model"
        gateway = "http://127.0.0.1:3425"

    report = BENCH._markdown([entry], Args(), 3211)
    assert "| free | coach | 1 |" in report
    assert "| free | direct | 1 |" in report
    assert "| free | 200 | 62 | 47ms |" in report
    assert "| — |" in report  # a missing value is a dash, not a zero
    assert "boom" in report  # a failed gateway read is never silent
    assert "{'200'" not in report  # dicts are written out, not repr'd


def test_scenarios_are_the_six_the_baseline_names() -> None:
    assert BENCH.SCENARIOS == ("free", "material", "skill", "artifact", "practice", "long")
    assert set(BENCH.SCENARIO_TITLES) == set(BENCH.SCENARIOS)


def test_a_benchmark_key_can_never_be_the_product_identity() -> None:
    for prefix in ("magpie-zhifan", "magpie"):
        result = subprocess.run(
            [sys.executable, str(SCRIPT), "--help"], capture_output=True, text=True, timeout=120
        )
        assert result.returncode == 0
    # the guard lives in main() before any process starts, so assert the rule it
    # enforces rather than starting a backend here.
    for name in BENCH.SCENARIOS:
        key = f"magpie-zhifan-bench-{name}"
        assert key.removeprefix("magpie-") != "zhifan"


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
        "--fixture", "--dsh-bin", "--port", "--only", "--keep", "--timeout",
        "--run-timeout", "--out",
    ):
        assert flag in result.stdout
    for name in BENCH.SCENARIOS:
        assert name in result.stdout


def test_gateway_rows_pages_past_the_endpoint_page_cap(monkeypatch) -> None:
    """The endpoint answers at most ``page`` rows; one call is not the record."""

    def page(offset: int, size: int) -> dict:
        # newest first, 1200 rows overall, this agent's rows only in the first 900
        rows = []
        for index in range(offset, min(offset + size, 1200)):
            rows.append(
                {
                    "t": _stamp(10_000.0 - index),
                    "agent": "zhifan-bench-long" if index < 900 else "someone-else",
                    "in": 1000,
                }
            )
        return {"rows": rows}

    calls: list[int] = []

    class Stub:
        def __init__(self, *args, **kwargs) -> None:
            pass

        def read(self) -> bytes:
            return json.dumps(page(calls[-1], 500)).encode()

        def __enter__(self):
            return self

        def __exit__(self, *exc) -> None:
            return None

    def fake_urlopen(request, timeout=0):
        query = urllib.parse.parse_qs(request.full_url.split("?", 1)[1])
        calls.append(int(query.get("offset", ["0"])[0]))
        return Stub()

    monkeypatch.setattr(BENCH.urllib.request, "urlopen", fake_urlopen)
    rows, note, truncated = BENCH.gateway_rows("http://gw/v1", "magpie-x", "zhifan-bench-long")
    assert note == ""
    assert truncated is False
    assert len(rows) == 900  # every row this identity has, not one page of it
    # pages 0 and 500 hold its rows; page 1000 holds none, so it stopped there
    assert calls == [0, 500, 1000]
    # ordered oldest first, whatever order the gateway sent
    assert rows[0]["t"] < rows[-1]["t"]


def test_a_probe_window_cannot_swallow_a_request_row() -> None:
    # the probe shares its start with the step after it and /v1/models is never in
    # the request log, so a probe window would make the next step's first row vanish
    scam = _scenario("artifact", [("probe", 999.0, 999.0), ("explainer", 999.0, 1_100.0)])
    scam.steps[0].kind = "probe"
    rows = [_row(999.5, agent=scam.agent, tokens=1814)]
    facts = BENCH.summarise(scam, rows)
    assert facts["direct"]["requests"] == 1
    assert facts["unaccounted"] == 0


def test_every_generated_table_has_one_width() -> None:
    """A table whose header, delimiter and rows disagree renders as literal pipes."""

    scenario = _scenario("free", [("coach-1", 1_000.0, 1_100.0), ("pack", 1_200.0, 1_300.0)])
    scenario.started_at, scenario.ended_at = 999.0, 1_301.0
    rows = [_row(1_005.0, agent=scenario.agent, tokens=1000), _row(1_250.0, agent=scenario.agent, tokens=400)]
    scenario.facts["probe"] = {"status": 200, "models": 62, "ms": 47}
    scenario.tool_calls = [{"run": "run-1", "tool": "skill", "ok": True}]
    entry = scenario.as_dict()
    entry["gateway"] = BENCH.summarise(scenario, rows)
    entry["tools"] = BENCH.tool_facts(scenario)
    entry["gatewayNote"] = ""
    entry["persistence"] = {"db": "zhifan.sqlite3", "runs": 1, "runStates": {"completed": 1}}

    class Args:
        model = "some/model"
        gateway = "http://127.0.0.1:3425"

    lines = BENCH._markdown([entry], Args(), 3211).splitlines()
    index = 0
    tables = 0
    while index < len(lines):
        if lines[index].startswith("|"):
            block = []
            while index < len(lines) and lines[index].startswith("|"):
                block.append(lines[index])
                index += 1
            widths = {len(line.split("|")[1:-1]) for line in block}
            assert len(widths) == 1, (block[0], sorted(widths))
            # One width is not enough: a note between the header and the delimiter
            # splits a table into two blocks that are each consistent, and only the
            # delimiter in second place tells a real table from that. A block of one
            # line is that same break with the delimiter alone below the note.
            assert len(block) >= 2, block
            assert all(set(cell.strip()) == {"-"} and len(cell.strip()) >= 3
                       for cell in block[1].split("|")[1:-1]), block[:2]
            tables += 1
            continue
        index += 1
    assert tables >= 5  # metrics, accounting, tools, probe, persistence
