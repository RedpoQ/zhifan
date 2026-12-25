"""Read-side contract for the frozen ``instrument_snapshot_json`` column."""
from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Literal

SnapshotState = Literal["missing", "malformed", "ok"]


@dataclass(frozen=True, slots=True)
class InstrumentSnapshot:
    state: SnapshotState
    data: dict[str, Any]

    @property
    def ok(self) -> bool:
        return self.state == "ok"

    def mapping(self, *keys: str) -> dict[str, Any]:
        value: object = self.data
        for key in keys:
            value = value.get(key) if isinstance(value, dict) else None
            if isinstance(value, str) and value:
                try:
                    value = json.loads(value)
                except ValueError:
                    return {}
        return value if isinstance(value, dict) else {}

    @property
    def generation(self) -> dict[str, Any]:
        return self.mapping("generation")

    @property
    def generation_path(self) -> str | None:
        path = self.generation.get("path")
        return path if isinstance(path, str) and path else None


def read_instrument_snapshot(raw: object) -> InstrumentSnapshot:
    if raw is None or raw == "":
        return InstrumentSnapshot("missing", {})
    if isinstance(raw, dict):
        return InstrumentSnapshot("ok", raw)
    source = raw if isinstance(raw, (str, bytes, bytearray)) else str(raw)
    try:
        parsed = json.loads(source)
    except (TypeError, ValueError):
        return InstrumentSnapshot("malformed", {})
    if not isinstance(parsed, dict):
        return InstrumentSnapshot("malformed", {})
    return InstrumentSnapshot("ok", parsed)
