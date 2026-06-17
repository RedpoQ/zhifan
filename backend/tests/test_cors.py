"""Verify CORS middleware allows the configured dev-server origins."""

from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)

ALLOWED_ORIGINS = [
    "http://127.0.0.1:5173",
    "http://localhost:5173",
    "http://127.0.0.1:5174",
    "http://localhost:5174",
    "http://127.0.0.1:4173",
    "http://localhost:4173",
]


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
        "/api/documents",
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
