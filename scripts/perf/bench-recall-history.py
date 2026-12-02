#!/usr/bin/env python3
"""Measure GET /api/documents/{document_id}/history on a synthetic dataset.

Issue #78: ``recall_service.list_history`` builds one full attempt detail per
record and then keeps a few list fields. This script builds isolated synthetic
history at several sizes and reports, per size:

* SQL statements executed by one history read (total and ``SELECT`` only),
* response bytes of the service result and of the HTTP body,
* wall time of repeated warm reads (direct service call and HTTP GET),
* the per-row cost of the full detail read the list currently performs.

Everything runs on a private data root under ``--workdir``; the checked-out
``data/`` directory is never touched. The dataset is built through the real
HTTP API (upload, recall creation, answer submission, self-check, review start)
so the stored snapshots, self-assessments and review links have production
shape.

Run it from the backend root through the repository wrapper:

    bash scripts/backend-python.sh ../scripts/perf/bench-recall-history.py \\
        --workdir ../.logs/perf/recall-history --sizes 10,100,500 --repeats 15 \\
        --output ../.logs/perf/recall-history/result.json
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import sqlite3
import statistics
import subprocess
import sys
import time
from pathlib import Path

SIZES = (10, 100, 500)
DOC_PREFIX = "doc-history-"


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workdir", default="../.logs/perf/recall-history")
    parser.add_argument("--sizes", default=",".join(str(size) for size in SIZES))
    parser.add_argument("--repeats", type=int, default=15)
    parser.add_argument("--warmup", type=int, default=3)
    parser.add_argument("--output", default="")
    parser.add_argument(
        "--measure-only",
        action="store_true",
        help="measure the dataset recorded in <workdir>/dataset.json instead of seeding",
    )
    parser.add_argument(
        "--dump-lists",
        default="",
        help="write each size's full list response here for a content diff between runs",
    )
    parser.add_argument(
        "--rebuild",
        action="store_true",
        help="delete an existing dataset in --workdir before seeding",
    )
    return parser.parse_args(argv)


def markdown_fixture(path: Path) -> Path:
    """A document with enough paragraphs to produce several learning units."""
    paragraphs = "\n\n".join(
        f"paragraph-{index:02d}: " + "正文事实，用于构造阅读单元与来源引用。" * 6
        for index in range(40)
    )
    path.write_text(f"# 历史列表基准\n\n{paragraphs}\n", encoding="utf-8", newline="\n")
    return path


def seed_document(client, workdir: Path, size: int) -> dict[str, object]:
    """Upload one document and return its id plus recall questions per unit."""
    from app.services.learning_unit_service import (
        generate_learning_units_for_document,
        save_learning_units,
    )
    from app.storage import database

    source = markdown_fixture(workdir / f"history-{size}.md")
    upload = client.post(
        "/api/documents/upload",
        files={"file": (source.name, source.read_bytes(), "application/octet-stream")},
    )
    if upload.status_code != 200:
        raise SystemExit(f"upload failed for size {size}: {upload.status_code} {upload.text}")
    document_id = upload.json()["documentId"]
    db_path = database.get_default_database_path()
    units = generate_learning_units_for_document(document_id, db_path=db_path, chunks_per_unit=1)
    save_learning_units(document_id, units, db_path=db_path)
    questions = []
    for unit in units:
        response = client.post(f"/api/documents/{document_id}/learning-units/{unit.id}/recall")
        if response.status_code != 200:
            raise SystemExit(f"recall creation failed: {response.status_code} {response.text}")
        questions.append(response.json()["questionId"])
    if not questions:
        raise SystemExit(f"document {document_id} produced no learning units")
    return {"documentId": document_id, "questions": questions, "units": len(units)}


def submit(client, question_id: str, index: int, *, review_task_id: str | None = None) -> dict:
    body = {
        "answer": f"第 {index} 次复述：我记住的要点与条件。",
        "action": "answer",
        "idempotencyKey": f"bench-{question_id}-{index}",
    }
    if review_task_id is not None:
        body["reviewTaskId"] = review_task_id
    response = client.post(f"/api/recall/questions/{question_id}/answer", json=body)
    if response.status_code != 200:
        raise SystemExit(f"answer failed: {response.status_code} {response.text}")
    return response.json()


def seed_history(client, workdir: Path, size: int, *, review_every: int, check_every: int) -> dict:
    """Create ``size`` attempts with a mixed self-check and review population."""
    document = seed_document(client, workdir, size)
    document_id = document["documentId"]
    questions = document["questions"]
    attempts = []
    for index in range(size):
        question_id = questions[index % len(questions)]
        record = submit(client, question_id, index)
        attempt_id = record["attemptId"]
        attempts.append({"attemptId": attempt_id, "questionId": question_id})
        if check_every and index % check_every == 0:
            response = client.post(
                f"/api/documents/{document_id}/history/{attempt_id}/self-check",
                json={"selfAssessment": "MATCHES_REFERENCE", "idempotencyKey": f"check-{index}"},
            )
            if response.status_code != 200:
                raise SystemExit(f"self-check failed: {response.status_code} {response.text}")
    review_count = 0
    if review_every:
        for index in range(0, size, review_every):
            source = attempts[index]
            start = client.post(
                f"/api/documents/{document_id}/history/{source['attemptId']}/review",
                json={"idempotencyKey": f"review-{index}"},
            )
            if start.status_code != 200:
                continue
            review_task_id = start.json().get("reviewTaskId")
            if not review_task_id:
                continue
            submit(client, source["questionId"], 100000 + index, review_task_id=review_task_id)
            review_count += 1
    return {
        "documentId": document_id,
        "questions": len(questions),
        "units": document["units"],
        "attempts": size + review_count,
        "selfChecked": len(range(0, size, check_every)) if check_every else 0,
        "reviewed": review_count,
    }


class QueryCounter:
    """Count statements executed on the read-only connections the list opens."""

    def __init__(self) -> None:
        self.statements: list[str] = []

    def install(self):
        from app.storage import database

        original = database.get_readonly_connection

        def traced(db_path=None):
            connection = original(db_path)
            connection.set_trace_callback(self.statements.append)
            return connection

        database.get_readonly_connection = traced
        return original

    def reset(self) -> None:
        self.statements.clear()

    def selects(self) -> list[str]:
        return [text for text in self.statements if text.lstrip().upper().startswith("SELECT")]


def percentiles(values: list[float]) -> dict[str, float]:
    ordered = sorted(values)
    return {
        "median": round(statistics.median(ordered), 3),
        "min": round(ordered[0], 3),
        "max": round(ordered[-1], 3),
        "p95": round(ordered[min(len(ordered) - 1, int(round(0.95 * (len(ordered) - 1))))], 3),
    }


def detail_payload_bytes(db_path: Path, document_id: str) -> int:
    """Bytes of the per-attempt JSON the current list parses and throws away."""
    with sqlite3.connect(f"file:{db_path}?mode=ro", uri=True) as connection:
        row = connection.execute(
            """SELECT COALESCE(SUM(LENGTH(q.instrument_snapshot_json) + LENGTH(a.observation_context_json)), 0)
               FROM answer_attempts a JOIN questions q ON q.id = a.question_id
               JOIN learning_units lu ON lu.id = q.learning_unit_id WHERE lu.document_id = ?""",
            (document_id,),
        ).fetchone()
    return int(row[0] or 0)


def measure(client, dataset: dict, *, repeats: int, warmup: int) -> dict:
    from app.services import recall_service
    from app.storage import database

    document_id = dataset["documentId"]
    db_path = database.get_default_database_path()
    counter = QueryCounter()
    original = counter.install()
    try:
        result = recall_service.list_history(document_id, db_path=db_path)
        counter.reset()
        result = recall_service.list_history(document_id, db_path=db_path)
        statement_count = len(counter.statements)
        select_count = len(counter.selects())
        select_samples = sorted({text.strip().splitlines()[0][:110] for text in counter.selects()})
    finally:
        database.get_readonly_connection = original

    service_times = []
    http_times = []
    http_bytes = 0
    for index in range(warmup + repeats):
        started = time.perf_counter()
        result = recall_service.list_history(document_id, db_path=db_path)
        elapsed = (time.perf_counter() - started) * 1000
        started = time.perf_counter()
        response = client.get(f"/api/documents/{document_id}/history")
        http_elapsed = (time.perf_counter() - started) * 1000
        if response.status_code != 200:
            raise SystemExit(f"history GET failed: {response.status_code} {response.text}")
        http_bytes = len(response.content)
        if index >= warmup:
            service_times.append(elapsed)
            http_times.append(http_elapsed)

    attempts = result["attempts"]
    return {
        "attemptsReturned": len(attempts),
        "statements": statement_count,
        "selects": select_count,
        "statementsPerAttempt": round(statement_count / max(1, len(attempts)), 3),
        "selectSamples": select_samples,
        "serviceBytes": len(json.dumps(result, ensure_ascii=False).encode("utf-8")),
        "httpBytes": http_bytes,
        "detailSourceBytes": detail_payload_bytes(db_path, document_id),
        "serviceMs": percentiles(service_times),
        "httpMs": percentiles(http_times),
        "sample": attempts[:1],
    }


def single_detail_ms(db_path: Path, document_id: str, attempt_id: str) -> float:
    from app.services import recall_service

    started = time.perf_counter()
    for _ in range(20):
        recall_service.get_attempt(document_id, attempt_id, db_path=db_path)
    return round((time.perf_counter() - started) / 20 * 1000, 3)


def environment() -> dict[str, str]:
    from app.storage import database

    try:
        head = subprocess.run(
            ["git", "rev-parse", "HEAD"], capture_output=True, text=True, check=True
        ).stdout.strip()
        tree = subprocess.run(
            ["git", "rev-parse", "HEAD^{tree}"], capture_output=True, text=True, check=True
        ).stdout.strip()
        dirty = subprocess.run(
            ["git", "status", "--porcelain"], capture_output=True, text=True, check=True
        ).stdout.strip()
    except (subprocess.CalledProcessError, FileNotFoundError):
        head, tree, dirty = "unknown", "unknown", "unknown"
    cpu = platform.processor() or platform.machine()
    try:
        for line in Path("/proc/cpuinfo").read_text().splitlines():
            if line.startswith("model name"):
                cpu = line.split(":", 1)[1].strip()
                break
    except OSError:
        pass
    return {
        "gitHead": head,
        "gitTree": tree,
        "worktreeDirty": "yes" if dirty else "no",
        "python": sys.version.split()[0],
        "sqlite": sqlite3.sqlite_version,
        "platform": platform.platform(),
        "cpu": cpu,
        "dbPath": str(database.get_default_database_path()),
    }


def main(argv: list[str]) -> int:
    args = parse_args(argv)
    workdir = Path(args.workdir).resolve()
    sizes = [int(part) for part in args.sizes.split(",") if part.strip()]
    data_root = workdir / "data"
    if args.rebuild and data_root.exists():
        import shutil

        shutil.rmtree(data_root)
    if not args.measure_only and data_root.exists() and any(data_root.iterdir()):
        raise SystemExit(
            f"{data_root} already holds a dataset; pass --rebuild to replace it"
        )
    data_root.mkdir(parents=True, exist_ok=True)
    os.environ["ZHIFAN_IPC_DATA_DIR"] = str(data_root)
    workdir.mkdir(parents=True, exist_ok=True)

    from fastapi.testclient import TestClient

    from app.main import app
    from app.storage import database

    if database.get_default_data_dir() != data_root:
        raise SystemExit(f"data root is {database.get_default_data_dir()}, expected {data_root}")

    client = TestClient(app)
    manifest_path = workdir / "dataset.json"
    datasets: dict[str, dict] = {}
    if args.measure_only:
        if not manifest_path.exists():
            raise SystemExit(f"{manifest_path} is missing; seed once without --measure-only")
        datasets = json.loads(manifest_path.read_text(encoding="utf-8"))
        sizes = [int(size) for size in datasets]
    results = {
        "environment": environment(),
        "settings": {"sizes": sizes, "repeats": args.repeats, "warmup": args.warmup,
                     "measureOnly": args.measure_only},
        "sizes": {},
    }
    started = time.perf_counter()
    for size in sizes:
        if args.measure_only:
            dataset = datasets[str(size)]
        else:
            print(f"seeding {size} attempts ...", file=sys.stderr, flush=True)
            dataset = seed_history(client, workdir, size, review_every=10, check_every=2)
            datasets[str(size)] = dataset
        measured = measure(client, dataset, repeats=args.repeats, warmup=args.warmup)
        if args.dump_lists:
            dump_dir = Path(args.dump_lists)
            dump_dir.mkdir(parents=True, exist_ok=True)
            from app.services import recall_service

            full = recall_service.list_history(
                dataset["documentId"], db_path=database.get_default_database_path())
            (dump_dir / f"{size}.json").write_text(
                json.dumps(full, ensure_ascii=False, sort_keys=True) + "\n", encoding="utf-8")
        attempt_id = measured["sample"][0]["attemptId"] if measured["sample"] else None
        measured["detailMs"] = (
            single_detail_ms(database.get_default_database_path(), dataset["documentId"], attempt_id)
            if attempt_id
            else None
        )
        measured["dataset"] = dataset
        results["sizes"][str(size)] = measured
        print(
            f"  attempts={measured['attemptsReturned']} statements={measured['statements']} "
            f"selects={measured['selects']} http_bytes={measured['httpBytes']} "
            f"service_median_ms={measured['serviceMs']['median']} "
            f"http_median_ms={measured['httpMs']['median']}",
            file=sys.stderr,
            flush=True,
        )
    results["elapsedSeconds"] = round(time.perf_counter() - started, 1)
    if not args.measure_only:
        manifest_path.write_text(json.dumps(datasets, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    payload = json.dumps(results, ensure_ascii=False, indent=2)
    if args.output:
        output = Path(args.output)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(payload + "\n", encoding="utf-8")
        print(f"wrote {output}", file=sys.stderr)
    print(payload)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
