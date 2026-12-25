"""Which DSH runtime is active, and the verified switch between candidates.

The selection state lives in one JSON file under the user data root
(``<data>/dsh-runtime/selection.json``), outside the install directory: a
packaged app upgrade must keep the user's chosen runtime. The file records the
current selection and the last usable previous selection. Every write stages a
private temporary file and replaces the target atomically; mutations hold an
exclusive OS-owned file lock, so a crash, an interruption or a concurrent
operation leaves either the old state or the new state, never a partial one.

A candidate is activated only after the assembly's own capability and
permission probes pass (``validate_dsh_configuration``): the version reported
must match the candidate directory, the default roster must carry the required
capabilities, the effective roster must stay fail-closed, and only the
controlled skill tool may be enabled. A refused activation writes nothing and
the previous selection remains in force.

Resolution order is explicit binary, activated user runtime, packaged runtime,
then the bundled runtime package. The activated tier falls back to the previous
usable selection when the current one disappeared, and to the built-in tiers
when neither is usable.
"""

from __future__ import annotations

import json
import logging
import os
import re
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.services.agent.run_credential_delivery import write_private_text
from app.services.agent.runtime_registry import RuntimeSource
from app.services.os_file_lock import ExclusiveFileLock, FileLockBusy
from app.storage import database as storage_database

logger = logging.getLogger(__name__)

RUNTIME_DIRNAME = "dsh-runtime"
RECEIPT_NAME = "runtime.json"
SELECTION_FILENAME = "selection.json"
LOCK_FILENAME = "selection.lock"
SCHEMA_VERSION = 1
LOCK_TIMEOUT_SECONDS = 10.0
LOCK_POLL_SECONDS = 0.02
RELEASE_VERSION = re.compile(r"^[0-9A-Za-z][0-9A-Za-z.+-]*$")
PLATFORM_KEY = re.compile(r"^[a-z0-9]+-[a-z0-9]+$")

__all__ = [
    "LOCK_FILENAME",
    "LOCK_TIMEOUT_SECONDS",
    "RECEIPT_NAME",
    "RUNTIME_DIRNAME",
    "SCHEMA_VERSION",
    "SELECTION_FILENAME",
    "ResolvedLaunch",
    "SelectionEntry",
    "SelectionError",
    "SelectionState",
    "activate",
    "active_launch",
    "candidate_launch",
    "list_candidates",
    "read_selection",
    "rollback",
    "runtime_root",
    "state_path",
    "status",
]


class SelectionError(RuntimeError):
    """The requested runtime selection operation was refused."""


class ResolvedLaunch(tuple):
    """A launch vector that remembers which source category produced it."""

    def __new__(
        cls, args: tuple[str, ...], source: RuntimeSource | None
    ) -> ResolvedLaunch:
        launch = super().__new__(cls, args)
        launch.source = source
        return launch


@dataclass(frozen=True, slots=True)
class SelectionEntry:
    version: str
    platform: str
    path: str

    def to_document(self) -> dict[str, str]:
        return {
            "version": self.version,
            "platform": self.platform,
            "path": self.path,
        }


@dataclass(frozen=True, slots=True)
class SelectionState:
    current: SelectionEntry | None = None
    previous: SelectionEntry | None = None

    def to_document(self) -> dict[str, Any]:
        return {
            "schemaVersion": SCHEMA_VERSION,
            "current": (
                self.current.to_document() if self.current is not None else None
            ),
            "previous": (
                self.previous.to_document() if self.previous is not None else None
            ),
        }


def runtime_root(root: Path | None = None) -> Path:
    if root is not None:
        return Path(root).expanduser().resolve()
    return (
        Path(storage_database.get_default_data_dir()) / RUNTIME_DIRNAME
    ).resolve()


def state_path(root: Path | None = None) -> Path:
    return runtime_root(root) / SELECTION_FILENAME


def _relative_path(value: str) -> Path | None:
    path = Path(value)
    if not value or path.is_absolute() or ".." in path.parts:
        return None
    return path


def _parse_entry(value: object) -> SelectionEntry | None:
    if not isinstance(value, dict):
        return None
    version = value.get("version")
    platform = value.get("platform")
    relative = value.get("path")
    if not isinstance(version, str) or RELEASE_VERSION.fullmatch(version) is None:
        return None
    if not isinstance(platform, str) or PLATFORM_KEY.fullmatch(platform) is None:
        return None
    if not isinstance(relative, str):
        return None
    path = _relative_path(relative)
    if path is None or path.as_posix() != f"{platform}/{version}":
        return None
    return SelectionEntry(version=version, platform=platform, path=relative)


