#!/usr/bin/env python3
"""List, activate or roll back prepared DSH runtime candidates.

Switching state lives in the user data root and is owned by
``app.services.agent.dsh_runtime_selection``. Activation verifies the candidate
through the same capability and permission probes the assembly uses, and writes
nothing when verification fails.
"""

from __future__ import annotations

import argparse
import importlib
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]


def _ensure_worktree_import() -> None:
    backend = str(BACKEND)
    if sys.path[:1] != [backend]:
        if backend in sys.path:
            sys.path.remove(backend)
        sys.path.insert(0, backend)
    app_module = importlib.import_module("app")
    app_file = Path(app_module.__file__).resolve()
    if BACKEND not in app_file.parents:
        raise SystemExit(
            "refusing to run: app imported from "
            f"{app_file}, not from this worktree ({BACKEND})."
        )


def _print_listing(selection, payload: dict) -> None:
    current = payload.get("current")
    previous = payload.get("previous")
    print(f"root = {payload['root']}")
    print(f"current = {current['version'] if current else 'builtin'}")
    print(f"previous = {previous['version'] if previous else 'none'}")
    for item in payload.get("candidates", []):
        markers: list[str] = []
        if item.get("current"):
            markers.append("current")
        if item.get("previous"):
            markers.append("previous")
        if not item.get("usable"):
            markers.append("unusable")
        suffix = f"  [{', '.join(markers)}]" if markers else ""
        print(f"{item['version']}\t{item['platform']}{suffix}")
    del selection


def _resolved_source() -> str:
    try:
        from app.services.agent.runtime_assembly import resolve_dsh_launch

        launch = resolve_dsh_launch()
    except Exception:
        return "unknown"
    source = getattr(launch, "source", None)
    return str(source.value) if source is not None else "unknown"


def _print_status(selection, payload: dict) -> None:
    active = payload.get("active")
    previous = payload.get("previous")
    rollback = payload.get("rollbackTarget")
    current = payload.get("current")
    if active is not None:
        source = "activated"
    elif selection.runtime_root() == Path(payload["root"]):
        source = _resolved_source()
    else:
        source = "unknown"
    print(f"root = {payload['root']}")
    print(f"active = {active['version'] if active else 'builtin'}")
    print(f"source = {source}")
    print(f"current = {current['version'] if current else 'none'}")
    print(f"previous = {previous['version'] if previous else 'none'}")
    print(f"rollback = {rollback['version'] if rollback else 'builtin'}")
    for item in payload.get("candidates", []):
        markers: list[str] = []
        if item.get("current"):
            markers.append("current")
        if item.get("previous"):
            markers.append("previous")
        if not item.get("usable"):
            markers.append("unusable")
        suffix = f"  [{', '.join(markers)}]" if markers else ""
        print(f"{item['version']}\t{item['platform']}{suffix}")
    del selection


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    commands = parser.add_subparsers(dest="command", required=True)
    list_parser = commands.add_parser("list", help="show candidates and selection")
    list_parser.add_argument("--root", default=None, help="runtime candidate root")
    activate_parser = commands.add_parser(
        "activate", help="verify and activate one prepared version"
    )
    activate_parser.add_argument("version", nargs="?")
    activate_parser.add_argument("--version", dest="version_option", default=None)
    activate_parser.add_argument("--root", default=None, help="runtime candidate root")
    rollback_parser = commands.add_parser(
        "rollback", help="restore the previous usable selection"
    )
    rollback_parser.add_argument("--root", default=None, help="runtime candidate root")
    status_parser = commands.add_parser(
        "status", help="report the active runtime, source and rollback target"
    )
    status_parser.add_argument("--root", default=None, help="runtime candidate root")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    _ensure_worktree_import()
    from app.services.agent import dsh_runtime_selection as selection

    root = Path(args.root) if args.root else None
    try:
        if args.command == "list":
            _print_listing(selection, selection.list_candidates(root=root))
            return 0
        if args.command == "status":
            _print_status(selection, selection.status(root=root))
            return 0
        if args.command == "activate":
            version = args.version or args.version_option
            if not version:
                print("refused: activate requires a version", file=sys.stderr)
                return 2
            state = selection.activate(version, root=root)
            previous = (
                state.previous.version if state.previous is not None else "none"
            )
            print(
                f"activated {state.current.version if state.current else 'builtin'} "
                f"(previous {previous})"
            )
            return 0
        state = selection.rollback(root=root)
        current = state.current.version if state.current is not None else "builtin"
        print(f"rolled back to {current} (previous none)")
        return 0
    except selection.SelectionError as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
