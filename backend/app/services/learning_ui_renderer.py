"""Which renderer carries one Learning UI activity, decided once for all four.

The four ways a learner meets one activity — an OpenUI card, a controlled HTML
template inside the frozen iframe, a static inline SVG and plain text — each
already worked on their own. Nothing answered the question the next click
depends on: *which* renderer shows this activity now, *why* that changed when
one failed, and *what* stays true while it changes. This module answers it once.

It owns the family→renderer join (:data:`FAMILY_RENDERERS`, proved total over the
registry's ``FAMILIES`` at import), the renderer→mount table
(:data:`RENDERER_MOUNTS`: a capability family's renderer and the shell the client
mounts are two facts — a static SVG renders inside the frozen iframe shell, so
its renderer is ``static_svg`` and its mount is ``controlled_html`` — the
identity that survives a switch (:class:`RendererIdentity`: activity, Objective,
artifact, revision, provenance, learner action; the records are the learning UI
contract's, the provenance keys are ``artifact_sources.identity_sources``' own),
the selection with its whole chain (:func:`select_renderer`), and the read-only
verdict a restore produces (:func:`restore_renderer`). The text renderer's
content lives in :mod:`app.services.learning_ui_renderer_text`, re-exported here.

It owns no capability (``visual_capability_routing`` is still the only registry),
no completeness threshold, no artifact or activity row, and no capability-gap
wording. A renderer switch mints no activity and no observation, and a renderer
that fails cannot complete one: :data:`ACTIVITY_EFFECT` is the only thing this
document can say about the activity, and it has no field a learning record could
be written into.

The trace is ``learning_ui_runtime.LearningUIRuntimeTrace``: its keys are emitted
unchanged and the renderer facts sit beside them. Nothing here writes or connects.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any

from app.services.learning_ui_contract import (
    TEXT_FALLBACK_ID,
    ActivityIdentity,
    LearnerAction,
    RevisionBinding,
)
from app.services.learning_ui_renderer_text import (
    LearningUIRendererError,
    TextFallback,
    text_fallback,
)
from app.services.learning_ui_runtime import LearningUIRuntimeTrace
from app.services.visual_capability_routing import (
    FAMILIES,
    capability_by_id,
)

RENDERER_VERSION = "learning_ui_renderer_v1"
OPENUI_RENDERER = "openui"
CONTROLLED_HTML_RENDERER = "controlled_html"
STATIC_SVG_RENDERER = "static_svg"
TEXT_RENDERER = "text"
RENDERER_KINDS: tuple[str, ...] = (
    OPENUI_RENDERER, CONTROLLED_HTML_RENDERER, STATIC_SVG_RENDERER, TEXT_RENDERER,
)
MOUNT_OPENUI = "openui"
MOUNT_CONTROLLED_HTML = "controlled_html"
MOUNT_TEXT = "text"
MOUNT_KINDS: tuple[str, ...] = (MOUNT_OPENUI, MOUNT_CONTROLLED_HTML, MOUNT_TEXT)
def validate_renderer_mounts(rows: Mapping[str, str]) -> Mapping[str, str]:
    """Refuse a renderer→mount table that leaves a renderer or a mount unused."""

    if not isinstance(rows, Mapping) or set(rows) != set(RENDERER_KINDS):
        raise LearningUIRendererError("renderer mount table must cover every renderer")
    for renderer, mount in rows.items():
        if mount not in MOUNT_KINDS:
            raise LearningUIRendererError(
                f"renderer {renderer} names an unregistered mount: {mount}"
            )
    unused = sorted(kind for kind in MOUNT_KINDS if kind not in set(rows.values()))
    if unused:
        raise LearningUIRendererError(f"mount kinds nothing mounts: {unused}")
    return MappingProxyType(dict(rows))


RENDERER_MOUNTS: Mapping[str, str] = validate_renderer_mounts(
    {
        OPENUI_RENDERER: MOUNT_OPENUI,
        CONTROLLED_HTML_RENDERER: MOUNT_CONTROLLED_HTML,
        STATIC_SVG_RENDERER: MOUNT_CONTROLLED_HTML,
        TEXT_RENDERER: MOUNT_TEXT,
    }
)
RENDERER_UNAVAILABLE = "renderer-unavailable"
RENDERER_FAILED = "renderer-failed"
NOTHING_RENDERS = "no-renderable-content"
TEXT_INCOMPLETE = "text-incomplete"
RENDERER_FALLBACK_REASONS: tuple[str, ...] = (
    RENDERER_UNAVAILABLE, RENDERER_FAILED,
    NOTHING_RENDERS, TEXT_INCOMPLETE,
)
RESTORE_REASONS: tuple[str, ...] = (
    "artifact-mismatch", "revision-mismatch",
    "renderer-mismatch", "provenance-mismatch",
)
SOURCE_KINDS: tuple[str, ...] = ("study_thread", "learning_unit")
SOURCE_KEYS: tuple[str, ...] = ("kind", "id", "documentId", "contentRevisionId")
ACTIVITY_EFFECT = "none"
TRACE_RENDERER_KEYS: tuple[str, ...] = (
    "renderer", "mount", "capabilityId",
    "rendererChain", "mountChain", "fallbackChain", "reasonCodes",
)
SELECTION_DOCUMENT_KEYS: tuple[str, ...] = (
    "rendererVersion", "activityEffect", "renderer", "mount", "capabilityId",
    "activity", "revision", "learnerAction", "provenance",
    "fallback", "steps", "text", "trace",
)
MAX_SOURCE_ID_LENGTH = 200
MAX_REFERENCE_LENGTH = 80


def _reference(value: Any, label: str, limit: int = MAX_REFERENCE_LENGTH) -> str:
    if not isinstance(value, str) or not value.strip():
        raise LearningUIRendererError(f"{label} must be a non-empty reference")
    if len(value) > limit:
        raise LearningUIRendererError(f"{label} must be at most {limit} characters")
    if any(character in value for character in "\n\r\t"):
        raise LearningUIRendererError(f"{label} must not contain control characters")
    return value


def _renderer_kinds(value: Any, label: str) -> frozenset[str]:
    if not isinstance(value, frozenset):
        raise LearningUIRendererError(f"{label} must be a frozenset of renderer kinds")
    unknown = sorted(item for item in value if item not in RENDERER_KINDS)
    if unknown:
        raise LearningUIRendererError(f"{label} names unknown renderers: {unknown}")
    return value


def validate_family_renderers(
    rows: Mapping[str, str],
) -> Mapping[str, str]:
    """Refuse a family→renderer join that leaves either side with a hole.

    The registry owns the families; this table owns which renderer shows each
    one, so both directions are checked while this module imports.
    """

    if not isinstance(rows, Mapping) or not rows:
        raise LearningUIRendererError("family renderer table must not be empty")
    missing = sorted(FAMILIES - set(rows))
    if missing:
        raise LearningUIRendererError(f"families without a renderer: {missing}")
    unknown = sorted(set(rows) - FAMILIES)
    if unknown:
        raise LearningUIRendererError(f"renderer table names unknown family: {unknown}")
    for family, renderer in rows.items():
        if renderer not in RENDERER_KINDS:
            raise LearningUIRendererError(
                f"family {family} names an unregistered renderer: {renderer}"
            )
    unused = sorted(kind for kind in RENDERER_KINDS if kind not in set(rows.values()))
    if unused:
        raise LearningUIRendererError(f"renderer kinds nothing renders: {unused}")
    return MappingProxyType(dict(rows))


FAMILY_RENDERERS: Mapping[str, str] = validate_family_renderers(
    {
        "openui_component": OPENUI_RENDERER,
        "explainer_template": CONTROLLED_HTML_RENDERER,
        "static_svg": STATIC_SVG_RENDERER,
        "mermaid_diagram": STATIC_SVG_RENDERER,
        "text": TEXT_RENDERER,
        "computed_result": TEXT_RENDERER,
    }
)


def renderer_for_family(family: str) -> str:
    """The renderer that shows one registry family; an unknown family is refused."""

    if not isinstance(family, str):
        raise LearningUIRendererError("family must be a string")
    if family not in FAMILIES:
        raise LearningUIRendererError(f"family is not registered: {family}")
    return FAMILY_RENDERERS[family]


def renderer_for_capability(capability_id: str) -> str:
    """The renderer of one registered capability, read from its registry entry."""

    capability = capability_by_id(capability_id)
    if capability is None:
        raise LearningUIRendererError(
            f"renderer chain names an unregistered capability: {capability_id}"
        )
    return renderer_for_family(capability.family)



@dataclass(frozen=True, slots=True)
class SourceProvenance:
    """One identity entry of an artifact's source list, as its owner writes it.

    The keys are :func:`app.services.artifact_sources.identity_sources`' own:
    the study thread, or the learning unit at its content revision. This record
    reads that shape; it does not define a second one.
    """

    kind: str
    source_id: str
    document_id: str | None = None
    content_revision_id: str | None = None

    def __post_init__(self) -> None:
        if self.kind not in SOURCE_KINDS:
            raise LearningUIRendererError(
                f"source provenance kind is not registered: {self.kind}"
            )
        _reference(self.source_id, "source provenance id", MAX_SOURCE_ID_LENGTH)
        if self.kind == "study_thread":
            if self.document_id is not None or self.content_revision_id is not None:
                raise LearningUIRendererError(
                    "a study thread entry carries no chapter revision"
                )
            return
        for value, label in (
            (self.document_id, "source provenance document"),
            (self.content_revision_id, "source provenance content revision"),
        ):
            if value is not None:
                _reference(value, label, MAX_SOURCE_ID_LENGTH)

    def document(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "id": self.source_id,
            "documentId": self.document_id,
            "contentRevisionId": self.content_revision_id,
        }


def read_sources(sources: Any) -> tuple[SourceProvenance, ...]:
    """Accept exactly the identity entries the artifact source owner emits.

    ``None`` reads as the empty no-material case the owner already encodes. A
    chunk entry is not an identity entry and is refused: silently keeping part
    of the list would say the artifact was made from something it was not.
    """

    if sources is None:
        return ()
    if not isinstance(sources, Sequence) or isinstance(sources, (str, bytes)):
        raise LearningUIRendererError("source provenance must be a sequence")
    entries: list[SourceProvenance] = []
    seen: set[tuple[str, str]] = set()
    for entry in sources:
        if not isinstance(entry, Mapping):
            raise LearningUIRendererError("source provenance entries must be mappings")
        unknown = sorted(set(entry) - set(SOURCE_KEYS))
        if unknown:
            raise LearningUIRendererError(
                f"source provenance entry has unknown keys: {unknown}"
            )
        provenance = SourceProvenance(
            kind=entry.get("kind"),
            source_id=entry.get("id"),
            document_id=entry.get("documentId"),
            content_revision_id=entry.get("contentRevisionId"),
        )
        key = (provenance.kind, provenance.source_id)
        if key in seen:
            raise LearningUIRendererError(
                f"duplicate source provenance entry: {provenance.source_id}"
            )
        seen.add(key)
        entries.append(provenance)
    return tuple(entries)


@dataclass(frozen=True, slots=True)
class RendererIdentity:
    """Everything that stays the same when the renderer changes.

    The activity, its Objective, the artifact and its revision, the sources it
    was made from and the one action that leaves local state. Each record is the
    learning UI contract's, so no renderer can mint a second activity or name a
    different submission owner for the same content.
    """

    activity: ActivityIdentity
    revision: RevisionBinding
    learner_action: LearnerAction
    provenance: tuple[SourceProvenance, ...] = ()

    def __post_init__(self) -> None:
        for label, value, expected in (
            ("activity", self.activity, ActivityIdentity),
            ("revision", self.revision, RevisionBinding),
            ("learner action", self.learner_action, LearnerAction),
        ):
            if not isinstance(value, expected):
                raise LearningUIRendererError(f"identity {label} has the wrong shape")
        if not isinstance(self.provenance, tuple):
            raise LearningUIRendererError("identity provenance must be a tuple")
        for entry in self.provenance:
            if not isinstance(entry, SourceProvenance):
                raise LearningUIRendererError(
                    "identity provenance entries must be SourceProvenance"
                )

    def record_keys(self) -> tuple[str, str, str, int]:
        """The keys a stored learning record already carries for this activity.

        A renderer switch reads these and never derives new ones.
        """

        return (
            self.activity.activity_id,
            self.activity.objective_id,
            self.revision.artifact_id,
            self.revision.revision,
        )

    def document(self) -> dict[str, Any]:
        return {
            "activityId": self.activity.activity_id,
            "activityKind": self.activity.activity_kind,
            "objectiveId": self.activity.objective_id,
        }


@dataclass(frozen=True, slots=True)
class RendererFallback:
    """Why this activity is not on the renderer that was asked for first.

    ``reason`` is this module's closed vocabulary. ``capability_reason`` is the
    capability owner's own wording for a gap, passed through untouched.
    ``diagnostic`` is the text completeness owner's own reason, and exists only
    on the text-renderer path.
    """

    reason: str
    capability_reason: str | None = None
    diagnostic: str | None = None

    def __post_init__(self) -> None:
        if self.reason not in RENDERER_FALLBACK_REASONS:
            raise LearningUIRendererError(
                f"renderer fallback reason is not registered: {self.reason}"
            )
        if self.capability_reason is not None:
            _reference(self.capability_reason, "capability fallback reason")
        if self.diagnostic is not None:
            _reference(self.diagnostic, "text fallback diagnostic")
            if self.reason != "text-incomplete":
                raise LearningUIRendererError(
                    "only an incomplete text fallback carries a diagnostic"
                )

    def document(self) -> dict[str, Any]:
        return {
            "reason": self.reason,
            "capabilityReason": self.capability_reason,
            "diagnostic": self.diagnostic,
        }


@dataclass(frozen=True, slots=True)
class RendererStep:
    """One rung of the chain: the capability, its renderer, and what happened."""

    renderer: str
    capability_id: str
    status: str
    reason: str | None = None

    def __post_init__(self) -> None:
        if self.renderer not in RENDERER_KINDS:
            raise LearningUIRendererError(
                f"step names an unregistered renderer: {self.renderer}"
            )
        _reference(self.capability_id, "step capability")
        if self.status not in ("selected", "skipped"):
            raise LearningUIRendererError(f"step status is unregistered: {self.status}")
        if self.status == "selected" and self.reason is not None:
            raise LearningUIRendererError("a selected step carries no failure reason")
        if self.status == "skipped" and self.reason not in RENDERER_FALLBACK_REASONS:
            raise LearningUIRendererError(
                f"a skipped step needs a registered reason, got: {self.reason}"
            )

    def document(self) -> dict[str, Any]:
        return {
            "renderer": self.renderer,
            "capabilityId": self.capability_id,
            "status": self.status,
            "reason": self.reason,
        }


@dataclass(frozen=True, slots=True)
class RendererSelection:
    """One reading of which renderer shows this activity, and the trail to it.

    ``steps`` is the whole chain in the order it was tried: the selected rung is
    marked and every skipped rung keeps its own reason. ``renderer`` is ``None``
    only when no rung could be used at all.
    """

    renderer: str | None
    capability_id: str | None
    identity: RendererIdentity
    fallback: RendererFallback | None
    steps: tuple[RendererStep, ...]
    trace: LearningUIRuntimeTrace
    text: TextFallback | None = None

    def __post_init__(self) -> None:
        if self.renderer is not None and self.renderer not in RENDERER_KINDS:
            raise LearningUIRendererError(
                f"selection names an unregistered renderer: {self.renderer}"
            )
        if not isinstance(self.identity, RendererIdentity):
            raise LearningUIRendererError("selection identity has the wrong shape")
        if not isinstance(self.trace, LearningUIRuntimeTrace):
            raise LearningUIRendererError("selection trace has the wrong shape")
        if not isinstance(self.steps, tuple) or not self.steps:
            raise LearningUIRendererError("selection must keep its whole chain")
        for step in self.steps:
            if not isinstance(step, RendererStep):
                raise LearningUIRendererError("selection steps must be RendererStep")
        selected = [step for step in self.steps if step.status == "selected"]
        if self.renderer is None:
            if selected:
                raise LearningUIRendererError("an unselected chain names no selection")
            if self.capability_id is not None:
                raise LearningUIRendererError("an unselected chain names no capability")
        else:
            if len(selected) != 1:
                raise LearningUIRendererError("exactly one step may be selected")
            if selected[0].renderer != self.renderer:
                raise LearningUIRendererError("selected step names another renderer")
            if selected[0].capability_id != self.capability_id:
                raise LearningUIRendererError("selected step names another capability")
        if self.renderer == TEXT_RENDERER and self.text is None:
            raise LearningUIRendererError("the text renderer needs its content")
        if self.fallback is not None and not isinstance(
            self.fallback, RendererFallback
        ):
            raise LearningUIRendererError("selection fallback has the wrong shape")

    @property
    def degraded(self) -> bool:
        return self.fallback is not None

    @property
    def mount(self) -> str | None:
        """How the client mounts this renderer; a family's shell, not its content."""

        return None if self.renderer is None else RENDERER_MOUNTS[self.renderer]

    def trace_document(self) -> dict[str, Any]:
        """The runtime trace, with the renderer facts added beside its keys.

        Every key :meth:`LearningUIRuntimeTrace.to_document` emits is emitted
        unchanged, so a runtime trace reader reads this one too. ``renderer`` is
        the capability family's renderer; ``mount`` is what the client actually
        mounts, so a static SVG rendered inside the frozen iframe shell reads as
        ``static_svg`` and ``controlled_html`` at once instead of two names for
        one thing. ``reasonCodes`` is the whole answer to "why degraded": every
        skipped rung plus the top-level fallback reason, deduplicated.
        """

        document = self.trace.to_document()
        document["renderer"] = self.renderer
        document["mount"] = self.mount
        document["capabilityId"] = self.capability_id
        document["rendererChain"] = [step.renderer for step in self.steps]
        document["mountChain"] = [
            RENDERER_MOUNTS[step.renderer] for step in self.steps
        ]
        document["fallbackChain"] = [step.capability_id for step in self.steps]
        reasons: list[str] = []
        for code in [step.reason for step in self.steps] + [
            self.fallback.reason if self.fallback is not None else None
        ]:
            if code is not None and code not in reasons:
                reasons.append(code)
        document["reasonCodes"] = reasons
        return document

    def document(self) -> dict[str, Any]:
        return {
            "rendererVersion": RENDERER_VERSION,
            "activityEffect": ACTIVITY_EFFECT,
            "renderer": self.renderer,
            "mount": self.mount,
            "capabilityId": self.capability_id,
            "activity": self.identity.document(),
            "revision": {
                "artifactId": self.identity.revision.artifact_id,
                "revision": self.identity.revision.revision,
            },
            "learnerAction": {
                "action": self.identity.learner_action.action,
                "componentId": self.identity.learner_action.component_id,
                "componentSchemaRef": self.identity.learner_action.component_schema_ref,
                "submissionOwner": self.identity.learner_action.submission_owner,
                "submissionEntry": self.identity.learner_action.submission_entry,
            },
            "provenance": [entry.document() for entry in self.identity.provenance],
            "fallback": self.fallback.document() if self.fallback is not None else None,
            "steps": [step.document() for step in self.steps],
            "text": self.text.document() if self.text is not None else None,
            "trace": self.trace_document(),
        }


