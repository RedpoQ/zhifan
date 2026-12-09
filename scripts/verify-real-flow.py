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

Usage:
  bash scripts/backend-python.sh scripts/verify-real-flow.py [options]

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


def _explainer_data(html: str) -> dict:
    match = _DATA_NODE_RE.search(html or "")
    if match is None:
        return {}
    try:
        data = json.loads(match.group(1))
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}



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
) -> int:
    stamp = time.strftime("%Y%m%d-%H%M%S")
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
    def step_coach() -> tuple[bool, str, dict]:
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
        status, body = http.request(
            "POST",
            "/api/agent/runs",
            {
                "input": "我卡在这里：为什么第三次握手不能省掉？请用问题引导我自己想出来。",
                "teachingMode": "guided",
                "context": context,
                "idempotencyKey": f"real-flow-run-{stamp}",
            },
        )
        fail_if(status, body, "create-run")
        run_id = body.get("runId")
        deadline = time.time() + timeout
        detail = body
        contention = 0
        retries = 0
        while time.time() < deadline:
            status, detail = http.request("GET", f"/api/agent/runs/{run_id}")
            if status >= 500:
                # A 500 here means the reader lost a race with the run's writer.
                # Retry a few times so one collision does not hide the flow, but
                # count it: the count is evidence, not noise.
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
        state["runContention"] = contention
        text = ""
        events_status, events = http.request("GET", f"/api/agent/runs/{run_id}/events?limit=200")
        if events_status < 400 and isinstance(events, dict):
            for event in events.get("events") or []:
                payload = event.get("payload") or {}
                for key in ("text", "delta", "content"):
                    value = payload.get(key)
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
            "run": detail, "text": text[:4000], "events": (events if isinstance(events, dict) else {})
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
        document = artifact.get("document") or {}
        html = document.get("html") or ""
        demo_shape = document.get("demoShape") or body.get("demoShape") or ""
        # 同一份数据，不靠猜：iframe 自己读的 JSON 节点里有几条报文，
        # 模板就必须画出几根箭头。fixture 是「三次握手」——有过程的内容。
        data_node = _explainer_data(html)
        messages = ((data_node.get("demo") or {}).get("messages")) or []
        rendered = html.count('id="msg-')
        ok = (
            body.get("status") == "generated"
            and body.get("provenance") == "model"
            and bool(artifact.get("artifactId") or artifact.get("id"))
            and demo_shape == "mechanism"
            and len(messages) >= 2
            and rendered == len(messages)
        )
        artifact_id = artifact.get("artifactId") or artifact.get("id")
        body["_artifactId"] = artifact_id
        state["artifactKind"] = artifact.get("kind")
        return ok, (
            f"status={body.get('status')} provenance={body.get('provenance')} "
            f"kind={artifact.get('kind')} id={artifact_id} "
            f"demoShape={demo_shape or '-'} messages={len(messages)} "
            f"renderedArrows={rendered} "
            f"fallback={body.get('demoFallbackReason') or '-'}"
        ), {"body": body}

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

    try:
        wait_health(http, proc)
        state["process"] = proc.pid
        attempt("launch", lambda: (True, f"pid={proc.pid} port={port} log={log_path.name}", {}))
        attempt("capability", lambda: _capability(http))
        attempt("provider", lambda: _configure_provider(http, base_url, api_key, model))
        attempt("import", step_import)
        attempt("units", step_units)
        attempt("thread", step_thread)
        attempt("coach", step_coach)
        attempt("explainer", step_explainer)
        attempt("pack", step_pack)
        attempt("answer", step_answer)
        attempt("review", step_review)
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
    args = parser.parse_args()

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
    )


if __name__ == "__main__":
    sys.exit(main())
