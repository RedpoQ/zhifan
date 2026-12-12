"""A local, in-process OpenAI-compatible endpoint used only as a *wiring* fixture.

Scope of this fixture (QA-COACH-EVAL-01, D4 隔离测试 provider):

* it is a **capture** harness, not a model. It records exactly what the runtime
  put on the wire (system message, user prompt, tool schemas, headers) and
  answers with a canned assistant message;
* therefore any assertion made against it is evidence about the **adapter
  wiring**, never about model quality;
* it listens on ``127.0.0.1`` and its port is assigned by the OS, so nothing
  leaves the machine and no real provider, credential or model is involved.

Request bodies are stored in :attr:`ProviderCapture.requests`; each entry is
``{"path", "headers", "body", "authorization"}``. Header values for
``authorization`` are redacted to ``"<redacted>"`` so a credential can never leak
into a failure message or a report; the separate ``authorization`` entry says how
the header related to what this fixture expected (``<absent>`` / ``<expected>`` /
``<other>``), which is enough to compare two senders without recording a value.

Optional auth enforcement (``FakeOpenAIProvider(auth=...)``) exists so a test can
ask the question a real gateway answers. ``auth="anonymous"`` accepts only a
request that carries no ``Authorization`` header at all and refuses (401) every
one that does; ``auth="Bearer <key>"`` requires that exact value. Without
``auth`` every request is accepted, which is the capture-only mode above.
"""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

DEFAULT_REPLY_TEXT = "好的，我们先定位到这个概念的边界。"
_SECRET_HEADERS = {"authorization", "x-api-key", "api-key"}

AUTHORIZATION_ABSENT = "<absent>"
AUTHORIZATION_EXPECTED = "<expected>"
AUTHORIZATION_OTHER = "<other>"


def text_reply(text: str) -> dict[str, Any]:
    """A plain assistant message with usage."""

    reply = _default_reply()
    reply["choices"][0]["message"]["content"] = text
    return reply


def tool_call_reply(
    name: str, arguments: dict[str, Any], *, call_id: str = "call_1",
) -> dict[str, Any]:
    """An assistant turn whose only content is one tool call."""

    reply = _default_reply()
    reply["choices"][0]["message"] = {
        "role": "assistant",
        "content": "",
        "tool_calls": [{
            "id": call_id,
            "type": "function",
            "function": {"name": name, "arguments": json.dumps(arguments, ensure_ascii=False)},
        }],
    }
    reply["choices"][0]["finish_reason"] = "tool_calls"
    return reply


def _default_reply() -> dict[str, Any]:
    return {
        "id": "chatcmpl-fixture",
        "object": "chat.completion",
        "created": 0,
        "model": "fixture-model",
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": DEFAULT_REPLY_TEXT},
                "finish_reason": "stop",
            }
        ],
        "usage": {"prompt_tokens": 11, "completion_tokens": 7, "total_tokens": 18},
    }


class ProviderCapture:
    """The recorded wire traffic of one fixture server."""

    def __init__(self) -> None:
        self.requests: list[dict[str, Any]] = []
        self.reply: dict[str, Any] = _default_reply()
        self.auth: str | None = None
        #: Optional ordered script; each entry answers one chat completion. When
        #: exhausted the last entry repeats (the run then settles on it).
        self.script: list[dict[str, Any]] = []

    def next_reply(self) -> dict[str, Any]:
        if self.script:
            index = min(len([r for r in self.requests if r["path"].endswith("/chat/completions")]) - 1,
                        len(self.script) - 1)
            return self.script[max(index, 0)]
        return self.reply

    def authorizations(self) -> list[str]:
        """One entry per recorded request: ``<absent>`` / ``<expected>`` / ``<other>``."""

        return [str(item["authorization"]) for item in self.requests]

    def chat_bodies(self) -> list[dict[str, Any]]:
        return [item["body"] for item in self.requests if item["path"].endswith("/chat/completions")]

    def last_chat_body(self) -> dict[str, Any]:
        bodies = self.chat_bodies()
        assert bodies, f"no chat completion was posted; paths={[r['path'] for r in self.requests]}"
        return bodies[-1]


class _Handler(BaseHTTPRequestHandler):
    capture: ProviderCapture

    def _authorization_fact(self) -> str:
        """How this request's ``Authorization`` related to the fixture's policy.

        No value is recorded: ``<expected>`` says the header was the one this
        fixture accepts (the exact value, or any present one in capture mode),
        ``<absent>`` says there was none, ``<other>`` anything else.
        """

        sent = self.headers.get("Authorization")
        if sent is None:
            return AUTHORIZATION_ABSENT
        policy = self.capture.auth
        if policy is None or policy == "anonymous" or sent == policy:
            return AUTHORIZATION_EXPECTED
        return AUTHORIZATION_OTHER

    def _authorization_status(self) -> int | None:
        """``401`` when the policy refuses this request's ``Authorization``."""

        policy = self.capture.auth
        if policy is None:
            return None
        sent = self.headers.get("Authorization")
        if policy == "anonymous":
            return None if sent is None else 401
        return None if sent == policy else 401

    def _record(self, body: Any) -> dict[str, Any]:
        entry = {
            "path": self.path,
            "headers": {
                name: ("<redacted>" if name.lower() in _SECRET_HEADERS else value)
                for name, value in self.headers.items()
            },
            "body": body,
            "authorization": self._authorization_fact(),
        }
        self.capture.requests.append(entry)
        return entry

    def _send(self, status: int, payload_body: dict[str, Any]) -> None:
        payload = json.dumps(payload_body, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b""
        try:
            body = json.loads(raw.decode("utf-8")) if raw else {}
        except ValueError:
            body = {"<unparseable>": raw.decode("utf-8", "replace")}
        self._record(body)
        refused = self._authorization_status()
        if refused is not None:
            return self._send(refused, {"error": {"message": "invalid api key"}})
        self._send(200, self.capture.next_reply())

    def do_GET(self) -> None:  # noqa: N802 - http.server API
        self._record(None)
        refused = self._authorization_status()
        if refused is not None:
            return self._send(refused, {"error": {"message": "invalid api key"}})
        self._send(200, {"data": [{"id": "fixture-model"}]})

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002
        """Silence the default stderr access log; the capture is the record."""


class FakeOpenAIProvider:
    """Context manager serving ``/v1/chat/completions`` on a loopback port."""

    def __init__(
        self,
        script: list[dict[str, Any]] | None = None,
        *,
        auth: str | None = None,
    ) -> None:
        self.capture = ProviderCapture()
        self.capture.script = list(script or [])
        self.capture.auth = auth
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None

    def __enter__(self) -> "FakeOpenAIProvider":
        handler = type("_BoundHandler", (_Handler,), {"capture": self.capture})
        self._server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self._server.daemon_threads = True
        self._thread = threading.Thread(
            target=self._server.serve_forever, name="fake-openai-provider", daemon=True)
        self._thread.start()
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
        if self._thread is not None:
            self._thread.join(timeout=5.0)

    @property
    def port(self) -> int:
        assert self._server is not None, "provider server is not running"
        return int(self._server.server_address[1])

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}/v1"


__all__ = [
    "AUTHORIZATION_ABSENT",
    "AUTHORIZATION_EXPECTED",
    "AUTHORIZATION_OTHER",
    "DEFAULT_REPLY_TEXT", "FakeOpenAIProvider", "ProviderCapture", "text_reply",
    "tool_call_reply",
]
