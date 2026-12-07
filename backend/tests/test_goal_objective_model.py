"""Slice 1A contracts against SQLite and the real ingestion/reprocess path."""
from __future__ import annotations

import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from threading import Event

import pytest

from tests.model_support import JudgmentStubModel, use_stub_model
from fastapi.testclient import TestClient

from app.main import app
from app.services import document_ingestion, document_processor, question_service
from app.services import goal_objective_service as service
from app.storage import database
from app.storage import goal_objective_repository as repository
from app.storage.history import SupersededScopeError

TABLES = {
    "goals", "goal_versions", "objectives", "objective_versions",
    "goal_objective_bindings", "objective_learning_unit_bindings",
}


@pytest.fixture
def db(tmp_path):
    path = tmp_path / "data" / "index" / "test.sqlite3"
    database.init_database(path)
    with closing(database.get_connection(path)) as conn, conn:
        for document_id, revision in (("d1", "r1"), ("d2", "r2")):
            document_dir = tmp_path / "data" / "documents" / document_id
            document_dir.mkdir(parents=True)
            (document_dir / "metadata.json").write_text(
                json.dumps({"sourceFingerprint": "a" * 64}), encoding="utf-8", newline="\n",
            )
            conn.execute(
                """INSERT INTO documents(id, title, file_name, file_path, status,
                     created_at, updated_at, current_content_revision_id)
                   VALUES (?, '资料', 'notes.md', ?, 'ready', 't', 't', ?)""",
                (document_id, str(document_dir / "notes.md"), revision),
            )
            for index in (1, 2):
                chunk_id = f"{document_id}-c{index}"
                unit_id = f"{document_id}-u{index}"
                text = f"资料 {document_id} 中的原始定义 {index}，需要完整历史保存。"
                conn.execute(
                    """INSERT INTO chunks(id, document_id, page_start, page_end, section, content, created_at)
                       VALUES (?, ?, ?, ?, '定义', ?, 't')""",
                    (chunk_id, document_id, index, index, text),
                )
                conn.execute(
                    """INSERT INTO learning_units(
                         id, document_id, title, source_refs_json, content_revision_id, created_at, updated_at)
                       VALUES (?, ?, '单元', ?, ?, 't', 't')""",
                    (unit_id, document_id,
                     json.dumps([{"chunkId": chunk_id, "page": index, "excerpt": text}]), revision),
                )
    return path


def candidate(*units):
    units = units or ("d1-u1",)
    return service.prepare_objective(
        action_text="回忆并写出", content_text="资料中定义",
        condition={"sourceAccess": "closed"}, criterion={"required": ["完整定义"]},
        sources=tuple(service.GroundingSelection(
            unit.split("-")[0], "r1" if unit.startswith("d1") else "r2",
            unit, (unit.replace("-u", "-c"),),
        ) for unit in units),
    )


def objective(db, *, units=(), objective_id=None):
    return service.create_objective_version(candidate(*units), db_path=db, objective_id=objective_id)


def goal(db, *versions, goal_id=None, document_ids=None):
    return service.create_goal_version(
        db_path=db, outcome_text="在考试中回忆核心定义", mode="exam", deadline="2026-12-01",
        scope={"documentIds": document_ids or ["d1"]}, goal_id=goal_id,
        objective_version_ids=tuple(version["id"] for version in versions),
    )


def test_new_database_tables_indexes_triggers_and_fk(db):
    with closing(database.get_connection(db)) as conn:
        tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        assert TABLES <= tables
        assert {row[1] for row in conn.execute("PRAGMA table_info(goals)")} == {"id", "created_at"}
        assert {row[1] for row in conn.execute("PRAGMA table_info(objectives)")} == {"id", "created_at"}
        indexes = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'index'")}
        assert {"uq_learning_units_grounding", "idx_goal_bindings_objective_version",
                "idx_objective_bindings_learning_unit"} <= indexes
        triggers = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'trigger'")}
        for table in ("goal_versions", "objective_versions"):
            assert {f"{table}_{suffix}" for suffix in (
                "insert_unsealed", "immutable_update", "immutable_delete",
            )} <= triggers
        for table in ("goal_objective_bindings", "objective_learning_unit_bindings"):
            assert {f"{table}_sealed_{op}" for op in ("insert", "update", "delete")} <= triggers
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
        for table in ("goal_versions", "objective_versions",
                      "goal_objective_bindings", "objective_learning_unit_bindings"):
            assert all(row[6] == "RESTRICT" for row in conn.execute(f"PRAGMA foreign_key_list({table})"))


