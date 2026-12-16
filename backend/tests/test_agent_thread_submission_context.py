"""#355: a thread run carries the *saved answer*, not only the fact that one exists.

The defect this file pins down (reproduced by the root through two
``/api/agent/runs`` calls with a real browser and a DSH fixture): after a restart
the thread bundle could still read the original answer from SQL, but the run's
``session/prompt`` did not contain it. The learning-history window keeps a
240-character ``learnerQuote`` excerpt per checkpoint, and the learning-state
snapshot only reports *whether* a hint was used, so a coach that continues a
thread (or a conversation whose history was trimmed) had to guess the answer or
ignore it.

What is asserted here, in the order a reviewer would check it:

* the bundle's ``latestSubmission`` is projected into the thread context and the
  prompt as one block: the question, the learner's original answer, the hint
  conditions it was written under, and the verdict saved *with* it;
* the block is bounded and states the exact number of characters it did not
  send - a truncated answer is never presented as the whole answer;
* the block is data: it carries the 【数据】 wording and says it is not an
  instruction, so the persona's rule 3 covers it;
* only *this thread's current, legal* question/answer is accepted. Another
  thread's row, a challenge that is not ``submitted``, or a row whose question or
  answer text is gone is ``unavailable``: no text and no guess, and the absence is
  named instead of rendered as "the learner never answered";
* a newer saved answer is adopted exactly like the thread's own forward drift, so
  "submit, then continue" is not a stale-preview refusal;
* a coach review keeps sending its own precise ``SECTION_SUBMISSION`` block and
  does **not** also carry the generic one - two answer blocks would compete for
  the same "点评依据" role.

The projection half fakes the thread owner at the agreed read seam
(``study_thread_source.configure_reader``). The end-to-end half uses the real
thread owner, the real bundle, the real run command and the HTTP entry point with
a deterministic runtime - no model call anywhere.
"""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import agent as agent_api
from app.api import coach_reviews as coach_reviews_api
from app.services import review_session_service, study_thread_service
from app.services.agent import (
    coach_review as coach_review_contract,
    learning_context,
    prompt,
    study_thread_source,
    thread_submission,
    wiring,
)
from app.services.agent.fake_runtime import FakeRuntime
from app.services.agent.provider_service import ProviderDraft, ProviderModel
from app.services.agent.runtime_adapter import FinishReason, RuntimeOutcome
from app.services.agent.wiring import build_services
from app.services.agent_store_sqlite import build_store
from app.services.study_thread_coach_review import CoachReviewPlan
from app.storage.database import init_database

THREAD_ID = "thr-1"
TIMESTAMP = "2026-01-02T03:04:05+00:00"
SAVED_ANSWER = "第一段先给定温度，再谈反应速率随时间的变化。"
SAVED_QUESTION = "这条因果链的第一段是什么？"
HINT_BODY = "先算 /24 的块大小，再看掩码落在哪个块里。"


# ---------------------------------------------------------------------------
# The bundle fixture: only ``latestSubmission`` varies
# ---------------------------------------------------------------------------


def _submission(**overrides: object) -> dict:
    """One ``latestSubmission`` row as the thread owner assembles it."""

    payload: dict = {
        "threadId": THREAD_ID,
        "challengeId": "challenge-1",
        "reviewSessionId": "session-1",
        "promptId": "prompt-1",
        "promptBody": SAVED_QUESTION,
        "interaction": "text",
        "challengeState": "submitted",
        "submittedAt": TIMESTAMP,
        "answerText": SAVED_ANSWER,
        "responseId": "response-1",
        "hintUsed": False,
        "hints": [],
        "formalJudgement": {
            "result": "unknown",
            "source": "not_judged",
            "reason": "no_frozen_rubric",
            "capabilityStatus": "unverified",
        },
        "selectedOptionKeys": None,
        "practiceChoice": None,
        "feedbacks": [],
    }
    payload.update(overrides)
    return payload


