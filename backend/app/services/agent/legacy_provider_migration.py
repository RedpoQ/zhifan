"""The one-time import of the legacy desktop ``llm`` section into a provider row.

This is the **only** writer that is allowed to turn the old configuration into
provider configuration, and it runs once, at startup, in the desktop branch
(``app/main.py``), after the legacy plaintext-credential migration. Request paths
never call it: a GET that migrated would be a write on the read path
(invariant 4).

Why the mark and not "the provider table is empty":

* an installed user who deletes every provider on purpose must not get the old
  key migrated back on the next start. The ``legacy_desktop_llm_migrated_at``
  mark in ``agent_settings`` is the condition; emptiness is not.
* a failed attempt writes **no** mark, so the next start retries. An import
  writes the provider row and the mark in one transaction.
* a completed skip also writes the mark. An existing provider, disabled legacy
  configuration, or an untouched default closes the import decision.

Cross-resource order follows ``ProviderConfigService.create`` (contract §6):

1. read the old secret (read-only — the old files are never modified);
2. write the new credential file through ``secret_store`` (staging + atomic
   rename + verify), remembering exactly what this run wrote;
3. inside one ``BEGIN IMMEDIATE``: insert the provider row, claim the selection if
   nothing is selected, write the mark;
4. on failure, remove only the file this run wrote and only while it still holds
   this run's value; the legacy stores are untouched.

The credential is **copied**, never moved, and the target is rebound from
``{provider: deepseek, base_url}`` to ``{provider: <id>, base_url}`` so the new
chain's "a key is only sent to the endpoint it was saved for" rule still holds.
A file already sitting at the destination that this run did not write is never
overwritten: the provider is created without a credential and the log asks for
the key again.
"""

from __future__ import annotations

import json
import logging
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from app.services import desktop_config_service, secret_store
from app.services.agent.provider_service import (
    AUTH_MODE_API_KEY,
    PROVIDER_SOURCE_LEGACY_MIGRATION,
    ProviderConfigService,
    ProviderModel,
)
from app.services.agent.settings_service import AgentSettingsService
from app.storage import agent_repository as repo
from app.storage.database import connection, readonly_connection

logger = logging.getLogger(__name__)

MIGRATION_MIGRATED = "migrated"
MIGRATION_FAILED = "failed"
MIGRATION_SKIPPED_ALREADY_MIGRATED = "skipped_already_migrated"
MIGRATION_SKIPPED_PROVIDERS_EXIST = "skipped_providers_exist"
MIGRATION_SKIPPED_DISABLED = "skipped_disabled"
MIGRATION_SKIPPED_NO_LEGACY_CONFIG = "skipped_no_legacy_config"
MIGRATION_SKIPPED_NO_DATABASE = "skipped_no_database"

#: What happened to the credential, reported without ever naming its value.
CREDENTIAL_COPIED = "copied"
CREDENTIAL_ABSENT = "absent"
CREDENTIAL_NEEDS_REENTRY = "needs_reentry"
#: Internal outcome: the copy failed in a way that must retry instead of
#: silently creating an uncredentialed provider.
CREDENTIAL_FAILED = "failed"

MIGRATION_PROVIDER_KIND = "api_key"
MIGRATION_PROVIDER_PROTOCOL = "openai-compatible"


@dataclass(frozen=True, slots=True)
class LegacyMigrationOutcome:
    """What the startup migration did; safe to log (no key material)."""

    status: str
    provider_id: str | None = None
    credential: str | None = None
    detail: str | None = None

    @property
    def migrated(self) -> bool:
        return self.status == MIGRATION_MIGRATED


