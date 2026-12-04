"""Phase 3C SYNTHETIC_REGRESSION, isolated DB and persisted four-format sources."""
import hashlib
import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from app.services import model_access
from fastapi.testclient import TestClient

from app.main import app
from app.services import answer_service, question_service, document_processor, fsrs_card_service, recall_service
from app.services.recall_service import create_recall, submit_recall
from app.services.review_validation_service import (
    ReviewValidationAssociationError,
    submit_review_validation,
)
from app.storage import database
from tests.support.database_bytes import checkpointed_bytes
from tests.test_document_reading import fixed_input, upload_and_units
from tests.test_review_validation import _seed_awaiting_task


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    root = tmp_path / 'data'
    monkeypatch.setattr(database, 'get_default_data_dir', lambda: root)
    monkeypatch.setattr(database, 'get_default_database_path', lambda: root / 'index' / 'zhifan.sqlite3')
    monkeypatch.delenv('DEEPSEEK_API_KEY', raising=False)
    monkeypatch.delenv('OPENAI_API_KEY', raising=False)
    monkeypatch.delenv('ZHIFAN_LLM_API_KEY', raising=False)
    def forbidden(*args, **kwargs):
        raise AssertionError('No-key recall must not call model generation or text scoring')
    monkeypatch.setattr(model_access, 'require_client', forbidden)
    monkeypatch.setattr(answer_service, '_judge_answer', forbidden)
    return root


def setup(tmp_path, suffix='md'):
    client = TestClient(app)
    doc, units = upload_and_units(client, fixed_input(tmp_path, suffix))
    url = f'/api/documents/{doc}/learning-units/{units[0].id}/recall'
    response = client.post(url)
    assert response.status_code == 200, response.text
    return client, doc, units[0], response.json(), url


def submit(client, task, answer='  原始回答\n\t保留空格  ', key='submit', action='answer', review=None):
    response = client.post(f"/api/recall/questions/{task['questionId']}/answer",
                           json={'answer': answer, 'action': action, 'idempotencyKey': key, 'reviewTaskId': review})
    assert response.status_code == 200, response.text
    return response.json()


def rows(table):
    with database.get_connection(database.get_default_database_path()) as conn:
        return [dict(r) for r in conn.execute(f'SELECT * FROM {table}')]


@pytest.mark.parametrize('suffix', ['md', 'docx', 'pdf', 'pptx'])
def test_full_no_key_grounded_loop(suffix, tmp_path):
    client, doc, unit, task, url = setup(tmp_path, suffix)
    assert task['generationPath'] == 'source_bound_recall_v1'
    assert task['contentRevisionId'] == unit.content_revision_id
    assert client.post(url).json() == task
    safe = client.get(f"/api/recall/questions/{task['questionId']}").json()
    assert safe == task
    assert not any(key in safe for key in ('answer', 'sourceRefs', 'referenceReading', 'evaluation', 'explanation'))
    old_delivery = client.get(f'/api/learning-units/{unit.id}/questions').json()
    assert 'referenceReading' not in json.dumps(old_delivery)
    assert 'lesson_chart.png' not in json.dumps(safe)
    record = submit(client, task)
    assert record['rawAnswer'] == '  原始回答\n\t保留空格  '
    assert rows('answer_attempts')[0]['user_answer'] == record['rawAnswer']
    assert record['answerSubmittedAt'] and record['instrumentSnapshotId'] == task['instrumentSnapshotId']
    assert record['systemEvaluation']['result'] == 'unknown'
    assert record['systemEvaluation']['scorerRan'] is False
    assert record['systemEvaluation']['scorer']['identity'] is None
    reading = client.get(f'/api/documents/{doc}/learning-units/{unit.id}/reading').json()
    assert record['referenceReading'] == reading
    assert reading['status'] == ('PAGE_SCOPE' if suffix in {'pdf', 'pptx'} else 'RESOLVED')
    assert record['referenceSourceRefs']
    assert not rows('weakness_items')
    assert not rows('review_tasks')
    attempt_before = rows('answer_attempts')
    question_before = rows('questions')
    for assessment in ('MATCHES_REFERENCE', 'PARTIALLY_MATCHES', 'DOES_NOT_MATCH', 'UNSURE'):
        response = client.post(f"/api/documents/{doc}/history/{record['attemptId']}/self-check",
                               json={'selfAssessment': assessment, 'idempotencyKey': assessment})
        assert response.status_code == 200, response.text
        result = response.json()
        assert result['selfAssessment'] == assessment
        assert result['selfCheckedAt']
    assert len(result['selfAssessments']) == 4
    assert [r['selfAssessment'] for r in result['selfAssessments']] == ['MATCHES_REFERENCE', 'PARTIALLY_MATCHES', 'DOES_NOT_MATCH', 'UNSURE']
    assert rows('answer_attempts') == attempt_before and rows('questions') == question_before
    assert not rows('weakness_items')
    assert client.get(f"/api/documents/{doc}/history/{record['attemptId']}").json() == result
    from app.services.evidence_interpretation_service import read_evidence_ledger
    ledger = read_evidence_ledger(db_path=database.get_default_database_path())
    assert ledger and all(event['contribution'] == 'excluded' for event in ledger)