def _load_state(root: Path | None = None) -> SelectionState:
    target = state_path(root)
    try:
        text = target.read_text(encoding="utf-8")
    except FileNotFoundError:
        return SelectionState()
    except OSError as exc:
        logger.warning("cannot read DSH runtime selection state %s: %s", target, exc)
        return SelectionState()
    try:
        document = json.loads(text)
    except json.JSONDecodeError as exc:
        logger.warning(
            "DSH runtime selection state %s is not valid JSON: %s", target, exc
        )
        return SelectionState()
    if (
        not isinstance(document, dict)
        or document.get("schemaVersion") != SCHEMA_VERSION
    ):
        logger.warning(
            "DSH runtime selection state %s has an unexpected shape", target
        )
        return SelectionState()
    raw_current = document.get("current")
    raw_previous = document.get("previous")
    current = _parse_entry(raw_current)
    previous = _parse_entry(raw_previous)
    if (raw_current is not None and current is None) or (
        raw_previous is not None and previous is None
    ):
        logger.warning("DSH runtime selection state %s names an invalid entry", target)
        return SelectionState()
    return SelectionState(current=current, previous=previous)


def read_selection(root: Path | None = None) -> SelectionState:
    return _load_state(root)


def _read_receipt(candidate: Path) -> dict[str, Any] | None:
    target = candidate / RECEIPT_NAME
    try:
        document = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return document if isinstance(document, dict) else None


def _launch_from_receipt(
    candidate: Path, receipt: dict[str, Any]
) -> tuple[str, ...] | None:
    entry_relative = receipt.get("entry")
    node = receipt.get("node")
    if not isinstance(entry_relative, str) or not isinstance(node, dict):
        return None
    binary_relative = node.get("binary")
    if not isinstance(binary_relative, str):
        return None
    entry_path = _relative_path(entry_relative)
    binary_path = _relative_path(binary_relative)
    if entry_path is None or binary_path is None:
        return None
    node_binary = candidate / "node" / binary_path
    entry_file = candidate / entry_path
    if not node_binary.is_file() or not os.access(node_binary, os.X_OK):
        return None
    if not entry_file.is_file():
        return None
    return (str(node_binary), str(entry_file))


def candidate_launch(candidate: Path) -> tuple[str, ...] | None:
    receipt = _read_receipt(candidate)
    if receipt is None:
        return None
    return _launch_from_receipt(candidate, receipt)


def _entry_launch(
    root: Path, entry: SelectionEntry
) -> tuple[str, ...] | None:
    relative = _relative_path(entry.path)
    if relative is None or relative.as_posix() != f"{entry.platform}/{entry.version}":
        return None
    candidate = runtime_root(root) / relative
    if not candidate.is_dir():
        return None
    receipt = _read_receipt(candidate)
    if receipt is None:
        return None
    if receipt.get("version") != entry.version:
        return None
    if receipt.get("platform") != entry.platform:
        return None
    return _launch_from_receipt(candidate, receipt)


def active_launch(
    root: Path | None = None,
) -> tuple[tuple[str, ...], RuntimeSource] | None:
    state = _load_state(root)
    current_launch = (
        _entry_launch(root, state.current) if state.current is not None else None
    )
    if current_launch is not None:
        return current_launch, RuntimeSource.ACTIVATED
    if state.current is not None:
        logger.warning(
            "activated DSH runtime %s is no longer usable", state.current.version
        )
    if state.previous is not None:
        previous_launch = _entry_launch(root, state.previous)
        if previous_launch is not None:
            logger.warning(
                "using previous DSH runtime %s", state.previous.version
            )
            return previous_launch, RuntimeSource.ACTIVATED
    return None


def _candidate_dirs(root: Path) -> list[tuple[str, str, Path]]:
    resolved_root = runtime_root(root)
    found: list[tuple[str, str, Path]] = []
    if not resolved_root.is_dir():
        return found
    try:
        platform_dirs = sorted(
            item
            for item in resolved_root.iterdir()
            if item.is_dir() and not item.name.startswith(".")
        )
    except OSError:
        return found
    for platform_dir in platform_dirs:
        try:
            version_dirs = sorted(
                item
                for item in platform_dir.iterdir()
                if item.is_dir() and not item.name.startswith(".")
            )
        except OSError:
            continue
        for version_dir in version_dirs:
            found.append((platform_dir.name, version_dir.name, version_dir))
    return found


def list_candidates(root: Path | None = None) -> dict[str, Any]:
    resolved_root = runtime_root(root)
    state = _load_state(resolved_root)
    candidates: list[dict[str, Any]] = []
    for platform, version, directory in _candidate_dirs(resolved_root):
        relative = f"{platform}/{version}"
        candidates.append(
            {
                "version": version,
                "platform": platform,
                "path": relative,
                "usable": candidate_launch(directory) is not None,
                "current": (
                    state.current is not None and state.current.path == relative
                ),
                "previous": (
                    state.previous is not None
                    and state.previous.path == relative
                ),
            }
        )
    return {
        "root": str(resolved_root),
        "current": (
            state.current.to_document() if state.current is not None else None
        ),
        "previous": (
            state.previous.to_document() if state.previous is not None else None
        ),
        "candidates": candidates,
    }


