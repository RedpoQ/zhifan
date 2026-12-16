"""Observation facts must not turn non-performance into remediation."""
import json
import random

import pytest

from tests.legacy_review_fixtures import snapshot, seed_validation
from app.services import answer_service
from app.storage import database, init_database, insert_answer_attempt, list_answer_attempts
from app.storage.history import upgrade_observation_context, learner_observation
from tests.test_review_validation import _api_database, _seed_awaiting_task, _seed_unanswered_question, client


def _row(table, row_id):
    with database.get_connection(database.get_default_database_path()) as conn:
        return dict(conn.execute(f"SELECT * FROM {table} WHERE id = ?", (row_id,)).fetchone())


def _context(attempt_id):
    return json.loads(_row('answer_attempts', attempt_id)['observation_context_json'])


@pytest.mark.parametrize(
    'submissions, expected_results, expected_kinds, expected_reasons',
    [
        (
            [{'answer': '完全错误'}, {'action': 'skip'}],
            ['wrong', 'unknown'], ['performance', 'skip'],
            ['retry_wrong', 'retry_unobserved'],
        ),
        (
            [{'action': 'skip'}, {'answer': '正确'}],
            ['unknown', 'correct'], ['skip', 'performance'],
            ['retry_unobserved', 'completed_review'],
        ),
    ],
    ids=['wrong-then-skip', 'skip-then-correct'],
)
def test_same_second_latest_observation_uses_submission_order(
    submissions, expected_results, expected_kinds, expected_reasons, monkeypatch,
):
    _, question = _seed_unanswered_question(suffix='same-second')
    unit = _row('questions', question)['learning_unit_id']
    timestamp = '2026-10-05T00:00:00+00:00'
    # Make UUID-style lexical ordering disagree with actual submission order.
    attempt_ids = ['attempt-ffffffffffff', 'attempt-000000000000']
    pending_ids = iter(attempt_ids)
    original_submit = answer_service.submit_answer_in_connection

    def submit_at_fixed_time(*args, **kwargs):
        return original_submit(
            *args, **kwargs, timestamp=timestamp, attempt_id=next(pending_ids),
        )

    monkeypatch.setattr(answer_service, 'submit_answer_in_connection', submit_at_fixed_time)
    for index, body in enumerate(submissions):
        response = client.post(f'/api/questions/{question}/answer', json=body)
        assert response.status_code == 200
        submitted = response.json()
        assert submitted['attemptId'] == attempt_ids[index]
        assert submitted['result'] == expected_results[index]
        assert submitted['observation']['observationKind'] == expected_kinds[index]
        selected = client.get(f'/api/learning-units/{unit}/practice/next')
        assert selected.status_code == 200
        assert selected.json()['question']['id'] == question
        assert selected.json()['selectionReason'] == expected_reasons[index]
        assert selected.json()['answeredCount'] == 1

    db_path = database.get_default_database_path()
    with database.get_connection(db_path) as conn:
        attempts = [dict(row) for row in list_answer_attempts(conn, question)]
    assert [row['id'] for row in attempts] == attempt_ids[::-1]
    assert [row['created_at'] for row in attempts] == [timestamp, timestamp]
    assert attempts[0]['result'] == expected_results[-1]
    assert json.loads(attempts[0]['observation_context_json'])['observationKind'] == expected_kinds[-1]

    # Reinitializing and reconnecting must retain the facts and their ordering.
    init_database(db_path)
    with database.get_connection(db_path) as conn:
        assert [dict(row) for row in list_answer_attempts(conn, question)] == attempts
    assert client.get(f'/api/learning-units/{unit}/practice/next').json()['selectionReason'] == expected_reasons[-1]


