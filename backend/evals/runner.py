"""Offline evaluation CLI. Run from backend with ``python -m evals.runner``."""

from __future__ import annotations

import argparse
import hashlib
import inspect
import json
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from evals.scorer import (
    BUCKETS,
    JUDGED_BUCKETS,
    KNOWN_BUCKETS,
    score_error,
    score_generation_sample,
    score_verdict,
    summarize,
)
from evals.stats import bootstrap_difference, mcnemar_test, wilson_interval

ROOT = Path(__file__).resolve().parent
DATASETS = ROOT / "datasets"
OUT = ROOT / "out"


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    rows = []
    with path.open(encoding="utf-8") as stream:
        for line_number, line in enumerate(stream, 1):
            if not line.strip():
                continue
            try:
                value = json.loads(line)
            except json.JSONDecodeError as exc:
                rows.append({"id": f"{path.stem}-line-{line_number}",
                             "_parse_error": f"invalid JSON: {exc.msg}"})
                continue
            if not isinstance(value, dict):
                rows.append({"id": f"{path.stem}-line-{line_number}",
                             "_parse_error": "each row must be a JSON object"})
                continue
            rows.append(value)
    return rows


def _code_head() -> str | None:
    try:
        return subprocess.run(["git", "rev-parse", "HEAD"], check=True, capture_output=True,
                              text=True, cwd=ROOT.parent, timeout=5).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return None


def _offline_generation(row: dict[str, Any]) -> str:
    concepts = row.get("expected_concepts")
    if not isinstance(concepts, list):
        return ""
    return "\n".join(f"请解释{concept}，并说明它在材料中的作用。" for concept in concepts
                     if isinstance(concept, str))


def _generate_model(row: dict[str, Any], client: Any) -> tuple[str, dict[str, Any]]:
    from app.services.question_llm_service import (
        LLMContextChunk, generate_question_candidates_with_llm,
    )

    unit_text = row.get("unit_text")
    if not isinstance(unit_text, str) or not unit_text.strip():
        raise ValueError("unit_text is missing or empty")
    concepts = row.get("expected_concepts", [])
    result = generate_question_candidates_with_llm(
        learning_unit_title=f"Evaluation sample {row.get('id', '')}",
        learning_unit_summary=unit_text[:500],
        key_points=concepts if isinstance(concepts, list) else [],
        difficulties=[],
        chunks=[LLMContextChunk(chunk_id=str(row.get("id", "sample")), page=1,
                                content=unit_text)],
        source_refs=[],
        llm_client=client,
        max_questions=3,
    )
    if result.status != "generated":
        raise RuntimeError(f"generation service status={result.status}: {result.error_message or 'no detail'}")
    payloads = [candidate.payload for candidate in result.candidates]
    text = json.dumps(payloads, ensure_ascii=False, sort_keys=True)
    return text, {"generation_status": result.status, "questions": payloads}


def _run_generation(rows: list[dict[str, Any]], arm: str) -> tuple[list[dict[str, Any]], str | None, str | None]:
    client = None
    model_id = None
    prompt_hash = None
    if arm == "model":
        from app.services import model_access
        from app.services.agent.wiring import build_services
        from app.services.agent_store_sqlite import build_store
        from app.storage.database import get_default_database_path

        db_path = get_default_database_path()
        services = build_services(store=build_store(db_path), db_path=db_path)
        access = model_access.resolve(services)
        if access.client is None:
            raise RuntimeError(
                "--arm model requires a usable provider selected in AI & Model settings "
                f"({access.reason})."
            )
        client = access.client
        model_id = access.model_id
        from app.services.question_llm_service import _build_prompt
        prompt_hash = hashlib.sha256(inspect.getsource(_build_prompt).encode("utf-8")).hexdigest()

    output = []
    for row in rows:
        record = {"id": row.get("id")}
        if row.get("_parse_error"):
            record.update(score_error(row["_parse_error"]))
            output.append(record)
            continue
        try:
            if arm == "offline":
                generated = _offline_generation(row)
                detail = {"generated_text": generated}
            else:
                generated, detail = _generate_model(row, client)
            scored = score_generation_sample(row.get("expected_concepts"), generated)
            record.update(detail)
            record.update(scored)
        except Exception as exc:
            record.update(score_error(f"{type(exc).__name__}: {exc}"))
        output.append(record)
    return output, model_id, prompt_hash