def test_slice_0_database_upgrade_preserves_raw_history_and_is_idempotent(tmp_path):
    path = tmp_path / "legacy.sqlite3"
    # Reconstruct pre-1A/1B storage: no Objective tables or Question target.
    old_schema = Path(database.__file__).with_name("schema.sql").read_text(encoding="utf-8").split("-- Slice 1A:")[0]
    old_schema = old_schema.replace(
        "  objective_version_id TEXT REFERENCES objective_versions(id) ON DELETE RESTRICT ON UPDATE RESTRICT,\n", "",
    )
    with sqlite3.connect(path) as conn:
        conn.executescript(old_schema)
        conn.execute("""INSERT INTO documents(id, title, file_name, file_path, status,
            created_at, updated_at, current_content_revision_id)
            VALUES ('d', 'Legacy', 'a.md', 'a.md', 'ready', 't', 't', 'r')""")
        conn.execute("""INSERT INTO learning_units(id, document_id, title, content_revision_id, created_at, updated_at)
            VALUES ('lu', 'd', 'Legacy', 'r', 't', 't')""")
        conn.execute("""INSERT INTO questions(id, learning_unit_id, type, stem, answer, created_at, instrument_snapshot_json)
            VALUES ('q', 'lu', 'concept_recall', '问题', '答案', 't', ?)""",
            ('{ "id": "instrument:q:v1", "formatVersion": 1, "context": [] }',))
        conn.execute("""INSERT INTO answer_attempts(id, question_id, user_answer, result, created_at, observation_context_json)
            VALUES ('a', 'q', '我不会', 'unknown', 't', ?)""",
            ('{ "formatVersion": 2, "observationKind": "performance", "performanceResult": "unknown" }',))
        before = {table: conn.execute(f"SELECT * FROM {table}").fetchall()
                  for table in ("documents", "learning_units", "questions", "answer_attempts")}
        columns = {table: ",".join(row[1] for row in conn.execute(f"PRAGMA table_info({table})")) for table in before}
    for _ in range(3):
        database.init_database(path)
        with closing(database.get_connection(path)) as conn:
            assert {table: [tuple(row) for row in conn.execute(f"SELECT {columns[table]} FROM {table}")]
                    for table in before} == before
            assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
            for table in TABLES:
                assert conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0
            assert conn.execute("SELECT objective_version_id FROM questions").fetchone()[0] is None
            assert not any("objective" in row[1] for row in conn.execute("PRAGMA table_info(answer_attempts)"))


def test_contracts_snapshot_reopen_and_many_to_many_grounding(db):
    first = objective(db, units=("d1-u1", "d1-u2"))
    second = objective(db)
    assert first["objective_id"] != first["id"]
    assert first["version_no"] == 1 and first["sealed_at"]
    assert json.loads(first["condition_json"]) == {"sourceAccess": "closed"}
    assert json.loads(first["criterion_json"]) == {"required": ["完整定义"]}
    assert first["construct_family"] == "retrieval_access"
    result = service.read_objective_version(db_path=db, version_id=first["id"])
    assert {row["learning_unit_id"] for row in result["learningUnitBindings"]} == {"d1-u1", "d1-u2"}
    snapshot = result["grounding"]
    assert snapshot["formatVersion"] == 1 and snapshot["capturedAt"]
    assert "parser_provenance_unknown" in snapshot["limitations"]
    assert str(db.parent.parent) not in first["grounding_snapshot_json"]
    assert len(snapshot["sources"]) == 2
    for source in snapshot["sources"]:
        assert source["text"] and source["completeness"] == "full_selected_chunk"
        assert source["sourceFingerprint"] == "a" * 64
        assert source["textFingerprint"] and source["provenance"]["parser"] is None
        assert source["fileName"] == "notes.md"
        with closing(database.get_connection(db)) as conn:
            assert source["text"] == conn.execute("SELECT content FROM chunks WHERE id = ?", (source["chunkId"],)).fetchone()[0]
    with closing(database.get_connection(db)) as conn:
        assert conn.execute("SELECT COUNT(*) FROM objective_learning_unit_bindings WHERE learning_unit_id = 'd1-u1'").fetchone()[0] == 2
        assert repository.get_objective_version(conn, second["id"]) is not None
    gv = goal(db, first)
    assert gv["goal_id"] != gv["id"] and gv["sealed_at"] and gv["version_no"] == 1
    assert gv["mode"] == "exam" and gv["deadline"] == "2026-12-01"