@dataclass(frozen=True, slots=True)
class RendererSnapshot:
    """What a stored snapshot was rendered with, read back at restore time."""

    artifact_id: str
    revision: int
    renderer: str
    provenance: tuple[SourceProvenance, ...] = ()

    def __post_init__(self) -> None:
        _reference(self.artifact_id, "snapshot artifact", MAX_SOURCE_ID_LENGTH)
        if isinstance(self.revision, bool) or not isinstance(self.revision, int):
            raise LearningUIRendererError("snapshot revision must be an int")
        if self.revision < 0:
            raise LearningUIRendererError("snapshot revision must not be negative")
        if self.renderer not in RENDERER_KINDS:
            raise LearningUIRendererError(
                f"snapshot names an unregistered renderer: {self.renderer}"
            )
        if not isinstance(self.provenance, tuple):
            raise LearningUIRendererError("snapshot provenance must be a tuple")
        for entry in self.provenance:
            if not isinstance(entry, SourceProvenance):
                raise LearningUIRendererError(
                    "snapshot provenance entries must be SourceProvenance"
                )


@dataclass(frozen=True, slots=True)
class RendererRestore:
    """What a snapshot still is, once the tab's binding moved on.

    The artifact, revision, renderer and provenance come back exactly as the
    snapshot named them: an artifact a newer revision replaced is *readable*,
    not degraded to text and not re-rendered as if it were the new one.
    ``read_only`` says this snapshot's local interaction no longer applies.
    """

    reason: str | None
    read_only: bool
    artifact_id: str
    revision: int
    renderer: str
    provenance: tuple[SourceProvenance, ...]

    def __post_init__(self) -> None:
        if self.reason is not None and self.reason not in RESTORE_REASONS:
            raise LearningUIRendererError(
                f"restore reason is not registered: {self.reason}"
            )
        if self.read_only != (self.reason is not None):
            raise LearningUIRendererError(
                "a restored snapshot is read-only exactly when something mismatched"
            )
        _reference(self.artifact_id, "restore artifact", MAX_SOURCE_ID_LENGTH)
        if self.renderer not in RENDERER_KINDS:
            raise LearningUIRendererError(
                f"restore names an unregistered renderer: {self.renderer}"
            )

    def document(self) -> dict[str, Any]:
        return {
            "reason": self.reason,
            "readOnly": self.read_only,
            "artifactId": self.artifact_id,
            "revision": self.revision,
            "renderer": self.renderer,
            "provenance": [entry.document() for entry in self.provenance],
        }


