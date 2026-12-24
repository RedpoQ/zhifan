"""Behavior tests for the three learning-path performance baselines (#1225).

The benchmark is exercised at its public boundary: the real CLI, run on a
private data root, producing a JSON result that a consumer validates against
the checked-in schema. The tests pin that:

* each path is a repeatable entry with the required evidence fields;
* no-model expected failures, cache hits and isolated fake-model runs are
  labelled separately and never presented as real-provider performance;
* the isolated fixture never touches the checked-out ``data/`` root or a paid
  provider.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
WRAPPER = ROOT / "scripts" / "backend-python.sh"
SCRIPT = ROOT / "scripts" / "perf" / "learning-paths" / "bench.py"
SCHEMA = ROOT / "scripts" / "perf" / "learning-paths" / "schema.json"

REQUIRED_METRIC_FIELDS = {
    "runs",
    "excludedSamples",
    "p50Ms",
    "p95Ms",
    "minMs",
    "maxMs",
    "rangeMs",
    "errors",
    "cacheState",
    "modelCalls",
    "retries",
    "machineLoad",
}
NETWORK_GUARD_SCOPE = (
    "sync_httpx_http_transport_blocked_in_process_asgi_allowed; "
    "other_protocols_not_intercepted"
)
REQUIRED_STAGES = {
    "total",
    "pageRequestOrchestration",
    "serialization",
    "modelCall",
    "retry",
    "persistence",
    "httpRoundTrip",
}


def _load_schema() -> dict[str, Any]:
    return json.loads(SCHEMA.read_text(encoding="utf-8"))


def _resolve_ref(root: dict[str, Any], ref: str) -> dict[str, Any]:
    assert ref.startswith("#/"), ref
    node: Any = root
    for part in ref[2:].split("/"):
        node = node[part]
    return node


def _validate(instance: Any, schema: dict[str, Any], root: dict[str, Any], path: str = "$") -> None:
    """Validate the small JSON Schema subset the result schema uses."""
    if "$ref" in schema:
        _validate(instance, _resolve_ref(root, schema["$ref"]), root, path)
        return
    expected = schema.get("type")
    if expected == "object":
        assert isinstance(instance, dict), f"{path} is not an object: {type(instance).__name__}"
        for name in schema.get("required", []):
            assert name in instance, f"{path}.{name} is required"
        for name, child in schema.get("properties", {}).items():
            if name in instance:
                _validate(instance[name], child, root, f"{path}.{name}")
        if isinstance(schema.get("additionalProperties"), dict):
            for name, value in instance.items():
                if name not in schema.get("properties", {}):
                    _validate(value, schema["additionalProperties"], root, f"{path}.{name}")
    elif expected == "array":
        assert isinstance(instance, list), f"{path} is not an array"
        if "items" in schema:
            for index, item in enumerate(instance):
                _validate(item, schema["items"], root, f"{path}[{index}]")
    elif expected == "string":
        assert isinstance(instance, str), f"{path} is not a string"
    elif expected == "integer":
        assert isinstance(instance, int) and not isinstance(instance, bool), f"{path} is not an integer"
    elif expected == "number":
        assert isinstance(instance, (int, float)) and not isinstance(instance, bool), f"{path} is not a number"
    elif expected == "boolean":
        assert isinstance(instance, bool), f"{path} is not a boolean"
    elif expected == "null":
        assert instance is None, f"{path} is not null"
    if "const" in schema:
        assert instance == schema["const"], f"{path} != {schema['const']!r}"
    if "enum" in schema:
        assert instance in schema["enum"], f"{path} not in {schema['enum']!r}: {instance!r}"
    if "minimum" in schema:
        assert instance >= schema["minimum"], f"{path} < minimum"
    if "minItems" in schema:
        assert len(instance) >= schema["minItems"], f"{path} has too few items"
    if "anyOf" in schema:
        last_error: Exception | None = None
        for option in schema["anyOf"]:
            try:
                _validate(instance, option, root, path)
                return
            except AssertionError as exc:
                last_error = exc
        raise AssertionError(f"{path} matches none of anyOf: {last_error}")


def _run_bench(
    tmp_path: Path, *args: str, expect_success: bool = True
) -> tuple[subprocess.CompletedProcess[str], dict[str, Any], Path]:
    workdir = tmp_path / "bench-data"
    output = tmp_path / "result.json"
    command = [
        str(WRAPPER),
        str(SCRIPT),
        *args,
        "--workdir",
        str(workdir),
        "--output",
        str(output),
    ]
    result = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, timeout=180)
    if expect_success:
        assert result.returncode == 0, (
            f"command failed ({result.returncode})\nstdout:\n{result.stdout}\nstderr:\n{result.stderr}"
        )
    else:
        assert result.returncode != 0, (
            f"command unexpectedly succeeded\nstdout:\n{result.stdout}\nstderr:\n{result.stderr}"
        )
    assert output.exists(), f"result was not written\nstderr:\n{result.stderr}"
    payload = json.loads(output.read_text(encoding="utf-8"))
    schema = _load_schema()
    _validate(payload, schema, schema)
    return result, payload, workdir


def _assert_metric_block(block: dict[str, Any]) -> None:
    assert REQUIRED_METRIC_FIELDS <= set(block), sorted(REQUIRED_METRIC_FIELDS - set(block))
    if block["runs"]:
        assert block["minMs"] <= block["p50Ms"] <= block["maxMs"]
        assert block["p50Ms"] <= block["p95Ms"] <= block["maxMs"]
        assert block["rangeMs"] == block["maxMs"] - block["minMs"] or abs(
            block["rangeMs"] - (block["maxMs"] - block["minMs"])
        ) <= 0.01
        assert block["errors"] >= 0
        assert block["excludedSamples"] >= 0
        assert block["modelCalls"] >= 0
        assert block["retries"] >= 0
        load = block["machineLoad"]
        assert load["start"]["cpuCount"] >= 1
        assert "load1" in load["start"] and "load1" in load["end"]
        assert load["start"]["availability"] in ("available", "partial", "unavailable")
        assert load["end"]["availability"] in ("available", "partial", "unavailable")


def test_start_learning_baseline_records_required_evidence(tmp_path: Path) -> None:
    _, payload, workdir = _run_bench(
        tmp_path, "--path", "start-learning", "--runs", "2"
    )
    assert payload["schemaVersion"] == 1
    assert payload["issue"] == 1225
    assert payload["settings"]["paidProviderCallsAllowed"] is False
    assert payload["guards"]["network"] == NETWORK_GUARD_SCOPE
    assert Path(payload["environment"]["dataRoot"]).resolve() == (workdir / "data").resolve()
    assert Path(payload["environment"]["dataRoot"]).resolve().is_relative_to(tmp_path.resolve())
    assert payload["limitations"]

    path = payload["paths"]["start-learning"]
    assert path["realProvider"]["status"] == "NOT APPLICABLE"
    scenarios = path["scenarios"]
    assert {"fresh_thread_create", "existing_thread_reuse"} <= set(scenarios)
    for name in ("fresh_thread_create", "existing_thread_reuse"):
        scenario = scenarios[name]
        assert scenario["runs"] == 2
        assert scenario["validRuns"] == 2
        assert scenario["failedRuns"] == 0
        assert scenario["errors"] == 0
        assert scenario["modelCalls"] == 0
        assert scenario["retries"] == 0
        assert scenario["performanceClaim"] is True
        assert scenario["measurementKind"] == "deterministic"
        assert REQUIRED_STAGES <= set(scenario["stageMetrics"])
        for block in scenario["stageMetrics"].values():
            _assert_metric_block(block)
        assert scenario["stageMetrics"]["total"]["p50Ms"] > 0
        assert scenario["stageMetrics"]["persistence"]["p50Ms"] > 0
        assert scenario["stageMetrics"]["modelCall"]["p50Ms"] == 0
        assert scenario["stageMetrics"]["retry"]["p50Ms"] == 0
        assert scenario["stageMetrics"]["total"]["modelCalls"] == 0
        assert len(scenario["samples"]) == 2
        for sample in scenario["samples"]:
            assert sample["cacheState"] == scenario["cacheState"]
            assert sample["excludedFromStatistics"] is False
            assert sample["modelCalls"] == 0
            assert sample["retries"] == 0
    assert scenarios["fresh_thread_create"]["cacheState"] == "fresh_thread_create"
    assert scenarios["existing_thread_reuse"]["cacheState"] == "existing_thread_reuse"
    assert scenarios["fresh_thread_create"]["stageMetrics"]["persistence"]["runs"] == 2
    assert all(sample["writeStatements"] > 0 for sample in scenarios["fresh_thread_create"]["samples"])
    assert all(sample["writeStatements"] == 0 for sample in scenarios["existing_thread_reuse"]["samples"])


def test_explainer_baseline_separates_no_model_cache_and_fake(tmp_path: Path) -> None:
    _, payload, _ = _run_bench(
        tmp_path, "--path", "generate-explainer", "--runs", "2"
    )
    path = payload["paths"]["generate-explainer"]
    assert path["realProvider"]["status"] == "NOT RUN"
    scenarios = path["scenarios"]
    assert {
        "no_model_miss",
        "cache_hit",
        "isolated_fake_model_generate",
        "isolated_fake_model_retry",
        "isolated_fake_model_first_preview",
        "real_provider",
    } <= set(scenarios)

    no_model = scenarios["no_model_miss"]
    assert no_model["status"] == "EXPECTED_UNAVAILABLE"
    assert no_model["measurementKind"] == "error_path"
    assert no_model["performanceClaim"] is False
    assert no_model["modelCalls"] == 0 and no_model["retries"] == 0
    assert no_model["errors"] == 0
    assert no_model["validRuns"] == 2 and no_model["failedRuns"] == 0
    assert no_model["successfulRuns"] == 0 and no_model["expectedUnavailableRuns"] == 2
    assert all(sample["writeStatements"] == 0 for sample in no_model["samples"])
    assert no_model["stageMetrics"]["modelCall"]["p50Ms"] == 0

    cache = scenarios["cache_hit"]
    assert cache["status"] == "CACHE_HIT_MEASURED"
    assert cache["cacheState"] == "cache_hit"
    assert cache["performanceClaim"] is False
    assert cache["modelCalls"] == 0 and cache["retries"] == 0 and cache["errors"] == 0
    assert all(sample["writeStatements"] == 0 for sample in cache["samples"])

    generated = scenarios["isolated_fake_model_generate"]
    assert generated["status"] == "ISOLATED_MEASURED"
    assert generated["measurementKind"] == "isolated_fake_model"
    assert generated["modelMode"] == "isolated_fake"
    assert generated["performanceClaim"] is False
    assert generated["modelCalls"] == 2 and generated["retries"] == 0
    assert all(sample["modelCalls"] == 1 for sample in generated["samples"])
    assert all(sample["writeStatements"] > 0 for sample in generated["samples"])
    assert generated["stageMetrics"]["persistence"]["p50Ms"] > 0

    retried = scenarios["isolated_fake_model_retry"]
    assert retried["status"] == "ISOLATED_MEASURED"
    assert retried["modelCalls"] == 4 and retried["retries"] == 2
    assert all(sample["modelCalls"] == 2 for sample in retried["samples"])
    assert all(sample["retries"] == 1 for sample in retried["samples"])
    assert retried["stageMetrics"]["retry"]["retries"] == 2

    real = scenarios["real_provider"]
    assert real["status"] == "NOT RUN"
    assert real["runs"] == 0 and real["performanceClaim"] is False
    assert "stageMetrics" not in real
    assert real["limitations"]

    first_preview = scenarios["isolated_fake_model_first_preview"]
    assert first_preview["status"] == "ISOLATED_MEASURED"
    assert first_preview["measurementKind"] == "isolated_fake_model"
    assert first_preview["modelMode"] == "isolated_fake"
    assert first_preview["performanceClaim"] is False
    assert first_preview["modelCalls"] == 2
    landmarks = first_preview["milestones"]
    assert set(landmarks) == {"previewMs", "finishMs"}
    for block in landmarks.values():
        assert block["runs"] == 2
        assert block["p50Ms"] > 0 and block["p95Ms"] >= block["p50Ms"]
        assert block["minMs"] <= block["p50Ms"] <= block["maxMs"]
    assert landmarks["previewMs"]["p50Ms"] < landmarks["finishMs"]["p50Ms"], (
        "the first block must be readable before the reply finishes"
    )
    assert all(
        sample["milestones"]["previewMs"] < sample["milestones"]["finishMs"]
        for sample in first_preview["samples"]
    )
    assert all(
        sample["writeStatements"] > 0 for sample in first_preview["samples"]
    ), "the finished reply still publishes"

    for name in (
        "no_model_miss",
        "cache_hit",
        "isolated_fake_model_generate",
        "isolated_fake_model_retry",
        "isolated_fake_model_first_preview",
    ):
        scenario = scenarios[name]
        assert REQUIRED_STAGES <= set(scenario["stageMetrics"])
        for block in scenario["stageMetrics"].values():
            _assert_metric_block(block)


def test_consolidation_baseline_records_retries_and_persistence(tmp_path: Path) -> None:
    _, payload, _ = _run_bench(
        tmp_path, "--path", "consolidation-test", "--runs", "2"
    )
    path = payload["paths"]["consolidation-test"]
    assert path["realProvider"]["status"] == "NOT RUN"
    scenarios = path["scenarios"]
    assert {
        "no_model_miss",
        "cache_hit",
        "isolated_fake_model_generate_and_submit",
        "isolated_fake_model_retry",
        "isolated_fake_model_first_question",
        "real_provider",
    } <= set(scenarios)

    no_model = scenarios["no_model_miss"]
    assert no_model["status"] == "EXPECTED_UNAVAILABLE"
    assert no_model["measurementKind"] == "error_path"
    assert no_model["performanceClaim"] is False
    assert no_model["modelCalls"] == 0 and no_model["retries"] == 0
    assert no_model["errors"] == 0
    assert no_model["validRuns"] == 2 and no_model["failedRuns"] == 0
    assert no_model["successfulRuns"] == 0 and no_model["expectedUnavailableRuns"] == 2
    assert all(sample["writeStatements"] == 0 for sample in no_model["samples"])
    assert no_model["stageMetrics"]["modelCall"]["p50Ms"] == 0

    cache = scenarios["cache_hit"]
    assert cache["status"] == "CACHE_HIT_MEASURED"
    assert cache["cacheState"] == "cache_hit"
    assert cache["performanceClaim"] is False
    assert cache["modelCalls"] == 0 and cache["retries"] == 0 and cache["errors"] == 0
    assert all(sample["writeStatements"] == 0 for sample in cache["samples"])

    generated = scenarios["isolated_fake_model_generate_and_submit"]
    assert generated["status"] == "ISOLATED_MEASURED"
    assert generated["measurementKind"] == "isolated_fake_model"
    assert generated["modelMode"] == "isolated_fake"
    assert generated["performanceClaim"] is False
    assert generated["modelCalls"] == 2 and generated["retries"] == 0
    assert all(sample["modelCalls"] == 1 for sample in generated["samples"])
    assert all(sample["writeStatements"] > 0 for sample in generated["samples"])
    assert generated["stageMetrics"]["persistence"]["p50Ms"] > 0

    retried = scenarios["isolated_fake_model_retry"]
    assert retried["status"] == "ISOLATED_MEASURED"
    assert retried["modelCalls"] == 4 and retried["retries"] == 2
    assert all(sample["modelCalls"] == 2 for sample in retried["samples"])
    assert all(sample["retries"] == 1 for sample in retried["samples"])
    assert all(sample["writeStatements"] > 0 for sample in retried["samples"])
    assert retried["stageMetrics"]["retry"]["retries"] == 2

    first_question = scenarios["isolated_fake_model_first_question"]
    assert first_question["status"] == "ISOLATED_MEASURED"
    assert first_question["measurementKind"] == "isolated_fake_model"
    assert first_question["modelMode"] == "isolated_fake"
    assert first_question["performanceClaim"] is False
    assert first_question["modelCalls"] == 2
    assert first_question["retries"] == 0
    landmarks = first_question["milestones"]
    assert set(landmarks) == {"firstItemMs", "finishMs"}
    for block in landmarks.values():
        assert block["runs"] == 2
        assert block["p50Ms"] > 0 and block["p95Ms"] >= block["p50Ms"]
        assert block["minMs"] <= block["p50Ms"] <= block["maxMs"]
    assert landmarks["firstItemMs"]["p50Ms"] < landmarks["finishMs"]["p50Ms"], (
        "the first admitted question must be readable before the pack publishes"
    )
    assert all(
        sample["milestones"]["firstItemMs"] < sample["milestones"]["finishMs"]
        for sample in first_question["samples"]
    )
    assert all(
        sample["writeStatements"] > 0 for sample in first_question["samples"]
    ), "the finished reply still publishes the pack"

    real = scenarios["real_provider"]
    assert real["status"] == "NOT RUN"
    assert real["runs"] == 0 and real["performanceClaim"] is False
    assert "stageMetrics" not in real
    assert real["limitations"]

    for name in (
        "no_model_miss",
        "cache_hit",
        "isolated_fake_model_generate_and_submit",
        "isolated_fake_model_retry",
    ):
        scenario = scenarios[name]
        assert REQUIRED_STAGES <= set(scenario["stageMetrics"])
        for block in scenario["stageMetrics"].values():
            _assert_metric_block(block)


def test_single_run_failure_fails_scenario_cli_and_excludes_sample(tmp_path: Path) -> None:
    result, payload, _ = _run_bench(
        tmp_path,
        "--path",
        "start-learning",
        "--runs",
        "2",
        "--simulate-failure",
        "fresh_thread_create:1:2",
        expect_success=False,
    )
    assert result.returncode != 0
    scenarios = payload["paths"]["start-learning"]["scenarios"]

    failed = scenarios["fresh_thread_create"]
    assert failed["status"] == "FAILED"
    assert failed["performanceClaim"] is False
    assert failed["runs"] == 2
    assert failed["validRuns"] == 1
    assert failed["failedRuns"] == 1
    assert failed["errors"] == 1
    failed_sample, valid_sample = failed["samples"]
    assert failed_sample["status"] == "error"
    assert failed_sample["errors"] == 1
    assert failed_sample["excludedFromStatistics"] is True
    assert failed_sample["error"]
    assert valid_sample["status"] == "MEASURED"
    assert valid_sample["errors"] == 0
    assert valid_sample["excludedFromStatistics"] is False

    assert REQUIRED_STAGES <= set(failed["stageMetrics"])
    for block in failed["stageMetrics"].values():
        _assert_metric_block(block)
        assert block["runs"] == 1
        assert block["excludedSamples"] == 1
        assert block["errors"] == 1
    total = failed["stageMetrics"]["total"]
    assert (
        total["p50Ms"]
        == total["p95Ms"]
        == total["minMs"]
        == total["maxMs"]
        == valid_sample["totalMs"]
    )
    assert failed["stageMetrics"]["total"]["runs"] == 1
    assert all(
        block["runs"] == 1 for block in failed["stageMetrics"].values()
    )

    unaffected = scenarios["existing_thread_reuse"]
    assert unaffected["status"] == "MEASURED"
    assert unaffected["performanceClaim"] is True
    assert unaffected["validRuns"] == 2
    assert unaffected["failedRuns"] == 0


def test_all_run_failures_leave_no_percentiles_and_fail_cli(tmp_path: Path) -> None:
    result, payload, _ = _run_bench(
        tmp_path,
        "--path",
        "start-learning",
        "--runs",
        "2",
        "--simulate-failure",
        "fresh_thread_create:1:2",
        "--simulate-failure",
        "fresh_thread_create:2:2",
        expect_success=False,
    )
    assert result.returncode != 0
    failed = payload["paths"]["start-learning"]["scenarios"]["fresh_thread_create"]
    assert failed["status"] == "FAILED"
    assert failed["performanceClaim"] is False
    assert failed["runs"] == 2
    assert failed["validRuns"] == 0
    assert failed["failedRuns"] == 2
    assert failed["errors"] == 2
    assert "stageMetrics" not in failed
    assert len(failed["samples"]) == 2
    assert all(sample["errors"] == 1 for sample in failed["samples"])
    assert all(
        sample["excludedFromStatistics"] is True for sample in failed["samples"]
    )
    assert all(sample["status"] == "error" for sample in failed["samples"])


def _load_bench_module() -> Any:
    import importlib.util

    spec = importlib.util.spec_from_file_location("zhifan_learning_path_bench_test", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_machine_load_marks_unknown_values_null(tmp_path: Path) -> None:
    module = _load_bench_module()

    def unsupported() -> tuple[float, float, float]:
        raise OSError("loadavg unsupported")

    schema = _load_schema()
    root = {"$ref": "#/$defs/loadSnapshot"}
    snapshot_schema = {"$ref": "#/$defs/loadSnapshot"}
    missing = module.load_snapshot(
        proc_root=tmp_path / "missing-proc", loadavg_reader=unsupported
    )
    _validate(missing, snapshot_schema, schema)
    assert missing["availability"] == "unavailable"
    assert missing["load1"] is None
    assert missing["load5"] is None
    assert missing["load15"] is None
    assert missing["memAvailableKiB"] is None
    assert missing["memTotalKiB"] is None

    proc = tmp_path / "proc"
    proc.mkdir()
    (proc / "meminfo").write_text(
        "MemTotal:       2048 kB\nMemAvailable:   1024 kB\n", encoding="utf-8"
    )
    partial = module.load_snapshot(proc_root=proc, loadavg_reader=unsupported)
    _validate(partial, root, schema)
    assert partial["availability"] == "partial"
    assert partial["load1"] is None and partial["load5"] is None and partial["load15"] is None
    assert partial["memAvailableKiB"] == 1024.0
    assert partial["memTotalKiB"] == 2048.0


def test_model_call_evidence_survives_response_validation_failure(tmp_path: Path) -> None:
    result, payload, _ = _run_bench(
        tmp_path,
        "--path",
        "generate-explainer",
        "--runs",
        "1",
        "--simulate-failure",
        "isolated_fake_model_generate:1:2:validate",
        expect_success=False,
    )
    assert result.returncode != 0
    scenario = payload["paths"]["generate-explainer"]["scenarios"][
        "isolated_fake_model_generate"
    ]
    assert scenario["status"] == "FAILED"
    assert scenario["performanceClaim"] is False
    assert scenario["validRuns"] == 0
    assert scenario["failedRuns"] == 1
    assert scenario["errors"] == 1
    assert scenario["modelCalls"] == 1
    assert "stageMetrics" not in scenario

    sample = scenario["samples"][0]
    assert sample["status"] == "error"
    assert sample["errors"] == 1
    assert sample["excludedFromStatistics"] is True
    assert "injected response validation failure" in sample["error"]
    assert sample["modelCalls"] == 1
    assert sample["modelCallMs"] > 0
    assert sample["retries"] == 0
    assert sample["writeStatements"] > 0
    assert sample["persistenceMs"] > 0
    assert sample["httpMs"] > 0
    assert sample["responseBytes"] > 0
    assert sample["serverRequestParseMs"] >= 0
    assert sample["serverResponseEncodeMs"] >= 0
    assert sample["serializationMs"] > 0


def test_simulate_failure_missing_step_reports_error_and_fails_cli(
    tmp_path: Path,
) -> None:
    result, payload, _ = _run_bench(
        tmp_path,
        "--path",
        "start-learning",
        "--runs",
        "1",
        "--simulate-failure",
        "fresh_thread_create:1:99",
        expect_success=False,
    )
    assert result.returncode != 0
    scenario = payload["paths"]["start-learning"]["scenarios"]["fresh_thread_create"]
    assert scenario["status"] == "FAILED"
    assert scenario["performanceClaim"] is False
    assert scenario["validRuns"] == 0
    assert scenario["failedRuns"] == 1
    error = scenario["samples"][0]["error"]
    assert "requested step 99" in error
    assert "2 step" in error


def test_simulate_failure_rejects_scenario_outside_selected_path(
    tmp_path: Path,
) -> None:
    workdir = tmp_path / "bench-data"
    output = tmp_path / "result.json"
    command = [
        str(WRAPPER),
        str(SCRIPT),
        "--path",
        "start-learning",
        "--runs",
        "1",
        "--simulate-failure",
        "isolated_fake_model_generate:1:1",
        "--workdir",
        str(workdir),
        "--output",
        str(output),
    ]
    result = subprocess.run(
        command, cwd=ROOT, capture_output=True, text=True, timeout=60
    )
    assert result.returncode != 0
    assert "not run by selected path" in result.stderr
    assert not output.exists()

