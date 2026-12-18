#!/usr/bin/env python3
"""Drive the real learning flow with a real model and a real Agent runtime.

Why this exists: the no-key path (`scripts/verify-backend-flow.sh`) proves the
product fails honestly without a model, and the gate proves the code behaves.
Neither answers "does a real provider produce a usable explanation, a real
Socratic question, a pack we can answer, and a scheduled review?". Answering it
by hand took an hour per round: build a package, install it, click, read logs.

This script replaces that loop for the model-facing half. It launches an
isolated backend (own HOME, own data dir, own port) with

  * ZHIFAN_LLM_ENABLED=1 and a configured provider, so model calls are real;
  * ZHIFAN_DSH_BIN pointing at a real Agent runtime, so the coach path is the
    one a user gets;

then walks import -> units -> thread -> coach -> explainer -> practice pack ->
submit -> review, and prints one line per step. Every response body stays in
the evidence directory, so a failure is diagnosable without re-running.

It never prints the API key and never touches the real data directory.

Two scenarios share the launch, provider and import steps:

  * ``flow`` (default) walks thread -> coach chat -> explainer -> practice pack
    -> submit -> review;
  * ``coach-card`` asks the coach itself to write a practice question (#518) and
    then answers, judges and schedules that card. It is the only scenario that
    can prove the coach's own question is decidable, because the question text
    here is produced by the model, not by a fixture. A card whose question the
    coach typed as ``open_discussion`` is *not* a pass: it has no criterion by
    design, so the run reports the branch it actually produced instead of
    calling an undecidable prompt a verified flow.

Usage:
  bash scripts/backend-python.sh scripts/verify-real-flow.py [options]

  --scenario NAME    flow | coach-card    (default: flow)

  --base-url URL     provider base URL   (env ZHIFAN_REAL_BASE_URL)
  --api-key KEY      provider key        (env ZHIFAN_REAL_API_KEY, else
                                          ~/.pi/agent/models.json magpie key)
  --model ID         model id            (env ZHIFAN_REAL_MODEL)
  --dsh-bin PATH     Agent runtime bin   (env ZHIFAN_DSH_BIN)
  --fixture PATH     markdown to import  (default: the built-in TCP fixture)
  --expect-units N   expected unit count (default: 1 for the built-in fixture)
  --port PORT        backend port        (default: first free from 3211)
  --keep             leave the backend running and print how to stop it
  --timeout SECONDS  per model step      (default: 300)

Exit status is the number of failed steps, capped at 120.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import signal
import sqlite3
import socket
import subprocess
import sys
import time
import traceback
import urllib.error
import urllib.request
import uuid
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BACKEND = ROOT / "backend"
VENV_PYTHON = BACKEND / ".venv" / "bin" / "python"

FIXTURE = """# 三次握手与四次挥手

## 一句话结论

TCP 建连通常通过三次握手让双方交换并确认各自的初始序列号（ISN）。

## 三次握手真正同步什么

三次握手真正同步的是双方的初始序列号，以及双方都确认自己能收发。

## 为什么不是简单两步

如果只有两步，被动方无法确认自己的初始序列号是否已被对方确认。

## 四次挥手为什么需要四次

因为 TCP 是全双工的，两个方向的关闭必须分别确认。

## 常见误区