def _candidate_chain(chain: Sequence[str]) -> tuple[str, ...]:
    """The chain to walk: the caller's rungs first, then the registry's own.

    The caller's ``chain`` picks where the walk starts and in what order those
    rungs are tried; it cannot replace the registry's tail. Every rung's
    :attr:`VisualCapability.fallback_ids` are appended breadth-first, so a
    capability the registry already declares as a fallback is never dropped just
    because the caller named only the first one. The last resort is
    :data:`app.services.learning_ui_contract.TEXT_FALLBACK_ID`, so "degrade to
    text" means the same entry no matter which renderer ran out.
    """

    if isinstance(chain, (str, bytes)) or not isinstance(chain, Sequence):
        raise LearningUIRendererError("renderer chain must be a sequence of ids")
    candidates: list[str] = []
    for capability_id in chain:
        _reference(capability_id, "chain capability")
        renderer_for_capability(capability_id)
        if capability_id not in candidates:
            candidates.append(capability_id)
    if not candidates:
        raise LearningUIRendererError("chain must name at least one capability")
    index = 0
    while index < len(candidates):
        capability = capability_by_id(candidates[index])
        if capability is None:
            raise LearningUIRendererError(
                f"chain names an unregistered capability: {candidates[index]}"
            )
        for fallback_id in capability.fallback_ids:
            if fallback_id not in candidates:
                candidates.append(fallback_id)
        index += 1
    if not any(
        renderer_for_capability(capability_id) == TEXT_RENDERER
        for capability_id in candidates
    ):
        candidates.append(TEXT_FALLBACK_ID)
    return tuple(candidates)


