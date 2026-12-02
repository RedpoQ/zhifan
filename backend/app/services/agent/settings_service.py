"""The one owner of "which provider a run uses" and of the migration mark.

Why this module exists: after the config unification there are two facts about
the Agent that belong to no single provider row — the **active provider** and
**whether the legacy desktop ``llm`` section was already imported** — and they
had no home. ``agent_providers`` is a list; ``config.json`` is the thing being
retired. Migration 0016 adds one ``agent_settings`` row for them.

Rules this module keeps:

* **one write entry.** ``PUT /agent/active-provider`` reaches :meth:`set_active`;
  deleting a provider clears the selection through the foreign key
  (``ON DELETE SET NULL``), not through a second write path. Provider creation
  claims the selection only through the same conditional SQL primitive
  (``repo.set_active_provider_if_unset``): the first provider becomes usable and
  a later one never steals what the user already sees.
* **the selection is never guessed.** :func:`resolve_selection` is the single
  place that decides "active, else the only candidate, else nothing". No id
  ordering, no first row, no "most recently used".
* **reads cannot fail the product.** A capability read runs against whatever
  database the process has: a missing file, or a database migrated before 0016,
  reads as "nothing selected" instead of a 500 (invariant 4 — a read must not
  write, and must not migrate either).
* SQL stays in ``app/storage/agent_repository.py``; this module decides rules,
  transaction boundaries and shape.
* **one reason vocabulary.** :func:`resolve_reason` is the only ordering of
  "why is no model usable"; :data:`REASONS` is the only value set. AI features
  that talk to a model endpoint ask ``app/services/model_access.py``, which
  answers with these same values instead of inventing a fifth wording.
"""

from __future__ import annotations

import logging
import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from threading import RLock
from typing import Callable, Iterable, Sequence

from app.services.agent.provider_service import ProviderNotFound
from app.storage import agent_repository as repo
from app.storage.database import connection, readonly_connection

logger = logging.getLogger(__name__)

#: The single settings row's identity (``CHECK(id = 'agent')`` in 0016).
AGENT_SETTINGS_ID = repo.AGENT_SETTINGS_ID

# ---------------------------------------------------------------------------
# The one ``reason`` vocabulary
# ---------------------------------------------------------------------------
#
# Every surface that has to say "no model is available, and here is why" answers
# with one of these values: the capability endpoint, a refused run, and the AI
# features that call a model endpoint (``app/services/model_access.py``). They are
# *machine-readable*: the UI turns the value into one actionable sentence instead
# of showing the server's prose. Codes on the wire stay frozen
# (``MODEL_NOT_CONFIGURED`` / 503); ``reason`` is the only thing that may grow.
#
# The order in :func:`resolve_reason` is the order the user can act in: a missing
# runtime is not fixed by adding a key, and "two providers, none chosen" is not
# fixed by filling a credential form.
#
# ``runtime_loading`` is the transient version of ``no_runtime``: the startup
# assembly of the real runtime runs in the background, so a read that lands in
# that window is not a verdict. It is its own value because "try again in a
# moment" and "this build has no runtime" ask the user different things - and
# only the first one fixes itself without a restart.
REASON_RUNTIME_LOADING = "runtime_loading"
REASON_NO_RUNTIME = "no_runtime"
REASON_NO_PROFILE = "no_profile"
REASON_NO_ACTIVE_PROVIDER = "no_active_provider"
REASON_NO_CREDENTIAL = "no_credential"

#: Every reason this module can produce, most-blocking first.
REASONS = (
    REASON_RUNTIME_LOADING,
    REASON_NO_RUNTIME,
    REASON_NO_PROFILE,
    REASON_NO_ACTIVE_PROVIDER,
    REASON_NO_CREDENTIAL,
)

_WRITE_LOCK = RLock()


@dataclass(frozen=True, slots=True)
class AgentSettingsState:
    """The persisted settings row, or the empty state when there is none."""

    active_provider_id: str | None = None
    legacy_migrated_at: str | None = None


@dataclass(frozen=True, slots=True)
class Selection:
    """What a run without ``profileId`` would use, and why.

    ``active_provider_id`` is the raw stored value (``None`` when the user has
    not chosen); ``selected_provider_id`` is the resolved candidate. They differ
    for the single-candidate fallback, which is why both are reported.
    """

    candidate_ids: tuple[str, ...] = ()
    active_provider_id: str | None = None
    selected_provider_id: str | None = None
    reason: str | None = None

    @property
    def ready(self) -> bool:
        return self.selected_provider_id is not None


