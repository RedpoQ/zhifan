"""A controlled model for tests that are not about model availability.

After the "a model is required" decision, question generation and AI tasks have
exactly one way to reach a model: :func:`app.services.model_access.require_client`.
Tests that are about *something else* (persistence, revisions, answer flow) still
need a batch of admissible questions, so they point that one entry at a
deterministic client instead of hand-writing payloads:

    model = use_stub_model(monkeypatch)

The stub is deliberately boring: it quotes the first chunk of the context it was
given and emits one ``concept_recall`` candidate. It never invents material, so
the candidate still has to pass the real evidence/contract validation -- which is
the point of injecting at the client boundary rather than at the candidate one.

Tests that are *about* "no model configured" must not install this; they either
leave the provider table empty (the real answer) or re-patch
``model_access.require_client`` to raise.
"""

from __future__ import annotations

import json
import re
from typing import Any

from app.services import model_access

_CHUNK_HEADER = re.compile(r"^\[chunk_id: (?P<chunk>[^|]+?) \| page: (?P<page>-?\d+)\]$")


class StubModel:
    """A deterministic ``LLMClient``: one grounded ``concept_recall`` answer.

    ``payloads`` can be supplied when the test is about candidate validation;
    otherwise the payload is derived from the context exactly as a well-behaved
    model would (quote the material verbatim, cite its chunk and page).
    """

    def __init__(self, payloads: list[object] | None = None) -> None:
        self.payloads = payloads
        self.calls: list[tuple[str, str]] = []

    def answer_with_context(
        self, *, question: str, context: str, **kwargs: object
    ) -> str:
        self.calls.append((question, context))
        if self.payloads is not None:
            return json.dumps({"questions": self.payloads}, ensure_ascii=False)
        return json.dumps({"questions": [_candidate_from_context(context)]}, ensure_ascii=False)


def _candidate_from_context(context: str) -> dict[str, Any]:
    chunk_id, page, body = _first_chunk(context)
    excerpt = _excerpt(body)
    return {
        "question": f"请说明这段材料中关于「{_topic(body)}」的要点。",
        "question_type": "concept_recall",
        "options": [],
        "correct_answers": [excerpt],
        "source_refs": [{"chunkId": chunk_id, "page": page, "excerpt": excerpt}],
    }


def _first_chunk(context: str) -> tuple[str, int, str]:
    chunk_id: str | None = None
    page = 1
    body: list[str] = []
    for line in context.splitlines():
        match = _CHUNK_HEADER.match(line.strip())
        if match is not None:
            if chunk_id is not None:
                break
            chunk_id = match.group("chunk").strip()
            page = int(match.group("page"))
            continue
        if chunk_id is not None:
            body.append(line)
    text = "\n".join(body).strip()
    assert chunk_id is not None, "stub model received no chunk header"
    assert text, "stub model received no chunk content"
    return chunk_id, page, text


def _excerpt(body: str) -> str:
    """A verbatim, unique, >=6 character slice of the chunk body."""

    for line in (line.strip() for line in body.splitlines()):
        candidate = line[:40].strip()
        if len(candidate) >= 6 and body.count(candidate) == 1:
            return candidate
    # Short lines (headings, list markers): take a unique window instead.
    compact = " ".join(body.split())
    for size in (40, 24, 12, 8, 6):
        for start in range(0, max(0, len(compact) - size) + 1):
            candidate = compact[start:start + size].strip()
            if len(candidate) >= 6 and body.count(candidate) == 1:
                return candidate
    raise AssertionError(f"no usable verbatim excerpt in chunk: {body!r}")


def _topic(body: str) -> str:
    first_line = next(line.strip() for line in body.splitlines() if line.strip())
    return first_line[:12].strip()


def use_stub_model(monkeypatch, model: StubModel | None = None) -> StubModel:
    """Point the single availability owner at the stub client."""

    stub = model or StubModel()
    monkeypatch.setattr(model_access, "require_client", lambda **_kwargs: (stub, "stub"))
    monkeypatch.setattr(
        model_access,
        "resolve",
        lambda: model_access.ModelAccess(ready=True, client=stub, provenance="stub"),
    )
    return stub


#: The real resolver, captured before any test replaces it. Lets a test inside a
#: module that auto-stubs the model exercise the real availability rules.
_PRISTINE_REQUIRE_CLIENT = model_access.require_client
_PRISTINE_RESOLVE = model_access.resolve


def unrestrict_model(monkeypatch) -> None:
    """Undo :func:`use_stub_model` / :func:`refuse_model`."""

    monkeypatch.setattr(model_access, "require_client", _PRISTINE_REQUIRE_CLIENT)
    monkeypatch.setattr(model_access, "resolve", _PRISTINE_RESOLVE)


def refuse_model(monkeypatch, reason: str | None = None) -> None:
    """Answer "there is no model" the way the real resolver does."""

    def _raise(**_kwargs) -> None:
        raise model_access.ModelUnavailable(
            reason or model_access.agent_settings.REASON_NO_PROFILE
        )

    monkeypatch.setattr(model_access, "require_client", _raise)