@pytest.mark.parametrize('answer', ['', '  \n\t', None])
@pytest.mark.parametrize('review', [False, True])
def test_blank_rejected_without_scorer_or_attempt(answer, review, monkeypatch):
    task, question, weakness, _ = _seed_awaiting_task(suffix='blank')
    before = _row('weakness_items', weakness)
    monkeypatch.setattr(answer_service, '_judge_persisted_text_answer', lambda **kwargs: pytest.fail('scorer ran'))
    path = f'/api/review-tasks/{task}/validate' if review else f'/api/questions/{question}/answer'
    # 冻结检查先于评分；普通空白仍为 422，历史 weakness 验证为 409。
    frozen = snapshot(database.get_default_database_path())
    response = client.post(path, json={'answer': answer, 'idempotencyKey': 'blank-key-001'})
    assert response.status_code == (409 if review else 422)
    if review:
        assert response.json()['detail']['code'] == 'LEGACY_WEAKNESS_READ_ONLY'
    assert snapshot(database.get_default_database_path()) == frozen
    assert _row('weakness_items', weakness) == before
    with database.get_connection(database.get_default_database_path()) as conn:
        assert conn.execute('SELECT COUNT(*) FROM answer_attempts').fetchone()[0] == 1


@pytest.mark.parametrize('review', [False, True])
def test_skip_is_persisted_without_scorer_or_weakness_mutation(review, monkeypatch):
    task, question, weakness, original = _seed_awaiting_task(suffix='skip')
    before = _row('weakness_items', weakness)
    monkeypatch.setattr(answer_service, '_judge_persisted_text_answer', lambda **kwargs: pytest.fail('scorer ran'))
    path = f'/api/review-tasks/{task}/validate' if review else f'/api/questions/{question}/answer'
    body = {'action': 'skip', 'idempotencyKey': 'skip-key-001'}
    # 新 skip 验证也拒绝；幂等重放只读取显式种下的历史 skip。
    frozen = snapshot(database.get_default_database_path())
    if review:
        rejected = client.post(path, json=body)
        assert rejected.status_code == 409
        assert rejected.json()['detail']['code'] == 'LEGACY_WEAKNESS_READ_ONLY'
        assert snapshot(database.get_default_database_path()) == frozen
        context = {'formatVersion': 2, 'provenance': 'review_validation_api',
                   'observationKind': 'skip', 'scorerRan': False, 'criterionApplicable': False,
                   'performanceResult': None, 'rawSubmission': {'action': 'skip'},
                   'evaluationCriterion': 'not_applicable'}
        seed_validation(database.get_default_database_path(), task, answer='', key=body['idempotencyKey'], result='unknown', action='skip', context=context)
        frozen = snapshot(database.get_default_database_path())
    response = client.post(path, json=body)
    assert response.status_code == 200
    result = response.json()
    assert result['result'] == 'unknown'  # compatibility sentinel
    assert result['missingPoints'] == [] and result['errorReason'] == ''
    assert result['observation']['performanceResult'] is None
    assert result['observation']['observationKind'] == 'skip'
    assert result['observation']['scorerRan'] is False
    assert result['observation']['criterionApplicable'] is False
    context = _context(result['attemptId'])
    assert context['rawSubmission']['action'] == 'skip'
    assert context['evaluationCriterion'] == 'not_applicable'
    assert _row('answer_attempts', result['attemptId'])['evaluation_json'] == '{}'
    assert _row('weakness_items', weakness) == before
    assert _row('review_tasks', task)['source_attempt_id'] == original
    if review:
        assert result['taskStatus'] == 'awaiting_validation'
        replay = client.post(path, json=body).json()
        assert replay['replayed'] and replay['attemptId'] == result['attemptId']
        assert replay['taskStatus'] == 'awaiting_validation'
        assert client.post(path, json={**body, 'action': 'answer', 'answer': '回答'}).status_code == 409
        assert _row('review_tasks', task)['validation_count'] == 1
        assert snapshot(database.get_default_database_path()) == frozen


@pytest.mark.parametrize('answer', ['我不会', '不知道', 'idk', '不确定'])
def test_free_text_is_not_self_report(answer):
    _, question = _seed_unanswered_question(suffix='text')
    response = client.post(f'/api/questions/{question}/answer', json={'answer': answer})
    assert response.status_code == 200
    assert response.json()['observation']['observationKind'] == 'performance'
    assert response.json()['observation']['scorerRan'] is True
    assert _context(response.json()['attemptId'])['rawSubmission']['answer'] == answer


def test_performance_and_safe_metadata():
    _, question = _seed_unanswered_question(suffix='performance')
    response = client.post(f'/api/questions/{question}/answer', json={'answer': '正确'})
    body = response.json()
    assert body['result'] == 'correct'
    assert body['observation']['performanceResult'] == 'correct'
    assert body['observation']['criterionApplicable'] is True
    assert set(body['observation']) == {'observationKind', 'instrumentSnapshotId', 'criterionApplicable', 'scorerRan', 'performanceResult', 'provenance', 'legacyReconstruction', 'hintState'}
    assert 'rubric' not in body['evaluation'] and 'expectedAnswers' not in body['evaluation']


