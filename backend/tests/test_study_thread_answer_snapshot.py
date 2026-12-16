"""One saved answer, one snapshot: submit receipt = read = bundle = export source.

The handoff (§ 前端契约 / § 提示、判定和下一步怎么算) makes the answer snapshot the
single thing the workspace UI, an OpenUI card and the exported HTML may read. These
tests run against a real migrated SQLite file and check that:

* the submit receipt, ``get_challenge_submission`` and the bundle's
  ``latestSubmission`` return the *same* saved题面/原答/hintUsed/判定/点评；
* ``hintUsed`` is the fact recorded *before* the answer, not "hints that exist now";
* a challenge without a saved answer reads back as 404, never as an empty answer;
* a snapshot is bound to its own prompt: a later challenge never serves the
  previous answer as the current one;
* model commentary that fails leaves the saved answer readable, and a retry is
  attached to the same response id instead of creating a second one.
"""
from __future__ import annotations

from contextlib import closing
from pathlib import Path

import pytest

from app.services import (
    note_service,
    provider_headers,
    review_session_service,
    study_thread_coaching,
)
from app.services import study_thread_service
from app.services.llm_client import LLMResponseError
from app.services.model_access import ModelUnavailable
from app.storage import database
from app.storage import study_thread_repository as repo


@pytest.fixture()
def db_path(tmp_path: Path) -> Path:
    path = tmp_path / "index" / "zhifan.sqlite3"
    database.init_database(path)
    return path


def _conn(db_path: Path):
    return closing(database.get_connection(db_path))


class RecordingClient:
    """A controlled model: it returns text and remembers what it was shown."""

    def __init__(self, output: str = "点评：你先讲了定义，建议补一句成立前提。") -> None:
        self.output = output
        self.calls: list[str] = []
        self.questions: list[str] = []

    def answer_with_context(
        self, *, question: str, context: str, **kwargs: object
    ) -> str:  # noqa: ARG002
        self.calls.append(context)
        self.questions.append(question)
        return self.output


def _thread(db_path: Path) -> dict:
    return study_thread_service.create_thread(
        db_path=db_path,
        problem_statement="准备实验报告汇报：讲清图 3 的结论边界",
        idempotency_key="create-report",
    )["bundle"]["thread"]


def _challenge(db_path: Path, thread: dict, *, key: str, prompt: str, revision: int) -> dict:
    started = study_thread_service.start_challenge(
        thread["id"],
        db_path=db_path,
        idempotency_key=key,
        expected_thread_revision=revision,
        mode="manual",
        prompt_body=prompt,
    )
    return started["challenge"]


