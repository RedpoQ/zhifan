#!/usr/bin/env python3
"""Read-only code-to-doc drift check for enumerable facts.

The documentation gates already check that links resolve and cited paths exist.
This check answers a different question: does the current source still match what
the current-state documents say it contains? It reads five enumerable surfaces
from source and compares them with the single owner document for each fact:

1. **Frontend routes** — ``frontend/src/routes/app-routes.tsx`` registered paths
   against the route list in ``docs/CURRENT_PRODUCT_SCOPE.md`` §3 (``首页与导航``).
   A trailing ``*`` in the document is a prefix wildcard; routes explicitly listed
   as deleted bare aliases ("这 6 条**裸别名已删除") are excluded from the list.

2. **Frontend pages** — every non-test ``frontend/src/pages/*.tsx`` must be
   referenced by the route modules or ``AppShell``; an orphan page is drift.

3. **API wiring** — every ``backend/app/api/*.py`` that declares ``@router``
   routes must be imported and included by ``backend/app/api/router.py`` (core
   list or deferred group).

4. **Documented API paths** — every backticked ``/api/...`` token in
   ``docs/CURRENT_PRODUCT_SCOPE.md`` must resolve to a backend route. Placeholder
   names (``{card}`` vs ``{card_id}``) are normalized; a token matches a route
   exactly, as a prefix of a route (``/api/artifacts`` covers child routes), or
   with a trailing ``*`` prefix wildcard.

5. **UI tokens and primitives** — custom properties backticked in
   ``docs/UI_DESIGN_SPEC.md`` must be defined in ``frontend/src/styles/*.css``,
   the six ``--spacing-*`` Gestalt tiers must exist in ``tokens.css``, the
   documented ``components/ui`` primitives must exist, and ``SURFACE_FLAT`` must
   be exported by ``surface.ts``.

Known, accepted drift lives in ``scripts/doc_drift_baseline.json``. The baseline
is a ratchet: an entry that no longer matches current drift fails the check so
exceptions can only shrink, never silently persist.

This script is static only: it does not import application code, open a network
connection or write files. ``docs/TEST_GATE.md`` owns the gate contract; use
``--json`` for the machine-readable report.

Usage:
    python3 scripts/check_doc_drift.py [--repo-root PATH] [--json] [--baseline PATH] [-v]

Exit codes: 0 = clean, 1 = drift or stale baseline, 2 = usage/environment error.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path

DEFAULT_BASELINE = "scripts/doc_drift_baseline.json"
SCOPE_DOC = "docs/CURRENT_PRODUCT_SCOPE.md"
UI_SPEC_DOC = "docs/UI_DESIGN_SPEC.md"
ROUTE_ROW_PREFIX = "| 首页与导航 |"
DELETED_ALIAS_MARKER = "这 6 条"
PAGE_WIRED_FILES = (
    "frontend/src/routes/app-routes.tsx",
    "frontend/src/routes/lazy-pages.tsx",
    "frontend/src/components/layout/AppShell.tsx",
)
UI_PRIMITIVES = ("Spinner", "Kbd", "Collapse", "Select", "Checkbox", "Dialog")
SPACING_TIERS = ("tight", "inline", "stack", "region", "group", "section")


@dataclass(frozen=True)
class Drift:
    check: str
    kind: str
    item_id: str
    owner: str
    detail: str

    def as_dict(self) -> dict[str, str]:
        return {
            "check": self.check,
            "kind": self.kind,
            "id": self.item_id,
            "owner": self.owner,
            "detail": self.detail,
        }


def _read(root: Path, relative: str) -> str:
    path = root / relative
    if not path.is_file():
        raise FileNotFoundError(f"missing required file: {relative}")
    return path.read_text(encoding="utf-8")


def _registered_routes(root: Path) -> list[str]:
    source = _read(root, "frontend/src/routes/app-routes.tsx")
    routes: list[str] = []
    if "index: true" in source:
        routes.append("/")
    for raw in re.findall(r"path:\s*['\"]([^'\"]*)['\"]", source):
        if raw == "*" or raw == "":
            continue
        routes.append(raw if raw.startswith("/") else "/" + raw)
    return sorted(set(routes))


def _route_row(scope_doc: str) -> str:
    for line in scope_doc.splitlines():
        if line.startswith(ROUTE_ROW_PREFIX):
            return line
    raise ValueError(f"{SCOPE_DOC}: missing {ROUTE_ROW_PREFIX} row")


def _documented_route_patterns(scope_doc: str) -> list[str]:
    row = _route_row(scope_doc)
    deleted_segment = ""
    if "旧路由按" in row and DELETED_ALIAS_MARKER in row:
        deleted_segment = row.split("旧路由按", 1)[1].split(DELETED_ALIAS_MARKER, 1)[0]
    deleted = set(re.findall(r"`(/[^`]*)`", deleted_segment))
    tokens = set(re.findall(r"`(/[A-Za-z0-9_/:.*{}-]*)`", row))
    tokens = {token for token in tokens if not token.startswith("/api/")}
    return sorted(tokens - deleted)


def _route_covered(route: str, patterns: list[str]) -> bool:
    for pattern in patterns:
        wildcard = pattern.endswith("*")
        base = pattern.rstrip("*")
        if route == base or route.startswith(base + "/"):
            return True
        if wildcard and route.startswith(base):
            return True
    return False


def check_frontend_routes(root: Path) -> tuple[list[Drift], int]:
    routes = _registered_routes(root)
    scope_doc = _read(root, SCOPE_DOC)
    patterns = _documented_route_patterns(scope_doc)
    drift: list[Drift] = []
    for route in routes:
        if not _route_covered(route, patterns):
            drift.append(
                Drift(
                    "frontend-routes",
                    "missing",
                    route,
                    SCOPE_DOC,
                    f"registered route {route} is not documented in §3 首页与导航",
                )
            )
    for pattern in patterns:
        if not any(_route_covered(route, [pattern]) for route in routes):
            drift.append(
                Drift(
                    "frontend-routes",
                    "stale",
                    pattern,
                    SCOPE_DOC,
                    f"documented route {pattern} does not match any registered route",
                )
            )
    return drift, len(routes)


def check_frontend_pages(root: Path) -> tuple[list[Drift], int]:
    pages_dir = root / "frontend/src/pages"
    if not pages_dir.is_dir():
        raise FileNotFoundError("missing required directory: frontend/src/pages")
    pages = sorted(
        path.stem for path in pages_dir.glob("*.tsx") if not path.name.endswith(".test.tsx")
    )
    wired = "\n".join(_read(root, relative) for relative in PAGE_WIRED_FILES)
    drift = [
        Drift(
            "frontend-pages",
            "missing",
            page,
            "frontend/src/routes/app-routes.tsx",
            f"page frontend/src/pages/{page}.tsx is not referenced by routes or AppShell",
        )
        for page in pages
        if re.search(rf"\b{re.escape(page)}\b", wired) is None
    ]
    return drift, len(pages)


def _router_prefix(text: str) -> str:
    start = text.find("APIRouter(")
    if start < 0:
        return ""
    index = start + len("APIRouter(")
    depth = 1
    while index < len(text) and depth:
        if text[index] == "(":
            depth += 1
        elif text[index] == ")":
            depth -= 1
        index += 1
    arguments = text[start + len("APIRouter(") : index - 1]
    found = re.search(r'prefix\s*=\s*["\']([^"\']*)["\']', arguments)
    return found.group(1) if found else ""


def _backend_api_modules(root: Path) -> dict[str, list[str]]:
    api_dir = root / "backend/app/api"
    if not api_dir.is_dir():
        raise FileNotFoundError("missing required directory: backend/app/api")
    modules: dict[str, list[str]] = {}
    for path in sorted(api_dir.glob("*.py")):
        text = path.read_text(encoding="utf-8")
        if "@router." not in text:
            continue
        prefix = _router_prefix(text)
        paths = re.findall(
            r"@router\.(?:get|post|put|patch|delete)\(\s*[\"']([^\"']+)",
            text,
        )
        modules[path.stem] = ["/api" + prefix + route for route in paths]
    return modules


def _wired_api_modules(router_text: str) -> set[str]:
    imports = dict(re.findall(r"from app\.api\.(\w+) import router as (\w+)", router_text))
    included: set[str] = set()
    included.update(re.findall(r"include_router\(\s*(\w+)\s*\)", router_text))
    for loop_var, names in re.findall(
        r"for\s+(\w+)\s+in\s*\(([^)]*)\)\s*:[\s\S]{0,200}?include_router\(\s*\1\s*\)",
        router_text,
    ):
        included.update(re.findall(r"\b\w+_router\b", names))
    deferred_modules = set(re.findall(r'"app\.api\.(\w+)"', router_text))
    wired = {module for module, alias in imports.items() if alias in included}
    wired |= deferred_modules
    return wired


def check_api_wiring(root: Path) -> tuple[list[Drift], int]:
    modules = _backend_api_modules(root)
    router_text = _read(root, "backend/app/api/router.py")
    wired = _wired_api_modules(router_text)
    drift = [
        Drift(
            "api-wiring",
            "missing",
            module,
            "backend/app/api/router.py",
            f"api module {module} declares routes but is not included by router.py",
        )
        for module in sorted(modules)
        if module not in wired
    ]
    return drift, len(modules)


def _normalize_api_path(path: str) -> str:
    return re.sub(r"\{[^}]+\}", "{}", path)


def _documented_api_mentions(scope_doc: str) -> list[str]:
    return sorted(set(re.findall(r"`(?:[A-Z]+\s+)?(/api/[^`\s]*)`", scope_doc)))


def _api_mention_matches(mention: str, routes: list[str]) -> bool:
    wildcard = mention.endswith("*")
    target = _normalize_api_path(mention.rstrip("*"))
    if wildcard:
        return any(route == target or route.startswith(target + "/") or route.startswith(target) for route in routes)
    if target in routes:
        return True
    return any(route.startswith(target + "/") for route in routes)


def check_api_doc_mentions(root: Path) -> tuple[list[Drift], int]:
    modules = _backend_api_modules(root)
    routes = sorted({_normalize_api_path(path) for paths in modules.values() for path in paths})
    scope_doc = _read(root, SCOPE_DOC)
    mentions = _documented_api_mentions(scope_doc)
    drift = [
        Drift(
            "api-doc-mentions",
            "stale",
            mention,
            SCOPE_DOC,
            f"documented API path {mention} does not match any registered backend route",
        )
        for mention in mentions
        if not _api_mention_matches(mention, routes)
    ]
    return drift, len(mentions)


def check_ui_tokens(root: Path) -> tuple[list[Drift], int]:
    spec = _read(root, UI_SPEC_DOC)
    styles_dir = root / "frontend/src/styles"
    if not styles_dir.is_dir():
        raise FileNotFoundError("missing required directory: frontend/src/styles")
    css = "\n".join(path.read_text(encoding="utf-8") for path in sorted(styles_dir.glob("*.css")))
    defined = set(re.findall(r"(--[A-Za-z0-9-]+)\s*:", css))
    spec_tokens = sorted(set(re.findall(r"`(--[a-z0-9-]+)`", spec)))
    drift: list[Drift] = []
    checked = 0
    for token in spec_tokens:
        checked += 1
        if token not in defined:
            drift.append(
                Drift(
                    "ui-tokens",
                    "missing",
                    token,
                    UI_SPEC_DOC,
                    f"documented token {token} is not defined in frontend/src/styles/*.css",
                )
            )
    tokens_css = _read(root, "frontend/src/styles/tokens.css")
    tokens_defined = set(re.findall(r"(--[A-Za-z0-9-]+)\s*:", tokens_css))
    for tier in SPACING_TIERS:
        token = f"--spacing-{tier}"
        checked += 1
        if token not in tokens_defined:
            drift.append(
                Drift(
                    "ui-tokens",
                    "missing",
                    token,
                    UI_SPEC_DOC,
                    f"Gestalt spacing token {token} is not defined in frontend/src/styles/tokens.css",
                )
            )
        elif token not in spec:
            drift.append(
                Drift(
                    "ui-tokens",
                    "missing",
                    token,
                    UI_SPEC_DOC,
                    f"Gestalt spacing token {token} exists in tokens.css but is not documented",
                )
            )
    for name in UI_PRIMITIVES:
        checked += 1
        primitive = root / "frontend/src/components/ui" / f"{name.lower()}.tsx"
        if not primitive.is_file():
            drift.append(
                Drift(
                    "ui-tokens",
                    "missing",
                    name,
                    UI_SPEC_DOC,
                    f"documented UI primitive {name} has no frontend/src/components/ui/{name.lower()}.tsx",
                )
            )
    surface = _read(root, "frontend/src/components/ui/surface.ts")
    checked += 1
    if "SURFACE_FLAT" in spec and "export const SURFACE_FLAT" not in surface:
        drift.append(
            Drift(
                "ui-tokens",
                "missing",
                "SURFACE_FLAT",
                UI_SPEC_DOC,
                "documented surface owner SURFACE_FLAT is not exported by surface.ts",
            )
        )
    return drift, checked


def _load_baseline(root: Path, baseline_arg: str | None) -> list[dict[str, object]]:
    path = Path(baseline_arg) if baseline_arg else root / DEFAULT_BASELINE
    if not path.is_file():
        return []
    data = json.loads(path.read_text(encoding="utf-8"))
    exceptions = data.get("exceptions", [])
    if not isinstance(exceptions, list):
        raise ValueError("baseline exceptions must be a list")
    return exceptions


def run_checks(root: Path, baseline_arg: str | None) -> dict[str, object]:
    checks = [
        ("frontend-routes", check_frontend_routes),
        ("frontend-pages", check_frontend_pages),
        ("api-wiring", check_api_wiring),
        ("api-doc-mentions", check_api_doc_mentions),
        ("ui-tokens", check_ui_tokens),
    ]
    all_drift: list[Drift] = []
    checked: dict[str, int] = {}
    for name, fn in checks:
        drift, count = fn(root)
        all_drift.extend(drift)
        checked[name] = count
    exceptions = _load_baseline(root, baseline_arg)
    exception_keys = {
        (str(item.get("check")), str(item.get("id"))): str(item.get("reason", ""))
        for item in exceptions
    }
    drift_keys = {(item.check, item.item_id) for item in all_drift}
    baselined = [item for item in all_drift if (item.check, item.item_id) in exception_keys]
    active = [item for item in all_drift if (item.check, item.item_id) not in exception_keys]
    stale_baseline = [
        {"check": check, "id": item_id, "reason": reason}
        for (check, item_id), reason in sorted(exception_keys.items())
        if (check, item_id) not in drift_keys
    ]
    return {
        "version": 1,
        "root": str(root),
        "checked": checked,
        "drift": [item.as_dict() for item in active],
        "baselined": [item.as_dict() for item in baselined],
        "stale_baseline": stale_baseline,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--repo-root", default=".", help="repository root (default: cwd)")
    parser.add_argument("--baseline", default=None, help=f"override baseline path ({DEFAULT_BASELINE})")
    parser.add_argument("--json", action="store_true", help="print the machine-readable JSON report")
    parser.add_argument("-v", "--verbose", action="store_true")
    args = parser.parse_args()

    root = Path(args.repo_root).resolve()
    if not (root / ".git").exists():
        print(f"error: {root} is not a Git repository", file=sys.stderr)
        return 2
    try:
        report = run_checks(root, args.baseline)
    except (FileNotFoundError, ValueError, json.JSONDecodeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(f"checked doc drift in {root}")
        print(f"  frontend routes ......... {report['checked']['frontend-routes']} route(s)")
        print(f"  frontend pages .......... {report['checked']['frontend-pages']} page(s)")
        print(f"  api wiring .............. {report['checked']['api-wiring']} api module(s)")
        print(f"  api doc mentions ........ {report['checked']['api-doc-mentions']} mention(s)")
        print(f"  ui tokens/primitives .... {report['checked']['ui-tokens']} fact(s)")
        print(f"  active drift ............ {len(report['drift'])}")
        print(f"  baselined drift ......... {len(report['baselined'])}")
        print(f"  stale baseline .......... {len(report['stale_baseline'])}")
        for item in report["drift"]:
            print(f"- [{item['check']}] {item['owner']}: {item['detail']}")
        for item in report["stale_baseline"]:
            print(
                f"- [baseline] {DEFAULT_BASELINE}: exception {item['check']}:{item['id']} "
                "no longer matches any current drift; remove it (baseline only shrinks)"
            )
        if args.verbose:
            for item in report["baselined"]:
                print(f"~ [baselined] {item['check']}:{item['id']} — {item['detail']}")

    if report["drift"] or report["stale_baseline"]:
        if not args.json:
            print("\nFAIL: fix the drift or explain it in the baseline; the baseline can only shrink.")
        return 1
    if not args.json:
        print("\nPASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
