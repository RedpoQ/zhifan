"""Minimal SYNTHETIC_REGRESSION cases, not real accident/AI acceptance assets."""
from pathlib import Path
import json

import pytest

from app.storage import database
from tests.test_review_validation import _api_database, _seed_awaiting_task, client

from app.services.document_parsers import parse_markdown
from app.services.learning_unit_service import _extract_key_points, _extract_difficulties


def test_g02_derived_identifiers_and_conditions_are_complete():
    text = '注意按照教程中的完整流程调用 matplotlib.pyplot 并将图像保存到 lesson_chart.png，仅在配置正确时使用。'
    for extract in (_extract_key_points, _extract_difficulties):
        points = extract(text)
        assert any('matplotlib.pyplot' in point and 'lesson_chart.png' in point for point in points)
    long = '注意' + '完整流程与参数检查' * 20 + '，仅在配置正确时使用。'
    for extract in (_extract_key_points, _extract_difficulties):
        assert any('仅在配置正确时使用' in point for point in extract(long))


def test_g03_markdown_image_target_is_readable(tmp_path: Path):
    path = tmp_path / 'image.md'
    path.write_text('# 文件定位\n\n请检查 ![训练图示](lesson_chart.png) 对应的文件。\n', encoding='utf-8', newline="\n")
    parsed = parse_markdown(path)
    assert 'lesson_chart.png' in parsed.pages[0].text
    assert any('lesson_chart.png' in block.text for block in parsed.blocks)


def _row(table, identity):
    with database.get_connection(database.get_default_database_path()) as conn:
        return dict(conn.execute(f'SELECT * FROM {table} WHERE id=?', (identity,)).fetchone())


@pytest.mark.parametrize('kind,mode', [
    ('concept_recall', 'text'), ('understanding', 'text'), ('application', 'text'),
    ('single_choice', 'single_choice'), ('multiple_choice', 'multiple_choice'),
    ('evidence_tracing', 'evidence_tracing'),
])
@pytest.mark.parametrize('case', ['exact', 'negation', 'paraphrase', 'partial', 'unscorable', 'skip', 'empty', 'payload'])
@pytest.mark.parametrize('review', [False, True])
def test_legacy_open_api_and_review_abstain_without_mutating_history(kind, mode, case, review):
    reference = '主动回忆要求学习者在没有提示的情况下尝试提取知识。需要在回答之后核对资料。'
    task, question, weakness, original = _seed_awaiting_task(
        suffix='legacy-open', question_type=kind, answer=reference,
    )
    with database.get_connection(database.get_default_database_path()) as conn:
        conn.execute('UPDATE questions SET interaction_mode=? WHERE id=?', (mode, question))
        conn.commit()
    saved_question = _row('questions', question)
    saved_original = _row('answer_attempts', original)
    saved_weakness = _row('weakness_items', weakness)
    saved_document = _row('documents', 'doc-legacy-open')
    saved_task = _row('review_tasks', task)
    raw = {
        'exact': reference,
        'negation': '“' + reference + '”这一说法并不成立。',
        'paraphrase': '先遮住材料凭记忆写出所学内容，再打开资料检查遗漏。',
        'partial': '主动回忆要求学习者在没有提示的情况下尝试提取知识',
        'unscorable': '我不确定', 'skip': '', 'empty': '  \n\t',
        'payload': '  ' + reference + '\n',
    }[case]
    body = {'answer': raw, 'idempotencyKey': 'legacy-new'}
    if case == 'payload':
        body.update(answer='original transport fallback', answerPayload={'text': raw})
    elif case == 'skip':
        body = {'action': 'skip', 'idempotencyKey': 'legacy-new'}
    url = f'/api/review-tasks/{task}/validate' if review else f'/api/questions/{question}/answer'
    response = client.post(url, json=body)
    if review:
        # R1-005 phase 1: a WeaknessItem-backed task is history. The validation
        # endpoint still exists for the recall shape, but this task's write is
        # refused, and the refusal must leave every stored row untouched.
        assert response.status_code == 409
        assert response.json()['detail']['code'] == 'LEGACY_WEAKNESS_READ_ONLY'
        assert _row('review_tasks', task) == saved_task
        assert _row('questions', question) == saved_question
        assert _row('answer_attempts', original) == saved_original
        assert _row('weakness_items', weakness) == saved_weakness
        assert _row('documents', 'doc-legacy-open') == saved_document
        return
    assert response.status_code == (422 if case == 'empty' else 200)
    if case != 'empty':
        result = response.json()
        assert result['result'] == 'unknown'
        assert result['missingPoints'] == [] and result['errorReason'] == ''
        assert result['observation']['scorerRan'] is False
        assert result['observation']['criterionApplicable'] is False
        assert result['observation']['performanceResult'] is None
        assert result['observation']['observationKind'] == ('skip' if case == 'skip' else 'unknown')
        attempt = _row('answer_attempts', result['attemptId'])
        assert attempt['user_answer'] == raw
        assert json.loads(attempt['evaluation_json']) == {}
        context = json.loads(attempt['observation_context_json'])
        assert context['rawSubmission']['answer'] == body.get('answer', '')
        assert context['rawSubmission']['answerPayload'] == body.get('answerPayload', {})
        assert result['weaknessItemId'] is None
        assert _row('review_tasks', task) == saved_task
    else:
        assert _row('review_tasks', task) == saved_task
    assert _row('questions', question) == saved_question  # includes immutable Snapshot/revision
    assert _row('answer_attempts', original) == saved_original  # no historical regrade
    assert _row('weakness_items', weakness) == saved_weakness
    assert _row('documents', 'doc-legacy-open') == saved_document
    with database.get_connection(database.get_default_database_path()) as conn:
        assert conn.execute('SELECT COUNT(*) FROM weakness_items').fetchone()[0] == 1
        assert conn.execute('SELECT COUNT(*) FROM answer_attempts').fetchone()[0] == (1 if case == 'empty' else 2)


@pytest.mark.parametrize('review', [False, True])
@pytest.mark.parametrize('answer,expected', [('正确', 'correct'), ('错误', 'wrong')])
def test_existing_closed_binary_contract_is_preserved(review, answer, expected):
    task, question, weakness, original = _seed_awaiting_task(
        suffix='closed', question_type='judgment', answer='正确',
        stem='命题：核心概念是用于组织学习材料的理论框架。请只输入“正确”或“错误”。',
    )
    old = _row('answer_attempts', original)
    snapshot = _row('questions', question)
    url = f'/api/review-tasks/{task}/validate' if review else f'/api/questions/{question}/answer'
    response = client.post(url, json={'answer': answer, 'idempotencyKey': 'closed-new'})
    if review:
        # R1-005 phase 1: the frozen task refuses the write before any Attempt,
        # WeaknessItem or task column changes.
        assert response.status_code == 409
        assert response.json()['detail']['code'] == 'LEGACY_WEAKNESS_READ_ONLY'
        assert _row('questions', question) == snapshot
        assert _row('answer_attempts', original) == old
        return
    result = response.json()
    assert result['result'] == expected
    assert result['observation']['observationKind'] == 'performance'
    assert result['observation']['criterionApplicable'] is True
    assert result['observation']['scorerRan'] is True
    assert _row('questions', question) == snapshot
    assert _row('answer_attempts', original) == old
