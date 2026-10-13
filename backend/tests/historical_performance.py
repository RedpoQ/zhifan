"""Explicit synthetic persisted legacy facts, never evidence of current scoring.

The retired substring scorer is retained only to describe these historical
fixtures. New-submission regressions must call the real answer service instead.
"""
import json
import uuid
from datetime import UTC, datetime

from app.services.answer_service import AnswerResult, _judge_answer
from app.storage import database, insert_answer_attempt, insert_weakness_item
from app.storage.history import ensure_instrument_snapshot, observation_context, learner_observation
from app.services.retrieval_contract import DELIVERY_FACTS
from app.services.question_delivery import is_self_contained_text_judgment


def seed_historical_performance(question_id, user_answer='', *, db_path, action='answer', answer_payload=None):
    assert action in ('answer', 'skip')
    payload = answer_payload or {}
    text = payload.get('text', user_answer)
    text = text if isinstance(text, str) else user_answer
    with database.get_connection(db_path) as conn:
        q = conn.execute('SELECT * FROM questions WHERE id=?', (question_id,)).fetchone()
        snapshot = ensure_instrument_snapshot(conn, q)
        context = observation_context(snapshot, legacy=False)
        context.update(rawSubmission={'answer': user_answer, 'answerPayload': payload, 'action': action},
                       deliveredInstrument={'stem': q['stem'], 'mode': 'text', 'visibleOptions': []},
                       appDeliveryFacts=dict(DELIVERY_FACTS), provenance='synthetic_historical_fixture')
        judgment = _judge_answer(text, q['answer'], short_standard_is_judgeable=is_self_contained_text_judgment(q))
        if action == 'skip':
            context.update(observationKind='skip', criterionApplicable=False, scorerRan=False, performanceResult=None)
            judgment.result = 'unknown'
        else:
            context.update(observationKind='performance', criterionApplicable=True, scorerRan=True,
                           performanceResult=judgment.result)
        attempt = 'historical-' + uuid.uuid4().hex
        timestamp = datetime.now(UTC).isoformat(timespec='seconds')
        insert_answer_attempt(conn, id=attempt, question_id=question_id, user_answer=text.strip(),
                              result=judgment.result, missing_points_json=json.dumps(judgment.missing_points),
                              error_reason=judgment.error_reason, evaluation_json=json.dumps(judgment.evaluation),
                              source_refs_json=q['source_refs_json'], created_at=timestamp,
                              observation_context_json=json.dumps(context), answer_payload_json=json.dumps(payload))
        weakness = None
        if judgment.result in ('wrong', 'partial') and action == 'answer':
            weakness = 'historical-weakness-' + uuid.uuid4().hex
            lu = conn.execute('SELECT document_id FROM learning_units WHERE id=?', (q['learning_unit_id'],)).fetchone()
            insert_weakness_item(conn, id=weakness, document_id=lu[0], learning_unit_id=q['learning_unit_id'],
                                 question_id=question_id, attempt_id=attempt, concept=q['stem'],
                                 missing_point='historical missing point', error_reason=judgment.error_reason,
                                 source_refs_json=q['source_refs_json'], review_status='pending',
                                 created_at=timestamp, updated_at=timestamp)
        conn.commit()
    return AnswerResult(attempt, judgment.result, judgment.missing_points, judgment.error_reason,
                        weakness, judgment.evaluation, learner_observation(context))
