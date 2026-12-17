"""In-process OpenAI-compatible runtime adapter with native tool calling.

It implements the same :class:`RuntimeAdapter` contract as the DSH subprocess
adapter, reusing the existing tool catalog, dispatcher, confirmation wait and
provider header owners instead of introducing a second execution path.
"""

from __future__ import annotations

import contextlib
import json
import logging
import threading
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

import httpx

from app.services.agent.action_dispatcher import ActionDispatcher
from app.services.agent.dsh_redaction import redact_exception, redact_text
from app.services.agent.policy_snapshot import (
    GRANT_FREE_WRITE_TOOL,
    NATIVE_RUNTIME_KIND,
    ToolPolicySnapshot,
)
from app.services.agent.prompt import build_prompt, build_system_prompt
from app.services.agent.provider_failures import (
    ProviderFailure,
    classify_provider_error,
    extract_http_status,
    with_provider_context,
)
from app.services.agent.run_credential_delivery import (
    CredentialSource,
    resolve_snapshot_credential,
)
from app.services.agent.runtime_adapter import (
    EventType,
    FinishReason,
    RunHandle,
    RuntimeCallbacks,
    RuntimeConfigSnapshot,
    RuntimeEventDraft,
    RuntimeOutcome,
    RuntimeStartRequest,
)
from app.services.agent.tools import (
    ToolCatalog,
    ToolContext,
    ToolResult,
    ToolSpec,
    validate_tool_arguments,
)
from app.services.provider_headers import DEFAULT_SESSION_PREFIX, request_headers

logger = logging.getLogger(__name__)

MAX_TOOL_ROUNDS = 4


def _build_dispatcher(*, db_path: Any, catalog: ToolCatalog) -> ActionDispatcher:
    from app.services.agent.authorization import AuthorizationService
    from app.services.agent.run_service import RunService
    from app.services.agent_store_sqlite import build_store

    store = build_store(db_path)
    return ActionDispatcher(
        store=store,
        runs=RunService(store),
        authorizations=AuthorizationService(store),
        catalog=catalog,
        context=ToolContext(db_path=db_path),
    )


def _wire_name(spec_name: str) -> str:
    return spec_name.replace(".", "_")


def _tool_definitions(
    catalog: ToolCatalog, policy: ToolPolicySnapshot | None
) -> tuple[list[dict[str, object]], dict[str, ToolSpec]]:
    if policy is None:
        return [], {}
    definitions: list[dict[str, object]] = []
    by_name: dict[str, ToolSpec] = {}
    for spec in catalog.all():
        if spec.name not in policy.allowed_tools or not spec.available:
            continue
        wire_name = _wire_name(spec.name)
        by_name[wire_name] = spec
        by_name[spec.name] = spec
        definitions.append({
            "type": "function",
            "function": {
                "name": wire_name,
                "description": spec.description,
                "parameters": dict(spec.input_schema),
            },
        })
    return definitions, by_name


def _usage_payload(raw_usage: object) -> dict[str, int] | None:
    if not isinstance(raw_usage, Mapping):
        return None
    measured: dict[str, int] = {}
    for key in ("prompt_tokens", "completion_tokens", "total_tokens"):
        value = raw_usage.get(key)
        if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
            measured[key] = value
    return measured or None


def _call_identity(raw_call: object, call_index: int) -> tuple[str, str | None]:
    if isinstance(raw_call, Mapping):
        raw = raw_call.get("id")
        if isinstance(raw, str) and raw.strip():
            return raw.strip(), raw.strip()
    return f"call_{call_index}", None


def _idempotency_key(run_id: str, reusable_call_id: str | None) -> str:
    if reusable_call_id is not None:
        return f"{run_id}:{reusable_call_id}"
    return f"{run_id}:srv_{uuid4().hex}"