def select_renderer(
    identity: RendererIdentity,
    *,
    chain: Sequence[str],
    available: frozenset[str] = frozenset(RENDERER_KINDS),
    failed: frozenset[str] = frozenset(),
    text: TextFallback | None = None,
    capability_reason: str | None = None,
    state_revision: int | None = None,
    fault: str | None = None,
) -> RendererSelection:
    """Walk the registry's chain and keep every rung that was tried.

    ``available`` is what this client can mount; ``failed`` is what just failed
    to render. Both are renderer kinds, because a failure (an iframe that never
    loaded, an SVG the sandbox refused) is a fact about the renderer. Running
    out of rungs is ``no-renderable-content``, not an exception.
    """

    if not isinstance(identity, RendererIdentity):
        raise LearningUIRendererError("selection needs a RendererIdentity")
    if text is not None and not isinstance(text, TextFallback):
        raise LearningUIRendererError("selection text must be a TextFallback")
    usable = _renderer_kinds(available, "available renderers")
    broken = _renderer_kinds(failed, "failed renderers")
    if capability_reason is not None:
        _reference(capability_reason, "capability fallback reason")
    steps: list[RendererStep] = []
    renderer: str | None = None
    capability_id: str | None = None
    chosen_text: TextFallback | None = None
    for candidate in _candidate_chain(chain):
        kind = renderer_for_capability(candidate)
        if kind not in usable:
            steps.append(RendererStep(kind, candidate, "skipped", RENDERER_UNAVAILABLE))
            continue
        if kind in broken:
            steps.append(RendererStep(kind, candidate, "skipped", RENDERER_FAILED))
            continue
        if kind == TEXT_RENDERER and text is None:
            steps.append(RendererStep(kind, candidate, "skipped", NOTHING_RENDERS))
            continue
        steps.append(RendererStep(kind, candidate, "selected"))
        renderer, capability_id = kind, candidate
        chosen_text = text if kind == TEXT_RENDERER else None
        break
    fallback: RendererFallback | None = None
    if chosen_text is not None and not chosen_text.complete:
        fallback = RendererFallback(
            TEXT_INCOMPLETE,
            capability_reason=capability_reason,
            diagnostic=chosen_text.diagnostic,
        )
    elif renderer is None:
        fallback = RendererFallback(
            NOTHING_RENDERS, capability_reason=capability_reason
        )
    elif steps[0].status == "skipped":
        fallback = RendererFallback(
            str(steps[0].reason), capability_reason=capability_reason
        )
    trace = LearningUIRuntimeTrace(
        activity_id=identity.activity.activity_id,
        artifact_id=identity.revision.artifact_id,
        contract_revision=identity.revision.revision,
        state_revision=state_revision,
        fault=fault,
    )
    return RendererSelection(
        renderer=renderer,
        capability_id=capability_id,
        identity=identity,
        fallback=fallback,
        steps=tuple(steps),
        trace=trace,
        text=chosen_text,
    )


