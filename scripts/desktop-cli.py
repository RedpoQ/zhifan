#!/usr/bin/env python3
"""Drive the desktop backend from a terminal: the same IPC the app uses, no window.

Why this exists
---------------
The UIA script (`verify-desktop-cua.py`) answers "would a person see this?" and
needs a real window: it borrows the foreground for the native file dialog and
takes six to ten minutes per run. That is the wrong tool for debugging a flow,
and it is unusable while somebody else is working on the machine.

The desktop shell is only transport. The app is the FastAPI process the shell
spawns (`python -u -m app.ipc_worker`) and the NDJSON protocol it speaks:

    -> {"op":"call","id":"1","method":"POST","path":"/api/...","json":{...}}
    <- {"op":"result","id":"1","status":200,"contentType":"...","body":"..."}

This script speaks exactly that: same handlers, same database, same model calls
as the packaged app, with no WebView and no focus stealing. Use it to reproduce
and iterate; keep the window script for the facts only a window can prove
(launch, labels, "no foreground steal").

Examples
--------
    # look at anything
    python3 scripts/desktop-cli.py call GET '/api/review/today'
    python3 scripts/desktop-cli.py call POST /api/artifacts/explainers --json '{"learningUnitId":"..."}'

    # the whole user flow, real model, ~1 minute
    python3 scripts/desktop-cli.py flow notes/three-way-handshake.md
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_TIMEOUT = 300.0


class CliError(RuntimeError):
    pass


class Desktop:
    """One IPC worker, one request at a time, failures that say why."""

    def __init__(self, root: Path, data_dir: Path | None = None) -> None:
        self.root = root
        self.backend = root / "backend"
        self.data_dir = data_dir
        self.proc: subprocess.Popen | None = None
        self._log = tempfile.NamedTemporaryFile(
            prefix="desktop-cli-", suffix=".log", delete=False
        )

    # -- lifecycle ---------------------------------------------------------

    def python(self) -> Path:
        for candidate in (
            self.backend / ".venv" / "bin" / "python",
            self.backend / ".venv" / "Scripts" / "python.exe",
            self.backend / ".portable-python" / "python.exe",
        ):
            if candidate.exists():
                return candidate
        return Path(sys.executable)

    def __enter__(self) -> "Desktop":
        env = dict(os.environ)
        env["ZHIFAN_DESKTOP_MODE"] = "1"
        if self.data_dir is not None:
            env["ZHIFAN_IPC_DATA_DIR"] = str(self.data_dir.resolve())
        self.proc = subprocess.Popen(
            [str(self.python()), "-u", "-m", "app.ipc_worker"],
            cwd=str(self.backend),
            env=env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=self._log,
        )
        frame = self._read_frame(timeout=180)
        if frame.get("op") != "ready":
            raise CliError(f"worker did not become ready: {frame}")
        return self

    def __exit__(self, *exc_info) -> None:
        if self.proc is not None:
            try:
                assert self.proc.stdin is not None
                self.proc.stdin.write(b'{"op":"shutdown"}\n')
                self.proc.stdin.flush()
                self.proc.wait(timeout=10)
            except Exception:
                self.proc.kill()
        self._log.close()

    def worker_log(self) -> str:
        try:
            return Path(self._log.name).read_text(encoding="utf-8", errors="replace")
        except OSError:
            return ""

    # -- protocol ----------------------------------------------------------

    def _read_frame(self, *, timeout: float) -> dict:
        assert self.proc is not None and self.proc.stdout is not None
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            line = self.proc.stdout.readline()
            if not line:
                tail = self.worker_log().splitlines()[-15:]
                raise CliError("worker exited before answering:\n" + "\n".join(tail))
            text = line.decode("utf-8", errors="replace").strip()
            if not text:
                continue
            try:
                return json.loads(text)
            except ValueError:
                continue
        raise CliError(f"no frame within {timeout:.0f}s")

    def call(
        self,
        method: str,
        path: str,
        *,
        json_body: dict | None = None,
        form: dict | None = None,
        timeout: float = DEFAULT_TIMEOUT,
    ) -> tuple[int, object]:
        assert self.proc is not None and self.proc.stdin is not None
        frame: dict = {
            "op": "call",
            "id": uuid.uuid4().hex[:12],
            "method": method.upper(),
            "path": path,
            "timeoutMs": int(timeout * 1000),
        }
        if json_body is not None:
            frame["json"] = json_body
        if form is not None:
            frame["form"] = form
        self.proc.stdin.write((json.dumps(frame, ensure_ascii=False) + "\n").encode())
        self.proc.stdin.flush()
        reply = self._read_frame(timeout=timeout + 30)
        if reply.get("op") == "error":
            raise CliError(f"{method} {path} -> IPC error {reply.get('error')}")
        body = reply.get("body") or ""
        try:
            payload = json.loads(body) if body else None
        except ValueError:
            payload = body
        return int(reply.get("status") or 0), payload

    # -- steps of the user flow -------------------------------------------

    def upload(self, path: Path) -> str:
        status, body = self.call(
            "POST",
            "/api/documents/upload",
            form={
                "file": {
                    "name": path.name,
                    "base64": base64.b64encode(path.read_bytes()).decode("ascii"),
                    "contentType": "text/markdown",
                }
            },
        )
        if status >= 300 or not isinstance(body, dict):
            raise CliError(f"upload failed ({status}): {body}")
        document_id = body.get("documentId") or body.get("document_id")
        if not document_id:
            raise CliError(f"upload returned no documentId: {body}")
        return str(document_id)

    def wait_parsed(self, document_id: str, *, timeout: float = 180.0) -> str:
        deadline = time.monotonic() + timeout
        last = "unknown"
        while time.monotonic() < deadline:
            status, body = self.call("GET", f"/api/documents/{document_id}")
            if status >= 300:
                raise CliError(f"document read failed ({status}): {body}")
            last = str((body or {}).get("status") or "unknown")
            if last.lower() in {"ready", "parsed", "done", "indexed"}:
                return last
            if last.lower() in {"failed", "error"}:
                raise CliError(f"document {document_id} ended as {last}")
            time.sleep(1.0)
        return last

    def organize(self, document_id: str) -> list[str]:
        status, body = self.call(
            "POST", f"/api/documents/{document_id}/generate-learning-units", json_body={}
        )
        if status >= 300 or not isinstance(body, dict):
            raise CliError(f"organize failed ({status}): {body}")
        units: list[str] = []
        # The response is ``{"units": [{"id": ...}]}``; older shapes nested the id
        # under ``learningUnitId``, so both are accepted.
        for unit in body.get("units") or []:
            if isinstance(unit, dict):
                identifier = unit.get("id") or unit.get("learningUnitId")
                if isinstance(identifier, str):
                    units.append(identifier)

        def collect(value) -> None:
            if isinstance(value, dict):
                for key, item in value.items():
                    if key in {"learningUnitId", "unitId"} and isinstance(item, str):
                        units.append(item)
                    else:
                        collect(item)
            elif isinstance(value, list):
                for item in value:
                    collect(item)

        collect(body)
        return list(dict.fromkeys(units))

    def open_unit(self, document_id: str, unit_id: str, title: str) -> str:
        status, body = self.call(
            "POST",
            "/api/study-threads/open-unit",
            # ``sourceRef`` is the wire shape: a document range names one unit.
            # Passing documentId/learningUnitId at the top level is refused with
            # INVALID_SOURCE_REF, which is the server being strict on purpose.
            json_body={
                "idempotencyKey": uuid.uuid4().hex,
                "problemStatement": title,
                "title": title,
                "sourceRef": {"documentId": document_id, "learningUnitId": unit_id},
            },
        )
        if status >= 300 or not isinstance(body, dict):
            raise CliError(f"open-unit failed ({status}): {body}")
        # The write returns ``{status, bundle: {thread: {...}}}`` so a caller can
        # render the whole opened screen without a second read.
        bundle = body.get("bundle") if isinstance(body.get("bundle"), dict) else {}
        thread = bundle.get("thread") if isinstance(bundle.get("thread"), dict) else body
        thread_id = (thread or {}).get("id") or (thread or {}).get("threadId")
        if not thread_id:
            raise CliError(f"open-unit returned no thread id: {body}")
        return str(thread_id)

    def explainer(self, *, unit_id: str | None = None, thread_id: str | None = None) -> dict:
        body: dict = {}
        if unit_id:
            body["learningUnitId"] = unit_id
        if thread_id:
            body["studyThreadId"] = thread_id
        status, payload = self.call(
            "POST", "/api/artifacts/explainers", json_body=body, timeout=420.0
        )
        if status >= 300 or not isinstance(payload, dict):
            raise CliError(f"explainer failed ({status}): {payload}")
        return payload

    def practice_pack(self, thread_id: str) -> dict:
        status, payload = self.call(
            "POST", f"/api/study-threads/{thread_id}/practice-pack", json_body={}
        )
        if status >= 300 or not isinstance(payload, dict):
            raise CliError(f"practice-pack failed ({status}): {payload}")
        return payload

    def answer_item(self, thread_id: str, item_id: str, key: str) -> dict:
        status, payload = self.call(
            "POST",
            f"/api/study-threads/{thread_id}/practice-pack/items/{item_id}/submit",
            json_body={"idempotencyKey": uuid.uuid4().hex, "selectedKey": key},
        )
        return {"status": status, "body": payload}


# ---------------------------------------------------------------------------
# commands
# ---------------------------------------------------------------------------


def cmd_capability(args: argparse.Namespace, desktop: Desktop) -> int:
    """Poll the Agent readiness until it settles, or the budget runs out.

    Assembly is asynchronous (the app's business endpoints do not wait for it),
    so a single read can catch "assembling" and look like a failure.
    """
    deadline = time.monotonic() + args.wait
    body: dict = {}
    while time.monotonic() < deadline:
        status, payload = desktop.call("GET", "/api/agent/capability")
        body = payload if isinstance(payload, dict) else {}
        state = body.get("runtime_state")
        print(
            f"HTTP {status} runtime_state={state} runtime_ready={body.get('runtime_ready')} "
            f"reason={body.get('reason')!r} provider={body.get('activeProviderId')!r} "
            f"auth={body.get('authStatus')!r}",
            flush=True,
        )
        if body.get("runtime_ready") or state in {"unavailable", "failed", "rejected"}:
            break
        time.sleep(3.0)
    _dump("capability", body)
    return 0 if body.get("runtime_ready") else 1


def _dump(label: str, value: object, *, limit: int = 6000) -> None:
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, indent=2)
    print(f"{label}: {text[:limit]}")


def cmd_call(args: argparse.Namespace, desktop: Desktop) -> int:
    body = json.loads(args.json) if args.json else None
    form = None
    if args.form_file:
        upload_path = Path(args.form_file)
        form = {
            "file": {
                "name": upload_path.name,
                "base64": base64.b64encode(upload_path.read_bytes()).decode("ascii"),
                "contentType": args.form_type,
            }
        }
    status, payload = desktop.call(
        args.method, args.path, json_body=body, form=form, timeout=args.timeout
    )
    print(f"HTTP {status}")
    _dump("body", payload)
    return 0 if status < 400 else 1


def cmd_flow(args: argparse.Namespace, desktop: Desktop) -> int:
    markdown = Path(args.markdown)
    if not markdown.exists():
        raise CliError(f"no such file: {markdown}")
    started = time.monotonic()

    document_id = desktop.upload(markdown)
    status = desktop.wait_parsed(document_id)
    print(f"① 导入 {markdown.name} → document={document_id} status={status}")
    if status.lower() not in {"ready", "parsed", "done", "indexed"}:
        raise CliError(f"document stayed {status}")

    units = desktop.organize(document_id)
    print(f"② 组织教学 → {len(units)} 个单元: {units}")
    if not units:
        raise CliError("no learning units were produced")

    thread_id = desktop.open_unit(document_id, units[0], markdown.stem)
    print(f"③ 打开学习线程 → {thread_id}")

    if not args.skip_explain:
        explainer = desktop.explainer(unit_id=units[0])
        artifact = explainer.get("artifact") or {}
        document = artifact.get("document") if isinstance(artifact, dict) else {}
        shape = None
        messages = participants = states = 0
        if isinstance(document, dict):
            shape = document.get("demoShape")
            html = document.get("html") or ""
            shape, participants, messages, states = _demo_facts(html, shape)
        print(
            f"④ 讲解 → status={explainer.get('status')} "
            f"complexity={explainer.get('complexity')} provenance={explainer.get('provenance')} "
            f"demoShape={shape!r} participants={participants} messages={messages} states={states}"
        )

    if not args.skip_practice:
        pack = desktop.practice_pack(thread_id)
        # The write returns {status, pack: {items: [...]}}; the read shape nests
        # the same way, so the items are read from the pack, not the envelope.
        inner = pack.get("pack") if isinstance(pack.get("pack"), dict) else pack
        items = inner.get("items") or []
        print(f"⑤ 练习包 → {len(items)} 题")
        for index, item in enumerate(items[:3], start=1):
            prompt = (item.get("prompt") or item.get("question") or "")[:60]
            keys = [option.get("key") for option in item.get("options") or []]
            print(f"   {index}. {item.get('kind')} {prompt} … options={keys}")
        if items and args.answer:
            item_id = str(items[0].get("itemId") or items[0].get("id"))
            result = desktop.answer_item(thread_id, item_id, args.answer)
            body = result["body"] if isinstance(result["body"], dict) else {}
            print(
                f"⑥ 作答 → HTTP {result['status']} result={body.get('result')} "
                f"queued={bool(body.get('review'))}"
            )

    review_status, review = desktop.call("GET", "/api/review/today")
    review = review if isinstance(review, dict) else {}
    items = review.get("items") or []
    print(
        f"⑦ 今日学习台 → HTTP {review_status} items={len(items)} "
        f"remaining_today={review.get('remaining_today')}"
    )
    for item in items[:5]:
        print(f"   · {item.get('kind') or item.get('type')} {item.get('title') or item.get('id')}")
    print(f"总耗时 {time.monotonic() - started:.1f}s（无窗口、无前台）")
    return 0


def _demo_facts(html: str, fallback_shape: str | None) -> tuple[str | None, int, int, int]:
    """Read the shipped demo: shape, participants, messages, states."""
    marker = html.find('"demo":')
    if marker < 0:
        return (fallback_shape, 0, 0, 0)
    start = html.find("{", marker)
    if start < 0:
        return (fallback_shape, 0, 0, 0)
    depth, in_string, escaped = 0, False, False
    for index in range(start, len(html)):
        char = html[index]
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            continue
        if char == '"':
            in_string = True
        elif char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                try:
                    demo = json.loads(html[start : index + 1])
                except ValueError:
                    return (fallback_shape, 0, 0, 0)
                if not isinstance(demo, dict):
                    return (fallback_shape, 0, 0, 0)
                return (
                    demo.get("shape") or fallback_shape,
                    len(demo.get("participants") or []),
                    len(demo.get("messages") or []),
                    len(demo.get("states") or []),
                )
    return (fallback_shape, 0, 0, 0)


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        description="Drive the desktop backend over its own IPC protocol (no window)."
    )
    parser.add_argument("--root", default=str(REPO_ROOT), help="repository or package root")
    parser.add_argument(
        "--data-dir",
        default=None,
        help="isolated data root (ZHIFAN_IPC_DATA_DIR); default: a fresh temp dir",
    )
    parser.add_argument("--keep-data", action="store_true")
    sub = parser.add_subparsers(dest="command", required=True)

    call = sub.add_parser("call", help="one raw IPC request")
    call.add_argument("method")
    call.add_argument("path")
    call.add_argument("--json", default=None, help="JSON body")
    call.add_argument("--form-file", default=None, help="upload this file as form.file")
    call.add_argument("--form-type", default="text/markdown")
    call.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT)
    call.set_defaults(func=cmd_call)

    capability = sub.add_parser("capability", help="Agent 运行时就绪吗（异步装配，会等）")
    capability.add_argument("--wait", type=float, default=120.0)
    capability.set_defaults(func=cmd_capability)

    flow = sub.add_parser("flow", help="import → organize → thread → explain → practice → today")
    flow.add_argument("markdown")
    flow.add_argument("--skip-explain", action="store_true")
    flow.add_argument("--skip-practice", action="store_true")
    flow.add_argument("--answer", default=None, help="submit this option key for the first item")
    flow.set_defaults(func=cmd_flow)

    args = parser.parse_args(argv)
    data_dir = (
        Path(args.data_dir) if args.data_dir else Path(tempfile.mkdtemp(prefix="zhifan-cli-data-"))
    )
    created = args.data_dir is None
    try:
        with Desktop(Path(args.root).resolve(), data_dir) as desktop:
            return args.func(args, desktop)
    except CliError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    finally:
        if created and not args.keep_data:
            shutil.rmtree(data_dir, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