def resolve_reason(
    *,
    runtime_ready: bool,
    profile_ready: bool,
    selected_provider_id: str | None,
    credential_ready: bool,
    runtime_loading: bool = False,
) -> str | None:
    """Why the selected provider cannot run, or ``None`` when nothing blocks.

    The one ordering (most-blocking first). Callers pass facts, never repeat the
    chain: the capability endpoint answers for a run, and
    :mod:`app.services.model_access` answers for a model call (a model endpoint
    needs no agent runtime, so that caller passes ``runtime_ready=True`` and
    explains why).

    ``runtime_loading`` refines the outer fact only: while the background
    assembly runs, the answer is ``runtime_loading`` instead of ``no_runtime``,
    because the state is transient. A caller that does not track assembly (the
    model-call path, a composition that installs its own adapter) keeps the
    default and its existing answers.
    """

    if not runtime_ready:
        return REASON_RUNTIME_LOADING if runtime_loading else REASON_NO_RUNTIME
    if not profile_ready:
        return REASON_NO_PROFILE
    if selected_provider_id is None:
        return REASON_NO_ACTIVE_PROVIDER
    if not credential_ready:
        return REASON_NO_CREDENTIAL
    return None


def resolve_selection(
    candidate_ids: Iterable[str], active_provider_id: str | None
) -> Selection:
    """Decide the provider of a run that names none — without guessing.

    Order (ADR §4.2): the stored active provider when it is a candidate; the
    only candidate when there is exactly one; otherwise nothing, with
    ``no_active_provider``. Two providers and no selection is a legitimate state
    the settings screen must resolve, not something to infer from id order.
    """

    candidates = tuple(candidate_ids)
    active = active_provider_id if active_provider_id in candidates else None
    if not candidates:
        return Selection(candidate_ids=candidates, active_provider_id=active_provider_id,
                         reason=REASON_NO_PROFILE)
    if active is not None:
        return Selection(
            candidate_ids=candidates,
            active_provider_id=active_provider_id,
            selected_provider_id=active,
        )
    if len(candidates) == 1:
        return Selection(
            candidate_ids=candidates,
            active_provider_id=active_provider_id,
            selected_provider_id=candidates[0],
        )
    return Selection(
        candidate_ids=candidates,
        active_provider_id=active_provider_id,
        reason=REASON_NO_ACTIVE_PROVIDER,
    )


class AgentSettingsService:
    """Read/write access to the single ``agent_settings`` row."""

    def __init__(
        self,
        *,
        db_path: Path | str,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._db_path = Path(db_path)
        self._clock = clock or (lambda: datetime.now(UTC))

    # -- reads -----------------------------------------------------------
    def state(self) -> AgentSettingsState:
        """The stored facts; an absent file/table/row reads as "nothing yet"."""

        try:
            with readonly_connection(self._db_path) as conn:
                row = repo.get_agent_settings(conn)
        except (sqlite3.Error, OSError) as exc:
            # A database from before 0016, or none at all: the Agent simply has
            # no selection. Reporting that is honest; failing the read is not.
            logger.debug("agent settings are unavailable: %s", exc)
            return AgentSettingsState()
        if row is None:
            return AgentSettingsState()
        return AgentSettingsState(
            active_provider_id=row.get("active_provider_id"),
            legacy_migrated_at=row.get("legacy_desktop_llm_migrated_at"),
        )

    def active_provider_id(self) -> str | None:
        return self.state().active_provider_id

    def selection(self, candidate_ids: Iterable[str]) -> Selection:
        """The resolved selection over the given candidates (the registry's view)."""

        return resolve_selection(candidate_ids, self.state().active_provider_id)

    # -- writes ----------------------------------------------------------
    def set_active(self, provider_id: str | None) -> str | None:
        """The only entry that changes the selection (``PUT /agent/active-provider``).

        The provider is validated **inside** the write transaction, so a provider
        deleted concurrently cannot be reselected afterwards, and a rejected
        request writes nothing (not even the lazily created row).
        """

        now = self._text()
        with _WRITE_LOCK:
            with connection(self._db_path) as conn:
                conn.execute("BEGIN IMMEDIATE")
                if provider_id is not None and repo.get_agent_provider(conn, provider_id) is None:
                    raise ProviderNotFound(
                        f"provider '{provider_id}' is not configured",
                        detail={"providerId": provider_id},
                    )
                repo.set_active_provider(conn, provider_id=provider_id, updated_at=now)
                conn.commit()
        return provider_id

    # -- helpers ---------------------------------------------------------
    def _text(self) -> str:
        return self._clock().astimezone(UTC).isoformat()


def candidate_ids(profiles: Sequence[object]) -> tuple[str, ...]:
    """Profile ids of the runtime's candidate view, in a stable order."""

    return tuple(getattr(profile, "profile_id") for profile in profiles)


__all__ = [
    "AGENT_SETTINGS_ID",
    "AgentSettingsService",
    "AgentSettingsState",
    "REASON_NO_ACTIVE_PROVIDER",
    "REASON_NO_CREDENTIAL",
    "REASON_NO_PROFILE",
    "REASON_NO_RUNTIME",
    "REASON_RUNTIME_LOADING",
    "REASONS",
    "Selection",
    "candidate_ids",
    "resolve_reason",
    "resolve_selection",
]
