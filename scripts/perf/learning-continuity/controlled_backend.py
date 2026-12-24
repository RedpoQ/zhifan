#!/usr/bin/env python3
"""Controlled, isolated model seam for the #1244 practice-pack journey.

This launcher starts the real backend app and replaces only the model owner's
client seam with a deterministic in-process reply. It never reads a provider
setting, credential or the checked-out data root, and it never makes a network
call. Every run writes the synthetic plan and a call log under the run directory
so the evidence names exactly what was replayed.

Modes (``--mode``):
  success            first reply streams the preview then the full valid pack
  rule_retry         first reply is a one-item pack refused by composition rules,
                     then one feedback retry streams the valid pack
  preview_withdraw   first reply streams a complete first question then fails
  failure            first reply fails before any preview
  cancel_old_pack    first call seeds the old pack; second streams a preview and
                     holds until the learner cancels
  old_pack_failure   first call seeds the old pack; second streams a preview
                     then fails, leaving the old pack active
"""
from __future__ import annotations

import argparse
import json
import sys
import threading
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve()
ROOT = HERE.parents[3]
BACKEND = ROOT / "backend"
for entry in (str(BACKEND),):
    if entry not in sys.path:
        sys.path.insert(0, entry)

VALID_PACK: dict[str, Any] = {
    "hint": "先回想中点比较之后区间缩小的方向。",
    "items": [
        {
            "kind": "multiple_choice",
            "prompt": "比较中点后，仍可能包含目标值的区间有哪些性质？",
            "options": [
                {
                    "key": "A",
                    "label": "保留包含目标的一半区间",
                    "isCorrect": True,
                    "explanation": "目标在中点右侧时要保留右半区间。",
                },
                {
                    "key": "B",
                    "label": "每次比较都把区间减半",
                    "isCorrect": True,
                    "explanation": "每次比较都会舍弃不可能的一半区间。",
                },
                {
                    "key": "C",
                    "label": "保留不包含目标的一半区间",
                    "isCorrect": False,
                    "explanation": "不含目标的那一半已经被排除。",
                },
            ],
            "noteTakeaway": "每次比较后保留可能包含目标的一半。",
        },
        {
            "kind": "single_choice",
            "prompt": "有序数组查找时，第一步先比较什么位置？",
            "options": [
                {
                    "key": "A",
                    "label": "当前区间的中点",
                    "isCorrect": True,
                    "explanation": "先比较中点才能决定保留哪一半。",
                },
                {
                    "key": "B",
                    "label": "数组的第一个元素",
                    "isCorrect": False,
                    "explanation": "从第一个元素开始会退化成线性扫描。",
                },
                {
                    "key": "C",
                    "label": "数组的最后一个元素",
                    "isCorrect": False,
                    "explanation": "末尾元素同样不能缩小查找范围。",
                },
            ],
            "noteTakeaway": "先比较当前区间的中点。",
        },
    ],
}

REFUSED_PACK: dict[str, Any] = {
    "hint": "",
    "items": [
        {
            "kind": "multiple_choice",
            "prompt": "被拒绝的第一版题面：比较中点后区间如何变化？",
            "options": [
                {
                    "key": "A",
                    "label": "保留包含目标的一半区间",
                    "isCorrect": True,
                    "explanation": "目标在中点右侧时要保留右半区间。",
                },
                {
                    "key": "B",
                    "label": "每次比较都把区间减半",
                    "isCorrect": True,
                    "explanation": "每次比较都会舍弃不可能的一半区间。",
                },
                {
                    "key": "C",
                    "label": "保留不包含目标的一半区间",
                    "isCorrect": False,
                    "explanation": "不含目标的那一半已经被排除。",
                },
            ],
            "noteTakeaway": "被拒绝版本的结论。",
        },
    ],
}

SELECT_KEYS = ["A", "B"]


def forbidden_texts(payload: dict[str, Any]) -> list[str]:
    texts = [str(payload.get("hint") or "")]
    for item in payload.get("items") or []:
        for option in item.get("options") or []:
            texts.append(str(option.get("explanation") or ""))
        texts.append(str(item.get("noteTakeaway") or ""))
        if item.get("answer"):
            texts.append(str(item.get("answer") or ""))
    return [text for text in texts if text]


