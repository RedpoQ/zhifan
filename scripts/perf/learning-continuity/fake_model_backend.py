"""Run the real backend with a controlled fake explainer model (#1243).

The fake model exists to replay timing and contract scenarios without a real
provider, without credentials and without any network call. It replaces exactly
one seam -- ``model_access.resolve`` -- and exposes a queue the journey driver
controls:

  POST /__fake/config  {"enabled": bool, "queue": [{"kind": "v1"|"v2"|"static"|
                        "invalid"|"error", "delayMs": int,
                        "previewDelayMs": int}], "resetCalls": bool}
  GET  /__fake/state   calls made, token availability and queued scenarios

Every replay response is labelled as a controlled fake; its token availability
is explicitly unavailable, so the report can never present it as a real model
time-to-value measurement.
"""
from __future__ import annotations

import argparse
import json
import sys
import threading
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT / "backend") not in sys.path:
    sys.path.insert(0, str(ROOT / "backend"))

FIXTURE_PATH = Path(__file__).with_name("explainer-fixture.json")
FIXTURE = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
RESPONSES = FIXTURE["responses"]

KINDS = {
    **RESPONSES,
    "invalid": "not-json",
    "error": None,
}

TOKEN_AVAILABILITY = {
    "available": False,
    "reason": "controlled fake model returns no provider usage; no real provider call",
}


class FakeState:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.enabled = True
        self.queue: list[dict[str, Any]] = []
        self.default_kind = "v1"
        self.calls: list[dict[str, Any]] = []
        self.call_index = 0

    def configure(self, body: dict[str, Any]) -> dict[str, Any]:
        with self.lock:
            if isinstance(body.get("enabled"), bool):
                self.enabled = body["enabled"]
            if isinstance(body.get("queue"), list):
                self.queue = []
                for raw in body["queue"]:
                    if isinstance(raw, str):
                        item = {"kind": raw}
                    elif isinstance(raw, dict):
                        item = {
                            "kind": str(raw.get("kind") or "v1"),
                            "delayMs": int(raw.get("delayMs") or 0),
                            "previewDelayMs": int(raw.get("previewDelayMs") or 0),
                        }
                    else:
                        continue
                    if item["kind"] not in KINDS:
                        raise ValueError(f"unknown fake model kind: {item['kind']}")
                    self.queue.append(item)
            if body.get("defaultKind"):
                kind = str(body["defaultKind"])
                if kind not in KINDS:
                    raise ValueError(f"unknown fake model kind: {kind}")
                self.default_kind = kind
            if body.get("resetCalls", True):
                self.calls = []
                self.call_index = 0
            return self.snapshot()

    def snapshot(self) -> dict[str, Any]:
        with self.lock:
            return {
                "enabled": self.enabled,
                "calls": [dict(call) for call in self.calls],
                "queue": [dict(item) for item in self.queue],
                "tokenAvailability": dict(TOKEN_AVAILABILITY),
            }

    def next_item(self, question: str, context: str) -> tuple[int, dict[str, Any]]:
        with self.lock:
            self.call_index += 1
            index = self.call_index
            item = self.queue.pop(0) if self.queue else {"kind": self.default_kind}
            question_lower = question.lower()
            action = "explainer" if ("讲解" in question or "explainer" in question_lower) else "model"
            call = {
                "index": index,
                "action": action,
                "kind": item.get("kind", "v1"),
                "startedAtMs": round(time.time() * 1000),
                "status": "started",
                "contextChars": len(context or ""),
                "tokenAvailability": dict(TOKEN_AVAILABILITY),
            }
            self.calls.append(call)
            return index, call, item

    def finish(self, call: dict[str, Any], status: str, **extra: Any) -> None:
        with self.lock:
            call["status"] = status
            call["endedAtMs"] = round(time.time() * 1000)
            call.update(extra)


class FakeModelClient:
    def __init__(self, state: FakeState, on_fragment: Any = None) -> None:
        self.state = state
        self.on_fragment = on_fragment
        self.last_response_metadata = {"finishReason": "stop"}

    def answer_with_context(
        self,
        *,
        question: str,
        context: str,
        budget: Any,
        system: str,
    ) -> str:
        _index, call, item = self.state.next_item(question, context)
        kind = item.get("kind", "v1")
        try:
            delay_ms = max(0, int(item.get("delayMs") or 0))
            if delay_ms:
                time.sleep(delay_ms / 1000)
            if kind == "error":
                from app.services.llm_client import LLMRequestError

                self.last_response_metadata = {"finishReason": "error"}
                raise LLMRequestError(
                    "controlled fake provider failure", position="request"
                )
            raw = KINDS[kind]
            if not isinstance(raw, str):
                raw = json.dumps(raw, ensure_ascii=False, separators=(",", ":"))
            preview_delay_ms = max(0, int(item.get("previewDelayMs") or 0))
            split_at = raw.find("。") + 1 if "。" in raw else -1
            if self.on_fragment is not None:
                if split_at > 0:
                    self.on_fragment(raw[:split_at])
                    if preview_delay_ms:
                        time.sleep(preview_delay_ms / 1000)
                    self.on_fragment(raw[split_at:])
                else:
                    if preview_delay_ms:
                        time.sleep(preview_delay_ms / 1000)
                    self.on_fragment(raw)
            elif preview_delay_ms:
                time.sleep(preview_delay_ms / 1000)
            self.state.finish(call, "completed")
            return raw
        except BaseException as exc:
            self.state.finish(call, "failed", error=type(exc).__name__)
            raise


def install(state: FakeState) -> None:
    from app.services import model_access

    def fake_resolve(
        services: Any = None,
        *,
        conversation_id: str | None = None,
        streaming: bool = False,
        on_fragment: Any = None,
    ) -> model_access.ModelAccess:
        if not state.enabled:
            return model_access.ModelAccess(
                ready=False,
                reason="no_profile",
                message=model_access.UNAVAILABLE_MESSAGE,
            )
        return model_access.ModelAccess(
            ready=True,
            client=FakeModelClient(state, on_fragment if streaming else None),
            provenance="controlled-fake",
            model_id="controlled-fake-explainer",
        )

    model_access.resolve = fake_resolve


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=3187)
    args = parser.parse_args()

    import uvicorn
    from fastapi import Request
    from fastapi.responses import JSONResponse

    from app.main import app

    state = FakeState()
    install(state)

    @app.post("/__fake/config")
    async def fake_config(request: Request) -> JSONResponse:
        body = await request.json()
        try:
            snapshot = state.configure(body if isinstance(body, dict) else {})
        except ValueError as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)
        return JSONResponse(snapshot)

    @app.get("/__fake/state")
    async def fake_state() -> JSONResponse:
        return JSONResponse(state.snapshot())

    uvicorn.run(app, host=args.host, port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