def test_goal_exact_membership_never_adopts_new_objective_implicitly(db):
    ov1 = objective(db)
    gv1 = goal(db, ov1)
    ov2 = objective(db, objective_id=ov1["objective_id"])
    assert ov2["objective_id"] == ov1["objective_id"] and ov2["version_no"] == 2
    read = service.read_goal_version(db_path=db, version_id=gv1["id"])
    assert [binding["objective_version_id"] for binding in read["objectiveBindings"]] == [ov1["id"]]
    with closing(database.get_connection(db)) as conn:
        assert len(repository.list_goal_versions(conn, gv1["goal_id"])) == 1
    gv2 = goal(db, ov2, goal_id=gv1["goal_id"])
    assert gv2["version_no"] == 2
    assert service.read_goal_version(db_path=db, version_id=gv2["id"])["objectiveBindings"][0]["objective_version_id"] == ov2["id"]
    assert service.read_goal_version(db_path=db, version_id=gv1["id"]) == read


def test_selected_chunk_subset_and_unknown_metadata_are_explicit(db):
    with closing(database.get_connection(db)) as conn, conn:
        refs = []
        for row in conn.execute("SELECT * FROM chunks WHERE document_id = 'd1' ORDER BY id"):
            refs.append({"chunkId": row["id"], "page": row["page_start"], "excerpt": row["content"]})
        conn.execute("UPDATE learning_units SET source_refs_json = ? WHERE id = 'd1-u1'", (json.dumps(refs),))
        conn.execute("UPDATE documents SET file_name = ? WHERE id = 'd1'", (r"C:\private\notes.md",))
        document = conn.execute("SELECT file_path FROM documents WHERE id = 'd1'").fetchone()
    Path(document[0]).with_name("metadata.json").write_text("{}", encoding="utf-8", newline="\n")
    prepared = candidate()
    full = replace(prepared, sources=(replace(prepared.sources[0], chunk_ids=("d1-c1", "d1-c2")),))
    both = service.create_objective_version(full, db_path=db)
    snapshot = json.loads(both["grounding_snapshot_json"])
    assert len(snapshot["sources"]) == 2
    assert "source_fingerprint_unknown" in snapshot["limitations"]
    assert all(source["sourceFingerprint"] is None and source["fileName"] == "notes.md"
               for source in snapshot["sources"])
    with closing(database.get_connection(db)) as conn:
        assert len(repository.get_objective_bindings(conn, both["id"])) == 1
    subset = service.create_objective_version(prepared, db_path=db)
    snapshot = json.loads(subset["grounding_snapshot_json"])
    assert [source["chunkId"] for source in snapshot["sources"]] == ["d1-c1"]
    assert "bounded_definition_grounding_only" in snapshot["limitations"]
    assert len(snapshot["sources"][0]["text"]) > 0


