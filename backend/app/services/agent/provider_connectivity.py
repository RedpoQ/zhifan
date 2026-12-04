"""Whether the selected provider actually answers, asked once at startup (#413).

``capability_snapshot`` used to answer "can the Agent run" from configuration
alone, so a key the provider had already refused stayed "current provider" until
the user sent a message and read the 401. This module owns that one extra fact:
the result of one ``GET /models`` against the provider the next run would use.

Three properties the answer keeps:

* **one attempt per process.** A probe costs a request; startup is not the place
  for a retry loop. :meth:`ProviderConnectivityProbe.start` takes the single
  slot, so a second startup hook in the same process returns ``None`` instead of
  probing again.
* **bounded and off the startup path.** The request gets
  ``provider_probe.PROBE_TIMEOUT_SECONDS`` and runs on a daemon thread: a slow or
  absent endpoint cannot delay business readiness.
* **no chat request.** The probe runs with ``verify_chat=False``: reading the
  model list spends no tokens, which is what makes a startup probe acceptable.

``unknown`` is a first-class value. "Not asked yet" and "asked and refused" are
different states, and a UI that collapses them either alarms before the first
check or promises a working provider it never spoke to.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from threading import RLock, Thread
from typing import TYPE_CHECKING, Callable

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


class ProviderConnectivityProbe:
    """Holds the one startup answer for the provider a run would use."""

    def __init__(
        self,
        *,
        providers: "ProviderConfigService",
        settings: "AgentSettingsService",
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._providers = providers
        self._settings = settings
        self._clock = clock or (lambda: datetime.now(UTC))
        self._lock = RLock()
        self._snapshot = UNKNOWN_CONNECTIVITY
        self._started = False

    def snapshot(self) -> ProviderConnectivity:
        """The last answer; ``unknown`` until :meth:`probe_once` runs."""

        with self._lock:
            return self._snapshot

    def probe_once(self) -> ProviderConnectivity:
        """Ask the selected provider's model list once and publish the answer."""

        result = self._probe()
        with self._lock:
            self._snapshot = result
        if result.status != CONNECTIVITY_UNKNOWN:
            logger.info(
                "provider connectivity: provider=%s status=%s http=%s",
                result.provider_id,
                result.status,
                result.http_status,
            )
        return result

    def start(self) -> Thread | None:
        """Probe on a daemon thread, at most once per process.

        Returns the thread this call started, or ``None`` when the slot was
        already taken - the same "one attempt" rule the runtime assembly follows,
        for the same reason: a repeated startup hook must not re-send the request.
        """

        with self._lock:
            if self._started:
                logger.info(
                    "provider connectivity probe already started in this process; skipping"
                )
                return None
            self._started = True

        def _run() -> None:
            try:
                self.probe_once()
            except Exception as exc:  # noqa: BLE001 - a background thread must not die loudly
                logger.warning(
                    "provider connectivity probe failed: %s", type(exc).__name__
                )

        thread = Thread(target=_run, name="provider-connectivity-probe", daemon=True)
        try:
            thread.start()
        except RuntimeError:
            with self._lock:
                self._started = False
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
    "ProviderConnectivity",
    "ProviderConnectivityProbe",
    "UNKNOWN_CONNECTIVITY",
]
