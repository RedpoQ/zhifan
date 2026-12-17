#!/usr/bin/env python3
"""Harness Benchmark V1: six learning scenarios measured through a real gateway.

One run does what this file documents, nothing more:

  * launches an isolated backend (own HOME, own data root, own port) with a real
    DSH runtime and a real provider, exactly like ``scripts/verify-real-flow.py``;
  * drives six scenarios over the existing public HTTP API -- no new endpoint, no
    new table, no new scheduler;
  * reads what the gateway itself recorded for that scenario's traffic, and what
    the product persisted, into one evidence directory;
  * prints one line per scenario and a comparison table.

Why a separate identity per scenario: the gateway scores an *agent* over a time
window, so two scenarios sharing one app key cannot be told apart in its Context
report. Each scenario therefore names itself with its own key
(``magpie-zhifan-bench-<scenario>``), and the product's own key stays
``magpie-zhifan``. Nothing is changed in the gateway, in its settings, or in the
product for this.

What it deliberately does not do: score anything itself. The Context Score and
its four sub-scores are the gateway's, read from its Context page (it exposes no
API for them) -- this script writes ``context-windows.json`` naming the six agent
ids whose cards to read. Everything else here is a recorded fact.

Usage (from the task worktree). ``-u`` matters: without it a redirected run prints
nothing for ten minutes, because stdout is block-buffered.

  bash scripts/backend-python.sh -u "$PWD/scripts/harness-benchmark.py" \
      --api-key-prefix magpie-zhifan-bench \
      --gateway http://192.168.208.1:3425 \
      --gateway-admission-key "$(cat ~/.magpie-wsl-key)" \
      --model opencode-go/deepseek-v4.1-flash

  # one scenario at a time, or a subset
  ... --only material --only practice
  # keep the backend alive to read the Context page afterwards
  ... --keep

Exit status is the number of scenarios that did not complete cleanly.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import signal
import sqlite3
import statistics
import subprocess
import sys
import time
import urllib.parse
import urllib.request
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"

#: The six scenarios, in the order they run. Each one is one identity key and
#: one conversation, so its traffic and its session are separable afterwards.
SCENARIOS = (
    "free",
    "material",
    "skill",
    "artifact",
    "practice",
    "long",
)

#: What each scenario is here to measure, so a baseline line says what it is.
SCENARIO_TITLES = {
    "free": "自由学习（无资料线程 + 教练多轮）",
    "material": "教材陪学（导入 → 单元 → 线程 → 教练）",
    "skill": "教学 Skill 激活与切换（三种 mode×skill 路由）",
    "artifact": "工件生成与业务工具调用（讲解工件 + 教练工具）",
    "practice": "练习与点评（题包 → 对/错作答 → 复习排程）",
    "long": "长会话、历史裁剪与跨重启恢复",
}


def _load_helper():
    """The real-flow driver, as a module: its Http/port/health helpers are reused.

    A second copy of a launcher and an HTTP client is how two drivers drift; the
    real-flow driver already owns "start an isolated backend, talk to it".
    """

    path = ROOT / "scripts" / "verify-real-flow.py"
    spec = importlib.util.spec_from_file_location("verify_real_flow", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    # ``@dataclass`` reads its own module out of ``sys.modules`` while it builds
    # the class, so the module has to be registered before it runs.
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


VF = _load_helper()


# ---------------------------------------------------------------------------
# recording
# ---------------------------------------------------------------------------


class Step:
    __slots__ = ("name", "kind", "started", "ended", "ok", "detail")

    def __init__(self, name: str, kind: str) -> None:
        self.name = name
        self.kind = kind  # coach | direct | probe | local
        self.started = 0.0
        self.ended = 0.0
        self.ok = False
        self.detail = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "kind": self.kind,
            "started": _iso(self.started),
            "ended": _iso(self.ended),
            "seconds": round(self.ended - self.started, 2),
            "ok": self.ok,
            "detail": self.detail,
        }


def _iso(epoch: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(epoch))


class Scenario:
    def __init__(self, name: str, key: str, model: str) -> None:
        self.name = name
        self.key = key
        self.agent = key[len("magpie-"):] if key.startswith("magpie-") else key
        self.model = model
        self.steps: list[Step] = []
        self.facts: dict[str, Any] = {}
        self.thread_id: str | None = None
        self.conversation_id: str | None = None
        self.document_id: str | None = None
        self.unit_id: str | None = None
        self.runs: list[str] = []
        self.tool_calls: list[dict[str, Any]] = []
        self.started_at = 0.0
        self.ended_at = 0.0

    # -- record one step -------------------------------------------------
    def step(self, name: str, kind: str, fn: Callable[[Step], None]) -> bool:
        step = Step(name, kind)
        self.steps.append(step)
        step.started = time.time()
        try:
            fn(step)
        except (Exception, SystemExit) as exc:
            # A failed step is evidence, not a crash. ``SystemExit`` is here on
            # purpose: the launcher this driver reuses reports a dead backend by
            # raising it, and letting it through would end the whole run.
            step.ok = False
            step.detail = f"{type(exc).__name__}: {exc}"
        finally:
            step.ended = time.time()
        print(f"  {'PASS' if step.ok else 'FAIL'}  {name:16s} {step.ended - step.started:6.1f}s  {step.detail}")
        return step.ok

    def failed(self) -> list[str]:
        return [s.name for s in self.steps if not s.ok]

    def as_dict(self) -> dict[str, Any]:
        return {
            "scenario": self.name,
            "title": SCENARIO_TITLES[self.name],
            "agent": self.agent,
            "identityKey": self.key,
            "model": self.model,
            "threadId": self.thread_id,
            "conversationId": self.conversation_id,
            "documentId": self.document_id,
            "unitId": self.unit_id,
            "runs": self.runs,
            "steps": [s.as_dict() for s in self.steps],
            "toolCalls": self.tool_calls,
            "facts": self.facts,
            "failedSteps": self.failed(),
            "totalSeconds": (
                round(self.ended_at - self.started_at, 2)
                if self.started_at and self.ended_at
                else None
            ),
        }


# ---------------------------------------------------------------------------
# product API helpers (all over the public HTTP surface)
# ---------------------------------------------------------------------------


def configure_provider(http, *, name: str, base_url: str, api_key: str, model: str) -> dict[str, Any]:
    """Create and activate the provider, through the real-flow driver's own helper.

    That helper also reads ``/api/agent/capability``, so an unreachable provider is
    reported once here instead of six times as six failed scenarios.
    """

    ok, detail, payload = VF._configure_provider(http, base_url, api_key, model, name=name)
    if not ok:
        raise RuntimeError(f"provider not usable: {detail}")
    provider_id = (payload.get("provider") or {}).get("id") if isinstance(payload, dict) else None
    return {"providerId": provider_id, "detail": detail}


def thread_from(body: dict[str, Any]) -> tuple[str | None, str | None]:
    """``(threadId, conversationId)`` from any answer that carries a thread bundle."""

    thread = ((body.get("bundle") or {}).get("thread") or body.get("thread") or {})
    return (
        body.get("threadId") or thread.get("id") or body.get("id"),
        thread.get("conversationId"),
    )


def probe_models(base_url: str, key: str) -> dict[str, Any]:
    """The connection probe, measured on its own.

    The gateway answers ``GET /v1/models`` without writing a request row, so the
    probe keeps its own latency here instead of being folded into a coach number.
    """

    started = time.time()
    request = urllib.request.Request(f"{base_url}/models", headers={"accept": "application/json"})
    request.add_header("Authorization", f"Bearer {key}")
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            body = json.loads(response.read().decode())
        models = [m.get("id") for m in (body.get("data") or []) if isinstance(m, dict)]
        return {"status": response.status, "ms": int((time.time() - started) * 1000), "models": len(models)}
    except Exception as exc:
        return {"status": None, "ms": int((time.time() - started) * 1000), "error": f"{type(exc).__name__}: {exc}"}


def import_fixture(http, path: Path) -> dict[str, Any]:
    status, body = http.upload("/api/documents/upload", path)
    if status >= 400:
        raise RuntimeError(f"upload -> HTTP {status}: {body}")
    return body


def learning_context(http, thread_id: str) -> dict[str, Any]:
    status, body = http.request("GET", f"/api/agent/learning-context?studyThreadId={thread_id}")
    if status >= 400:
        raise RuntimeError(f"learning-context -> HTTP {status}: {body}")
    return body


TERMINAL_STATES = {"completed", "failed", "cancelled", "interrupted"}

#: How long one coach run may take before the driver stops waiting. ``main`` sets
#: it from ``--run-timeout``; every run goes through here so it cannot drift.
RUN_TIMEOUT = 420.0


def _skill_name(args: Any) -> str | None:
    """The skill a ``skill`` tool call names, from either argument shape."""

    payload: Any = args
    if isinstance(args, str):
        try:
            payload = json.loads(args)
        except ValueError:
            return None
    if isinstance(payload, dict):
        name = payload.get("name") or payload.get("skill") or payload.get("skillName")
        return str(name) if name else None
    return None


def _collect_events(http, run_id: str, after: int = 0) -> tuple[list[dict[str, Any]], int]:
    """Every event so far, and the cursor to resume from."""

    events: list[dict[str, Any]] = []
    cursor = after
    while True:
        status, page = http.request(
            "GET", f"/api/agent/runs/{run_id}/events?limit=200&after={cursor}"
        )
        if status >= 400 or not isinstance(page, dict):
            break
        batch = page.get("events") or []
        events.extend(batch)
        nxt = page.get("nextCursor")
        cursor = int(nxt) if isinstance(nxt, int) else cursor + len(batch)
        if not page.get("hasMore") or not batch:
            break
    return events, cursor


def drive_run(
    http,
    scenario: Scenario,
    *,
    text: str,
    teaching_mode: str | None = None,
    thread_id: str | None = None,
    context: dict[str, Any] | None = None,
    timeout: float | None = None,
    confirm: bool = False,
) -> dict[str, Any]:
    """One coach run, polled to an end, with its events collected.

    ``confirm`` answers a confirmation the run asks for, the way a learner would.
    Without it a run that proposes a change waits for its confirmation window and
    then ends ``interrupted`` -- real behaviour, but not what a scenario measuring
    a business tool call is asking about.
    """

    budget = RUN_TIMEOUT if timeout is None else timeout
    if thread_id is not None:
        stamp = dict((learning_context(http, thread_id).get("stamp") or {}))
        payload_context: dict[str, Any] = dict(stamp)
        payload_context["studyThreadId"] = thread_id
        if context:
            payload_context.update(context)
    else:
        payload_context = dict(context or {})

    body: dict[str, Any] = {
        "input": text,
        "context": payload_context,
        "idempotencyKey": f"bench-{scenario.name}-{uuid.uuid4().hex}",
    }
    if teaching_mode:
        body["teachingMode"] = teaching_mode
    status, created = http.request("POST", "/api/agent/runs", body)
    if status >= 400:
        raise RuntimeError(f"create-run -> HTTP {status}: {created}")
    run_id = created.get("runId")
    scenario.runs.append(run_id)
    scenario.conversation_id = created.get("conversationId") or scenario.conversation_id

    confirmed: set[str] = set()
    events: list[dict[str, Any]] = []
    cursor = 0
    deadline = time.time() + budget
    detail: dict[str, Any] = created
    while time.time() < deadline:
        status, detail = http.request("GET", f"/api/agent/runs/{run_id}")
        if status >= 400:
            raise RuntimeError(f"get-run -> HTTP {status}: {detail}")
        fresh, cursor = _collect_events(http, run_id, cursor)
        events.extend(fresh)
        if confirm:
            for event in fresh:
                payload = event.get("payload") or {}
                action_id = payload.get("actionId")
                if event.get("type") == "tool_proposed" and action_id and action_id not in confirmed:
                    confirmed.add(action_id)
                    asked = {
                        "actionCategory": payload.get("category") or payload.get("tool"),
                        "runId": run_id,
                        "conversationId": detail.get("conversationId"),
                    }
                    status, answer = http.request(
                        "POST", f"/api/agent/actions/{action_id}/confirm", asked
                    )
                    if status >= 400:
                        raise RuntimeError(f"confirm {action_id} -> HTTP {status}: {answer}")
        if detail.get("state") in TERMINAL_STATES:
            break
        time.sleep(2)
    abandoned = detail.get("state") not in TERMINAL_STATES
    if truncated:
        lines += ["", "**网关记录在页数上限处停止**（更早的行没有取到，"
                  "「该身份请求」在这几个场景里是下限）：", "",
                  "- " + "、".join(f"`{name}`" for name in truncated)]
    if abandoned:
        # A run still executing when its budget ran out keeps making requests, and
        # those land in whatever step is open next. Saying so is the difference
        # between "the next step was busy" and "we stopped looking".
        scenario.facts.setdefault("abandonedRuns", []).append(run_id)
        print(
            f"  NOTE  run {run_id} still {detail.get('state')} after {budget:.0f}s; "
            "its later requests can land in the next step's window"
        )

    if not events:
        events, cursor = _collect_events(http, run_id, 0)

    text_out = ""
    calls: dict[str, dict[str, Any]] = {}
    for event in events:
        payload = event.get("payload") or {}
        if isinstance(payload.get("text"), str):
            text_out += payload["text"]
        if event.get("type") == "tool_proposed":
            key = payload.get("callId") or payload.get("actionId") or f"anon-{event.get('seq')}"
            entry = calls.setdefault(key, {"run": run_id, "tool": None, "ok": None, "result": None})
            entry["tool"] = entry["tool"] or payload.get("tool")
            args = payload.get("arguments")
            # The full value is parsed for the skill name first: truncating before
            # parsing turns a real skill call into "no skill loaded" (a 400-char
            # argument list would raise and be dropped).
            entry["skillName"] = _skill_name(args)
            entry["arguments"] = (
                json.dumps(args, ensure_ascii=False)[:400] if isinstance(args, dict)
                else (args[:400] if isinstance(args, str) else None)
            )
        elif event.get("type") == "tool_result":
            key = payload.get("callId") or payload.get("actionId")
            entry = calls.setdefault(key or f"anon-{event.get('seq')}", {"run": run_id, "tool": None})
            entry["ok"] = payload.get("ok")
            result = payload.get("result")
            entry["result"] = (result[:400] if isinstance(result, str) else result)
    scenario.tool_calls.extend(calls.values())

    return {
        "runId": run_id,
        "state": detail.get("state"),
        # a run the driver stopped waiting for is still executing, so its later
        # requests land in whatever window comes next: say so instead of letting
        # the following step absorb them silently.
        "abandoned": abandoned,
        "finishReason": detail.get("finishReason"),
        "errorCode": detail.get("errorCode"),
        "conversationId": detail.get("conversationId"),
        "text": text_out,
        "events": len(events),
        "toolCalls": len(calls),
        "humanCalls": [e for e in events if e.get("type") == "human_input_request"],
        "confirmed": sorted(confirmed),
    }


def practice_pack(http, thread_id: str) -> dict[str, Any]:
    status, body = http.request("POST", f"/api/study-threads/{thread_id}/practice-pack", {})
    if status >= 400:
        raise RuntimeError(f"practice-pack -> HTTP {status}: {body}")
    return body.get("pack") or body


def answer_keys(data_root: Path, item: dict[str, Any]) -> tuple[str | None, str | None]:
    """``(correct key, a wrong key)`` read from the isolated database, read-only.

    The pack read deliberately carries no answer key, so the driver reads its own
    data root instead of asking the product to reveal one. This mirrors the rule
    ``scripts/verify-real-flow.py`` already uses: no options or no declared answer
    is reported as missing, and a "wrong" key is one that is not among the correct
    ones -- a question with two correct answers must not hand back a second one.
    """

    question_id = str(item.get("questionId") or "")
    db_path = data_root / "index" / "zhifan.sqlite3"
    if not question_id or not db_path.exists():
        return None, None
    try:
        connection = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=20)
    except sqlite3.Error:
        return None, None
    try:
        row = connection.execute(
            "SELECT options_json, correct_answers_json FROM questions WHERE id = ?;",
            (question_id,),
        ).fetchone()
    except sqlite3.Error:
        return None, None
    finally:
        connection.close()
    if row is None:
        return None, None
    options = [str(option.get("key") if isinstance(option, dict) else option) for option in json.loads(row[0] or "[]")]
    correct = [str(key) for key in json.loads(row[1] or "[]")]
    if not options or not correct:
        return None, None
    return correct[0], next((key for key in options if key not in correct), None)


def submit_item(http, thread_id: str, item: dict[str, Any], *, key: str | None) -> dict[str, Any]:
    item_id = item.get("itemId") or item.get("id")
    status, answer = http.request(
        "POST",
        f"/api/study-threads/{thread_id}/practice-pack/items/{item_id}/submit",
        {"idempotencyKey": f"bench-{uuid.uuid4().hex}", "selectedKey": key},
    )
    if status >= 400:
        raise RuntimeError(f"submit -> HTTP {status}: {answer}")
    return answer


# ---------------------------------------------------------------------------
# the six scenarios
# ---------------------------------------------------------------------------


def scenario_free(http, sc: Scenario, args) -> None:
    def create(step: Step) -> None:
        status, body = http.request(
            "POST",
            "/api/study-threads",
            {
                "problemStatement": "为什么 TCP 建连要三次握手而不是两次？",
                "title": "自由学习：TCP 建连",
                "idempotencyKey": f"bench-free-{uuid.uuid4().hex}",
            },
        )
        if status >= 400:
            raise RuntimeError(f"create-thread -> HTTP {status}: {body}")
        sc.thread_id, sc.conversation_id = thread_from(body)
        thread = ((body.get("bundle") or {}).get("thread") or {})
        step.ok = bool(sc.thread_id)
        step.detail = f"thread={sc.thread_id} conversation={sc.conversation_id}"
        sc.facts["sourceRefIsNull"] = thread.get("sourceRef") is None

    sc.step("thread", "local", create)

    prompts = [
        "我想自己弄明白：为什么被动方不能只看两步就确认建连成功？请用问题带我想。",
        "那如果第三步的 ACK 丢了会怎样？继续问我。",
    ]
    for index, prompt in enumerate(prompts, start=1):
        def turn(step: Step, prompt=prompt) -> None:
            result = drive_run(http, sc, text=prompt, teaching_mode="guided", thread_id=sc.thread_id)
            step.ok = result["state"] == "completed" and bool(result["text"].strip())
            step.detail = (
                f"run={result['runId'][:14]} state={result['state']} "
                f"chars={len(result['text'])} tools={result['toolCalls']}"
            )
            sc.facts[f"turn{index}"] = {
                "state": result["state"],
                "chars": len(result["text"]),
                "toolCalls": result["toolCalls"],
            }

        sc.step(f"coach-{index}", "coach", turn)


def _material_setup(http, sc: Scenario, args) -> None:
    def upload(step: Step) -> None:
        body = import_fixture(http, args.fixture)
        sc.document_id = body.get("documentId") or body.get("id")
        step.ok = bool(sc.document_id)
        step.detail = f"document={sc.document_id} chunks={body.get('chunkCount')}"

    sc.step("import", "local", upload)

    def units(step: Step) -> None:
        status, body = http.request(
            "POST", f"/api/documents/{sc.document_id}/generate-learning-units", {}
        )
        if status >= 400:
            raise RuntimeError(f"generate-units -> HTTP {status}: {body}")
        units_list = body.get("units") or body.get("learningUnits") or []
        sc.unit_id = (units_list[0] or {}).get("id") if units_list else None
        step.ok = bool(sc.unit_id)
        step.detail = f"units={len(units_list)} first={((units_list[0] or {}).get('title') or '')[:24]}"

    sc.step("units", "local", units)

    def thread(step: Step) -> None:
        status, body = http.request(
            "POST",
            "/api/study-threads/open-unit",
            {
                "problemStatement": "为什么第三次握手不能省掉？",
                "title": "教材陪学：三次握手",
                "idempotencyKey": f"bench-{sc.name}-{uuid.uuid4().hex}",
                "sourceRef": {"documentId": sc.document_id, "learningUnitId": sc.unit_id},
            },
        )
        if status >= 400:
            raise RuntimeError(f"open-unit -> HTTP {status}: {body}")
        sc.thread_id, opened = thread_from(body)
        sc.conversation_id = opened or sc.conversation_id
        step.ok = bool(sc.thread_id)
        step.detail = f"thread={sc.thread_id} conversation={sc.conversation_id}"

    sc.step("thread", "local", thread)


def scenario_material(http, sc: Scenario, args) -> None:
    _material_setup(http, sc, args)

    prompts = [
        "我卡在这里：为什么第三次握手不能省掉？请用问题引导我自己想出来。",
        "你再推一步：第三步补的到底是哪一条信息？",
    ]
    for index, prompt in enumerate(prompts, start=1):
        def turn(step: Step, prompt=prompt) -> None:
            result = drive_run(http, sc, text=prompt, teaching_mode="guided", thread_id=sc.thread_id)
            step.ok = result["state"] == "completed" and bool(result["text"].strip())
            step.detail = (
                f"run={result['runId'][:14]} state={result['state']} "
                f"chars={len(result['text'])} tools={result['toolCalls']}"
            )
            sc.facts[f"turn{index}"] = {
                "state": result["state"],
                "chars": len(result["text"]),
                "toolCalls": result["toolCalls"],
            }

        sc.step(f"coach-{index}", "coach", turn)


SKILL_TURNS = (
    # (teachingMode, prompt) -- the mode owns the interaction contract; the skill
    # is what the runtime loads for it. Three pairs, so the switch is visible in
    # the run events (the ``skill`` tool's argument) and in the gateway's
    # "Skills" share of the prompt.
    ("guided", "先别给答案：你怎么判断我现在卡在哪一步？"),
    ("direct_answer", "直接把四次挥手为什么需要四次讲清楚，给一个例子。"),
    ("independent_practice", "别讲解，直接出一道只考「为什么不是两步」的题让我答。"),
)


def scenario_skill(http, sc: Scenario, args) -> None:
    _material_setup(http, sc, args)
    loaded: list[str] = []
    for index, (mode, prompt) in enumerate(SKILL_TURNS, start=1):
        def turn(step: Step, mode=mode, prompt=prompt) -> None:
            result = drive_run(http, sc, text=prompt, teaching_mode=mode, thread_id=sc.thread_id)
            names = [
                call["skillName"]
                for call in sc.tool_calls
                if call.get("run") == result["runId"]
                and call.get("tool") == "skill"
                and call.get("skillName")
            ]
            loaded.extend(names)
            step.ok = result["state"] == "completed" and bool(result["text"].strip())
            step.detail = (
                f"mode={mode} run={result['runId'][:14]} state={result['state']} "
                f"skills={names or '-'} tools={result['toolCalls']}"
            )
            sc.facts[f"turn{index}"] = {
                "mode": mode,
                "state": result["state"],
                "skills": names,
                "toolCalls": result["toolCalls"],
                "chars": len(result["text"]),
            }

        sc.step(f"skill-{index}", "coach", turn)
    sc.facts["skillsLoaded"] = loaded
    sc.facts["skillsDistinct"] = len({name for name in loaded})


def scenario_artifact(http, sc: Scenario, args) -> None:
    _material_setup(http, sc, args)

    def explainer(step: Step) -> None:
        status, body = http.request(
            "POST",
            "/api/artifacts/explainers",
            {"learningUnitId": sc.unit_id, "forceInteractive": True},
        )
        if status >= 400:
            raise RuntimeError(f"explainer -> HTTP {status}: {body}")
        artifact = body.get("artifact") or {}
        document = artifact.get("document") or {}
        html = document.get("html") or ""
        # Both counts come from the same reading the real-flow driver uses: the
        # data node the iframe itself consumes, and the nodes it rendered.
        demo = (VF._explainer_data(html).get("demo") or {})
        messages = demo.get("messages") or []
        rendered = html.count('id="msg-')
        step.ok = body.get("status") == "generated" and body.get("provenance") == "model"
        step.detail = (
            f"status={body.get('status')} provenance={body.get('provenance')} "
            f"id={artifact.get('artifactId') or artifact.get('id')} "
            f"demoShape={document.get('demoShape') or '-'} messages={len(messages)} "
            f"rendered={rendered} fallback={body.get('demoFallbackReason') or '-'}"
        )
        sc.facts["artifact"] = {
            "status": body.get("status"),
            "provenance": body.get("provenance"),
            "id": artifact.get("artifactId") or artifact.get("id"),
            "kind": artifact.get("kind"),
            "demoShape": document.get("demoShape"),
            "messages": len(messages),
            "renderedNodes": rendered,
            "fallbackReason": body.get("demoFallbackReason"),
        }

    sc.step("explainer", "direct", explainer)

    def tool_turn(step: Step) -> None:
        result = drive_run(
            http,
            sc,
            text="把刚才这一步的诊断结论写进我的笔记，并生成一张对照工件。",
            teaching_mode="guided",
            thread_id=sc.thread_id,
            confirm=True,
        )
        business = [
            call for call in sc.tool_calls
            if call.get("run") == result["runId"] and (call.get("tool") or "") not in {"skill"}
        ]
        step.ok = result["state"] == "completed" and bool(business)
        step.detail = (
            f"run={result['runId'][:14]} state={result['state']} "
            f"businessTools={[c.get('tool') for c in business]}"
        )
        sc.facts["businessTools"] = [c.get("tool") for c in business]
        sc.facts["businessToolsOk"] = [c.get("ok") for c in business]

    sc.step("tool-call", "coach", tool_turn)


def scenario_practice(http, sc: Scenario, args) -> None:
    _material_setup(http, sc, args)

    def pack(step: Step) -> None:
        body = practice_pack(http, sc.thread_id)
        items = body.get("items") or []
        step.ok = bool(items)
        step.detail = f"items={len(items)} kinds={[i.get('kind') for i in items]}"
        sc.facts["packItems"] = len(items)
        sc.facts["packKinds"] = [i.get("kind") for i in items]
        sc.facts["_items"] = items

    sc.step("pack", "direct", pack)

    def answer(step: Step) -> None:
        items = sc.facts.get("_items") or []
        if not items:
            raise RuntimeError("no pack item to answer")
        right, _miss = answer_keys(args.data_root, items[0])
        if right is None:
            raise RuntimeError(f"no committed answer key for item {items[0].get('questionId')}")
        reply = submit_item(http, sc.thread_id, items[0], key=right)
        sc.facts["answerCorrect"] = {
            "result": reply.get("result"),
            "wrongOrHint": reply.get("wrongOrHint"),
            "review": reply.get("review"),
        }
        step.ok = reply.get("result") == "correct" and reply.get("review") is None
        step.detail = f"result={reply.get('result')} review={reply.get('review')}"

    sc.step("answer-correct", "local", answer)

    def wrong(step: Step) -> None:
        items = sc.facts.get("_items") or []
        target = items[1] if len(items) > 1 else items[0]
        _right, miss_key = answer_keys(args.data_root, target)
        if miss_key is None:
            raise RuntimeError(
                f"item {target.get('questionId')} offers no verifiably wrong option"
            )
        reply = submit_item(http, sc.thread_id, target, key=miss_key)
        review = reply.get("review") or {}
        sc.facts["answerWrong"] = {
            "result": reply.get("result"),
            "wrongOrHint": reply.get("wrongOrHint"),
            "review": review,
        }
        step.ok = (
            reply.get("result") == "wrong"
            and reply.get("wrongOrHint") is True
            and bool(review)
        )
        step.detail = f"result={reply.get('result')} review={review.get('dueAt') or review.get('cardId')}"

    sc.step("answer-wrong", "local", wrong)
    sc.facts.pop("_items", None)


LONG_TURNS = (
    "先把这一节里我已经知道的和还不知道的分开列出来。",
    "那就从「为什么不是两步」开始问我。",
    "我答完了，你再往下推一步。",
    "把到目前为止的判断整理成三句话。",
    "如果第三步丢了会怎样？",
    "最后给我一个能自测的问题。",
)


def scenario_long(http, sc: Scenario, args, *, restart: Callable[[], None]) -> None:
    _material_setup(http, sc, args)
    for index, prompt in enumerate(LONG_TURNS, start=1):
        def turn(step: Step, prompt=prompt) -> None:
            result = drive_run(http, sc, text=prompt, teaching_mode="guided", thread_id=sc.thread_id)
            step.ok = result["state"] == "completed" and bool(result["text"].strip())
            step.detail = (
                f"turn={index} run={result['runId'][:14]} state={result['state']} "
                f"chars={len(result['text'])} tools={result['toolCalls']}"
            )
            sc.facts[f"turn{index}"] = {
                "state": result["state"],
                "chars": len(result["text"]),
                "toolCalls": result["toolCalls"],
            }

        sc.step(f"coach-{index}", "coach", turn)

    def before_restart(step: Step) -> None:
        status, body = http.request("GET", f"/api/study-threads/{sc.thread_id}")
        if status >= 400:
            raise RuntimeError(f"get-thread -> HTTP {status}: {body}")
        thread = body.get("thread") or {}
        before = {
            "checkpoints": len(body.get("checkpoints") or []),
            "conversationId": thread.get("conversationId"),
            "revision": thread.get("revision"),
            "noteId": thread.get("noteId"),
            "checkpointSummary": thread.get("checkpointSummary"),
        }
        sc.facts["threadBeforeRestart"] = before
        step.ok = bool(before["conversationId"])
        step.detail = (
            f"checkpoints={before['checkpoints']} revision={before['revision']} "
            f"conversation={before['conversationId']}"
        )

    sc.step("read-before-restart", "local", before_restart)

    def restart_step(step: Step) -> None:
        restart()
        step.ok = True
        step.detail = "backend restarted on the same data root"

    sc.step("restart", "local", restart_step)

    def resume(step: Step) -> None:
        status, body = http.request("GET", f"/api/study-threads/{sc.thread_id}")
        if status >= 400:
            raise RuntimeError(f"get-thread after restart -> HTTP {status}: {body}")
        thread = body.get("thread") or {}
        after = {
            "checkpoints": len(body.get("checkpoints") or []),
            "conversationId": thread.get("conversationId"),
            "revision": thread.get("revision"),
            "noteId": thread.get("noteId"),
            "checkpointSummary": thread.get("checkpointSummary"),
        }
        before = sc.facts.get("threadBeforeRestart") or {}
        sc.facts["threadAfterRestart"] = after
        step.ok = after == before
        step.detail = (
            f"checkpoints={after['checkpoints']} revision={after['revision']} "
            f"conversation={after['conversationId']} identical={after == before}"
        )

    sc.step("resume-after-restart", "local", resume)

    def resumed_turn(step: Step) -> None:
        result = drive_run(
            http, sc, text="重启之后我们继续：用一句话提醒我上一步说到哪。", teaching_mode="guided",
            thread_id=sc.thread_id,
        )
        same = result["conversationId"] == sc.conversation_id
        step.ok = result["state"] == "completed" and bool(result["text"].strip()) and same
        step.detail = (
            f"run={result['runId'][:14]} state={result['state']} chars={len(result['text'])} "
            f"sameConversation={same}"
        )
        sc.facts["resumedTurn"] = {
            "state": result["state"],
            "chars": len(result["text"]),
            "conversationId": result["conversationId"],
            "sameConversation": same,
        }

    sc.step("coach-after-restart", "coach", resumed_turn)


# ---------------------------------------------------------------------------
# the gateway's own record of this traffic
# ---------------------------------------------------------------------------


def _epoch(stamp: Any) -> float | None:
    """A gateway timestamp as epoch seconds, offset included.

    The gateway writes local time with its offset; the driver runs elsewhere. Both
    halves used to compare wall-clock text and drop the offset, which turns a
    timezone difference into "this scenario made no requests" with no error.
    """

    if not isinstance(stamp, str) or not stamp:
        return None
    try:
        return datetime.fromisoformat(stamp).timestamp()
    except ValueError:
        return None


def gateway_rows(
    api_base: str, identity_key: str, agent: str, *, page: int = 500, max_pages: int = 20
) -> tuple[list[dict[str, Any]], str, bool]:
    """Every request the gateway recorded for one identity, oldest first.

    The record is paged newest-first and the endpoint answers at most ``page`` rows
    whatever ``limit`` asks for, so one call was silently 500 rows of a much longer
    history: an identity's earlier rows (or a long scenario's own early rows) could
    read short with no error. This walks pages until one holds no row for this
    agent, and says so when it stopped for a different reason.

    ``api_base`` is the base the provider was configured with -- admission path
    included -- so reading the record cannot take a different route than the
    traffic did.
    """

    collected: list[dict[str, Any]] = []
    offset = 0
    truncated = False
    for _ in range(max_pages):
        query = urllib.parse.urlencode({"limit": page, "offset": offset})
        request = urllib.request.Request(
            f"{api_base}/magpie/usage/requests?{query}", headers={"accept": "application/json"}
        )
        request.add_header("Authorization", f"Bearer {identity_key}")
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                body = json.loads(response.read().decode())
        except Exception as exc:  # a gateway we cannot read is evidence, not silence
            return collected, f"{type(exc).__name__}: {exc}", truncated
        batch = [row for row in (body.get("rows") or []) if isinstance(row, dict)]
        mine = [row for row in batch if row.get("agent") == agent]
        collected.extend(mine)
        if len(batch) < page:
            break  # the end of the record
        if not mine and collected:
            break  # past this identity's rows: older pages hold none of them
        offset += page
    else:
        truncated = True  # stopped at max_pages, not because the record ended
    collected.sort(key=lambda row: _epoch(row.get("t")) or 0.0)
    return collected, "", truncated


def _number(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number


def _median(values: list[float]) -> float | None:
    return statistics.median(values) if values else None


def summarise(sc: Scenario, rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Path facts from the gateway's rows, with every row in exactly one place.

    Each row is attributed to the single step whose window holds it (the later
    step wins when two windows touch). Everything else is counted as
    ``unattributed`` rather than folded into a path, and the three counts must add
    up to the rows this agent produced -- so one row can never be reported as both
    a coach call and a direct call.
    """

    own = [row for row in rows if row.get("agent") == sc.agent]
    # ordered here, not by the caller: "起步" is the first row in time, and the
    # gateway's own ordering is not part of what this function was promised.
    own.sort(key=lambda row: _epoch(row.get("t")) or 0.0)
    # A stable identity key keeps its whole day. This run is the part inside its
    # own start and end; everything else is reported as ``beforeThisRun`` so the
    # table still accounts for every row without mixing two runs into one number.
    if sc.started_at and sc.ended_at:
        in_run = [
            row for row in own
            if (stamp := _epoch(row.get("t"))) is not None
            and sc.started_at - 5.0 <= stamp <= sc.ended_at + 5.0
        ]
    else:
        in_run = own
    earlier = len(own) - len(in_run)
    # Only steps that can own a request row. A probe never appears in the gateway's
    # request log, so giving it a window would let a row vanish into it -- counted
    # as "in this run" while belonging to no reported path.
    windows = [
        (step, step.started - 1.0, step.ended + 1.0)
        for step in sc.steps
        if step.kind in {"coach", "direct"} and step.started and step.ended
    ]
    by_step: dict[int, list[dict[str, Any]]] = {}
    unattributed: list[dict[str, Any]] = []
    for row in in_run:
        stamp = _epoch(row.get("t"))
        if stamp is None:
            unattributed.append(row)
            continue
        candidates = [item for item in windows if item[1] <= stamp <= item[2]]
        if not candidates:
            unattributed.append(row)
            continue
        step = max(candidates, key=lambda item: item[0].started)[0]
        by_step.setdefault(id(step), []).append(row)

    def path_rows(kind: str) -> list[dict[str, Any]]:
        picked: list[dict[str, Any]] = []
        for step in sc.steps:
            if step.kind == kind:
                picked.extend(by_step.get(id(step), []))
        return picked

    def path_facts(picks: list[dict[str, Any]]) -> dict[str, Any]:
        # The gateway splits one prompt into what it had to send (``in``) and what
        # came from cache (``cache_read``). The context size is the sum; ``in``
        # alone is not a smaller prompt, it is the uncached part of a bigger one.
        tokens: list[float] = []
        uncached = 0
        for row in picks:
            fresh = _number(row.get("in"))
            if fresh is None:
                continue
            cached = _number(row.get("cache_read")) or 0
            tokens.append(fresh + cached)
            uncached += fresh
        cache = sum(
            number for number in (_number(row.get("cache_read")) for row in picks) if number is not None
        )
        prompt = uncached
        deltas = [tokens[i] - tokens[i - 1] for i in range(1, len(tokens))]
        millis = [
            number for number in (_number(row.get("ms")) for row in picks) if number is not None
        ]
        parts: dict[str, float] = {}
        for row in picks:
            for name, value in (row.get("up_parts") or {}).items():
                amount = _number(value)
                if amount is not None:
                    parts[name] = parts.get(name, 0) + amount
        return {
            "requests": len(picks),
            "sessions": len({row.get("session") for row in picks if row.get("session")}),
            "tokenSamples": len(tokens),
            "initialContext": _round(tokens[0]) if tokens else None,
            "typicalContext": _round(_median(tokens)),
            "maxContext": _round(max(tokens)) if tokens else None,
            # signed on purpose: dropping shrinking turns hides trimming
            "turnGrowthMedian": _round(_median(deltas)),
            "turnGrowthNet": _round(tokens[-1] - tokens[0]) if len(tokens) > 1 else None,
            "turnGrowthMax": _round(max(deltas)) if deltas else None,
            "cacheHitRate": round(cache / (cache + prompt), 4) if (cache + prompt) else None,
            "latencySamples": len(millis),
            "latencyMedianMs": _round(_median(millis)),
            "latencyP90Ms": _round(_p90(millis)),
            "statuses": _counts(row.get("status") for row in picks),
            "stops": _counts(row.get("stop") for row in picks),
            "promptPartsBytes": parts,
        }

    coach = path_rows("coach")
    direct = path_rows("direct")
    return {
        "coach": path_facts(coach),
        "direct": path_facts(direct),
        "unattributed": path_facts(unattributed),
        # The closure the report's accounting table asserts, computed rather than
        # assumed: every in-run row is in exactly one reported path.
        "attributed": len(coach) + len(direct) + len(unattributed),
        "unaccounted": len(in_run) - (len(coach) + len(direct) + len(unattributed)),
        "inThisRun": len(in_run),
        "beforeThisRun": earlier,
        "rowsForThisAgent": len(own),
        "rowsReturnedByGateway": len(rows),
    }


