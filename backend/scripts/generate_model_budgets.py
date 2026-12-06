"""Write the frontend's copy of the model-action budget table.

Owner: ``backend/app/services/model_budget.py``. The frontend needs each action's
timeout and attempt count to size the request window it waits with (#149 R-02),
and it must not spell those numbers a second time (``#527``). So the table is
generated from the owner and committed; a test in
``backend/tests/test_model_budget_declaration.py`` fails when the committed file
no longer matches.

    backend/.venv/bin/python backend/scripts/generate_model_budgets.py          # write
    backend/.venv/bin/python backend/scripts/generate_model_budgets.py --check  # 1 when stale

The backend side keeps ``max_tokens`` out of the generated file: the frontend has
no use for it, and an unused mirror is one more thing that can drift.
"""

from __future__ import annotations

import sys
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[1]
REPOSITORY_ROOT = BACKEND_ROOT.parent
TARGET = REPOSITORY_ROOT / "frontend" / "src" / "lib" / "model-budgets.generated.ts"

sys.path.insert(0, str(BACKEND_ROOT))

from app.services import model_budget  # noqa: E402 - needs the path above


def render() -> str:
    """The generated TypeScript module, exactly as it is committed."""

    lines = [
        "/**",
        " * 模型动作的预算表 —— 由后端登记表生成，不要手改。",
        " *",
        " * 所有者：`backend/app/services/model_budget.py`。生成命令：",
        " *   backend/.venv/bin/python backend/scripts/generate_model_budgets.py",
        " * 陈旧会被 `backend/tests/test_model_budget_declaration.py` 判红。",
        " *",
        " * 每个动作只声明一次超时与尝试次数；前端的请求窗口由这张表推导",
        " * （`@/lib/request-timeouts`），不再各写一份数字（#527）。",
        " */",
        "export const MODEL_ACTION_BUDGETS = {",
    ]
    for row in model_budget.ACTIONS:
        lines.append(
            f"  {row.action}: {{ timeoutSeconds: {_seconds(row.timeout_seconds)}, "
            f"attempts: {row.attempts} }},"
        )
    lines.append("} as const")
    lines.append("")
    lines.append("export type ModelAction = keyof typeof MODEL_ACTION_BUDGETS")
    lines.append("")
    return "\n".join(lines)


def _seconds(value: float) -> str:
    """Print whole seconds without a trailing ``.0``, so the file reads plainly."""

    return str(int(value)) if float(value).is_integer() else repr(float(value))


def main(argv: list[str]) -> int:
    content = render()
    if "--check" in argv:
        current = TARGET.read_text(encoding="utf-8") if TARGET.is_file() else ""
        if current != content:
            print(f"STALE: {TARGET} does not match the registry.", file=sys.stderr)
            return 1
        print(f"OK: {TARGET} is current.")
        return 0
    TARGET.parent.mkdir(parents=True, exist_ok=True)
    TARGET.write_text(content, encoding="utf-8", newline="\n")
    print(f"wrote {TARGET}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
