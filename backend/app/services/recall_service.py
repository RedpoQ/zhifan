"""Source-bound self-retelling, subjective self-checks and read-only history.

No model client, semantic scorer, mastery update or WeaknessItem creation.
"""
from __future__ import annotations

import hashlib
import json
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from app.models.instrument_snapshot import read_instrument_snapshot
from app.services.answer_review_service import attempt_review_projection_in_connection
from app.services.answer_service import submit_answer_in_connection
from app.services.document_reading import read_learning_unit
from app.services.hint_state_projection import attempt_context_hint_state
from app.services.release_projection_service import (
    read_due_review_card,
    record_due_recall_in_connection,
    review_card_eligible_in_connection,
)
from app.storage import (
    connection,
    insert_question,
    insert_recall_review_task,
    insert_recall_review_validation_attempt,
    readonly_connection,
    update_recall_review_task_completed,
)
from app.storage.history import (
    is_self_checked_task,
    is_source_bound_recall,
    list_attempt_summaries,
    require_revision,
)
from app.storage.repositories import get_learning_unit

PATH = 'source_bound_recall_v1'
DUE_RECALL_PROVENANCE = 'due_source_bound_recall'
PROMPT = '不看原文，用自己的话复述刚阅读的内容：你记得哪些要点、条件或步骤？这是来源绑定的自主复述练习，系统不判断语义正确性。'
ASSESSMENTS = {'MATCHES_REFERENCE', 'PARTIALLY_MATCHES', 'DOES_NOT_MATCH', 'UNSURE'}


class RecallError(ValueError):
    def __init__(self, code: str, message: str, status: int = 409):
        self.code, self.status = code, status
        super().__init__(message)


@dataclass(frozen=True)
class DueRecallCard:
    card_id: str
    due_at: str

    def require_eligible(self, conn, unit_id: str, *, now: datetime | None = None) -> None:
        if not review_card_eligible_in_connection(
            conn, self.card_id, unit_id, expected_due_at=self.due_at, now=now,
        ):
            raise RecallError('REVIEW_CARD_MISMATCH', '这张到期卡已变更，请返回今日学习台。')

    def submission_context(self) -> dict[str, str]:
        return {'reviewCardId': self.card_id, 'expectedReviewDueAt': self.due_at}


def _now():
    return datetime.now(UTC).isoformat()


def _json(value, default):
    try:
        return json.loads(value) if value else default
    except (ValueError, TypeError):
        return default


@contextmanager
def readonly(db_path):
    with readonly_connection(db_path) as conn:
        conn.execute('BEGIN')
        yield conn


def _question(conn, question_id):
    question = conn.execute('SELECT * FROM questions WHERE id = ?', (question_id,)).fetchone()
    if question is None:
        raise RecallError('QUESTION_NOT_FOUND', '回忆任务不存在。', 404)
    if not is_self_checked_task(question):
        raise RecallError('NOT_SOURCE_BOUND_RECALL', '此任务不属于来源绑定自主回忆路径。')
    return question


def delivery(question):
    snapshot = read_instrument_snapshot(question['instrument_snapshot_json'])
    generation = snapshot.mapping('generation')
    payload = snapshot.mapping('delivery')
    data = snapshot.data
    if (
        snapshot.state != 'ok'
        or any(
            key not in data
            for key in ('learningUnitId', 'documentId', 'contentRevisionId', 'id')
        )
        or not isinstance(generation.get('path'), str) or not generation['path']
        or not isinstance(payload.get('stem'), str) or not payload['stem'].strip()
    ):
        raise RecallError('RECALL_SNAPSHOT_UNAVAILABLE', '回忆任务的冻结快照不可用，请重新建立回忆任务。')
    provenance = {
        k: v for k, v in generation.items() if k not in {'path', 'version'}
    }
    return {'questionId': question['id'], 'learningUnitId': data['learningUnitId'],
            'documentId': data['documentId'],
            'contentRevisionId': data['contentRevisionId'],
            'instrumentSnapshotId': data['id'], 'generationPath': generation['path'],
            'generationProvenance': provenance,
            'stem': payload['stem'], 'interactionMode': 'text'}


def get_recall(question_id, *, db_path):
    with readonly(db_path) as conn:
        return delivery(_question(conn, question_id))


