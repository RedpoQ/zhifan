"""Verify CORS middleware allows the configured dev-server origins."""

import re
from pathlib import Path

from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)

REPO_ROOT = Path(__file__).resolve().parents[2]

BROWSER_DRIVER_PORT_LISTS = {
    "frontend/scripts/check-free-journey-browser.mjs": "WEB_PORT_CANDIDATES",
    "frontend/scripts/sweep-controls.mjs": "webPorts",
}

ALLOWED_ORIGINS = [
    "http://127.0.0.1:5173",
    "http://localhost:5173",
    "http://127.0.0.1:5174",
    "http://localhost:5174",
    "http://127.0.0.1:4173",
    "http://localhost:4173",
]


def cors_allow_origins() -> list[str]:
    """Read the allow list from the middleware, not from a second hand-written copy."""
    for middleware in app.user_middleware:
        origins = getattr(middleware, "kwargs", {}).get("allow_origins")
        if origins is not None:
            return list(origins)
    raise AssertionError("app 没有配置 CORSMiddleware 的 allow_origins")


def driver_web_ports(relative_path: str, constant: str) -> list[int]:
    source = (REPO_ROOT / relative_path).read_text(encoding="utf-8")
    match = re.search(rf"{constant}\s*=\s*\[([^\]]*)\]", source)
    assert match, f"{relative_path} 里找不到 {constant} 端口清单"
    return [int(value) for value in re.findall(r"\d+", match.group(1))]


def test_browser_drivers_serve_vite_on_a_cors_allowed_origin() -> None:
    """A driver's fallback UI port must be an origin the backend actually allows."""
    origins = cors_allow_origins()
    assert origins, "allow_origins 不能为空"
    for relative_path, constant in BROWSER_DRIVER_PORT_LISTS.items():
        ports = driver_web_ports(relative_path, constant)
        assert ports, f"{relative_path} 的端口清单不能为空"
        for port in ports:
            origin = f"http://127.0.0.1:{port}"
            assert origin in origins, (
                f"{relative_path} 会用 {origin} 起 Vite，但它不在后端 CORS 允许来源里"
                f"（{', '.join(origins)}）；那样驱动会以界面步骤超时告终"
            )


def test_preflight_returns_allow_origin_header() -> None:
    """OPTIONS preflight for each allowed origin must echo back that origin."""
    for origin in ALLOWED_ORIGINS:
        response = client.options(
            "/api/documents",
            headers={
                "Origin": origin,
                "Access-Control-Request-Method": "GET",
            },
        )
        assert response.status_code == 200, f"preflight failed for {origin}"
        assert response.headers.get("access-control-allow-origin") == origin


def test_actual_request_returns_cors_headers() -> None:
    """A normal GET with an allowed Origin must include CORS response headers."""
    origin = "http://localhost:5174"
    response = client.get(
        "/health",
        headers={"Origin": origin},
    )
    assert response.headers.get("access-control-allow-origin") == origin
    assert "access-control-allow-credentials" in {
        k.lower() for k in response.headers
    }


def test_disallowed_origin_is_rejected() -> None:
    """An origin NOT in the allow list must NOT receive CORS headers."""
    response = client.options(
        "/api/documents",
        headers={
            "Origin": "http://evil.example.com",
            "Access-Control-Request-Method": "GET",
        },
    )
    assert response.headers.get("access-control-allow-origin") is None
