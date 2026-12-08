"""The commentary claim is an OS lock, so it reaches the other processes too.

D-11 (``test_study_thread_challenge_lifecycle.py``) proves the claim inside one
process: two threads, one generation, 409 for the loser. A process-local set
cannot do more than that - every process holds its own copy - so two backend
processes serving the same answer each paid for a generation. The claim is now an
exclusive OS lock on one file per answer (``app/services/os_file_lock.py``), and
these tests run the *real* service in a *real* second process to show it:

* the second process is refused with the same 409 the thread-level claim uses;
* a holder killed with ``os._exit`` (no ``finally``, no release) leaves neither a
  live claim nor a lock file that blocks the next caller - the kernel dropped the
  lock with the process, and the leftover file only names it;
* claims are per answer, so two different answers never wait for each other.
"""
from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path

import pytest

from app.services import study_thread_challenge_feedback as feedback
from app.services import study_thread_service
from app.services.study_thread_common import StudyThreadError
from app.storage import database

BACKEND_DIR = Path(__file__).resolve().parent.parent

# Run in its own OS process: the claim has to be taken by the kernel, not by this
# test's copy of the module. The generation is held open until the parent says so
# (``go_path``), which is what makes the overlap real instead of timed.
_CLAIM_CHILD = '''
import json
import os
import sys
import time
from pathlib import Path

(
    backend_dir,
    db_path,
    thread_id,
    prompt_id,
    log_path,
    ready_path,
    go_path,
    mode,
) = sys.argv[1:9]
sys.path.insert(0, backend_dir)

from app.services import study_thread_challenge_feedback as feedback
from app.services.study_thread_common import StudyThreadError

log_path, ready_path, go_path = Path(log_path), Path(ready_path), Path(go_path)


def comment(*, prompt_body, answer_text, hint_used, conversation_id=None):
    with log_path.open("a", encoding="utf-8") as handle:
        handle.write("generation\\n")
    ready_path.write_text("holding", encoding="utf-8")
    if mode == "die":
        # No finally, no release, no unlock: exactly what a killed holder leaves.
        os._exit(9)
    deadline = time.time() + 120
    while not go_path.exists():
        if time.time() > deadline:
            raise SystemExit("the parent never released the generation")
        time.sleep(0.02)
    return "子进程生成的点评", "model-ref-child"


try:
    result = feedback.record_challenge_feedback(
        thread_id, prompt_id, db_path=Path(db_path), comment=comment
    )
    print(json.dumps({"status": result["status"]}), flush=True)
except StudyThreadError as exc:
    print(json.dumps({
        "code": exc.code,
        "status": exc.status,
        "reason": exc.details.get("reason"),
    }), flush=True)
'''


@pytest.fixture()
def db_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "index" / "zhifan.sqlite3"
    monkeypatch.setattr(database, "get_default_database_path", lambda: path)
    database.init_database(path)
    return path


def _answered_thread(db_path: Path, suffix: str) -> tuple[str, str]:
    """One thread with one saved answer; returns ``(threadId, promptId)``."""
    thread = study_thread_service.create_thread(
        db_path=db_path,
        problem_statement=f"准备实验报告汇报 {suffix}",
        idempotency_key=f"create-{suffix}",
    )["bundle"]["thread"]
    challenge = study_thread_service.start_challenge(
        thread["id"],
        db_path=db_path,
        idempotency_key=f"challenge-{suffix}",
        expected_thread_revision=int(thread["revision"]),
        mode="manual",
        prompt_body="解释图 3 展示的因果链。",
    )["challenge"]
    study_thread_service.submit_challenge(
        thread["id"],
        challenge["promptId"],
        db_path=db_path,
        idempotency_key=f"submit-{suffix}",
        answer_text="图 3 有两个变量，因果链从中断处开始。",
    )
    return thread["id"], challenge["promptId"]


