"""The real-flow smoke script must stay runnable, must never leak a key, and must
not read a PASS out of evidence that holds without the fact under test (#685).

The three negative controls at the bottom of this file are the acceptance for
#685: a run that ended ``failed``, a card bound to an existing question, and a
historical schedule/FSRS row for the same question must each make the scenario
FAIL. They drive the script's own verdict functions with injected data, because
a real model cannot be asked to fail on cue.
"""

from __future__ import annotations

import functools
import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "verify-real-flow.py"

QUESTION_ID = "question-coach-1"
EXISTING_QUESTION_ID = "question-existing-1"
CARD_STEM = "第三次握手的第三步确认了什么？"
CARD_ARTIFACT_ID = "artifact-1"
THIS_ATTEMPT = "attempt-this-submission"
THIS_SCHEDULE = "review-schedule-this-submission"
THIS_REVIEW_SESSION = f"review-session-openui-{CARD_ARTIFACT_ID}-r1"


@functools.lru_cache(maxsize=1)
def _script():
    """The script as a module: its verdicts are the thing under test."""

    spec = importlib.util.spec_from_file_location("verify_real_flow_script", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    # Register before executing: the script's ``@dataclass`` looks its own module
    # up in ``sys.modules`` (dataclasses resolves annotations that way).
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _source() -> str:
    return SCRIPT.read_text(encoding="utf-8")


def _step_source(name: str, next_name: str) -> str:
    """One step's body, so a structural rule can be asserted where it lives."""

    source = _source()
    start = source.index(f"def {name}(")
    end = source.index(f"def {next_name}(", start)
    return source[start:end]


def _traffic(*calls: dict) -> dict:
    """One event page holding the given ``tool_proposed`` payloads."""

    return {
        "events": [
            {"seq": index + 1, "type": "tool_proposed", "payload": call}
            for index, call in enumerate(calls)
        ],
        "complete": True,
    }


def _created_call(stem: str = CARD_STEM) -> dict:
    """``artifact.create`` the shape that writes the question it asks."""

    return {
        "tool": "artifact_create",
        "arguments": {
            "title": "握手第三步",
            "blocks": [{"id": "el_1", "component": "choice", "props": {"prompt": "?"}}],
            "practiceQuestion": {
                "type": "single_choice",
                "stem": stem,
                "options": [
                    {"key": "A", "text": "确认对方的初始序列号"},
                    {"key": "B", "text": "关闭连接"},
                ],
                "correctKeys": ["A"],
            },
        },
    }


def _bound_call(question_id: str = EXISTING_QUESTION_ID) -> dict:
    """``artifact.create`` the shape that binds a question that already exists."""

    return {
        "tool": "artifact_create",
        "arguments": {
            "title": "握手第三步",
            "blocks": [{"id": "el_1", "component": "choice", "props": {"prompt": "?"}}],
            "questionId": question_id,
        },
    }


def _card(question_id: str = QUESTION_ID, artifact_id: str = CARD_ARTIFACT_ID) -> dict:
    return {"artifactId": artifact_id, "practiceQuestionId": question_id}


def _question(
    *,
    question_id: str = QUESTION_ID,
    stem: str = CARD_STEM,
    question_type: str = "single_choice",
    options: tuple[str, ...] = ("A", "B", "C", "D"),
    correct: tuple[str, ...] = ("A",),
) -> dict:
    return {
        "artifactId": CARD_ARTIFACT_ID,
        "questionId": question_id,
        "type": question_type,
        "stem": stem,
        "options": list(options),
        "correct": list(correct),
    }


def _review_verdict(**overrides: object) -> tuple[bool, str, dict]:
    inputs: dict = {
        "question_id": QUESTION_ID,
        "card_question": QUESTION_ID,
        "attempt_id": THIS_ATTEMPT,
        "attempt_question": QUESTION_ID,
        "attempt_result": "wrong",
        "review": {"scheduleId": THIS_SCHEDULE, "sessionId": THIS_REVIEW_SESSION},
        "schedule_row": {
            "id": THIS_SCHEDULE,
            "sessionId": THIS_REVIEW_SESSION,
            "conceptId": f"practice:{QUESTION_ID}",
            "dueAt": None,
        },
        "all_schedule_concepts": [f"practice:{QUESTION_ID}"],
        "fsrs_rows": [
            {
                "attemptId": THIS_ATTEMPT,
                "questionId": QUESTION_ID,
                "cardId": "release:unit-1",
                "dueAt": "2026-12-17T00:00:00+00:00",
            }
        ],
        "evidence": {},
    }
    inputs.update(overrides)
    return _script().card_review_verdict(**inputs)


# -- the existing contract: runnable, honest without a key, no key echoed -----


def test_script_help_lists_every_step_it_drives() -> None:
    result = subprocess.run(
        [sys.executable, str(SCRIPT), "--help"],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0, result.stderr
    for flag in ("--base-url", "--api-key", "--model", "--dsh-bin", "--fixture", "--keep"):
        assert flag in result.stdout


def test_missing_key_is_a_blocker_not_a_crash(tmp_path: Path) -> None:
    # Inherit the rest of the environment on purpose: the interpreter needs it
    # (a CI venv finds libpython through LD_LIBRARY_PATH), and a hand-built
    # minimal env tests the wrong thing - the child would fail to start at all.
    env = {**os.environ, "HOME": str(tmp_path)}
    env.pop("ZHIFAN_REAL_API_KEY", None)
    result = subprocess.run(
        [sys.executable, str(SCRIPT)],
        capture_output=True,
        text=True,
        timeout=60,
        env=env,
    )
    assert result.returncode != 0
    assert "BLOCKED" in result.stderr + result.stdout
    assert "no provider key" in result.stderr + result.stdout


def test_key_is_reported_as_a_length_and_never_echoed() -> None:
    source = _source()
    assert "def redact(" in source
    # Every print of the key goes through redact().
    assert 'print(f"key        {redact(api_key)}")' in source
    assert '"apiKey": redact(api_key)' in source


# -- assertions that must not shrink -----------------------------------------


def test_coach_card_scenario_still_runs_every_step_it_used_to() -> None:
    assert _script().SCENARIO_STEPS["coach-card"] == (
        "launch",
        "capability",
        "provider",
        "import",
        "units",
        "thread",
        "coach-card",
        "card-answer",
        "card-review",
    )


def test_the_steps_decide_only_through_the_verdict_functions() -> None:
    """No second, weaker copy of the judgement may live in the step bodies."""

    coach_card = _step_source("step_coach_card", "step_card_answer")
    assert "return coach_card_verdict(" in coach_card
    assert "return True, " not in coach_card

    explainer = _step_source("step_explainer", "step_pack")
    assert "ok, detail, payload = explainer_verdict(body=body)" in explainer
    assert "return True, " not in explainer

    card_review = _step_source("step_card_review", "step_launch")
    assert "ok, detail, payload = card_review_verdict(" in card_review
    # The #680 form of the schedule check: any row for this question was enough.
    assert "and expected in scopes" not in card_review


def test_a_run_that_did_not_complete_is_not_searched_for_a_card() -> None:
    coach_card = _step_source("step_coach_card", "step_card_answer")
    assert 'if run_state != "completed":' in coach_card
    # The gate must come before the artifact lookup, not after it.
    assert coach_card.index('if run_state != "completed":') < coach_card.index(
        "FROM artifacts WHERE run_id"
    )


# -- what a pass looks like --------------------------------------------------


def _explainer_body(
    *,
    html: str,
    demo_shape: str = "process",
    status: str = "generated",
    provenance: str = "model",
    artifact_id: str = "artifact-1",
) -> dict:
    return {
        "status": status,
        "provenance": provenance,
        "demoShape": demo_shape,
        "artifact": {
            "artifactId": artifact_id,
            "kind": "interactive_html",
            "document": {"html": html, "demoShape": demo_shape},
        },
    }


def _process_html(scene: dict) -> str:
    data = {
        "runtime": "zhifan-generic-explainer",
        "runtimeVersion": 1,
        "kind": "process",
        "scene": scene,
    }
    if isinstance(scene.get("modes"), list):
        ids = [
            f"mode-{index}-msg-{position}"
            for index, mode in enumerate(scene["modes"])
            for position in range(1, len(mode.get("steps") or []) + 1)
        ]
    else:
        ids = [f"msg-{position}" for position in range(1, len(scene.get("steps") or []) + 1)]
    tags = "".join(f'<g id="{item}"></g>' for item in ids)
    return (
        '<script type="application/json" id="explainer-data">'
        + json.dumps(data, ensure_ascii=False)
        + "</script>"
        + tags
    )


def test_explainer_verdict_accepts_generic_process_with_and_without_modes() -> None:
    scene = {
        "kind": "process",
        "entities": [{"id": "a", "name": "A"}, {"id": "b", "name": "B"}],
        "steps": [
            {"from": "a", "to": "b", "label": "one"},
            {"from": "b", "to": "a", "label": "two"},
            {"from": "a", "to": "b", "label": "three"},
        ],
    }
    ok, detail, payload = _script().explainer_verdict(
        body=_explainer_body(html=_process_html(scene))
    )
    assert ok, detail
    assert "units=3" in detail
    assert "renderedArrows=3" in detail
    assert payload["expectedIds"] == ["msg-1", "msg-2", "msg-3"]

    modes = {
        "kind": "process",
        "entities": [{"id": "a", "name": "A"}, {"id": "b", "name": "B"}],
        "modes": [
            {
                "label": "three-way",
                "steps": [
                    {"from": "a", "to": "b", "label": "syn"},
                    {"from": "b", "to": "a", "label": "syn-ack"},
                ],
            },
            {
                "label": "four-way",
                "steps": [{"from": "a", "to": "b", "label": "fin"}],
            },
        ],
    }
    ok, detail, payload = _script().explainer_verdict(
        body=_explainer_body(html=_process_html(modes))
    )
    assert ok, detail
    assert "units=3" in detail
    assert payload["expectedIds"] == [
        "mode-0-msg-1",
        "mode-0-msg-2",
        "mode-1-msg-1",
    ]


def test_explainer_verdict_still_accepts_the_legacy_mechanism_shape() -> None:
    data = {
        "demo": {
            "messages": [
                {"from": "a", "to": "b", "label": "syn"},
                {"from": "b", "to": "a", "label": "syn-ack"},
            ]
        }
    }
    html = (
        '<script type="application/json" id="explainer-data">'
        + json.dumps(data, ensure_ascii=False)
        + "</script>"
        + '<g id="msg-1"></g><g id="msg-2"></g>'
    )
    ok, detail, _payload = _script().explainer_verdict(
        body=_explainer_body(html=html, demo_shape="mechanism")
    )
    assert ok, detail
    assert "units=2" in detail


def test_explainer_verdict_rejects_missing_rendering_and_wrong_shape() -> None:
    scene = {
        "kind": "process",
        "entities": [{"id": "a", "name": "A"}, {"id": "b", "name": "B"}],
        "steps": [
            {"from": "a", "to": "b", "label": "one"},
            {"from": "b", "to": "a", "label": "two"},
        ],
    }
    html = _process_html(scene)
    broken = html.replace('<g id="msg-2"></g>', "")
    for body in (
        _explainer_body(html=broken),
        _explainer_body(html=html, demo_shape="mechanism"),
        _explainer_body(html=html, demo_shape="steps"),
        _explainer_body(html=html, provenance="fixture"),
        _explainer_body(html=html, status="failed"),
    ):
        ok, _detail, _payload = _script().explainer_verdict(body=body)
        assert ok is False


def test_a_completed_run_that_created_its_question_passes() -> None:
    verdict, detail, payload = _script().coach_card_verdict(
        run_id="run-1",
        run_state="completed",
        events=_traffic(_created_call()),
        views=[_card()],
        question=_question(),
        observed={"calls": 3, "seconds": 12.5},
    )
    assert verdict is True, detail
    assert "state=completed" in detail
    assert "created=1 bound=0" in detail
    assert payload["shapes"]["created"][0]["stemChars"] == len(CARD_STEM)
    # Evidence keeps the shape, not a second copy of the learner-visible stem.
    assert "stem" not in payload["shapes"]["created"][0]


def test_the_submissions_own_attempt_and_schedule_row_pass() -> None:
    verdict, detail, payload = _review_verdict()
    assert verdict is True, detail
    assert payload["failed"] == []
    assert all(payload["checks"].values())


# -- negative control (a): the run must end `completed` ----------------------


def test_negative_control_a_a_failed_run_cannot_pass_on_the_card_it_left() -> None:
    for terminal in ("failed", "cancelled", "interrupted", "running"):
        verdict, detail, _payload = _script().coach_card_verdict(
            run_id="run-a",
            run_state=terminal,
            # Everything a pass needs is present - the card, the created question,
            # a closed option set. The terminal state alone must sink it.
            events=_traffic(_created_call()),
            views=[_card()],
            question=_question(),
        )
        assert verdict is False, terminal
        assert f"state={terminal}" in detail, detail
        assert "completed" in detail, detail


def test_negative_control_a_the_failed_run_stops_before_looking_for_a_card() -> None:
    """A failed run leaves ``views``/``question`` empty, so no card is read at all."""

    verdict, detail, payload = _script().coach_card_verdict(
        run_id="run-a2",
        run_state="failed",
        events=_traffic(_created_call()),
        views=[],
        question=None,
    )
    assert verdict is False
    assert "artifacts=0" in detail
    assert "没有写出带题面 id 的卡片" not in detail  # the reason is the state, not a card
    assert "运行终态不是 completed" in detail


# -- negative control (b): the question must be created by this run ----------


def test_negative_control_b_binding_an_existing_question_fails() -> None:
    verdict, detail, payload = _script().coach_card_verdict(
        run_id="run-b",
        run_state="completed",
        events=_traffic(_bound_call()),
        views=[_card(EXISTING_QUESTION_ID)],
        # The bound question is a perfectly decidable closed-option question. The
        # only thing wrong is that this run did not write it.
        question=_question(question_id=EXISTING_QUESTION_ID),
    )
    assert verdict is False, detail
    assert "questionId 绑定形态" in detail, detail
    assert EXISTING_QUESTION_ID in detail
    assert payload["shapes"]["created"] == []
    assert payload["shapes"]["bound"][0]["questionId"] == EXISTING_QUESTION_ID


def test_negative_control_b_no_artifact_create_call_at_all_fails() -> None:
    verdict, detail, _payload = _script().coach_card_verdict(
        run_id="run-b2",
        run_state="completed",
        events=_traffic(),
        views=[_card()],
        question=_question(),
    )
    assert verdict is False
    assert "没有 artifact_create 的调用记录" in detail, detail


def test_a_created_question_that_is_not_the_one_the_card_asks_fails() -> None:
    verdict, detail, _payload = _script().coach_card_verdict(
        run_id="run-b3",
        run_state="completed",
        events=_traffic(_created_call("另一道题的题干")),
        views=[_card()],
        question=_question(),
    )
    assert verdict is False
    assert "题面与本次创建的题面都不一致" in detail, detail


def test_question_shapes_are_read_from_the_runs_own_events() -> None:
    """"created" and "bound" are different facts, and both are reported."""

    created, bound = _script().artifact_create_proposals(
        _traffic(_created_call(), _bound_call("question-2"))
    )
    assert [record["type"] for record in created] == ["single_choice"]
    assert [record["questionId"] for record in bound] == ["question-2"]
    # A dotted spelling of the same tool counts as the same tool.
    dotted, _none = _script().artifact_create_proposals(
        _traffic({**(_created_call()), "tool": "artifact.create"})
    )
    assert len(dotted) == 1



WIRE_ARTIFACT_CREATE = "mcp__zhifan__artifact_create"


def _wire(call: dict) -> dict:
    """The same call shaped the way a real run records it.

    Both facts come from run ``real-flow/20261212-122311``: the tool name carries
    the MCP prefix, and ``arguments`` is the JSON *string* the runtime reported —
    the shape ``backend/tests/fixtures/fake_dsh_runtime.py`` calls "live DSH".
    """

    arguments = call["arguments"]
    return {
        **call,
        "tool": WIRE_ARTIFACT_CREATE,
        "arguments": json.dumps(arguments, ensure_ascii=False),
    }


def test_the_wire_name_a_real_run_records_still_counts_as_the_created_question() -> None:
    created, bound = _script().artifact_create_proposals(_traffic(_wire(_created_call())))
    assert [record["stem"] for record in created] == [CARD_STEM]
    assert bound == []

    verdict, detail, _payload = _script().coach_card_verdict(
        run_id="run-wire",
        run_state="completed",
        events=_traffic(_wire(_created_call())),
        views=[_card()],
        question=_question(),
    )
    assert verdict is True, detail
    assert "created=1 bound=0" in detail


def test_both_recorded_argument_encodings_describe_the_same_call() -> None:
    """An object and its JSON-text form are one call, not two facts."""

    as_object, _none = _script().artifact_create_proposals(_traffic(_created_call()))
    as_text, _also_none = _script().artifact_create_proposals(_traffic(_wire(_created_call())))
    assert [record["stem"] for record in as_object] == [record["stem"] for record in as_text]
    assert as_object[0]["argumentKeys"] == as_text[0]["argumentKeys"]


def test_arguments_that_cannot_be_read_are_not_a_created_question() -> None:
    """Unreadable evidence stays a FAIL, never a pass by omission."""

    for unreadable in ("not json", "[1, 2]", "", None):
        created, bound = _script().artifact_create_proposals(
            _traffic({**_wire(_created_call()), "arguments": unreadable})
        )
        assert (created, bound) == ([], []), unreadable


def test_the_wire_name_binding_an_existing_question_is_still_a_bound_call() -> None:
    """Renaming the caller must not change which shape the arguments describe."""

    created, bound = _script().artifact_create_proposals(_traffic(_wire(_bound_call())))
    assert created == []
    assert [record["questionId"] for record in bound] == [EXISTING_QUESTION_ID]

    verdict, detail, _payload = _script().coach_card_verdict(
        run_id="run-wire-bound",
        run_state="completed",
        events=_traffic(_wire(_bound_call())),
        views=[_card(EXISTING_QUESTION_ID)],
        question=_question(question_id=EXISTING_QUESTION_ID),
    )
    assert verdict is False, detail
    assert "questionId 绑定形态" in detail, detail


def test_a_sibling_product_tool_cannot_stand_in_for_artifact_create() -> None:
    """The wire prefix is shared; only ``artifact_create`` writes the question."""

    verdict, detail, payload = _script().coach_card_verdict(
        run_id="run-sibling",
        run_state="completed",
        events=_traffic({**_created_call(), "tool": "mcp__zhifan__note_create"}),
        views=[_card()],
        question=_question(),
    )
    assert verdict is False, detail
    assert "没有 artifact_create 的调用记录" in detail, detail
    assert payload["shapes"] == {"created": [], "bound": []}


# -- negative control (c): the schedule must be this submission's ------------


def test_negative_control_c_a_historical_row_for_the_same_question_fails() -> None:
    history = {
        "attemptId": "attempt-from-yesterday",
        "questionId": QUESTION_ID,
        "cardId": "release:unit-1",
        "dueAt": "2026-12-11T00:00:00+00:00",
    }
    # The #680 check, reproduced: the question id matches, a `practice:<id>` scope
    # exists and a due date is present. That is what let a historical row stand in
    # for this submission's row.
    old_style = (
        QUESTION_ID == QUESTION_ID
        and QUESTION_ID == QUESTION_ID
        and f"practice:{QUESTION_ID}" in [f"practice:{QUESTION_ID}"]
        and bool([history])
        and history["dueAt"] is not None
    )
    assert old_style is True

    verdict, detail, payload = _review_verdict(
        schedule_row=None,  # the row this submission named is not there
        all_schedule_concepts=[f"practice:{QUESTION_ID}"],  # a historical scope is
        fsrs_rows=[history],  # a historical rating is
    )
    assert verdict is False, detail
    assert "scheduleRowExists" in payload["failed"]
    assert "fsrsRowForThisAttempt" in payload["failed"]
    # The weak term still holds, which is exactly why it cannot be the one that
    # decides: a historical scope for this question is not a schedule for it.
    assert "scheduleScopeExists" not in payload["failed"]


def test_negative_control_c_a_schedule_row_from_another_submission_fails() -> None:
    verdict, detail, payload = _review_verdict(
        schedule_row={
            "id": THIS_SCHEDULE,
            "sessionId": "review-session-openui-some-other-card-r1",
            "conceptId": f"practice:{QUESTION_ID}",
            "dueAt": None,
        }
    )
    assert verdict is False, detail
    assert payload["failed"] == ["scheduleRowSession==reviewSession"], detail


def test_negative_control_c_an_attempt_on_another_question_fails() -> None:
    verdict, detail, payload = _review_verdict(attempt_question="question-other")
    assert verdict is False
    assert "attemptQuestion==question" in payload["failed"], detail


def test_a_missing_attempt_or_schedule_id_is_reported_not_guessed() -> None:
    """No ids from the submission means no binding, so the row must be refused."""

    verdict, detail, payload = _review_verdict(
        attempt_id="",
        card_question=QUESTION_ID,
        fsrs_rows=[],
        schedule_row=None,
    )
    assert verdict is False
    assert "attemptIdPresent" in payload["failed"], detail
    assert "fsrsRowForThisAttempt" in payload["failed"], detail
