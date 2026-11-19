"""Read-only audit of review response self-assessment source attribution."""
from __future__ import annotations

import argparse
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.storage.database import get_readonly_connection
from app.storage.migrations.m0006_review_sessions import RESPONSE_SOURCE_TYPES


def audit(db_path: Path) -> int:
    # Use the repository's only read-only connection factory (mode=ro).
    # Opening through it establishes there is no writable connection path; below
    # this script executes SELECT statements only.
    conn = get_readonly_connection(db_path)
    try:
        total, assessed = conn.execute(
            "SELECT COUNT(*), COUNT(self_assessment) FROM review_session_responses"
        ).fetchone()
        conflicts = conn.execute(
            "SELECT id FROM review_session_responses "
            "WHERE self_assessment IS NOT NULL AND source_type <> 'user_report' "
            "ORDER BY id"
        ).fetchall()
        allowed = tuple(RESPONSE_SOURCE_TYPES)
        placeholders = ", ".join("?" for _ in allowed)
        invalid_count = conn.execute(
            f"SELECT COUNT(*) FROM review_session_responses "
            f"WHERE source_type NOT IN ({placeholders})",
            allowed,
        ).fetchone()[0]
        distribution = conn.execute(
            "SELECT source_type, COUNT(*) AS count "
            "FROM review_session_responses GROUP BY source_type ORDER BY source_type"
        ).fetchall()

        print(f"总数: {total}; 有自评: {assessed}")
        print(f"自评来源冲突: {len(conflicts)}")
        print("冲突样本 id（末 8 位）: " + (
            ", ".join(str(row["id"])[-8:] for row in conflicts[:20]) or "无"
        ))
        print(f"非法 source_type: {invalid_count}")
        print("source_type 分布:")
        for row in distribution:
            print(f"  {row['source_type']}: {row['count']}")
        return 2 if conflicts else 0
    finally:
        conn.close()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", required=True, type=Path, help="SQLite database path")
    args = parser.parse_args()
    try:
        return audit(args.db)
    except sqlite3.Error as exc:
        print(f"{parser.prog}: cannot read database: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