def _round(value: float | None) -> int | None:
    return None if value is None else int(round(value))


def _p90(millis: list[float]) -> float | None:
    """The 90th percentile, and when the sample is too small, the sample says so.

    Below ten samples an interpolated quantile is not a percentile, so the maximum
    is reported instead: ``latencySamples`` sits next to it in every table.
    """

    if not millis:
        return None
    if len(millis) < 10:
        return max(millis)
    return statistics.quantiles(millis, n=10)[-1]


def _counts(values) -> dict[str, int]:
    out: dict[str, int] = {}
    for value in values:
        key = "none" if value is None else str(value)
        out[key] = out.get(key, 0) + 1
    return dict(sorted(out.items()))


def tool_facts(sc: Scenario) -> dict[str, Any]:
    """Settled calls, and the proposals that never came back, kept apart.

    A proposal the runtime never answered is not a success. Counting only settled
    calls in the denominator would make a runtime that drops calls look better.
    """

    settled = [call for call in sc.tool_calls if call.get("ok") is not None]
    unsettled = [call for call in sc.tool_calls if call.get("ok") is None]
    ok = [call for call in settled if call.get("ok") is True]
    errors = [
        {"tool": call.get("tool"), "result": call.get("result")} for call in settled
        if call.get("ok") is not True
    ]
    return {
        "calls": len(settled),
        "ok": len(ok),
        "unsettled": len(unsettled),
        "successRate": round(len(ok) / len(settled), 4) if settled else None,
        "byTool": _counts(call.get("tool") or "?" for call in settled),
        "errors": errors,
    }


