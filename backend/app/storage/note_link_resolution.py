"""The one resolution policy for ``[[label]]`` links.

Both the live save path (``app/services/note_service.py``) and the 0010 backfill
(``app/storage/migrations/m0010_note_links.py``) must decide the same thing for
the same title, otherwise an upgraded database shows a different status than a
re-saved note - which is exactly the drift W7 found: the backfill had no
"target was deleted" branch and wrote ``unresolved`` where the save path wrote
``resolved`` (a broken link that claims the note never existed).

So the policy lives here once, as a **pure function over candidate rows**: each
candidate is ``(note_id, is_deleted)``. It performs no query and imports nothing
from ``app.services``, which lets a migration step use it without breaking G1.
The *lookup* stays where it belongs: the service asks
``note_repository.find_notes_by_title``, the frozen migration uses its own SQL -
what they cannot do is disagree about what the rows mean.

Rules (plan §5.4, A17):

1. exactly one live note with the title -> resolved to its stable id;
2. several live notes -> ambiguous, candidates recorded, **no target**: silently
   linking the first one is the bug the contract forbids;
3. no live note but exactly one deleted note with the title -> resolved to the
   deleted id, which the read side reports as a broken link with a hint instead
   of pretending the note never existed;
4. anything else -> unresolved. Nothing is created: a link is not a create
   request.

Candidate ids are sorted so the stored array is a set, not an accident of query
order (the backfill orders by id, the service by ``updated_at``).
"""
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

LINK_RESOLVED = "resolved"
LINK_UNRESOLVED = "unresolved"
LINK_AMBIGUOUS = "ambiguous"


@dataclass(frozen=True, slots=True)
class LinkResolution:
    """What one label resolved to, and the evidence kept for later reads."""

    target_note_id: str | None
    resolution: str
    candidate_note_ids: tuple[str, ...] = ()


def classify_link_candidates(
    candidates: Iterable[tuple[str, bool]],
) -> LinkResolution:
    """Classify ``(note_id, is_deleted)`` pairs into the one resolution policy."""
    live: set[str] = set()
    gone: set[str] = set()
    for note_id, is_deleted in candidates:
        (gone if is_deleted else live).add(str(note_id))

    if len(live) == 1:
        return LinkResolution(next(iter(live)), LINK_RESOLVED, ())
    if len(live) > 1:
        return LinkResolution(None, LINK_AMBIGUOUS, tuple(sorted(live)))
    if len(gone) == 1:
        return LinkResolution(next(iter(gone)), LINK_RESOLVED, ())
    return LinkResolution(None, LINK_UNRESOLVED, ())
