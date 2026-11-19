"""The product contract of the "a model is required" decision.

Two behaviors are pinned here, at the API surface only (no private helpers), so
the same file can be run against the previous revision to show it was red:

1. Without a usable model, generating questions is an explicit failure with one
   actionable sentence -- and the database keeps the question count it had.
2. Every path that needs a model answers with the *same* body: same code, same
   reason vocabulary, same message, same settings entry. Three surfaces, one
   owner (``app/services/model_access.py``).

History: before the decision, (1) returned 200 with locally generated questions
("请用自己的话说明…" answered by picking the concept word) and (2) was four
different answers (``AI_DISABLED`` / ``API_KEY_MISSING`` /
``PROVIDER_NOT_CONFIGURED`` / ``LLM_NOT_CONFIGURED``).
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.storage import database
from tests.test_document_reading import fixed_input, upload_and_units

SETTINGS_ENTRY = "/settings?tab=settings-learning"


@pytest.fixture(autouse=True)
def isolated(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = tmp_path / "data"
    monkeypatch.setattr(database, "get_default_data_dir", lambda: root)
    monkeypatch.setattr(database, "get_default_database_path", lambda: root / "index" / "zhifan.sqlite3")
    # No provider is configured in this database, and no key is exported: the
    # real resolver must answer "no model" without any test double.
    for name in ("DEEPSEEK_API_KEY", "ZHIFAN_LLM_API_KEY", "ZHIFAN_LLM_ENABLED"):
        monkeypatch.delenv(name, raising=False)


def _question_count() -> int:
    with database.get_connection(database.get_default_database_path()) as conn:
        return conn.execute("SELECT COUNT(*) FROM questions").fetchone()[0]


def test_generate_questions_without_model_fails_with_guidance_and_writes_nothing(
    tmp_path: Path,
) -> None:
    client = TestClient(app)
    document_id, units = upload_and_units(client, fixed_input(tmp_path, "md"))
    unit_id = units[0].id
    before = _question_count()

    response = client.post(f"/api/learning-units/{unit_id}/generate-questions")

    assert response.status_code == 503, response.text
    detail = response.json()["detail"]
    assert detail["code"] == "MODEL_NOT_CONFIGURED"
    assert detail["reason"] == "no_profile"
    assert detail["settingsPath"] == SETTINGS_ENTRY
    assert "设置" in detail["message"]
    # The learner is not handed a locally invented batch, and the failure leaves
    # no half batch behind.
    assert _question_count() == before
    listed = client.get(f"/api/learning-units/{unit_id}/questions")
    assert listed.status_code == 200
    assert listed.json()["questions"] == []


def test_three_model_call_sites_answer_with_the_same_body(tmp_path: Path) -> None:
    client = TestClient(app)
    document_id, units = upload_and_units(client, fixed_input(tmp_path, "md"))
    unit_id = units[0].id

    questions = client.post(f"/api/learning-units/{unit_id}/generate-questions")
    ai_tasks = client.post(
        f"/api/documents/{document_id}/learning-units/{unit_id}/ai-tasks"
    )
    ask = client.post(
        f"/api/documents/{document_id}/ask",
        json={"question": "这段资料讲了什么？"},
    )

    bodies = [questions.json()["detail"], ai_tasks.json()["detail"], ask.json()["detail"]]
    assert [response.status_code for response in (questions, ai_tasks, ask)] == [503, 503, 503]
    for body in bodies:
        assert body == bodies[0], body
    assert bodies[0]["code"] == "MODEL_NOT_CONFIGURED"
    assert bodies[0]["reason"] == "no_profile"
    assert bodies[0]["settingsPath"] == SETTINGS_ENTRY
    assert _question_count() == 0