def _hint(db_path: Path, review_session_id: str, prompt_id: str) -> None:
    with _conn(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        review_session_service.record_hint_in_tx(
            conn, review_session_id, body="先讲图 3 的因果链", prompt_id=prompt_id
        )
        conn.commit()


def test_submit_read_and_bundle_expose_the_same_answer_snapshot(db_path: Path) -> None:
    thread = _thread(db_path)
    challenge = _challenge(
        db_path,
        thread,
        key="challenge-report",
        prompt="图 3 能支持什么结论？请写出你能说的边界。",
        revision=1,
    )
    _hint(db_path, challenge["reviewSessionId"], challenge["promptId"])

    submitted = study_thread_service.submit_challenge(
        thread["id"],
        challenge["promptId"],
        db_path=db_path,
        idempotency_key="submit-report",
        answer_text="图中只观察到相关性，不能推出因果。",
    )["submission"]
    read_back = study_thread_service.get_challenge_submission(
        thread["id"], challenge["promptId"], db_path=db_path
    )
    bundle = study_thread_service.get_thread_bundle(thread["id"], db_path=db_path)

    # The one snapshot, three readers.
    assert bundle["latestSubmission"] is not None
    latest = bundle["latestSubmission"]
    for key in (
        "threadId",
        "challengeId",
        "reviewSessionId",
        "promptId",
        "promptBody",
        "answerText",
        "responseId",
        "submittedAt",
        "hintUsed",
        "hints",
        "formalJudgement",
        "feedbacks",
    ):
        assert submitted[key] == read_back[key] == latest[key], key

    assert latest["promptBody"] == "图 3 能支持什么结论？请写出你能说的边界。"
    assert latest["answerText"] == "图中只观察到相关性，不能推出因果。"
    assert latest["hintUsed"] is True
    assert [hint["body"] for hint in latest["hints"]] == ["先讲图 3 的因果链"]
    # No frozen rubric travels with a thread challenge: the server says so.
    assert latest["formalJudgement"] == {
        "result": "unknown",
        "source": "not_judged",
        "reason": "no_frozen_rubric",
        "capabilityStatus": "unverified",
    }
    # The prompt is closed, but the answer is still readable from the bundle.
    assert bundle["activeChallenge"] is None
    # The saved answer is also the confirmed checkpoint's original words.
    assert bundle["checkpoints"][0]["learnerQuote"] == latest["answerText"]
    assert bundle["checkpoints"][0]["responseId"] == latest["responseId"]


def test_hint_used_is_the_fact_recorded_before_the_answer(db_path: Path) -> None:
    thread = _thread(db_path)
    challenge = _challenge(
        db_path,
        thread,
        key="challenge-independent",
        prompt="不看提示，用自己的话说明图 3 的边界。",
        revision=1,
    )
    submitted = study_thread_service.submit_challenge(
        thread["id"],
        challenge["promptId"],
        db_path=db_path,
        idempotency_key="submit-independent",
        answer_text="图 3 只支持相关性。",
    )["submission"]
    assert submitted["hintUsed"] is False

    # A hint revealed *after* the answer is a later fact: it must not rewrite the
    # answer's own hintUsed (the handoff's 「作答前 hintUsed」).
    _hint(db_path, challenge["reviewSessionId"], challenge["promptId"])
    read_back = study_thread_service.get_challenge_submission(
        thread["id"], challenge["promptId"], db_path=db_path
    )
    assert read_back["hintUsed"] is False
    assert [hint["body"] for hint in read_back["hints"]] == ["先讲图 3 的因果链"]


def test_unanswered_challenge_is_404_not_an_empty_answer(db_path: Path) -> None:
    thread = _thread(db_path)
    challenge = _challenge(
        db_path,
        thread,
        key="challenge-open",
        prompt="图 3 的结论边界是什么？",
        revision=1,
    )
    with pytest.raises(study_thread_service.StudyThreadError) as excinfo:
        study_thread_service.get_challenge_submission(
            thread["id"], challenge["promptId"], db_path=db_path
        )
    assert excinfo.value.code == "RESOURCE_NOT_FOUND"
    assert excinfo.value.status == 404
    assert study_thread_service.get_thread_bundle(thread["id"], db_path=db_path)[
        "latestSubmission"
    ] is None


def test_a_new_challenge_never_serves_the_previous_answer(db_path: Path) -> None:
    thread = _thread(db_path)
    first = _challenge(
        db_path,
        thread,
        key="challenge-1",
        prompt="图 3 的结论边界是什么？",
        revision=1,
    )
    study_thread_service.submit_challenge(
        thread["id"],
        first["promptId"],
        db_path=db_path,
        idempotency_key="submit-1",
        answer_text="第一题的答案。",
    )
    bundle = study_thread_service.get_thread_bundle(thread["id"], db_path=db_path)
    second = _challenge(
        db_path,
        thread,
        key="challenge-2",
        prompt="换成 /26，192.168.1.62 和 192.168.1.65 的网络地址各是什么？",
        revision=bundle["thread"]["revision"],
    )
    assert second["promptId"] != first["promptId"]

    # The new prompt has no answer yet — and reading the old prompt still gives the
    # old answer, bound by prompt id (no cross-prompt leak in either direction).
    with pytest.raises(study_thread_service.StudyThreadError):
        study_thread_service.get_challenge_submission(
            thread["id"], second["promptId"], db_path=db_path
        )
    old = study_thread_service.get_challenge_submission(
        thread["id"], first["promptId"], db_path=db_path
    )
    assert old["answerText"] == "第一题的答案。"
    assert old["promptId"] == first["promptId"]

    study_thread_service.submit_challenge(
        thread["id"],
        second["promptId"],
        db_path=db_path,
        idempotency_key="submit-2",
        answer_text="62 在 0–63，网络地址 192.168.1.0；65 在 64–127，网络地址 192.168.1.64。",
    )
    latest = study_thread_service.get_thread_bundle(thread["id"], db_path=db_path)[
        "latestSubmission"
    ]
    assert latest["promptId"] == second["promptId"]
    assert latest["answerText"].startswith("62 在 0–63")
    assert "192.168.1.64" in latest["answerText"]


def test_model_commentary_attaches_to_the_saved_answer_and_is_retriable(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    thread = _thread(db_path)
    challenge = _challenge(
        db_path,
        thread,
        key="challenge-comment",
        prompt="两台主机 192.168.1.20 和 192.168.2.50 都用 /24，是否同网？",
        revision=1,
    )
    submitted = study_thread_service.submit_challenge(
        thread["id"],
        challenge["promptId"],
        db_path=db_path,
        idempotency_key="submit-comment",
        answer_text="网络地址分别是 192.168.1.0 和 192.168.2.0，所以不同网。",
    )["submission"]

    client = RecordingClient()
    monkeypatch.setattr(
        study_thread_coaching, "require_client", lambda **_kwargs: (client, "fixture")
    )
    recorded = study_thread_service.record_challenge_feedback(
        thread["id"], challenge["promptId"], db_path=db_path
    )
    assert recorded["status"] == "applied"
    assert recorded["feedback"]["responseId"] == submitted["responseId"]
    assert recorded["feedback"]["sourceType"] == "model_inference"
    assert recorded["feedback"]["modelRef"] == "fixture"
    # What the model saw is the same saved answer and the same hint fact.
    assert "192.168.1.0" in client.calls[-1]

    # A second request is answered from the saved snapshot: no second generation,
    # no second response.
    again = study_thread_service.record_challenge_feedback(
        thread["id"], challenge["promptId"], db_path=db_path
    )
    assert again["status"] == "already_applied"
    assert again["feedback"]["id"] == recorded["feedback"]["id"]
    assert len(client.calls) == 1

    snapshot = study_thread_service.get_challenge_submission(
        thread["id"], challenge["promptId"], db_path=db_path
    )
    assert [item["id"] for item in snapshot["feedbacks"]] == [recorded["feedback"]["id"]]
    assert snapshot["answerText"] == submitted["answerText"]
    assert snapshot["formalJudgement"] == submitted["formalJudgement"]


def test_direct_commentary_request_allows_feedback_without_a_next_step(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#744: the real feedback path sends the non-forcing direct prompt.

    The saved answer's direct commentary is a separate model call (not the coach
    review run). A feedback that ends at one verifiable point has no question or
    next step and is stored verbatim; the request sent to the model must allow
    that and must carry the existing stop instruction.
    """
    thread = _thread(db_path)
    challenge = _challenge(
        db_path,
        thread,
        key="challenge-direct-no-next-step",
        prompt="比较 > 和 >= 的边界",
        revision=1,
    )
    pure_feedback = "你把第二步的边界条件写成了严格大于；原文是大于等于。"
    study_thread_service.submit_challenge(
        thread["id"],
        challenge["promptId"],
        db_path=db_path,
        idempotency_key="submit-direct-no-next-step",
        answer_text="第二步用严格大于即可。",
    )
    client = RecordingClient(pure_feedback)
    monkeypatch.setattr(
        study_thread_coaching, "require_client", lambda **_kwargs: (client, "fixture")
    )

    recorded = study_thread_service.record_challenge_feedback(
        thread["id"], challenge["promptId"], db_path=db_path
    )

    assert recorded["status"] == "applied"
    assert recorded["feedback"]["body"] == pure_feedback
    [question] = client.questions
    assert "给出一个下一步追问" not in question
    assert "只指出一个" in question
    assert "到这里结束" in question
    assert "不强制" in question
    assert "讲完就停" in question
    assert "不要再安排下一步" in question


def test_the_commentary_follows_the_thread_conversation(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#520: commentary on a thread's answer is that thread's dialogue upstream.

    The command already holds the thread id the API gave it, so it resolves that
    thread's conversation itself instead of growing a parameter that would restate
    an identity already in hand. The DSH run of the same thread pins the same id.
    """
    thread = _thread(db_path)
    challenge = _challenge(
        db_path,
        thread,
        key="challenge-comment-conversation",
        prompt="两台主机 192.168.1.20 和 192.168.2.50 都用 /24，是否同网？",
        revision=1,
    )
    study_thread_service.submit_challenge(
        thread["id"],
        challenge["promptId"],
        db_path=db_path,
        idempotency_key="submit-comment-conversation",
        answer_text="网络地址分别是 192.168.1.0 和 192.168.2.0，所以不同网。",
    )
    thread_conversation = thread["conversationId"]
    assert thread_conversation
    seen: list[str | None] = []

    def _require_client(conversation_id: str | None = None):
        seen.append(conversation_id)
        return RecordingClient(), "fixture"

    monkeypatch.setattr(study_thread_coaching, "require_client", _require_client)

    recorded = study_thread_service.record_challenge_feedback(
        thread["id"], challenge["promptId"], db_path=db_path
    )

    assert recorded["status"] == "applied"
    assert seen == [thread_conversation]
    assert thread_conversation != provider_headers.default_session_id()


def test_failed_model_commentary_keeps_the_answer_readable_and_exportable(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    thread = _thread(db_path)
    challenge = _challenge(
        db_path,
        thread,
        key="challenge-failure",
        prompt="换成 /22，192.168.2.50 的网络地址是什么？",
        revision=1,
    )
    submitted = study_thread_service.submit_challenge(
        thread["id"],
        challenge["promptId"],
        db_path=db_path,
        idempotency_key="submit-failure",
        answer_text="192.168.0.0。",
    )["submission"]

    class BlankClient(RecordingClient):
        def answer_with_context(
        self, *, question: str, context: str, **kwargs: object
    ) -> str:
            self.calls.append(context)
            return "   "

    monkeypatch.setattr(
        study_thread_coaching, "require_client", lambda **_kwargs: (BlankClient(), "fixture")
    )
    with pytest.raises(study_thread_service.StudyThreadError) as excinfo:
        study_thread_service.record_challenge_feedback(
            thread["id"], challenge["promptId"], db_path=db_path
        )
    assert excinfo.value.code == "MODEL_COMMENTARY_FAILED"
    assert excinfo.value.status == 503

    # The answer and the judgement are still there, and no fake commentary exists.
    snapshot = study_thread_service.get_challenge_submission(
        thread["id"], challenge["promptId"], db_path=db_path
    )
    assert snapshot["answerText"] == submitted["answerText"]
    assert snapshot["responseId"] == submitted["responseId"]
    assert snapshot["formalJudgement"]["source"] == "not_judged"
    assert snapshot["feedbacks"] == []
    assert study_thread_service.get_thread_bundle(thread["id"], db_path=db_path)[
        "latestSubmission"
    ]["answerText"] == submitted["answerText"]

    def unavailable(**_kwargs):
        raise ModelUnavailable(reason="no_key", settings_path="/settings/agent")

    monkeypatch.setattr(study_thread_coaching, "require_client", unavailable)
    with pytest.raises(study_thread_service.StudyThreadError) as excinfo:
        study_thread_service.record_challenge_feedback(
            thread["id"], challenge["promptId"], db_path=db_path
        )
    assert excinfo.value.code == "MODEL_NOT_CONFIGURED"

    # A later successful retry binds to the *same* saved answer.
    client = RecordingClient("点评：网络地址算对了，可以补一句掩码长度的影响。")
    monkeypatch.setattr(
        study_thread_coaching, "require_client", lambda **_kwargs: (client, "fixture")
    )
    retried = study_thread_service.record_challenge_feedback(
        thread["id"], challenge["promptId"], db_path=db_path
    )
    assert retried["feedback"]["responseId"] == submitted["responseId"]
    snapshot = study_thread_service.get_challenge_submission(
        thread["id"], challenge["promptId"], db_path=db_path
    )
    assert snapshot["responseId"] == submitted["responseId"]
    assert len(snapshot["feedbacks"]) == 1


def test_snapshot_reads_stay_pure_and_survive_lost_artifact(db_path: Path) -> None:
    thread = _thread(db_path)
    challenge = _challenge(
        db_path,
        thread,
        key="challenge-pure",
        prompt="图 3 能支持什么结论？",
        revision=1,
    )
    study_thread_service.submit_challenge(
        thread["id"],
        challenge["promptId"],
        db_path=db_path,
        idempotency_key="submit-pure",
        answer_text="只支持相关性。",
    )
    note_service.soft_delete_note(thread["noteId"], db_path=db_path)

    before = study_thread_service.get_thread_bundle(thread["id"], db_path=db_path)
    again = study_thread_service.get_challenge_submission(
        thread["id"], challenge["promptId"], db_path=db_path
    )
    after = study_thread_service.get_thread_bundle(thread["id"], db_path=db_path)

    assert before == after  # reads write nothing
    assert after["artifactNoteState"]["status"] == "deleted"
    assert after["latestSubmission"]["answerText"] == "只支持相关性。"
    assert again["answerText"] == "只支持相关性。"


def test_same_tick_challenges_keep_their_real_order(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Timestamps are second-precision: two challenges can share one.

    Ordering them by the random challenge UUID made ``latestSubmission`` flaky
    (a fixed-clock run could still serve the first answer after the second
    submit). The per-thread ``sequence`` is the durable order, so this test pins
    the clock and reads the bundle several times.
    """
    frozen = "2026-11-18T05:00:00+00:00"
    monkeypatch.setattr(study_thread_service, "_now", lambda: frozen)
    monkeypatch.setattr(review_session_service, "_now", lambda: frozen)

    thread = _thread(db_path)
    first = _challenge(
        db_path,
        thread,
        key="challenge-tick-1",
        prompt="两台主机 192.168.1.20 和 192.168.2.50 都用 /24，是否同网？",
        revision=1,
    )
    study_thread_service.submit_challenge(
        thread["id"],
        first["promptId"],
        db_path=db_path,
        idempotency_key="submit-tick-1",
        answer_text="不同网：192.168.1.0 与 192.168.2.0。",
    )
    second = _challenge(
        db_path,
        thread,
        key="challenge-tick-2",
        prompt="换成 /22，两台主机的网络地址各是什么？",
        revision=study_thread_service.get_thread_bundle(thread["id"], db_path=db_path)[
            "thread"
        ]["revision"],
    )
    study_thread_service.submit_challenge(
        thread["id"],
        second["promptId"],
        db_path=db_path,
        idempotency_key="submit-tick-2",
        answer_text="都落在 192.168.0.0/22。",
    )

    # Every challenge of this thread shares the frozen timestamp, so only the
    # sequence can tell which answer is newer. Read the production ordering path
    # (``list_challenges``), not a query written inside the test.
    with _conn(db_path) as conn:
        ordering = repo.list_challenges(conn, thread["id"])
        active = repo.find_active_challenge(conn, thread["id"])
        timestamps = {
            row["created_at"] for row in repo.list_challenges(conn, thread["id"])
        }
    assert [row["prompt_id"] for row in ordering] == [
        second["promptId"],
        first["promptId"],
    ]
    assert active is None
    assert timestamps == {frozen}

    for _ in range(5):
        latest = study_thread_service.get_thread_bundle(thread["id"], db_path=db_path)[
            "latestSubmission"
        ]
        assert latest["promptId"] == second["promptId"]
        assert latest["answerText"] == "都落在 192.168.0.0/22。"