class _Holder:
    """A second OS process holding one answer's claim until ``release()``."""

    def __init__(self, tmp_path: Path, db_path: Path, thread_id: str, prompt_id: str, mode: str) -> None:
        self.log = tmp_path / f"generations-{mode}.log"
        self.ready = tmp_path / f"ready-{mode}"
        self.go = tmp_path / f"go-{mode}"
        self.process = subprocess.Popen(
            [
                sys.executable,
                "-c",
                _CLAIM_CHILD,
                str(BACKEND_DIR),
                str(db_path),
                thread_id,
                prompt_id,
                str(self.log),
                str(self.ready),
                str(self.go),
                mode,
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )

    def wait_until_holding(self, timeout: float = 120) -> None:
        deadline = time.time() + timeout
        while not self.ready.exists():
            if self.process.poll() is not None:
                raise AssertionError(
                    f"the child exited before it generated: {self.process.communicate()}"
                )
            if time.time() > deadline:
                raise AssertionError("the child never reached its generation")
            time.sleep(0.02)

    def release(self) -> list[dict]:
        self.go.write_text("go", encoding="utf-8")
        return self.finish()

    def finish(self) -> list[dict]:
        out, err = self.process.communicate(timeout=180)
        return [json.loads(line) for line in out.splitlines() if line.strip()]

    def generation_count(self) -> int:
        if not self.log.exists():
            return 0
        return len([line for line in self.log.read_text(encoding="utf-8").splitlines() if line])

    def close(self) -> None:
        if self.process.poll() is None:
            self.go.write_text("go", encoding="utf-8")
            self.process.kill()
            self.process.communicate(timeout=60)


def _parent_comment(log: Path):
    def comment(
        *, prompt_body: str, answer_text: str, hint_used: bool, conversation_id=None
    ):
        with log.open("a", encoding="utf-8") as handle:
            handle.write("generation\n")
        return "父进程生成的点评", "model-ref-parent"

    return comment


def test_a_second_process_is_refused_and_only_one_generation_happens(
    tmp_path: Path, db_path: Path
) -> None:
    """While another process generates, this one is refused with the same 409.

    The refusal is not the point by itself: what has to hold is that the second
    process costs no generation at all, and that the answer is readable again
    once the holder has written its commentary.
    """
    thread_id, prompt_id = _answered_thread(db_path, "cross")
    holder = _Holder(tmp_path, db_path, thread_id, prompt_id, "hold")
    try:
        holder.wait_until_holding()

        with pytest.raises(StudyThreadError) as refused:
            feedback.record_challenge_feedback(
                thread_id,
                prompt_id,
                db_path=db_path,
                comment=_parent_comment(holder.log),
            )
        assert refused.value.code == "IDEMPOTENCY_CONFLICT"
        assert refused.value.status == 409
        assert refused.value.details["reason"] == "feedback_in_flight"

        assert holder.release() == [{"status": "applied"}]
    finally:
        holder.close()

    assert holder.generation_count() == 1

    # The commentary the holder wrote is what this process now reads, and reading
    # it costs no generation either.
    replayed = feedback.record_challenge_feedback(
        thread_id, prompt_id, db_path=db_path, comment=_parent_comment(holder.log)
    )
    assert replayed["status"] == "already_applied"
    assert replayed["feedback"]["modelRef"] == "model-ref-child"
    assert holder.generation_count() == 1


def test_a_holder_that_dies_leaves_no_claim_behind(
    tmp_path: Path, db_path: Path
) -> None:
    """A killed holder must not own the answer forever.

    ``os._exit`` in the middle of the generation skips every ``finally``: the lock
    file stays on disk and nothing in this process ever releases it. The next call
    has to claim the answer and generate, which is only true because the lock is
    owned by the OS and dropped with the dead process.
    """
    thread_id, prompt_id = _answered_thread(db_path, "crash")
    submission = study_thread_service.get_challenge_submission(
        thread_id, prompt_id, db_path=db_path
    )
    lock_file = feedback._claim_path(db_path, str(submission["responseId"]))

    holder = _Holder(tmp_path, db_path, thread_id, prompt_id, "die")
    try:
        holder.wait_until_holding()
        assert holder.finish() == []
    finally:
        holder.close()
    assert holder.process.returncode == 9
    assert holder.generation_count() == 1
    # The residual file is still there - and it is not a claim, only a name.
    assert lock_file.exists()

    after_crash = feedback.record_challenge_feedback(
        thread_id, prompt_id, db_path=db_path, comment=_parent_comment(holder.log)
    )
    assert after_crash["status"] == "applied"
    assert after_crash["feedback"]["modelRef"] == "model-ref-parent"
    assert holder.generation_count() == 2
    # The file is a name, not a claim: it stays, and that is what keeps the release
    # free of the unlink window (see ``os_file_lock``). What must not stay is a
    # claim - the next caller above generated, so it was not refused.
    assert lock_file.exists()


def test_one_answer_is_one_claim_however_its_database_is_spelled(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A relative and an absolute spelling of one database are one claim.

    Two backend processes can name the same SQLite file differently. The claim
    path has to follow the file, not the spelling, or both processes generate.
    """
    thread_id, prompt_id = _answered_thread(db_path, "spelling")
    submission = study_thread_service.get_challenge_submission(
        thread_id, prompt_id, db_path=db_path
    )
    response_id = str(submission["responseId"])

    absolute = feedback._claim_path(db_path, response_id)
    monkeypatch.chdir(db_path.parent.parent)
    relative = feedback._claim_path(
        Path(db_path.parent.name) / db_path.name, response_id
    )

    assert relative == absolute


def test_claims_for_different_answers_never_block_each_other(
    tmp_path: Path, db_path: Path
) -> None:
    """Two answers are two claims: one being generated never refuses the other."""
    held_thread, held_prompt = _answered_thread(db_path, "held")
    free_thread, free_prompt = _answered_thread(db_path, "free")

    holder = _Holder(tmp_path, db_path, held_thread, held_prompt, "hold")
    try:
        holder.wait_until_holding()

        other = feedback.record_challenge_feedback(
            free_thread,
            free_prompt,
            db_path=db_path,
            comment=_parent_comment(holder.log),
        )
        assert other["status"] == "applied"
        assert other["feedback"]["modelRef"] == "model-ref-parent"

        assert holder.release() == [{"status": "applied"}]
    finally:
        holder.close()

    assert holder.generation_count() == 2
