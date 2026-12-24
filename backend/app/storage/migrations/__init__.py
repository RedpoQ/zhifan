"""Ordered schema migration steps and the contract every step must honour.

The repository keeps `app/storage/schema.sql` plus
`database._migrate_existing_database` as the frozen `0001_baseline` structure
(idempotent structural probing, never replayed from here). Everything added
after that baseline lives in this package, one module per version:

    migrations/__init__.py          this contract + the registry
    migrations/m0002_<name>.py      one step: ``MIGRATION = Migration(...)``

Rules for a step (enforced by ``database._apply_schema_migrations``):

* ``apply(conn)`` runs inside a single ``BEGIN IMMEDIATE`` owned by the runner.
  It must never commit, roll back, or open its own connection.
* Use ``conn.execute(sql)`` per statement. ``conn.executescript`` is forbidden:
  it issues an implicit COMMIT first and would silently split the transaction.
* ``PRAGMA foreign_keys`` stays ON; the runner runs ``PRAGMA foreign_key_check``
  after the step and rolls the whole step back when it finds a violation.
* Steps must be forward-only and self-contained: no reads of live files, no
  network, no imports from ``app.services`` (architecture gate G1) and no
  ``sqlite3.connect`` (G8).
* A step's ``version`` is ``NNNN_snake_name`` with a zero-padded four digit
  prefix; ordering is plain string ordering of that prefix.

Numbers are allocated up front and must not be reused: the runner applies every
registered version that is missing from the ledger, in version order, so a step
registered *after* a higher number has shipped still runs on the next start
(late, not skipped). That is why a Work asks W1 for a number before writing DDL
instead of picking one locally.

A recorded step is immutable. The ledger row carries ``checksum`` — the sha256 of
the bytes of the module file that defines the step, see ``Migration.checksum`` —
and `database._verify_ledger` refuses to start when the code no longer matches
the row. Editing an applied step (even a comment or a docstring) is therefore a
breaking change, exactly like rewriting an applied DDL step would be.
"""
from __future__ import annotations

import hashlib
import re
import sqlite3
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

BASELINE_VERSION = "0001_baseline"
_VERSION_RE = re.compile(r"^\d{4}_[a-z0-9_]+$")


class MigrationFailed(RuntimeError):
    """A registered step could not be applied; the step was rolled back."""

    def __init__(self, version: str, reason: str, *, cause: BaseException | None = None) -> None:
        self.version = version
        self.reason = reason
        super().__init__(f"schema migration {version} failed: {reason}")
        if cause is not None:
            self.__cause__ = cause


@dataclass(frozen=True, slots=True)
class LedgerMismatch:
    """One ledger row that this build cannot vouch for."""

    version: str
    recorded: str | None
    current: str | None
    detail: str


class LedgerDrift(MigrationFailed):
    """The ledger and the code disagree; startup is refused.

    The runner refuses instead of repairing: a recorded step that no longer
    matches its source, or a recorded version this build does not know, means the
    database was written by different code. Replaying, rewriting the row, or
    dropping the ledger would hide that. The message names every offending row so
    the mismatch can be diagnosed without opening the file.
    """

    def __init__(self, mismatches: Sequence[LedgerMismatch]) -> None:
        self.mismatches = tuple(mismatches)
        first = self.mismatches[0]
        listed = "; ".join(
            f"{item.version}: {item.detail} "
            f"(recorded {item.recorded or 'NULL'}, current {item.current or 'not registered'})"
            for item in self.mismatches
        )
        super().__init__(
            first.version,
            "migration ledger does not match this build: "
            f"{listed}; refusing to start",
        )


class MigrationSourceUnavailable(RuntimeError):
    """A step's source file cannot be read, so its checksum is unknown."""


def checksum_of(source: bytes) -> str:
    """The ledger checksum of a source blob."""
    return hashlib.sha256(source).hexdigest()


