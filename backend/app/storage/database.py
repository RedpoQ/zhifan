from __future__ import annotations

import sqlite3
from pathlib import Path


def get_default_data_dir() -> Path:
    return Path(__file__).resolve().parents[3] / "data"


def get_default_database_path() -> Path:
    return get_default_data_dir() / "index" / "zhifan.sqlite3"


def ensure_storage_dirs(data_dir: Path | None = None) -> Path:
    storage_root = Path(data_dir) if data_dir is not None else get_default_data_dir()
    storage_root.mkdir(parents=True, exist_ok=True)
    (storage_root / "documents").mkdir(parents=True, exist_ok=True)
    (storage_root / "index").mkdir(parents=True, exist_ok=True)
    (storage_root / "wrong_questions").mkdir(parents=True, exist_ok=True)
    return storage_root


def _infer_data_dir_from_db_path(db_path: Path) -> Path:
    if db_path.parent.name == "index":
        return db_path.parent.parent
    return db_path.parent


def _get_schema_path() -> Path:
    return Path(__file__).resolve().with_name("schema.sql")


def get_connection(db_path: Path | None = None) -> sqlite3.Connection:
    target_path = Path(db_path) if db_path is not None else get_default_database_path()
    connection = sqlite3.connect(target_path)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON;")
    return connection


def init_database(db_path: Path | None = None) -> Path:
    target_path = Path(db_path) if db_path is not None else get_default_database_path()
    ensure_storage_dirs(_infer_data_dir_from_db_path(target_path))
    target_path.parent.mkdir(parents=True, exist_ok=True)

    schema_sql = _get_schema_path().read_text(encoding="utf-8")
    connection = get_connection(target_path)
    try:
        connection.executescript(schema_sql)
        connection.commit()
    finally:
        connection.close()

    return target_path
