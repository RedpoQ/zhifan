"""In-process OpenAI-compatible runtime adapter with native tool calling."""

from __future__ import annotations

import json
import logging
import threading
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence
from uuid import uuid4

import httpx

from app.services.agent.action_dispatcher import (
    DECISION_CANCELLED,
    DECISION_GONE,
    DECISION_REJECTED,
    ActionDispatcher,
    WriteCommand,
)
from app.services.agent.dsh_runtime import (
    ProviderFailure,
    classify_provider_error,
    extract_http_status,
    redact_text,
)
from app.services.agent.policy_snapshot import NATIVE_RUNTIME_KIND, ToolPolicySnapshot
from app.services.agent.prompt import build_prompt, build_system_prompt
from app.services.agent.run_credential_delivery import (
    CredentialSource,
    endpoint_label,
    resolve_snapshot_credential,
)
from app.services.agent.runtime_adapter import (
    TERMINAL_RUN_STATES,
    EventType,
    FinishReason,
    RunHandle,
    RunState,
    RuntimeCallbacks,
    RuntimeConfigSnapshot,
    RuntimeEventDraft,
    RuntimeOutcome,
    RuntimeStartRequest,
)
from app.services.agent.skills.activation import ACTIVATE_SKILL, activation_tool
from app.services.agent.tools import (
    ToolCatalog,
    ToolContext,
    ToolNotAllowed,
    ToolRisk,
    ToolSpec,
)
from app.services.agent.tools.artifacts import committed_result

logger = logging.getLogger(__name__)

#: Gateway hosts that route/cache per session and require an explicit session id.
#: OpenCode Go answers ``400 ... missing x-opencode-session`` without it, and the
#: error only shows up as a provider failure at the first real turn.
_SESSION_HEADER_HOSTS = ("opencode.ai",)


def product_user_agent() -> str:
    """Identify this client, never a bare SDK/library name.

    OpenCode Go's terms ask clients to identify themselves so traffic can be
    told apart from generic SDK abuse; a default ``python-httpx/x.y`` string is
    exactly what they ask clients not to send.
    """

    try:
        from app.version import get_version

        version = get_version()["version"]
    except Exception:  # noqa: BLE001 - a missing manifest must not block a run
        version = "unknown"
    return f"zhifan-desktop/{version}"


def request_headers(
    *,
    base_url: str,
    secret: str | None,
    conversation_id: str | None,
) -> dict[str, str]:
    """Headers for one chat-completions call.

    The session header is scoped to hosts that document it: sending an unknown
    ``x-opencode-*`` header to an unrelated gateway is noise a strict proxy can
    reject, so it is not added globally.
    """

    headers: dict[str, str] = {
        "Content-Type": "application/json",
        "User-Agent": product_user_agent(),
    }
    if secret:
        headers["Authorization"] = f"Bearer {secret}"
    host = httpx.URL(base_url).host or ""
    if conversation_id and any(
        host == allowed or host.endswith(f".{allowed}") for allowed in _SESSION_HEADER_HOSTS
    ):
        headers["x-opencode-session"] = conversation_id
    return headers

MAX_TOOL_ROUNDS = 4
_ARTIFACT_ENVELOPE_KEYS = frozenset({"id", "component", "props"})

def _is_dispatched_write(spec: ToolSpec) -> bool:
    """Whether this tool's effect must be committed by the execution owner.

    One declaration drives it: the tool says its handler writes through the
    dispatch transaction (``ToolSpec.joins_dispatch_transaction``). Such a WRITE
    tool cannot be called directly, because its row would then commit in a
    transaction of its own - without the receipt and the announced event that
    make a retry answerable and a replay harmless. Every other tool keeps the
    direct call it has today: this slice does not change their grant rule or
    their own-connection contract.
    """

    return spec.risk is ToolRisk.WRITE and spec.joins_dispatch_transaction