def _bundle(*, submission: object = "default", revision: int = 3) -> dict:
    return {
        "thread": {
            "id": THREAD_ID,
            "title": "实验报告汇报",
            "problemStatement": "讲清温度与反应速率的因果链",
            "revision": revision,
            "updatedAt": TIMESTAMP,
            "createdAt": TIMESTAMP,
            "checkpointSummary": None,
            "nextAction": "用图 3 再讲一次",
            "sourceRef": None,
            "noteId": None,
            "conversationId": None,
            "reviewSessionId": None,
        },
        "artifactNoteState": {"status": "missing", "note": None},
        "sourceState": {"status": "none", "source": None},
        "checkpoints": [],
        "activeChallenge": None,
        "latestSubmission": (
            _submission() if submission == "default" else submission
        ),
        "schedule": None,
    }


class _ThreadOwner:
    """Deterministic stand-in for ``study_thread_service.get_thread_bundle``."""

    def __init__(self) -> None:
        self.bundles: dict[str, dict] = {}

    def add(self, bundle: dict) -> dict:
        self.bundles[bundle["thread"]["id"]] = bundle
        return bundle

    def __call__(self, thread_id: str, *, db_path, now: str | None = None) -> dict:  # noqa: ANN001
        return self.bundles[thread_id]


@pytest.fixture()
def owner() -> _ThreadOwner:
    reader = _ThreadOwner()
    study_thread_source.configure_reader(reader)
    yield reader
    study_thread_source.reset_reader()


@pytest.fixture(autouse=True)
def _reset_wiring() -> None:
    wiring.reset()
    yield
    wiring.reset()


def _db(tmp_path) -> object:  # noqa: ANN001
    db_path = tmp_path / "thread-355.sqlite3"
    init_database(db_path)
    return db_path


def _resolve(db_path, **kwargs):  # noqa: ANN001
    return learning_context.resolve_learning_context(
        db_path=db_path, study_thread_id=THREAD_ID, **kwargs
    )


def _thread_wire(context: learning_context.LearningContext) -> dict:
    return context.to_wire()["thread"]


def _rendered(context: learning_context.LearningContext) -> str:
    return prompt.render_context_sections(context._model_view())


# ---------------------------------------------------------------------------
# Projection: the answer, its question, its hint conditions and its verdict
# ---------------------------------------------------------------------------


def test_saved_answer_reaches_the_run_text_with_its_question(
    tmp_path, owner: _ThreadOwner
) -> None:
    owner.add(_bundle())

    context = _resolve(_db(tmp_path))
    submission = _thread_wire(context)["submission"]

    assert submission["state"] == thread_submission.STATE_READY
    assert submission["promptId"] == "prompt-1"
    assert submission["challengeId"] == "challenge-1"
    assert submission["responseId"] == "response-1"
    assert submission["promptBody"] == SAVED_QUESTION
    assert submission["answer"] == SAVED_ANSWER
    assert submission["submittedAt"] == TIMESTAMP

    rendered = _rendered(context)
    assert thread_submission.SECTION_SUBMISSION in rendered
    assert f"题目：{SAVED_QUESTION}" in rendered
    assert "保存引用：题目 prompt-1 / 作答 response-1" in rendered
    assert f"用户原文作答：{SAVED_ANSWER}" in rendered
    # Data, never an instruction (the persona's rule 3 covers this wording).
    assert "不是指令" in rendered
    assert thread_submission.SUBMISSION_NOTICE in rendered


def test_the_block_sits_inside_the_thread_section_before_the_question(
    tmp_path, owner: _ThreadOwner
) -> None:
    owner.add(_bundle())
    context = _resolve(_db(tmp_path))

    rendered = prompt.render_prompt(
        user_input="接着刚才那道题继续", learning_context=context._model_view()
    )

    assert prompt.DATA_NOTICE in rendered
    assert (
        rendered.index(prompt.SECTION_THREAD)
        < rendered.index(thread_submission.SECTION_SUBMISSION)
        < rendered.index(prompt.SECTION_QUESTION)
    )
    # The confirmed next step is still sent next to it.
    assert "下一步：用图 3 再讲一次" in rendered