def plan_payload(mode: str, preview_hold: float) -> dict[str, Any]:
    first = VALID_PACK["items"][0]
    refused_first = REFUSED_PACK["items"][0]
    return {
        "mode": mode,
        "previewHoldSeconds": preview_hold,
        "selectKeys": SELECT_KEYS,
        "valid": {
            "firstPrompt": first["prompt"],
            "options": [{"key": o["key"], "label": o["label"]} for o in first["options"]],
            "correctKeys": [o["key"] for o in first["options"] if o["isCorrect"]],
            "forbiddenTexts": forbidden_texts(VALID_PACK),
        },
        "refused": {
            "firstPrompt": refused_first["prompt"],
            "forbiddenTexts": forbidden_texts(REFUSED_PACK),
        },
    }


class CallLog:
    def __init__(self, path: Path | None) -> None:
        self.path = path
        self.lock = threading.Lock()

    def write(self, entry: dict[str, Any]) -> None:
        if self.path is None:
            return
        line = json.dumps(entry, ensure_ascii=False) + "\n"
        with self.lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8") as handle:
                handle.write(line)


class ControlledModel:
    def __init__(
        self,
        *,
        mode: str,
        preview_hold: float,
        call_log: CallLog,
    ) -> None:
        self.mode = mode
        self.preview_hold = preview_hold
        self.call_log = call_log
        self.calls = 0
        self.lock = threading.Lock()

    def answer_with_context(
        self,
        *,
        question: str,
        context: str,
        budget: Any,
        system: str | None = None,
    ) -> str:
        del question, context, system
        action = str(getattr(budget, "action", ""))
        with self.lock:
            self.calls += 1
            call_number = self.calls
        from app.services import live_reply

        live = live_reply.running()
        self.call_log.write(
            {
                "at": datetime.now(UTC).isoformat(timespec="milliseconds"),
                "action": action,
                "call": call_number,
                "mode": self.mode,
                "streamingSink": live is not None,
            }
        )
        if action != "practice_pack":
            raise AssertionError(f"unexpected model action in LC-04 controlled run: {action}")
        return self._reply(call_number=call_number, live=live)

    def _split_first_item(self, payload: dict[str, Any]) -> tuple[str, str]:
        prefix = (
            '{"hint":'
            + json.dumps(payload.get("hint", ""), ensure_ascii=False)
            + ',"items":['
            + json.dumps(payload["items"][0], ensure_ascii=False)
            + ","
        )
        rest_json = json.dumps(payload["items"][1:], ensure_ascii=False)
        return prefix, rest_json[1:-1] + "]}"

    def _stream(
        self,
        payload: dict[str, Any],
        live: Any,
        *,
        hold: float | None = None,
    ) -> None:
        text = json.dumps(payload, ensure_ascii=False)
        if live is None:
            return
        live.reset()
        if len(payload.get("items") or []) > 1:
            prefix, rest = self._split_first_item(payload)
            live(prefix)
            if hold is None:
                hold = self.preview_hold
            if hold > 0:
                time.sleep(hold)
            live(rest)
            return
        live(text)
        if hold is None:
            hold = self.preview_hold
        if hold > 0:
            time.sleep(hold)

    def _reply(self, *, call_number: int, live: Any) -> str:
        if self.mode == "success":
            self._stream(VALID_PACK, live)
            return json.dumps(VALID_PACK, ensure_ascii=False)
        if self.mode == "rule_retry":
            if call_number == 1:
                self._stream(REFUSED_PACK, live)
                return json.dumps(REFUSED_PACK, ensure_ascii=False)
            self._stream(VALID_PACK, live)
            return json.dumps(VALID_PACK, ensure_ascii=False)
        if self.mode == "preview_withdraw":
            if live is not None:
                prefix, _ = self._split_first_item(VALID_PACK)
                live.reset()
                live(prefix)
            time.sleep(self.preview_hold)
            raise RuntimeError("controlled model failure after preview")
        if self.mode == "failure":
            raise RuntimeError("controlled model failure before preview")
        if self.mode == "cancel_old_pack":
            if call_number == 1:
                return json.dumps(VALID_PACK, ensure_ascii=False)
            if live is not None:
                prefix, _ = self._split_first_item(VALID_PACK)
                live.reset()
                live(prefix)
            time.sleep(30)
            raise RuntimeError("controlled model hold ended without completion")
        if self.mode == "old_pack_failure":
            if call_number == 1:
                return json.dumps(VALID_PACK, ensure_ascii=False)
            if live is not None:
                prefix, _ = self._split_first_item(VALID_PACK)
                live.reset()
                live(prefix)
            time.sleep(self.preview_hold)
            raise RuntimeError("controlled model failure after preview over old pack")
        raise SystemExit(f"BLOCKED: unknown controlled mode {self.mode!r}")


