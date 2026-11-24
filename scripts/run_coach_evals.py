#!/usr/bin/env python3
"""QA-COACH-EVAL-01 · 教练评测脚手架入口。

三种模式，默认不需要网络、不需要凭据、不产生费用：

    python scripts/run_coach_evals.py --check
        校验语料结构、路由契约与指标契约；只读。

    python scripts/run_coach_evals.py --plan [--split dev|holdout|all]
        打印"一次授权运行会跑什么"的计划（轮数、调用上限、token 预算）。

    python scripts/run_coach_evals.py --run --allow-real-model-cost \\
        --provider-profile <id> --max-calls <n> --budget-usd <n> \\
        --statement "<谁授权了这次花费>" --sender <module:attr>
        **本仓库不提供真实 provider 的真实 sender**（它会真的花钱）。
        没有显式授权与 sender 时，这里在发出任何请求之前退出并打印 NOT RUN。

环境陷阱（上一轮真实踩到）：``backend/.venv`` 的 editable 安装指向主 checkout，
因此脚本运行前必须让 ``app`` 从本 worktree 导入。本文件先把
``<worktree>/backend`` 插到 ``sys.path`` 首位并断言 ``app.__file__`` 属于本
worktree，不属于就拒绝运行（而不是悄悄跑主 checkout 的代码）。
"""

from __future__ import annotations

import argparse
import importlib
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND = REPO_ROOT / "backend"

NOT_RUN_MESSAGE = (
    "L3 真实模型教学质量本轮 NOT RUN：真实 Provider 验收需用户单独授权 + 调用预算。\n"
    "需要同时提供 --allow-real-model-cost、--provider-profile、--max-calls、--budget-usd、\n"
    "--statement 与 --sender <module:attr>；缺任何一项都在发出请求之前退出。"
)


def _ensure_worktree_import() -> None:
    backend = str(BACKEND)
    if sys.path[:1] != [backend]:
        if backend in sys.path:
            sys.path.remove(backend)
        sys.path.insert(0, backend)
    import app  # noqa: F401  (import after path fix on purpose)

    app_file = Path(app.__file__).resolve()
    if BACKEND not in app_file.parents:
        raise SystemExit(
            "refusing to run: app imported from "
            f"{app_file}, not from this worktree ({BACKEND}). "
            "Set PYTHONPATH=<worktree>/backend before running by script."
        )


def _load_sender(spec: str):
    module_name, _, attribute = spec.partition(":")
    if not module_name or not attribute:
        raise SystemExit(f"--sender must look like module:attribute, got {spec!r}")
    module = importlib.import_module(module_name)
    sender = getattr(module, attribute, None)
    if sender is None:
        raise SystemExit(f"--sender target not found: {spec}")
    return sender


def main(argv: list[str] | None = None) -> tuple[int, str]:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--check", action="store_true", help="validate the corpus only")
    parser.add_argument("--plan", action="store_true", help="print the planned run")
    parser.add_argument(
        "--route-check", action="store_true",
        help="check every corpus expectation against the deterministic router (no model)")
    parser.add_argument("--run", action="store_true", help="attempt a real-model run (authorization required)")
    parser.add_argument("--split", default="dev", choices=("dev", "holdout", "all"))
    parser.add_argument("--allow-real-model-cost", action="store_true")
    parser.add_argument("--provider-profile", default="")
    parser.add_argument("--max-calls", type=int, default=0)
    parser.add_argument("--budget-usd", type=float, default=0.0)
    parser.add_argument("--statement", default="")
    parser.add_argument("--sender", default="")
    parser.add_argument("--out", default="", help="write the JSON result here instead of stdout")
    args = parser.parse_args(argv)

    _ensure_worktree_import()
    from tests.evals import coach_eval_harness as harness
    from tests.evals import coach_eval_runner as runner

    corpus = harness.load_corpus()
    legal_routes = {(mode.value, skill.value)
                    for mode, skills in _compatible_skills().items() for skill in skills}
    errors = harness.validate_corpus(corpus, legal_routes=legal_routes)
    if errors:
        return 1, "corpus invalid:\n" + "\n".join(f"- {error}" for error in errors)

    split = None if args.split == "all" else args.split

    if args.route_check:
        return 0, json.dumps(_routing_report(corpus), ensure_ascii=False, indent=2)

    if args.check or not (args.plan or args.run):
        plan = harness.plan_corpus(corpus, split=split)
        return 0, (
            f"corpus ok: {harness.CORPUS_VERSION}, cases={plan['cases']}, "
            f"turns={plan['turns']}, maxCalls={plan['maxCalls']}"
        )

    if args.plan:
        return 0, json.dumps(harness.plan_corpus(corpus, split=split), ensure_ascii=False, indent=2)

    # --run
    if not (args.allow_real_model_cost and args.sender and args.provider_profile
            and args.max_calls > 0 and args.budget_usd > 0 and args.statement.strip()):
        return 2, NOT_RUN_MESSAGE

    sender = _load_sender(args.sender)
    result = runner.run_live(
        corpus,
        sender=sender,
        split=split or "dev",
        synthetic=False,
        authorization=runner.RunAuthorization(
            allow_real_model_cost=args.allow_real_model_cost,
            provider_profile=args.provider_profile,
            max_calls=args.max_calls,
            budget_usd=args.budget_usd,
            statement=args.statement,
        ),
    )
    payload = json.dumps(result, ensure_ascii=False, indent=2)
    if args.out:
        Path(args.out).write_text(payload, encoding="utf-8")
        return 0, f"wrote {args.out}"
    return 0, payload


def _routing_report(corpus) -> dict:
    _ensure_worktree_import()
    from app.services.agent.skills.routing import route_skill
    from app.services.agent.teaching import COMPATIBLE_SKILLS

    try:
        from app.services.agent.teaching import effective_teaching_mode
    except ImportError:  # pragma: no cover - version dependent
        effective_teaching_mode = None

    from tests.evals import coach_eval_harness as harness

    return harness.routing_report(
        corpus,
        route_fn=lambda *, mode, learner_request, compatible: route_skill(
            mode=mode, learner_request=learner_request, compatible=compatible),
        compatible={mode.value: {skill.value for skill in skills}
                    for mode, skills in COMPATIBLE_SKILLS.items()},
        effective_mode_fn=effective_teaching_mode,
    )


def _compatible_skills():
    _ensure_worktree_import()
    from app.services.agent.teaching import COMPATIBLE_SKILLS

    return COMPATIBLE_SKILLS


if __name__ == "__main__":
    code, output = main(sys.argv[1:])
    print(output)
    raise SystemExit(code)