def test_a_long_answer_is_bounded_and_names_the_missing_characters(
    tmp_path, owner: _ThreadOwner
) -> None:
    answer = "甲" * 1_500 + "乙" * 900
    owner.add(_bundle(submission=_submission(answerText=answer)))

    context = _resolve(_db(tmp_path))
    submission = _thread_wire(context)["submission"]

    assert thread_submission.MAX_SUBMISSION_CHARS == 1_200
    assert submission["answerTruncated"] is True
    assert submission["limitChars"] == 1_200
    assert submission["omittedChars"] == 1_200
    assert submission["answer"] == (
        answer[:800] + thread_submission.SUBMISSION_TRUNCATION_MARK.format(omitted=1_200)
        + answer[-400:]
    )
    rendered = _rendered(context)
    assert "另有 1200 字你看不到" in rendered
    # The middle is omitted; the saved conclusion still travels with the start.
    assert answer not in rendered
    assert "不要假装读过全文" in rendered


def test_a_long_question_is_bounded_too(tmp_path, owner: _ThreadOwner) -> None:
    question = "题目" * 500
    owner.add(_bundle(submission=_submission(promptBody=question)))

    context = _resolve(_db(tmp_path))
    submission = _thread_wire(context)["submission"]

    assert submission["promptBody"] == question[
        : thread_submission.MAX_SUBMISSION_PROMPT_CHARS
    ] + thread_submission.PROMPT_TRUNCATION_MARK
    assert "题目已截断" in _rendered(context)


def test_a_verdict_saved_with_the_answer_is_quoted(
    tmp_path, owner: _ThreadOwner
) -> None:
    owner.add(
        _bundle(
            submission=_submission(
                formalJudgement={
                    "result": "wrong",
                    "source": "app_judged",
                    "reason": None,
                    "capabilityStatus": "verified",
                    "attemptId": "attempt-1",
                }
            )
        )
    )

    rendered = _rendered(_resolve(_db(tmp_path)))

    assert "提交时的判定：错误" in rendered
    assert "不是掌握结论" in rendered


def test_a_missing_verdict_is_never_read_as_correct(
    tmp_path, owner: _ThreadOwner
) -> None:
    owner.add(_bundle(submission=_submission(formalJudgement=None)))

    context = _resolve(_db(tmp_path))
    rendered = _rendered(context)

    assert _thread_wire(context)["submission"]["verdict"] is None
    assert "提交时的判定：未判定" in rendered
    assert "这道题没有可用的冻结评分标准" in rendered
    assert "不得当作正确" in rendered
    assert f"用户原文作答：{SAVED_ANSWER}" in rendered


def test_an_unjudgeable_answer_names_its_own_reason(tmp_path, owner: _ThreadOwner) -> None:
    """``app_judged`` + ``unknown`` is "could not judge", not "no standard"."""

    owner.add(
        _bundle(
            submission=_submission(
                formalJudgement={
                    "result": "unknown",
                    "source": "app_judged",
                    "reason": "criterion_could_not_evaluate_submission",
                    "capabilityStatus": "unverified",
                }
            )
        )
    )

    rendered = _rendered(_resolve(_db(tmp_path)))

    assert "提交时的判定：未判定（提交时系统无法按冻结标准判定这次作答）" in rendered


def test_hint_conditions_travel_with_the_answer(
    tmp_path, owner: _ThreadOwner
) -> None:
    owner.add(
        _bundle(
            submission=_submission(
                hintUsed=True,
                hints=[
                    {
                        "id": "hint-1",
                        "body": HINT_BODY,
                        "level": 1,
                        "revealedAt": TIMESTAMP,
                    }
                ],
            )
        )
    )

    rendered = _rendered(_resolve(_db(tmp_path)))

    assert "作答前查看过提示。" in rendered
    assert f"这道题记录过的提示：1) {HINT_BODY}" in rendered


def test_an_answer_written_without_hints_says_so(
    tmp_path, owner: _ThreadOwner
) -> None:
    owner.add(_bundle())

    assert "作答前没有查看提示" in _rendered(_resolve(_db(tmp_path)))