def install_capability_patch(app: Any) -> None:
    """Report the isolated fake model as the active model for the browser pane.

    The frontend asks ``GET /api/agent/capability`` what the selected provider is
    before it renders 生成本节练习. In a fresh isolated HOME there is no real
    provider, so without this the UI would correctly hide generation even though
    the model owner seam is bound to the in-process fake. Only the readiness
    endpoint is replaced; the provider store, credentials and real data stay
    untouched.
    """
    from app.api.agent import AgentCapabilityResponse

    def ready_capability() -> AgentCapabilityResponse:
        return AgentCapabilityResponse(
            runtime_ready=True,
            runtime_state="ready",
            profile_ready=True,
            credential_configured=True,
            reason=None,
            activeProviderId="isolated_lc04_fake",
            selectionReady=True,
            authMode="local_no_key",
            authStatus="ready_keyless_local",
            credentialConfigured=True,
            credentialReadable=True,
            authentication_ready=True,
        )

    from app.api import agent as agent_api

    patched = 0
    for route in getattr(agent_api.router, "routes", []):
        path = getattr(route, "path", "")
        if not path.endswith("/agent/capability"):
            continue
        if "GET" not in getattr(route, "methods", set()):
            continue
        route.endpoint = ready_capability
        route.dependant.call = ready_capability
        patched += 1
    if patched == 0:
        raise SystemExit("BLOCKED: controlled seam could not find GET /api/agent/capability")
    del app


def install_model_patch(model: ControlledModel) -> None:
    from app.services import model_access, study_thread_coaching

    def client_for_attempt(
        conversation_id: str | None = None, **_kwargs: Any
    ) -> tuple[Any, str]:
        del conversation_id
        return model, "isolated_lc04_fake"

    targets = (
        (model_access, "client_for_attempt"),
        (model_access, "require_client"),
        (study_thread_coaching, "client_for_attempt"),
        (study_thread_coaching, "require_client"),
    )
    for module, name in targets:
        if hasattr(module, name):
            setattr(module, name, client_for_attempt)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument(
        "--mode",
        required=True,
        choices=(
            "success",
            "rule_retry",
            "preview_withdraw",
            "failure",
            "cancel_old_pack",
            "old_pack_failure",
        ),
    )
    parser.add_argument("--preview-hold-seconds", type=float, default=2.2)
    parser.add_argument("--calls-log", type=Path)
    parser.add_argument("--plan-out", type=Path)
    args = parser.parse_args()

    plan = plan_payload(args.mode, args.preview_hold_seconds)
    if args.plan_out is not None:
        args.plan_out.parent.mkdir(parents=True, exist_ok=True)
        args.plan_out.write_text(json.dumps(plan, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if args.calls_log is not None:
        args.calls_log.parent.mkdir(parents=True, exist_ok=True)
        args.calls_log.write_text("", encoding="utf-8")

    model = ControlledModel(
        mode=args.mode,
        preview_hold=args.preview_hold_seconds,
        call_log=CallLog(args.calls_log),
    )
    install_model_patch(model)

    import uvicorn

    from app.main import app

    install_capability_patch(app)
    uvicorn.run(app, host=args.host, port=args.port, log_level="warning")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