def module_source_bytes(module_name: str) -> bytes:
    """The bytes of the file that defines ``module_name``.

    The checksum has to be stable across processes and machines, so it is taken
    from the module file itself rather than from ``inspect.getsource``: the AST
    view normalises line endings and depends on the loader being able to answer
    (it cannot for modules imported by a frozen/zipimport loader, and its
    ``OSError`` there is easy to mistake for "no source"). A build that hides
    the file raises ``MigrationSourceUnavailable`` instead of inventing a value.
    """
    module = sys.modules.get(module_name)
    if module is None:
        raise MigrationSourceUnavailable(f"migration module {module_name} is not imported")
    origin = getattr(module, "__file__", None)
    if origin is None:
        raise MigrationSourceUnavailable(
            f"migration module {module_name} has no source file in this build; "
            "the ledger checksum is the sha256 of the module file bytes"
        )
    try:
        return Path(origin).read_bytes()
    except OSError as exc:
        raise MigrationSourceUnavailable(
            f"cannot read migration source {origin}: {exc}"
        ) from exc


def source_checksum(module_name: str) -> str:
    """The ledger checksum of the step defined in ``module_name``."""
    return checksum_of(module_source_bytes(module_name))


@dataclass(frozen=True, slots=True)
class Migration:
    version: str
    name: str
    apply: Callable[[sqlite3.Connection], None]

    def __post_init__(self) -> None:
        if not _VERSION_RE.match(self.version):
            raise ValueError(f"migration version must look like 0002_snake_name: {self.version!r}")

    @property
    def checksum(self) -> str:
        """sha256 of the module file bytes that define this step.

        Recomputed on every read and never cached: the ledger check must compare
        against the code that is on disk *now*, and a cache would keep answering
        with the value from before a file changed.
        """
        return source_checksum(self.apply.__module__)