@pytest.mark.parametrize("table,payload", [
    ("goal_versions", "outcome_text"), ("objective_versions", "content_text"),
])
@pytest.mark.parametrize("operation", ["payload", "delete", "unseal", "reseal", "replace_id", "replace_version"])
def test_sealed_versions_immutable_even_replace(db, table, payload, operation):
    ov = objective(db)
    row = goal(db, ov) if table == "goal_versions" else ov
    with closing(database.get_connection(db)) as conn:
        with pytest.raises(sqlite3.IntegrityError):
            if operation == "payload":
                conn.execute(f"UPDATE {table} SET {payload} = 'changed' WHERE id = ?", (row["id"],))
            elif operation == "delete":
                conn.execute(f"DELETE FROM {table} WHERE id = ?", (row["id"],))
            elif operation in ("unseal", "reseal"):
                conn.execute(f"UPDATE {table} SET sealed_at = ? WHERE id = ?",
                             (None if operation == "unseal" else "later", row["id"]))
            else:
                copy = dict(row)
                copy["sealed_at"] = None
                if operation == "replace_version":
                    copy["id"] = "replacement"
                columns = ",".join(copy)
                placeholders = ",".join("?" for _ in copy)
                conn.execute(f"INSERT OR REPLACE INTO {table}({columns}) VALUES ({placeholders})", tuple(copy.values()))
        assert dict(conn.execute(f"SELECT * FROM {table} WHERE id = ?", (row["id"],)).fetchone()) == row


@pytest.mark.parametrize("kind", ["goal", "objective"])
@pytest.mark.parametrize("collision", ["id", "identity_version"])
def test_update_replace_cannot_displace_sealed_version(db, kind, collision):
    # Empty Goal membership is legitimate; FK alone cannot prevent its
    # replacement. Protection must work with SQLite recursive_triggers OFF.
    sealed = goal(db) if kind == "goal" else objective(db)
    table = f"{kind}_versions"
    with closing(database.get_connection(db)) as conn:
        assert conn.execute("PRAGMA recursive_triggers").fetchone()[0] == 0
        copy = {**sealed, "id": "draft", "version_no": 2, "sealed_at": None}
        conn.execute(f"INSERT INTO {table}({','.join(copy)}) VALUES ({','.join('?' for _ in copy)})",
                     tuple(copy.values()))
        column, value = ("id", sealed["id"]) if collision == "id" else ("version_no", 1)
        with pytest.raises(sqlite3.IntegrityError, match="sealed version is immutable"):
            conn.execute(f"UPDATE OR REPLACE {table} SET {column} = ? WHERE id = 'draft'", (value,))
        assert dict(conn.execute(f"SELECT * FROM {table} WHERE id = ?", (sealed["id"],)).fetchone()) == sealed
        assert dict(conn.execute(f"SELECT * FROM {table} WHERE id = 'draft'").fetchone()) == copy
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []


@pytest.mark.parametrize("kind", ["goal", "objective"])
def test_version_number_positive_unique_and_readers_hide_unsealed(db, kind):
    sealed = goal(db) if kind == "goal" else objective(db)
    table = f"{kind}_versions"
    read = repository.get_goal_version if kind == "goal" else repository.get_objective_version
    listing = repository.list_goal_versions if kind == "goal" else repository.list_objective_versions
    with closing(database.get_connection(db)) as conn:
        copy = {**sealed, "id": "draft", "sealed_at": None}
        columns = ",".join(copy)
        placeholders = ",".join("?" for _ in copy)
        for number in (0, -1, 1, 1.5):
            copy["version_no"] = number
            with pytest.raises(sqlite3.IntegrityError):
                conn.execute(f"INSERT INTO {table}({columns}) VALUES ({placeholders})", tuple(copy.values()))
        copy["version_no"] = 2
        conn.execute(f"INSERT INTO {table}({columns}) VALUES ({placeholders})", tuple(copy.values()))
        assert read(conn, "draft") is None
        assert len(listing(conn, sealed[f"{kind}_id"])) == 1
        conn.execute(f"UPDATE {table} SET sealed_at = 't' WHERE id = 'draft'")
        assert read(conn, "draft")["sealed_at"] == "t"
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(f"UPDATE {table} SET sealed_at = NULL WHERE id = 'draft'")