def test_due_recall_consumes_one_queue_slot_without_release(tmp_path):
    client, doc, unit, task, _ = setup(tmp_path)
    db_path = database.get_default_database_path()
    past = datetime.now(UTC) - timedelta(days=10)
    card_id = 'due-recall'
    fsrs_card_service.create_card(unit.id, db_path=db_path, card_id=card_id, now=past)
    fsrs_card_service.record_rating(card_id, 1, db_path=db_path, now=past)
    queue = '/api/review/today'
    due_at = client.get(queue).json()['items'][0]['due_at']
    start_url = f'{queue}/{card_id}/recall'
    submit_url = f"/api/recall/questions/{task['questionId']}/answer"
    context = {'cardId': card_id, 'expectedReviewDueAt': due_at}
    before_card = rows('fsrs_cards')
    start = client.post(start_url, json={'expectedReviewDueAt': due_at})
    assert start.status_code == 200, start.text
    assert start.json() == task
    assert 'referenceReading' not in start.json()
    assert rows('fsrs_cards') == before_card and not rows('answer_attempts')
    assert client.post(start_url, json={'expectedReviewDueAt': past.isoformat()}).status_code == 409

    skipped = client.post(submit_url, json={'action': 'skip', 'dueReview': context, 'idempotencyKey': 'skip'})
    assert skipped.status_code == 200, skipped.text
    assert rows('fsrs_cards') == before_card
    assert client.get(queue).json()['remaining_today'] == 1

    release_url = f'/api/learning-units/{unit.id}/release'
    before_release = client.get(release_url).json()
    request = {'answer': '尝试独立回忆原文', 'dueReview': context, 'idempotencyKey': 'due-recall'}
    response = client.post(submit_url, json=request)
    assert response.status_code == 200, response.text
    saved = response.json()
    assert saved['dueRecall'] and saved['systemEvaluation']['result'] == 'unknown'
    assert saved['systemEvaluation']['scorerRan'] is False
    assert saved['referenceReading']['contentRevisionId'] == unit.content_revision_id
    assert client.get(queue).json()['remaining_today'] == 0
    assert client.get(release_url).json() == before_release
    assert rows('fsrs_cards')[0]['due_at'] != due_at
    assert [history['rating'] for history in rows('fsrs_review_history')] == [1, 2]
    assert len(rows('release_review_attempts')) == 1
    attempt_count = len(rows('answer_attempts'))
    assert client.post(submit_url, json=request).json() == saved
    assert client.post(submit_url, json={**request, 'idempotencyKey': 'new'}).status_code == 409
    assert client.post(submit_url, json={**request, 'dueReview': None}).status_code == 409
    assert len(rows('answer_attempts')) == attempt_count

    history = f"/api/documents/{doc}/history/{saved['attemptId']}"
    checked = client.post(history + '/self-check', json={
        'selfAssessment': 'MATCHES_REFERENCE', 'idempotencyKey': 'self-check',
    }).json()
    assert checked['selfAssessment'] == 'MATCHES_REFERENCE'
    assert client.get(history).json() == checked
    assert client.get(release_url).json() == before_release
    assert [history['rating'] for history in rows('fsrs_review_history')] == [1, 2]
    assert not rows('weakness_items')