def test_unknown_does_not_overwrite_failure_and_replays():
    task, question, weakness, original = _seed_awaiting_task(suffix='unknown', answer='abc', question_type='concept_recall', stem='请说明核心概念')
    before = _row('weakness_items', weakness)
    body = {'answer': 'nonempty', 'idempotencyKey': 'unknown-key-001'}
    path = f'/api/review-tasks/{task}/validate'
    # 新的未知验证不再写证据；冻结前 unknown 仍可同键重放。
    frozen = snapshot(database.get_default_database_path())
    rejected = client.post(path, json=body)
    assert rejected.status_code == 409
    assert rejected.json()['detail']['code'] == 'LEGACY_WEAKNESS_READ_ONLY'
    assert snapshot(database.get_default_database_path()) == frozen
    seed_validation(database.get_default_database_path(), task, answer=body['answer'], key=body['idempotencyKey'], result='unknown', context={'formatVersion': 2, 'provenance': 'review_validation_api', 'observationKind': 'unknown', 'scorerRan': False, 'criterionApplicable': False, 'performanceResult': None})
    frozen = snapshot(database.get_default_database_path())
    response = client.post(path, json=body).json()
    assert response['observation']['observationKind'] == 'unknown'
    assert response['observation']['scorerRan'] is False
    assert response['observation']['performanceResult'] is None
    assert response['taskStatus'] == 'awaiting_validation'
    assert response['missingPoints'] == [] and response['errorReason'] == ''
    assert _row('weakness_items', weakness) == before
    assert _row('review_tasks', task)['source_attempt_id'] == original
    replay = client.post(path, json=body).json()
    assert replay['replayed'] and replay['attemptId'] == response['attemptId']
    assert replay['observation'] == response['observation']
    assert replay['taskStatus'] == 'awaiting_validation'
    assert snapshot(database.get_default_database_path()) == frozen


@pytest.mark.parametrize('kind', ['unknown', 'answer_submission'])
def test_legacy_reader_preserves_persisted_context_bytes_and_is_repeatable(kind):
    _, question = _seed_unanswered_question(suffix='legacy')
    response = client.post(f'/api/questions/{question}/answer', json={'answer': '我不会'}).json()
    attempt = response['attemptId']
    context = _context(attempt)
    context['formatVersion'] = 1
    context['observationKind'] = kind
    for field in ('criterionApplicable', 'scorerRan', 'performanceResult', 'provenance'):
        context.pop(field)
    with database.get_connection(database.get_default_database_path()) as conn:
        conn.execute('UPDATE answer_attempts SET observation_context_json = ? WHERE id = ?', (json.dumps(context), attempt))
        conn.commit()
    before = _row('answer_attempts', attempt)
    init_database(database.get_default_database_path())
    upgraded = _row('answer_attempts', attempt)
    assert before == upgraded
    new_context = upgrade_observation_context(_context(attempt))
    assert new_context['observationKind'] == 'unknown'
    assert new_context['performanceResult'] is None
    assert new_context['rawSubmission'] == context['rawSubmission']
    assert learner_observation(_context(attempt))['observationKind'] == 'unknown'
    init_database(database.get_default_database_path())
    assert _row('answer_attempts', attempt) == upgraded


def test_skip_payload_conflict_and_unavailable_self_report_rejected():
    _, question = _seed_unanswered_question(suffix='invalid')
    for body in ({'action': 'skip', 'answer': '文本'}, {'action': 'skip', 'answerPayload': {'text': ''}}, {'action': 'self_report'}):
        assert client.post(f'/api/questions/{question}/answer', json=body).status_code == 422


def test_skip_unanswered_question_does_not_create_weakness():
    _, question = _seed_unanswered_question(suffix='no-weakness')
    body = client.post(f'/api/questions/{question}/answer', json={'action': 'skip'}).json()
    assert body['observation']['observationKind'] == 'skip'
    assert body['weaknessItemId'] is None
    with database.get_connection(database.get_default_database_path()) as conn:
        assert conn.execute('SELECT COUNT(*) FROM weakness_items').fetchone()[0] == 0