class MultiTypeStubModel(StubModel):
    """One candidate of *every* supported type, all grounded in the context.

    Some layers (answer delivery, practice selection) need a batch covering all
    question types. That used to come from the deleted local generator; a stub
    model producing the same coverage keeps those tests about the layer they
    actually test, without pretending the product can generate questions locally.
    """

    def answer_with_context(
        self, *, question: str, context: str, **kwargs: object
    ) -> str:
        self.calls.append((question, context))
        chunk_id, page, body = _first_chunk(context)
        first, second = _excerpts(body)
        return json.dumps(
            {"questions": _all_type_candidates(chunk_id, page, first, second)},
            ensure_ascii=False,
        )


def _excerpts(body: str, count: int = 2) -> list[str]:
    """``count`` distinct verbatim slices of the chunk body, each unique."""

    lines = [line.strip() for line in body.splitlines() if line.strip()]
    pieces: list[str] = []
    for line in lines:
        candidate = line[:40].strip()
        if len(candidate) >= 6 and body.count(candidate) == 1 and candidate not in pieces:
            pieces.append(candidate)
        if len(pieces) == count:
            break
    if len(pieces) < count:
        # One long line: cut it into distinct, non-overlapping slices.
        long_line = max(lines, key=len)
        size = max(6, len(long_line) // (count + 1))
        for index in range(count):
            candidate = long_line[index * size:(index + 1) * size].strip()
            if len(candidate) >= 6 and body.count(candidate) == 1 and candidate not in pieces:
                pieces.append(candidate)
    assert len(pieces) >= count, body
    return pieces[:count]


def _all_type_candidates(
    chunk_id: str, page: int, excerpt: str, second_excerpt: str
) -> list[dict[str, Any]]:
    evidence_ref = [{"chunkId": chunk_id, "page": page, "excerpt": excerpt}]
    return [
        {
            "question": "请说明这段材料里那个理论框架的名称与用途。",
            "question_type": "concept_recall",
            "options": [],
            "correct_answers": [excerpt],
            "source_refs": evidence_ref,
        },
        {
            "question": "请解释这段材料里那个理论框架适合什么顺序使用。",
            "question_type": "understanding",
            "options": [],
            "correct_answers": [excerpt],
            "source_refs": evidence_ref,
        },
        {
            "question": "请说明换一段学习材料时可以怎样使用这个框架。",
            "question_type": "application",
            "options": [],
            "correct_answers": [excerpt],
            "source_refs": evidence_ref,
        },
        {
            "question": f"命题：{excerpt.rstrip('。.！!？?')}。请只输入“正确”或“错误”。",
            "question_type": "judgment",
            "options": [
                {"key": "true", "text": "正确"},
                {"key": "false", "text": "错误"},
            ],
            "correct_answers": ["true"],
            "source_refs": evidence_ref,
        },
        {
            "question": "关于这段材料的说法，可以确认原文给出的内容是。",
            "question_type": "single_choice",
            "options": [
                {"key": "A", "text": excerpt},
                {"key": "B", "text": "原文没有提到这个内容。"},
            ],
            "correct_answers": ["A"],
            "source_refs": evidence_ref,
        },
        {
            "question": "根据原文，这段材料确实包含的内容包括。",
            "question_type": "multiple_choice",
            "options": [
                {"key": "A", "text": excerpt},
                {"key": "B", "text": second_excerpt},
                {"key": "C", "text": "原文完全没有提到的内容。"},
            ],
            "correct_answers": ["A", "B"],
            "source_refs": evidence_ref,
        },
        {
            "question": "请找出这段材料中原文给出的依据。",
            "question_type": "evidence_tracing",
            "options": [
                {"key": "A", "text": excerpt, "chunkId": chunk_id, "page": page},
                {"key": "B", "text": second_excerpt, "chunkId": chunk_id, "page": page},
            ],
            "correct_answers": ["A"],
            "source_refs": evidence_ref,
        },
    ]


class JudgmentStubModel(StubModel):
    """One grounded binary judgment candidate.

    The answer flow's "correct"/"wrong" path only exists for judgment questions,
    so the tests that exercise it need a judgment first -- exactly what the
    deleted local generator used to provide.
    """

    def answer_with_context(
        self, *, question: str, context: str, **kwargs: object
    ) -> str:
        self.calls.append((question, context))
        chunk_id, page, body = _first_chunk(context)
        excerpt = _excerpt(body)
        return json.dumps(
            {
                "questions": [
                    {
                        "question": (
                            f"命题：{excerpt.rstrip('。.！!？?')}。"
                            "请只输入“正确”或“错误”。"
                        ),
                        "question_type": "judgment",
                        "options": [
                            {"key": "true", "text": "正确"},
                            {"key": "false", "text": "错误"},
                        ],
                        "correct_answers": ["true"],
                        "source_refs": [
                            {"chunkId": chunk_id, "page": page, "excerpt": excerpt}
                        ],
                    }
                ]
            },
            ensure_ascii=False,
        )