def table_counts(data_root: Path) -> dict[str, int]:
    """Row counts of the tables this driver reads, for one data root."""

    db = data_root / "index" / "zhifan.sqlite3"
    if not db.exists():
        return {}
    try:
        connection = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=10)
    except sqlite3.Error:
        return {}
    try:
        tables = [
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"
            )
        ]
        return {
            table: connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            for table in ("agent_runs", "run_events", "artifacts", "questions", "answer_attempts",
                          "study_thread_checkpoints", "review_tasks")
            if table in tables
        }
    except sqlite3.Error:
        return {}
    finally:
        connection.close()


def persistence_facts(
    data_root: Path,
    sc: Scenario,
    before: dict[str, int],
) -> dict[str, Any]:
    """What this scenario itself persisted.

    Two kinds of fact, labelled as such: rows joined to this scenario's own run ids
    or thread id, and the change in whole-table counts across the scenario (the
    attempt tables carry neither). Nothing here is a running total handed over as
    if it were this scenario's own.
    """

    db = data_root / "index" / "zhifan.sqlite3"
    if not db.exists():
        return {"db": "missing"}
    facts: dict[str, Any] = {"db": db.name}
    runs = list(sc.runs)
    try:
        connection = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=10)
        connection.row_factory = sqlite3.Row
        try:
            tables = {
                row[0] for row in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                )
            }
            if runs and "agent_runs" in tables:
                marks = ",".join("?" * len(runs))
                facts["runs"] = connection.execute(
                    f"SELECT COUNT(*) FROM agent_runs WHERE id IN ({marks})", runs
                ).fetchone()[0]
                facts["runStates"] = {
                    row[0]: row[1] for row in connection.execute(
                        f"SELECT state, COUNT(*) FROM agent_runs WHERE id IN ({marks}) "
                        "GROUP BY state ORDER BY state",
                        runs,
                    )
                }
            if runs and "run_events" in tables:
                marks = ",".join("?" * len(runs))
                facts["runEvents"] = connection.execute(
                    f"SELECT COUNT(*) FROM run_events WHERE run_id IN ({marks})", runs
                ).fetchone()[0]
                facts["runEventsByType"] = {
                    row[0]: row[1] for row in connection.execute(
                        f"SELECT type, COUNT(*) FROM run_events WHERE run_id IN ({marks}) "
                        "GROUP BY type ORDER BY type",
                        runs,
                    )
                }
            if runs and "artifacts" in tables:
                marks = ",".join("?" * len(runs))
                facts["artifactRows"] = connection.execute(
                    f"SELECT COUNT(*) FROM artifacts WHERE run_id IN ({marks})", runs
                ).fetchone()[0]
            if sc.thread_id and "study_thread_checkpoints" in tables:
                facts["threadCheckpoints"] = connection.execute(
                    "SELECT COUNT(*) FROM study_thread_checkpoints WHERE thread_id = ?",
                    (sc.thread_id,),
                ).fetchone()[0]
        finally:
            connection.close()
    except sqlite3.Error as exc:
        facts["error"] = f"{type(exc).__name__}: {exc}"
    after = table_counts(data_root)
    facts["tableDelta"] = {
        table: after.get(table, 0) - before.get(table, 0)
        for table in sorted(set(before) | set(after))
        if after.get(table, 0) != before.get(table, 0)
    }
    return facts