def restore_renderer(
    selection: RendererSelection, snapshot: RendererSnapshot
) -> RendererRestore:
    """Say what a snapshot still is; never re-render it through the new one.

    The four mismatches are checked in the order a reader would ask them, and
    the snapshot always keeps its own artifact, revision, renderer and
    provenance — that content is what the learner may still read.
    """

    if not isinstance(selection, RendererSelection):
        raise LearningUIRendererError("restore needs a RendererSelection")
    if not isinstance(snapshot, RendererSnapshot):
        raise LearningUIRendererError("restore needs a RendererSnapshot")
    current = selection.identity.revision
    if snapshot.artifact_id != current.artifact_id:
        reason: str | None = "artifact-mismatch"
    elif snapshot.revision != current.revision:
        reason = "revision-mismatch"
    elif snapshot.renderer != selection.renderer:
        reason = "renderer-mismatch"
    elif snapshot.provenance != selection.identity.provenance:
        reason = "provenance-mismatch"
    else:
        reason = None
    return RendererRestore(
        reason=reason,
        read_only=reason is not None,
        artifact_id=snapshot.artifact_id,
        revision=snapshot.revision,
        renderer=snapshot.renderer,
        provenance=snapshot.provenance,
    )


__all__ = [
    "ACTIVITY_EFFECT",
    "CONTROLLED_HTML_RENDERER",
    "FAMILY_RENDERERS",
    "LearningUIRendererError",
    "MOUNT_CONTROLLED_HTML",
    "MOUNT_KINDS",
    "MOUNT_OPENUI",
    "MOUNT_TEXT",
    "OPENUI_RENDERER",
    "RENDERER_FALLBACK_REASONS",
    "RENDERER_KINDS",
    "RENDERER_MOUNTS",
    "RENDERER_VERSION",
    "RESTORE_REASONS",
    "SELECTION_DOCUMENT_KEYS",
    "SOURCE_KINDS",
    "STATIC_SVG_RENDERER",
    "TEXT_RENDERER",
    "TRACE_RENDERER_KEYS",
    "RendererFallback",
    "RendererIdentity",
    "RendererRestore",
    "RendererSelection",
    "RendererSnapshot",
    "RendererStep",
    "SourceProvenance",
    "TextFallback",
    "read_sources",
    "renderer_for_capability",
    "renderer_for_family",
    "restore_renderer",
    "select_renderer",
    "text_fallback",
    "validate_family_renderers",
    "validate_renderer_mounts",
]