@pytest.mark.parametrize('answer', ['字典查找失败时不会抛出 KeyError。', '找不到映射的键会引发异常。', '字典查找失败时会抛出 KeyError。'])
def test_c01_negation_synonym_and_literal_abstain(answer, tmp_path):
    path = tmp_path / 'c01.md'
    path.write_text('# 字典\n\n字典查找失败时会抛出 KeyError。', encoding='utf-8', newline="\n")
    client = TestClient(app)
    doc, units = upload_and_units(client, path)
    task = client.post(f'/api/documents/{doc}/learning-units/{units[0].id}/recall').json()
    record = submit(client, task, answer)
    assert record['systemEvaluation']['result'] == 'unknown'
    assert record['activity'] == 'answer' and record['observationKind'] == 'unknown'
    assert not rows('weakness_items')
    assert record['generationPath'] == 'source_bound_recall_v1'
    context = json.loads(rows('answer_attempts')[0]['observation_context_json'])
    assert context['performanceResult'] is None and context['criterionApplicable'] is False


def test_skip_empty_invalid_and_duplicate_submission(tmp_path):
    client, doc, unit, task, _ = setup(tmp_path)
    url = f"/api/recall/questions/{task['questionId']}/answer"
    assert client.post(url, json={'answer': '   ', 'idempotencyKey': 'empty'}).status_code == 422
    assert client.post(url, json={'action': 'skip', 'answer': 'x', 'idempotencyKey': 'invalid'}).status_code == 422
    assert not rows('answer_attempts')
    record = submit(client, task, '', action='skip')
    assert record['activity'] == 'skip' and record['rawAnswer'] == ''
    assert record['systemEvaluation']['result'] == 'unknown'
    assert submit(client, task, '', action='skip') == record
    assert len(rows('answer_attempts')) == 1
    assert client.post(url, json={'answer': 'different', 'idempotencyKey': 'submit'}).status_code == 409
    check_url = f"/api/documents/{doc}/history/{record['attemptId']}/self-check"
    body = {'selfAssessment': 'UNSURE', 'idempotencyKey': 'check'}
    assert client.post(check_url, json=body).status_code == 200
    assert client.post(check_url, json=body).status_code == 200
    assert len(rows('attempt_self_assessments')) == 1
    assert client.post(check_url, json={**body, 'selfAssessment': 'DOES_NOT_MATCH'}).status_code == 409
    assert client.post(check_url, json={**body, 'selfAssessment': 'CORRECT'}).status_code == 422
    assert client.post(check_url.replace(doc, 'wrong'), json=body).status_code == 404
    assert not rows('weakness_items')
    with database.get_connection(database.get_default_database_path()) as conn:
        with pytest.raises(sqlite3.IntegrityError, match='append-only'):
            conn.execute("UPDATE attempt_self_assessments SET self_assessment = 'MATCHES_REFERENCE'")
        with pytest.raises(sqlite3.IntegrityError, match='append-only'):
            conn.execute("INSERT OR REPLACE INTO attempt_self_assessments VALUES (1, ?, 'MATCHES_REFERENCE', 'replacement', 'check')", (record['attemptId'],))


@pytest.mark.parametrize('suffix', ['md', 'docx', 'pdf', 'pptx'])
def test_reprocess_preserves_existing_review_and_self_checks(suffix, tmp_path, isolated):
    client, doc, _, task, _ = setup(tmp_path, suffix)
    record = submit(client, task)
    checked = client.post(f"/api/documents/{doc}/history/{record['attemptId']}/self-check", json={
        'selfAssessment': 'UNSURE', 'idempotencyKey': 'check-before-reprocess'})
    assert checked.status_code == 200
    record = checked.json()
    review_response = client.post(f"/api/documents/{doc}/history/{record['attemptId']}/review", json={
        'idempotencyKey': 'review-before-reprocess'})
    assert review_response.status_code == 200
    review = review_response.json()
    record = client.get(f"/api/documents/{doc}/history/{record['attemptId']}").json()
    tables = ('questions', 'answer_attempts', 'attempt_self_assessments',
              'review_tasks', 'weakness_items', 'review_validation_attempts')
    preserved = {table: rows(table) for table in tables}
    historical_units = [unit for unit in rows('learning_units')
                        if unit['content_revision_id'] == task['contentRevisionId']]
    assert historical_units
    assert preserved['review_tasks'] and preserved['attempt_self_assessments']
    revised = document_processor.reprocess_document(doc, db_path=database.get_default_database_path(), data_dir=isolated)
    assert revised.error_message is None
    assert revised.content_revision_id != task['contentRevisionId']
    # Reopening/initializing the current schema must not rewrite the saved facts.
    database.init_database(database.get_default_database_path())
    assert {table: rows(table) for table in tables} == preserved
    current_units = rows('learning_units')
    assert [unit for unit in current_units if unit['content_revision_id'] == task['contentRevisionId']] == historical_units
    # #414: a reprocess rebuilds readable text only, so it adds no chapter for the
    # new revision; the historical ones keep the revision they were built from.
    assert not any(unit['content_revision_id'] == revised.content_revision_id for unit in current_units)
    before = checkpointed_bytes(database.get_default_database_path())
    assert client.get(f"/api/documents/{doc}/history/{record['attemptId']}").json() == record
    assert client.get(f"/api/recall/reviews/{review['reviewTaskId']}").json()['question'] == task
    assert checkpointed_bytes(database.get_default_database_path()) == before


