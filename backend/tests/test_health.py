from fastapi.testclient import TestClient

from app.main import app
from app.version import get_version


client = TestClient(app)


def test_health() -> None:
    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {
        "status": "ok",
        "service": "zhifan-backend",
        "version": get_version()["display_version"],
    }