def _load_registry() -> tuple[Migration, ...]:
    # Imported lazily per module so adding a step is a one-line change and the
    # package stays free of import cycles with app.storage.database.
    from .m0002_activity_observation import MIGRATION as activity_observation
    from .m0003_notes import MIGRATION as notes
    from .m0004_agent_tables import MIGRATION as agent_tables
    from .m0005_goal_planning import MIGRATION as goal_planning
    from .m0006_review_sessions import MIGRATION as review_sessions
    from .m0007_workspace_snapshots import MIGRATION as workspace_snapshots
    from .m0008_note_organization import MIGRATION as note_organization
    from .m0009_review_feedback import MIGRATION as review_feedback
    from .m0010_note_links import MIGRATION as note_links
    from .m0011_backups import MIGRATION as backups
    from .m0012_artifacts import MIGRATION as artifacts
    from .m0013_goal_completion_confirmations import (
        MIGRATION as goal_completion_confirmations,
    )
    from .m0014_answer_attempt_idempotency import (
        MIGRATION as answer_attempt_idempotency,
    )
    from .m0015_agent_providers import MIGRATION as agent_providers
    from .m0016_agent_settings import MIGRATION as agent_settings
    from .m0017_fsrs_cards import MIGRATION as fsrs_cards
    from .m0018_artifact_practice_question import (
        MIGRATION as artifact_practice_question,
    )
    from .m0019_choice_evidence import MIGRATION as choice_evidence
    from .m0020_study_threads import MIGRATION as study_threads
    from .m0021_study_thread_challenge_sequence import (
        MIGRATION as study_thread_challenge_sequence,
    )
    from .m0022_study_thread_bound_challenge import (
        MIGRATION as study_thread_bound_challenge,
    )
    from .m0023_agent_provider_auth_mode import MIGRATION as agent_provider_auth_mode
    from .m0024_note_external_sources import MIGRATION as note_external_sources
    from .m0025_release_review_attempts import MIGRATION as release_review_attempts
    from .m0026_agent_provider_source import MIGRATION as agent_provider_source
    from .m0118_external_record_source_fields import (
        MIGRATION as external_record_source_fields,
    )
    from .m0153_study_thread_objective_binding import (
        MIGRATION as study_thread_objective_binding,
    )
    from .m0285_objective_unbound_questions import (
        MIGRATION as objective_unbound_questions,
    )
    from .m0289_fsrs_card_objective_identity import (
        MIGRATION as fsrs_card_objective_identity,
    )
    from .m0553_document_ingestion_status import MIGRATION as document_ingestion_status
    from .m0574_study_thread_receipt_guards import (
        MIGRATION as study_thread_receipt_guards,
    )
    from .m0576_artifact_revision_cas import MIGRATION as artifact_revision_cas
    from .m0577_pack_card_release_identity import (
        MIGRATION as pack_card_release_identity,
    )
    from .m0578_state_invariants import MIGRATION as state_invariants
    from .m0579_study_thread_current_bindings import (
        MIGRATION as study_thread_current_bindings,
    )
    from .m0580_retained_revision_bindings import (
        MIGRATION as retained_revision_bindings,
    )
    from .m0581_provider_call_source import MIGRATION as provider_call_source
    from .m0759_chunks_fts_trigram import MIGRATION as chunks_fts_trigram
    from .m0797_hint_recorded import MIGRATION as hint_recorded
    from .m0826_direct_call_sources import MIGRATION as direct_call_sources
    from .m0853_answer_attempt_reviews import MIGRATION as answer_attempt_reviews
    from .m0865_memory_recall_controls import MIGRATION as memory_recall_controls
    from .m0872_timed_self_tests import MIGRATION as timed_self_tests
    from .m0876_artifact_revision_append import MIGRATION as artifact_revision_append
    from .m0877_provider_call_cached_tokens import (
        MIGRATION as provider_call_cached_tokens,
    )
    from .m1186_note_source_anchors import MIGRATION as note_source_anchors
    from .m1228_explainer_generation_sessions import (
        MIGRATION as explainer_generation_sessions,
    )
    from .m1229_practice_pack_generation_sessions import (
        MIGRATION as practice_pack_generation_sessions,
    )

    return (
        activity_observation,
        notes,
        agent_tables,
        goal_planning,
        review_sessions,
        workspace_snapshots,
        note_organization,
        review_feedback,
        note_links,
        backups,
        artifacts,
        goal_completion_confirmations,
        answer_attempt_idempotency,
        agent_providers,
        agent_settings,
        fsrs_cards,
        artifact_practice_question,
        choice_evidence,
        study_threads,
        study_thread_challenge_sequence,
        study_thread_bound_challenge,
        agent_provider_auth_mode,
        note_external_sources,
        release_review_attempts,
        agent_provider_source,
        external_record_source_fields,
        study_thread_objective_binding,
        objective_unbound_questions,
        fsrs_card_objective_identity,
        document_ingestion_status,
        study_thread_receipt_guards,
        artifact_revision_cas,
        pack_card_release_identity,
        state_invariants,
        study_thread_current_bindings,
        retained_revision_bindings,
        provider_call_source,
        chunks_fts_trigram,
        hint_recorded,
        direct_call_sources,
        answer_attempt_reviews,
        memory_recall_controls,
        timed_self_tests,
        artifact_revision_append,
        provider_call_cached_tokens,
        note_source_anchors,
        explainer_generation_sessions,
        practice_pack_generation_sessions,
    )


def registered() -> tuple[Migration, ...]:
    """Every known step in ascending version order."""
    migrations = _load_registry()
    versions = [migration.version for migration in migrations]
    if len(set(versions)) != len(versions):
        raise ValueError("duplicate migration version registered")
    return tuple(sorted(migrations, key=lambda migration: migration.version))


def baseline_and_steps() -> Sequence[str]:
    """Every version the current code expects, for diagnostics and tests."""
    return (BASELINE_VERSION, *(migration.version for migration in registered()))


def created_tables() -> frozenset[str]:
    """Every table the registered steps create.

    A step may expose ``TABLES``; schema tests use this to assert "the upgrade
    added exactly the expected tables" without hardcoding a list that rots as
    soon as another Work registers a step.
    """
    tables: set[str] = set()
    for migration in registered():
        module = sys.modules[migration.apply.__module__]
        tables.update(getattr(module, "TABLES", ()))
    return frozenset(tables)