def test_history_get_readonly_all_revisions_and_review(tmp_path, isolated):
    client, doc, unit, task, _ = setup(tmp_path, 'docx')
    record = submit(client, task)
    original_question = rows('questions')
    revised = document_processor.reprocess_document(doc, db_path=database.get_default_database_path(), data_dir=isolated)
    assert revised.error_message is None
    assert revised.content_revision_id != task['contentRevisionId']
    # A missing original sidecar cannot cause reference regeneration or repair.
    with database.get_connection(database.get_default_database_path()) as conn:
        source = Path(conn.execute('SELECT file_path FROM documents WHERE id = ?', (doc,)).fetchone()[0])
    (source.parent / 'chunks.jsonl').unlink()
    before = hashlib.sha256(database.get_default_database_path().read_bytes()).hexdigest()
    assert client.get(f"/api/documents/{doc}/history/{record['attemptId']}").json() == record
    history = client.get(f'/api/documents/{doc}/history').json()
    assert history['attempts'][0]['contentRevisionId'] == task['contentRevisionId']
    assert client.get(f"/api/recall/questions/{task['questionId']}").json() == task
    assert client.get(f'/api/documents/{doc}/history/missing').status_code == 404
    assert hashlib.sha256(database.get_default_database_path().read_bytes()).hexdigest() == before
    review_url = f"/api/documents/{doc}/history/{record['attemptId']}/review"
    review = client.post(review_url, json={'idempotencyKey': 'review'}).json()
    assert client.post(review_url, json={'idempotencyKey': 'review'}).json() == review
    assert review['question'] == task
    assert rows('review_tasks')[0]['weakness_item_id'] is None
    again = submit(client, task, '再次复述', key='again', review=review['reviewTaskId'])
    assert client.get(f"/api/recall/reviews/{review['reviewTaskId']}").json() == {
        'reviewTaskId': review['reviewTaskId'], 'status': 'awaiting_validation',
        'attemptId': again['attemptId'], 'question': task}
    assert again['attemptId'] != record['attemptId']
    assert again['sourceAttemptId'] == record['attemptId']
    assert again['referenceReading'] == record['referenceReading']
    assert again['instrumentSnapshotId'] == record['instrumentSnapshotId']
    assert len(rows('answer_attempts')) == 2
    assert rows('review_tasks')[0]['status'] == 'awaiting_validation'
    assert rows('review_tasks')[0]['validation_result'] == 'unknown'
    assert rows('questions') == original_question
    assert not rows('weakness_items')
    assert len(client.get(f'/api/documents/{doc}/history').json()['attempts']) == 2
    before = database.get_default_database_path().read_bytes()
    client.get(f'/api/documents/{doc}/history')
    client.get(f"/api/documents/{doc}/history/{again['attemptId']}")
    client.get(f"/api/recall/reviews/{review['reviewTaskId']}")
    assert database.get_default_database_path().read_bytes() == before


def test_unreliable_source_refuses_without_persistence(tmp_path):
    client, doc, unit, task, url = setup(tmp_path)
    with database.get_connection(database.get_default_database_path()) as conn:
        source = Path(conn.execute('SELECT file_path FROM documents WHERE id = ?', (doc,)).fetchone()[0])
    (source.parent / 'chunks.jsonl').unlink()
    before = database.get_default_database_path().read_bytes()
    response = client.post(url)
    assert response.status_code == 422 and response.json()['detail']['code'] == 'NO_RELIABLE_TASK'
    assert database.get_default_database_path().read_bytes() == before
    assert client.post(url.replace(doc, 'wrong')).status_code == 404


