#!/usr/bin/env python3
"""Drive the real folder-import entry over a real notes directory.

Why this exists: #424 decided that one note is one material, and that a batch
import reports ``imported``/``failed`` per file with the chapter count of every
material. Unit tests prove the code paths; only a real folder proves the shape a
user gets - how many materials a 26-note vault folder produces, whether the unit
titles still match the notes, and whether importing it twice copies anything.

It launches an isolated backend (own HOME, own data dir, own port), posts one
batch request for ``--directory``, then repeats the same request and compares.
Every response body is kept in the evidence directory, so a failure is
diagnosable without re-running. It needs no model: material import, chunking and
teaching organization are deterministic.

Usage:
  bash scripts/backend-python.sh scripts/verify-folder-import.py --directory <dir>

  --directory PATH        folder to import (required)
  --no-organize-units     import readable material only, no chapters
  --expect-materials N    expected material count (default: every note on disk)
  --port PORT             backend port (default: first free from 3261)
  --keep                  leave the backend running and print how to stop it
  --timeout SECONDS       per request timeout (default: 120)

Exit status is the number of failed checks, capped at 120.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import signal
import socket
import subprocess
import sys
import time
import traceback
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BACKEND = ROOT / "backend"
VENV_PYTHON = BACKEND / ".venv" / "bin" / "python"

SUPPORTED_SUFFIXES = (".pdf", ".md", ".markdown", ".pptx", ".docx")
HEADING = re.compile(r"^#{1,6}\s+(.+)$", re.MULTILINE)
#: Two chapters of one note may share a heading; the reader disambiguates them
#: with this suffix, so a unit title is "heading" or "heading（2）".
DEDUPE_SUFFIX = re.compile(r"（\d+）$")
UNITS_PER_CHAPTER_DECISION = "one note = one material; its top-level sections = its units"


class Http:
    """Minimal JSON client. Keeps the whole body so failures stay diagnosable."""

    def __init__(self, base: str, timeout: float) -> None:
        self.base = base.rstrip("/")
        self.timeout = timeout

    def request(self, method: str, path: str, body: object | None = None) -> tuple[int, object]:
        data = None
        headers = {"accept": "application/json"}
        if body is not None:
            data = json.dumps(body, ensure_ascii=False).encode()
            headers["content-type"] = "application/json"
        request = urllib.request.Request(f"{self.base}{path}", data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                raw = response.read()
                status = response.status
        except urllib.error.HTTPError as exc:
            raw = exc.read()
            status = exc.code
        text = raw.decode("utf-8", "replace")
        try:
            return status, json.loads(text) if text else None
        except ValueError:
            return status, text


def free_port(start: int) -> int:
    for port in range(start, start + 40):
        with socket.socket() as sock:
            if sock.connect_ex(("127.0.0.1", port)) != 0:
                return port
    raise SystemExit(f"no free port from {start}")


def wait_health(http: Http, proc: subprocess.Popen, seconds: float = 90.0) -> None:
    deadline = time.time() + seconds
    while time.time() < deadline:
        if proc.poll() is not None:
            raise SystemExit(f"BLOCKED: backend exited early with {proc.returncode}")
        try:
            status, body = http.request("GET", "/health")
            if status == 200 and isinstance(body, dict) and body.get("status") == "ok":
                return
        except Exception:
            pass
        time.sleep(0.5)
    raise SystemExit("BLOCKED: backend did not become healthy in 90s")


def notes_on_disk(directory: Path) -> list[Path]:
    """The same selection the import entry makes: supported files, no hidden paths."""

    files: list[Path] = []
    for candidate in sorted(directory.rglob("*")):
        if not candidate.is_file() or candidate.suffix.lower() not in SUPPORTED_SUFFIXES:
            continue
        if any(part.startswith(".") for part in candidate.relative_to(directory).parts):
            continue
        files.append(candidate)
    return files


def note_headings(path: Path) -> list[str]:
    """The note's own headings, frontmatter excluded (the parser skips it too)."""

    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    if text.startswith("---"):
        end = text.find("\n---", 3)
        if end != -1:
            text = text[end + 4 :]
    return [match.group(1).strip().rstrip("#").strip() for match in HEADING.finditer(text)]


def note_has_headings(path: Path) -> bool:
    return bool(note_headings(path))