def _parse_error_response(
    response: httpx.Response, redactions: tuple[str, ...]
) -> tuple[str | None, str]:
    raw_text = redact_text(response.text, redactions)
    provider_code: str | None = None
    message = f"HTTP {response.status_code}: {raw_text[:300]}".strip()
    try:
        body = response.json()
    except ValueError:
        return provider_code, message
    if isinstance(body, Mapping):
        error = body.get("error")
        if isinstance(error, Mapping):
            raw_code = error.get("code")
            if isinstance(raw_code, (str, int)):
                provider_code = str(raw_code)
            raw_msg = error.get("message")
            if isinstance(raw_msg, str) and raw_msg.strip():
                message = (
                    f"HTTP {response.status_code}: "
                    f"{redact_text(raw_msg.strip(), redactions)}"
                )
    return provider_code, message


def _with_context(
    failure: ProviderFailure, config: RuntimeConfigSnapshot
) -> ProviderFailure:
    return replace(
        failure,
        message=with_provider_context(
            failure.message,
            provider=config.provider,
            provider_id=config.provider_profile_id,
            model_id=config.model_id,
            base_url=config.base_url,
        ),
    )


class _NativeSession:
    def __init__(self, *, run_id: str, target: Callable[[], None]) -> None:
        self.run_id = run_id
        self.cancelled = threading.Event()
        self.finished = threading.Event()
        self._client_lock = threading.Lock()
        self._active_client: httpx.Client | None = None
        self.thread = threading.Thread(
            target=target, name=f"native-run-{run_id}", daemon=True
        )

    @property
    def is_alive(self) -> bool:
        return not self.finished.is_set() and not self.cancelled.is_set()

    def set_client(self, client: httpx.Client | None) -> None:
        with self._client_lock:
            self._active_client = client

    def cancel(self) -> None:
        self.cancelled.set()
        with self._client_lock:
            client = self._active_client
        if client is not None:
            with contextlib.suppress(Exception):
                client.close()

    def join(self, timeout_seconds: float) -> None:
        self.thread.join(timeout=timeout_seconds)