def test_source_absent_before_first_task_never_creates_question(tmp_path):
    client = TestClient(app)
    doc, units = upload_and_units(client, fixed_input(tmp_path, 'docx'))
    with database.get_connection(database.get_default_database_path()) as conn:
        conn.execute("UPDATE learning_units SET source_refs_json = '[]' WHERE id = ?", (units[0].id,))
    result = client.post(f'/api/documents/{doc}/learning-units/{units[0].id}/recall')
    assert result.status_code == 422 and result.json()['detail']['code'] == 'NO_RELIABLE_TASK'
    assert not rows('questions') and not rows('answer_attempts')


def test_revision_changes_during_admission_reject_new_instrument(tmp_path, monkeypatch):
    client = TestClient(app)
    doc, units = upload_and_units(client, fixed_input(tmp_path, 'docx'))
    from app.services import recall_service
    read = recall_service.read_learning_unit
    def stale_read(*args, **kwargs):
        result = read(*args, **kwargs)
        with database.get_connection(database.get_default_database_path()) as conn:
            conn.execute("UPDATE documents SET current_content_revision_id = 'replacement' WHERE id = ?", (doc,))
        return result
    monkeypatch.setattr(recall_service, 'read_learning_unit', stale_read)
    response = client.post(f'/api/documents/{doc}/learning-units/{units[0].id}/recall')
    assert response.status_code == 409 and response.json()['detail']['code'] == 'CONTENT_REVISION_SUPERSEDED'
    assert not rows('questions')


def test_wrong_or_completed_review_cannot_append_attempt(tmp_path):
    client, doc, unit, task, _ = setup(tmp_path)
    record = submit(client, task)
    review = client.post(f"/api/documents/{doc}/history/{record['attemptId']}/review", json={'idempotencyKey': 'start'}).json()
    url = f"/api/recall/questions/{task['questionId']}/answer"
    assert client.post(url, json={'answer': 'a', 'idempotencyKey': 'other', 'reviewTaskId': 'missing'}).status_code == 409
    result = submit(client, task, 'again', key='valid', review=review['reviewTaskId'])
    assert submit(client, task, 'again', key='valid', review=review['reviewTaskId']) == result
    assert client.post(url, json={'answer': 'third', 'idempotencyKey': 'new', 'reviewTaskId': review['reviewTaskId']}).status_code == 409
    assert len(rows('answer_attempts')) == 2 and len(rows('review_validation_attempts')) == 1
    assert client.get('/api/recall/reviews/missing').status_code == 404


def test_concurrent_generation_and_submission_are_idempotent(tmp_path):
    client, doc, unit, task, _ = setup(tmp_path, 'docx')
    db = database.get_default_database_path()
    with ThreadPoolExecutor(4) as pool:
        generated = list(pool.map(lambda _: create_recall(doc, unit.id, db_path=db), range(4)))
        attempts = list(pool.map(lambda _: submit_recall(task['questionId'], answer='one', action='answer',
                                idempotency_key='same', db_path=db), range(4)))
    assert all(g == task for g in generated)
    assert len({a['attemptId'] for a in attempts}) == 1
    assert len(rows('answer_attempts')) == 1


