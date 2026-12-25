"""Identity fingerprints for read-side projections that publish no stamp yet.

A stamp answers exactly one question: *were these two reads made over the same
identity and revision?* It never answers "is the content the same"; that is the
content fingerprint's job, and ``learning_workspace_projection`` already hashes
its own payload for it. Keeping the two questions apart is what makes a learning
path recordable: without an identity stamp, two projections that agree on the
result cannot be shown to have read one set of facts, and two that differ cannot
be shown to have read two.

So a stamp carries identity only — no title, no derived label, no model prose, no
clock instant, no random value, no row-read order, no UI state (filter,
pagination window, canvas geometry). ``stamp`` sorts its own tokens, so a caller
cannot accidentally make the read order part of the identity. The projection
carries ``asOf`` beside the stamp instead of inside it: a due queue legitimately
reports different rows at 09:00 and 15:00, and that difference belongs to the
declared read instant, not to the fingerprint.

The one family that predates this module keeps its own private helpers
(``concept_candidate_projection``, ``concept_overlay_projection``,
``learning_workspace_projection``); those hash content as well as identity and
their consumers are checked by the ``PROJECTION-STAMP`` gate. Nothing here is
allowed to recompute a stamp a producer already published, and every stamp here
carries the ``sha256:`` prefix the workspace family already publishes, so a
stamp is recognisable as one wherever it is read.
"""
from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Mapping
from typing import Any

STAMP_PREFIX = "sha256:"


def canonical_json(value: object) -> str:
    """One stable serialization: sorted keys, no padding, non-ASCII kept literal."""
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def stamp(*, kind: str, version: str, identity: Iterable[Mapping[str, Any]]) -> str:
    """The identity fingerprint of one projection read.

    ``identity`` is the identity token of every row the read consumed, not the
    rows it chose to display: a row set that only changed because the caller
    asked for a different page must not move the stamp. Tokens are sorted here
    by their canonical serialization, so the order the storage layer happened to
    return is not part of the value.

    An empty set is a valid identity (nothing to read is a fact, not a failure);
    the projection says so through its own state, not through a missing stamp.
    """
    tokens = list(identity)
    if not all(isinstance(token, Mapping) for token in tokens):
        raise TypeError("identity tokens must be mappings")
    payload = {
        "kind": kind,
        "version": version,
        "identity": sorted(
            (dict(token) for token in tokens), key=canonical_json
        ),
    }
    digest = hashlib.sha256(canonical_json(payload).encode("utf-8")).hexdigest()
    return f"{STAMP_PREFIX}{digest}"


def digest(value: object) -> str:
    """A content fingerprint for an input that carries no revision of its own.

    The Warranted Claim Profile is read as an input of the daily queue and has no
    revision to quote, so its content is fingerprinted instead of described. This
    is the one place where content belongs in an identity stamp: the read
    consumed that profile, and a profile that changed is a different input.
    """
    digest = hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()
    return f"{STAMP_PREFIX}{digest}"


def descriptor(
    *,
    kind: str,
    version: str,
    identity: Iterable[Mapping[str, Any]],
    as_of: str,
    scope: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """The stamp plus the declared read scope, ready to sit in a response.

    ``asOf`` is the instant the classification used, and ``scope`` names what the
    identity actually covers (the applied limit, the read window, the rows read).
    Both are outside the hash on purpose: they explain a difference, they never
    hide one — so two reads are the same read only when the stamp **and** the
    scope agree. A caller that compares stamps alone is asking a smaller question
    than it thinks.
    """
    return {
        "projectionVersion": version,
        "stamp": stamp(kind=kind, version=version, identity=identity),
        "asOf": as_of,
        "scope": dict(scope or {}),
    }