@pytest.mark.parametrize("kind", ["goal", "objective"])
@pytest.mark.parametrize("operation", ["insert", "update", "delete", "replace", "move_into", "move_out"])
def test_sealed_binding_sets_are_immutable(db, kind, operation):
    first = objective(db)
    second = objective(db, units=("d1-u2",))
    gv = goal(db, first)
    table = "goal_objective_bindings" if kind == "goal" else "objective_learning_unit_bindings"
    parent = "goal_versions" if kind == "goal" else "objective_versions"
    parent_id = gv["id"] if kind == "goal" else first["id"]
    key = "goal_version_id" if kind == "goal" else "objective_version_id"
    with closing(database.get_connection(db)) as conn:
        sealed_parent = dict(conn.execute(f"SELECT * FROM {parent} WHERE id = ?", (parent_id,)).fetchone())
        draft = {**sealed_parent, "id": "draft", "version_no": 2, "sealed_at": None}
        conn.execute(f"INSERT INTO {parent}({','.join(draft)}) VALUES ({','.join('?' for _ in draft)})", tuple(draft.values()))
        existing = dict(conn.execute(f"SELECT * FROM {table} WHERE {key} = ?", (parent_id,)).fetchone())
        draft_binding = {**existing, key: "draft"}
        conn.execute(f"INSERT INTO {table}({','.join(draft_binding)}) VALUES ({','.join('?' for _ in draft_binding)})",
                     tuple(draft_binding.values()))
        with pytest.raises(sqlite3.IntegrityError):
            if operation in ("insert", "replace"):
                new = {**existing}
                if operation == "insert":
                    if kind == "goal":
                        new.update(objective_id=second["objective_id"], objective_version_id=second["id"])
                    else:
                        new["learning_unit_id"] = "d1-u2"
                verb = "INSERT OR REPLACE" if operation == "replace" else "INSERT"
                conn.execute(f"{verb} INTO {table}({','.join(new)}) VALUES ({','.join('?' for _ in new)})", tuple(new.values()))
            elif operation == "delete":
                conn.execute(f"DELETE FROM {table} WHERE {key} = ?", (parent_id,))
            else:
                old_id, new_id = ("draft", parent_id) if operation == "move_into" else (parent_id, "draft")
                if operation == "update":
                    new_id = parent_id
                conn.execute(f"UPDATE {table} SET {key} = ? WHERE {key} = ?", (new_id, old_id))


def test_composite_foreign_keys_reject_mismatched_identity_document_revision(db):
    ov = objective(db)
    other = objective(db)
    gv = goal(db, ov)
    with closing(database.get_connection(db)) as conn:
        # Draft parents avoid masking the FK check with the sealed-binding gate.
        for table, row in (("objective_versions", ov), ("goal_versions", gv)):
            copy = {**row, "id": f"draft-{table}", "version_no": 2, "sealed_at": None}
            conn.execute(f"INSERT INTO {table}({','.join(copy)}) VALUES ({','.join('?' for _ in copy)})", tuple(copy.values()))
        with pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY"):
            conn.execute("INSERT INTO goal_objective_bindings VALUES (?, ?, ?)",
                         ("draft-goal_versions", other["objective_id"], ov["id"]))
        for document, revision in (("d2", "r1"), ("d1", "r2"), ("d2", "r2")):
            with pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY"):
                conn.execute("INSERT INTO objective_learning_unit_bindings VALUES (?, 'd1-u1', ?, ?)",
                             ("draft-objective_versions", document, revision))
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute("DELETE FROM learning_units WHERE id = 'd1-u1'")
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute("UPDATE learning_units SET content_revision_id = 'changed' WHERE id = 'd1-u1'")
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []


@pytest.mark.parametrize("failure", ["stale", "not_ready", "cross_doc", "cross_revision", "out_of_scope", "forged_ref", "large"])
def test_grounding_rejects_whole_transaction_without_partial_facts(db, failure):
    prepared = candidate("d1-u1", "d1-u2")
    with closing(database.get_connection(db)) as conn, conn:
        if failure == "stale":
            conn.execute("UPDATE documents SET current_content_revision_id = 'new' WHERE id = 'd1'")
        elif failure == "not_ready":
            conn.execute("UPDATE documents SET status = 'processing' WHERE id = 'd1'")
        elif failure == "cross_doc":
            prepared = replace(prepared, sources=(replace(prepared.sources[0], document_id="d2", content_revision_id="r2"),))
        elif failure == "cross_revision":
            conn.execute("UPDATE learning_units SET content_revision_id = 'old' WHERE id = 'd1-u2'")
        elif failure == "out_of_scope":
            prepared = replace(prepared, sources=(replace(prepared.sources[0], chunk_ids=("d1-c2",)),))
        elif failure == "forged_ref":
            conn.execute("UPDATE learning_units SET source_refs_json = ? WHERE id = 'd1-u2'",
                         (json.dumps([{"chunkId": "d1-c2", "page": 2, "excerpt": "forged"}]),))
        else:
            text = "x" * (service.MAX_GROUNDING_TEXT_CHARS + 1)
            conn.execute("UPDATE chunks SET content = ? WHERE id = 'd1-c2'", (text,))
            conn.execute("UPDATE learning_units SET source_refs_json = ? WHERE id = 'd1-u2'",
                         (json.dumps([{"chunkId": "d1-c2", "page": 2, "excerpt": text[:150] + "..."}]),))
    with pytest.raises(ValueError):
        service.create_objective_version(prepared, db_path=db)
    with closing(database.get_connection(db)) as conn:
        assert all(conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0 for table in TABLES)