def test_existing_database_upgrade_preserves_legacy_review_history(tmp_path, monkeypatch):
    database.init_database(database.get_default_database_path())
    # Allow the historical scorer only for seeding an old task. No old regrade.
    task_id, question_id, _, original = _seed_awaiting_task(suffix='old')
    db = database.get_default_database_path()
    from app.services.review_validation_service import submit_review_validation
    # 升级保留测试显式种下冻结前 skip，API 仅重放已提交结果。
    from tests.legacy_review_fixtures import seed_unknown_validation
    seed_unknown_validation(db, task_id, answer='', key='old-skip', action='skip')
    historical_review = submit_review_validation(task_id, answer='', answer_payload={}, action='skip',
                                                idempotency_key='old-skip', db_path=db)
    assert historical_review.result == 'unknown'
    assert historical_review.replayed is True
    validation_before = rows('review_validation_attempts')
    with database.get_connection(db) as conn:
        conn.execute('PRAGMA foreign_keys = OFF')
        sql = conn.execute("SELECT sql FROM sqlite_master WHERE name='review_tasks'").fetchone()[0]
        conn.execute(sql.replace('CREATE TABLE review_tasks', 'CREATE TABLE old_review', 1).replace('weakness_item_id TEXT UNIQUE', 'weakness_item_id TEXT NOT NULL UNIQUE'))
        conn.execute('INSERT INTO old_review SELECT * FROM review_tasks')
        conn.execute('DROP TABLE review_tasks')
        conn.execute('ALTER TABLE old_review RENAME TO review_tasks')
    before = rows('review_tasks'), rows('questions'), rows('answer_attempts')
    database.init_database(db)
    database.init_database(db)
    assert (rows('review_tasks'), rows('questions'), rows('answer_attempts')) == before
    assert rows('review_validation_attempts') == validation_before
    with database.get_connection(db) as conn:
        assert not conn.execute('PRAGMA foreign_key_check').fetchall()
        assert not next(row['notnull'] for row in conn.execute('PRAGMA table_info(review_tasks)') if row['name'] == 'weakness_item_id')
    client = TestClient(app)
    fingerprint = db.read_bytes()
    old = client.get(f'/api/documents/doc-old/history/{original}').json()
    assert old['questionId'] == question_id and old['systemEvaluation']['result'] == 'wrong'
    assert old['referenceReading'] is None and old['limitations']
    assert db.read_bytes() == fingerprint


def test_ordinary_answer_api_is_also_isolated_for_source_bound_questions(tmp_path):
    client, doc, unit, task, _ = setup(tmp_path)
    raw = '  否定回答不会符合关键词评分\n\t  '
    response = client.post(f"/api/questions/{task['questionId']}/answer", json={'answerPayload': {'text': raw}})
    assert response.status_code == 200, response.text
    result = response.json()
    assert result['result'] == 'unknown' and result['observation']['scorerRan'] is False
    assert result['weaknessItemId'] is None
    record = client.get(f"/api/documents/{doc}/history/{result['attemptId']}").json()
    assert record['rawAnswer'] == raw and record['answerPayload'] == {'text': raw}
    assert rows('answer_attempts')[0]['user_answer'] == raw
    assert not rows('weakness_items')


def test_failure_rolls_back_attempt_and_review(tmp_path, monkeypatch):
    client, doc, unit, task, _ = setup(tmp_path)
    from app.services import recall_service
    monkeypatch.setattr(recall_service, '_detail', lambda *args: (_ for _ in ()).throw(RuntimeError('failure after attempt insert')))
    with pytest.raises(RuntimeError, match='failure after'):
        submit(client, task)
    assert not rows('answer_attempts') and not rows('recall_submissions')


def test_recall_review_records_pin_dual_shape_and_validation_semantics(tmp_path):
    client, doc, unit, task, _ = setup(tmp_path, 'md')
    record = submit(client, task)
    review = client.post(
        f"/api/documents/{doc}/history/{record['attemptId']}/review",
        json={'idempotencyKey': 'characterize-review'},
    ).json()

    created = rows('review_tasks')
    assert len(created) == 1
    task_row = created[0]
    assert task_row['id'] == review['reviewTaskId']
    assert task_row['weakness_item_id'] is None
    assert task_row['document_id'] == doc
    assert task_row['learning_unit_id'] == unit.id
    assert task_row['question_id'] == task['questionId']
    assert task_row['source_attempt_id'] == record['attemptId']
    assert task_row['action_type'] == 'review_learning_unit'
    assert task_row['status'] == 'in_progress'
    assert task_row['validation_count'] == 0
    assert task_row['validation_result'] is None
    assert task_row['created_at'] and task_row['started_at']

    again = submit(
        client, task, '再次复述', key='characterize-answer',
        review=review['reviewTaskId'],
    )
    completed = rows('review_tasks')[0]
    assert completed['status'] == 'awaiting_validation'
    assert completed['validation_attempt_id'] == again['attemptId']
    assert completed['validation_count'] == 1
    assert completed['validation_result'] == 'unknown'
    assert completed['action_completed_at'] and completed['validated_at']

    validations = rows('review_validation_attempts')
    assert len(validations) == 1
    assert validations[0]['answer_attempt_id'] == again['attemptId']
    assert validations[0]['review_task_id'] == review['reviewTaskId']
    assert validations[0]['idempotency_key'] == 'characterize-answer'
    assert validations[0]['result'] == 'unknown'
    assert validations[0]['request_fingerprint']
    assert not rows('weakness_items')


