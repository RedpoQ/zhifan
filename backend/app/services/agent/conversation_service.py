"""Conversations and their message log.

Messages are durable facts about what was said; they are not learning evidence
and deleting a conversation never touches notes, activities or review history.
Reads are paged by a monotonic per-conversation ``seq`` so a client can resume
after a restart without a cursor that depends on wall-clock time.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import uuid4

from app.services.agent.agent_store import (
    AgentStore,
    ConversationRecord,
    MessageRecord,
)
from app.services.agent.coach_review import practice_suggestion_ref, recommendation_ref
from app.services.agent.run_service import AgentError
from app.services.agent.runtime_adapter import EventType

MAX_MESSAGE_PAGE = 200
DEFAULT_MESSAGE_PAGE = 50
_ROLES = frozenset({"user", "assistant", "system", "tool"})

#: Prompt history budget. Not a token window: this adapter has no measured
#: context limit for the routed model, so the bound is stated in messages and
#: characters and the prompt says how many older messages were dropped. A run
#: that needs more than this has to continue in a new conversation instead of
#: silently sending an unbounded transcript.
MAX_PROMPT_HISTORY_MESSAGES = 20
MAX_PROMPT_HISTORY_CHARS = 6_000
#: A message is cut only when at least this much budget is left; below it the
#: whole message is dropped and counted as omitted (a 3-character fragment is
#: not history).
MIN_PARTIAL_MESSAGE_CHARS = 200
TRUNCATION_MARK = "…（本条已截断）"

#: An assistant message written for a run that did not complete. The marker keeps
#: an interrupted answer from reading as a finished one in the next prompt.
INCOMPLETE_STATE_MARKERS: Mapping[str, str] = {
    "cancelled": "（这条回复在生成中被用户取消，内容不完整）",
    "interrupted": "（这条回复因运行中断而没有完成，内容不完整）",
    "failed": "（这条回复没有生成成功，内容不完整）",
}
UNKNOWN_STATE_MARKER = "（这条回复的完成状态未知）"

#: Roles that may appear in a prompt transcript. ``system``/``tool`` rows are
#: durable facts about a run, not something the model said or was asked, so they
#: are never re-sent as if they were conversation.
PROMPT_HISTORY_ROLES = frozenset({"user", "assistant"})


class ConversationNotFound(AgentError):
    code = "RESOURCE_NOT_FOUND"


@dataclass(frozen=True, slots=True)
class PromptHistory:
    """The bounded, ordered tail of a conversation, ready for a prompt.

    ``omitted`` is how many durable messages did not fit; the prompt states it,
    so a truncated transcript is visible to the model **and** to the user (the
    same numbers are returned in the run response). ``messages`` are plain
    ``{role, content}`` dicts in ascending ``seq`` order — the same roles the
    user saw, never rewritten. Trimming happens per **turn** (a user message plus
    the assistant replies that belong to it), so a transcript can never start
    with an orphaned assistant fragment.
    """

    messages: tuple[dict[str, str], ...] = ()
    omitted: int = 0
    truncated: bool = False
    has_older: bool = False

    def __bool__(self) -> bool:
        return bool(self.messages)

    def to_wire(self) -> dict[str, object]:
        return {
            "messages": len(self.messages),
            "omitted": self.omitted,
            "hasOlder": self.has_older,
            "truncated": self.truncated,
        }


@dataclass(frozen=True, slots=True)
class MessagePage:
    messages: tuple[MessageRecord, ...]
    next_cursor: int
    has_more: bool

    def to_wire(self) -> dict[str, object]:
        return {
            "messages": [
                {
                    "id": message.id,
                    "conversationId": message.conversation_id,
                    "seq": message.seq,
                    "role": message.role,
                    "content": message.content,
                    "refs": [dict(ref) for ref in message.refs],
                    "createdAt": message.created_at.isoformat()
                    if message.created_at
                    else None,
                }
                for message in self.messages
            ],
            "nextCursor": self.next_cursor,
            "hasMore": self.has_more,
        }


class ConversationService:
    def __init__(
        self,
        store: AgentStore,
        *,
        clock: Callable[[], datetime] | None = None,
        id_factory: Callable[[], str] | None = None,
    ) -> None:
        self._store = store
        self._clock = clock or (lambda: datetime.now(UTC))
        self._new_id = id_factory or (lambda: f"conv_{uuid4().hex}")

    def create(self, *, title: str = "", conversation_id: str | None = None) -> ConversationRecord:
        now = self._clock()
        return self._store.create_conversation(
            ConversationRecord(
                id=conversation_id or self._new_id(),
                title=title.strip(),
                created_at=now,
                updated_at=now,
            )
        )

    def get(self, conversation_id: str) -> ConversationRecord:
        record = self._store.get_conversation(conversation_id)
        if record is None:
            raise ConversationNotFound(f"conversation {conversation_id} does not exist")
        return record

    def append(
        self,
        conversation_id: str,
        *,
        role: str,
        content: str,
        refs: Sequence[Mapping[str, object]] = (),
    ) -> MessageRecord:
        conversation = self.get(conversation_id)
        return self._store.append_message(
            self.message(conversation.id, role=role, content=content, refs=refs)
        )

    def message(
        self,
        conversation_id: str,
        *,
        role: str,
        content: str,
        refs: Sequence[Mapping[str, object]] = (),
    ) -> MessageRecord:
        """Build the record :meth:`append` writes, without writing it.

        A run's own turn has to name the run before either row exists, so it is
        built here and handed to the store's exclusive insert rather than appended
        after the fact. ``seq`` stays with the store.
        """

        if role not in _ROLES:
            raise ValueError(f"unsupported message role: {role}")
        return MessageRecord(
            # The id is unique per message; the store owns ``seq``.
            id=f"msg_{uuid4().hex}",
            conversation_id=conversation_id,
            seq=0,
            role=role,
            content=content,
            refs=tuple(dict(ref) for ref in refs),
            created_at=self._clock(),
        )

    def list_messages(
        self, conversation_id: str, *, after_seq: int = 0, limit: int = DEFAULT_MESSAGE_PAGE
    ) -> MessagePage:
        self.get(conversation_id)
        if after_seq < 0:
            raise ValueError("after_seq must be >= 0")
        effective = max(1, min(limit, MAX_MESSAGE_PAGE))
        rows = self._store.list_messages(
            conversation_id, after_seq=after_seq, limit=effective + 1
        )
        page = tuple(rows[:effective])
        has_more = len(rows) > len(page)
        next_cursor = page[-1].seq if page else after_seq
        return MessagePage(messages=page, next_cursor=next_cursor, has_more=has_more)

    def list_artifact_refs(
        self, conversation_id: str
    ) -> tuple[dict[str, object], ...]:
        """Every card this conversation's own runs produced, oldest first.

        The narrow projection used by refresh/thread restore: it reads only
        ``artifact_ready`` run events (joined by ``conversation_id``), so an old
        database whose assistant messages predate artifact refs still restores
        without reading the transcript or a fixed number of pages.
        """

        self.get(conversation_id)
        refs: list[dict[str, object]] = []
        seen: set[str] = set()
        for payload in self._store.list_artifact_event_payloads(conversation_id):
            ref = _artifact_ref_from_payload(payload)
            if ref is None:
                continue
            artifact_id = str(ref["artifactId"])
            if artifact_id in seen:
                continue
            seen.add(artifact_id)
            refs.append(ref)
        return tuple(refs)

    def history_for_prompt(
        self,
        conversation_id: str,
        *,
        max_messages: int = MAX_PROMPT_HISTORY_MESSAGES,
        max_chars: int = MAX_PROMPT_HISTORY_CHARS,
    ) -> PromptHistory:
        """Read the newest turns that fit the stated budget.

        The caller reads this **before** appending the current user input, which
        is what keeps the new question from appearing twice in the prompt. The
        scan is bounded by the store (``list_recent_messages``), so a long
        conversation costs the same as a short one.
        """

        self.get(conversation_id)
        limit = max(0, int(max_messages))
        budget = max(0, int(max_chars))
        if limit == 0 or budget == 0:
            return PromptHistory()
        # One extra row: if the newest window starts with an assistant message,
        # its user message is still inside the window and the turn is whole.
        rows = [
            row
            for row in self._store.list_recent_messages(
                conversation_id, limit=limit + 1
            )
            if row.role in PROMPT_HISTORY_ROLES and row.content.strip()
        ]
        has_older = len(rows) > limit
        turns = _group_turns(rows)
        selected_turns: list[list[dict[str, str]]] = []
        used = 0
        sent = 0
        truncated = False
        for turn in reversed(turns):
            rendered = [_prompt_message(row) for row in turn]
            cost = sum(len(message["content"]) for message in rendered)
            if used + cost <= budget and sent + len(turn) <= limit:
                selected_turns.append(rendered)
                used += cost
                sent += len(turn)
                continue
            # Never split a turn: partial text from the middle of an exchange
            # reads as a finished answer. Truncation is allowed only for the
            # newest turn (nothing selected yet) and only from its own tail.
            if not selected_turns:
                fitted = _fit_first_turn(rendered, budget - used, limit)
                if fitted:
                    selected_turns.append(fitted)
                    truncated = True
            break
        ordered = [message for turn in reversed(selected_turns) for message in turn]
        return PromptHistory(
            messages=tuple(ordered),
            omitted=max(0, len(rows) - len(ordered)),
            truncated=truncated,
            has_older=has_older,
        )


def _group_turns(rows: Sequence[MessageRecord]) -> list[list[MessageRecord]]:
    """Group messages into turns that start at a user message.

    A leading assistant message whose user message fell outside the window is
    dropped rather than sent alone: it has no question attached, and presenting
    it as the start of the conversation would misrepresent what happened.
    """

    turns: list[list[MessageRecord]] = []
    for row in rows:
        if row.role == "user":
            turns.append([row])
        elif turns:
            turns[-1].append(row)
    return turns


def _prompt_message(row: MessageRecord) -> dict[str, str]:
    """One history entry with its real completion state, never a fake finish."""

    content = row.content
    if row.role == "assistant":
        content = content + _state_marker(row.refs)
    return {"role": row.role, "content": content}


def _state_marker(refs: Sequence[Mapping[str, object]]) -> str:
    state = None
    for ref in refs:
        if ref.get("kind") == "agent_run":
            value = ref.get("state")
            state = value if isinstance(value, str) else None
            break
    if state is None:
        return UNKNOWN_STATE_MARKER
    marker = INCOMPLETE_STATE_MARKERS.get(state)
    return f"\n{marker}" if marker else ""


def _fit_first_turn(
    rendered: Sequence[dict[str, str]], remaining: int, limit: int
) -> list[dict[str, str]]:
    """Truncate only the newest turn, and only from its tail."""

    fitted: list[dict[str, str]] = []
    left = remaining
    for message in rendered:
        if len(fitted) >= limit or left < MIN_PARTIAL_MESSAGE_CHARS:
            break
        content = message["content"]
        if len(content) > left:
            # The marker itself counts against the budget; the truncation must
            # never push the transcript over the stated bound.
            head = max(0, left - len(TRUNCATION_MARK))
            content = content[:head] + TRUNCATION_MARK
        fitted.append({"role": message["role"], "content": content})
        left -= len(content)
    return fitted


class ConversationRunRecorder:
    """Turn a settled run's own output into the conversation's assistant message.

    Why a recorder and not a runtime callback: a run may end cancelled or
    interrupted, after partial text was already streamed. The durable transcript
    must match what the user saw, so the text comes from the run's committed
    events (the only place every path writes to) and the ``refs`` say which run
    and terminal state produced it. Failed-with-no-text runs produce nothing: an
    empty assistant message would be a claim that the model answered.

    **This module builds the message; it does not write it.** The run service hands
    the built record to ``AgentStore.settle_run``, which commits it in the same
    transaction as the terminal state. Writing here would recreate the gap where a
    ``completed`` run has no answer and no later step may repair it.
    """

    def build_from_run(
        self,
        *,
        run_id: str,
        conversation_id: str,
        run_state: str,
        finish_reason: str | None = None,
        events: Iterable[object] = (),
        final_response: str = "",
        context: Mapping[str, object] | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> MessageRecord | None:
        event_list = tuple(events)
        text = _run_text(event_list, final_response)
        if not text.strip():
            return None
        # A coach review's next step travels with the reply that offered it, and
        # only when the run completed: a failed review never claims one.
        coach = recommendation_ref(context, run_state=run_state)
        recommendation = coach
        if recommendation is None:
            recommendation = practice_suggestion_ref(
                events=event_list,
                run_id=run_id,
                run_state=run_state,
                context=context,
            )
        return MessageRecord(
            # The store owns ``seq``; only the id is chosen here.
            id=f"msg_{uuid4().hex}",
            conversation_id=conversation_id,
            seq=0,
            role="assistant",
            content=text,
            refs=(
                {
                    "kind": "agent_run",
                    "runId": run_id,
                    # The real terminal state, stored with the message. A partial
                    # or failed answer stays labelled as such: nothing downstream
                    # may present it as a completed reply.
                    "state": run_state,
                    **(
                        {"finishReason": finish_reason}
                        if finish_reason is not None
                        else {}
                    ),
                    **_context_refs(context),
                },
                *(() if recommendation is None else (recommendation,)),
                # The cards this reply opened travel with the message, so a
                # refresh (HTTP or desktop IPC) can restore this conversation's
                # own artifact ids without replaying the run's event stream.
                *_artifact_refs(event_list),
            ),
            created_at=(clock or (lambda: datetime.now(UTC)))(),
        )


def _artifact_ref_from_payload(payload: Mapping[str, object]) -> dict[str, object] | None:
    """Project one ``artifact_ready`` payload into a stable client ref."""

    raw_id = payload.get("artifactId")
    if not isinstance(raw_id, str) or not raw_id.strip():
        return None
    ref: dict[str, object] = {"kind": "artifact", "artifactId": raw_id.strip()}
    artifact_kind = payload.get("kind")
    if isinstance(artifact_kind, str) and artifact_kind.strip():
        ref["artifactKind"] = artifact_kind.strip()
    renderer_kind = payload.get("rendererKind")
    if isinstance(renderer_kind, str) and renderer_kind.strip():
        ref["rendererKind"] = renderer_kind.strip()
    title = payload.get("title")
    if isinstance(title, str) and title.strip():
        ref["title"] = title.strip()
    revision = payload.get("revision")
    if isinstance(revision, int) and not isinstance(revision, bool):
        ref["revision"] = revision
    return ref


def _artifact_refs(events: Iterable[object]) -> tuple[dict[str, object], ...]:
    """The artifacts one settled run opened, in first-appearance order.

    Only ids and the small envelope fields the client needs to reopen a card are
    copied; the component tree stays in ``artifacts`` where it belongs. Duplicate
    ``artifact_ready`` events (a coalesced page or a retried tool result) collapse
    to one ref, so a restored conversation cannot list the same card twice.
    """

    refs: list[dict[str, object]] = []
    seen: set[str] = set()
    for event in events:
        if str(getattr(event, "type", "")) != EventType.ARTIFACT_READY.value:
            continue
        payload = getattr(event, "payload", None)
        if not isinstance(payload, Mapping):
            continue
        ref = _artifact_ref_from_payload(payload)
        if ref is None:
            continue
        artifact_id = str(ref["artifactId"])
        if artifact_id in seen:
            continue
        seen.add(artifact_id)
        refs.append(ref)
    return tuple(refs)


def _context_refs(context: Mapping[str, object] | None) -> dict[str, object]:
    """Freeze the goal/material identity this reply was generated against.

    Saving the reply as a note links it to *this* goal, not to whatever the
    context selector happens to show later. Only identities and titles are
    copied; the excerpt stays in the run context, not duplicated per message.
    """

    if not isinstance(context, Mapping):
        return {}
    learning = context.get("learningContext")
    if not isinstance(learning, Mapping):
        return {}
    goal = learning.get("goal")
    material = learning.get("material")
    refs: dict[str, object] = {}
    if isinstance(goal, Mapping):
        refs["goalId"] = goal.get("id")
        refs["goalIntentVersionNo"] = goal.get("intentVersionNo")
        refs["goalName"] = goal.get("name")
    if isinstance(material, Mapping):
        refs["documentId"] = material.get("documentId")
        refs["learningUnitId"] = material.get("learningUnitId")
        refs["contentRevisionId"] = material.get("contentRevisionId")
        refs["materialFingerprint"] = material.get("fingerprint")
        refs["documentTitle"] = material.get("documentTitle")
        refs["unitTitle"] = material.get("unitTitle")
    return {key: value for key, value in refs.items() if value is not None}


def _run_text(events: Iterable[object], final_response: str) -> str:
    """The text the user saw: streamed deltas, else the run's final response."""

    parts: list[str] = []
    for event in events:
        if str(getattr(event, "type", "")) != "text_delta":
            continue
        payload = getattr(event, "payload", None)
        if not isinstance(payload, Mapping):
            continue
        value = payload.get("text")
        if isinstance(value, str):
            parts.append(value)
    streamed = "".join(parts)
    return streamed if streamed.strip() else final_response


__all__ = [
    "DEFAULT_MESSAGE_PAGE",
    "MAX_MESSAGE_PAGE",
    "MAX_PROMPT_HISTORY_CHARS",
    "MAX_PROMPT_HISTORY_MESSAGES",
    "MIN_PARTIAL_MESSAGE_CHARS",
    "PROMPT_HISTORY_ROLES",
    "TRUNCATION_MARK",
    "ConversationNotFound",
    "ConversationRunRecorder",
    "ConversationService",
    "MessagePage",
    "PromptHistory",
]