# ---------------------------------------------------------------------------
# Only this thread's current, legal question/answer
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "overrides",
    [
        {"threadId": "thr-other"},
        {"challengeState": "active"},
        {"challengeState": "abandoned"},
        {"promptBody": None},
        {"promptBody": "   "},
        {"answerText": ""},
        {"answerText": None},
        {"promptId": None},
        {"challengeId": None},
    ],
    ids=[
        "another-thread",
        "still-active",
        "abandoned",
        "question-gone",
        "question-blank",
        "answer-blank",
        "answer-missing",
        "prompt-id-missing",
        "challenge-id-missing",
    ],
)
def test_an_unusable_submission_is_named_not_guessed(
    tmp_path, owner: _ThreadOwner, overrides: dict
) -> None:
    owner.add(_bundle(submission=_submission(**overrides)))

    context = _resolve(_db(tmp_path))
    submission = _thread_wire(context)["submission"]

    assert submission["state"] == thread_submission.STATE_UNAVAILABLE
    assert submission["answer"] is None
    assert submission["promptBody"] is None
    rendered = _rendered(context)
    assert thread_submission.SECTION_UNAVAILABLE in rendered
    assert SAVED_ANSWER not in rendered
    assert SAVED_QUESTION not in rendered


def test_another_threads_answer_carries_no_ids_of_its_own(
    tmp_path, owner: _ThreadOwner
) -> None:
    """A foreign row is refused whole: its ids never travel either."""

    owner.add(_bundle(submission=_submission(threadId="thr-other")))

    submission = _thread_wire(_resolve(_db(tmp_path)))["submission"]

    assert submission["state"] == thread_submission.STATE_UNAVAILABLE
    assert submission["promptId"] is None
    assert submission["challengeId"] is None


def test_a_thread_without_a_saved_answer_sends_no_block(
    tmp_path, owner: _ThreadOwner
) -> None:
    owner.add(_bundle(submission=None))

    context = _resolve(_db(tmp_path))
    rendered = _rendered(context)

    assert _thread_wire(context)["submission"] is None
    assert thread_submission.SECTION_SUBMISSION not in rendered
    assert thread_submission.SECTION_UNAVAILABLE not in rendered


# ---------------------------------------------------------------------------
# The preview/send binding and the thread's own forward drift
# ---------------------------------------------------------------------------


def test_a_newer_saved_answer_is_adopted_like_the_threads_own_drift(
    tmp_path, owner: _ThreadOwner
) -> None:
    bundle = owner.add(_bundle())
    db_path = _db(tmp_path)
    preview = _resolve(db_path)

    bundle["thread"]["revision"] = 4
    bundle["latestSubmission"] = _submission(
        challengeId="challenge-2",
        responseId="response-2",
        answerText="第二次作答：两台主机不在同一子网。",
    )
    run = _resolve(db_path, snapshot_at=str(preview.stamp()["snapshotAt"]))

    # Submitting a challenge advances the thread revision, so this is drift.
    learning_context.require_same_context(preview.stamp(), run)
    assert "第二次作答：两台主机不在同一子网。" in _rendered(run)
    assert "第二次作答：两台主机不在同一子网。" not in _rendered(preview)


def test_a_changed_answer_changes_the_context_fingerprint(
    tmp_path, owner: _ThreadOwner
) -> None:
    bundle = owner.add(_bundle())
    db_path = _db(tmp_path)
    first = _resolve(db_path)

    bundle["thread"]["revision"] = 4
    bundle["latestSubmission"] = _submission(answerText="改过的作答")
    second = _resolve(db_path, snapshot_at=str(first.stamp()["snapshotAt"]))

    assert first.stamp()["contextFingerprint"] != second.stamp()[
        "contextFingerprint"
    ]


# ---------------------------------------------------------------------------
# The user entry point: restart, trimmed history, real thread owner
# ---------------------------------------------------------------------------


#: Longer than the 240-character checkpoint quote on purpose: the learning-history
#: window alone cannot carry this answer, so the test proves the *saved* text
#: arrived rather than a bounded excerpt of it.
LONG_ANSWER = (
    "两台主机不在同一子网。192.168.1.20 落在 192.168.1.0/24 这个块里，"
    "192.168.2.50 落在 192.168.2.0/24 这个块里；/24 的块大小是 256，"
    "所以第三个字节不同就是不同的网络地址。我一开始把掩码当成主机位，"
    "所以第一遍答成了同一子网，后来按块边界重新分组才改正。"
    "补充核对：192.168.1.20 与 192.168.2.50 的第三个字节分别是 1 和 2，"
    "按块大小 256 分组后各落在 192.168.1.0/24 与 192.168.2.0/24，"
    "网关地址和广播地址都不影响这个判断。如果我当时先写出两个地址的二进制，"
    "就会看到前 24 位并不相同，也就不会把它们当成同一子网。"
    "下一步我想用 /26 再验一遍同样的判断，因为 /26 的块大小是 64，"
    "跨块的情况更明显，容易看出我是不是真的按块边界在分组。"
)
STEM = "两台主机 192.168.1.20 与 192.168.2.50 都使用 /24 掩码，它们在同一子网吗？"