def test_recall_review_is_rejected_by_e2_validation(tmp_path):
    client, doc, _unit, task, _ = setup(tmp_path, 'md')
    record = submit(client, task)
    review = client.post(
        f"/api/documents/{doc}/history/{record['attemptId']}/review",
        json={'idempotencyKey': 'e2-reject'},
    ).json()

    with pytest.raises(ReviewValidationAssociationError):
        submit_review_validation(
            review['reviewTaskId'],
            answer='验证答案',
            answer_payload=None,
            idempotency_key='e2',
            db_path=database.get_default_database_path(),
        )

    assert rows('review_tasks')[0]['status'] == 'in_progress'
    assert len(rows('answer_attempts')) == 1

def test_recall_review_uses_stable_timestamp_sequence(tmp_path, monkeypatch):
    client, doc, _unit, task, _ = setup(tmp_path, 'md')
    record = submit(client, task)

    calls = []

    def fake_now():
        value = f'2026-01-01T00:00:{len(calls):02d}+00:00'
        calls.append(value)
        return value

    monkeypatch.setattr(recall_service, '_now', fake_now)
    review = client.post(
        f"/api/documents/{doc}/history/{record['attemptId']}/review",
        json={'idempotencyKey': 'timestamp-order'},
    ).json()
    task_row = rows('review_tasks')[0]
    assert task_row['created_at'] == calls[0]
    assert task_row['started_at'] == calls[1]

    submit(client, task, '再次复述', key='timestamp-order-answer', review=review['reviewTaskId'])
    completed = rows('review_tasks')[0]
    assert completed['action_completed_at'] == calls[3]
    assert completed['validated_at'] == calls[4]
    validation = rows('review_validation_attempts')[0]
    assert validation['created_at'] == calls[2]
    assert len(calls) == 5


def test_recall_review_failure_rolls_back_all_writes(tmp_path, monkeypatch):
    client, doc, _unit, task, _ = setup(tmp_path, 'md')
    record = submit(client, task)
    review = client.post(
        f"/api/documents/{doc}/history/{record['attemptId']}/review",
        json={'idempotencyKey': 'rollback'},
    ).json()

    def fail(*args, **kwargs):
        raise RuntimeError('failure after review writes')

    monkeypatch.setattr(recall_service, 'update_recall_review_task_completed', fail)
    with pytest.raises(RuntimeError, match='failure after review writes'):
        submit(client, task, '再次复述', key='rollback-answer', review=review['reviewTaskId'])

    assert not rows('review_validation_attempts')
    assert [row['idempotency_key'] for row in rows('recall_submissions')] == ['submit']
    task_row = rows('review_tasks')[0]
    assert task_row['status'] == 'in_progress'
    assert task_row['validation_count'] == 0
    assert len(rows('answer_attempts')) == 1


def test_recall_review_full_update_rolls_back_when_later_step_fails(tmp_path, monkeypatch):
    client, doc, _unit, task, _ = setup(tmp_path, 'md')
    record = submit(client, task)
    review = client.post(
        f"/api/documents/{doc}/history/{record['attemptId']}/review",
        json={'idempotencyKey': 'rollback-after-update'},
    ).json()

    def fail_detail(*args, **kwargs):
        raise RuntimeError('failure after review update')

    monkeypatch.setattr(recall_service, '_detail', fail_detail)
    with pytest.raises(RuntimeError, match='failure after review update'):
        submit(client, task, '再次复述', key='rollback-after-update-answer', review=review['reviewTaskId'])

    assert not rows('review_validation_attempts')
    assert [row['idempotency_key'] for row in rows('recall_submissions')] == ['submit']
    task_row = rows('review_tasks')[0]
    assert task_row['status'] == 'in_progress'
    assert task_row['validation_count'] == 0
    assert task_row['validation_attempt_id'] is None
    assert len(rows('answer_attempts')) == 1
