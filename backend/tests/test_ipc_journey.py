"""Pytest wrapper for the IPC journey driver.

``ipc_journey_driver.py`` walks the whole learning journey over real NDJSON
frames. It is a script, not a test module, so that a person can rerun one
evidence-producing drive by hand. This wrapper is what puts that drive in the
backend gate: it runs the script in a subprocess on ``tmp_path`` and then reads
the evidence the script wrote.

Two tests, deliberately:

* the journey must pass, and the evidence must name the ids it created;
* the same drive with an injected fault must fail with a named assertion. A
  wrapper that only ever sees ``PASS`` would pass just as happily on a drive
  that silently skipped a step.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
DRIVER = Path(__file__).resolve().with_name("ipc_journey_driver.py")


def run_driver(evidence: Path, data_root: Path, *extra: str) -> tuple[subprocess.CompletedProcess[str], dict]:
    completed = subprocess.run(
        [
            sys.executable,
            str(DRIVER),
            "--evidence",
            str(evidence),
            "--data-root",
            str(data_root),
            *extra,
        ],
        cwd=BACKEND_DIR,
        capture_output=True,
        text=True,
        timeout=900,
    )
    result_path = evidence / "result.json"
    assert result_path.is_file(), (
        f"the drive left no result.json\nstdout:\n{completed.stdout}\n"
        f"stderr:\n{completed.stderr}"
    )
    return completed, json.loads(result_path.read_text(encoding="utf-8"))


def test_full_learning_journey_over_the_ipc_transport(tmp_path: Path) -> None:
    completed, result = run_driver(tmp_path / "evidence", tmp_path / "root")

    assert completed.returncode == 0, (
        f"the journey failed\nexit={completed.returncode}\n"
        f"stderr:\n{completed.stderr}\nstdout:\n{completed.stdout}"
    )
    assert result["result"] == "PASS", result.get("failure")
    assert result["exitCode"] == 0
    assert result["assertions"]["failed"] == 0
    assert [step["index"] for step in result["steps"]] == list(range(1, 10)), (
        "the drive must report all nine steps"
    )
    assert all(
        item["passed"] for step in result["steps"] for item in step["assertions"]
    ), "every recorded assertion passed"

    # The ids are real and distinct per run: two runs cannot share a data root.
    assert result["documentId"], "the drive imported no document"
    assert result["unitId"], "the drive organized no unit"
    assert result["threadId"], "the drive created no thread"
    assert result["noteRevision"] == 2, "the draft must have moved exactly one revision"
    assert result["attemptId"], "the journey must record one Attempt"

    # Restart recovery is the point of the drive: a new process, same facts.
    assert result["pidBefore"] != result["pidAfter"]
    assert [worker["signal"] for worker in result["workers"]] == ["SIGTERM", "SIGTERM"]

    deltas = result["steps"][8]["deltas"]
    assert deltas["documents"] == 1
    assert deltas["studyThreads"] == 1
    assert deltas["providerCalls"] == 0, "the journey must not call a model"


def test_injected_missing_thread_fails_instead_of_passing(tmp_path: Path) -> None:
    completed, result = run_driver(
        tmp_path / "evidence", tmp_path / "root", "--inject-fault", "missing-thread"
    )

    assert completed.returncode == 1, (
        "a read of a thread that does not exist must fail the drive\n"
        f"stdout:\n{completed.stdout}\nstderr:\n{completed.stderr}"
    )
    assert result["result"] == "FAIL"
    failure = result["failure"]
    assert failure["kind"] == "assertion"
    # The message has to say which step and which id, or nobody can act on it.
    assert "step 8" in failure["message"]
    assert "thread-does-not-exist-in-this-run" in failure["message"]
    assert "404" in failure["message"]
    assert result["steps"][-1]["index"] == 8, "step 9 must not run after the failure"
    assert any(
        not item["passed"]
        for step in result["steps"]
        for item in step["assertions"]
    ), "the failed assertion is recorded, not swallowed"