def test_failed_seal_rolls_back_identity_version_and_bindings(db):
    with closing(database.get_connection(db)) as conn, conn:
        conn.execute("""CREATE TRIGGER fail_seal BEFORE UPDATE OF sealed_at ON objective_versions
            BEGIN SELECT RAISE(ABORT, 'injected seal failure'); END""")
    with pytest.raises(sqlite3.IntegrityError, match="injected"):
        objective(db)
    with closing(database.get_connection(db)) as conn:
        for table in ("objectives", "objective_versions", "objective_learning_unit_bindings"):
            assert conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0


def test_contract_json_and_runtime_family_validation_and_detached_candidate(db):
    args = dict(action_text="回忆", content_text="定义", condition={"access": "closed"},
                criterion={"required": ["定义"]}, sources=candidate().sources)
    prepared = service.prepare_objective(**args)
    args["criterion"]["required"].append("later mutation")
    assert json.loads(prepared.criterion_json) == {"required": ["定义"]}
    for key, value in (("action_text", ""), ("condition", []), ("criterion", {}),
                       ("criterion", {"bad": float("nan")}), ("condition", {"bad": object()}),
                       ("construct_family", "future_construct"),
                       ("sources", ("not-a-selection",))):
        with pytest.raises(ValueError):
            service.prepare_objective(**{**args, key: value})
    # An empty selection tuple is the one representation of "no material"; it is
    # valid on its own and needs no second type.
    assert service.prepare_objective(**{**args, "sources": ()}).sources == ()
    with pytest.raises(ValueError):
        service.create_objective_version(replace(prepared, construct_family="unsupported"), db_path=db)
    with pytest.raises(ValueError):
        service.create_objective_version(prepared, db_path=db, objective_id="unknown")


def test_goal_validation_rejects_unsealed_duplicate_identity_runtime_context_and_outside_scope(db):
    first = objective(db)
    second = objective(db, objective_id=first["objective_id"])
    with pytest.raises(ValueError):
        goal(db, first, second)
    with pytest.raises(ValueError):
        goal(db, first, document_ids=["d2"])
    args = dict(db_path=db, outcome_text="回忆", mode="mastery",
                scope={"documentIds": ["d1"]}, objective_version_ids=())
    for change in ({"mode": "practice"}, {"scope": {"todayMinutes": 20}},
                   {"deadline": "not a date"}, {"objective_version_ids": ("unknown",)}):
        with pytest.raises(ValueError):
            service.create_goal_version(**{**args, **change})
    with closing(database.get_connection(db)) as conn, conn:
        draft = {**first, "id": "draft", "version_no": 3, "sealed_at": None}
        conn.execute(f"INSERT INTO objective_versions({','.join(draft)}) VALUES ({','.join('?' for _ in draft)})", tuple(draft.values()))
    with pytest.raises(ValueError):
        service.create_goal_version(**{**args, "objective_version_ids": ("draft",)})
    with closing(database.get_connection(db)) as conn:
        assert conn.execute("SELECT COUNT(*) FROM goals").fetchone()[0] == 0


