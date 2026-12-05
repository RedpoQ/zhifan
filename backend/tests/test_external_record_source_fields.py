"""Provenance of a learner-reported external record: platform and original link.

Four facts are under test (#118), and none of them is a second copy of the
migration test:

* ``m0118_external_record_source_fields`` **adds two nullable columns** to a
  populated table and leaves every existing row readable with ``NULL`` in both;
* the column ``CHECK`` refuses what the Service refuses (blank, over-long,
  non-http) so a writer that bypasses the Service still cannot store it;
* both write routes (``/api/external-learning-records`` and
  ``/api/external-learning-reports``) store and project the same two fields, and
  a client that never sends them keeps its old behaviour — including the replay
  an old client expects under the same dedupe key;
* a **stated** platform or link is content: the same key with a different one is
  ``IDEMPOTENCY_CONFLICT``, not a silent replay of the other record. The
  pre-change fingerprint paths stay replayable because stated-only keys enter
  the payload; ``tests/test_activities_api.py`` still pins one real pre-change
  fingerprint for that.
"""
from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.goals import router as goals_router
from app.main import app
from app.storage import database, migrations

VERSION = "0118_external_record_source_fields"
RECORDS = "/api/external-learning-records"
REPORT_RECORDS = "/api/external-learning-reports"
LEGACY_FINGERPRINT = "0" * 64

LEGACY_INSERT = """
INSERT INTO external_learning_records (
  id, activity_id, raw_text, parsed_json, occurred_on, timezone,
  reported_at, dedupe_key, request_fingerprint, created_at
) VALUES (?, NULL, ?, '{}', NULL, NULL, ?, ?, ?, ?)
"""

RECORD_COLUMNS = """
INSERT INTO external_learning_records (
  id, activity_id, raw_text, parsed_json, occurred_on, timezone,
  reported_at, dedupe_key, request_fingerprint, created_at, platform, source_url
) VALUES (?, NULL, '原文', '{}', NULL, NULL, '2026-12-01T00:00:00+00:00', ?,
          ?, '2026-12-01T00:00:00+00:00', ?, ?)
"""


@pytest.fixture()
def db_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    data_dir = tmp_path / "data"
    monkeypatch.setattr(database, "get_default_data_dir", lambda: data_dir)
    monkeypatch.setattr(database, "get_default_database_path", lambda: data_dir / "index" / "zhifan.sqlite3")
    return data_dir / "index" / "zhifan.sqlite3"


@pytest.fixture()
def api(db_path: Path) -> TestClient:
    database.init_database(db_path)
    with closing(TestClient(app)) as client:
        yield client


@pytest.fixture()
def goals_api(db_path: Path) -> TestClient:
    database.init_database(db_path)
    goal_app = FastAPI()
    goal_app.include_router(goals_router, prefix="/api")
    with closing(TestClient(goal_app)) as client:
        yield client


def _columns(db_path: Path, table: str = "external_learning_records") -> dict[str, sqlite3.Row]:
    with closing(database.get_connection(db_path)) as conn:
        return {row["name"]: row for row in conn.execute(f"PRAGMA table_info({table})")}


def _columns_without_new_step(monkeypatch: pytest.MonkeyPatch):
    """Make the build look like one from before 0118 existed.

    Returns the real registry so the caller restores it with ``setattr`` rather
    than ``monkeypatch.undo()``: undoing would also drop the fixture's database
    path patch.
    """
    real_registered = migrations.registered
    monkeypatch.setattr(
        migrations,
        "registered",
        lambda: tuple(item for item in real_registered() if item.version != VERSION),
    )
    return real_registered


