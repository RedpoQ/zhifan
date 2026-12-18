"""Behavior tests for scripts/check_doc_drift.py.

The checker compares enumerable source facts (routes, pages, API modules,
documented API paths, UI tokens/primitives) with their single owner document.
These tests use a synthetic repository to prove:

* a clean fixture passes and reports machine-readable counts;
* the seed drift that motivated the gate (a documented ``/coach/now`` route
  removed from ``CURRENT_PRODUCT_SCOPE.md``) turns it red and names the doc;
* a new source route without documentation, a stale documented route, an
  unwired API module, an unknown documented API path and a missing UI token or
  primitive all fail with the right owner;
* bare aliases listed as deleted are not treated as required routes;
* the baseline suppresses accepted drift but fails when an exception no longer
  matches anything (the baseline can only shrink).
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
CHECKER = REPO_ROOT / "scripts" / "check_doc_drift.py"

ROUTE_ROW = (
    "| 首页与导航 | 根路由 `/` 展示今天。一级入口为「今天」「资料」。"
    "旧路由按 [DECISIONS](DECISIONS.md) 处置：`/overview`、`/review` 这 6 条裸别名已删除。"
    "仍保留并渲染自己页面的：`/`、`/materials`、`/coach/now`、`/settings`。"
    "接口见 `POST /api/documents/{document_id}/ask`。 |\n"
)


def _write(root: Path, relative: str, content: str) -> None:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def _repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    (root / ".git").mkdir(parents=True)
    _write(
        root,
        "frontend/src/routes/app-routes.tsx",
        "export function createAppRoutes() {\n"
        "  return [{\n"
        "    path: '/', element: <AppShell />, children: [\n"
        "      { index: true, element: <TodayPage /> },\n"
        "      { path: 'materials', element: <MaterialsPage /> },\n"
        "      { path: 'coach/now', element: <CoachNowPage /> },\n"
        "      { path: 'settings', element: <SettingsPage /> },\n"
        "      { path: '*', element: <Navigate to='/' replace /> },\n"
        "    ],\n"
        "  }]\n"
        "}\n",
    )
    for page in ("TodayPage", "MaterialsPage", "CoachNowPage", "SettingsPage"):
        _write(root, f"frontend/src/pages/{page}.tsx", f"export function {page}() {{ return null }}\n")
    _write(
        root,
        "frontend/src/routes/lazy-pages.tsx",
        "export { TodayPage } from '@/pages/TodayPage'\n"
        "export { MaterialsPage } from '@/pages/MaterialsPage'\n",
    )
    _write(root, "frontend/src/components/layout/AppShell.tsx", "export function AppShell() { return null }\n")
    _write(
        root,
        "backend/app/api/router.py",
        "from app.api.documents import router as documents_router\n"
        "api_router = APIRouter(prefix='/api')\n"
        "for core_router in (documents_router,):\n"
        "    api_router.include_router(core_router)\n",
    )
    _write(
        root,
        "backend/app/api/documents.py",
        "router = APIRouter(tags=['documents'])\n"
        "@router.get('/documents/{document_id}/ask')\n"
        "def ask():\n"
        "    return {}\n",
    )
    tiers = "\n".join(f"  --spacing-{t}: 4px;" for t in ("tight", "inline", "stack", "region", "group", "section"))
    _write(root, "frontend/src/styles/tokens.css", f":root {{\n  --app-bg: #fff;\n{tiers}\n}}\n")
    for name in ("Spinner", "Kbd", "Collapse", "Select", "Checkbox", "Dialog"):
        _write(root, f"frontend/src/components/ui/{name.lower()}.tsx", f"export function {name}() {{ return null }}\n")
    _write(root, "frontend/src/components/ui/surface.ts", "export const SURFACE_FLAT = 'flat'\n")
    _write(root, "docs/CURRENT_PRODUCT_SCOPE.md", f"# Scope\n\n{ROUTE_ROW}\n")
    _write(
        root,
        "docs/UI_DESIGN_SPEC.md",
        "# Spec\n\n"
        "画布 `--app-bg`；间距 `--spacing-tight`、`--spacing-inline`、`--spacing-stack`、"
        "`--spacing-region`、`--spacing-group`、`--spacing-section`。\n"
        "基础件 `Spinner`、`Kbd`、`Collapse`、`Select`、`Checkbox`、`Dialog` 与 `SURFACE_FLAT`。\n",
    )
    _write(root, "scripts/doc_drift_baseline.json", '{"version": 1, "exceptions": []}\n')
    return root


def _run(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(CHECKER), "--repo-root", str(root), *args],
        capture_output=True,
        text=True,
        check=False,
    )


def test_clean_fixture_passes_with_machine_readable_report(tmp_path: Path) -> None:
    root = _repo(tmp_path)
    result = _run(root, "--json")
    assert result.returncode == 0, result.stdout + result.stderr
    report = json.loads(result.stdout)
    assert report["drift"] == []
    assert report["stale_baseline"] == []
    assert report["checked"]["frontend-routes"] == 4
    assert report["checked"]["api-wiring"] == 1


def test_seed_drift_removed_coach_now_route_fails_and_names_doc(tmp_path: Path) -> None:
    root = _repo(tmp_path)
    doc = root / "docs/CURRENT_PRODUCT_SCOPE.md"
    doc.write_text(doc.read_text(encoding="utf-8").replace("、`/coach/now`", ""), encoding="utf-8")
    result = _run(root)
    assert result.returncode == 1
    assert "/coach/now" in result.stdout
    assert "docs/CURRENT_PRODUCT_SCOPE.md" in result.stdout
    report = json.loads(_run(root, "--json").stdout)
    assert {
        "check": "frontend-routes",
        "kind": "missing",
        "id": "/coach/now",
    }.items() <= report["drift"][0].items()


def test_new_source_route_without_doc_entry_fails(tmp_path: Path) -> None:
    root = _repo(tmp_path)
    routes = root / "frontend/src/routes/app-routes.tsx"
    routes.write_text(
        routes.read_text(encoding="utf-8").replace(
            "{ path: 'settings', element: <SettingsPage /> },",
            "{ path: 'brand-new', element: <div /> },\n      { path: 'settings', element: <SettingsPage /> },",
        ),
        encoding="utf-8",
    )
    result = _run(root)
    assert result.returncode == 1
    assert "/brand-new" in result.stdout


def test_double_quoted_source_route_without_doc_entry_fails(tmp_path: Path) -> None:
    root = _repo(tmp_path)
    routes = root / "frontend/src/routes/app-routes.tsx"
    routes.write_text(
        routes.read_text(encoding="utf-8").replace(
            "{ path: 'settings', element: <SettingsPage /> },",
            '{ path: "quoted-new", element: <div /> },\n      { path: \'settings\', element: <SettingsPage /> },',
        ),
        encoding="utf-8",
    )
    result = _run(root)
    assert result.returncode == 1
    assert "/quoted-new" in result.stdout


def test_orphan_page_whose_name_is_a_suffix_of_another_page_fails(tmp_path: Path) -> None:
    root = _repo(tmp_path)
    _write(root, "frontend/src/pages/SectionReadingPage.tsx", "export function SectionReadingPage() { return null }\n")
    _write(root, "frontend/src/pages/ReadingPage.tsx", "export function ReadingPage() { return null }\n")
    lazy = root / "frontend/src/routes/lazy-pages.tsx"
    lazy.write_text(
        lazy.read_text(encoding="utf-8")
        + "export { SectionReadingPage } from '@/pages/SectionReadingPage'\n",
        encoding="utf-8",
    )
    result = _run(root)
    assert result.returncode == 1
    assert "ReadingPage" in result.stdout
    report = json.loads(_run(root, "--json").stdout)
    assert any(
        item["check"] == "frontend-pages" and item["id"] == "ReadingPage"
        for item in report["drift"]
    )


def test_stale_documented_route_fails(tmp_path: Path) -> None:
    root = _repo(tmp_path)
    doc = root / "docs/CURRENT_PRODUCT_SCOPE.md"
    doc.write_text(
        doc.read_text(encoding="utf-8").replace("`/settings`", "`/settings`、`/ghost-route`"),
        encoding="utf-8",
    )
    result = _run(root)
    assert result.returncode == 1
    assert "ghost-route" in result.stdout


def test_unwired_api_module_fails(tmp_path: Path) -> None:
    root = _repo(tmp_path)
    _write(
        root,
        "backend/app/api/orphan.py",
        "router = APIRouter(tags=['orphan'])\n@router.get('/orphan')\ndef orphan():\n    return {}\n",
    )
    result = _run(root)
    assert result.returncode == 1
    assert "orphan" in result.stdout
    assert "backend/app/api/router.py" in result.stdout


def test_documented_api_path_without_route_fails(tmp_path: Path) -> None:
    root = _repo(tmp_path)
    doc = root / "docs/CURRENT_PRODUCT_SCOPE.md"
    doc.write_text(
        doc.read_text(encoding="utf-8").replace(
            "`POST /api/documents/{document_id}/ask`",
            "`POST /api/documents/{document_id}/ask`、`GET /api/ghost/endpoint`",
        ),
        encoding="utf-8",
    )
    result = _run(root)
    assert result.returncode == 1
    assert "/api/ghost/endpoint" in result.stdout


def test_method_prefixed_api_mention_is_checked(tmp_path: Path) -> None:
    root = _repo(tmp_path)
    _write(root, "backend/app/api/documents.py", "router = APIRouter(tags=['documents'])\n")
    result = _run(root)
    assert result.returncode == 1
    assert "/api/documents/{document_id}/ask" in result.stdout


def test_api_import_without_inclusion_fails(tmp_path: Path) -> None:
    root = _repo(tmp_path)
    router = root / "backend/app/api/router.py"
    router.write_text(
        router.read_text(encoding="utf-8").replace(
            "for core_router in (documents_router,):",
            "for core_router in ():",
        ),
        encoding="utf-8",
    )
    result = _run(root)
    assert result.returncode == 1
    assert "documents" in result.stdout


def test_apirouter_prefix_after_nested_parentheses_is_read(tmp_path: Path) -> None:
    root = _repo(tmp_path)
    documents = root / "backend/app/api/documents.py"
    documents.write_text(
        "router = APIRouter(dependencies=[Depends(auth)], prefix='/docs')\n"
        "@router.get('/ask')\n"
        "def ask():\n"
        "    return {}\n",
        encoding="utf-8",
    )
    doc = root / "docs/CURRENT_PRODUCT_SCOPE.md"
    doc.write_text(
        doc.read_text(encoding="utf-8").replace(
            "POST /api/documents/{document_id}/ask",
            "POST /api/docs/ask",
        ),
        encoding="utf-8",
    )
    result = _run(root)
    assert result.returncode == 0, result.stdout + result.stderr


def test_missing_ui_token_or_primitive_fails(tmp_path: Path) -> None:
    root = _repo(tmp_path)
    (root / "frontend/src/components/ui/spinner.tsx").unlink()
    result = _run(root)
    assert result.returncode == 1
    assert "Spinner" in result.stdout
    assert "docs/UI_DESIGN_SPEC.md" in result.stdout


def test_missing_spacing_tier_in_tokens_css_fails(tmp_path: Path) -> None:
    root = _repo(tmp_path)
    tokens = root / "frontend/src/styles/tokens.css"
    tokens.write_text(tokens.read_text(encoding="utf-8").replace("  --spacing-stack: 4px;\n", ""), encoding="utf-8")
    result = _run(root)
    assert result.returncode == 1
    assert "--spacing-stack" in result.stdout


def test_baseline_suppresses_accepted_drift_and_fails_when_stale(tmp_path: Path) -> None:
    root = _repo(tmp_path)
    doc = root / "docs/CURRENT_PRODUCT_SCOPE.md"
    doc.write_text(doc.read_text(encoding="utf-8").replace("、`/coach/now`", ""), encoding="utf-8")
    baseline = root / "scripts/doc_drift_baseline.json"
    baseline.write_text(
        json.dumps(
            {
                "version": 1,
                "exceptions": [
                    {"check": "frontend-routes", "id": "/coach/now", "reason": "tracked in issue"}
                ],
            }
        ),
        encoding="utf-8",
    )
    result = _run(root, "--json")
    assert result.returncode == 0, result.stdout + result.stderr
    report = json.loads(result.stdout)
    assert report["drift"] == []
    assert len(report["baselined"]) == 1

    baseline.write_text(
        json.dumps(
            {
                "version": 1,
                "exceptions": [
                    {"check": "frontend-routes", "id": "/coach/now", "reason": "tracked in issue"},
                    {"check": "frontend-routes", "id": "/gone", "reason": "fixed"},
                ],
            }
        ),
        encoding="utf-8",
    )
    stale = _run(root)
    assert stale.returncode == 1
    assert "/gone" in stale.stdout