def migrate_legacy_desktop_llm(
    *,
    db_path: Path | str,
    providers: ProviderConfigService | None = None,
    clock: Callable[[], datetime] | None = None,
) -> LegacyMigrationOutcome:
    """Import the legacy ``llm`` section once; never raise (startup continues)."""

    resolved_clock = clock or (lambda: datetime.now(UTC))
    now = resolved_clock()
    stamp = now.astimezone(UTC).isoformat()
    path = Path(db_path)
    service = providers or ProviderConfigService(db_path=path, clock=resolved_clock)

    if not path.exists():
        # No database yet: nothing to write into. Startup creates it right after
        # this hook, and the next start performs the import.
        return LegacyMigrationOutcome(MIGRATION_SKIPPED_NO_DATABASE)

    state = AgentSettingsService(db_path=path, clock=resolved_clock).state()
    if state.legacy_migrated_at:
        return LegacyMigrationOutcome(MIGRATION_SKIPPED_ALREADY_MIGRATED)

    read_failure = None
    try:
        legacy = desktop_config_service.load_config(strict=True).llm
    except (OSError, TypeError, ValueError, secret_store.SecretStoreError) as exc:
        legacy = None
        read_failure = type(exc).__name__

    skip_status = None
    if legacy is not None:
        if not _is_meaningful(legacy):
            skip_status = MIGRATION_SKIPPED_NO_LEGACY_CONFIG
        elif not legacy.enabled:
            skip_status = MIGRATION_SKIPPED_DISABLED

    # Record a completed decision before copying a credential. The import
    # transaction checks again in case another writer wins during the copy.
    try:
        with connection(path) as conn:
            conn.execute("BEGIN IMMEDIATE")
            skipped = _record_skip(conn, stamp=stamp, status=skip_status)
    except (sqlite3.Error, OSError) as exc:
        logger.warning("legacy desktop llm migration decision failed (%s)", type(exc).__name__)
        return LegacyMigrationOutcome(MIGRATION_FAILED, detail=type(exc).__name__)
    if skipped is not None:
        logger.info("legacy desktop llm was not imported: %s", skipped.status)
        return skipped
    if legacy is None:
        logger.warning("legacy desktop llm migration could not read configuration (%s)", read_failure)
        return LegacyMigrationOutcome(MIGRATION_FAILED, detail=read_failure)

    provider_id = legacy.provider
    catalog = desktop_config_service.get_provider_defaults(provider_id)
    secret = legacy.api_key.strip()
    target = service.credential_target(provider_id, legacy.base_url)
    credential_ref, credential_state, written = _copy_credential(
        service,
        db_path=path,
        provider_id=provider_id,
        secret=secret or None,
        target=target,
    )
    if credential_state == CREDENTIAL_FAILED:
        return LegacyMigrationOutcome(
            MIGRATION_FAILED, provider_id=provider_id, detail="credential copy failed"
        )
    if credential_state == CREDENTIAL_NEEDS_REENTRY and secret:
        logger.warning(
            "legacy desktop credential for provider %s was not imported: the target "
            "already holds a credential this migration did not write; re-enter the key",
            provider_id,
        )

    outcome = _write_provider_row(
        path,
        provider_id=provider_id,
        name=catalog.name,
        base_url=legacy.base_url,
        model=legacy.model,
        credential_ref=credential_ref,
        stamp=stamp,
        written=written,
    )
    if outcome.status == MIGRATION_MIGRATED:
        # The registry mirrors the table; startup already built it, so it has to
        # be refreshed or the new provider would only be runnable after a restart.
        service.sync_registry()
        logger.info(
            "legacy desktop llm imported as agent provider %s (credential: %s)",
            provider_id,
            credential_state,
        )
        return LegacyMigrationOutcome(
            MIGRATION_MIGRATED, provider_id=provider_id, credential=credential_state
        )
    if outcome.status != MIGRATION_FAILED:
        # A skip leaves this copy unused unless a concurrent writer references
        # it. The failure path already checks and rolls back its own copy.
        _rollback_credential(written, db_path=path, provider_id=provider_id)
    if outcome.status == MIGRATION_SKIPPED_PROVIDERS_EXIST:
        logger.info(
            "legacy desktop llm was not imported: agent providers already exist"
        )
    return outcome


# ---------------------------------------------------------------------------
# Credential copy
# ---------------------------------------------------------------------------