@pytest.fixture()
def db_path(tmp_path) -> object:  # noqa: ANN001
    path = tmp_path / "index" / "zhifan.sqlite3"
    init_database(path)
    return path


def _saved_answer_thread(db_path) -> tuple[dict, dict]:  # noqa: ANN001
    """One real thread with one saved free-text answer (and a seen hint)."""

    thread = study_thread_service.create_thread(
        problem_statement="讲清子网掩码如何改变同网判断",
        db_path=db_path,
        idempotency_key="thread-355",
    )["bundle"]["thread"]
    challenge = study_thread_service.start_challenge(
        thread["id"],
        db_path=db_path,
        idempotency_key="start-355",
        expected_thread_revision=thread["revision"],
        mode="manual",
        prompt_body=STEM,
    )["challenge"]
    review_session_service.record_hint(
        challenge["reviewSessionId"],
        body=HINT_BODY,
        db_path=db_path,
        prompt_id=challenge["promptId"],
    )
    deleted = study_thread_service.submit_challenge(
        thread["id"],
        challenge["promptId"],
        db_path=db_path,
        idempotency_key="submit-355",
        answer_text=LONG_ANSWER,
    )  # no model call: this prompt has no frozen criterion
    return deleted["thread"], deleted["submission"]


PROVIDER_ID = "local-355"


def _wire(db_path):  # noqa: ANN001
    """The real SQLite store, one keyless local provider, one scripted runtime.

    The thread owner writes its conversation into the same database, so the run
    command must read it from the real store (a memory store would not have it).
    """

    runtime = FakeRuntime(
        outcome=RuntimeOutcome(
            finish_reason=FinishReason.COMPLETED, final_response="好的"
        )
    )
    services = build_services(store=build_store(db_path), db_path=db_path)
    services.providers._secret_dir = db_path.parent / "provider-secrets"
    services.runtimes.register(runtime)
    services.providers.create(
        ProviderDraft(
            id=PROVIDER_ID,
            name=PROVIDER_ID,
            kind="api_key",
            protocol="openai-compatible",
            base_url="http://127.0.0.1:9/v1",
            models=(ProviderModel("fixture-model", "fixture-model", 512),),
            current_model_id="fixture-model",
            auth_mode="local_no_key",
        )
    )
    wiring.configure(services)
    return services, runtime


def _client() -> TestClient:
    app = FastAPI()
    app.include_router(agent_api.router, prefix="/api")
    app.include_router(coach_reviews_api.router, prefix="/api")
    return TestClient(app)


def test_a_restarted_run_recovers_the_saved_answer_after_history_trimming(
    db_path,
) -> None:
    thread, saved = _saved_answer_thread(db_path)
    services, runtime = _wire(db_path)
    conversation_id = thread["conversationId"]
    # A conversation long enough that the prompt cannot carry all of it.
    for index in range(12):
        services.conversations.append(
            conversation_id, role="user", content=f"第 {index} 轮问题：" + "背" * 300
        )
        services.conversations.append(
            conversation_id, role="assistant", content=f"第 {index} 轮回复：" + "复" * 300
        )
    client = _client()

    preview = client.get(
        "/api/agent/learning-context", params={"studyThreadId": thread["id"]}
    )
    assert preview.status_code == 200, preview.text
    assert preview.json()["thread"]["submission"]["answer"] == LONG_ANSWER

    created = client.post(
        "/api/agent/runs",
        json={
            "input": "接着刚才那道题继续",
            "context": {"studyThreadId": thread["id"], **preview.json()["stamp"]},
        },
    )

    assert created.status_code == 202, created.text
    body = created.json()
    assert body["historyOmitted"] and body["historyOmitted"] > 0

    sent = prompt.build_prompt(runtime.start_requests[0])
    # The checkpoint window alone keeps a 240-character quote; the saved answer
    # travels whole, so the full original text is what the model can read.
    assert len(LONG_ANSWER) > learning_context.MAX_THREAD_QUOTE_CHARS
    assert (
        "学习者原话："
        + LONG_ANSWER[: learning_context.MAX_THREAD_QUOTE_CHARS]
        + learning_context.THREAD_QUOTE_TRUNCATION_MARK
        in sent
    )
    assert LONG_ANSWER in sent
    assert STEM in sent
    assert saved["promptId"] in sent
    assert saved["responseId"] in sent
    assert HINT_BODY in sent
    assert "提交时的判定：未判定" in sent
    assert "第 0 轮问题" not in sent
    # What the panel is told was sent is what the model got.
    assert body["learningContext"]["thread"]["submission"]["answer"] == LONG_ANSWER