def test_freshness_per_source_and_unknown_unavailable(db):
    ov = objective(db, units=("d1-u1", "d2-u1"))
    assert service.read_objective_version(db_path=db, version_id=ov["id"])["freshness"]["overall"] == "current"
    with closing(database.get_connection(db)) as conn, conn:
        conn.execute("UPDATE documents SET current_content_revision_id = 'changed' WHERE id = 'd2'")
    result = service.read_objective_version(db_path=db, version_id=ov["id"])
    assert [source["freshness"] for source in result["freshness"]["sources"]] == ["current", "stale"]
    assert result["freshness"]["overall"] == "stale"
    with closing(database.get_connection(db)) as conn:
        assert service.grounding_freshness(conn, {"sources": []})["overall"] == "unknown"
        assert service.grounding_freshness(conn, {"sources": [None]})["overall"] == "unknown"
        assert service.grounding_freshness(conn, {"sources": [{"documentId": "missing", "contentRevisionId": "r"}]})["overall"] == "unavailable"
        assert service.grounding_freshness(conn, {"sources": [{"documentId": "d1", "contentRevisionId": None}]})["overall"] == "unknown"


@pytest.fixture
def live(tmp_path, monkeypatch):
    root = tmp_path / "live"
    path = root / "index" / "test.sqlite3"
    monkeypatch.setattr(database, "get_default_data_dir", lambda: root)
    monkeypatch.setattr(database, "get_default_database_path", lambda: path)
    use_stub_model(monkeypatch, JudgmentStubModel())
    database.init_database(path)
    client = TestClient(app)
    uploaded = client.post("/api/documents/upload", files={"file": (
        "retrieval.md", "# 主动回忆\n\n主动回忆是指学习者在没有提示的情况下尝试提取知识。主动回忆帮助识别遗漏并强化记忆。".encode(),
        "text/markdown",
    )})
    assert uploaded.status_code == 200, uploaded.text
    document_id = uploaded.json()["documentId"]
    generated = client.post(f"/api/documents/{document_id}/generate-learning-units")
    assert generated.status_code == 200
    unit_id = generated.json()["units"][0]["id"]
    with closing(database.get_connection(path)) as conn:
        unit = conn.execute("SELECT * FROM learning_units WHERE id = ?", (unit_id,)).fetchone()
        refs = json.loads(unit["source_refs_json"])
    prepared = service.prepare_objective(
        action_text="回忆", content_text="主动回忆定义", condition={"sourceAccess": "closed"},
        criterion={"required": ["完整定义"]},
        sources=(service.GroundingSelection(document_id, unit["content_revision_id"], unit_id,
                                           tuple(ref["chunkId"] for ref in refs)),),
    )
    return path, root, document_id, unit_id, prepared, client