def _copy_credential(
    service: ProviderConfigService,
    *,
    db_path: Path,
    provider_id: str,
    secret: str | None,
    target: dict[str, str],
) -> tuple[str | None, str, tuple[Path, secret_store.StoredSecret] | None]:
    """Copy the legacy secret to the provider's own file; never overwrite blindly.

    Returns ``(credential_ref, state, written)`` where ``written`` remembers the
    single artifact this run created so a failed commit can undo exactly that.
    """

    if not secret:
        return None, CREDENTIAL_ABSENT, None
    ref = f"secret:agent/{provider_id}"
    try:
        destination = service.credential_path(provider_id)
    except Exception as exc:  # noqa: BLE001 - an unusable id must not block startup
        logger.warning("legacy credential could not be migrated: %s", type(exc).__name__)
        return None, CREDENTIAL_NEEDS_REENTRY, None

    if destination.exists():
        existing = _load_existing(destination)
        if existing is not None and existing.secret == secret and existing.target == target:
            # The crash window between "file written" and "row committed"; this
            # file is already the value this migration would write.
            return ref, CREDENTIAL_COPIED, None
        # A file this migration did not write is somebody else's key. Creating
        # the provider without a credential is recoverable; overwriting is not.
        return None, CREDENTIAL_NEEDS_REENTRY, None

    try:
        secret_store.save_secret(destination, secret, target)
        written = _load_existing(destination)
    except secret_store.SecretStoreError as exc:
        # No provider row is created: losing the key by writing a row without it
        # and then marking the migration done would be unrecoverable. The failed
        # write may still have left a file behind, so discard it while it is
        # recognisably ours.
        _discard_matching(
            destination, secret=secret, target=target, db_path=db_path, provider_id=provider_id
        )
        logger.warning(
            "legacy desktop credential could not be copied for provider %s: %s",
            provider_id,
            type(exc).__name__,
        )
        return None, CREDENTIAL_FAILED, None
    if written is None or written.secret != secret or written.target != target:
        logger.warning(
            "legacy desktop credential copy for provider %s could not be verified",
            provider_id,
        )
        return None, CREDENTIAL_FAILED, None
    return ref, CREDENTIAL_COPIED, (destination, written)


def _load_existing(path: Path) -> secret_store.StoredSecret | None:
    """The credential record at ``path``, or ``None`` when absent/unreadable.

    An unreadable file is reported as absent, never as "mine": the only caller
    that writes must not treat a file it cannot read as its own artifact.
    """

    try:
        return secret_store.load_record(path)
    except secret_store.SecretStoreError:
        return None


def _rollback_credential(
    written: tuple[Path, secret_store.StoredSecret] | None,
    *,
    db_path: Path,
    provider_id: str,
) -> None:
    """Delete only the file this run wrote, and only while nothing depends on it.

    Two guards, the same pair ``ProviderConfigService._rollback_credential`` uses
    (a missing one is how a concurrent start loses the user's key):

    * the file on disk must still be exactly what this call wrote — otherwise
      another writer owns it;
    * no *committed* provider row may reference the path. Two processes can pass
      the "not migrated yet" checks together and write the same copy; the winner
      commits the row and the mark, and the loser's cleanup must leave the file
      the winner now points at. Deleting it would leave ``credential_ref``
      dangling with the mark set — never retried, permanently ``no_credential``.
    """

    if written is None:
        return
    path, record = written
    current = _load_existing(path)
    if current is None:
        return  # already gone; nothing to undo
    if current.secret != record.secret or current.target != record.target:
        logger.warning(
            "not rolling back the migrated credential: another writer owns the file"
        )
        return
    if _row_references_credential(db_path, provider_id):
        logger.warning(
            "not rolling back the migrated credential of provider %s: a committed "
            "provider row references it",
            provider_id,
        )
        return
    _delete(path)


def _discard_matching(
    path: Path, *, secret: str, target: dict[str, str], db_path: Path, provider_id: str
) -> None:
    """Remove a half-written copy, but only while it holds our value and nobody claims it."""

    current = _load_existing(path)
    if current is None or current.secret != secret or current.target != target:
        return
    if _row_references_credential(db_path, provider_id):
        return
    _delete(path)


def _row_references_credential(db_path: Path, provider_id: str) -> bool:
    """Whether a committed provider row points at this provider's credential file.

    Fails closed: if the database cannot be read, the file is kept. A stray
    credential copy is recoverable; a dangling ``credential_ref`` behind a written
    migration mark is not.
    """

    try:
        with readonly_connection(db_path) as conn:
            row = repo.get_agent_provider(conn, provider_id)
    except (sqlite3.Error, OSError):
        return True
    return bool(row is not None and row["credential_ref"])


def _delete(path: Path) -> None:
    try:
        secret_store.delete_secret(path)
    except secret_store.SecretStoreError as exc:
        logger.warning("migrated credential could not be rolled back: %s", exc)


# ---------------------------------------------------------------------------
# Row + mark in one transaction
# ---------------------------------------------------------------------------


