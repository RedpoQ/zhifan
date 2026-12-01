"""Offline CLI for local Zhifan data inventory, backup, verification, and recovery."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services import backup_offline_service as offline
from app.services import backup_service
from scripts import verify_backup_restore as verifier


def _print_json(payload: dict[str, Any]) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)

    inv = subparsers.add_parser("inventory", help="Inspect data root scope and excluded files")
    inv.add_argument("--data-dir", type=Path, required=True)
    inv.add_argument("--config-dir", type=Path, default=None)

    bkp = subparsers.add_parser("backup", help="Create an offline backup after writer lock check")
    bkp.add_argument("--data-dir", type=Path, required=True)
    bkp.add_argument("--backup-root", type=Path, default=None)

    insp = subparsers.add_parser("inspect", help="Inspect an existing snapshot artifact")
    insp.add_argument("snapshot_id")
    insp.add_argument("--data-dir", type=Path, required=True)
    insp.add_argument("--backup-root", type=Path, default=None)

    ver = subparsers.add_parser("verify", help="Verify snapshot integrity and compatibility in isolation")
    ver.add_argument("snapshot_id")
    ver.add_argument("--data-dir", type=Path, default=None)
    ver.add_argument("--backup-root", type=Path, default=None)

    rst = subparsers.add_parser("restore", help="Restore an offline snapshot after isolated verification")
    rst.add_argument("snapshot_id")
    rst.add_argument("--data-dir", type=Path, required=True)
    rst.add_argument("--backup-root", type=Path, default=None)
    rst.add_argument("--confirm", action="store_true")

    rec = subparsers.add_parser("recover", help="Recover an interrupted restore from .restore-previous-*")
    rec.add_argument("--data-dir", type=Path, required=True)

    drill = subparsers.add_parser("drill", help="Run isolated backup -> mutate -> restore drill")
    drill.add_argument("--data-dir", type=Path, required=True)

    args = parser.parse_args(argv)
    try:
        if args.command == "inventory":
            _print_json(offline.inventory_data_root(args.data_dir, config_dir=args.config_dir))
        elif args.command == "backup":
            _print_json(
                offline.create_offline_backup(
                    data_dir=args.data_dir,
                    backup_root=args.backup_root,
                )
            )
        elif args.command == "inspect":
            _print_json(
                backup_service.inspect_backup(
                    args.snapshot_id,
                    db_path=args.data_dir / backup_service.DB_RELPATH,
                    backup_root=args.backup_root,
                )
            )
        elif args.command == "verify":
            _print_json(
                offline.verify_offline_backup(
                    args.snapshot_id,
                    data_dir=args.data_dir,
                    backup_root=args.backup_root,
                )
            )
        elif args.command == "restore":
            _print_json(
                offline.restore_offline_backup(
                    args.snapshot_id,
                    confirm=args.confirm,
                    data_dir=args.data_dir,
                    backup_root=args.backup_root,
                )
            )
        elif args.command == "recover":
            _print_json(offline.recover_interrupted_restore(data_dir=args.data_dir))
        elif args.command == "drill":
            _print_json(verifier.verify_mutation_round_trip(args.data_dir))
        return 0
    except backup_service.BackupError as exc:
        _print_json({"status": "FAIL", "code": exc.code, "message": str(exc), "details": exc.details})
        return 1
    except Exception as exc:
        _print_json({"status": "FAIL", "error": f"{type(exc).__name__}: {exc}"})
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