def get_recall_review(review_task_id, *, db_path):
    with readonly(db_path) as conn:
        task = conn.execute('SELECT * FROM review_tasks WHERE id = ?', (review_task_id,)).fetchone()
        if task is None or task['weakness_item_id'] is not None:
            raise RecallError('INVALID_REVIEW', '自主回忆复习不存在。', 404)
        question = _question(conn, task['question_id'])
        info = delivery(question)
        if (task['document_id'] != info['documentId'] or task['learning_unit_id'] != info['learningUnitId']
                or task['status'] not in {'in_progress', 'awaiting_validation'}):
            raise RecallError('INVALID_REVIEW', '复习关联或状态不匹配。')
        return {'reviewTaskId': review_task_id, 'status': task['status'],
                'attemptId': task['validation_attempt_id'], 'question': info}


def create_due_recall(card: DueRecallCard, *, db_path):
    due = read_due_review_card(card.card_id, db_path=db_path)
    if due is None or due.due_at != card.due_at:
        raise RecallError('REVIEW_CARD_MISMATCH', '这张到期卡已变更，请返回今日学习台。')
    with readonly(db_path) as conn:
        unit = get_learning_unit(conn, due.learning_unit_id)
        if unit is None:
            raise RecallError('LEARNING_UNIT_NOT_FOUND', '学习单元不存在。', 404)
        document_id = unit['document_id']
    return create_recall(document_id, due.learning_unit_id, db_path=db_path, due_card=card)


def create_recall(document_id, unit_id, *, db_path, due_card: DueRecallCard | None = None):
    reading = read_learning_unit(document_id, unit_id, db_path=db_path)
    if reading['status'] not in {'RESOLVED', 'PAGE_SCOPE'} or not any(b['text'].strip() for b in reading['blocks']):
        raise RecallError('NO_RELIABLE_TASK', '无法建立可靠来源的回忆任务；请检查资料来源。', 422)
    for block in reading['blocks']:
        block.setdefault('number', None)  # Match the public reading response shape.
    with connection(Path(db_path)) as conn:
        conn.execute('BEGIN IMMEDIATE')
        require_revision(conn, document_id, reading['contentRevisionId'])
        if due_card is not None:
            due_card.require_eligible(conn, unit_id)
        for row in conn.execute('SELECT * FROM questions WHERE learning_unit_id = ?', (unit_id,)):
            if is_source_bound_recall(row):
                return delivery(row)
        unit = conn.execute('SELECT * FROM learning_units WHERE id = ? AND document_id = ?', (unit_id, document_id)).fetchone()
        refs = _json(unit['source_refs_json'], [])
        question_id = 'recall-' + uuid.uuid4().hex
        # The criterion explicitly marks that this is not a correctness rubric.
        insert_question(conn, id=question_id, learning_unit_id=unit_id, type='short_answer',
                        stem=PROMPT, answer='\n\n'.join(b['text'] for b in reading['blocks']),
                        explanation='', source_refs_json=json.dumps(refs, ensure_ascii=False),
                        difficulty=None, created_at=_now(), generation_path=PATH,
                        evaluation_json=json.dumps({'identity': PATH, 'referenceReading': reading,
                                                    'semanticEvaluation': 'unavailable'}, ensure_ascii=False))
        row = _question(conn, question_id)
        conn.commit()
        return delivery(row)