def _insert_legacy_row(db_path: Path, record_id: str = "external-legacy") -> None:
    with closing(database.get_connection(db_path)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute(
            LEGACY_INSERT,
            (record_id, "\n旧版原文  ", "2026-11-05T10:00:00+00:00", "legacy-key", LEGACY_FINGERPRINT,
             "2026-11-05T10:00:00+00:00"),
        )
        conn.commit()


def _created(api: TestClient, key: str, **fields) -> dict:
    response = api.post(RECORDS, json={"rawText": "原文", "dedupeKey": key, **fields})
    assert response.status_code == 200, response.text
    return response.json()


# ---------------------------------------------------------------------------
# The schema itself
# ---------------------------------------------------------------------------


def test_both_columns_are_nullable_with_no_default(db_path: Path) -> None:
    database.init_database(db_path)

    columns = _columns(db_path)

    assert {"platform", "source_url"} <= set(columns)
    for name in ("platform", "source_url"):
        assert columns[name]["notnull"] == 0, f"{name} must stay optional"
        assert columns[name]["dflt_value"] is None, f"{name} must not invent a value"


@pytest.mark.parametrize(
    ("platform", "source_url"),
    [
        ("", None),
        ("   ", None),
        ("p" * 81, None),
        ("B站", "ftp://example.com/a"),
        ("B站", "example.com/a"),
        ("B站", "https://example.com/" + "a" * 2049),
    ],
)
def test_the_column_check_refuses_what_the_service_refuses(
    db_path: Path, platform: str | None, source_url: str | None
) -> None:
    database.init_database(db_path)

    with closing(database.get_connection(db_path)) as conn:
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(RECORD_COLUMNS, ("external-bad", "key-bad", LEGACY_FINGERPRINT, platform, source_url))


def test_the_column_check_accepts_null_and_stated_values(db_path: Path) -> None:
    database.init_database(db_path)

    with closing(database.get_connection(db_path)) as conn:
        conn.execute(RECORD_COLUMNS, ("external-null", "key-null", LEGACY_FINGERPRINT, None, None))
        conn.execute(RECORD_COLUMNS, ("external-ok", "key-ok", LEGACY_FINGERPRINT, "p" * 80, "HTTPS://example.com/a"))
        rows = {
            row["id"]: (row["platform"], row["source_url"])
            for row in conn.execute(
                "SELECT id, platform, source_url FROM external_learning_records ORDER BY id"
            )
        }

    assert rows == {"external-null": (None, None), "external-ok": ("p" * 80, "HTTPS://example.com/a")}


# ---------------------------------------------------------------------------
# Upgrade: an existing database keeps its rows
# ---------------------------------------------------------------------------


def test_upgrade_adds_the_columns_and_keeps_pre_change_records(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real_registered = _columns_without_new_step(monkeypatch)
    database.init_database(db_path)
    assert "platform" not in _columns(db_path), "the fixture must look like a pre-0118 install"
    _insert_legacy_row(db_path)

    monkeypatch.setattr(migrations, "registered", real_registered)
    database.init_database(db_path)

    assert {"platform", "source_url"} <= set(_columns(db_path))
    with closing(database.get_connection(db_path)) as conn:
        row = conn.execute(
            "SELECT raw_text, platform, source_url FROM external_learning_records WHERE id = 'external-legacy'"
        ).fetchone()
        ledger = [item["version"] for item in conn.execute("SELECT version FROM schema_migrations")]
    assert row["raw_text"] == "\n旧版原文  ", "the raw text survives the upgrade byte for byte"
    assert row["platform"] is None and row["source_url"] is None
    assert VERSION in ledger


def test_a_record_without_provenance_reads_as_null_through_the_api(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real_registered = _columns_without_new_step(monkeypatch)
    database.init_database(db_path)
    _insert_legacy_row(db_path)
    monkeypatch.setattr(migrations, "registered", real_registered)
    database.init_database(db_path)

    with closing(TestClient(app)) as client:
        fetched = client.get(f"{RECORDS}/external-legacy")

    assert fetched.status_code == 200, fetched.text
    assert fetched.json()["platform"] is None
    assert fetched.json()["sourceUrl"] is None
    assert fetched.json()["rawText"] == "\n旧版原文  "


# ---------------------------------------------------------------------------
# Write and read
# ---------------------------------------------------------------------------


def test_create_then_read_carries_both_fields(api: TestClient, db_path: Path) -> None:
    write = _created(api, "provenance", platform="B站", sourceUrl="https://www.bilibili.com/video/BV1")

    record = write["record"]
    assert record["platform"] == "B站"
    assert record["sourceUrl"] == "https://www.bilibili.com/video/BV1"
    assert api.get(f"{RECORDS}/{record['id']}").json() == record
    with closing(database.get_connection(db_path)) as conn:
        stored = conn.execute(
            "SELECT platform, source_url FROM external_learning_records WHERE id = ?", (record["id"],)
        ).fetchone()
    assert tuple(stored) == ("B站", "https://www.bilibili.com/video/BV1")


def test_omitted_or_blank_fields_are_stored_as_null(api: TestClient) -> None:
    omitted = _created(api, "omitted")
    blank = _created(api, "blank", platform="   ", sourceUrl="")

    assert omitted["record"]["platform"] is None
    assert omitted["record"]["sourceUrl"] is None
    assert blank["record"]["platform"] is None
    assert blank["record"]["sourceUrl"] is None


def test_a_client_that_never_sends_the_fields_still_replays(api: TestClient) -> None:
    first = _created(api, "old-client")
    replay = _created(api, "old-client")

    assert first["status"] == "applied"
    assert replay["status"] == "already_applied"
    assert replay["record"] == first["record"]


@pytest.mark.parametrize(
    ("fields", "message"),
    [
        ({"platform": "p" * 81}, "平台不能超过 80 个字符。"),
        ({"sourceUrl": "https://example.com/" + "a" * 2049}, "原始链接不能超过 2048 个字符。"),
        ({"sourceUrl": "www.example.com/a"}, "原始链接必须以 http:// 或 https:// 开头。"),
    ],
)
def test_over_long_or_non_http_values_are_refused_with_the_record_code(
    api: TestClient, fields: dict[str, str], message: str
) -> None:
    response = api.post(RECORDS, json={"rawText": "原文", "dedupeKey": "bounded", **fields})

    assert response.status_code == 422, response.text
    assert response.json()["detail"] == {"code": "INVALID_EXTERNAL_RECORD", "message": message}


def test_the_report_route_stores_the_same_provenance(goals_api: TestClient, db_path: Path) -> None:
    response = goals_api.post(
        REPORT_RECORDS,
        json={
            "rawText": "昨天两套听力各约 65%",
            "dedupeKey": "report-provenance",
            "platform": "Cambridge 19",
            "sourceUrl": "http://example.com/test-2",
        },
    )

    assert response.status_code == 200, response.text
    record = response.json()["record"]
    assert record["platform"] == "Cambridge 19"
    assert record["sourceUrl"] == "http://example.com/test-2"
    assert response.json()["parse"]["topics"] == ["听力"]
    with closing(database.get_connection(db_path)) as conn:
        stored = conn.execute(
            "SELECT platform, source_url FROM external_learning_records WHERE id = ?", (record["id"],)
        ).fetchone()
    assert tuple(stored) == ("Cambridge 19", "http://example.com/test-2")


# ---------------------------------------------------------------------------
# Idempotency: a stated value is content
# ---------------------------------------------------------------------------


def test_the_same_key_with_the_same_provenance_replays(api: TestClient) -> None:
    first = _created(api, "same-provenance", platform="B站", sourceUrl="https://example.com/a")
    replay = _created(api, "same-provenance", platform="  B站  ", sourceUrl="https://example.com/a")

    assert replay["status"] == "already_applied", "surrounding whitespace is normalised, not content"
    assert replay["record"] == first["record"]


@pytest.mark.parametrize(
    ("fields", "message"),
    [
        ({"platform": "Coursera"}, "同一去重键不能提交不同的外部学习记录。"),
        ({"sourceUrl": "https://example.com/b"}, "同一去重键不能提交不同的外部学习记录。"),
        ({"platform": None, "sourceUrl": None}, "同一去重键不能提交不同的外部学习记录。"),
    ],
)
def test_a_different_platform_or_link_under_the_same_key_conflicts(
    api: TestClient, fields: dict[str, str | None], message: str
) -> None:
    _created(api, "provenance-conflict", platform="B站", sourceUrl="https://example.com/a")

    response = api.post(
        RECORDS,
        json={"rawText": "原文", "dedupeKey": "provenance-conflict", **fields},
    )

    assert response.status_code == 409, response.text
    assert response.json()["detail"] == {"code": "IDEMPOTENCY_CONFLICT", "message": message}
