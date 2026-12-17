"""#763: direct explainer, pack and commentary share one prefix and one ledger.

The three direct model paths send the coach's run-independent system prefix as
their system message and keep the per-turn instructions and data in the user
tail. Each settled call lands in ``provider_calls`` with its own ``source`` and
measured input, cached and output tokens plus its latency.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from app.services import (
    explainer_model_call,
    interactive_explainer_service,
    model_access,
    model_call_record,
    study_thread_challenge_feedback,
    study_thread_coaching,
    study_thread_pack_generation,
    study_thread_service,
)
from app.services.agent import wiring
from app.services.agent.direct_prefix import DIRECT_SYSTEM_PREFIX, direct_system_prefix
from app.services.agent.prompt import ADAPTIVE_TEACHING_CONTRACT, build_system_prompt
from app.services.agent.provider_service import ProviderDraft, ProviderModel
from app.services.agent.wiring import build_services
from app.services.agent_store_sqlite import build_store
from app.storage import database
from tests.support.fake_openai_provider import (
    FakeOpenAIProvider,
    reply_with_usage,
    text_reply,
)

GATEWAY_MODEL = "fixture-model"
CONVERSATION = "conv-763"
PACK_REPLY = json.dumps(
    {
        "hint": "",
        "items": [
            {
                "kind": "short_answer",
                "prompt": "用自己的话说明有序性为什么必要。",
                "answer": "二分依赖有序才能每次排除一半。",
                "noteTakeaway": None,
            }
        ],
    },
    ensure_ascii=False,
)


@pytest.fixture(autouse=True)
def _reset_wiring():
    wiring.reset()
    yield
    wiring.reset()


def _reply(text: str, *, cached: int = 7) -> dict[str, object]:
    reply = text_reply(text)
    reply["usage"] = {
        "prompt_tokens": 21,
        "completion_tokens": 9,
        "total_tokens": 30,
        "prompt_tokens_details": {"cached_tokens": cached},
    }
    return reply


def _init_db(tmp_path: Path) -> Path:
    path = tmp_path / "data" / "index" / "zhifan.sqlite3"
    database.init_database(path)
    return path


def _wire(db_path: Path, tmp_path: Path, base_url: str):
    services = build_services(store=build_store(db_path), db_path=db_path)
    services.providers._secret_dir = tmp_path / "secrets"
    wiring.configure(services)
    services.providers.create(
        ProviderDraft(
            id="magpie",
            name="magpie",
            kind="api_key",
            protocol="openai-compatible",
            base_url=base_url,
            models=(ProviderModel(id=GATEWAY_MODEL, name=GATEWAY_MODEL),),
            current_model_id=GATEWAY_MODEL,
            auth_mode="local_no_key",
        )
    )
    return services


def _rows(services, source: str | None = None):
    now = datetime.now(UTC)
    rows = list(
        services.store.list_provider_calls_between(
            since=now - timedelta(hours=1), until=now + timedelta(hours=1)
        )
    )
    if source is None:
        return rows
    return [row for row in rows if row.source == source]


def test_direct_prefix_is_the_coach_prefix_bytes() -> None:
    prefix = direct_system_prefix()

    assert prefix == DIRECT_SYSTEM_PREFIX == build_system_prompt(include_artifacts=False)
    assert ADAPTIVE_TEACHING_CONTRACT in prefix
    assert "为什么二分查找要求有序" not in prefix


def test_three_direct_paths_share_the_same_system_bytes_and_record_usage(
    tmp_path: Path,
) -> None:
    db_path = _init_db(tmp_path)
    script = [
        _reply("讲解第一轮"),
        _reply("讲解第二轮"),
        _reply(PACK_REPLY),
        _reply(PACK_REPLY),
        _reply("点评第一轮"),
        _reply("点评第二轮"),
    ]
    with FakeOpenAIProvider(script=script) as gateway:
        services = _wire(db_path, tmp_path, gateway.base_url)

        client, _ = model_access.require_client(conversation_id=CONVERSATION)
        explainer_model_call.generate(
            client,
            "请讲解第一轮",
            "材料第一轮",
            lambda raw: {"raw": raw},
        )
        explainer_model_call.generate(
            client,
            "请讲解第二轮",
            "材料第二轮",
            lambda raw: {"raw": raw},
        )

        study_thread_coaching.generate_structured_pack(
            {"task": "第一轮题包", "sourceText": "材料一"},
            focus_hint="有序性",
            conversation_id=CONVERSATION,
        )
        study_thread_coaching.generate_structured_pack(
            {"task": "第二轮题包", "sourceText": "材料二"},
            focus_hint="边界",
            conversation_id=CONVERSATION,
        )

        study_thread_coaching.comment_on_response(
            prompt_body="第一轮题目",
            answer_text="第一轮作答",
            hint_used=False,
            conversation_id=CONVERSATION,
        )
        study_thread_coaching.comment_on_response(
            prompt_body="第二轮题目",
            answer_text="第二轮作答",
            hint_used=False,
            conversation_id=CONVERSATION,
        )

        bodies = gateway.capture.chat_bodies()
        assert len(bodies) == 6
        for body in bodies:
            assert body["messages"][0]["role"] == "system"
            assert body["messages"][0]["content"] == DIRECT_SYSTEM_PREFIX
        for index in (0, 2, 4):
            assert bodies[index]["messages"][0]["content"].encode("utf-8") == bodies[
                index + 1
            ]["messages"][0]["content"].encode("utf-8")
            assert bodies[index]["messages"][1]["content"] != bodies[index + 1][
                "messages"
            ][1]["content"]

        rows = _rows(services)
        assert {row.source for row in rows} == {
            "explainer",
            "practice_pack",
            "response_commentary",
        }
        for source in ("explainer", "practice_pack", "response_commentary"):
            selected = _rows(services, source)
            assert len(selected) == 2, source
            for row in selected:
                assert row.run_id is None
                assert row.status == "ok"
                assert row.usage_source == "provider"
                assert (row.prompt_tokens, row.cached_tokens, row.completion_tokens) == (
                    21,
                    7,
                    9,
                )
                assert row.total_tokens == 30
                assert row.started_at is not None and row.ended_at is not None
                assert row.ended_at >= row.started_at


def test_direct_paths_without_a_model_stay_503_and_write_nothing(tmp_path: Path) -> None:
    db_path = _init_db(tmp_path)
    with database.get_connection(db_path) as conn:
        conn.execute(
            "INSERT INTO documents"
            " (id, title, file_name, file_path, page_count, status, created_at,"
            " updated_at, current_content_revision_id)"
            " VALUES ('doc-763','资料','a.md','/tmp/a.md',1,'ready',"
            " '2026-01-01T00:00:00+00:00','2026-01-01T00:00:00+00:00','rev-763')"
        )
        conn.execute(
            "INSERT INTO learning_units"
            " (id, document_id, title, summary, key_points_json, difficulties_json,"
            " source_refs_json, content_revision_id, status, created_at, updated_at)"
            " VALUES ('unit-763','doc-763','有序性','摘要','[]','[]','[]','rev-763',"
            " 'active','2026-01-01T00:00:00+00:00','2026-01-01T00:00:00+00:00')"
        )
        conn.commit()
    services = build_services(store=build_store(db_path), db_path=db_path)
    wiring.configure(services)

    with pytest.raises(model_access.ModelUnavailable) as explainer_error:
        interactive_explainer_service.get_or_generate_unit_explanation(
            learning_unit_id="unit-763", db_path=db_path
        )
    assert explainer_error.value.code == "MODEL_NOT_CONFIGURED"

    with pytest.raises(study_thread_pack_generation.StudyThreadError) as pack_error:
        study_thread_pack_generation.generate_pack_from_model(
            {}, focus_hint=None, conversation_id=CONVERSATION
        )
    assert (pack_error.value.code, pack_error.value.status) == (
        "MODEL_NOT_CONFIGURED",
        503,
    )

    with pytest.raises(study_thread_pack_generation.StudyThreadError) as commentary_error:
        study_thread_challenge_feedback.model_comment(
            prompt_body="比较 > 和 >=",
            answer_text="严格大于即可。",
            hint_used=False,
            conversation_id=CONVERSATION,
        )
    assert (commentary_error.value.code, commentary_error.value.status) == (
        "MODEL_NOT_CONFIGURED",
        503,
    )

    assert _rows(services) == []
    with database.get_connection(db_path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM artifacts").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM provider_calls").fetchone()[0] == 0


def _seed_correction_source(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[Path, str, str]:
    data_dir = tmp_path / "data"
    monkeypatch.setattr(database, "get_default_data_dir", lambda: data_dir)
    db_path = data_dir / "index" / "zhifan.sqlite3"
    database.init_database(db_path)
    stamp = "2026-01-01T00:00:00+00:00"
    document_id = "doc-918"
    unit_id = "doc-918-unit-001"
    question_id = "question-918"
    with database.get_connection(db_path) as conn:
        conn.execute(
            "INSERT INTO documents (id, title, file_name, file_path, page_count,"
            " status, created_at, updated_at, current_content_revision_id)"
            " VALUES (?,?,?,?,1,'ready',?,?,?)",
            (document_id, "子网", "subnet.md", "/tmp/subnet.md", stamp, stamp, "rev-1"),
        )
        conn.execute(
            "INSERT INTO learning_units (id, document_id, title, summary,"
            " key_points_json, difficulties_json, source_refs_json,"
            " content_revision_id, status, created_at, updated_at)"
            " VALUES (?,?,?,?,'[]','[]','[]','rev-1','active',?,?)",
            (unit_id, document_id, "子网划分", "摘要", stamp, stamp),
        )
        conn.execute(
            "INSERT INTO questions (id, learning_unit_id, type, interaction_mode,"
            " stem, answer, explanation, options_json, correct_answers_json,"
            " source_refs_json, difficulty, created_at)"
            " VALUES (?,?,?,?,?,?,?,?,?,'[]','L2',?)",
            (
                question_id,
                unit_id,
                "single_choice",
                "single_choice",
                "主机 192.168.1.70 使用 /24 掩码时，网络地址是？",
                "192.168.1.0",
                "按块大小找起点。",
                json.dumps(
                    [
                        {"key": "A", "text": "192.168.1.0"},
                        {"key": "B", "text": "192.168.1.64"},
                    ],
                    ensure_ascii=False,
                ),
                json.dumps(["A"]),
                stamp,
            ),
        )
        conn.commit()
    return db_path, unit_id, question_id


def _start_wrong_answer(
    db_path: Path, *, unit_id: str, question_id: str
) -> tuple[str, str, dict]:
    thread = study_thread_service.create_thread(
        db_path=db_path,
        problem_statement="学会算网络地址",
        idempotency_key="create-918",
        source={"documentId": "doc-918", "learningUnitId": unit_id},
    )["bundle"]["thread"]
    challenge = study_thread_service.start_challenge(
        thread["id"],
        db_path=db_path,
        idempotency_key="start-918",
        expected_thread_revision=int(thread["revision"]),
        mode="manual",
        practice_question_id=question_id,
    )["challenge"]
    submitted = study_thread_service.submit_challenge(
        thread["id"],
        challenge["promptId"],
        db_path=db_path,
        idempotency_key="submit-918",
        selected_option_keys=["B"],
    )["submission"]
    assert submitted["formalJudgement"]["result"] == "wrong"
    return thread["id"], challenge["promptId"], submitted


def test_correction_rejection_keeps_transport_row_and_writes_diagnostic(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path, unit_id, question_id = _seed_correction_source(tmp_path, monkeypatch)
    bad_correction = json.dumps(
        {
            "status": "correction",
            "cause": "漏了掩码块大小。",
            "correction": "先算块大小 256。",
            "approach": "contrast",
            "transfer": None,
        },
        ensure_ascii=False,
    )
    script = [
        reply_with_usage(
            bad_correction, prompt_tokens=12, completion_tokens=5, total_tokens=17
        )
    ]
    with FakeOpenAIProvider(script=script) as gateway:
        services = _wire(db_path, tmp_path, gateway.base_url)
        thread_id, prompt_id, submitted = _start_wrong_answer(
            db_path, unit_id=unit_id, question_id=question_id
        )

        with pytest.raises(study_thread_service.StudyThreadError) as excinfo:
            study_thread_service.record_challenge_feedback(
                thread_id, prompt_id, db_path=db_path
            )

        assert excinfo.value.code == "MODEL_COMMENTARY_FAILED"
        assert excinfo.value.details["reason"] == "commentary_reply_rejected"
        assert excinfo.value.details["position"] == (
            model_call_record.POSITION_CORRECTION_APPROACH
        )
        assert "直接纠正" in excinfo.value.details["rule"]
        assert "未通过校验" in str(excinfo.value)
        assert "可稍后重试" in str(excinfo.value)
        rows = _rows(services, "response_commentary")
        assert len(rows) == 1
        row = rows[0]
        assert (row.status, row.usage_source) == ("ok", "provider")
        assert (row.prompt_tokens, row.completion_tokens, row.total_tokens) == (12, 5, 17)
        snapshot = study_thread_service.get_challenge_submission(
            thread_id, prompt_id, db_path=db_path
        )
        assert snapshot["answerText"] == submitted["answerText"]
        assert snapshot["responseId"] == submitted["responseId"]
        assert snapshot["feedbacks"] == []
    diagnostic = model_call_record.read_failure_records()
    assert diagnostic.state == model_call_record.STATE_OK
    assert len(diagnostic.records) == 1
    record = diagnostic.records[0]
    assert record["status"] == "error"
    assert record["entry"] == "response_commentary"
    assert record["reason"] == "LLMResponseError"
    assert record["position"] == model_call_record.POSITION_CORRECTION_APPROACH
    assert record["rule"] == model_call_record.RULE_CORRECTION_APPROACH_MISMATCH
    assert record["finish_reason"] == "stop"
    assert record["total_tokens"] == "17"
    assert bad_correction not in model_call_record.failure_log_path().read_text(
        encoding="utf-8"
    )


def test_transfer_contract_failure_writes_diagnostic_with_its_rule(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path, unit_id, question_id = _seed_correction_source(tmp_path, monkeypatch)
    opaque_transfer = json.dumps(
        {
            "status": "correction",
            "cause": "漏了掩码块大小。",
            "correction": "先算块大小 256。",
            "approach": "direct",
            "transfer": {
                "kind": "single_choice",
                "prompt": "三边为 5、6、7 时，它是什么三角形？",
                "options": [
                    {
                        "key": "A",
                        "label": "A",
                        "isCorrect": True,
                        "explanation": "选项文字不能只是字母。",
                    },
                    {
                        "key": "B",
                        "label": "B",
                        "isCorrect": False,
                        "explanation": "干扰项也不能只是字母。",
                    },
                ],
            },
        },
        ensure_ascii=False,
    )
    script = [
        reply_with_usage(
            opaque_transfer, prompt_tokens=9, completion_tokens=4, total_tokens=13
        )
    ]
    with FakeOpenAIProvider(script=script) as gateway:
        services = _wire(db_path, tmp_path, gateway.base_url)
        thread_id, prompt_id, submitted = _start_wrong_answer(
            db_path, unit_id=unit_id, question_id=question_id
        )

        with pytest.raises(study_thread_service.StudyThreadError) as excinfo:
            study_thread_service.record_challenge_feedback(
                thread_id, prompt_id, db_path=db_path
            )

        assert excinfo.value.code == "MODEL_COMMENTARY_FAILED"
        assert excinfo.value.details["reason"] == "commentary_reply_rejected"
        assert excinfo.value.details["position"] == (
            model_call_record.POSITION_CORRECTION_TRANSFER
        )
        assert "迁移题面" in excinfo.value.details["rule"]
        rows = _rows(services, "response_commentary")
        assert len(rows) == 1 and rows[0].status == "ok"
        snapshot = study_thread_service.get_challenge_submission(
            thread_id, prompt_id, db_path=db_path
        )
        assert snapshot["responseId"] == submitted["responseId"]
        assert snapshot["feedbacks"] == []
    diagnostic = model_call_record.read_failure_records()
    assert diagnostic.state == model_call_record.STATE_OK
    assert len(diagnostic.records) == 1
    record = diagnostic.records[0]
    assert record["status"] == "error"
    assert record["entry"] == "response_commentary"
    assert record["reason"] == "LLMResponseError"
    assert record["position"] == model_call_record.POSITION_CORRECTION_TRANSFER
    assert record["rule"] == model_call_record.RULE_TRANSFER_QUESTION_CONTRACT
    assert record["finish_reason"] == "stop"
    assert record["total_tokens"] == "13"
    assert opaque_transfer not in model_call_record.failure_log_path().read_text(
        encoding="utf-8"
    )


def test_correction_payload_rejection_writes_diagnostic_with_its_rule(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path, unit_id, question_id = _seed_correction_source(tmp_path, monkeypatch)
    thread_id, prompt_id, submitted = _start_wrong_answer(
        db_path, unit_id=unit_id, question_id=question_id
    )

    with pytest.raises(study_thread_service.StudyThreadError) as excinfo:
        study_thread_challenge_feedback.record_challenge_feedback(
            thread_id,
            prompt_id,
            db_path=db_path,
            comment=lambda **_: ("not json", "fixture-model"),
        )

    assert excinfo.value.code == "MODEL_COMMENTARY_FAILED"
    assert excinfo.value.details["reason"] == "commentary_reply_rejected"
    assert excinfo.value.details["position"] == (
        model_call_record.POSITION_CORRECTION_REPLY
    )
    assert "不是有效 JSON" in excinfo.value.details["rule"]
    diagnostic = model_call_record.read_failure_records()
    assert diagnostic.state == model_call_record.STATE_OK
    assert len(diagnostic.records) == 1
    record = diagnostic.records[0]
    assert record["status"] == "error"
    assert record["entry"] == "response_commentary"
    assert record["reason"] == "LLMResponseError"
    assert record["position"] == model_call_record.POSITION_CORRECTION_REPLY
    assert record["rule"] == model_call_record.RULE_CORRECTION_NOT_JSON
    assert "not json" not in model_call_record.failure_log_path().read_text(
        encoding="utf-8"
    )
    snapshot = study_thread_service.get_challenge_submission(
        thread_id, prompt_id, db_path=db_path
    )
    assert snapshot["responseId"] == submitted["responseId"]
    assert snapshot["feedbacks"] == []


def test_provider_cached_token_aliases_have_one_reader() -> None:
    """Both direct and run accounting call the same alias table (review warning)."""
    from app.services.llm_client import cached_tokens_from_usage

    for usage in (
        {"cached_tokens": 5},
        {"cachedTokens": 5},
        {"prompt_cache_hit_tokens": 5},
        {"cache_read_input_tokens": 5},
        {"prompt_tokens_details": {"cached_tokens": 5}},
    ):
        assert cached_tokens_from_usage(usage) == 5
    assert cached_tokens_from_usage({"prompt_tokens": 5}) is None
    assert cached_tokens_from_usage({"cached_tokens": True}) is None


def test_commentary_failure_reasons_are_registered_constants() -> None:
    reasons = study_thread_challenge_feedback.COMMENTARY_FAILURE_REASONS
    assert study_thread_challenge_feedback.REASON_FEEDBACK_IN_FLIGHT in reasons
    assert study_thread_challenge_feedback.REASON_COMMENTARY_REPLY_REJECTED in reasons
    assert study_thread_challenge_feedback.REASON_COMMENTARY_REPLY_EMPTY in reasons
    assert (
        study_thread_challenge_feedback.REASON_COMMENTARY_MODEL_REF_MISSING in reasons
    )