def _detail(conn, attempt_id, document_id):
    row = conn.execute('''SELECT a.*, q.instrument_snapshot_json, q.stem, q.learning_unit_id,
                         lu.document_id, lu.content_revision_id
                         FROM answer_attempts a JOIN questions q ON q.id = a.question_id
                         JOIN learning_units lu ON lu.id = q.learning_unit_id
                         WHERE a.id = ? AND lu.document_id = ?''', (attempt_id, document_id)).fetchone()
    if row is None:
        raise RecallError('ATTEMPT_NOT_FOUND', '学习记录不存在。', 404)
    snapshot_read = read_instrument_snapshot(row['instrument_snapshot_json'])
    snapshot = snapshot_read.data if snapshot_read.ok else {}
    context = _json(row['observation_context_json'], {})
    raw = context.get('rawSubmission', {})
    payload = raw.get('answerPayload', _json(row['answer_payload_json'], {}))
    answer = payload.get('text', raw.get('answer', row['user_answer']))
    checks = [dict(r) for r in conn.execute('''SELECT id, self_assessment AS selfAssessment,
              self_checked_at AS selfCheckedAt FROM attempt_self_assessments
              WHERE attempt_id = ? ORDER BY id''', (attempt_id,))]
    review = conn.execute('SELECT review_task_id FROM review_validation_attempts WHERE answer_attempt_id = ?', (attempt_id,)).fetchone()
    source = conn.execute('SELECT source_attempt_id FROM review_tasks WHERE id = ?', (review[0],)).fetchone() if review else None
    reference = snapshot_read.mapping('evaluationCriterion').get('referenceReading')
    raw_limitations = snapshot.get('limitations', [])
    limitations = list(raw_limitations) if isinstance(raw_limitations, list) else []
    if not snapshot or snapshot.get('legacyReconstruction'):
        limitations.append('历史记录 / 来源信息不完整；未使用当前版本补齐。')
    if not reference:
        limitations.append('此旧任务没有完整阅读快照；仅显示当时保留的参考与来源。')
    delivery_mapping = snapshot_read.mapping('delivery')
    generation = snapshot_read.mapping('generation')
    return {'attemptId': attempt_id, 'questionId': row['question_id'],
            'documentId': row['document_id'], 'learningUnitId': row['learning_unit_id'],
            'instrumentSnapshotId': context.get('instrumentSnapshotId', snapshot.get('id')),
            'contentRevisionId': snapshot.get('contentRevisionId', row['content_revision_id']),
            'stem': delivery_mapping.get('stem', row['stem']),
            'rawAnswer': answer, 'answerPayload': payload, 'answerSubmittedAt': row['created_at'],
            'activity': raw.get('action', context.get('observationKind', 'unknown')),
            'observationKind': context.get('observationKind', 'unknown'),
            'systemEvaluation': {'result': row['result'], 'scorer': context.get('scorer'),
                                 'scorerRan': context.get('scorerRan'),
                                 'evaluation': _json(row['evaluation_json'], {}),
                                 'limitations': context.get('limitations', [])},
            'generationPath': generation.get('path', 'unknown'),
            'referenceReading': reference, 'explanation': snapshot.get('explanation', ''),
            'generationProvenance': generation,
            'frozenReference': snapshot.get('standardTextAnswer') or snapshot.get('answer'),
            'referenceSourceRefs': snapshot.get('sourceRefs', []),
            'selfAssessments': checks, 'selfAssessment': checks[-1]['selfAssessment'] if checks else None,
            'selfCheckedAt': checks[-1]['selfCheckedAt'] if checks else None,
            'reviewTaskId': review[0] if review else None,
            'sourceAttemptId': source[0] if source else None, 'limitations': limitations,
            'hintState': attempt_context_hint_state(
                context, question_id=row['question_id'], attempt_id=attempt_id,
            ),
            **attempt_review_projection_in_connection(conn, attempt_id),
            **({'dueRecall': True} if context.get('provenance') == DUE_RECALL_PROVENANCE else {})}


def get_attempt(document_id, attempt_id, *, db_path):
    with readonly(db_path) as conn:
        return _detail(conn, attempt_id, document_id)


def list_history(document_id, *, db_path):
    with readonly(db_path) as conn:
        if not conn.execute('SELECT 1 FROM documents WHERE id = ?', (document_id,)).fetchone():
            raise RecallError('DOCUMENT_NOT_FOUND', '资料不存在。', 404)
        # List never exposes reference text: one summary read per document, not
        # one full detail read per record.
        return {'documentId': document_id, 'attempts': list_attempt_summaries(conn, document_id)}