def _call_identity(raw_call: object, call_index: int) -> tuple[str, str | None]:
    """Return ``(wire call id, reusable identity or None)`` for one tool call.

    The provider's ``id`` is the only reusable identity a retried call carries:
    a replayed assistant message or a duplicated ``tool_calls`` entry repeats it,
    so ``(run, id)`` names the same logical request. The per-round index is not
    an identity - ``call_0`` appears in every round, and using it as a dedupe key
    would collapse two deliberate calls into one card - so it is used for the
    wire reply only, and ``None`` says honestly that this call has no reusable
    identity to dedupe on.
    """

    if isinstance(raw_call, Mapping):
        raw = raw_call.get("id")
        if isinstance(raw, str) and raw.strip():
            return raw.strip(), raw.strip()
    return f"call_{call_index}", None


def _idempotency_key(run_id: str, reusable_call_id: str | None) -> str:
    """The dispatch key for one tool call: ``(run, call identity)``.

    A reusable identity is the provider's call id, so a replayed message or a
    duplicated ``tool_calls`` entry resolves to the receipt it already wrote. When
    the provider sent no id, the honest fallback is a *unique* server-side
    identity: the write is still recorded and constrained by the run, but it
    claims no dedupe it cannot support. Minting a stable-looking stand-in would
    silently merge two deliberate calls.
    """

    if reusable_call_id is not None:
        return f"{run_id}:{reusable_call_id}"
    return f"{run_id}:srv_{uuid4().hex}"


def _build_dispatcher(*, db_path: Path | str, catalog: ToolCatalog) -> ActionDispatcher:
    """The minimal execution owner for a directly constructed runtime.

    The app's composition root passes its own dispatcher (``runtime_assembly``),
    so this is only the fallback for embedding the adapter without one (tests,
    a future stdio host). It composes the same store adapter and the same
    services the app uses rather than re-implementing a dispatch; the imports
    stay local so ``services/agent`` does not gain a module-level dependency on
    the SQLite adapter.
    """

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

#: Slider defaults for a missing/invalid ``step``. The catalog requires a
#: positive step; 100 divisions of the range is a predictable, readable default
#: that stays inside the catalog's own bounds.
_SLIDER_DEFAULT_DIVISIONS = 100
_SLIDER_MIN_STEP = 0.001
_SLIDER_MAX_STEP = 1_000_000.0