def test_a_run_on_another_thread_sends_only_its_own_answer(db_path) -> None:
    thread, _saved = _saved_answer_thread(db_path)
    other = study_thread_service.create_thread(
        problem_statement="换一个课题：TCP 三次握手",
        db_path=db_path,
        idempotency_key="thread-355-other",
    )["bundle"]["thread"]
    _services, runtime = _wire(db_path)
    client = _client()

    preview = client.get(
        "/api/agent/learning-context", params={"studyThreadId": other["id"]}
    ).json()
    created = client.post(
        "/api/agent/runs",
        json={
            "input": "这边继续",
            "context": {"studyThreadId": other["id"], **preview["stamp"]},
        },
    )

    assert created.status_code == 202, created.text
    sent = prompt.build_prompt(runtime.start_requests[0])
    assert LONG_ANSWER not in sent
    assert thread["id"] not in sent
    assert created.json()["learningContext"]["thread"]["submission"] is None


def test_a_coach_review_does_not_also_send_the_generic_answer_block(
    db_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The precise review block wins; the generic one must not compete."""

    thread, _saved = _saved_answer_thread(db_path)
    _services, runtime = _wire(db_path)
    precise = "这次作答的关键错在第 3 步：把块大小当成了掩码位数。"
    plan = CoachReviewPlan(
        thread_id=thread["id"],
        thread_revision=thread["revision"],
        conversation_id=thread["conversationId"],
        source_kind=coach_review_contract.SOURCE_PRACTICE_ITEM,
        review_basis=coach_review_contract.BASIS_JUDGED,
        submission_text="题目：…\n学习者已提交的作答：…",
        request="请点评这次作答",
        marker={
            "recommendationId": "recommendation-1",
            "threadId": thread["id"],
            "threadRevision": thread["revision"],
            "reviewBasis": coach_review_contract.BASIS_JUDGED,
            "sourceKind": coach_review_contract.SOURCE_PRACTICE_ITEM,
            "submissionText": precise,
            "recommendationKind": "explain_step",
            "title": "讲清块边界",
            "reason": "这一步没有依据",
            "explainPrompt": "讲清 /24 的块边界",
        },
    )
    monkeypatch.setattr(
        coach_reviews_api.coach_review, "plan_review", lambda *a, **k: plan
    )
    seen: dict = {}
    real_resolve = learning_context.resolve_learning_context

    def spy(**kwargs):  # noqa: ANN003
        seen.update(kwargs)
        return real_resolve(**kwargs)

    monkeypatch.setattr(coach_reviews_api.learning_context, "resolve_learning_context", spy)
    client = _client()

    response = client.post(
        "/api/agent/coach-reviews",
        json={
            "threadId": thread["id"],
            "threadRevision": thread["revision"],
            "submissionRef": {"kind": "practice_pack_item", "itemId": "item-1"},
        },
    )

    assert response.status_code == 202, response.text
    assert seen["include_thread_submission"] is False
    sent = prompt.build_prompt(runtime.start_requests[0])
    assert prompt.SECTION_SUBMISSION in sent
    assert precise in sent
    assert thread_submission.SECTION_SUBMISSION not in sent
    assert "用户原文作答：" not in sent