def _counts():
    with database.get_connection(database.get_default_database_path()) as conn:
        return {
            table: conn.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0]
            for table in ('weakness_items', 'fsrs_cards', 'fsrs_review_history',
                          'release_review_attempts')
        }


def test_declaring_not_knowing_is_a_distinct_honest_observation():
    """声明不会是一种诚实结果，既不是答题也不是失败，更不冒充掌握。"""
    _, question = _seed_unanswered_question(suffix='declared')
    before = _counts()
    response = client.post(
        f'/api/questions/{question}/answer', json={'action': 'unknown_declared'}
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body['result'] == 'unknown'
    assert body['observation']['observationKind'] == 'unknown_declared'
    assert body['observation']['scorerRan'] is False
    assert body['observation']['criterionApplicable'] is False
    assert body['observation']['performanceResult'] is None
    assert body['weaknessItemId'] is None
    context = _context(body['attemptId'])
    assert context['rawSubmission']['action'] == 'unknown_declared'
    assert context['evaluationCriterion'] == 'not_applicable'
    assert _counts() == before


def test_declared_and_skipped_records_read_with_their_own_activity():
    """声明不会与跳过各自保留自己的动作与语义，可区分且都不算掌握。"""
    declarations = {}
    for suffix, action in (('declared-record', 'unknown_declared'), ('skipped-record', 'skip')):
        document, question = _seed_unanswered_question(suffix=suffix)
        attempt = client.post(
            f'/api/questions/{question}/answer', json={'action': action}
        ).json()['attemptId']
        record = client.get(f'/api/documents/{document}/history/{attempt}')
        assert record.status_code == 200, record.text
        declarations[action] = record.json()
    declared, skipped = declarations['unknown_declared'], declarations['skip']
    assert (declared['activity'], declared['observationKind']) == ('unknown_declared', 'unknown_declared')
    assert (skipped['activity'], skipped['observationKind']) == ('skip', 'skip')
    assert declared['observationKind'] != skipped['observationKind']
    for record in (declared, skipped):
        assert record['systemEvaluation']['result'] == 'unknown'
        assert record['systemEvaluation']['scorerRan'] is False
        assert record['rawAnswer'] == ''


def test_declared_action_carries_no_answer_and_its_own_fingerprint():
    """一条声明不自带回答，并与同一题上的作答/跳过是不同提交。"""
    _, question = _seed_unanswered_question(suffix='declared-payload')
    for body in ({'action': 'unknown_declared', 'answer': '文本'},
                 {'action': 'unknown_declared', 'answerPayload': {'text': ''}}):
        assert client.post(f'/api/questions/{question}/answer', json=body).status_code == 422
    key = 'declared-vs-answered'
    declared = client.post(
        f'/api/questions/{question}/answer', json={'action': 'unknown_declared', 'idempotencyKey': key}
    )
    assert declared.status_code == 200, declared.text
    answered = client.post(
        f'/api/questions/{question}/answer', json={'answer': '正确', 'idempotencyKey': key}
    )
    assert answered.status_code == 409
    assert answered.json()['detail']['code'] == 'IDEMPOTENCY_CONFLICT'


def test_skip_then_performance_and_old_replay_preserves_current_task():
    task, _, weakness, _ = _seed_awaiting_task(suffix='skip-then-answer')
    route = f'/api/review-tasks/{task}/validate'
    skip_body = {'action': 'skip', 'idempotencyKey': 'skip-before-performance'}
    # 跨轮次只读重放以两条冻结前事实为前提，不能再通过验证 API 写入。
    seed_validation(database.get_default_database_path(), task, answer='', key=skip_body['idempotencyKey'], result='unknown', action='skip', context={'formatVersion': 2, 'provenance': 'review_validation_api', 'observationKind': 'skip'})
    skipped = client.post(route, json=skip_body).json()
    seed_validation(database.get_default_database_path(), task, key='performance-after-skip')
    performance = client.post(route, json={
        'answer': '正确', 'idempotencyKey': 'performance-after-skip',
    }).json()
    assert performance['result'] == 'correct' and performance['taskStatus'] == 'validated'
    before_task = _row('review_tasks', task)
    before_weakness = _row('weakness_items', weakness)
    replay = client.post(route, json=skip_body).json()
    assert replay['attemptId'] == skipped['attemptId'] and replay['replayed']
    assert replay['taskStatus'] == 'awaiting_validation'
    assert _row('review_tasks', task) == before_task
    assert _row('weakness_items', weakness) == before_weakness


def test_unknown_ordinary_submission_does_not_reopen_validated_task():
    task, question, weakness, _ = _seed_awaiting_task(suffix='unknown-after-validated', answer='abc', question_type='concept_recall', stem='请说明核心概念')
    # Persist an old validation fact; the current open scorer must not recreate it.
    with database.get_connection(database.get_default_database_path()) as conn:
        conn.execute("UPDATE review_tasks SET status='validated' WHERE id=?", (task,))
        conn.execute("UPDATE weakness_items SET review_status='validated' WHERE id=?", (weakness,))
        conn.commit()
    before_task = _row('review_tasks', task)
    before_weakness = _row('weakness_items', weakness)
    unknown = client.post(f'/api/questions/{question}/answer', json={'answer': 'nonempty'}).json()
    assert unknown['observation']['observationKind'] == 'unknown'
    assert unknown['weaknessItemId'] is None
    assert _row('review_tasks', task) == before_task
    assert _row('weakness_items', weakness) == before_weakness



PROPERTY_SEED = 20261211

TIMESTAMPS = (
    "2026-10-05T00:00:00+00:00",
    "2026-10-05T00:00:01+00:00",
    "2026-10-05T00:00:02+00:00",
)


def _fail(property_name: str, case: object) -> None:
    raise AssertionError(
        f"property {property_name} violated · seed={PROPERTY_SEED} · case={case!r}"
    )


def _attempt_cases(count: int = 6) -> list[dict]:
    """Random UUID-shaped ids, insertion order, and a timestamp per attempt."""

    rng = random.Random(PROPERTY_SEED)
    cases = []
    for case_index in range(1, count + 1):
        size = rng.randint(3, 9)
        ids = [f"attempt-{rng.getrandbits(128):032x}" for _ in range(size)]
        if ids == sorted(ids):
            ids[0], ids[-1] = ids[-1], ids[0]
        stamps = [TIMESTAMPS[0]] * size
        for index in rng.sample(range(size), rng.randint(0, min(2, size))):
            stamps[index] = rng.choice(TIMESTAMPS[1:])
        cases.append({"caseIndex": case_index, "ids": ids, "stamps": stamps})
    return cases


def test_latest_attempt_is_the_last_inserted_at_equal_timestamps() -> None:
    """Repeated reads agree, and a later insert always reads as the latest."""

    for case in _attempt_cases():
        ids, stamps = case["ids"], case["stamps"]
        _, question = _seed_unanswered_question(suffix=f"latest-{case['caseIndex']}")
        db_path = database.get_default_database_path()
        with database.get_connection(db_path) as conn:
            for attempt_id, stamp in zip(ids, stamps):
                insert_answer_attempt(
                    conn,
                    id=attempt_id,
                    question_id=question,
                    user_answer="正确",
                    result="correct",
                    missing_points_json="[]",
                    error_reason="",
                    source_refs_json="[]",
                    created_at=stamp,
                )
            conn.commit()

            expected = [
                attempt_id
                for _, _, attempt_id in sorted(
                    zip(stamps, range(len(ids)), ids), reverse=True
                )
            ]
            first = [row["id"] for row in list_answer_attempts(conn, question)]
            second = [row["id"] for row in list_answer_attempts(conn, question)]
            if first != expected:
                _fail(
                    "newest first, ties by latest insert",
                    {**case, "expected": expected, "actual": first},
                )
            if second != first:
                _fail("repeated reads are stable", {**case, "first": first, "second": second})
            newest_stamp = max(stamps)
            last_of_newest = max(index for index, stamp in enumerate(stamps) if stamp == newest_stamp)
            if first[0] != ids[last_of_newest]:
                _fail(
                    "the latest attempt is the last inserted row of that second",
                    {**case, "first": first[0], "expected": ids[last_of_newest]},
                )

        init_database(db_path)
        with database.get_connection(db_path) as conn:
            if [row["id"] for row in list_answer_attempts(conn, question)] != first:
                _fail("order survives a database reinit", case)