def _is_number(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _adopt_legacy_field(
    props: dict[str, object], canonical: str, legacy: str
) -> None:
    """Move a legacy prop to its canonical name; canonical always wins.

    When both names are present the canonical value is kept and the legacy key
    is removed, so the frontend validator never sees an unknown prop alias.
    """

    if canonical in props and props[canonical] is not None:
        props.pop(legacy, None)
        return
    if legacy in props:
        props[canonical] = props.pop(legacy)
    else:
        props.pop(legacy, None)


def _default_slider_step(minimum: object, maximum: object) -> float:
    if _is_number(minimum) and _is_number(maximum):
        span = float(maximum) - float(minimum)
        if span > 0:
            return min(_SLIDER_MAX_STEP, max(_SLIDER_MIN_STEP, span / _SLIDER_DEFAULT_DIVISIONS))
    return 1.0


def _canonical_component_props(
    component: str, props: Mapping[str, object]
) -> dict[str, object]:
    """Translate the legacy prompt field names into the v1 catalog contract."""

    canonical = dict(props)
    if component == "comparison":
        _adopt_legacy_field(canonical, "leftLabel", "leftTitle")
        _adopt_legacy_field(canonical, "rightLabel", "rightTitle")
    elif component == "hint":
        _adopt_legacy_field(canonical, "summary", "title")
        _adopt_legacy_field(canonical, "body", "text")
    elif component == "slider":
        _adopt_legacy_field(canonical, "value", "initialValue")
        # ``title`` was a legacy stand-in for the required label: canonical
        # ``label`` wins, and ``title`` is only used when no label was sent.
        _adopt_legacy_field(canonical, "label", "title")
        step = canonical.get("step")
        if not (_is_number(step) and float(step) > 0):
            canonical["step"] = _default_slider_step(
                canonical.get("min"), canonical.get("max")
            )
    return canonical


def _normalize_artifact_arguments(arguments: Mapping[str, object]) -> dict[str, object]:
    """Ensure ``blocks`` items carry ``id``/``props`` and v1 catalog fields.

    Older prompts told the model to use ``leftTitle``/``rightTitle``, a hint's
    ``title``/``text`` and a slider's ``initialValue`` with an optional ``step``.
    The runtime keeps those runs usable by translating them, preferring the
    canonical field when both are present.
    """

    normalized = dict(arguments)
    raw_blocks = normalized.get("blocks")
    if not isinstance(raw_blocks, list):
        return normalized
    blocks: list[object] = []
    for index, entry in enumerate(raw_blocks, start=1):
        if not isinstance(entry, Mapping):
            blocks.append(entry)
            continue
        item = dict(entry)
        if not isinstance(item.get("id"), str) or not str(item.get("id")).strip():
            item["id"] = f"el_{index}"
        raw_props = item.get("props")
        if isinstance(raw_props, Mapping):
            props = dict(raw_props)
        else:
            props = {
                key: value
                for key, value in item.items()
                if key not in _ARTIFACT_ENVELOPE_KEYS
            }
        component = item.get("component")
        if isinstance(component, str):
            props = _canonical_component_props(component, props)
        item = {
            "id": item["id"],
            "component": component,
            "props": props,
        }
        blocks.append(item)
    normalized["blocks"] = blocks
    return normalized


def _tool_definitions(
    catalog: ToolCatalog, policy: ToolPolicySnapshot | None, skill_tool: ToolSpec | None = None,
) -> tuple[list[dict[str, object]], dict[str, ToolSpec]]:
    if policy is None or policy.runtime_kind != NATIVE_RUNTIME_KIND:
        return [], {}
    definitions: list[dict[str, object]] = []
    by_wire_name: dict[str, ToolSpec] = {}
    specs = catalog.all() + ((skill_tool,) if skill_tool is not None else ())
    for spec in specs:
        if spec is not skill_tool and (spec.name not in policy.allowed_tools or not spec.available):
            continue
        if (
            spec.risk is not ToolRisk.READ
            and spec.name != "artifact.create"
            and not spec.native_proposal
        ):
            # A native proposal tool is offered so the model can *ask*; its
            # handler still never runs until the user confirms.
            continue
        wire_name = spec.name.replace(".", "_")
        by_wire_name[wire_name] = spec
        by_wire_name[spec.name] = spec
        definitions.append(
            {
                "type": "function",
                "function": {
                    "name": wire_name,
                    "description": spec.description,
                    "parameters": dict(spec.input_schema),
                },
            }
        )
    return definitions, by_wire_name


def _usage_payload(raw_usage: object) -> dict[str, int] | None:
    if not isinstance(raw_usage, Mapping):
        return None
    measured: dict[str, int] = {}
    for key in ("prompt_tokens", "completion_tokens", "total_tokens"):
        value = raw_usage.get(key)
        if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
            measured[key] = value
    return measured or None


def failure_context(config: RuntimeConfigSnapshot) -> str:
    """Which provider/model/endpoint a failed call was aimed at.

    Appended to a user-visible failure message so "HTTP 401: Invalid API Key"
    becomes answerable: the user can tell *which* configuration to look at. Only
    the endpoint's host/port/path is used - never the credential, never a query
    string or fragment (see :func:`endpoint_label`).
    """

    provider = (config.provider or "").strip()
    if provider and provider != config.provider_profile_id:
        who = f"{provider}/{config.provider_profile_id}"
    else:
        who = config.provider_profile_id
    return (
        f"provider={who}, model={config.model_id}, "
        f"endpoint={endpoint_label(config.base_url)}"
    )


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
                message = f"HTTP {response.status_code}: {redact_text(raw_msg.strip(), redactions)}"
    return provider_code, message


def _with_context(
    failure: ProviderFailure, config: RuntimeConfigSnapshot
) -> ProviderFailure:
    """Append which call failed, after classification has read the raw text.

    Order matters: :func:`classify_provider_error` decides by what the provider
    itself said, so the added context (which contains the model id) must not be
    part of its input - otherwise every failure would look like it names a model.
    """

    if not failure.message:
        return replace(failure, message=failure_context(config))
    return replace(failure, message=f"{failure.message} [{failure_context(config)}]")


class _NativeSession:
    def __init__(
        self,
        *,
        run_id: str,
        target: Callable[[], None],
    ) -> None:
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
            try:
                client.close()
            except Exception:  # noqa: BLE001 - best-effort abort
                pass

    def join(self, timeout_seconds: float) -> None:
        self.thread.join(timeout=timeout_seconds)


class NativeOpenAIRuntime:
    """``RuntimeAdapter`` calling an OpenAI-compatible ``/chat/completions`` endpoint."""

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
    ) -> None:
        self._providers = providers
        self._catalog = catalog
        self._context = context
        self._http_client = http_client or httpx.Client
        self._clock = clock or (lambda: datetime.now(UTC))
        self._dispatcher = dispatcher or _build_dispatcher(
            db_path=context.db_path, catalog=catalog
        )
        self._lock = threading.Lock()
        self._sessions: dict[str, _NativeSession] = {}

    def start(
        self, request: RuntimeStartRequest, callbacks: RuntimeCallbacks
    ) -> RunHandle:
        secret = resolve_snapshot_credential(request.config, self._providers)
        redactions = (secret,) if secret else ()

        session_holder: list[_NativeSession] = []

        def _worker() -> None:
            self._run_worker(
                session=session_holder[0],
                request=request,
                callbacks=callbacks,
                secret=secret,
                redactions=redactions,
            )

        session = _NativeSession(run_id=request.run_id, target=_worker)
        session_holder.append(session)
        with self._lock:
            self._sessions[request.run_id] = session
        session.thread.start()
        return RunHandle(
            run_id=request.run_id,
            kind=self.kind,
            native_id=f"native-{request.run_id}",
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
        except Exception:  # noqa: BLE001 - worker must never leak
            logger.exception("on_finished failed for native run %s", session.run_id)

    def _run_worker(
        self,
        *,
        session: _NativeSession,
        request: RuntimeStartRequest,
        callbacks: RuntimeCallbacks,
        secret: str | None,
        redactions: tuple[str, ...],
    ) -> None:
        url = f"{request.config.base_url.rstrip('/')}/chat/completions"
        headers = request_headers(
            base_url=request.config.base_url,
            secret=secret,
            conversation_id=request.conversation_id,
        )

        base_system = build_system_prompt(request)
        messages: list[dict[str, object]] = [
            {"role": "system", "content": base_system},
            {"role": "user", "content": build_prompt(request)},
        ]

        def activate(body: str) -> None:
            messages[0]["content"] = f"{base_system}\n\n{body}"

        skill_tool = activation_tool(request.context.get("teaching"), activate=activate)
        tools_payload, tools_by_name = _tool_definitions(
            self._catalog, request.tool_policy, skill_tool,
        )
        tools_enabled = bool(tools_payload)
        emitted_artifact = False

        try:
            with self._http_client(
                timeout=httpx.Timeout(float(request.config.timeout_seconds))
            ) as client:
                session.set_client(client)
                for _round in range(MAX_TOOL_ROUNDS):
                    if session.cancelled.is_set():
                        return
                    data, failure = self._post_completion(
                        client=client,
                        url=url,
                        headers=headers,
                        request=request,
                        messages=messages,
                        tools_payload=tools_payload if tools_enabled else [],
                        redactions=redactions,
                    )
                    if failure is not None and tools_enabled and failure.http_status == 400:
                        # Some OpenAI-compatible gateways/models reject tool schemas with 400.
                        tools_enabled = False
                        data, failure = self._post_completion(
                            client=client,
                            url=url,
                            headers=headers,
                            request=request,
                            messages=messages,
                            tools_payload=[],
                            redactions=redactions,
                        )
                    if session.cancelled.is_set():
                        return
                    if failure is not None:
                        self._finish_session(
                            session,
                            callbacks,
                            RuntimeOutcome(
                                finish_reason=FinishReason.ERROR,
                                **failure.outcome_kwargs(),  # type: ignore[arg-type]
                            ),
                        )
                        return
                    assert data is not None
                    usage = _usage_payload(data.get("usage"))
                    if usage is not None:
                        callbacks.on_event(
                            RuntimeEventDraft(type=EventType.USAGE, payload=usage)
                        )
                    message = self._extract_message(data)
                    if message is None:
                        self._finish_session(
                            session,
                            callbacks,
                            RuntimeOutcome(
                                finish_reason=FinishReason.ERROR,
                                error_code="PROVIDER_UNAVAILABLE",
                                error_message="模型返回的响应缺少 choices/message 字段。",
                            ),
                        )
                        return

                    tool_calls = message.get("tool_calls")
                    if isinstance(tool_calls, list) and tool_calls and tools_enabled:
                        messages.append(
                            {
                                "role": "assistant",
                                "content": message.get("content") or "",
                                "tool_calls": tool_calls,
                            }
                        )
                        for idx, raw_call in enumerate(tool_calls, start=1):
                            if session.cancelled.is_set():
                                return
                            tool_msg, created_artifact = self._execute_tool_call(
                                raw_call=raw_call,
                                call_index=idx,
                                request=request,
                                tools_by_name=tools_by_name,
                                callbacks=callbacks,
                                session=session,
                            )
                            if tool_msg is None:
                                # The run was terminated while a proposal waited
                                # for its decision: there is no result to send
                                # the model and no next turn to start.
                                return
                            if created_artifact:
                                emitted_artifact = True
                            messages.append(tool_msg)
                        continue

                    final_text = str(message.get("content") or "").strip()
                    if not final_text and emitted_artifact:
                        final_text = (
                            "已在中央工作区打开交互学习卡片。请在卡片中完成操作或作答，"
                            "提交后我会结合你的表现继续分析。"
                        )
                    if final_text:
                        callbacks.on_event(
                            RuntimeEventDraft(
                                type=EventType.TEXT_DELTA,
                                payload={"text": final_text},
                            )
                        )
                    self._finish_session(
                        session,
                        callbacks,
                        RuntimeOutcome(
                            finish_reason=FinishReason.COMPLETED,
                            final_response=final_text,
                        ),
                    )
                    return

                # Exhausted tool rounds: request a final summary without tools.
                data, failure = self._post_completion(
                    client=client,
                    url=url,
                    headers=headers,
                    request=request,
                    messages=messages,
                    tools_payload=[],
                    redactions=redactions,
                )
                if session.cancelled.is_set():
                    return
                if failure is not None:
                    if emitted_artifact:
                        fallback = "已在中央工作区打开交互学习卡片。请完成作答后继续。"
                        callbacks.on_event(
                            RuntimeEventDraft(
                                type=EventType.TEXT_DELTA,
                                payload={"text": fallback},
                            )
                        )
                        self._finish_session(
                            session,
                            callbacks,
                            RuntimeOutcome(
                                finish_reason=FinishReason.COMPLETED,
                                final_response=fallback,
                            ),
                        )
                        return
                    self._finish_session(
                        session,
                        callbacks,
                        RuntimeOutcome(
                            finish_reason=FinishReason.ERROR,
                            **failure.outcome_kwargs(),  # type: ignore[arg-type]
                        ),
                    )
                    return
                assert data is not None
                usage = _usage_payload(data.get("usage"))
                if usage is not None:
                    callbacks.on_event(
                        RuntimeEventDraft(type=EventType.USAGE, payload=usage)
                    )
                message = self._extract_message(data) or {}
                final_text = str(message.get("content") or "").strip()
                if not final_text and emitted_artifact:
                    final_text = "已在中央工作区打开交互学习卡片。请完成作答后继续。"
                if final_text:
                    callbacks.on_event(
                        RuntimeEventDraft(
                            type=EventType.TEXT_DELTA,
                            payload={"text": final_text},
                        )
                    )
                self._finish_session(
                    session,
                    callbacks,
                    RuntimeOutcome(
                        finish_reason=FinishReason.COMPLETED,
                        final_response=final_text,
                    ),
                )
        except Exception as exc:  # noqa: BLE001 - worker must settle the run
            if session.cancelled.is_set():
                return
            message = redact_text(f"{type(exc).__name__}: {exc}", redactions)
            failure = classify_provider_error(
                message=message,
                http_status=extract_http_status(message),
                model_id=request.config.model_id,
            )
            self._finish_session(
                session,
                callbacks,
                RuntimeOutcome(
                    finish_reason=FinishReason.ERROR,
                    **failure.outcome_kwargs(),  # type: ignore[arg-type]
                ),
            )
        finally:
            session.set_client(None)

    def _post_completion(
        self,
        *,
        client: httpx.Client,
        url: str,
        headers: Mapping[str, str],
        request: RuntimeStartRequest,
        messages: Sequence[Mapping[str, object]],
        tools_payload: Sequence[Mapping[str, object]],
        redactions: tuple[str, ...],
    ) -> tuple[dict[str, Any] | None, Any]:
        payload: dict[str, object] = {
            "model": request.config.model_id,
            "messages": list(messages),
            "stream": False,
        }
        if request.config.max_output_tokens:
            payload["max_tokens"] = int(request.config.max_output_tokens)
        if tools_payload:
            payload["tools"] = list(tools_payload)
        try:
            response = client.post(url, headers=dict(headers), json=payload)
        except httpx.TimeoutException:
            return None, classify_provider_error(
                message="请求超时，请检查网络或适当调大超时设置。",
                http_status=408,
            )
        except httpx.RequestError as exc:
            message = redact_text(f"{type(exc).__name__}: {exc}", redactions)
            return None, classify_provider_error(
                message=message,
                http_status=extract_http_status(message),
            )

        if response.status_code >= 400:
            provider_code, message = _parse_error_response(response, redactions)
            failure = classify_provider_error(
                provider_code=provider_code,
                message=message,
                http_status=response.status_code,
                model_id=request.config.model_id,
            )
            return None, _with_context(failure, request.config)

        try:
            data = response.json()
        except ValueError as exc:
            return None, classify_provider_error(
                message=f"模型返回了非 JSON 响应：{exc}"
            )
        if not isinstance(data, dict):
            return None, classify_provider_error(message="模型返回格式无效。")
        return data, None

    def _extract_message(self, data: Mapping[str, Any]) -> Mapping[str, Any] | None:
        choices = data.get("choices")
        if not isinstance(choices, list) or not choices:
            return None
        first = choices[0]
        if not isinstance(first, Mapping):
            return None
        message = first.get("message")
        return message if isinstance(message, Mapping) else None

    def _execute_tool_call(
        self,
        *,
        raw_call: object,
        call_index: int,
        request: RuntimeStartRequest,
        tools_by_name: Mapping[str, ToolSpec],
        callbacks: RuntimeCallbacks,
        session: "_NativeSession",
    ) -> tuple[dict[str, object] | None, bool]:
        if not isinstance(raw_call, Mapping):
            return {
                "role": "tool",
                "tool_call_id": f"call_{call_index}",
                "content": json.dumps({"error": "invalid tool_call object"}, ensure_ascii=False),
            }, False

        call_id, reusable_call_id = _call_identity(raw_call, call_index)
        fn = raw_call.get("function")
        fn_name = str(fn.get("name") or "") if isinstance(fn, Mapping) else ""
        raw_args = fn.get("arguments") if isinstance(fn, Mapping) else {}
        spec = tools_by_name.get(fn_name)
        if spec is None:
            result_json = json.dumps(
                {"error": f"tool '{fn_name}' is not allowed"}, ensure_ascii=False
            )
            callbacks.on_event(
                RuntimeEventDraft(
                    type=EventType.TOOL_RESULT,
                    payload={
                        "callId": call_id,
                        "tool": fn_name,
                        "ok": False,
                        "result": result_json,
                    },
                )
            )
            return {
                "role": "tool",
                "tool_call_id": call_id,
                "content": result_json,
            }, False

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

            policy = request.tool_policy
            if policy is None or (
                spec.name != ACTIVATE_SKILL
                and not policy.decision_for(spec.name, arguments=arguments).allowed
            ):
                raise ToolNotAllowed("Tool call is outside this run's authorized scope.")

            if spec.name == "artifact.create":
                arguments = _normalize_artifact_arguments(arguments)

            idempotency_key = _idempotency_key(request.run_id, reusable_call_id)
            if spec.native_proposal:
                # Only a proposal: nothing is written until the user confirms,
                # and the model does not continue before the real result.
                return (
                    self._propose_native_write(
                        request=request,
                        spec=spec,
                        call_id=call_id,
                        reusable_call_id=reusable_call_id,
                        idempotency_key=idempotency_key,
                        arguments=arguments,
                        callbacks=callbacks,
                        session=session,
                    ),
                    False,
                )
            context = ToolContext(
                db_path=self._context.db_path,
                run_id=request.run_id,
                idempotency_key=idempotency_key,
                authorized_material=policy.authorized_material,
            )
            created_artifact = False
            if _is_dispatched_write(spec):
                # The execution owner commits the row, the receipt and the
                # ``artifact_ready`` event together, and replays the recorded
                # result on a retry instead of writing and announcing again. The
                # event it announces is *not* re-emitted below: the dispatcher
                # already appended it in that transaction.
                result = self._dispatch_write_tool(
                    request=request,
                    spec=spec,
                    call_id=call_id,
                    reusable_call_id=reusable_call_id,
                    idempotency_key=idempotency_key,
                    context=context,
                    arguments=arguments,
                )
                created_artifact = True
            else:
                assert spec.handler is not None
                result = spec.handler(context, arguments)
            payload_text = json.dumps(dict(result.payload), ensure_ascii=False)
            callbacks.on_event(
                RuntimeEventDraft(
                    type=EventType.TOOL_RESULT,
                    payload={
                        "callId": call_id,
                        "tool": spec.name,
                        "ok": True,
                        "result": payload_text,
                    },
                )
            )
            if not _is_dispatched_write(spec) and spec.on_commit is not None:
                for event in spec.on_commit(result):
                    callbacks.on_event(
                        RuntimeEventDraft(
                            type=EventType(event.event_type),
                            payload=dict(event.payload),
                        )
                    )
                    if event.event_type == EventType.ARTIFACT_READY:
                        created_artifact = True
            return {
                "role": "tool",
                "tool_call_id": call_id,
                "content": payload_text,
            }, created_artifact
        except Exception as exc:  # noqa: BLE001 - report tool error back to model
            err_text = json.dumps({"error": str(exc)}, ensure_ascii=False)
            callbacks.on_event(
                RuntimeEventDraft(
                    type=EventType.TOOL_RESULT,
                    payload={
                        "callId": call_id,
                        "tool": spec.name,
                        "ok": False,
                        "result": err_text,
                    },
                )
            )
            return {
                "role": "tool",
                "tool_call_id": call_id,
                "content": err_text,
            }, False

    def _propose_native_write(
        self,
        *,
        request: RuntimeStartRequest,
        spec: ToolSpec,
        call_id: str,
        reusable_call_id: str | None,
        idempotency_key: str,
        arguments: Mapping[str, object],
        callbacks: RuntimeCallbacks,
        session: "_NativeSession",
    ) -> dict[str, object] | None:
        """Record a proposal, wait for the decision, then execute once.

        The validated command lives only in this worker's memory: the request
        thread that confirms never holds it, so it cannot recompose and run a
        different command. Execution happens in the transaction that re-checks
        the confirmed action, and only its committed result is sent back to the
        model. A rejection is a real result too (the model is told the user
        declined); a terminated run returns ``None`` so no next turn starts.

        The run's own state owner is used for the wait: ``running`` ->
        ``awaiting_confirmation`` while this worker really waits, then back to
        ``running`` only after the decision was handled. That is the state the UI
        reads, not an inference from a tool event.
        """

        plan = (
            spec.proposal_plan(arguments, request.context)
            if spec.proposal_plan is not None
            else None
        )
        if plan is None:
            raise ToolNotAllowed(
                f"{spec.name} has no proposal plan",
                detail={"reason": "invalid_arguments", "tool": spec.name},
            )
        command = WriteCommand(
            command_id=reusable_call_id or call_id,
            idempotency_key=idempotency_key,
            payload=plan.payload,
            target=plan.target,
        )
        record = self._dispatcher.propose(
            run_id=request.run_id, tool_name=spec.name, command=command
        )
        waiting = self._dispatcher.enter_native_wait(request.run_id)
        if str(waiting.state) != str(RunState.AWAITING_CONFIRMATION):
            # Cancelled (or otherwise settled) before the wait began: there is
            # nothing for a user to decide and no next model turn.
            return None
        decision = self._dispatcher.await_decision(
            record.id, should_stop=session.cancelled.is_set
        )
        if decision in (DECISION_CANCELLED, DECISION_GONE):
            return None
        if decision == DECISION_REJECTED:
            if not self._resume_after_wait(request.run_id):
                return None
            payload_text = json.dumps(
                {"status": "rejected", "actionId": record.id, "tool": spec.name},
                ensure_ascii=False,
            )
            callbacks.on_event(
                RuntimeEventDraft(
                    type=EventType.TOOL_RESULT,
                    payload={
                        "callId": call_id,
                        "tool": spec.name,
                        "ok": False,
                        "status": "rejected",
                        "result": payload_text,
                    },
                )
            )
            return {"role": "tool", "tool_call_id": call_id, "content": payload_text}
        try:
            result = self._dispatcher.complete_native_proposal(
                record.id,
                run_id=request.run_id,
                tool_name=spec.name,
                command=command,
            )
        except Exception:
            # Leave the wait state before handing the failure to the model; if a
            # cancel won instead, the run is terminal and the worker stops.
            if not self._resume_after_wait(request.run_id):
                return None
            raise
        if not self._resume_after_wait(request.run_id):
            return None
        payload_text = json.dumps(dict(result.payload), ensure_ascii=False)
        callbacks.on_event(
            RuntimeEventDraft(
                type=EventType.TOOL_RESULT,
                payload={
                    "callId": call_id,
                    "tool": spec.name,
                    "ok": True,
                    "result": payload_text,
                },
            )
        )
        return {"role": "tool", "tool_call_id": call_id, "content": payload_text}

    def _resume_after_wait(self, run_id: str) -> bool:
        """Return to ``running`` through the owner; False when the run is over."""

        record = self._dispatcher.leave_native_wait(run_id)
        return str(record.state) not in TERMINAL_RUN_STATES

    def _dispatch_write_tool(
        self,
        *,
        request: RuntimeStartRequest,
        spec: ToolSpec,
        call_id: str,
        reusable_call_id: str | None,
        idempotency_key: str,
        context: ToolContext,
        arguments: Mapping[str, object],
    ) -> ToolResult:
        """Apply one write through the execution owner and report what it stored.

        The result is read back from the committed artifact instead of being
        rebuilt from the arguments, so a replayed call and the call that wrote
        answer the model with the same - stored - card.
        """

        write = self._dispatcher.dispatch(
            run_id=request.run_id,
            tool_name=spec.name,
            command=WriteCommand(
                command_id=reusable_call_id or call_id,
                idempotency_key=idempotency_key,
                payload=arguments,
            ),
            # The run's own frozen snapshot, handed to the runtime in the start
            # request: the dispatcher must judge this call by what this run was
            # authorized to do, not by a second policy read it cannot see.
            policy=request.tool_policy,
        )
        if not write.resource_ids:
            # Unreachable through ``artifact.create`` (the tool refuses to return
            # without an id); refusing beats announcing nothing to the model.
            raise ToolNotAllowed(
                f"{spec.name} reported no stored resource",
                detail={"reason": "invalid_arguments", "tool": spec.name},
            )
        return committed_result(context, write.resource_ids[0])


__all__ = ["MAX_TOOL_ROUNDS", "NativeOpenAIRuntime"]
