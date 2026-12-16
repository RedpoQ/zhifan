"""Read the frozen note binding out of a run context's verified stamp."""

from __future__ import annotations

from collections.abc import Mapping


def note_binding_from_context(
    context: Mapping[str, object] | None,
) -> tuple[str, int] | None:
    """The server-verified ``(noteId, noteRevision)`` pair a run was sent with.

    Reads only the frozen ``learningContext.stamp`` the run API wrote after
    ``require_same_context``: the pair comes from the thread owner's binding, so
    neither model arguments nor a client-supplied stamp can widen it. Returns
    ``None`` when the run has no usable (live, versioned) note binding.
    """

    if not isinstance(context, Mapping):
        return None
    learning = context.get("learningContext")
    if not isinstance(learning, Mapping):
        return None
    stamp = learning.get("stamp")
    if not isinstance(stamp, Mapping):
        return None
    note_id = stamp.get("noteId")
    revision = stamp.get("noteRevision")
    if not isinstance(note_id, str) or not note_id.strip() or len(note_id) > 200:
        return None
    if isinstance(revision, bool) or not isinstance(revision, int) or revision < 1:
        return None
    return note_id.strip(), revision
