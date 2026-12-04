"""History list reads only its summary fields (#78).

``GET /api/documents/{document_id}/history`` used to build one full Attempt
detail per record and then keep nine fields, so a document with N Attempts cost
about 3N statements and parsed every stored snapshot. These tests pin the two
properties that make the summary read safe:

* the list shows exactly what the per-Attempt detail read shows for those
  fields, including the fallbacks for a stored snapshot that is not JSON;
* the number of statements one list read executes does not grow with the number
  of Attempts.

Everything runs on a temporary data root; the checked-out ``data/`` is untouched.
"""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services import model_access
from app.storage import database
from app.storage.repositories import insert_answer_attempt
from tests.test_document_reading import fixed_input, upload_and_units

LIST_KEYS = (
    'attemptId', 'questionId', 'learningUnitId', 'contentRevisionId', 'answerSubmittedAt',
    'activity', 'selfAssessment', 'reviewTaskId', 'generationPath',
)


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    root = tmp_path / 'data'
    monkeypatch.setattr(database, 'get_default_data_dir', lambda: root)
    monkeypatch.setattr(database, 'get_default_database_path', lambda: root / 'index' / 'zhifan.sqlite3')

    def forbidden(*args, **kwargs):
        raise AssertionError('Recall history must not call a model')

    monkeypatch.setattr(model_access, 'require_client', forbidden)
    return root


def setup(tmp_path):
    client = TestClient(app)
    doc, units = upload_and_units(client, fixed_input(tmp_path, 'md'))
    response = client.post(f'/api/documents/{doc}/learning-units/{units[0].id}/recall')
    assert response.status_code == 200, response.text
    return client, doc, units[0], response.json()


def submit(client, task, answer, *, key, review=None):
    response = client.post(
        f"/api/recall/questions/{task['questionId']}/answer",
        json={'answer': answer, 'action': 'answer', 'idempotencyKey': key, 'reviewTaskId': review},
    )
    assert response.status_code == 200, response.text
    return response.json()


def listed(client, doc):
    response = client.get(f'/api/documents/{doc}/history')
    assert response.status_code == 200, response.text
    return response.json()


def detail_projection(client, doc, attempt_id):
    response = client.get(f'/api/documents/{doc}/history/{attempt_id}')
    assert response.status_code == 200, response.text
    detail = response.json()
    return {key: detail[key] for key in LIST_KEYS}


def count_statements(monkeypatch, read):
    """Run ``read`` and return the statements its read-only connections ran."""
    statements: list[str] = []
    original = database.get_readonly_connection

    def traced(db_path=None, **kwargs):
        connection = original(db_path, **kwargs)
        connection.set_trace_callback(statements.append)
        return connection

    monkeypatch.setattr(database, 'get_readonly_connection', traced)
    read()
    return statements


def test_list_matches_detail_projection(tmp_path):
    client, doc, unit, task = setup(tmp_path)
    first = submit(client, task, '第一次复述', key='k1')
    second = submit(client, task, '第二次复述', key='k2')
    checked = client.post(
        f"/api/documents/{doc}/history/{first['attemptId']}/self-check",
        json={'selfAssessment': 'PARTIALLY_MATCHES', 'idempotencyKey': 'c1'},
    )
    assert checked.status_code == 200, checked.text
    review = client.post(
        f"/api/documents/{doc}/history/{second['attemptId']}/review",
        json={'idempotencyKey': 'r1'},
    ).json()
    reviewed = submit(client, task, '复习复述', key='k3', review=review['reviewTaskId'])

    history = listed(client, doc)
    assert set(history) == {'documentId', 'attempts'}
    assert history['documentId'] == doc
    assert [item['attemptId'] for item in history['attempts']] == [
        reviewed['attemptId'], second['attemptId'], first['attemptId']]
    for item in history['attempts']:
        assert set(item) == set(LIST_KEYS)
        assert item == detail_projection(client, doc, item['attemptId'])

    by_id = {item['attemptId']: item for item in history['attempts']}
    assert by_id[first['attemptId']]['selfAssessment'] == 'PARTIALLY_MATCHES'
    assert by_id[second['attemptId']]['selfAssessment'] is None
    assert by_id[reviewed['attemptId']]['reviewTaskId'] == review['reviewTaskId']
    assert all(item['generationPath'] == 'source_bound_recall_v1' for item in history['attempts'])
    assert all(item['activity'] == 'answer' for item in history['attempts'])
    assert all(item['learningUnitId'] == unit.id for item in history['attempts'])
    assert all(item['contentRevisionId'] == task['contentRevisionId'] for item in history['attempts'])
    assert client.get('/api/documents/missing/history').status_code == 404


def test_statement_count_does_not_grow_with_attempts(tmp_path, monkeypatch):
    client, small_doc, _, small_task = setup(tmp_path)
    submit(client, small_task, '一条记录', key='s1')
    _, large_doc, _, large_task = setup(tmp_path)
    for index in range(6):
        submit(client, large_task, f'第 {index} 条记录', key=f'l{index}')
    assert len(listed(client, small_doc)['attempts']) == 1
    assert len(listed(client, large_doc)['attempts']) == 6

    small = count_statements(monkeypatch, lambda: listed(client, small_doc))
    large = count_statements(monkeypatch, lambda: listed(client, large_doc))
    selects = lambda statements: [  # noqa: E731 - local reading aid
        text for text in statements if text.lstrip().upper().startswith('SELECT')]
    assert len(selects(small)) == len(selects(large)) <= 2


def test_list_reads_unparsable_snapshot_like_detail(tmp_path):
    client, doc, unit, task = setup(tmp_path)
    submit(client, task, '正常记录', key='k1')
    broken_question = 'question-broken-snapshot'
    broken_attempt = 'attempt-broken-snapshot'
    with database.get_connection(database.get_default_database_path()) as conn:
        # A historical row whose snapshot text is not JSON. It is written in one
        # INSERT because the snapshot is immutable once stored, and the detail
        # read falls back instead of raising, so the list must do the same.
        conn.execute(
            '''INSERT INTO questions (id, learning_unit_id, type, stem, answer, explanation,
                   source_refs_json, difficulty, instrument_snapshot_json, created_at)
               VALUES (?, ?, 'short_answer', '历史题目', '历史参考', '', '[]', NULL, 'not-json', ?)''',
            (broken_question, unit.id, '2026-01-01T00:00:00+00:00'),
        )
        insert_answer_attempt(
            conn, id=broken_attempt, question_id=broken_question, user_answer='历史回答',
            result='unknown', missing_points_json=json.dumps([]), error_reason=None,
            source_refs_json='[]', created_at='2026-01-01T00:00:01+00:00',
            observation_context_json='{}',
        )
        conn.commit()

    history = listed(client, doc)
    item = next(entry for entry in history['attempts'] if entry['attemptId'] == broken_attempt)
    assert item == detail_projection(client, doc, broken_attempt)
    assert item['generationPath'] == 'unknown'
    assert item['activity'] == 'unknown'
    assert item['selfAssessment'] is None and item['reviewTaskId'] is None
    assert item['contentRevisionId'] == unit.content_revision_id
