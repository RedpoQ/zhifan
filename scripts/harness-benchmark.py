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

Usage (from the task worktree):

  bash scripts/backend-python.sh "$PWD/scripts/harness-benchmark.py" \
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
import uuid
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

    # -- record one step -------------------------------------------------
    def step(self, name: str, kind: str, fn: Callable[[Step], None]) -> bool:
        step = Step(name, kind)
        self.steps.append(step)
        step.started = time.time()
        try:
            fn(step)
        except Exception as exc:  # a failed step is evidence, not a crash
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
        }


# ---------------------------------------------------------------------------
# product API helpers (all over the public HTTP surface)
# ---------------------------------------------------------------------------


def configure_provider(http, *, name: str, base_url: str, api_key: str, model: str) -> str:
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
    provider_id = body.get("id") or body.get("providerId") or (body.get("provider") or {}).get("id")
    if not provider_id:
        status, listing = http.request("GET", "/api/agent/providers")
        for row in (listing.get("providers") or []) if isinstance(listing, dict) else []:
            if row.get("name") == name:
                provider_id = row.get("id")
                break
    if not provider_id:
        raise RuntimeError("create-provider: no provider id in the answer")
    status, active = http.request("PUT", "/api/agent/active-provider", {"providerId": provider_id})
    if status >= 400:
        raise RuntimeError(f"activate-provider -> HTTP {status}: {active}")
    return provider_id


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
    timeout: float = 420.0,
    confirm: bool = False,
) -> dict[str, Any]:
    """One coach run, polled to an end, with its events collected.

    ``confirm`` answers a confirmation the run asks for, the way a learner would.
    Without it a run that proposes a change waits for its confirmation window and
    then ends ``interrupted`` -- real behaviour, but not what a scenario measuring
    a business tool call is asking about.
    """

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
    deadline = time.time() + timeout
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
    data root instead of asking the product to reveal one. Nothing is written; a
    missing row is reported as a missing row, never guessed.
    """

    question_id = str(item.get("questionId") or "")
    db_path = data_root / "index" / "zhifan.sqlite3"
    if not question_id or not db_path.exists():
        return None, None
    connection = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=20)
    try:
        row = connection.execute(
            "SELECT options_json, correct_answers_json FROM questions WHERE id = ?;",
            (question_id,),
        ).fetchone()
    finally:
        connection.close()
    if row is None:
        return None, None
    options = json.loads(row[0] or "[]")
    correct = json.loads(row[1] or "[]") or []
    keys = [o.get("key") if isinstance(o, dict) else str(o) for o in options]
    right = str(correct[0]) if correct else (keys[0] if keys else None)
    miss = next((key for key in keys if key != right), None)
    return right, miss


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
            names: list[str] = []
            for call in sc.tool_calls:
                if call.get("run") != result["runId"] or call.get("tool") != "skill":
                    continue
                raw = call.get("arguments") or ""
                try:
                    names.append(json.loads(raw).get("name") or "")
                except (ValueError, AttributeError):
                    names.append("")
            loaded.extend([n for n in names if n])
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
        measured = html.count('id="msg-')
        step.ok = body.get("status") == "generated" and body.get("provenance") == "model"
        step.detail = (
            f"status={body.get('status')} provenance={body.get('provenance')} "
            f"id={artifact.get('artifactId') or artifact.get('id')} demoShape={document.get('demoShape') or '-'} "
            f"messages={measured} fallback={body.get('demoFallbackReason') or '-'}"
        )
        sc.facts["artifact"] = {
            "status": body.get("status"),
            "provenance": body.get("provenance"),
            "id": artifact.get("artifactId") or artifact.get("id"),
            "kind": artifact.get("kind"),
            "messages": measured,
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


def gateway_rows(gateway: str, admission_key: str | None, identity_key: str, limit: int = 600):
    """Every request the gateway recorded for one identity key, newest first."""

    query = urllib.parse.urlencode({"limit": limit})
    url = f"{gateway.rstrip('/')}/v1/magpie/usage/requests?{query}"
    request = urllib.request.Request(url, headers={"accept": "application/json"})
    request.add_header("Authorization", f"Bearer {identity_key}")
    if admission_key:
        request.add_header("x-api-key", admission_key)
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            body = json.loads(response.read().decode())
    except Exception as exc:  # the gateway not reachable is evidence too
        return [], f"{type(exc).__name__}: {exc}"
    return body.get("rows") or [], ""


def summarise(sc: Scenario, rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Per-path facts from the gateway's rows, plus this run's own steps."""

    def as_int(value: Any) -> int:
        try:
            return int(value or 0)
        except (TypeError, ValueError):
            return 0

    def split(kind: str) -> list[dict[str, Any]]:
        picks: list[dict[str, Any]] = []
        for row in rows:
            if row.get("agent") != sc.agent:
                continue
            stamp = (row.get("t") or "")[:19]
            for step in sc.steps:
                if step.kind != kind:
                    continue
                if step.started == 0.0:
                    continue
                if _iso(step.started - 2) <= stamp <= _iso(step.ended + 3):
                    picks.append(row)
                    break
        return picks

    def path_facts(picks: list[dict[str, Any]]) -> dict[str, Any]:
        tokens = [as_int(r.get("in")) for r in picks]
        cache = sum(as_int(r.get("cache_read")) for r in picks)
        prompt = sum(tokens)
        millis = [as_int(r.get("ms")) for r in picks if as_int(r.get("ms"))]
        sessions = {r.get("session") for r in picks if r.get("session")}
        growth = [
            tokens[i] - tokens[i - 1] for i in range(1, len(tokens)) if tokens[i] > tokens[i - 1]
        ]
        parts: dict[str, int] = {}
        for row in picks:
            for name, value in (row.get("up_parts") or {}).items():
                parts[name] = parts.get(name, 0) + as_int(value)
        return {
            "requests": len(picks),
            "sessions": len(sessions),
            "initialContext": tokens[0] if tokens else None,
            "typicalContext": int(statistics.median(tokens)) if tokens else None,
            "maxContext": max(tokens) if tokens else None,
            "turnGrowthMedian": int(statistics.median(growth)) if growth else None,
            "cacheHitRate": round(cache / (cache + prompt), 4) if (cache + prompt) else None,
            "latencyMedianMs": int(statistics.median(millis)) if millis else None,
            "latencyP90Ms": int(statistics.quantiles(millis, n=10)[-1]) if len(millis) >= 10 else (
                max(millis) if millis else None
            ),
            "statuses": _counts(as_int(r.get("status")) for r in picks),
            "stops": _counts(r.get("stop") for r in picks),
            "promptPartsBytes": parts,
        }

    started = [step.started for step in sc.steps if step.started]
    ended = [step.ended for step in sc.steps if step.ended]
    low, high = (_iso(min(started) - 5), _iso(max(ended) + 5)) if started else ("", "")
    own = [
        row for row in rows
        if row.get("agent") == sc.agent and low <= (row.get("t") or "")[:19] <= high
    ]
    coach = split("coach")
    direct = split("direct")
    return {
        "coach": path_facts(coach),
        "direct": path_facts(direct),
        "allRequests": path_facts(own),
        "rowsForThisAgent": len(own),
        "rowsReturnedByGateway": len(rows),
    }


