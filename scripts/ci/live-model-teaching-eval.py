#!/usr/bin/env python3
"""Controlled live-model teaching evaluation entry (#1031).

Default invocation is a pure-local dry-run: it assembles the frozen #1028
teaching-behaviour sample set, Legacy/Adaptive inputs, input hashes, run HEAD,
authorization/budget contract and report without any Provider or network call.

Real model execution requires ``--run --enable-real-model
--allow-real-model-cost`` plus a provider profile, model, positive ``--max-calls``
and ``--budget-usd``, an authorization statement and an explicit sender
(``magpie`` or ``module:attr``). Missing configuration, over-limit plans,
missing results and invalid model output fail closed as NOT RUN without
automatic retries. The script never prints credential values.
"""
from __future__ import annotations

import argparse
import importlib
import json
import os
import sys
import time
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
BACKEND = ROOT / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from evals import live_model_teaching_eval as live  # noqa: E402

MAGPIE_KEY_ENV = "MAGPIE_JUDGE_KEY"
MAGPIE_BASE_URL_ENV = "ZHIFAN_LIVE_EVAL_BASE_URL"
DEFAULT_MAGPIE_BASE_URL = "http://127.0.0.1:3425"


def _magpie_sender(request: Mapping[str, Any]) -> Mapping[str, Any]:
    import httpx

    api_key = os.environ.get(MAGPIE_KEY_ENV, "")
    if not api_key:
        raise RuntimeError(f"missing credential env {MAGPIE_KEY_ENV}")
    base_url = os.environ.get(MAGPIE_BASE_URL_ENV, DEFAULT_MAGPIE_BASE_URL)
    messages = [{"role": "system", "content": request["systemPrompt"]}]
    for item in request.get("history") or []:
        if isinstance(item, Mapping):
            messages.append(
                {
                    "role": str(item.get("role") or "user"),
                    "content": str(item.get("content") or ""),
                }
            )
    messages.append({"role": "user", "content": request["userPrompt"]})
    started = time.monotonic()
    with httpx.Client(
        base_url=base_url,
        trust_env=False,
        timeout=60,
        headers={"Authorization": "Bearer " + api_key},
    ) as client:
        response = client.post(
            "/v1/chat/completions",
            json={
                "model": request["model"],
                "max_tokens": 1200,
                "stream": False,
                "messages": messages,
            },
        )
        response.raise_for_status()
        body = response.json()
    latency_ms = round((time.monotonic() - started) * 1000, 2)
    choices = body.get("choices") or []
    if not choices:
        return {"reply": "", "responseModel": body.get("model"), "usage": {}}
    choice = choices[0] or {}
    content = (choice.get("message") or {}).get("content")
    if choice.get("finish_reason") != "stop":
        content = ""
    usage = body.get("usage") or {}
    input_tokens = usage.get("prompt_tokens", usage.get("input_tokens"))
    output_tokens = usage.get("completion_tokens", usage.get("output_tokens"))
    cost = usage.get("costUsd", usage.get("cost"))
    return {
        "reply": content,
        "responseModel": body.get("model"),
        "usage": {
            "calls": 1,
            "inputTokens": input_tokens,
            "outputTokens": output_tokens,
        },
        "latencyMs": latency_ms,
        "costUsd": cost,
    }


def _load_sender(spec: str) -> tuple[Any | None, str | None]:
    if spec == "magpie":
        if not os.environ.get(MAGPIE_KEY_ENV):
            return None, f"missing credential env {MAGPIE_KEY_ENV}"
        return _magpie_sender, None
    if ":" not in spec:
        return None, (
            f"unsupported --sender {spec!r}; use 'magpie' or module:attribute"
        )
    module_name, _, attribute = spec.partition(":")
    if not module_name or not attribute:
        return None, f"--sender must look like module:attribute, got {spec!r}"
    try:
        module = importlib.import_module(module_name)
    except Exception as exc:  # noqa: BLE001 - report fail-closed sender config
        return None, f"cannot import sender module {module_name!r}: {type(exc).__name__}"
    sender = getattr(module, attribute, None)
    if sender is None:
        return None, f"sender target not found: {spec}"
    return sender, None


