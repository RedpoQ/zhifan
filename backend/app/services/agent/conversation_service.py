"""Conversations and their message log.

Messages are durable facts about what was said; they are not learning evidence
and deleting a conversation never touches notes, activities or review history.
Reads are paged by a monotonic per-conversation ``seq`` so a client can resume
after a restart without a cursor that depends on wall-clock time.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Callable, Mapping, Sequence
from uuid import uuid4

from app.services.agent.agent_store import (
    AgentStore,
    ConversationRecord,
    MessageRecord,
)
from app.services.agent.run_service import AgentError

MAX_MESSAGE_PAGE = 200
DEFAULT_MESSAGE_PAGE = 50
_ROLES = frozenset({"user", "assistant", "system", "tool"})


class ConversationNotFound(AgentError):
    code = "RESOURCE_NOT_FOUND"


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
        if role not in _ROLES:
            raise ValueError(f"unsupported message role: {role}")
        conversation = self.get(conversation_id)
        return self._store.append_message(
            MessageRecord(
                # The id is unique per message; the store owns ``seq``.
                id=f"msg_{uuid4().hex}",
                conversation_id=conversation.id,
                seq=0,
                role=role,
                content=content,
                refs=tuple(dict(ref) for ref in refs),
                created_at=self._clock(),
            )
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


__all__ = [
    "DEFAULT_MESSAGE_PAGE",
    "MAX_MESSAGE_PAGE",
    "ConversationNotFound",
    "ConversationService",
    "MessagePage",
]