def _counts(values) -> dict[str, int]:
    out: dict[str, int] = {}
    for value in values:
        key = str(value)
        out[key] = out.get(key, 0) + 1
    return dict(sorted(out.items()))


def tool_facts(sc: Scenario) -> dict[str, Any]:
    proposed = [c for c in sc.tool_calls if c.get("ok") is not None]
    ok = [c for c in proposed if c.get("ok") is True]
    errors = [
        {"tool": c.get("tool"), "result": c.get("result")}
        for c in proposed
        if c.get("ok") is not True
    ]
    by_tool = _counts(c.get("tool") or "?" for c in proposed)
    return {
        "calls": len(proposed),
        "ok": len(ok),
        "successRate": round(len(ok) / len(proposed), 4) if proposed else None,
        "byTool": by_tool,
        "errors": errors[:10],
    }


# ---------------------------------------------------------------------------
# persistence facts straight from the isolated data root
# ---------------------------------------------------------------------------


def persistence_facts(data_root: Path, thread_id: str | None) -> dict[str, Any]:
    db = data_root / "index" / "zhifan.sqlite3"
    if not db.exists():
        return {"db": "missing"}
    facts: dict[str, Any] = {"db": str(db.name)}
    try:
        connection = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=10)
        connection.row_factory = sqlite3.Row
        tables = [
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"
            )
        ]
        facts["tables"] = len(tables)
        for table in (
            "agent_runs", "agent_events", "answer_attempts", "artifacts",
            "practice_pack_items", "study_thread_checkpoints",
        ):
            if table not in tables:
                continue
            facts[table] = connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
        if thread_id and "study_thread_checkpoints" in tables:
            facts["threadCheckpoints"] = connection.execute(
                "SELECT COUNT(*) FROM study_thread_checkpoints WHERE thread_id = ?", (thread_id,)
            ).fetchone()[0]
        if "agent_runs" in tables:
            facts["agentRunsByState"] = {
                row[0]: row[1]
                for row in connection.execute(
                    "SELECT state, COUNT(*) FROM agent_runs GROUP BY state ORDER BY state"
                )
            }
        if "agent_events" in tables:
            facts["agentEventsByType"] = {
                row[0]: row[1]
                for row in connection.execute(
                    "SELECT type, COUNT(*) FROM agent_events GROUP BY type ORDER BY type"
                )
            }
        connection.close()
    except sqlite3.Error as exc:
        facts["error"] = f"{type(exc).__name__}: {exc}"
    return facts