def _load_rerun(path_text: str) -> tuple[Mapping[str, Any] | None, str | None]:
    if not path_text:
        return None, None
    path = Path(path_text)
    if not path.is_file():
        return None, f"rerun report not found: {path_text}"
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return None, f"cannot read rerun report: {type(exc).__name__}"
    if not isinstance(payload, Mapping):
        return None, "rerun report must be a JSON object"
    return payload, None


def _summary_line(report: Mapping[str, Any]) -> str:
    return (
        "live_model_teaching_eval "
        f"mode={report.get('mode')} "
        f"status={report.get('status')} "
        f"callsPlanned={report['budget']['providerCallsPlanned']} "
        f"callsMade={report['budget']['providerCallsMade']} "
        f"retries={report['modelInvocation'].get('retries', 0)} "
        f"failClosed={report.get('failClosed')}"
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out-dir", default=str(live.DEFAULT_OUT_DIR))
    parser.add_argument("--sample-set", default=live.DEFAULT_SAMPLE_SET)
    parser.add_argument("--run-head", default="HEAD")
    parser.add_argument("--blind-seed", default=live.DEFAULT_BLIND_SEED)
    parser.add_argument("--run", action="store_true")
    parser.add_argument("--enable-real-model", action="store_true")
    parser.add_argument("--allow-real-model-cost", action="store_true")
    parser.add_argument("--provider-profile", default="")
    parser.add_argument("--model", default="")
    parser.add_argument("--max-calls", type=int, default=0)
    parser.add_argument("--budget-usd", type=float, default=0.0)
    parser.add_argument("--statement", default="")
    parser.add_argument(
        "--sender",
        default="",
        help="explicit live sender: magpie or module:attribute; never a secret value",
    )
    parser.add_argument("--unblind-out", default="")
    parser.add_argument("--rerun-of", default="")
    args = parser.parse_args(argv)

    if not args.run:
        report, _assembled, _cases = live.build_plan(
            sample_set_id=args.sample_set,
            run_head=args.run_head,
            blind_seed=args.blind_seed,
        )
    else:
        preflight: list[str] = []
        sender = None
        if args.sender:
            sender, sender_problem = _load_sender(args.sender)
            if sender_problem:
                preflight.append(sender_problem)
        rerun_report, rerun_problem = _load_rerun(args.rerun_of)
        if rerun_problem:
            preflight.append(rerun_problem)
        report = live.run_evaluation(
            sample_set_id=args.sample_set,
            run_head=args.run_head,
            enable_real_model=args.enable_real_model,
            allow_real_model_cost=args.allow_real_model_cost,
            provider_profile=args.provider_profile,
            model=args.model,
            max_calls=args.max_calls,
            budget_usd=args.budget_usd,
            statement=args.statement,
            blind_seed=args.blind_seed,
            sender=sender,
            rerun_of=rerun_report,
            preflight_problems=preflight,
        )
    unblind_out = Path(args.unblind_out) if args.unblind_out else None
    if unblind_out is not None and not unblind_out.is_absolute():
        unblind_out = live.ROOT / unblind_out
    out_dir = Path(args.out_dir)
    if not out_dir.is_absolute():
        out_dir = live.ROOT / out_dir
    json_path, markdown_path, unblind_path = live.write_report(
        report, out_dir, unblind_out=unblind_out
    )
    print(_summary_line(report))
    print(f"json={json_path.resolve()}")
    print(f"markdown={markdown_path.resolve()}")
    if unblind_path is not None:
        print(f"unblind={unblind_path.resolve()}")
    for failure in report.get("failures", []):
        print(
            f"FAIL {failure.get('caseId')} arm={failure.get('armId') or '-'} "
            f"type={failure.get('failureType')}",
            file=sys.stderr,
        )
    if report.get("status") == "COMPLETED":
        return 0
    if report.get("mode") == "dry-run" and not report.get("failClosed"):
        return 0
    if report.get("status") == "NOT RUN":
        return 2
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
