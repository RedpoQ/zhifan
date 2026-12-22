"""Deterministic Learning Workspace identity matching.

A Pure Service with no persisted state and no model call: it normalizes a
learning intent title and optional source anchor into canonical keys, then
returns every existing candidate whose key matches exactly. Candidates carry
their match basis and are never merged, adopted or silently reused. Confirming
one candidate or creating a new space belongs to the study-thread command path.
"""
from __future__ import annotations

import unicodedata
from collections.abc import Iterable, Mapping
from typing import Any

MATCH_NORMALIZED_TITLE = "normalized_title"
MATCH_SOURCE_ANCHOR = "source_anchor"

ANCHOR_DOCUMENT_UNIT = "document_unit"
ANCHOR_CONVERSATION = "conversation"


def normalize_workspace_title(value: object) -> str:
    """Canonical title key: NFKC, casefold, letters/numbers/marks only."""
    if not isinstance(value, str):
        return ""
    normalized = unicodedata.normalize("NFKC", value).casefold()
    return "".join(
        character
        for character in normalized
        if unicodedata.category(character)[0] in ("L", "N", "M")
    )


def workspace_title_key(title: object, problem_statement: object) -> str:
    primary = normalize_workspace_title(title)
    if primary:
        return primary
    return normalize_workspace_title(problem_statement)


def workspace_anchor(source: object) -> dict[str, Any] | None:
    if not isinstance(source, Mapping):
        return None
    conversation = source.get("conversationId")
    if isinstance(conversation, str) and conversation.strip():
        return {
            "kind": ANCHOR_CONVERSATION,
            "conversationId": conversation.strip(),
        }
    document = source.get("documentId")
    unit = source.get("learningUnitId")
    if not (
        isinstance(document, str)
        and document.strip()
        and isinstance(unit, str)
        and unit.strip()
    ):
        return None
    anchor: dict[str, Any] = {
        "kind": ANCHOR_DOCUMENT_UNIT,
        "documentId": document.strip(),
        "learningUnitId": unit.strip(),
    }
    chunk = source.get("chunkId")
    if isinstance(chunk, str) and chunk.strip():
        anchor["chunkId"] = chunk.strip()
    return anchor


def anchors_match(
    left: Mapping[str, Any] | None, right: Mapping[str, Any] | None
) -> bool:
    if left is None or right is None:
        return False
    if left.get("kind") != right.get("kind"):
        return False
    if left.get("kind") == ANCHOR_CONVERSATION:
        return left.get("conversationId") == right.get("conversationId")
    return (
        left.get("documentId") == right.get("documentId")
        and left.get("learningUnitId") == right.get("learningUnitId")
    )


def _candidate_match_basis(
    *,
    title_key: str,
    anchor: Mapping[str, Any] | None,
    candidate: Mapping[str, Any],
) -> list[dict[str, Any]]:
    basis: list[dict[str, Any]] = []
    candidate_anchor = workspace_anchor(candidate.get("sourceRef"))
    if anchors_match(anchor, candidate_anchor):
        basis.append(
            {
                "kind": MATCH_SOURCE_ANCHOR,
                "anchor": dict(candidate_anchor or {}),
            }
        )
    candidate_title = workspace_title_key(
        candidate.get("title"), candidate.get("problemStatement")
    )
    if title_key and candidate_title == title_key:
        basis.append({"kind": MATCH_NORMALIZED_TITLE, "value": title_key})
    return basis


def _match_score(candidate: Mapping[str, Any]) -> int:
    kinds = {part["kind"] for part in candidate["matchBasis"]}
    return (2 if MATCH_SOURCE_ANCHOR in kinds else 0) + (
        1 if MATCH_NORMALIZED_TITLE in kinds else 0
    )


def match_workspace_candidates(
    *,
    title: object = None,
    problem_statement: object = None,
    source: object = None,
    candidates: Iterable[Mapping[str, Any]],
    limit: int | None = None,
) -> dict[str, Any]:
    """Return exact deterministic matches with their basis, never an auto-pick."""
    title_key = workspace_title_key(title, problem_statement)
    anchor = workspace_anchor(source)
    matched: list[dict[str, Any]] = []
    for candidate in candidates:
        basis = _candidate_match_basis(
            title_key=title_key, anchor=anchor, candidate=candidate
        )
        if not basis:
            continue
        identifier = candidate.get("threadId", candidate.get("id"))
        matched.append(
            {
                "threadId": None if identifier is None else str(identifier),
                "title": candidate.get("title"),
                "problemStatement": candidate.get("problemStatement"),
                "revision": candidate.get("revision"),
                "sourceRef": candidate.get("sourceRef"),
                "updatedAt": candidate.get("updatedAt"),
                "matchBasis": basis,
            }
        )
    matched.sort(key=lambda item: str(item["threadId"] or ""))
    matched.sort(key=lambda item: str(item["updatedAt"] or ""), reverse=True)
    matched.sort(key=_match_score, reverse=True)
    if limit is not None:
        matched = matched[: max(0, limit)]
    return {
        "normalizedTitle": title_key,
        "sourceAnchor": anchor,
        "requiresConfirmation": bool(matched),
        "autoMerge": False,
        "autoReuse": False,
        "candidates": matched,
    }