def test_real_reprocess_preserves_grounding_membership_and_unbound_evidence(live):
    path, root, doc, unit, prepared, client = live
    generated = client.post(f"/api/learning-units/{unit}/generate-questions")
    assert generated.status_code == 200
    question = generated.json()["questions"][0]["id"]
    answered = client.post(f"/api/questions/{question}/answer", json={"answer": "无关错误回答"})
    assert answered.status_code == 200
    assert answered.json()["weaknessItemId"]
    tasks = client.get(f"/api/documents/{doc}/review-tasks").json()["tasks"]
    # 新失败只保留 Attempt/Weakness，不再产生退役任务；重处理必须保留这些证据。
    assert tasks == []
    with closing(database.get_connection(path)) as conn:
        assert conn.execute("SELECT COUNT(*) FROM answer_attempts WHERE question_id=?", (question,)).fetchone()[0] == 1
        assert conn.execute("SELECT attempt_id FROM weakness_items WHERE id=?", (answered.json()["weaknessItemId"],)).fetchone()[0] == answered.json()["attemptId"]
    ov = service.create_objective_version(prepared, db_path=path)
    gv = goal(path, ov, document_ids=[doc])
    before = service.read_objective_version(db_path=path, version_id=ov["id"])
    before_goal = service.read_goal_version(db_path=path, version_id=gv["id"])
    with closing(database.get_connection(path)) as conn:
        facts = {table: [dict(row) for row in conn.execute(f"SELECT * FROM {table}")]
                 for table in ("questions", "answer_attempts", "weakness_items", "review_tasks")}
    result = document_processor.reprocess_document(doc, db_path=path, data_dir=root)
    assert result.error_message is None
    after = service.read_objective_version(db_path=path, version_id=ov["id"])
    assert {key: value for key, value in after.items() if key != "freshness"} == {
        key: value for key, value in before.items() if key != "freshness"}
    assert after["freshness"]["overall"] == "stale"
    assert service.read_goal_version(db_path=path, version_id=gv["id"]) == before_goal
    with closing(database.get_connection(path)) as conn:
        assert {table: [dict(row) for row in conn.execute(f"SELECT * FROM {table}")] for table in facts} == facts
        assert conn.execute("SELECT COUNT(*) FROM objective_versions").fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM goal_versions").fetchone()[0] == 1
        assert not {source["chunkId"] for source in after["grounding"]["sources"]} & {
            row[0] for row in conn.execute("SELECT id FROM chunks")}
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    # An old candidate is refused; an explicit current re-grounding creates v2,
    # while Gv1 still names O1v1.
    with pytest.raises(SupersededScopeError):
        service.create_objective_version(prepared, db_path=path, objective_id=ov["objective_id"])
    # #414: reprocessing publishes no chapters, so the rebuilt content must be
    # organized explicitly before it can ground an Objective.
    organized = client.post(f"/api/documents/{doc}/generate-learning-units")
    assert organized.status_code == 200, organized.text
    current_unit = client.get(f"/api/documents/{doc}/learning-units").json()["units"][0]["id"]
    with closing(database.get_connection(path)) as conn:
        row = conn.execute("SELECT * FROM learning_units WHERE id = ?", (current_unit,)).fetchone()
    current = replace(prepared, sources=(service.GroundingSelection(
        doc, row["content_revision_id"], current_unit,
        tuple(ref["chunkId"] for ref in json.loads(row["source_refs_json"])),
    ),))
    ov2 = service.create_objective_version(current, db_path=path, objective_id=ov["objective_id"])
    assert ov2["version_no"] == 2
    assert service.read_goal_version(db_path=path, version_id=gv["id"]) == before_goal
    # New questions remain possible without adopting or inferring an Objective.
    new_questions = client.post(f"/api/learning-units/{current_unit}/generate-questions")
    assert new_questions.status_code == 200
    assert client.post(f"/api/questions/{new_questions.json()['questions'][0]['id']}/answer",
                       json={"action": "skip"}).status_code == 200


@pytest.mark.parametrize("reprocess_first", [False, True])
def test_real_writer_order_serializes_capture_and_reprocess(live, monkeypatch, reprocess_first):
    path, root, doc, _, prepared, _ = live
    acquired, release, second_started = Event(), Event(), Event()
    if reprocess_first:
        # #414: a reprocess no longer saves chapters, so the write it holds the
        # transaction lock on is the search index of the rebuilt text.
        module, symbol = document_ingestion, "insert_chunks_fts"
    else:
        module, symbol = service, "_capture_grounding"
    original = getattr(module, symbol)
    def hold(*args, **kwargs):
        acquired.set()
        assert release.wait(10)
        return original(*args, **kwargs)
    monkeypatch.setattr(module, symbol, hold)
    def reprocess():
        return document_processor.reprocess_document(doc, db_path=path, data_dir=root)
    def create():
        return service.create_objective_version(prepared, db_path=path)
    first_fn, second_fn = (reprocess, create) if reprocess_first else (create, reprocess)
    def second():
        second_started.set()
        return second_fn()
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(first_fn)
        try:
            assert acquired.wait(10)
            next_writer = pool.submit(second)
            assert second_started.wait(10)
        finally:
            release.set()
        first_result = first.result(timeout=15)
        if reprocess_first:
            assert first_result.error_message is None
            with pytest.raises(SupersededScopeError):
                next_writer.result(timeout=15)
        else:
            assert next_writer.result(timeout=15).error_message is None
            assert service.read_objective_version(db_path=path, version_id=first_result["id"])["freshness"]["overall"] == "stale"
    with closing(database.get_connection(path)) as conn:
        assert conn.execute("SELECT COUNT(*) FROM objectives").fetchone()[0] == (0 if reprocess_first else 1)
        assert conn.execute("SELECT COUNT(*) FROM objective_versions WHERE sealed_at IS NULL").fetchone()[0] == 0
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