def _run_grading(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    from app.services.answer_service import _judge_answer

    output = []
    for row in rows:
        record = {
            "id": row.get("id"),
            "expected": row.get("expected"),
            "question": row.get("question"),
            "grading_requirement": row.get("grading_requirement"),
            "category": row.get("category"),
            "split": row.get("split"),
        }
        if row.get("_parse_error"):
            record.update(score_error(row["_parse_error"]))
            output.append(record)
            continue
        try:
            points = row.get("reference_points")
            if not isinstance(points, list) or not points or any(
                    not isinstance(point, str) or not point.strip() for point in points):
                raise ValueError("reference_points missing or invalid")
            if not isinstance(row.get("answer"), str):
                raise ValueError("answer missing or invalid")
            if not isinstance(row.get("question"), str) or not row["question"].strip():
                raise ValueError("question missing or invalid")
            judgment = _judge_answer(row["answer"], "，".join(points))
            scored = score_verdict(row.get("expected"), judgment.result)
            record.update(scored)
            record["missing_points"] = judgment.missing_points
        except Exception as exc:
            record.update(score_error(f"{type(exc).__name__}: {exc}"))
        output.append(record)
    return output


def run(arm: str, dataset: str) -> Path:
    dataset_path = DATASETS / f"{dataset}.jsonl"
    rows = _read_jsonl(dataset_path)
    dataset_manifest = json.loads((DATASETS / "manifest.json").read_text(encoding="utf-8"))

    if dataset == "grading":
        if arm == "model":
            raise ValueError("--arm model is only supported for the generation dataset")
        results = _run_grading(rows)
        model_id, prompt_hash = None, None
    else:
        results, model_id, prompt_hash = _run_generation(rows, arm)

    run_id = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ") + f"-{dataset}-{arm}"
    run_dir = OUT / run_id
    run_dir.mkdir(parents=True, exist_ok=False)
    with (run_dir / "results.jsonl").open("w", encoding="utf-8", newline="\n") as stream:
        for record in results:
            stream.write(json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n")
    summary = summarize(results)
    (run_dir / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8", newline="\n")
    manifest = {
        "dataset": dataset,
        "dataset_version": dataset_manifest["version"],
        "purpose": dataset_manifest["datasets"][dataset]["purpose"],
        "arm": arm,
        "model": model_id,
        "prompt_sha256": prompt_hash,
        "code_head": _code_head(),
        "sample_count": len(rows),
    }
    (run_dir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8", newline="\n")
    print(json.dumps({"run_dir": str(run_dir), **summary}, ensure_ascii=False, sort_keys=True))
    return run_dir


def compare_results(path_a: Path, path_b: Path) -> dict[str, Any]:
    """Compare two result files with matching run manifests and item IDs."""
    manifest_a_path = path_a.parent / "manifest.json"
    manifest_b_path = path_b.parent / "manifest.json"
    if not manifest_a_path.is_file() or not manifest_b_path.is_file():
        raise ValueError("both results files must have a sibling manifest.json")
    manifest_a = json.loads(manifest_a_path.read_text(encoding="utf-8"))
    manifest_b = json.loads(manifest_b_path.read_text(encoding="utf-8"))
    # Both fields must be present and non-empty: comparing two hand-written or
    # legacy manifests that lack them would compare None == None and silently
    # proceed, which is exactly the "compare nothing" failure this guard exists
    # to prevent.
    for label, manifest in (("A", manifest_a), ("B", manifest_b)):
        if not str(manifest.get("dataset") or "").strip():
            raise ValueError(f"manifest {label} has no dataset name")
        if not str(manifest.get("dataset_version") or "").strip():
            raise ValueError(f"manifest {label} has no dataset version")
    if (manifest_a["dataset"] != manifest_b["dataset"]
            or manifest_a["dataset_version"] != manifest_b["dataset_version"]):
        raise ValueError("runs use different datasets or dataset versions")

    rows_a = _read_jsonl(path_a)
    rows_b = _read_jsonl(path_b)
    indexed_a = _index_results(rows_a, path_a)
    indexed_b = _index_results(rows_b, path_b)
    if indexed_a.keys() != indexed_b.keys():
        raise ValueError("runs do not contain the same question ID set")

    def actual(row: dict[str, Any]) -> str:
        value = row.get("actual")
        return value if isinstance(value, str) and value in KNOWN_BUCKETS else "error"

    counts_a = {bucket: sum(actual(row) == bucket for row in indexed_a.values())
                for bucket in BUCKETS}
    counts_b = {bucket: sum(actual(row) == bucket for row in indexed_b.values())
                for bucket in BUCKETS}
    denom_a = sum(counts_a[key] for key in JUDGED_BUCKETS)
    denom_b = sum(counts_b[key] for key in JUDGED_BUCKETS)
    n_a, n_b = counts_a["correct"], counts_b["correct"]
    interval_a = wilson_interval(n_a, denom_a)
    interval_b = wilson_interval(n_b, denom_b)

    paired = []
    transitions = {"a_only_correct": 0, "b_only_correct": 0,
                   "both_correct": 0, "both_not_correct": 0}
    excluded = {"unknown_or_error_in_a": 0, "unknown_or_error_in_b": 0,
                "excluded_from_pairing": 0}
    for item_id in sorted(indexed_a):
        a_result = actual(indexed_a[item_id])
        b_result = actual(indexed_b[item_id])
        if a_result not in JUDGED_BUCKETS:
            excluded["unknown_or_error_in_a"] += 1
        if b_result not in JUDGED_BUCKETS:
            excluded["unknown_or_error_in_b"] += 1
        if a_result not in JUDGED_BUCKETS or b_result not in JUDGED_BUCKETS:
            excluded["excluded_from_pairing"] += 1
            continue
        a_correct, b_correct = a_result == "correct", b_result == "correct"
        paired.append((a_correct, b_correct))
        if a_correct and b_correct:
            transitions["both_correct"] += 1
        elif a_correct:
            transitions["a_only_correct"] += 1
        elif b_correct:
            transitions["b_only_correct"] += 1
        else:
            transitions["both_not_correct"] += 1

    test = mcnemar_test(transitions["a_only_correct"], transitions["b_only_correct"])
    identical = all(actual(indexed_a[item_id]) == actual(indexed_b[item_id])
                    for item_id in indexed_a)
    if identical and len(paired) < 10:
        conclusion = "无差异：两份结果逐题判定一致；但配对可判样本不足以下结论。"
    elif identical:
        conclusion = "无差异：两份结果逐题判定一致；这描述观察到的输出，不代表总体等效。"
    elif len(paired) < 10:
        conclusion = "不足以下结论：配对可判样本少于 10；p 值仅供描述，不宣称有效。"
    elif test["p_value"] < 0.05 and test["direction"] in {"A", "B"}:
        conclusion = f"在这个样本上方向一致：{test['direction']} 较多题目判对（精确 McNemar p < 0.05）。"
    else:
        conclusion = "差异不足以判定（精确 McNemar p >= 0.05）。"

    return {
        "dataset": manifest_a.get("dataset"),
        "runs": {"A": str(path_a), "B": str(path_b)},
        "success_definition": "actual == correct",
        "rate_denominator": "correct + partial + incorrect; unknown/error excluded",
        "runs_summary": {
            "A": {"correct": n_a, "denominator": denom_a, "unknown": counts_a["unknown"],
                  "error": counts_a["error"], "proportion": n_a / denom_a if denom_a else None,
                  "wilson_95": interval_a},
            "B": {"correct": n_b, "denominator": denom_b, "unknown": counts_b["unknown"],
                  "error": counts_b["error"], "proportion": n_b / denom_b if denom_b else None,
                  "wilson_95": interval_b},
        },
        "paired_denominator": "items where both actual values are correct/partial/incorrect",
        "paired_n": len(paired),
        "paired_changes": transitions,
        "excluded": excluded,
        "mcnemar": test,
        "bootstrap_95_difference_A_minus_B": bootstrap_difference(paired),
        "conclusion": conclusion,
    }


def _index_results(rows: list[dict[str, Any]], path: Path) -> dict[str, dict[str, Any]]:
    indexed: dict[str, dict[str, Any]] = {}
    for row in rows:
        item_id = row.get("id")
        if not isinstance(item_id, str) or not item_id:
            raise ValueError(f"{path}: result row is missing a valid id")
        if item_id in indexed:
            raise ValueError(f"{path}: duplicate result id {item_id!r}")
        indexed[item_id] = row
    return indexed


def _print_comparison(path_a: Path, path_b: Path) -> None:
    comparison = compare_results(path_a, path_b)
    print(json.dumps(comparison, ensure_ascii=False, sort_keys=True, indent=2))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--arm", choices=("offline", "model"), default="offline")
    parser.add_argument("--dataset", choices=("generation", "grading"))
    parser.add_argument("--compare", nargs=2, metavar=("A_RESULTS_JSONL", "B_RESULTS_JSONL"),
                        help="compare two runs with matching sibling manifests")
    args = parser.parse_args(argv)
    try:
        if args.compare:
            _print_comparison(Path(args.compare[0]), Path(args.compare[1]))
        else:
            if not args.dataset:
                parser.error("--dataset is required unless --compare is used")
            run(args.arm, args.dataset)
    except Exception as exc:
        print(f"ERROR: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