def submit_recall(question_id, *, answer, action, idempotency_key, review_task_id=None,
                  db_path, due_card: DueRecallCard | None = None):
    review_context = due_card.submission_context() if due_card is not None else None
    request = {'answer': answer, 'action': action, 'reviewTaskId': review_task_id}
    if review_context is not None:
        request['reviewContext'] = review_context
    fingerprint = hashlib.sha256(json.dumps(request, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    with connection(Path(db_path)) as conn:
        conn.execute('BEGIN IMMEDIATE')
        question = _question(conn, question_id)
        info = delivery(question)
        prior = conn.execute('SELECT * FROM recall_submissions WHERE question_id = ? AND idempotency_key = ?',
                             (question_id, idempotency_key)).fetchone()
        if prior:
            if prior['request_fingerprint'] != fingerprint:
                raise RecallError('IDEMPOTENCY_CONFLICT', '同一提交标识不能提交不同的回答。')
            return _detail(conn, prior['attempt_id'], info['documentId'])
        occurred_at = None
        provenance = 'source_bound_recall'
        if due_card is not None:
            if review_task_id is not None or not is_source_bound_recall(question):
                raise RecallError('INVALID_REVIEW', '到期自查只接受当前单元的来源绑定回忆。')
            occurred_at = datetime.now(UTC)
            due_card.require_eligible(conn, info['learningUnitId'], now=occurred_at)
            provenance = DUE_RECALL_PROVENANCE
        task = None
        if review_task_id:
            task = conn.execute('SELECT * FROM review_tasks WHERE id = ?', (review_task_id,)).fetchone()
            if (task is None or task['weakness_item_id'] is not None or task['question_id'] != question_id
                    or task['document_id'] != info['documentId'] or task['learning_unit_id'] != info['learningUnitId']
                    or task['status'] != 'in_progress'):
                raise RecallError('INVALID_REVIEW', '复习关联或状态不匹配。')
        result = submit_answer_in_connection(
            conn, question_id, answer, action=action, sync_weakness=False,
            provenance='manual_recall_review' if task else provenance,
            review_context=review_context,
            timestamp=occurred_at.isoformat() if occurred_at is not None else None,
        )
        conn.execute('INSERT INTO recall_submissions VALUES (?, ?, ?, ?, ?)',
                     (question_id, idempotency_key, fingerprint, result.attempt_id, review_task_id))
        if due_card is not None and occurred_at is not None and action == 'answer':
            record_due_recall_in_connection(conn, result.attempt_id, due_card.card_id, occurred_at)
        if task:
            insert_recall_review_validation_attempt(
                conn,
                answer_attempt_id=result.attempt_id,
                review_task_id=review_task_id,
                idempotency_key=idempotency_key,
                request_fingerprint=fingerprint,
                result='unknown',
                created_at=_now(),
            )
            update_recall_review_task_completed(
                conn,
                review_task_id=review_task_id,
                action_completed_at=_now(),
                validation_attempt_id=result.attempt_id,
                validated_at=_now(),
            )
        detail = _detail(conn, result.attempt_id, info['documentId'])
        conn.commit()
        return detail


def save_self_check(document_id, attempt_id, assessment, key, *, db_path):
    if assessment not in ASSESSMENTS:
        raise RecallError('INVALID_SELF_ASSESSMENT', '不支持的自主核对档位。', 422)
    with connection(Path(db_path)) as conn:
        conn.execute('BEGIN IMMEDIATE')
        _detail(conn, attempt_id, document_id)
        prior = conn.execute('SELECT self_assessment FROM attempt_self_assessments WHERE attempt_id = ? AND idempotency_key = ?',
                             (attempt_id, key)).fetchone()
        if prior and prior[0] != assessment:
            raise RecallError('IDEMPOTENCY_CONFLICT', '同一核对标识不能保存不同结论。')
        if not prior:
            conn.execute('''INSERT INTO attempt_self_assessments
                         (attempt_id, self_assessment, self_checked_at, idempotency_key) VALUES (?, ?, ?, ?)''',
                         (attempt_id, assessment, _now(), key))
        detail = _detail(conn, attempt_id, document_id)
        conn.commit()
        return detail


def start_review(document_id, attempt_id, key, *, db_path):
    # A deterministic ID makes a transport retry reopen the same explicit action.
    task_id = 'recall-review-' + hashlib.sha256(json.dumps([attempt_id, key]).encode()).hexdigest()
    with connection(Path(db_path)) as conn:
        conn.execute('BEGIN IMMEDIATE')
        detail = _detail(conn, attempt_id, document_id)
        question = _question(conn, detail['questionId'])
        existing = conn.execute('SELECT * FROM review_tasks WHERE id = ?', (task_id,)).fetchone()
        if existing is None:
            insert_recall_review_task(
                conn,
                id=task_id,
                document_id=document_id,
                learning_unit_id=detail['learningUnitId'],
                question_id=detail['questionId'],
                source_attempt_id=attempt_id,
                created_at=_now(),
                started_at=_now(),
            )
        conn.commit()
        return {'reviewTaskId': task_id, 'question': delivery(question)}