class NativePythonRuntime:
    """``RuntimeAdapter`` calling an OpenAI-compatible chat completion endpoint."""

    kind = NATIVE_RUNTIME_KIND

    def __init__(
        self,
        *,
        providers: CredentialSource,
        catalog: ToolCatalog,
        context: ToolContext,
        http_client: Callable[..., httpx.Client] | None = None,
        clock: Callable[[], datetime] | None = None,
        dispatcher: ActionDispatcher | None = None,
        max_tool_rounds: int = MAX_TOOL_ROUNDS,
    ) -> None:
        self._providers = providers
        self._catalog = catalog
        self._context = context
        self._http_client = http_client or httpx.Client
        self._clock = clock or (lambda: datetime.now(UTC))
        self._dispatcher = dispatcher or _build_dispatcher(
            db_path=context.db_path, catalog=catalog
        )
        self._max_tool_rounds = max_tool_rounds
        self._lock = threading.Lock()
        self._sessions: dict[str, _NativeSession] = {}

    def start(
        self, request: RuntimeStartRequest, callbacks: RuntimeCallbacks
    ) -> RunHandle:
        secret = resolve_snapshot_credential(request.config, self._providers)
        redactions = (secret,) if secret else ()
        holder: list[_NativeSession] = []

        def worker() -> None:
            self._run_worker(
                holder[0], request, callbacks, secret, redactions
            )

        session = _NativeSession(run_id=request.run_id, target=worker)
        holder.append(session)
        with self._lock:
            self._sessions[request.run_id] = session
        session.thread.start()
        return RunHandle(
            run_id=request.run_id, kind=self.kind, native_id=f"native-{request.run_id}"
        )

    def cancel(self, handle: RunHandle, *, reason: str) -> None:
        _ = reason
        with self._lock:
            session = self._sessions.pop(handle.run_id, None)
        if session is not None:
            session.cancel()

    def close(self, handle: RunHandle, *, timeout_seconds: float) -> None:
        with self._lock:
            session = self._sessions.pop(handle.run_id, None)
        if session is None:
            return
        session.cancel()
        session.join(timeout_seconds)

    def is_alive(self, handle: RunHandle) -> bool:
        with self._lock:
            session = self._sessions.get(handle.run_id)
        return session is not None and session.is_alive

    def _finish_session(
        self,
        session: _NativeSession,
        callbacks: RuntimeCallbacks,
        outcome: RuntimeOutcome,
    ) -> None:
        with self._lock:
            self._sessions.pop(session.run_id, None)
        if session.cancelled.is_set() or session.finished.is_set():
            return
        session.finished.set()
        try:
            callbacks.on_finished(outcome)
        except Exception:
            logger.exception("on_finished failed for native run %s", session.run_id)

    def _run_worker(
        self,
        session: _NativeSession,
        request: RuntimeStartRequest,
        callbacks: RuntimeCallbacks,
        secret: str | None,
        redactions: tuple[str, ...],
    ) -> None:
        config = request.config
        url = f"{config.base_url.rstrip('/')}/chat/completions"
        headers = request_headers(
            config.base_url,
            session_id=request.conversation_id,
            session_fallback=f"{DEFAULT_SESSION_PREFIX}{request.run_id}",
            api_key=secret,
            keyless=secret is None,
        )
        policy = request.tool_policy
        include_artifacts = bool(
            policy is not None and GRANT_FREE_WRITE_TOOL in policy.allowed_tools
        )
        messages: list[dict[str, object]] = [
            {"role": "system",
             "content": build_system_prompt(include_artifacts=include_artifacts)},
            {"role": "user", "content": build_prompt(request)},
        ]
        tools_payload, tools_by_name = _tool_definitions(self._catalog, policy)
        tools_enabled = bool(tools_payload)

        def emit_text(text: str) -> None:
            if text:
                callbacks.on_event(
                    RuntimeEventDraft(type=EventType.TEXT_DELTA, payload={"text": text})
                )

        def settle_text(
            completion: dict[str, Any] | None,
            failure: ProviderFailure | None,
            *,
            allow_tokens: bool = True,
        ) -> None:
            if failure is not None:
                self._finish_session(
                    session, callbacks,
                    RuntimeOutcome(finish_reason=FinishReason.ERROR,
                                   **failure.outcome_kwargs()),
                )
                return
            assert completion is not None
            usage = completion["usage"]
            if usage is not None:
                callbacks.on_event(
                    RuntimeEventDraft(type=EventType.USAGE, payload=usage)
                )
            final_text = completion["text"].strip()
            reason = (
                FinishReason.MAX_TOKENS
                if allow_tokens
                and completion["finish_reason"] in {"length", "max_tokens"}
                else FinishReason.COMPLETED
            )
            self._finish_session(
                session, callbacks,
                RuntimeOutcome(finish_reason=reason, final_response=final_text),
            )

        try:
            with self._http_client(
                timeout=httpx.Timeout(float(config.timeout_seconds))
            ) as client:
                session.set_client(client)
                for _round in range(self._max_tool_rounds):
                    if session.cancelled.is_set():
                        return
                    completion, failure = self._stream_completion(
                        client, url, headers, request, messages,
                        tools_payload if tools_enabled else [], redactions,
                        session, emit_text,
                    )
                    if (
                        failure is not None and tools_enabled
                        and failure.http_status == 400
                    ):
                        tools_enabled = False
                        completion, failure = self._stream_completion(
                            client, url, headers, request, messages, [],
                            redactions, session, emit_text,
                        )
                    if session.cancelled.is_set():
                        return
                    if failure is not None:
                        settle_text(None, failure)
                        return
                    assert completion is not None
                    tool_calls = completion["tool_calls"]
                    if tool_calls and tools_enabled:
                        usage = completion["usage"]
                        if usage is not None:
                            callbacks.on_event(
                                RuntimeEventDraft(
                                    type=EventType.USAGE, payload=usage
                                )
                            )
                        messages.append({
                            "role": "assistant",
                            "content": completion["text"],
                            "tool_calls": [
                                {"id": call["id"], "type": "function",
                                 "function": {"name": call["name"],
                                              "arguments": call["arguments"]}}
                                for call in tool_calls
                            ],
                        })
                        for idx, call in enumerate(tool_calls, start=1):
                            if session.cancelled.is_set():
                                return
                            tool_msg, fatal = self._execute_tool_call(
                                call, idx, request, tools_by_name, callbacks,
                                session,
                            )
                            if fatal is not None:
                                self._finish_session(session, callbacks, fatal)
                                return
                            if tool_msg is None:
                                return
                            messages.append(tool_msg)
                        continue
                    settle_text(completion, None)
                    return
                completion, failure = self._stream_completion(
                    client, url, headers, request, messages, [], redactions,
                    session, emit_text,
                )
                if session.cancelled.is_set():
                    return
                settle_text(completion, failure, allow_tokens=False)
        except Exception as exc:
            if session.cancelled.is_set():
                return
            message = redact_text(redact_exception(exc, redactions), redactions)
            failure = _with_context(
                classify_provider_error(
                    message=message,
                    http_status=extract_http_status(message),
                    model_id=config.model_id,
                ),
                config,
            )
            self._finish_session(
                session, callbacks,
                RuntimeOutcome(
                    finish_reason=FinishReason.ERROR,
                    **failure.outcome_kwargs(),
                ),
            )
        finally:
            session.set_client(None)

    def _stream_completion(
        self,
        client: httpx.Client,
        url: str,
        headers: Mapping[str, str],
        request: RuntimeStartRequest,
        messages: Sequence[Mapping[str, object]],
        tools_payload: Sequence[Mapping[str, object]],
        redactions: tuple[str, ...],
        session: _NativeSession,
        emit_text: Callable[[str], None],
    ) -> tuple[dict[str, Any] | None, ProviderFailure | None]:
        config = request.config
        payload: dict[str, object] = {
            "model": config.model_id,
            "messages": list(messages),
            "stream": True,
        }
        if config.max_output_tokens:
            payload["max_tokens"] = int(config.max_output_tokens)
        if tools_payload:
            payload["tools"] = list(tools_payload)
        try:
            with client.stream(
                "POST", url, headers=dict(headers), json=payload
            ) as response:
                if response.status_code >= 400:
                    response.read()
                    provider_code, message = _parse_error_response(
                        response, redactions
                    )
                    failure = classify_provider_error(
                        provider_code=provider_code,
                        message=message,
                        http_status=response.status_code,
                        model_id=config.model_id,
                    )
                    return None, _with_context(failure, config)
                content_type = response.headers.get("content-type", "")
                if "text/event-stream" not in content_type:
                    return None, classify_provider_error(
                        message="模型端点没有返回事件流响应。"
                    )
                return self._read_event_stream(response, session, emit_text)
        except httpx.TimeoutException:
            return None, classify_provider_error(
                message="请求超时，请检查网络或适当调大超时设置。",
                http_status=408,
            )
        except httpx.RequestError as exc:
            message = redact_text(redact_exception(exc, redactions), redactions)
            return None, _with_context(
                classify_provider_error(
                    message=message,
                    http_status=extract_http_status(message),
                    model_id=config.model_id,
                ),
                config,
            )

    def _read_event_stream(
        self,
        response: httpx.Response,
        session: _NativeSession,
        emit_text: Callable[[str], None],
    ) -> tuple[dict[str, Any] | None, ProviderFailure | None]:
        text_parts: list[str] = []
        calls: dict[int, dict[str, str]] = {}
        finish_reason: str | None = None
        usage: dict[str, int] | None = None
        for line in response.iter_lines():
            if session.cancelled.is_set():
                return None, None
            if not line or not line.startswith("data:"):
                continue
            data = line[5:].strip()
            if not data or data == "[DONE]":
                break
            try:
                chunk = json.loads(data)
            except ValueError:
                continue
            if not isinstance(chunk, Mapping):
                continue
            usage = _usage_payload(chunk.get("usage")) or usage
            choices = chunk.get("choices")
            if not isinstance(choices, list) or not choices:
                continue
            first = choices[0]
            if not isinstance(first, Mapping):
                continue
            if isinstance(first.get("finish_reason"), str):
                finish_reason = first["finish_reason"]
            delta = first.get("delta")
            if not isinstance(delta, Mapping):
                continue
            content = delta.get("content")
            if isinstance(content, str) and content:
                text_parts.append(content)
                emit_text(content)
            raw_calls = delta.get("tool_calls")
            if isinstance(raw_calls, list):
                for position, raw in enumerate(raw_calls):
                    if not isinstance(raw, Mapping):
                        continue
                    index = raw.get("index")
                    slot = index if isinstance(index, int) else position
                    entry = calls.setdefault(
                        slot, {"id": "", "name": "", "arguments": ""}
                    )
                    raw_id = raw.get("id")
                    if isinstance(raw_id, str) and raw_id:
                        entry["id"] = raw_id
                    function = raw.get("function")
                    if isinstance(function, Mapping):
                        name = function.get("name")
                        if isinstance(name, str) and name:
                            entry["name"] += name
                        arguments = function.get("arguments")
                        if isinstance(arguments, str):
                            entry["arguments"] += arguments
        ordered = [calls[index] for index in sorted(calls)]
        return (
            {"text": "".join(text_parts), "tool_calls": ordered,
             "finish_reason": finish_reason, "usage": usage},
            None,
        )

    def _reject_tool_call(
        self,
        *,
        call_id: str,
        tool: str,
        error: str,
        callbacks: RuntimeCallbacks,
        detail: Mapping[str, object] | None = None,
    ) -> tuple[dict[str, object] | None, RuntimeOutcome | None]:
        err_payload: dict[str, object] = {"error": error}
        if detail is not None:
            err_payload["data"] = dict(detail)
        err_text = json.dumps(err_payload, ensure_ascii=False)
        callbacks.on_event(
            RuntimeEventDraft(
                type=EventType.TOOL_RESULT,
                payload={"callId": call_id, "tool": tool,
                         "ok": False, "result": err_text},
            )
        )
        return None, RuntimeOutcome(
            finish_reason=FinishReason.ERROR,
            error_code="TOOL_NOT_ALLOWED",
            error_message=(
                "the native runtime called a tool outside the run's"
                " authorized tool surface"
            ),
        )

    def _tool_error_result(
        self,
        *,
        call_id: str,
        tool: str,
        exc: Exception,
        callbacks: RuntimeCallbacks,
    ) -> tuple[dict[str, object] | None, RuntimeOutcome | None]:
        detail = getattr(exc, "detail", None)
        err_payload: dict[str, object] = {"error": str(exc)}
        if isinstance(detail, Mapping):
            err_payload["data"] = dict(detail)
        err_text = json.dumps(err_payload, ensure_ascii=False)
        callbacks.on_event(
            RuntimeEventDraft(
                type=EventType.TOOL_RESULT,
                payload={"callId": call_id, "tool": tool,
                         "ok": False, "result": err_text},
            )
        )
        return {"role": "tool", "tool_call_id": call_id,
                "content": err_text}, None

    def _execute_tool_call(
        self,
        raw_call: Mapping[str, str],
        call_index: int,
        request: RuntimeStartRequest,
        tools_by_name: Mapping[str, ToolSpec],
        callbacks: RuntimeCallbacks,
        session: _NativeSession,
    ) -> tuple[dict[str, object] | None, RuntimeOutcome | None]:
        call_id, reusable_call_id = _call_identity(raw_call, call_index)
        fn_name = str(raw_call.get("name") or "")
        raw_args = raw_call.get("arguments") or "{}"
        spec = tools_by_name.get(fn_name)
        if spec is None:
            return self._reject_tool_call(
                call_id=call_id,
                tool=fn_name,
                error=f"tool '{fn_name}' is not allowed",
                callbacks=callbacks,
            )
        try:
            if isinstance(raw_args, Mapping):
                arguments: dict[str, object] = dict(raw_args)
            elif isinstance(raw_args, str):
                parsed = json.loads(raw_args) if raw_args.strip() else {}
                if not isinstance(parsed, Mapping):
                    raise ValueError("tool arguments must be a JSON object")
                arguments = dict(parsed)
            else:
                raise ValueError("tool arguments must be a JSON object")
        except Exception as exc:
            return self._tool_error_result(
                call_id=call_id, tool=spec.name, exc=exc, callbacks=callbacks
            )
        policy = request.tool_policy
        if policy is None:
            return self._reject_tool_call(
                call_id=call_id,
                tool=spec.name,
                error="Tool call is outside this run's authorized scope.",
                callbacks=callbacks,
            )
        decision = policy.decision_for(spec.name, arguments=arguments)
        if not decision.allowed:
            return self._reject_tool_call(
                call_id=call_id,
                tool=spec.name,
                error="Tool call is outside this run's authorized scope.",
                detail={"reason": str(decision.reason), "tool": spec.name},
                callbacks=callbacks,
            )
        callbacks.on_event(
            RuntimeEventDraft(
                type=EventType.TOOL_PROPOSED,
                payload={"callId": call_id, "tool": spec.name,
                         "arguments": arguments},
            )
        )
        try:
            validate_tool_arguments(spec, arguments)
            idempotency_key = _idempotency_key(request.run_id, reusable_call_id)
            if spec.native_proposal:
                result = self._dispatcher.execute_live_proposal(
                    run_id=request.run_id,
                    tool_name=spec.name,
                    call_id=reusable_call_id or call_id,
                    idempotency_key=idempotency_key,
                    arguments=arguments,
                    policy=policy,
                    should_stop=session.cancelled.is_set,
                )
                if result is None:
                    return None, None
                rejected = result.payload.get("status") == "rejected"
                payload_text = _tool_result_text(spec, result)
                callbacks.on_event(
                    RuntimeEventDraft(
                        type=EventType.TOOL_RESULT,
                        payload={"callId": call_id, "tool": spec.name,
                                 "ok": not rejected,
                                 **({"status": "rejected"} if rejected else {}),
                                 "result": payload_text},
                    )
                )
                return {"role": "tool", "tool_call_id": call_id,
                        "content": payload_text}, None
            created_artifact = False
            if spec.name == GRANT_FREE_WRITE_TOOL:
                result = self._dispatcher.execute_artifact(
                    run_id=request.run_id,
                    call_id=reusable_call_id or call_id,
                    idempotency_key=idempotency_key,
                    arguments=arguments,
                    policy=policy,
                )
                created_artifact = True
            else:
                result = self._dispatcher.execute_read(
                    run_id=request.run_id,
                    tool_name=spec.name,
                    arguments=arguments,
                    policy=policy,
                )
            payload_text = _tool_result_text(spec, result)
            callbacks.on_event(
                RuntimeEventDraft(
                    type=EventType.TOOL_RESULT,
                    payload={"callId": call_id, "tool": spec.name,
                             "ok": True, "result": payload_text},
                )
            )
            if spec.on_commit is not None and not created_artifact:
                for event in spec.on_commit(result):
                    callbacks.on_event(
                        RuntimeEventDraft(
                            type=EventType(event.event_type),
                            payload=dict(event.payload),
                        )
                    )
            return {"role": "tool", "tool_call_id": call_id,
                    "content": payload_text}, None
        except Exception as exc:
            return self._tool_error_result(
                call_id=call_id, tool=spec.name, exc=exc, callbacks=callbacks
            )


def _tool_result_text(spec: ToolSpec, result: ToolResult) -> str:
    payload = {
        "tool": spec.name,
        "payload": dict(result.payload),
        "resourceIds": list(result.resource_ids),
        "revisions": dict(result.revisions),
    }
    return json.dumps(payload, ensure_ascii=False)


__all__ = ["MAX_TOOL_ROUNDS", "NativePythonRuntime"]