# ---------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--gateway", default=os.environ.get("HARNESS_GATEWAY", "http://127.0.0.1:3425"))
    parser.add_argument(
        "--gateway-admission-key",
        default=os.environ.get("HARNESS_GATEWAY_ADMISSION_KEY"),
        help="magpie's WSL key, when the gateway is on another machine: it rides in x-api-key "
        "while Authorization keeps the app identity",
    )
    parser.add_argument("--api-key-prefix", default="magpie-zhifan-bench")
    parser.add_argument("--model", default=os.environ.get("HARNESS_MODEL", "opencode-go/deepseek-v4.1-flash"))
    parser.add_argument("--fixture", type=Path, default=None)
    parser.add_argument("--dsh-bin", type=Path, default=Path.home() / ".cache/zf/dsh-linux/dsh")
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--only", action="append", choices=SCENARIOS, default=None)
    parser.add_argument("--keep", action="store_true", help="leave the backend running")
    parser.add_argument("--timeout", type=float, default=600.0)
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args()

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
    if args.dsh_bin.exists():
        env["ZHIFAN_DSH_BIN"] = str(args.dsh_bin)
        env["ZHIFAN_DSH_HOME"] = str(home / ".dsh")

    def spawn() -> subprocess.Popen:
        return subprocess.Popen(
            [str(VF.VENV_PYTHON), "-m", "uvicorn", "app.main:app",
             "--host", "127.0.0.1", "--port", str(port), "--log-level", "info"],
            cwd=BACKEND, env=env, stdout=log, stderr=subprocess.STDOUT, start_new_session=True,
        )

    proc = spawn()
    http = VF.Http(f"http://127.0.0.1:{port}", args.timeout)

    def stop() -> None:
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
        except ProcessLookupError:
            return
        try:
            proc.wait(timeout=20)
        except subprocess.TimeoutExpired:
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)

    def respawn() -> None:
        """Stop the backend and start it again on the same data root and port."""

        nonlocal proc
        stop()
        time.sleep(2)
        proc = spawn()
        VF.wait_health(http, proc)

    base_url = f"{args.gateway.rstrip('/')}/v1"
    if args.gateway_admission_key:
        base_url = f"{args.gateway.rstrip('/')}/{args.gateway_admission_key}/v1"

    results: list[dict[str, Any]] = []
    failures = 0
    try:
        VF.wait_health(http, proc)
        print(f"backend  http://127.0.0.1:{port}  data={data}")
        print(f"gateway  {args.gateway}  model={args.model}")
        for name in chosen:
            key = f"{args.api_key_prefix}-{name}"
            sc = Scenario(name, key, args.model)
            print(f"\n## {name} — {SCENARIO_TITLES[name]}")
            configure_provider(
                http, name=f"bench-{name}", base_url=base_url, api_key=key, model=args.model
            )

            def probe(step: Step, key=key) -> None:
                measured = probe_models(base_url, key)
                step.ok = measured.get("status") == 200
                step.detail = (
                    f"status={measured.get('status')} models={measured.get('models')} "
                    f"{measured.get('ms')}ms {measured.get('error') or ''}"
                ).strip()
                sc.facts["probe"] = measured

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
            rows, note = gateway_rows(args.gateway, args.gateway_admission_key, key)
            entry = sc.as_dict()
            entry["gateway"] = summarise(sc, rows)
            entry["gatewayNote"] = note
            entry["tools"] = tool_facts(sc)
            entry["persistence"] = persistence_facts(data, sc.thread_id)
            results.append(entry)
            if sc.failed():
                failures += 1
    finally:
        if args.keep:
            print(f"\nbackend left running: pid={proc.pid} port={port} log={log_path}")
        else:
            stop()
        log.flush()

    (out / "scenarios.json").write_text(
        json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (out / "context-windows.json").write_text(
        json.dumps(
            {
                "note": "Read the Context page (用量 → 上下文) for each agent below; the gateway "
                "exposes no API for its score. Product traffic is 'zhifan'; each benchmark "
                "scenario is its own agent so the six are separable.",
                "agents": [entry["agent"] for entry in results],
                "window": "今天 / 7 天 as the run's stamp requires",
                "stamp": stamp,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    (out / "summary.md").write_text(_markdown(results, args, port), encoding="utf-8")
    print(f"\nevidence {out}")
    return min(failures, 120)


def _markdown(results: list[dict[str, Any]], args, port: int) -> str:
    lines = [
        "# Harness Benchmark V1 — 本次运行",
        "",
        f"- 时间：{time.strftime('%Y-%m-%d %H:%M:%S')}",
        f"- 模型：`{args.model}`　网关：`{args.gateway}`（每个场景一个身份键）",
        f"- 后端：`http://127.0.0.1:{port}`，独立数据根",
        "",
        "## 场景 × 指标（数字全部来自网关自己的记录与本产品自己的持久化）",
        "",
        "| 场景 | 路径 | 请求 | 会话 | 初始 | 典型 | 最大 | 每轮增长 | 缓存命中 | 中位耗时 | 状态 |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for entry in results:
        for path in ("coach", "direct"):
            facts = entry["gateway"][path]
            if not facts["requests"]:
                continue
            lines.append(
                "| {sc} | {path} | {req} | {sess} | {init} | {typ} | {mx} | {grow} | {cache} | {ms}ms | {status} |".format(
                    sc=entry["scenario"],
                    path=path,
                    req=facts["requests"],
                    sess=facts["sessions"],
                    init=facts["initialContext"],
                    typ=facts["typicalContext"],
                    mx=facts["maxContext"],
                    grow=facts["turnGrowthMedian"],
                    cache="—" if facts["cacheHitRate"] is None else f"{facts['cacheHitRate'] * 100:.1f}%",
                    ms=facts["latencyMedianMs"],
                    status=facts["statuses"],
                )
            )
    lines += ["", "## 工具调用与完成率", "",
              "| 场景 | 步骤 | 工具调用 | 成功 | 成功率 | 按工具 | 未完成步骤 |",
              "| --- | --- | --- | --- | --- | --- | --- |"]
    for entry in results:
        tools = entry["tools"]
        lines.append(
            "| {sc} | {steps} | {calls} | {ok} | {rate} | {by} | {failed} |".format(
                sc=entry["scenario"],
                steps=len(entry["steps"]),
                calls=tools["calls"],
                ok=tools["ok"],
                rate="—" if tools["successRate"] is None else f"{tools['successRate'] * 100:.0f}%",
                by=tools["byTool"],
                failed=", ".join(entry["failedSteps"]) or "—",
            )
        )
    lines += ["", "## 连接探针（单独计量，不进上面的请求数）", "",
              "| 场景 | 状态 | 可见模型 | 耗时 |", "| --- | --- | --- | --- |"]
    for entry in results:
        measured = entry["facts"].get("probe") or {}
        lines.append(
            f"| {entry['scenario']} | {measured.get('status')} | {measured.get('models')} | {measured.get('ms')}ms |"
        )

    lines += ["", "## 持久化证据", ""]
    for entry in results:
        lines.append(f"- `{entry['scenario']}`: {entry['persistence']}")
    lines += [
        "",
        "## 说明",
        "",
        "- `coach` = DSH 教练 run 时间窗内的请求；`direct` = 直连生成调用（讲解工件/题包）时间窗内的请求。",
        "- 连接探针走 `GET /v1/models`，网关不为它记请求行，所以不在本表的请求数里；探针次数与延迟见下方。",
        "- Context Score 与四项子分由网关按 agent 计算，仅在其 Context 页可见；本次要读的六个 agent 名字写在 `context-windows.json`。",
        "",
    ]
    return "\n".join(lines)


if __name__ == "__main__":
    sys.exit(main())
