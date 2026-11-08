"""Exercise decoded URL paths through the ASGI routes with a real static root."""

import asyncio

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import main


@pytest.fixture
def static_site(tmp_path, monkeypatch):
    root = tmp_path / "dist"
    root.mkdir()
    (root / "index.html").write_text("bundled SPA", encoding="utf-8", newline="\n")
    (root / "favicon.svg").write_text("bundled icon", encoding="utf-8", newline="\n")
    assets = root / "assets"
    assets.mkdir()
    (assets / "app.js").write_text("bundled script", encoding="utf-8", newline="\n")
    (tmp_path / "outside.txt").write_text("PRIVATE_SENTINEL", encoding="utf-8", newline="\n")

    def create_client():
        application = FastAPI()

        @application.get("/api/check")
        def check():
            return {"ok": True}

        monkeypatch.setattr(main, "app", application)
        monkeypatch.setattr(main, "FRONTEND_DIST", root)
        main._setup_static_serving()
        return TestClient(application)

    return root, create_client


@pytest.mark.parametrize("path", [
    "/%2e%2e/outside.txt", "/..%2foutside.txt", "/%2e%2e%5coutside.txt",
    "/%2ftmp/outside.txt", "/C:%5coutside.txt", "/bad%00name",
    "/assets/%2e%2e/%2e%2e/outside.txt",
])
def test_invalid_urls_never_serve_root_external_content(path, static_site):
    _, create_client = static_site
    response = create_client().get(path)
    assert response.status_code == 404
    assert "PRIVATE_SENTINEL" not in response.text


def test_double_encoded_path_is_not_decoded_again(static_site):
    _, create_client = static_site
    application = create_client().app

    async def once_decoded_app(scope, receive, send):
        # TestClient double-decodes this URL. ASGI servers supply a path decoded
        # once, where the remaining percent escapes are literal filename text.
        assert scope["path"] == "/%2e%2e%2foutside.txt"
        assert scope["raw_path"] == b"/%252e%252e%252foutside.txt"
        await application(scope, receive, send)

    async def run():
        transport = httpx.ASGITransport(app=once_decoded_app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            return await client.get("/%252e%252e%252foutside.txt")

    response = asyncio.run(run())
    assert response.status_code == 200
    assert response.text == "bundled SPA"
    assert "PRIVATE_SENTINEL" not in response.text


def test_normal_resources_spa_and_api_routes(static_site):
    _, create_client = static_site
    client = create_client()
    for path, body in (("/", "bundled SPA"), ("/read/doc/unit", "bundled SPA"),
                       ("/favicon.svg", "bundled icon"), ("/assets/app.js", "bundled script")):
        response = client.get(path)
        assert response.status_code == 200
        assert response.text == body
    assert client.get("/api/check").json() == {"ok": True}
    assert client.get("/api/missing").status_code == 404
    assert client.get("/api").status_code == 404


@pytest.mark.parametrize("name,url", [("escape.txt", "/escape.txt"), ("index.html", "/read/doc/unit")])
def test_symlink_cannot_escape_even_for_spa_index(name, url, static_site):
    root, create_client = static_site
    (root / name).unlink(missing_ok=True)
    try:
        (root / name).symlink_to(root.parent / "outside.txt")
    except (OSError, NotImplementedError):
        pytest.skip("Platform cannot create test symlinks")
    response = create_client().get(url)
    assert response.status_code == 404
    assert "PRIVATE_SENTINEL" not in response.text


def test_external_assets_directory_cannot_be_mounted(static_site):
    root, create_client = static_site
    (root / "assets" / "app.js").unlink()
    (root / "assets").rmdir()
    try:
        (root / "assets").symlink_to(root.parent, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("Platform cannot create test symlinks")
    response = create_client().get("/assets/outside.txt")
    assert response.status_code == 404
    assert "PRIVATE_SENTINEL" not in response.text