def _record_skip(
    conn: sqlite3.Connection, *, stamp: str, status: str | None = None
) -> LegacyMigrationOutcome | None:
    row = repo.get_agent_settings(conn)
    if row is not None and row["legacy_desktop_llm_migrated_at"]:
        return LegacyMigrationOutcome(MIGRATION_SKIPPED_ALREADY_MIGRATED)
    if status is None and repo.count_agent_providers(conn) > 0:
        status = MIGRATION_SKIPPED_PROVIDERS_EXIST
    if status is None:
        return None
    repo.mark_legacy_desktop_llm_migrated(conn, at=stamp)
    return LegacyMigrationOutcome(status)


def _write_provider_row(
    db_path: Path,
    *,
    provider_id: str,
    name: str,
    base_url: str,
    model: str,
    credential_ref: str | None,
    stamp: str,
    written: tuple[Path, secret_store.StoredSecret] | None,
) -> LegacyMigrationOutcome:
    """Insert row + selection + mark in one transaction (no partial migration)."""

    try:
        with connection(db_path) as conn:
            conn.execute("BEGIN IMMEDIATE")
            skipped = _record_skip(conn, stamp=stamp)
            if skipped is not None:
                return skipped
            repo.insert_agent_provider(
                conn,
                id=provider_id,
                name=name,
                kind=MIGRATION_PROVIDER_KIND,
                protocol=MIGRATION_PROVIDER_PROTOCOL,
                base_url=base_url.strip().rstrip("/"),
                credential_ref=credential_ref,
                # Only the model the old card actually selected: the built-in
                # catalog lists models this endpoint may not serve, and inventing
                # entries would be fabricating data (ADR §5.2).
                models_json=_models_json(model),
                current_model_id=model,
                created_at=stamp,
                updated_at=stamp,
                # The old section was always a key-based provider (its card asked
                # for an API key). Writing the declaration here keeps the row out
                # of the "pre-0023, let the inference guess" bucket, so the
                # settings screen can say what it is (#413). A legacy config
                # without a key still declares ``api_key``: that is the fail-closed
                # reading (`missing_credential`), not a silent keyless opt-in.
                auth_mode=AUTH_MODE_API_KEY,
                # The one writer that produces an import-sourced row (0026).
                source=PROVIDER_SOURCE_LEGACY_MIGRATION,
            )
            repo.set_active_provider_if_unset(
                conn, provider_id=provider_id, updated_at=stamp
            )
            repo.mark_legacy_desktop_llm_migrated(conn, at=stamp)
            conn.commit()
            return LegacyMigrationOutcome(MIGRATION_MIGRATED, provider_id=provider_id)
    except BaseException as exc:  # noqa: BLE001 - startup must not be blocked
        _rollback_credential(written, db_path=db_path, provider_id=provider_id)
        logger.warning(
            "legacy desktop llm migration failed (%s); it will be retried at the next start",
            type(exc).__name__,
        )
        return LegacyMigrationOutcome(
            MIGRATION_FAILED, provider_id=provider_id, detail=type(exc).__name__
        )


# ---------------------------------------------------------------------------
# Legacy shape
# ---------------------------------------------------------------------------


def _is_meaningful(llm) -> bool:
    """Does the old section hold anything a user chose (not just defaults)?

    ``load_config`` normalizes blanks to catalog defaults, so "has a key, or moved
    away from the defaults" is the honest test. A stock, untouched config must not
    produce a provider row.
    """

    if (llm.api_key or "").strip():
        return True
    defaults = desktop_config_service.get_provider_defaults(llm.provider)
    return (
        (llm.base_url or "").rstrip("/") != defaults.default_base_url.rstrip("/")
        or (llm.model or "") != defaults.default_model
    )


def _models_json(model: str) -> str:
    return json.dumps(
        [ProviderModel(id=model, name=model).public_view()], ensure_ascii=False
    )


__all__ = [
    "CREDENTIAL_ABSENT",
    "CREDENTIAL_COPIED",
    "CREDENTIAL_NEEDS_REENTRY",
    "MIGRATION_FAILED",
    "MIGRATION_MIGRATED",
    "MIGRATION_SKIPPED_ALREADY_MIGRATED",
    "MIGRATION_SKIPPED_DISABLED",
    "MIGRATION_SKIPPED_NO_DATABASE",
    "MIGRATION_SKIPPED_NO_LEGACY_CONFIG",
    "MIGRATION_SKIPPED_PROVIDERS_EXIST",
    "LegacyMigrationOutcome",
    "migrate_legacy_desktop_llm",
]
