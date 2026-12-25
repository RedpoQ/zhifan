"""Cache the selected provider’s bounded, model-list-only connectivity probe."""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from threading import RLock, Thread
from typing import TYPE_CHECKING

if TYPE_CHECKING:  # pragma: no cover - typing only
    from app.services.agent.provider_service import ProviderConfigService
    from app.services.agent.settings_service import AgentSettingsService

logger = logging.getLogger(__name__)

CONNECTIVITY_UNKNOWN = "unknown"
CONNECTIVITY_REACHABLE = "reachable"
CONNECTIVITY_UNREACHABLE = "unreachable"
CONNECTIVITY_STATUSES = frozenset(
    {CONNECTIVITY_UNKNOWN, CONNECTIVITY_REACHABLE, CONNECTIVITY_UNREACHABLE}
)


@dataclass(frozen=True, slots=True)
class ProviderConnectivity:
    """What one ``GET /models`` against the selected provider observed.

    ``provider_id`` is the provider the probe actually asked, which is not always
    the active one: the user can switch providers after startup, and a report
    about the previous provider must not be read as the new one's state.
    """

    status: str = CONNECTIVITY_UNKNOWN
    provider_id: str | None = None
    provider_name: str = ""
    http_status: int | None = None
    message: str = ""
    checked_at: str | None = None

    def to_wire(self) -> dict[str, object]:
        return {
            "status": self.status,
            "providerId": self.provider_id,
            "providerName": self.provider_name,
            "httpStatus": self.http_status,
            "message": self.message,
            "checkedAt": self.checked_at,
        }


UNKNOWN_CONNECTIVITY = ProviderConnectivity()
CONNECTIVITY_TTL = timedelta(minutes=1)


class ProviderConnectivityProbe:
    """Warm on startup, then refresh an expired answer on the next read."""

    def __init__(
        self,
        *,
        providers: ProviderConfigService,
        settings: AgentSettingsService,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._providers = providers
        self._settings = settings
        self._clock = clock or (lambda: datetime.now(UTC))
        self._lock = RLock()
        self._snapshot = UNKNOWN_CONNECTIVITY
        self._in_flight = False
        self._expires_at: datetime | None = None

    def snapshot(self) -> ProviderConnectivity:
        """Read a fresh answer, or trigger a refresh and report unknown."""

        with self._lock:
            if self._expires_at is None or self._clock() < self._expires_at:
                return self._snapshot
        try:
            self.start()
        except RuntimeError as exc:
            logger.warning("provider connectivity probe could not start: %s", type(exc).__name__)
        return UNKNOWN_CONNECTIVITY

    def probe_once(self) -> ProviderConnectivity:
        """Ask the selected provider's model list once and publish the answer."""

        result = self._probe()
        with self._lock:
            self._snapshot = result
            self._expires_at = self._clock() + CONNECTIVITY_TTL
        if result.status != CONNECTIVITY_UNKNOWN:
            logger.info(
                "provider connectivity: provider=%s status=%s http=%s",
                result.provider_id,
                result.status,
                result.http_status,
            )
        return result

    def start(self) -> Thread | None:
        """Start one background probe when there is no fresh result."""

        with self._lock:
            if self._in_flight or (
                self._expires_at is not None and self._clock() < self._expires_at
            ):
                return None
            self._in_flight = True

        def _run() -> None:
            try:
                self.probe_once()
            except Exception as exc:  # noqa: BLE001 - a background thread must not die loudly
                logger.warning(
                    "provider connectivity probe failed: %s", type(exc).__name__
                )
                with self._lock:
                    self._snapshot = UNKNOWN_CONNECTIVITY
                    self._expires_at = self._clock() + CONNECTIVITY_TTL
            finally:
                with self._lock:
                    self._in_flight = False

        thread = Thread(target=_run, name="provider-connectivity-probe", daemon=True)
        try:
            thread.start()
        except RuntimeError:
            with self._lock:
                self._in_flight = False
                self._expires_at = self._clock()
            raise
        return thread

    # -- internals -------------------------------------------------------
    def _probe(self) -> ProviderConnectivity:
        provider_id = self._selected_provider_id()
        if provider_id is None:
            # Nothing is selected: there is no provider to ask. Reporting
            # ``unknown`` keeps "no configuration" (``reason``) and "refused" apart.
            return UNKNOWN_CONNECTIVITY
        try:
            probe = self._providers.test_connection(provider_id, verify_chat=False)
        except Exception as exc:  # noqa: BLE001 - the read must always answer
            logger.warning(
                "provider connectivity probe skipped (provider=%s): %s",
                provider_id,
                type(exc).__name__,
            )
            return UNKNOWN_CONNECTIVITY
        return ProviderConnectivity(
            status=(
                CONNECTIVITY_REACHABLE if probe.reachable else CONNECTIVITY_UNREACHABLE
            ),
            provider_id=probe.provider_id or provider_id,
            provider_name=probe.provider_name,
            http_status=probe.http_status,
            message=probe.message,
            checked_at=self._clock().astimezone(UTC).isoformat(),
        )

    def _selected_provider_id(self) -> str | None:
        """The provider a run without ``profileId`` would use (never guessed here)."""

        try:
            candidate_ids = [config.id for config in self._providers.list()]
        except Exception as exc:  # noqa: BLE001 - an unreadable table is "nothing to ask"
            logger.warning(
                "provider connectivity probe skipped: %s", type(exc).__name__
            )
            return None
        return self._settings.selection(candidate_ids).selected_provider_id


__all__ = [
    "CONNECTIVITY_REACHABLE",
    "CONNECTIVITY_STATUSES",
    "CONNECTIVITY_UNKNOWN",
    "CONNECTIVITY_UNREACHABLE",
    "UNKNOWN_CONNECTIVITY",
    "ProviderConnectivity",
    "ProviderConnectivityProbe",
]