def unit_title_matches_note(title: str, headings: list[str], material_title: str) -> bool:
    """A unit is named by the note: one of its headings, or the note itself.

    A note with headings never has a unit named after a body fragment, and a note
    without headings is named by the material - both are the #414/#424 rules.
    """

    if not headings:
        return title == material_title
    stripped = DEDUPE_SUFFIX.sub("", title)
    return stripped in headings or title in headings


def run(*, directory: Path, organize_units: bool, expect_materials: int | None,
        port: int, keep: bool, timeout: float) -> int:
    stamp = time.strftime("%Y%m%d-%H%M%S")
    evidence = ROOT / ".logs" / "folder-import" / stamp
    home = evidence / "home"
    data = evidence / "data"
    home.mkdir(parents=True, exist_ok=True)
    data.mkdir(parents=True, exist_ok=True)
    log_path = evidence / "backend.log"

    env = {**os.environ, "HOME": str(home), "ZHIFAN_IPC_DATA_DIR": str(data), "PYTHONUNBUFFERED": "1"}
    log = log_path.open("w")
    proc = subprocess.Popen(
        [str(VENV_PYTHON), "-m", "uvicorn", "app.main:app",
         "--host", "127.0.0.1", "--port", str(port), "--log-level", "info"],
        cwd=BACKEND, env=env, stdout=log, stderr=subprocess.STDOUT, start_new_session=True,
    )
    http = Http(f"http://127.0.0.1:{port}", timeout)
    failures = 0

    def check(name: str, ok: bool, detail: str) -> bool:
        nonlocal failures
        print(f"{'PASS' if ok else 'FAIL'}  {name}: {detail}")
        if not ok:
            failures += 1
        return ok

    try:
        wait_health(http, proc)
        on_disk = notes_on_disk(directory)
        print(f"shape      {UNITS_PER_CHAPTER_DECISION}")
        print(f"directory  {directory}")
        print(f"notes      {len(on_disk)} supported files on disk")
        print(f"port       {port}")
        print(f"evidence   {evidence}")

        request = {"directory": str(directory), "organizeUnits": organize_units}

        status, first = http.request("POST", "/api/documents/import-batch", request)
        (evidence / "first.json").write_text(
            json.dumps(first, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        if status >= 400:
            raise RuntimeError(f"import-batch -> HTTP {status}: {first}")
        imported = first.get("imported") or []
        failed = first.get("failed") or []

        # --- the table the report needs -----------------------------------
        print()
        print(f"{'note':52} {'units':>5} {'unit titles match note':>24}  status")
        for item in imported:
            source = Path(item.get("sourcePath") or "")
            name = item.get("relativePath") or item.get("fileName")
            titles = item.get("unitTitles") or []
            headings = note_headings(source) if source.is_file() else []
            matches = bool(titles) and all(
                unit_title_matches_note(title, headings, str(item.get("title")))
                for title in titles
            )
            print(f"{str(name)[:52]:52} {item.get('unitCount', 0):>5} {'yes' if matches else 'NO':>24}  {item.get('status')}")
            if not matches:
                check(f"unit title of {name}", False, f"{titles} does not name the material")
        for item in failed:
            print(f"{str(item.get('fileName'))[:52]:52} {'-':>5} {'-':>24}  FAILED {item.get('code')}")
        print()

        expected = len(on_disk) if expect_materials is None else expect_materials
        check(
            "every note produced exactly one result",
            len(imported) + len(failed) == len(on_disk),
            f"imported={len(imported)} failed={len(failed)} on disk={len(on_disk)}",
        )
        check(
            "materials on disk count",
            first.get("importedCount") == expected,
            f"importedCount={first.get('importedCount')} expected={expected}",
        )
        check(
            "one material per note, no chapter split into materials",
            all(item.get("documentId") for item in imported)
            and len({item.get("documentId") for item in imported}) == len(imported),
            f"documents={len({item.get('documentId') for item in imported})}",
        )
        if organize_units:
            no_heading = [
                item for item in imported
                if Path(item.get("sourcePath") or "").is_file()
                and not note_has_headings(Path(item["sourcePath"]))
            ]
            check(
                "a note without headings is exactly one unit",
                all(item.get("unitCount") == 1 for item in no_heading),
                f"{len(no_heading)} notes without headings, "
                f"unit counts={[item.get('unitCount') for item in no_heading]}",
            )
            check(
                "every material got its chapters",
                all(item.get("organization", {}).get("status") == "organized" for item in imported),
                f"organization={sorted({item.get('organization', {}).get('status') for item in imported})}",
            )
        else:
            check(
                "no chapters were created",
                all(item.get("unitCount") == 0 for item in imported),
                f"unit counts={[item.get('unitCount') for item in imported]}",
            )

        listed_status, listed = http.request("GET", "/api/documents")
        listed_rows = (listed or {}).get("documents") if isinstance(listed, dict) else None
        check(
            "the material list shows every imported material",
            listed_status == 200 and len(listed_rows or []) == len(imported),
            f"GET /api/documents -> {listed_status}, rows={len(listed_rows or [])}",
        )
        listed_ids = {row.get("id") for row in (listed_rows or [])}
        check(
            "every imported documentId is listing-visible",
            all(item.get("documentId") in listed_ids for item in imported),
            f"{sum(1 for item in imported if item.get('documentId') in listed_ids)}/{len(imported)}",
        )

        # --- idempotency: the same request again --------------------------
        status, second = http.request("POST", "/api/documents/import-batch", request)
        (evidence / "second.json").write_text(
            json.dumps(second, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        if status >= 400:
            raise RuntimeError(f"import-batch (repeat) -> HTTP {status}: {second}")
        second_imported = second.get("imported") or []
        check(
            "a repeated import creates nothing",
            second.get("createdCount") == 0 and second.get("existingCount") == len(imported),
            f"created={second.get('createdCount')} existing={second.get('existingCount')}"
            f" (first imported={len(imported)})",
        )
        check(
            "a repeated import keeps the same material ids in the same order",
            [item.get("documentId") for item in second_imported]
            == [item.get("documentId") for item in imported],
            "ids equal" if second_imported else "no import",
        )
        check(
            "a repeated import does not copy chapters",
            [(item.get("unitCount"), item.get("unitTitles")) for item in second_imported]
            == [(item.get("unitCount"), item.get("unitTitles")) for item in imported],
            f"units={second.get('unitCount')} (first={first.get('unitCount')})",
        )
        _, listed_after = http.request("GET", "/api/documents")
        rows_after = (listed_after or {}).get("documents") if isinstance(listed_after, dict) else None
        check(
            "the material list did not grow",
            len(rows_after or []) == len(listed_rows or []),
            f"rows={len(rows_after or [])} (before repeat {len(listed_rows or [])})",
        )

        total_units = sum(item.get("unitCount", 0) for item in imported)
        print()
        print(f"summary    notes={len(on_disk)} imported={len(imported)} "
              f"failed={len(failed)} materials={len(imported)} units={total_units}")
        print(f"repeat     created={second.get('createdCount')} existing={second.get('existingCount')} "
              f"units={second.get('unitCount')}")
        return min(failures, 120)
    except Exception as exc:  # a broken step must not hide the evidence
        print(f"FAIL  driver: {type(exc).__name__}: {exc}")
        traceback.print_exc()
        return min(failures + 1, 120)
    finally:
        log.close()
        if keep:
            print(f"kept       backend pid={proc.pid} port={port}; stop with: kill {proc.pid}")
        else:
            if proc.poll() is None:
                os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
                try:
                    proc.wait(timeout=20)
                except subprocess.TimeoutExpired:
                    os.killpg(os.getpgid(proc.pid), signal.SIGKILL)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", required=True)
    parser.add_argument("--no-organize-units", dest="organize_units", action="store_false")
    parser.add_argument("--expect-materials", type=int, default=None)
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--keep", action="store_true")
    parser.add_argument("--timeout", type=float, default=120.0)
    args = parser.parse_args()

    if not VENV_PYTHON.exists():
        raise SystemExit(
            f"BLOCKED: no backend venv at {VENV_PYTHON}. "
            "Run `bash scripts/backend-python.sh --version` once."
        )
    directory = Path(args.directory).expanduser()
    if not directory.is_dir():
        raise SystemExit(f"BLOCKED: directory not found: {directory}")

    return run(
        directory=directory,
        organize_units=args.organize_units,
        expect_materials=args.expect_materials,
        port=args.port or free_port(3261),
        keep=args.keep,
        timeout=args.timeout,
    )


if __name__ == "__main__":
    sys.exit(main())