def status(root: Path | None = None) -> dict[str, Any]:
    resolved_root = runtime_root(root)
    state = _load_state(resolved_root)
    listing = list_candidates(resolved_root)
    current = state.current
    previous = state.previous
    current_usable = (
        current is not None and _entry_launch(resolved_root, current) is not None
    )
    previous_usable = (
        previous is not None and _entry_launch(resolved_root, previous) is not None
    )
    if current_usable:
        active = current
    elif previous_usable:
        active = previous
    else:
        active = None
    return {
        "root": str(resolved_root),
        "current": current.to_document() if current is not None else None,
        "previous": previous.to_document() if previous is not None else None,
        "active": active.to_document() if active is not None else None,
        "currentUsable": current_usable,
        "previousUsable": previous_usable,
        "rollbackTarget": (
            previous.to_document() if previous_usable and previous is not None else None
        ),
        "candidates": listing["candidates"],
    }


def _find_candidate(root: Path, version: str) -> Path:
    if not isinstance(version, str) or RELEASE_VERSION.fullmatch(version) is None:
        raise SelectionError(f"invalid DSH runtime version {version!r}")
    matches: list[Path] = []
    for platform, candidate_version, directory in _candidate_dirs(root):
        if candidate_version != version:
            continue
        if platform.split("-", 1)[0] != sys.platform:
            continue
        receipt = _read_receipt(directory)
        if receipt is None or receipt.get("version") != version:
            continue
        matches.append(directory)
    if not matches:
        raise SelectionError(
            f"no prepared DSH runtime candidate for {version} on {sys.platform} "
            f"under {runtime_root(root)}"
        )
    if len(matches) > 1:
        raise SelectionError(
            f"multiple prepared DSH runtime candidates for {version}: "
            + ", ".join(str(item) for item in matches)
        )
    return matches[0]


def _verify_candidate(root: Path, candidate: Path, version: str) -> None:
    launch = candidate_launch(candidate)
    if launch is None:
        raise SelectionError(
            f"DSH runtime candidate {version} has no usable node and entry"
        )
    from app.services.agent.runtime_assembly import validate_dsh_configuration

    probe: dict[str, str | None] = {"step": "prepare", "version": None}
    try:
        validate_dsh_configuration(launch, runtime_root(root), probe)
    except (OSError, ValueError) as exc:
        raise SelectionError(
            f"DSH runtime candidate {version} failed verification at "
            f"step={probe['step']}: {exc}"
        ) from exc
    observed = probe.get("version")
    if observed != version:
        raise SelectionError(
            f"DSH runtime candidate {version} reported version {observed!r}"
        )


@contextmanager
def _state_lock(root: Path) -> Iterator[None]:
    resolved_root = runtime_root(root)
    resolved_root.mkdir(parents=True, exist_ok=True)
    lock_path = resolved_root / LOCK_FILENAME
    deadline = time.monotonic() + LOCK_TIMEOUT_SECONDS
    while True:
        try:
            lock = ExclusiveFileLock.acquire(lock_path)
            break
        except FileLockBusy as exc:
            if time.monotonic() >= deadline:
                raise SelectionError(
                    "another DSH runtime selection operation is in progress"
                ) from exc
            time.sleep(LOCK_POLL_SECONDS)
    try:
        yield
    finally:
        lock.release()


def _prune_staging(root: Path) -> None:
    for stale in root.glob(f".{SELECTION_FILENAME}.*.tmp"):
        try:
            stale.unlink()
        except OSError:
            continue


def _write_state(root: Path, state: SelectionState) -> None:
    resolved_root = runtime_root(root)
    _prune_staging(resolved_root)
    write_private_text(
        resolved_root / SELECTION_FILENAME,
        json.dumps(state.to_document(), indent=2, sort_keys=True) + "\n",
    )


def activate(version: str, *, root: Path | None = None) -> SelectionState:
    resolved_root = runtime_root(root)
    candidate = _find_candidate(resolved_root, version)
    _verify_candidate(resolved_root, candidate, version)
    entry = SelectionEntry(
        version=version,
        platform=candidate.parent.name,
        path=candidate.relative_to(resolved_root).as_posix(),
    )
    with _state_lock(resolved_root):
        state = _load_state(resolved_root)
        if state.current == entry:
            return state
        previous: SelectionEntry | None = None
        for existing in (state.current, state.previous):
            if existing is None or existing == entry:
                continue
            if _entry_launch(resolved_root, existing) is not None:
                previous = existing
                break
        updated = SelectionState(current=entry, previous=previous)
        _write_state(resolved_root, updated)
        return updated


def rollback(*, root: Path | None = None) -> SelectionState:
    resolved_root = runtime_root(root)
    with _state_lock(resolved_root):
        state = _load_state(resolved_root)
        target: SelectionEntry | None = None
        if state.previous is not None:
            if _entry_launch(resolved_root, state.previous) is not None:
                target = state.previous
            else:
                logger.warning(
                    "previous DSH runtime %s is no longer usable; falling back "
                    "to the built-in runtime",
                    state.previous.version,
                )
        updated = (
            SelectionState(current=target, previous=None)
            if target is not None
            else SelectionState()
        )
        if updated != state:
            _write_state(resolved_root, updated)
        return updated