def _comparison_cells(results: list[dict[str, Any]]) -> dict[str, Any]:
    cells: dict[str, Any] = {}
    for entry in results:
        coach = entry.get("gateway", {}).get("coach", {})
        tools = entry.get("tools", {})
        steps = entry.get("steps", [])
        coach_seconds = round(
            sum(float(step.get("seconds") or 0) for step in steps
                if str(step.get("name", "")).startswith("coach")),
            2,
        )
        cells[str(entry.get("scenario"))] = {
            "runStates": entry.get("persistence", {}).get("runStates"),
            "failedSteps": entry.get("failedSteps", []),
            "coachRequests": coach.get("requests"),
            "coachTotalSeconds": coach_seconds,
            "totalSeconds": entry.get("totalSeconds"),
            "cacheHitRate": coach.get("cacheHitRate"),
            "toolCalls": tools.get("calls"),
            "toolOk": tools.get("ok"),
            "toolSuccessRate": tools.get("successRate"),
            "toolUnsettled": tools.get("unsettled"),
            "ttftMs": None,
            "memoryMiB": None,
            "packageSizeMiB": None,
        }
    return cells


def compare_runs(
    dsh_results: list[dict[str, Any]], native_results: list[dict[str, Any]]
) -> dict[str, Any]:
    dsh = _comparison_cells(dsh_results)
    native = _comparison_cells(native_results)
    scenarios = sorted(set(dsh) | set(native))
    return {
        "runtimes": {"dsh": dsh, "native": native},
        "scenarios": scenarios,
        "notMeasured": {
            "ttftMs": "the benchmark records total request latency, not first-token time",
            "memoryMiB": "the benchmark does not sample runtime process memory",
            "packageSizeMiB": "package size is a Windows portable build artifact, not measured by this driver",
        },
    }