- 把 HTTP 持久连接和 TCP 连接状态混为一谈。
- 认为 TIME_WAIT 是浪费，其实它保证旧报文不会污染新连接。
"""

#: The declarative JSON node every generated explainer iframe reads. Parsing it
#: back out of the stored HTML is how the explainer step compares "what the model
#: said" with "what the template drew" using one artifact instead of two guesses.
_DATA_NODE_RE = re.compile(
    r'<script type="application/json" id="explainer-data">(.*?)</script>', re.S
)


#: What the coach is asked when the scenario is ``coach-card`` (#518).
#:
#: It names the shape the acceptance is about - a closed-option card whose answer
#: is judged and scheduled - without telling the model what to put in the question.
#: The material, the unit and the option set are the model's own output; that is
#: the fact under test.
COACH_CARD_PROMPT = (
    "请现在就给我出一张练习卡：一道单选题（四个选项），我要点选项作答，"
    "答完请判定对错并进入复习。题目用我们这份材料里刚讲的内容，"
    "题干要能离开上下文也读得懂。"
)

#: The steps each scenario runs, in order. ``--plan`` prints this list and
#: ``run()`` executes it, so the printed plan cannot drift from what runs.
SCENARIO_STEPS: dict[str, tuple[str, ...]] = {
    "flow": (
        "launch",
        "capability",
        "provider",
        "import",
        "units",
        "thread",
        "coach",
        "explainer",
        "pack",
        "answer",
        "review",
    ),
    "coach-card": (
        "launch",
        "capability",
        "provider",
        "import",
        "units",
        "thread",
        "coach-card",
        "card-answer",
        "card-review",
    ),
}


def _explainer_data(html: str) -> dict:
    match = _DATA_NODE_RE.search(html or "")
    if match is None:
        return {}
    try:
        data = json.loads(match.group(1))
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


_EXPLAINER_PROCESS_ID_RE = re.compile(r'id="((?:mode-\d+-)?msg-\d+)"')


def explainer_verdict(*, body: dict) -> tuple[bool, str, dict]:
    """Whether the model's explainer artifact is renderable and internally consistent.

    The preferred prompt contract is the generic declarative ``scene`` (``process``
    for the TCP fixture); the older ``mechanism`` demo contract is still valid.
    Both are checked against the artifact's own data node and the trusted template's
    rendered message ids, not against a second copy of the fixture.
    """

    artifact = body.get("artifact") if isinstance(body.get("artifact"), dict) else {}
    document = (
        artifact.get("document") if isinstance(artifact.get("document"), dict) else {}
    )
    html = str(document.get("html") or "")
    demo_shape = str(document.get("demoShape") or body.get("demoShape") or "")
    data_node = _explainer_data(html)
    artifact_id = artifact.get("artifactId") or artifact.get("id") or ""
    base_ok = (
        body.get("status") == "generated"
        and body.get("provenance") == "model"
        and bool(artifact_id)
    )
    expected_ids: list[str] = []
    unit_count = 0
    if demo_shape == "mechanism":
        demo = data_node.get("demo") if isinstance(data_node.get("demo"), dict) else {}
        messages = (
            demo.get("messages") if isinstance(demo.get("messages"), list) else []
        )
        unit_count = len(messages)
        expected_ids = [f"msg-{position}" for position in range(1, unit_count + 1)]
        rendered_ids = _EXPLAINER_PROCESS_ID_RE.findall(html)
        shape_ok = (
            unit_count >= 2
            and html.count('id="msg-') == unit_count
            and sorted(rendered_ids) == sorted(expected_ids)
        )
    elif demo_shape == "process":
        scene = data_node.get("scene") if isinstance(data_node.get("scene"), dict) else {}
        if data_node.get("kind") == "process" and scene.get("kind") == "process":
            modes = scene.get("modes")
            if isinstance(modes, list):
                for index, mode in enumerate(modes):
                    steps = mode.get("steps") if isinstance(mode, dict) else None
                    if not isinstance(steps, list):
                        expected_ids = []
                        break
                    expected_ids.extend(
                        f"mode-{index}-msg-{position}"
                        for position in range(1, len(steps) + 1)
                    )
            else:
                steps = scene.get("steps") if isinstance(scene.get("steps"), list) else []
                expected_ids = [
                    f"msg-{position}" for position in range(1, len(steps) + 1)
                ]
        unit_count = len(expected_ids)
        rendered_ids = _EXPLAINER_PROCESS_ID_RE.findall(html)
        shape_ok = (
            data_node.get("kind") == "process"
            and scene.get("kind") == "process"
            and unit_count >= 2
            and sorted(rendered_ids) == sorted(expected_ids)
        )
    else:
        rendered_ids = _EXPLAINER_PROCESS_ID_RE.findall(html)
        shape_ok = False
    rendered = len(rendered_ids)
    ok = base_ok and shape_ok
    detail = (
        f"status={body.get('status')} provenance={body.get('provenance')} "
        f"kind={artifact.get('kind')} id={artifact_id} "
        f"demoShape={demo_shape or '-'} units={unit_count} "
        f"renderedArrows={rendered} "
        f"fallback={body.get('demoFallbackReason') or '-'}"
    )
    return ok, detail, {"body": body, "expectedIds": expected_ids}


# ---------------------------------------------------------------------------
# The three facts that make the ``coach-card`` scenario a pass (#685)
# ---------------------------------------------------------------------------
#
# #680 read a PASS out of evidence that could hold without the fact under test:
# a run that ended ``failed`` could still leave an answerable card behind, a
# card could be bound to a question that already existed, and the schedule check
# accepted any historical row for the same question. Each fact is decided here,
# once, by a function that takes plain data instead of a live backend - that is
# what lets the negative controls in ``backend/tests/test_verify_real_flow_script.py``
# flip one fact and watch the scenario fail.
#
# The steps below decide PASS/FAIL only through these functions, so no assertion
# can pass a step whose verdict function said FAIL.

_ARTIFACT_CREATE_SPELLINGS = frozenset({"artifact.create", "artifact_create"})

_MCP_WIRE_TOOL_RE = re.compile(r"^mcp__[A-Za-z0-9_-]+__(?P<tool>[A-Za-z0-9_.]+)$")


def _catalog_tool_name(tool: str) -> str:
    """``tool`` as the catalog spells it, whichever surface offered it.

    A real run reaches product tools through the MCP server, so the name the
    runtime records is ``mcp__<server>__<underscored>``
    (``backend/app/services/agent/mcp_stdio.py``). Comparing the raw name made the
    "this run created the question" fact unreadable on real evidence: run
    ``real-flow/20261212-122311`` had the call, with a ``practiceQuestion`` whose
    stem matched the card, and the scenario read ``created=0 bound=0`` (#518).
    """

    match = _MCP_WIRE_TOOL_RE.match(tool.strip())
    return match.group("tool") if match else tool.strip()


def is_artifact_create_tool(tool: str) -> bool:
    """Whether ``tool`` is ``artifact.create`` on any surface that offers it."""

    return _catalog_tool_name(tool) in _ARTIFACT_CREATE_SPELLINGS


def recorded_arguments(value: object) -> dict | None:
    """One call's arguments as a mapping, from either recorded encoding.

    A live DSH reports ``arguments`` as the JSON *text* the model emitted
    (``backend/tests/fixtures/fake_dsh_runtime.py`` mirrors that live shape), and
    the event projection stores it as the runtime gave it, so real evidence
    carries a string while the synthetic fixtures carry an object. Both describe
    one call; anything else - malformed text, a list, nothing - has no shape to
    read, and the caller must not treat that as a created question.
    """

    if isinstance(value, dict):
        return value
    if isinstance(value, str) and value.strip():
        try:
            decoded = json.loads(value)
        except ValueError:
            return None
        return decoded if isinstance(decoded, dict) else None
    return None


def artifact_create_proposals(events: dict) -> tuple[list[dict], list[dict]]:
    """``(created, bound)``: this run's ``artifact.create`` calls, by question shape.

    ``practiceQuestion`` means the call *wrote* the question its card asks;
    ``questionId`` means it bound a question that already existed. Those are
    different facts: only the first one can show the coach wrote this question in
    this run, and a run whose only cards bound an existing question proves
    nothing about the coach's own question (#685).

    The arguments come from the ``tool_proposed`` events the runtime reports
    (``app/services/agent/dsh_events.py``), which is the only place a model's
    tool arguments survive.
    """

    created: list[dict] = []
    bound: list[dict] = []
    for event in (events or {}).get("events") or []:
        if not isinstance(event, dict):
            continue
        if str(event.get("type") or "") != "tool_proposed":
            continue
        payload = event.get("payload") or {}
        if not isinstance(payload, dict):
            continue
        tool = str(payload.get("tool") or "")
        if not is_artifact_create_tool(tool):
            continue
        arguments = recorded_arguments(payload.get("arguments"))
        if arguments is None:
            continue
        record: dict = {
            "seq": event.get("seq"),
            "tool": tool,
            "argumentKeys": sorted(str(key) for key in arguments),
        }
        question = arguments.get("practiceQuestion")
        if isinstance(question, dict) and str(question.get("stem") or "").strip():
            record["type"] = str(question.get("type") or "")
            record["stem"] = str(question.get("stem") or "")
            created.append(record)
        elif str(arguments.get("questionId") or "").strip():
            record["questionId"] = str(arguments["questionId"])
            bound.append(record)
    return created, bound


def _shape_evidence(records: list[dict]) -> list[dict]:
    """One proposal as evidence: the stem's length, never the stem itself."""

    return [
        {
            **{key: value for key, value in record.items() if key != "stem"},
            "stemChars": len(record.get("stem") or ""),
        }
        for record in records
    ]


def coach_card_verdict(
    *,
    run_id: str,
    run_state: str,
    events: dict,
    views: list[dict],
    question: dict | None,
    observed: dict | None = None,
) -> tuple[bool, str, dict]:
    """Whether the coach wrote, this run, a decidable question the card asks.

    ``question`` is the stored question the card is bound to (``questionId``,
    ``artifactId``, ``type``, ``stem``, the declared ``options`` and the
    ``correct`` keys); ``None`` means no card carried a question id at all.
    """

    seen = observed or {}
    created, bound = artifact_create_proposals(events)
    shapes = {"created": _shape_evidence(created), "bound": bound}
    payload: dict = {
        "run": run_id,
        "state": run_state,
        "shapes": shapes,
        "calls": seen.get("calls"),
        "seconds": seen.get("seconds"),
        "text": seen.get("text") or "",
    }
    counts = f"calls={seen.get('calls')} seconds={seen.get('seconds')}"
    if run_state != "completed":
        # A failed or cancelled run can still leave a card behind. Nothing it left
        # is evidence that this run produced a working one, so the scenario stops
        # here instead of hunting for a card the run never finished writing.
        return False, (
            f"run={run_id} state={run_state or '-'} artifacts={len(views)} {counts}: "
            "运行终态不是 completed，本次 run 的卡片、判定与排期都不作为证据"
        ), payload
    if not views or question is None:
        return False, (
            f"run={run_id} state={run_state} artifacts={len(views)} {counts}: "
            "教练没有写出带题面 id 的卡片"
        ), payload
    question_id = str(question.get("questionId") or "")
    question_type = str(question.get("type") or "")
    option_keys = [str(key) for key in (question.get("options") or [])]
    correct_keys = [str(key) for key in (question.get("correct") or [])]
    summary = (
        f"run={run_id} state={run_state} artifacts={len(views)} "
        f"card={question.get('artifactId')} question={question_id} "
        f"type={question_type} options={len(option_keys)} correct={correct_keys} "
        f"created={len(created)} bound={len(bound)} {counts}"
    )
    judgeable = (
        question_type in {"single_choice", "multiple_choice"}
        and len(option_keys) >= 2
        and bool(correct_keys)
    )
    if not judgeable:
        return False, f"{summary}: 未证明可判定分支({question_type})", payload
    if not created:
        if bound:
            question_ids = ", ".join(str(record.get("questionId")) for record in bound)
            shape = f"只有 questionId 绑定形态（绑定到既有题 {question_ids}）"
        else:
            shape = "本次 run 没有 artifact_create 的调用记录"
        return False, f"{summary}: 题面不是本次新建的：{shape}", payload
    stored_stem = str(question.get("stem") or "")
    if not any(record.get("stem") == stored_stem for record in created):
        return False, (
            f"{summary}: 本次 run 用 practiceQuestion 新建了 {len(created)} 道题，"
            "但卡片绑定的题面与本次创建的题面都不一致"
        ), payload
    return True, summary, payload


def card_review_verdict(
    *,
    question_id: str,
    card_question: str | None,
    attempt_id: str,
    attempt_question: str | None,
    attempt_result: str | None,
    review: dict,
    schedule_row: dict | None,
    all_schedule_concepts: list[str | None],
    fsrs_rows: list[dict],
    evidence: dict,
) -> tuple[bool, str, dict]:
    """Whether *this* submission is the one the schedule and the card row name.

    Every identity is the one the submission returned (``attemptId``,
    ``review.scheduleId``, ``review.sessionId``) read back from the row it names.
    Reading the whole table and filtering by ``practice:<question_id>`` is what
    let a historical row stand in for this one (#685), so that predicate is kept
    only as the weaker fact it is: the row this submission named must also pass
    everything below.
    """

    schedule = schedule_row or {}
    schedule_row_id = str(schedule.get("id") or "")
    schedule_scope = str(schedule.get("conceptId") or "")
    schedule_session = str(schedule.get("sessionId") or "")
    review_schedule_id = str(review.get("scheduleId") or "")
    review_session = str(review.get("sessionId") or "")
    expected = f"practice:{question_id}"
    this_attempt = [
        row for row in fsrs_rows if str(row.get("attemptId") or "") == attempt_id
    ]
    checks = {
        "cardQuestion==question": card_question == question_id,
        "attemptQuestion==question": attempt_question == question_id,
        "attemptResult==wrong": attempt_result == "wrong",
        "attemptIdPresent": bool(attempt_id),
        "reviewScheduleIdPresent": bool(review_schedule_id),
        "scheduleRowExists": bool(schedule_row) and bool(schedule_row_id),
        # Kept, not replaced: the scope still exists somewhere in the table. What
        # makes it this submission's row is the term below it, not this one.
        "scheduleScopeExists": expected in all_schedule_concepts,
        "scheduleRowScope==expected": schedule_scope == expected,
        "scheduleRowSession==reviewSession": (
            bool(review_session) and schedule_session == review_session
        ),
        "fsrsRowForThisAttempt": bool(this_attempt),
        "fsrsRowQuestion==question": bool(this_attempt)
        and all(str(row.get("questionId") or "") == question_id for row in this_attempt),
        "fsrsDueAtPresent": bool(this_attempt)
        and all(bool(row.get("dueAt")) for row in this_attempt),
    }
    failed = [name for name, passed in checks.items() if not passed]
    evidence = {**evidence, "checks": checks, "failed": failed}
    detail = (
        f"cardQuestion={card_question} attempt={attempt_id or '-'} "
        f"attemptQuestion={attempt_question} attemptResult={attempt_result or '-'} "
        f"schedule={review_schedule_id or '-'} row={schedule_row_id or '-'} "
        f"scheduleScope={schedule_scope or '-'} "
        f"reviewSession={review_session or '-'} "
        f"fsrsDue={[row.get('dueAt') for row in this_attempt]} "
        f"failed={failed}"
    )
    return not failed, detail, evidence



@dataclass
class Step:
    name: str
    result: str = ""
    detail: str = ""
    seconds: float = 0.0
    payload: dict = field(default_factory=dict)


class Http:
    """Minimal JSON client. Keeps the whole body so failures stay diagnosable."""

    def __init__(self, base: str, timeout: float) -> None:
        self.base = base.rstrip("/")
        self.timeout = timeout

    def request(
        self,
        method: str,
        path: str,
        body: object | None = None,
        *,
        timeout: float | None = None,
    ) -> tuple[int, object]:
        data = None
        headers = {"accept": "application/json"}
        if body is not None:
            data = json.dumps(body).encode()
            headers["content-type"] = "application/json"
        request = urllib.request.Request(
            f"{self.base}{path}", data=data, headers=headers, method=method
        )
        try:
            with urllib.request.urlopen(
                request, timeout=timeout or self.timeout
            ) as response:
                raw = response.read()
                status = response.status
        except urllib.error.HTTPError as exc:
            raw = exc.read()
            status = exc.code
        text = raw.decode("utf-8", "replace")
        try:
            return status, json.loads(text) if text else None
        except ValueError:
            return status, text

    def upload(self, path: str, file_path: Path) -> tuple[int, object]:
        boundary = f"----zhifan{uuid.uuid4().hex}"
        content = file_path.read_bytes()
        head = (
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="file"; '
            f'filename="{file_path.name}"\r\n'
            f"Content-Type: text/markdown\r\n\r\n"
        ).encode()
        tail = f"\r\n--{boundary}--\r\n".encode()
        request = urllib.request.Request(
            f"{self.base}{path}",
            data=head + content + tail,
            headers={
                "accept": "application/json",
                "content-type": f"multipart/form-data; boundary={boundary}",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                return response.status, json.loads(response.read() or b"null")
        except urllib.error.HTTPError as exc:
            text = exc.read().decode("utf-8", "replace")
            try:
                return exc.code, json.loads(text)
            except ValueError:
                return exc.code, text


def free_port(start: int) -> int:
    for port in range(start, start + 40):
        with socket.socket() as sock:
            if sock.connect_ex(("127.0.0.1", port)) != 0:
                return port
    raise SystemExit(f"no free port from {start}")


def resolve_api_key(explicit: str | None) -> str:
    if explicit:
        return explicit
    if os.environ.get("ZHIFAN_REAL_API_KEY"):
        return os.environ["ZHIFAN_REAL_API_KEY"]
    models = Path.home() / ".pi" / "agent" / "models.json"
    if models.exists():
        data = json.loads(models.read_text())
        key = (data.get("providers") or {}).get("magpie", {}).get("apiKey")
        if key:
            return str(key)
    raise SystemExit(
        "BLOCKED: no provider key. Pass --api-key or set ZHIFAN_REAL_API_KEY."
    )


def redact(key: str) -> str:
    return f"[{len(key)} chars]" if key else "[]"


def wait_health(http: Http, proc: subprocess.Popen, seconds: float = 90.0) -> None:
    deadline = time.time() + seconds
    while time.time() < deadline:
        if proc.poll() is not None:
            raise SystemExit(f"BLOCKED: backend exited early with {proc.returncode}")
        try:
            status, body = http.request("GET", "/health", timeout=3)
            if status == 200 and isinstance(body, dict) and body.get("status") == "ok":
                return
        except Exception:
            pass
        time.sleep(0.5)
    raise SystemExit("BLOCKED: backend did not become healthy in 90s")


def run(
    *,
    base_url: str,
    api_key: str,
    model: str,
    dsh_bin: Path,
    fixture: Path,
    expect_units: int,
    port: int,
    keep: bool,
    timeout: float,
    scenario: str = "flow",
) -> int:
    stamp = time.strftime("%Y%m%d-%H%M%S")
    started_at = time.time()
    evidence = ROOT / ".logs" / "real-flow" / stamp
    home = evidence / "home"
    data = evidence / "data"
    home.mkdir(parents=True, exist_ok=True)
    data.mkdir(parents=True, exist_ok=True)
    log_path = evidence / "backend.log"

    env = {
        **os.environ,
        "HOME": str(home),
        "ZHIFAN_IPC_DATA_DIR": str(data),
        "ZHIFAN_LLM_ENABLED": "1",
        "PYTHONUNBUFFERED": "1",
    }
    if dsh_bin.exists():
        env["ZHIFAN_DSH_BIN"] = str(dsh_bin)
        env["ZHIFAN_DSH_HOME"] = str(home / ".dsh")
    else:
        print(f"WARNING: Agent runtime missing at {dsh_bin}; coach step will fail")

    log = log_path.open("w")
    proc = subprocess.Popen(
        [str(VENV_PYTHON), "-m", "uvicorn", "app.main:app",
         "--host", "127.0.0.1", "--port", str(port), "--log-level", "info"],
        cwd=BACKEND,
        env=env,
        stdout=log,
        stderr=subprocess.STDOUT,
        start_new_session=True,
    )
    http = Http(f"http://127.0.0.1:{port}", timeout)
    steps: list[Step] = []
    state: dict = {}

    def record(name: str, ok: bool, detail: str, payload: object = None) -> bool:
        steps.append(
            Step(name, "PASS" if ok else "FAIL", detail,
                 payload=payload if isinstance(payload, dict) else {"value": payload})
        )
        return ok

    def attempt(name: str, fn) -> bool:
        started = time.time()
        try:
            ok, detail, payload = fn()
        except Exception as exc:  # a broken step must not hide the next one
            steps.append(
                Step(name, "FAIL", f"{type(exc).__name__}: {exc}",
                     time.time() - started,
                     {"traceback": traceback.format_exc()})
            )
            return False
        steps.append(Step(name, "PASS" if ok else "FAIL", detail,
                          time.time() - started))
        steps[-1].payload = payload if isinstance(payload, dict) else {"value": payload}
        return ok

    def fail_if(status: int, body: object, where: str) -> None:
        if status >= 400:
            raise RuntimeError(f"{where} -> HTTP {status}: {json.dumps(body, ensure_ascii=False)[:400]}")

    def submitted_keys(item: dict) -> tuple[str | None, str | None]:
        """``(correct key, a wrong key)`` for one committed pack question.

        The pack read no longer carries the answer key (#524 F1), so this driver
        reads its own database read-only instead of asking the product to reveal
        it. Nothing here writes; a missing row is reported, not guessed.
        """

        question_id = str(item.get("questionId") or "")
        db_path = data / "index" / "zhifan.sqlite3"
        connection = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=20)
        try:
            row = connection.execute(
                "SELECT options_json, correct_answers_json FROM questions WHERE id = ?;",
                (question_id,),
            ).fetchone()
        finally:
            connection.close()
        if row is None:
            raise RuntimeError(f"no committed question for item {question_id}")
        options = [str(option.get("key") or "") for option in json.loads(row[0] or "[]")]
        correct = [str(key) for key in json.loads(row[1] or "[]")]
        if not options or not correct:
            raise RuntimeError(f"question {question_id} declares no option set")
        return correct[0], next((key for key in options if key not in correct), None)

    # 1 - import
    def step_import() -> tuple[bool, str, dict]:
        status, body = http.upload("/api/documents/upload", fixture)
        fail_if(status, body, "upload")
        document_id = body.get("documentId") or body.get("id")
        state["documentId"] = document_id
        chunks = body.get("chunkCount") or body.get("chunks")
        layout = body.get("layout") or {}
        return (
            bool(document_id) and (chunks or 0) > 0,
            f"document={document_id} chunks={chunks} title={(body.get('title') or '')[:40]}",
            {"body": body, "layout": layout},
        )

    # 2 - units (granularity: chapter, not fragment)
    def step_units() -> tuple[bool, str, dict]:
        document_id = state["documentId"]
        status, body = http.request(
            "POST", f"/api/documents/{document_id}/generate-learning-units", {}
        )
        fail_if(status, body, "generate-units")
        units = body.get("units") or body.get("learningUnits") or []
        state["units"] = units
        titles = [u.get("title", "") for u in units]
        state["unitId"] = units[0].get("id") if units else None
        ok = len(units) == expect_units
        return ok, f"units={len(units)} (expected {expect_units}) titles={titles}", {"body": body}

    # 3 - thread
    def step_thread() -> tuple[bool, str, dict]:
        if not state.get("unitId"):
            raise RuntimeError("no learning unit to open")
        status, body = http.request(
            "POST",
            "/api/study-threads/open-unit",
            {
                "problemStatement": "我想真正理解三次握手为什么必须三步，而不是两步。",
                "idempotencyKey": f"real-flow-thread-{stamp}",
                "title": "三次握手为什么必须三步",
                "sourceRef": {
                    "documentId": state["documentId"],
                    "learningUnitId": state["unitId"],
                },
            },
        )
        fail_if(status, body, "open-unit")
        thread_id = (
            body.get("threadId")
            or ((body.get("bundle") or {}).get("thread") or {}).get("id")
            or (body.get("thread") or {}).get("id")
            or body.get("id")
        )
        state["threadId"] = thread_id
        return bool(thread_id), f"thread={thread_id}", {"body": body}

    # 4 - coach run (real model, real runtime)
    def learning_context() -> dict:
        """The run's context: identifiers and the stamp, never text."""

        status, body = http.request(
            "GET", f"/api/agent/learning-context?studyThreadId={state['threadId']}"
        )
        fail_if(status, body, "learning-context")
        # The run carries stable ids + the preview stamp, never text. Sending an
        # empty selection is silently valid: the prompt then says "本次没有选择
        # 学习目标或材料" and the model answers from general knowledge, which
        # looks like the coach ignoring the material.
        # Flat, exactly as RunCreateRequest describes: identifiers + stamp fields
        # at the top level. The stamp's own selectors already carry the ids.
        stamp = dict(body.get("stamp") or {})
        context: dict[str, object] = dict(stamp)
        context["studyThreadId"] = stamp.get("studyThreadId") or state["threadId"]
        context.setdefault("documentId", state["documentId"])
        context.setdefault("learningUnitId", state["unitId"])
        material = body.get("material") or {}
        state["sentMaterial"] = bool(material.get("excerpt"))
        state["materialFingerprint"] = material.get("fingerprint")
        state["materialChars"] = len(
            str((body.get("material") or {}).get("excerpt") or "")
        )
        return context

    def drive_run(
        input_text: str, *, teaching_mode: str, context: dict, key: str
    ) -> tuple[str, dict, str, dict, int]:
        """Create one agent run, wait for its terminal state, read what it said.

        Returns ``(run_id, detail, text, events, lock_contention)``. A 500 while
        polling means the reader lost a race with the run's writer, so it is
        retried and counted: the count is evidence, not noise.
        """

        status, body = http.request(
            "POST",
            "/api/agent/runs",
            {
                "input": input_text,
                "teachingMode": teaching_mode,
                "context": context,
                "idempotencyKey": f"real-flow-{key}-{stamp}",
            },
        )
        fail_if(status, body, f"create-run:{key}")
        run_id = body.get("runId")
        deadline = time.time() + timeout
        detail = body
        contention = 0
        retries = 0
        while time.time() < deadline:
            status, detail = http.request("GET", f"/api/agent/runs/{run_id}")
            if status >= 500:
                contention += 1
                if retries >= 5:
                    raise RuntimeError(
                        f"get-run -> HTTP {status} after {retries} retries: {detail}"
                    )
                retries += 1
                time.sleep(1.0)
                continue
            if status >= 400:
                raise RuntimeError(f"get-run -> HTTP {status}: {detail}")
            if detail.get("state") in {"completed", "failed", "cancelled"}:
                break
            time.sleep(2)
        text = ""
        events: dict = {}
        events_status, events = http.request(
            "GET", f"/api/agent/runs/{run_id}/events?limit=200"
        )
        if events_status < 400 and isinstance(events, dict):
            for event in events.get("events") or []:
                payload = event.get("payload") or {}
                for field_name in ("text", "delta", "content"):
                    value = payload.get(field_name)
                    if isinstance(value, str):
                        text += value
        if not text.strip():
            conv = detail.get("conversationId")
            msgs_status, messages = http.request(
                "GET", f"/api/conversations/{conv}/messages"
            )
            if msgs_status < 400 and isinstance(messages, dict):
                for message in messages.get("messages") or []:
                    if message.get("role") == "assistant":
                        text = message.get("content") or message.get("text") or ""
        return run_id, detail, text, (events if isinstance(events, dict) else {}), contention

    def step_coach() -> tuple[bool, str, dict]:
        context = learning_context()
        run_id, detail, text, events, contention = drive_run(
            "我卡在这里：为什么第三次握手不能省掉？请用问题引导我自己想出来。",
            teaching_mode="guided",
            context=context,
            key="run",
        )
        state["runContention"] = contention
        state["coachText"] = text
        claims_no_material = any(
            phrase in text
            for phrase in ("没有你的材料", "本次你没选材料", "不来自你上传的资料",
                           "不是你上传的资料", "没有选择学习目标或材料")
        )
        ok = (
            detail.get("state") == "completed"
            and bool(text.strip())
            and (state.get("sentMaterial") or not claims_no_material)
        )
        return ok, (
            f"run={run_id} state={detail.get('state')} chars={len(text.strip())} "
            f"material={state.get('materialChars')}c lockRetries={contention} "
            f"text={text.strip()[:120]!r}"
        ), {
            "run": detail, "text": text[:4000], "events": events
        }

    # 5 - explainer artifact
    def step_explainer() -> tuple[bool, str, dict]:
        status, body = http.request(
            "POST",
            "/api/artifacts/explainers",
            {"learningUnitId": state["unitId"], "forceInteractive": True},
        )
        fail_if(status, body, "explainer")
        artifact = body.get("artifact") or {}
        ok, detail, payload = explainer_verdict(body=body)
        artifact_id = artifact.get("artifactId") or artifact.get("id")
        body["_artifactId"] = artifact_id
        state["artifactKind"] = artifact.get("kind")
        return ok, detail, payload

    # 6 - practice pack
    def step_pack() -> tuple[bool, str, dict]:
        status, body = http.request(
            "POST", f"/api/study-threads/{state['threadId']}/practice-pack", {}
        )
        fail_if(status, body, "practice-pack")
        pack = body.get("pack") or body
        items = pack.get("items") or []
        state["items"] = items
        kinds = [item.get("kind") for item in items]
        ok = len(items) >= 2 and "true_false" in kinds
        return ok, f"items={len(items)} kinds={kinds}", {"body": body}

    # 7 - answer one item correctly: graded, and by design not queued for review
    def step_answer() -> tuple[bool, str, dict]:
        items = state.get("items") or []
        if not items:
            raise RuntimeError("no pack items to answer")
        item = items[0]
        item_id = item.get("itemId") or item.get("id")
        correct, _miss = submitted_keys(item)
        status, body = http.request(
            "POST",
            f"/api/study-threads/{state['threadId']}/practice-pack/items/{item_id}/submit",
            {"idempotencyKey": f"real-flow-submit-{stamp}", "selectedKey": correct},
        )
        fail_if(status, body, "submit")
        # Only a wrong answer or hint use enters the review queue
        # (study_thread_practice_pack.py:719-735); a clean hit does not.
        ok = body.get("result") == "correct" and body.get("review") is None
        return ok, (
            f"result={body.get('result')} wrongOrHint={body.get('wrongOrHint')} "
            f"review={body.get('review')}"
        ), {"submit": body}

    # 8 - answer one item wrong: graded wrong AND scheduled for review
    def step_review() -> tuple[bool, str, dict]:
        items = state.get("items") or []
        if len(items) < 2:
            raise RuntimeError("pack has fewer than two items to miss one")
        item = items[1]
        item_id = item.get("itemId") or item.get("id")
        _hit, wrong = submitted_keys(item)
        status, body = http.request(
            "POST",
            f"/api/study-threads/{state['threadId']}/practice-pack/items/{item_id}/submit",
            {
                "idempotencyKey": f"real-flow-miss-{stamp}",
                "selectedKey": wrong,
            },
        )
        fail_if(status, body, "submit-wrong")
        review = body.get("review") or {}
        state["review"] = review
        ok = (
            body.get("result") == "wrong"
            and body.get("wrongOrHint") is True
            and bool(review)
        )
        return ok, (
            f"result={body.get('result')} wrongOrHint={body.get('wrongOrHint')} "
            f"review={(review or {}).get('dueAt') or (review or {}).get('cardId')}"
        ), {"submit": body}

    def _readonly_rows(sql: str, params: tuple[object, ...] = ()) -> list[tuple]:
        """Read the isolated store without ever writing it.

        Some facts a driver needs are not on a wire response (the option keys a
        question declares, which artifact a run wrote). Reading one's own
        isolated database read-only is honest evidence; asking the product to
        reveal an answer key is not.
        """

        db_path = data / "index" / "zhifan.sqlite3"
        connection = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=20)
        try:
            return connection.execute(sql, params).fetchall()
        finally:
            connection.close()

    def stored_question(question_id: str) -> dict:
        """The asking-side facts of one stored question, as the store holds them."""

        rows = _readonly_rows(
            "SELECT type, stem, options_json, correct_answers_json "
            "FROM questions WHERE id = ?;",
            (question_id,),
        )
        if not rows:
            raise RuntimeError(f"no stored question for {question_id}")
        declared, stem, options_json, correct_json = rows[0]
        options = [str(option.get("key") or "") for option in json.loads(options_json or "[]")]
        correct = [str(key) for key in json.loads(correct_json or "[]")]
        return {
            "type": str(declared),
            "stem": str(stem or ""),
            "options": options,
            "correct": correct,
        }

    def event_log(run_id: str, limit: int = 200, pages: int = 10) -> dict:
        """Every event page for one run.

        A proposal carries the model's own tool arguments, and one page can be
        full for a long run; a truncated read would make "which question shape
        did the model use" answerable only by guess (#685).
        """

        collected: list[dict] = []
        cursor = 0
        for _ in range(pages):
            status, page = http.request(
                "GET", f"/api/agent/runs/{run_id}/events?after={cursor}&limit={limit}"
            )
            if status >= 400 or not isinstance(page, dict):
                return {"events": collected, "status": status, "complete": False}
            collected.extend(
                event for event in (page.get("events") or []) if isinstance(event, dict)
            )
            if not page.get("hasMore"):
                return {"events": collected, "complete": True}
            next_cursor = page.get("nextCursor")
            if not isinstance(next_cursor, int) or next_cursor <= cursor:
                return {"events": collected, "complete": False, "nextCursor": next_cursor}
            cursor = next_cursor
        return {"events": collected, "complete": False, "reason": "page cap"}

    def write_evidence(name: str, payload: object) -> str:
        folder = evidence / "coach-card"
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / name
        path.write_text(
            payload
            if isinstance(payload, str)
            else json.dumps(payload, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        return str(path.relative_to(ROOT))

    # 9 - the coach writes the question itself (#518)
    def step_coach_card() -> tuple[bool, str, dict]:
        """Ask the coach for a practice card and read back the question it wrote.

        Two different outcomes must stay different: a card bound to a question
        with a closed option set is the branch this acceptance is about; a card
        bound to an ``open_discussion`` prompt is a working product shape that
        proves nothing about judgement, so it is reported as "the judgeable
        branch was not produced" rather than as a pass.

        Three facts decide the pass (#685) and all three live in
        :func:`coach_card_verdict`: the run ended ``completed``, the question the
        card asks was *created* by this run's ``artifact.create`` call rather than
        bound from an existing one, and the card's question is decidable. This
        step only gathers the inputs; it does not judge them a second time.
        """

        context = learning_context()
        started = time.time()
        # The run's own event page from ``drive_run`` is not enough here: one page
        # can be full, so the proposal arguments are re-read in full below.
        run_id, detail, text, _events, contention = drive_run(
            COACH_CARD_PROMPT, teaching_mode="guided", context=context, key="coach-card"
        )
        seconds = round(time.time() - started, 1)
        run_state = str(detail.get("state") or "")
        state["coachCardRunId"] = run_id
        state["coachCardSeconds"] = seconds
        state["coachCardState"] = run_state
        state["cardRunLockRetries"] = contention
        # The model's own words are the evidence; a summary of them is not.
        write_evidence("model-output.txt", text)
        write_evidence("run.json", detail)
        traffic = event_log(run_id)
        write_evidence("events.json", traffic)
        usage_status, usage = http.request("GET", f"/api/agent/runs/{run_id}/usage")
        write_evidence(
            "usage.json", usage if usage_status < 400 else {"status": usage_status}
        )
        calls = len((usage or {}).get("calls") or []) if usage_status < 400 else None
        state["coachCardCalls"] = calls
        observed = {"calls": calls, "seconds": seconds, "text": text[:2000]}
        if run_state != "completed":
            # A failed or cancelled run can still leave an answerable card behind;
            # walking on to it is exactly how #680 read a PASS out of a run that
            # did not finish (#685).
            return coach_card_verdict(
                run_id=run_id,
                run_state=run_state,
                events=traffic,
                views=[],
                question=None,
                observed=observed,
            )

        artifact_ids = [
            str(row[0])
            for row in _readonly_rows(
                "SELECT id FROM artifacts WHERE run_id = ? ORDER BY created_at;", (run_id,)
            )
        ]
        views: list[dict] = []
        for artifact_id in artifact_ids:
            view_status, view = http.request("GET", f"/api/artifacts/{artifact_id}")
            if view_status < 400 and isinstance(view, dict):
                views.append(view)
        write_evidence("artifacts.json", views)
        state["coachCardArtifactIds"] = artifact_ids

        bound = [view for view in views if view.get("practiceQuestionId")]
        question: dict | None = None
        if bound:
            card = bound[0]
            question_id = str(card["practiceQuestionId"])
            stored = stored_question(question_id)
            state["cardArtifactId"] = card.get("artifactId")
            state["cardQuestionId"] = question_id
            state["cardQuestionType"] = stored["type"]
            state["cardOptionKeys"] = stored["options"]
            state["cardCorrectKeys"] = stored["correct"]
            question = {
                "artifactId": card.get("artifactId"),
                "questionId": question_id,
                **stored,
            }
        return coach_card_verdict(
            run_id=run_id,
            run_state=run_state,
            events=traffic,
            views=views,
            question=question,
            observed=observed,
        )

    # 10 - answer the coach's own card, and be judged
    def step_card_answer() -> tuple[bool, str, dict]:
        if state.get("coachCardState") != "completed":
            # The run that was supposed to write this card did not finish, so there
            # is no card whose answer could mean anything (#685).
            raise RuntimeError(
                "coach-card run ended "
                f"{state.get('coachCardState') or 'unknown'!r}, so there is no card "
                "from a completed run to answer"
            )
        artifact_id = state.get("cardArtifactId")
        question_id = state.get("cardQuestionId")
        if not artifact_id or not question_id:
            raise RuntimeError("no coach card bound to a question to answer")
        status, view = http.request("GET", f"/api/artifacts/{artifact_id}")
        fail_if(status, view, "get-card")
        blocks = [
            block
            for block in (view.get("document") or [])
            if isinstance(block, dict) and block.get("component") == "choice"
        ]
        if len(blocks) != 1:
            raise RuntimeError(
                f"the card has {len(blocks)} 'choice' blocks, so 'which was answered' has no answer"
            )
        component_id = str(blocks[0].get("id") or "")
        correct = state.get("cardCorrectKeys") or []
        wrong = next(
            (key for key in (state.get("cardOptionKeys") or []) if key not in correct), None
        )
        if wrong is None:
            raise RuntimeError("the coach's question declares no wrong option to submit")
        status, body = http.request(
            "POST",
            f"/api/artifacts/{artifact_id}/submissions",
            {
                "revision": int(view["revision"]),
                "componentId": component_id,
                "answer": {"kind": "choice", "selectedOptionKeys": [wrong]},
            },
        )
        fail_if(status, body, "submit-card")
        write_evidence("submission.json", body)
        feedback = body.get("feedback") or {}
        judgement = feedback.get("judgement") or {}
        review = feedback.get("review") or {}
        state["cardAttemptId"] = judgement.get("attemptId")
        state["cardJudgement"] = judgement.get("result")
        # The submission's own ids are the only ones the schedule check may use
        # (#685): a row looked up by question id can belong to another attempt.
        state["cardReview"] = review
        state["cardReviewPolicy"] = feedback.get("reviewPolicy")
        ok = (
            judgement.get("source") == "app_judged"
            and judgement.get("result") == "wrong"
            and feedback.get("reviewPolicy") == "scheduled"
            and bool(review)
            and bool(judgement.get("attemptId"))
            and bool(review.get("scheduleId"))
        )
        return ok, (
            f"card={artifact_id} question={question_id} component={component_id} "
            f"picked={wrong} result={judgement.get('result')} "
            f"source={judgement.get('source')} attempt={judgement.get('attemptId')} "
            f"reviewPolicy={feedback.get('reviewPolicy')} "
            f"reviewDue={review.get('dueAt')} reviewCard={review.get('cardId')} "
            f"schedule={review.get('scheduleId')} reviewSession={review.get('sessionId')}"
        ), {"card": artifact_id, "submission": body}

    # 11 - the same question id at the card, the attempt and the schedule
    def step_card_review() -> tuple[bool, str, dict]:
        artifact_id = state.get("cardArtifactId")
        question_id = state.get("cardQuestionId")
        if not artifact_id or not question_id:
            raise RuntimeError("no coach question to trace into review")
        attempt_id = str(state.get("cardAttemptId") or "")
        review = state.get("cardReview") or {}
        schedule_id = str(review.get("scheduleId") or "")
        if not attempt_id or not schedule_id:
            raise RuntimeError(
                "the submission returned attempt="
                f"{attempt_id or '-'} schedule={schedule_id or '-'}: without this "
                "submission's own ids, no row can be bound to this answer"
            )
        # Each surface is read from its own owner: the card from the artifact API,
        # the attempt from the row the answer wrote, the schedule from the row this
        # submission named, the FSRS history from the attempt it names.
        status, card = http.request("GET", f"/api/artifacts/{artifact_id}")
        fail_if(status, card, "re-read-card")
        attempt_rows = _readonly_rows(
            "SELECT question_id, result FROM answer_attempts WHERE id = ?;",
            (attempt_id,),
        )
        attempt_question = str(attempt_rows[0][0]) if attempt_rows else None
        attempt_result = str(attempt_rows[0][1]) if attempt_rows else None
        schedule_rows = _readonly_rows(
            "SELECT id, session_id, scope_json, due_at FROM review_schedules WHERE id = ?;",
            (schedule_id,),
        )
        schedule_row: dict | None = None
        if schedule_rows:
            row = schedule_rows[0]
            try:
                concept_id = json.loads(row[2] or "{}").get("conceptId")
            except ValueError:
                concept_id = None
            schedule_row = {
                "id": str(row[0]),
                "sessionId": str(row[1] or ""),
                "conceptId": None if concept_id is None else str(concept_id),
                "dueAt": row[3],
            }
        # Kept from #680, unchanged and only as evidence: which concept ids exist
        # somewhere in the table. It is not what decides the pass any more.
        all_concepts: list[str | None] = []
        for row in _readonly_rows("SELECT scope_json FROM review_schedules;"):
            try:
                value = json.loads(row[0] or "{}").get("conceptId")
            except ValueError:
                value = None
            all_concepts.append(None if value is None else str(value))
        fsrs_rows = _readonly_rows(
            "SELECT h.attempt_id, a.question_id, h.card_id, c.due_at "
            "FROM fsrs_review_history h "
            "LEFT JOIN answer_attempts a ON a.id = h.attempt_id "
            "JOIN fsrs_cards c ON c.id = h.card_id "
            "WHERE h.attempt_id = ?;",
            (attempt_id,),
        )
        this_attempt = [
            {
                "attemptId": row[0],
                "questionId": row[1],
                "cardId": row[2],
                "dueAt": row[3],
            }
            for row in fsrs_rows
        ]
        # What #680 read as "the review exists": any row for this question. Recorded
        # so a substitution by a historical row is visible in the evidence.
        for_question = [
            {"attemptId": row[0], "questionId": row[1], "dueAt": row[2]}
            for row in _readonly_rows(
                "SELECT h.attempt_id, a.question_id, c.due_at "
                "FROM fsrs_review_history h "
                "LEFT JOIN answer_attempts a ON a.id = h.attempt_id "
                "JOIN fsrs_cards c ON c.id = h.card_id "
                "WHERE a.question_id = ?;",
                (question_id,),
            )
        ]
        evidence_row = {
            "card": {
                "artifactId": artifact_id,
                "practiceQuestionId": card.get("practiceQuestionId"),
            },
            "attempt": {
                "attemptId": attempt_id,
                "questionId": attempt_question,
                "result": attempt_result,
            },
            "reviewSchedule": {
                "expectedConceptId": f"practice:{question_id}",
                "scheduleId": schedule_id,
                "reviewSessionId": review.get("sessionId"),
                "bound": schedule_row,
                "allConceptIds": all_concepts,
            },
            "fsrs": {"thisAttempt": this_attempt, "forQuestion": for_question},
        }
        ok, detail, payload = card_review_verdict(
            question_id=question_id,
            card_question=card.get("practiceQuestionId"),
            attempt_id=attempt_id,
            attempt_question=attempt_question,
            attempt_result=attempt_result,
            review=review,
            schedule_row=schedule_row,
            all_schedule_concepts=all_concepts,
            fsrs_rows=this_attempt,
            evidence=evidence_row,
        )
        write_evidence("review-trace.json", payload)
        return ok, (
            f"{detail} "
            f"trace={(evidence / 'coach-card' / 'review-trace.json').relative_to(ROOT)}"
        ), payload

    def step_launch() -> tuple[bool, str, dict]:
        state["process"] = proc.pid
        return True, f"pid={proc.pid} port={port} log={log_path.name}", {}

    available = {
        "launch": step_launch,
        "capability": lambda: _capability(http),
        "provider": lambda: _configure_provider(http, base_url, api_key, model),
        "import": step_import,
        "units": step_units,
        "thread": step_thread,
        "coach": step_coach,
        "explainer": step_explainer,
        "pack": step_pack,
        "answer": step_answer,
        "review": step_review,
        "coach-card": step_coach_card,
        "card-answer": step_card_answer,
        "card-review": step_card_review,
    }

    try:
        wait_health(http, proc)
        for step_name in SCENARIO_STEPS[scenario]:
            attempt(step_name, available[step_name])
    finally:
        log.flush()
        if keep:
            print(f"\nbackend left running: pid={proc.pid} port={port} log={log_path}")
        else:
            try:
                os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
            except ProcessLookupError:
                pass
            try:
                proc.wait(timeout=20)
            except subprocess.TimeoutExpired:
                os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
        log.close()

    (evidence / "steps.json").write_text(
        json.dumps(
            {
                "fixture": str(fixture),
                "scenario": scenario,
                "command": " ".join(
                    "[redacted]" if part == api_key else part for part in sys.argv
                ),
                "totalSeconds": round(time.time() - started_at, 1),
                "model": model,
                "baseUrl": base_url,
                "apiKey": redact(api_key),
                "runtime": str(dsh_bin),
                "runtimePresent": dsh_bin.exists(),
                "steps": [
                    {"name": s.name, "result": s.result, "detail": s.detail,
                     "seconds": round(s.seconds, 1), "payload": s.payload}
                    for s in steps
                ],
                "state": {k: v for k, v in state.items() if k != "units"},
            },
            ensure_ascii=False,
            indent=2,
        )
    )

    width = max((len(s.name) for s in steps), default=8)
    print()
    for step in steps:
        print(f"  {step.result:4}  {step.name.ljust(width)}  {step.seconds:6.1f}s  {step.detail}")
    failed = [s for s in steps if s.result != "PASS"]
    print()
    print(f"budget {'(real model calls)' if True else ''}: {len(steps) - len(failed)} passed, {len(failed)} failed")
    print(f"evidence: {evidence}")
    return min(len(failed), 120)


def _capability(http: Http, seconds: float = 120.0) -> tuple[bool, str, object]:
    """Wait for the runtime assembly thread: `assembling` is not a failure yet."""
    deadline = time.time() + seconds
    body = {}
    while True:
        status, body = http.request("GET", "/api/agent/capability")
        if status >= 400:
            raise RuntimeError(f"capability -> HTTP {status}: {body}")
        state = body.get("runtime_state") or "unknown"
        if state != "assembling" or time.time() >= deadline:
            break
        time.sleep(1.0)
    flags = {
        "runtime": body.get("runtime_state"),
        "profile": body.get("profile_ready"),
        "credential": body.get("credential_configured"),
    }
    # The runtime must be assembled; a DSH profile is only needed by the
    # onboarding path, and the run path works without it (`reason=no_profile`
    # still produced a real model answer). Report it instead of failing on it.
    ok = flags["runtime"] == "ready"
    return ok, f"runtime={flags['runtime']} profile={flags['profile']} reason={body.get('reason')}", body


def _configure_provider(
    http: Http, base_url: str, api_key: str, model: str, name: str = "real-flow"
) -> tuple[bool, str, object]:
    status, body = http.request(
        "POST",
        "/api/agent/providers",
        {
            "name": name,
            "baseUrl": base_url,
            "models": [{"id": model, "name": model}],
            "currentModelId": model,
            "authMode": "api_key",
            "apiKey": api_key,
        },
    )
    if status >= 400:
        raise RuntimeError(f"create-provider -> HTTP {status}: {body}")
    provider_id = (
        body.get("id")
        or body.get("providerId")
        or (body.get("provider") or {}).get("id")
    )
    if not provider_id:
        # The create response is a view; the list is the authoritative shape.
        status, listing = http.request("GET", "/api/agent/providers")
        if status < 400 and isinstance(listing, dict):
            for row in listing.get("providers") or []:
                if row.get("name") == name:
                    provider_id = row.get("id")
                    break
    status, active = http.request(
        "PUT", "/api/agent/active-provider", {"providerId": provider_id}
    )
    if status >= 400:
        raise RuntimeError(f"activate-provider -> HTTP {status}: {active}")
    status, capability = http.request("GET", "/api/agent/capability")
    connectivity = (capability or {}).get("providerConnectivity") or {}
    state = connectivity.get("state") if isinstance(connectivity, dict) else connectivity
    ok = bool((capability or {}).get("credentialConfigured")
              or (capability or {}).get("credential_configured"))
    return ok, f"provider={provider_id} model={model} connectivity={state}", {
        "provider": body, "capability": capability,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default=os.environ.get(
        "ZHIFAN_REAL_BASE_URL", "http://192.168.208.1:3425/v1"))
    parser.add_argument("--api-key", default=None)
    parser.add_argument("--model", default=os.environ.get(
        "ZHIFAN_REAL_MODEL", "opencode-go/deepseek-v4.1-flash"))
    parser.add_argument("--dsh-bin", default=os.environ.get(
        "ZHIFAN_DSH_BIN", str(Path.home() / ".cache" / "zf" / "dsh-linux" / "dsh")))
    parser.add_argument("--fixture", default=None)
    parser.add_argument("--expect-units", type=int, default=1)
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--keep", action="store_true")
    parser.add_argument("--timeout", type=float, default=300.0)
    parser.add_argument(
        "--scenario",
        default="flow",
        choices=("flow", "coach-card"),
        help="flow: the existing end-to-end walk; coach-card: the coach writes"
        " the practice question itself (#518)",
    )
    parser.add_argument(
        "--plan",
        action="store_true",
        help="print what this scenario would run and exit; launches nothing and"
        " makes no model call",
    )
    args = parser.parse_args()

    if args.plan:
        print(f"scenario   {args.scenario}")
        print(f"provider   {args.base_url}")
        print(f"model      {args.model}")
        print(f"fixture    {args.fixture or '(the built-in TCP fixture)'}")
        print(f"port       {args.port or 'first free from 3211'}")
        print(f"key        {redact(os.environ.get('ZHIFAN_REAL_API_KEY') or '')}")
        print("steps:")
        for index, name in enumerate(SCENARIO_STEPS[args.scenario], start=1):
            print(f"  {index:2}. {name}")
        print("no backend launched, no model call made")
        return 0

    if not VENV_PYTHON.exists():
        raise SystemExit(
            f"BLOCKED: no backend venv at {VENV_PYTHON}. "
            "Run `bash scripts/backend-python.sh --version` once."
        )

    fixture = Path(args.fixture) if args.fixture else None
    if fixture is None:
        stamp = time.strftime("%Y%m%d-%H%M%S")
        fixture = ROOT / ".logs" / "real-flow" / f"fixture-{stamp}.md"
        fixture.parent.mkdir(parents=True, exist_ok=True)
        fixture.write_text(FIXTURE, encoding="utf-8")
    if not fixture.exists():
        raise SystemExit(f"BLOCKED: fixture not found: {fixture}")

    api_key = resolve_api_key(args.api_key)
    dsh_bin = Path(args.dsh_bin).expanduser()
    port = args.port or free_port(3211)

    print(f"provider   {args.base_url}")
    print(f"model      {args.model}")
    print(f"key        {redact(api_key)}")
    print(f"runtime    {dsh_bin} ({'present' if dsh_bin.exists() else 'MISSING'})")
    print(f"fixture    {fixture}")
    print(f"port       {port}")

    return run(
        base_url=args.base_url,
        api_key=api_key,
        model=args.model,
        dsh_bin=dsh_bin,
        fixture=fixture,
        expect_units=args.expect_units,
        port=port,
        keep=args.keep,
        timeout=args.timeout,
        scenario=args.scenario,
    )


if __name__ == "__main__":
    sys.exit(main())