def _ab_markdown(args, comparison: dict[str, Any], out: Path) -> str:
    lines = [
        "# Runtime AB — 同一份 Harness Benchmark，同模型同六场景",
        "",
        f"- 模型：`{args.model}`　网关：`{args.gateway.rstrip('/')}`",
        f"- 证据目录：`{out}`",
        "- 三个指标本驱动不采集，明确写 NOT RUN，不用其它平台的数字代替："
        + "、".join(f"`{key}`" for key in comparison["notMeasured"]),
        "",
        "| 场景 | 运行时 | 状态 | 教练请求 | 教练总耗时(s) | 缓存命中 | 工具成功 | 总耗时(s) | TTFT | 内存 | 包体积 |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for scenario in comparison["scenarios"]:
        for runtime in ("dsh", "native"):
            cell = comparison["runtimes"][runtime].get(scenario)
            if cell is None:
                continue
            cache = cell["cacheHitRate"]
            success = cell["toolSuccessRate"]
            lines.append(
                f"| {scenario} | {runtime} | {_cell(cell['runStates'])} | "
                f"{_cell(cell['coachRequests'])} | {_cell(cell['coachTotalSeconds'])} | "
                f"{'—' if cache is None else f'{cache * 100:.1f}%'} | "
                f"{'—' if success is None else f'{success * 100:.1f}%'} | "
                f"{_cell(cell['totalSeconds'])} | NOT RUN | NOT RUN | NOT RUN |"
            )
    lines += [
        "",
        "- 「总耗时」是该场景从开始到结束的实测秒数（`totalSeconds`），"
        "「教练总耗时」只累加 `coach*` 步骤的请求耗时，两者口径不同。",
    ]
    lines += ["", "## 未采集项原因", ""]
    for key, reason in comparison["notMeasured"].items():
        lines.append(f"- `{key}`：{reason}")
    return "\n".join(lines) + "\n"


def _ab_child_argv(args, runtime: str, out: Path) -> list[str]:
    argv = [sys.executable, "-u", str(Path(__file__).resolve())]
    argv += ["--gateway", str(args.gateway)]
    if args.gateway_admission_key:
        argv += ["--gateway-admission-key", str(args.gateway_admission_key)]
    argv += ["--api-key-prefix", str(args.api_key_prefix), "--model", str(args.model)]
    if args.fixture is not None:
        argv += ["--fixture", str(args.fixture)]
    argv += ["--dsh-bin", str(args.dsh_bin), "--port", str(args.port)]
    for name in args.only or []:
        argv += ["--only", name]
    if args.keep:
        argv += ["--keep"]
    argv += ["--timeout", str(args.timeout), "--run-timeout", str(args.run_timeout)]
    argv += ["--runtime", runtime, "--out", str(out)]
    return argv


def run_ab(args) -> int:
    stamp = time.strftime("%Y%m%d-%H%M%S")
    out = args.out or (ROOT / ".logs" / "harness-benchmark" / f"{stamp}-ab")
    out.mkdir(parents=True, exist_ok=True)
    results: dict[str, list[dict[str, Any]]] = {}
    failures = 0
    for runtime in ("dsh", "native"):
        child_out = out / runtime
        completed = subprocess.run(
            _ab_child_argv(args, runtime, child_out), check=False
        )
        failures += completed.returncode
        scenarios_path = child_out / "scenarios.json"
        try:
            loaded = json.loads(scenarios_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            loaded = []
        results[runtime] = loaded if isinstance(loaded, list) else []
    comparison = compare_runs(results.get("dsh", []), results.get("native", []))
    (out / "comparison.json").write_text(
        json.dumps(comparison, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (out / "comparison.md").write_text(
        _ab_markdown(args, comparison, out), encoding="utf-8"
    )
    print(f"\nAB evidence {out}")
    return 1 if failures else 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--gateway", default=os.environ.get("HARNESS_GATEWAY", "http://127.0.0.1:3425"))
    parser.add_argument(
        "--gateway-admission-key",
        default=os.environ.get("HARNESS_GATEWAY_ADMISSION_KEY"),
        help="magpie's WSL key, when the gateway is on another machine: it rides in x-api-key "
        "while Authorization keeps the app identity",
    )
    parser.add_argument(
        "--api-key-prefix",
        default="magpie-zhifan-bench",
        help="identity prefix; each scenario appends its own name, so the six cards "
        "stay separable",
    )
    parser.add_argument("--model", default=os.environ.get("HARNESS_MODEL", "opencode-go/deepseek-v4.1-flash"))
    parser.add_argument("--fixture", type=Path, default=None)
    parser.add_argument("--dsh-bin", type=Path, default=Path.home() / ".cache/zf/dsh-linux/dsh")
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--only", action="append", choices=SCENARIOS, default=None)
    parser.add_argument("--keep", action="store_true", help="leave the backend running")
    parser.add_argument("--timeout", type=float, default=600.0, help="one HTTP call's budget")
    parser.add_argument(
        "--run-timeout",
        type=float,
        default=420.0,
        help="one coach run's budget; a run still going when it expires is reported as "
        "abandoned, and its remaining requests can land in the next step's window",
    )
    parser.add_argument("--runtime", choices=("dsh", "native"), default="dsh",
                        help="agent runtime adapter used by the backend under test")
    parser.add_argument("--ab", action="store_true",
                        help="run both runtimes with this same benchmark script and write comparison")
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args()
    global RUN_TIMEOUT
    RUN_TIMEOUT = args.run_timeout
    if args.ab:
        return run_ab(args)

    chosen = tuple(args.only or SCENARIOS)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    out = args.out or (ROOT / ".logs" / "harness-benchmark" / stamp)
    home = out / "home"
    data = out / "data"
    home.mkdir(parents=True, exist_ok=True)
    data.mkdir(parents=True, exist_ok=True)

    if args.fixture is None:
        fixture_path = out / "fixture.md"
        fixture_path.write_text(VF.FIXTURE, encoding="utf-8")
    else:
        fixture_path = args.fixture
    args.fixture = fixture_path
    args.data_root = data

    port = args.port or VF.free_port(3211)
    log_path = out / "backend.log"
    log = log_path.open("w")

    env = {
        **os.environ,
        "HOME": str(home),
        "ZHIFAN_IPC_DATA_DIR": str(data),
        "ZHIFAN_LLM_ENABLED": "1",
        "PYTHONUNBUFFERED": "1",
    }
    env.pop("ZHIFAN_AGENT_RUNTIME", None)
    if args.runtime == "native":
        env["ZHIFAN_AGENT_RUNTIME"] = "native"
    elif args.dsh_bin.exists():
        env["ZHIFAN_DSH_BIN"] = str(args.dsh_bin)
        env["ZHIFAN_DSH_HOME"] = str(home / ".dsh")
    else:
        print(f"WARNING: agent runtime missing at {args.dsh_bin}; every coach run will fail")

    def spawn() -> subprocess.Popen:
        return subprocess.Popen(
            [str(VF.VENV_PYTHON), "-m", "uvicorn", "app.main:app",
             "--host", "127.0.0.1", "--port", str(port), "--log-level", "info"],
            cwd=BACKEND, env=env, stdout=log, stderr=subprocess.STDOUT, start_new_session=True,
        )

    proc = spawn()
    http = VF.Http(f"http://127.0.0.1:{port}", args.timeout)

    def stop() -> None:
        if proc.poll() is not None:
            return  # already reaped: its pid may now belong to someone else
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
        except (ProcessLookupError, PermissionError):
            return
        try:
            proc.wait(timeout=20)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                return
            proc.wait(timeout=20)

    def respawn() -> None:
        """Stop the backend and start it again on the same data root and port."""

        nonlocal proc
        stop()
        time.sleep(2)
        proc = spawn()
        VF.wait_health(http, proc)

    api_base = f"{args.gateway.rstrip('/')}/v1"
    if args.gateway_admission_key:
        api_base = f"{args.gateway.rstrip('/')}/{args.gateway_admission_key}/v1"

    if args.api_key_prefix.rstrip("-") in {"magpie-zhifan", "magpie"}:
        raise SystemExit(
            "BLOCKED: --api-key-prefix would make benchmark traffic share the product's "
            "own agent identity, so the two could no longer be told apart."
        )

    results: list[dict[str, Any]] = []
    failures = 0
    started_at = time.time()
    try:
        VF.wait_health(http, proc)
        print(f"backend  http://127.0.0.1:{port}  data={data}")
        print(f"gateway  {args.gateway.rstrip('/')}  model={args.model}  runtime={args.runtime}")
        for name in chosen:
            key = f"{args.api_key_prefix}-{name}"
            sc = Scenario(name, key, args.model)
            print(f"\n## {name} — {SCENARIO_TITLES[name]}")
            before = table_counts(data)
            sc.started_at = time.time()

            def setup(step: Step) -> None:
                setup_result = configure_provider(
                    http, name=f"bench-{name}", base_url=api_base, api_key=key, model=args.model
                )
                sc.facts["provider"] = setup_result
                step.ok = True
                step.detail = setup_result["detail"]

            def probe(step: Step, key=key) -> None:
                measured = probe_models(api_base, key)
                step.ok = measured.get("status") == 200
                step.detail = (
                    f"status={measured.get('status')} models={measured.get('models')} "
                    f"{measured.get('ms')}ms {measured.get('error') or ''}"
                ).strip()
                sc.facts["probe"] = measured

            sc.step("provider", "local", setup)
            if not sc.steps[-1].ok:
                sc.ended_at = time.time()
                # without a usable provider every later step would fail for the
                # same reason; record the scenario and move on.
                results.append(_collect(args, sc, data, api_base, before))
                failures += 1
                continue
            sc.step("probe", "probe", probe)
            if name == "free":
                scenario_free(http, sc, args)
            elif name == "material":
                scenario_material(http, sc, args)
            elif name == "skill":
                scenario_skill(http, sc, args)
            elif name == "artifact":
                scenario_artifact(http, sc, args)
            elif name == "practice":
                scenario_practice(http, sc, args)
            elif name == "long":
                scenario_long(http, sc, args, restart=respawn)
            sc.ended_at = time.time()
            entry = _collect(args, sc, data, api_base, before)
            results.append(entry)
            if entry["failedSteps"] or entry["gatewayNote"]:
                failures += 1
    finally:
        # Evidence is written before the backend is stopped: an abort halfway
        # through must not discard the scenarios that already ran.
        _write_evidence(out, results, args, port, chosen, data, api_base, started_at)
        if args.keep:
            print(f"\nbackend left running: pid={proc.pid} port={port} log={log_path}")
        else:
            stop()
        log.flush()

    print(f"\nevidence {out}")
    return min(failures, 120)


def _collect(args, sc: Scenario, data: Path, api_base: str, before: dict[str, int]) -> dict[str, Any]:
    """Everything this scenario's own records say, read once, joined by name."""

    rows, note, truncated = gateway_rows(api_base, sc.key, sc.agent)
    entry = sc.as_dict()
    entry["gateway"] = summarise(sc, rows)
    entry["gatewayNote"] = note
    entry["gatewayTruncated"] = truncated
    entry["tools"] = tool_facts(sc)
    entry["persistence"] = persistence_facts(data, sc, before)
    if note:
        print(f"  NOTE  gateway read failed: {note}")
    if truncated:
        print("  NOTE  gateway read stopped at the page cap; older rows exist beyond it")
    if entry["gateway"]["unaccounted"]:
        # A row that belongs to no path is a measurement hole, not a rounding error.
        print(f"  FAIL  {entry['gateway']['unaccounted']} row(s) accounted for by no path")
        entry["failedSteps"] = [*entry["failedSteps"], "gateway-accounting"]
    unattributed = entry["gateway"]["unattributed"]["requests"]
    if unattributed:
        print(f"  NOTE  {unattributed} row(s) fell outside every step window")
    return entry


def _write_evidence(
    out: Path,
    results: list[dict[str, Any]],
    args,
    port: int,
    chosen: tuple[str, ...],
    data: Path,
    api_base: str,
    started_at: float,
) -> None:
    (out / "scenarios.json").write_text(
        json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (out / "context-windows.json").write_text(
        json.dumps(
            {
                "note": "Read the Context page (用量 → 上下文) for each agent below; the gateway "
                "exposes no API for its score. Product traffic is 'zhifan'; each benchmark "
                "scenario is its own agent so the six are separable.",
                "agents": [f"{args.api_key_prefix}-{name}".removeprefix("magpie-") for name in chosen],
                "window": "今天 / 7 天 as the run's stamp requires",
                "stamp": time.strftime("%Y%m%d-%H%M%S", time.localtime(started_at)),
                "apiBase": api_base,
                "dataRoot": str(data),
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    (out / "summary.md").write_text(_markdown(results, args, port), encoding="utf-8")


def _cell(value: Any) -> str:
    """One table cell: a missing value says so, and a dict is written out, not repr'd."""

    if value is None:
        return "—"
    if isinstance(value, dict):
        return " ".join(f"{key}×{count}" for key, count in value.items())
    return str(value)


def _markdown(results: list[dict[str, Any]], args, port: int) -> str:
    lines = [
        "# Harness Benchmark V1 — 本次运行",
        "",
        f"- 时间：{time.strftime('%Y-%m-%d %H:%M:%S')}",
        f"- 运行时：`{getattr(args, 'runtime', 'dsh')}`",
        f"- 模型：`{args.model}`　网关：`{args.gateway.rstrip('/')}`（每个场景一个身份键）",
        f"- 后端：`http://127.0.0.1:{port}`，独立数据根",
        "",
        "## 场景 × 指标（数字全部来自网关自己的记录与本产品自己的持久化）",
        "",
        "每行只统计落在该场景自己步骤时间窗内的请求；一条请求只会算进一条路径。",
        "",
        "| 场景 | 路径 | 请求 | 会话 | 起步 | 典型 | 最大 | 每轮增长（中位） | 净增长 | 最大单跳 | 缓存命中 | 中位耗时 | p90 | 状态 |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for entry in results:
        for path in ("coach", "direct"):
            facts = entry["gateway"][path]
            if not facts["requests"]:
                continue
            lines.append(
                "| {sc} | {path} | {req} | {sess} | {init} | {typ} | {mx} | {grow} | {net} | {jump} | {cache} | {ms} | {p90} | {status} |".format(
                    sc=entry["scenario"],
                    path=path,
                    req=facts["requests"],
                    sess=facts["sessions"],
                    init=_cell(facts["initialContext"]),
                    typ=_cell(facts["typicalContext"]),
                    mx=_cell(facts["maxContext"]),
                    grow=_cell(facts["turnGrowthMedian"]),
                    net=_cell(facts["turnGrowthNet"]),
                    jump=_cell(facts["turnGrowthMax"]),
                    cache="—" if facts["cacheHitRate"] is None else f"{facts['cacheHitRate'] * 100:.1f}%",
                    ms=f"{(facts['latencyMedianMs'] or 0)}ms",
                    p90=f"{(facts['latencyP90Ms'] or 0)}ms ({facts['latencySamples']} 样本)",
                    status=_cell(facts["statuses"]),
                )
            )
    lines += ["", "## 每条请求都归了类", "",
              "「更早」= 同一身份键在本次运行开始之前就有的请求（稳定的键会累积当天流量）；"
              "「未归属」= 在本次运行内，但不在任何步骤时间窗内。",
              "",
              "| 场景 | 该身份请求 | 本次运行 | 更早 | 教练 | 直连 | 未归属 |",
              "| --- | --- | --- | --- | --- | --- | --- |"]
    for entry in results:
        gateway = entry["gateway"]
        lines.append(
            f"| {entry['scenario']} | {gateway['rowsForThisAgent']} | {gateway['inThisRun']} | "
            f"{gateway['beforeThisRun']} | {gateway['coach']['requests']} | "
            f"{gateway['direct']['requests']} | {gateway['unattributed']['requests']} |"
        )

    lines += ["", "## 工具调用与完成率", "",
              "| 场景 | 步骤 | 已回话调用 | 成功 | 成功率 | 未回话 | 按工具 | 未完成步骤 |",
              "| --- | --- | --- | --- | --- | --- | --- | --- |"]
    for entry in results:
        tools = entry["tools"]
        lines.append(
            "| {sc} | {steps} | {calls} | {ok} | {rate} | {unsettled} | {by} | {failed} |".format(
                sc=entry["scenario"],
                steps=len(entry["steps"]),
                calls=tools["calls"],
                ok=tools["ok"],
                rate="—" if tools["successRate"] is None else f"{tools['successRate'] * 100:.0f}%",
                unsettled=tools["unsettled"],
                by=_cell(tools["byTool"]) or "—",
                failed=", ".join(entry["failedSteps"]) or "—",
            )
        )
        for error in tools["errors"]:
            lines.append(f"|  |  |  |  |  |  | `{error['tool']}`: {error['result']} |  |")

    lines += ["", "## 连接探针（单独计量，不进上面的请求数）", "",
              "| 场景 | 状态 | 可见模型 | 耗时 |", "| --- | --- | --- | --- |"]
    for entry in results:
        measured = entry["facts"].get("probe") or {}
        lines.append(
            f"| {entry['scenario']} | {_cell(measured.get('status'))} | "
            f"{_cell(measured.get('models'))} | {_cell(measured.get('ms'))}ms |"
        )

    lines += ["", "## 持久化证据", "",
              "「本次场景新增」是场景开始与结束时的全表计数差；其余按本场景自己的 run id 或 thread id 精确统计。", "",
              "| 场景 | 本场景 run | run 状态 | run 事件 | 工件行 | 线程检查点 | 本次场景新增 |",
              "| --- | --- | --- | --- | --- | --- | --- |"]
    for entry in results:
        facts = entry["persistence"]
        lines.append(
            "| {sc} | {runs} | {states} | {events} | {artifacts} | {checkpoints} | {delta} |".format(
                sc=entry["scenario"],
                runs=_cell(facts.get("runs")),
                states=_cell(facts.get("runStates")),
                events=_cell(facts.get("runEvents")),
                artifacts=_cell(facts.get("artifactRows")),
                checkpoints=_cell(facts.get("threadCheckpoints")),
                delta=_cell(facts.get("tableDelta")),
            )
        )
        if facts.get("error"):
            lines.append(f"|  |  |  |  |  |  | {facts['error']} |")

    abandoned = [
        (entry["scenario"], entry["facts"]["abandonedRuns"])
        for entry in results
        if entry["facts"].get("abandonedRuns")
    ]
    truncated = [entry["scenario"] for entry in results if entry.get("gatewayTruncated")]
    notes = [entry for entry in results if entry.get("gatewayNote")]
    lines += [
        "",
        "## 说明",
        "",
        "- `coach` = DSH 教练 run 时间窗内的请求；`direct` = 直连生成调用（讲解工件/题包）时间窗内的请求。",
        "- 每轮增长（中位）与净增长都包含缩短的那几轮：只取正增长会把历史裁剪藏起来。",
        "- 连接探针走 `GET /v1/models`，网关不为它记请求行，所以不在上表的请求数里；探针次数与延迟见下方。",
        "- Context Score 与四项子分由网关按 agent 计算，仅在其 Context 页可见；本次要读的六个 agent 名字写在 `context-windows.json`。",
    ]
    if truncated:
        lines += ["", "**网关记录在页数上限处停止**（更早的行没有取到，"
                  "「该身份请求」在这几个场景里是下限）：", "",
                  "- " + "、".join(f"`{name}`" for name in truncated)]
    if abandoned:
        lines += ["", "**未被等待到结束的 run**（其后续请求可能落进下一步的时间窗）：", ""]
        for name, runs in abandoned:
            lines.append(f"- `{name}`: {', '.join(runs)}")
    if notes:
        lines += ["", "**网关读取失败**（本次这些场景没有网关侧数字，不是 0）：", ""]
        for entry in notes:
            lines.append(f"- `{entry['scenario']}`: {entry['gatewayNote']}")
    lines.append("")
    return "\n".join(lines)


if __name__ == "__main__":
    sys.exit(main())
