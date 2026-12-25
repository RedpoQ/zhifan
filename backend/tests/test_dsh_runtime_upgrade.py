"""Contract of ``scripts/dsh-runtime.py upgrade`` and ``status`` (#1273).

The upgrade pipeline reuses the manifest preparer, the real probe replay, the
contract matrix and the selection owner from #1271/#1272. A failure at any
stage must return non-zero and leave the previously activated runtime usable;
only a fully verified candidate is activated, and the previous selection stays
available as the rollback target.
"""

from __future__ import annotations

import base64
import gzip
import hashlib
import importlib.util
import io
import json
import os
import shlex
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "dsh-runtime.py"
STUB_DSH = ROOT / "backend" / "tests" / "fixtures" / "stub_dsh.py"
PACKAGE = "@deepseek-ai/dsh"
OLD = "0.2.1-rc.5"
NEW = "0.3.0-rc.4"
NODE_VERSION = "24.22.3"
ENGINES = "^24.22.3 || >=26.13.1"
PLATFORM = "linux-x64"


def _load_module():
    spec = importlib.util.spec_from_file_location("dsh_runtime_upgrade_under_test", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


dsh_runtime = _load_module()


def _integrity(data: bytes) -> str:
    return "sha512-" + base64.b64encode(hashlib.sha512(data).digest()).decode()


def _archive(members: tuple[tuple[str, bytes, int], ...]) -> bytes:
    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode="w") as archive:
        for name, payload, mode in members:
            info = tarfile.TarInfo(f"package/{name}")
            info.size = len(payload)
            info.mode = mode
            info.mtime = 0
            archive.addfile(info, io.BytesIO(payload))
    compressed = io.BytesIO()
    with gzip.GzipFile(fileobj=compressed, mode="wb", mtime=0) as handle:
        handle.write(raw.getvalue())
    return compressed.getvalue()


def _node_tarball(wrapper: str, version: str) -> bytes:
    metadata = {
        "name": "node-linux-x64",
        "version": version,
        "bin": {"node": "bin/node"},
        "os": "linux",
        "cpu": "x64",
    }
    return _archive(
        (
            ("package.json", json.dumps(metadata).encode(), 0o644),
            ("bin/node", wrapper.encode(), 0o755),
        )
    )


NODE_WRAPPER = """#!/bin/sh
if [ "$#" -eq 1 ] && [ "$1" = "--version" ]; then
  echo v{node_version}
  exit 0
fi
entry="$1"
shift
pkgdir=$(dirname "$(dirname "$entry")")
version=$({python} -c 'import json,sys; print(json.load(open(sys.argv[1]))["version"])' "$pkgdir/package.json")
if [ -f {reported_version_file} ]; then
  version=$(cat {reported_version_file})
fi
export STUB_DSH_VERSION="$version"
exec {python} {stub} "$@"
"""


FAKE_NPM = '''#!{python}
import json, os, pathlib, shutil, sys

args = sys.argv[1:]
command = args[0] if args else ""
calls = pathlib.Path(os.environ["FAKE_NPM_CALLS"])
with calls.open("a", encoding="utf-8") as handle:
    handle.write(command + "\\n")

if command == "ci":
    metadata = json.loads((pathlib.Path.cwd() / "package.json").read_text(encoding="utf-8"))
    package, version = next(iter(metadata["dependencies"].items()))
    root = pathlib.Path.cwd() / "node_modules" / package
    (root / "lib").mkdir(parents=True, exist_ok=True)
    record = {{"name": package, "version": version}}
    engines = json.loads(os.environ["FAKE_DSH_ENGINES_MAP"]).get(version, "")
    if engines:
        record["engines"] = {{"node": engines}}
    (root / "package.json").write_text(json.dumps(record), encoding="utf-8")
    (root / "lib" / "bin.js").write_text("console.log('stub')\\n", encoding="utf-8")
    raise SystemExit(int(os.environ.get("FAKE_DSH_CI_EXIT", "0")))
if command == "pack":
    destination = pathlib.Path(args[args.index("--pack-destination") + 1])
    tarball = pathlib.Path(os.environ["FAKE_NODE_TARBALL"])
    shutil.copy2(tarball, destination / tarball.name)
    print(tarball.name)
    raise SystemExit(0)
print("fake npm has no such command", file=sys.stderr)
raise SystemExit(9)
'''


class UpgradeLayout:
    def __init__(
        self, root: Path, manifest_path: Path, candidates: Path, tarball: Path, calls: Path
    ) -> None:
        self.root = root
        self.manifest_path = manifest_path
        self.candidates = candidates
        self.tarball = tarball
        self.calls = calls
        self.reported_version_file = root / "reported-version.txt"

    @property
    def manifest(self) -> dict:
        return json.loads(self.manifest_path.read_text(encoding="utf-8"))

    def load(self) -> dict:
        return dsh_runtime.load_manifest(self.manifest_path)

    def prepare(self, version: str):
        return dsh_runtime.prepare(
            self.load(),
            version=version,
            platform=PLATFORM,
            root=self.candidates,
            manifest_path=self.manifest_path,
        )

    def packument(self, latest: str = NEW) -> dict:
        versions = {}
        for version, release in self.manifest["releases"].items():
            record: dict = {"dist": {"integrity": release["integrity"]}}
            if release.get("engines"):
                record["engines"] = {"node": release["engines"]}
            versions[version] = record
        return {"dist-tags": {"latest": latest}, "versions": versions}

    def candidate(self, version: str) -> Path:
        return self.candidates / PLATFORM / version


def _write_lock(root: Path, version: str, integrity: str) -> None:
    lock_dir = root / "runtime" / "locks" / version
    lock_dir.mkdir(parents=True, exist_ok=True)
    leaf = PACKAGE.rsplit("/", 1)[-1]
    tarball = f"https://registry.npmjs.org/{PACKAGE}/-/{leaf}-{version}.tgz"
    (lock_dir / "package.json").write_text(
        json.dumps({"name": "zhifan-dsh-runtime", "dependencies": {PACKAGE: version}}),
        encoding="utf-8",
    )
    (lock_dir / "package-lock.json").write_text(
        json.dumps(
            {
                "lockfileVersion": 3,
                "packages": {
                    "": {"dependencies": {PACKAGE: version}},
                    f"node_modules/{PACKAGE}": {
                        "version": version,
                        "resolved": tarball,
                        "integrity": integrity,
                    },
                },
            }
        ),
        encoding="utf-8",
    )


@pytest.fixture
def layout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> UpgradeLayout:
    reported_version_file = tmp_path / "reported-version.txt"
    wrapper = NODE_WRAPPER.format(
        node_version=NODE_VERSION,
        python=shlex.quote(sys.executable),
        stub=shlex.quote(str(STUB_DSH)),
        reported_version_file=shlex.quote(str(reported_version_file)),
    )
    tarball = tmp_path / f"node-linux-x64-{NODE_VERSION}.tgz"
    tarball.write_bytes(_node_tarball(wrapper, NODE_VERSION))
    node_integrity = _integrity(tarball.read_bytes())
    manifest_path = tmp_path / "runtime" / "manifest.json"
    manifest_path.parent.mkdir(parents=True)
    releases = {}
    for version, engines, marker in ((OLD, None, b"old-release"), (NEW, ENGINES, b"new-release")):
        integrity = _integrity(marker)
        _write_lock(tmp_path, version, integrity)
        releases[version] = {
            "engines": engines,
            "tarball": f"https://registry.npmjs.org/{PACKAGE}/-/dsh-{version}.tgz",
            "integrity": integrity,
            "lock": f"locks/{version}",
        }
    manifest = {
        "schemaVersion": 1,
        "package": PACKAGE,
        "profile": "sdk",
        "registry": "https://registry.npmjs.org",
        "entry": f"node_modules/{PACKAGE}/lib/bin.js",
        "node": {
            PLATFORM: {
                "package": "node-linux-x64",
                "version": NODE_VERSION,
                "tarball": (
                    f"https://registry.npmjs.org/node-linux-x64/-/"
                    f"node-linux-x64-{NODE_VERSION}.tgz"
                ),
                "integrity": node_integrity,
                "binary": "bin/node",
            }
        },
        "releases": releases,
    }
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    calls = tmp_path / "npm-calls.txt"
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    fake = bin_dir / "npm"
    fake.write_text(FAKE_NPM.format(python=sys.executable), encoding="utf-8")
    fake.chmod(0o755)
    layout = UpgradeLayout(tmp_path, manifest_path, tmp_path / "candidates", tarball, calls)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}")
    monkeypatch.setenv("FAKE_NPM_CALLS", str(calls))
    monkeypatch.setenv("FAKE_NODE_TARBALL", str(tarball))
    monkeypatch.setenv(
        "FAKE_DSH_ENGINES_MAP", json.dumps({OLD: "", NEW: ENGINES})
    )
    monkeypatch.setattr(dsh_runtime, "host_platform", lambda: PLATFORM)
    return layout


def _activate(layout: UpgradeLayout, version: str) -> None:
    assert dsh_runtime.main(["activate", version, "--root", str(layout.candidates)]) == 0


def _run_upgrade(layout: UpgradeLayout, version: str | None = None) -> int:
    args = [
        "--manifest",
        str(layout.manifest_path),
        "upgrade",
        "--root",
        str(layout.candidates),
        "--platform",
        PLATFORM,
    ]
    if version is not None:
        args.extend(["--version", version])
    return dsh_runtime.main(args)


def _status(layout: UpgradeLayout) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT), "status", "--root", str(layout.candidates)],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


def _seed_old(layout: UpgradeLayout) -> None:
    layout.prepare(OLD)
    _activate(layout, OLD)


def _use_packument(layout: UpgradeLayout, monkeypatch: pytest.MonkeyPatch) -> None:
    document = layout.packument(NEW)
    monkeypatch.setattr(
        dsh_runtime, "fetch_packument", lambda registry, package: document
    )


def test_status_is_read_only_and_reports_builtin_without_creating_state(
    tmp_path: Path,
) -> None:
    root = tmp_path / "absent-runtime"
    completed = subprocess.run(
        [sys.executable, str(SCRIPT), "status", "--root", str(root)],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )

    assert completed.returncode == 0, completed.stderr
    assert "active = builtin" in completed.stdout
    assert "rollback = builtin" in completed.stdout
    assert not root.exists()


def test_upgrade_to_latest_verifies_activates_and_rolls_back(
    layout: UpgradeLayout, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _seed_old(layout)
    state_file = layout.candidates / "selection.json"
    before_state = state_file.read_bytes()
    status_before = _status(layout)
    assert status_before.returncode == 0
    assert state_file.read_bytes() == before_state
    assert "active = 0.2.1-rc.5" in status_before.stdout
    assert "rollback = builtin" in status_before.stdout

    _use_packument(layout, monkeypatch)
    matrix_calls: list[tuple[str, Path, str]] = []

    def fake_matrix(manifest, *, version, candidate, platform, timeout=1800.0):
        del manifest, timeout
        matrix_calls.append((version, candidate, platform))

    monkeypatch.setattr(dsh_runtime, "run_contract_matrix", fake_matrix)
    capsys.readouterr()

    assert _run_upgrade(layout) == 0
    output = capsys.readouterr().out
    assert matrix_calls == [
        (NEW, layout.candidate(NEW), PLATFORM)
    ]
    assert "upgraded" in output
    assert NEW in output
    assert "0.2.1-rc.5" in output
    assert "source = activated" in output
    assert "rollback = 0.2.1-rc.5" in output

    status_after = _status(layout)
    assert status_after.returncode == 0
    assert "active = 0.3.0-rc.4" in status_after.stdout
    assert "source = activated" in status_after.stdout
    assert "previous = 0.2.1-rc.5" in status_after.stdout
    assert "rollback = 0.2.1-rc.5" in status_after.stdout

    assert dsh_runtime.main(["rollback", "--root", str(layout.candidates)]) == 0
    rolled = _status(layout)
    assert rolled.returncode == 0
    assert "active = 0.2.1-rc.5" in rolled.stdout
    assert "rollback = builtin" in rolled.stdout


def test_corrupt_download_returns_nonzero_and_keeps_old_runtime(
    layout: UpgradeLayout, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _seed_old(layout)
    _use_packument(layout, monkeypatch)
    layout.tarball.write_bytes(layout.tarball.read_bytes() + b"corrupt")
    matrix_calls: list[str] = []
    monkeypatch.setattr(
        dsh_runtime, "run_contract_matrix", lambda *args, **kwargs: matrix_calls.append("called")
    )
    capsys.readouterr()

    code = _run_upgrade(layout, NEW)

    captured = capsys.readouterr()
    assert code == 1
    assert matrix_calls == []
    assert "integrity" in captured.err
    assert not layout.candidate(NEW).exists()
    status = _status(layout)
    assert status.returncode == 0
    assert "active = 0.2.1-rc.5" in status.stdout


def test_probe_verification_failure_returns_nonzero_and_keeps_old_runtime(
    layout: UpgradeLayout, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _seed_old(layout)
    _use_packument(layout, monkeypatch)
    layout.reported_version_file.write_text("9.9.9\n", encoding="utf-8")
    matrix_calls: list[str] = []
    monkeypatch.setattr(
        dsh_runtime, "run_contract_matrix", lambda *args, **kwargs: matrix_calls.append("called")
    )
    capsys.readouterr()

    code = _run_upgrade(layout, NEW)

    captured = capsys.readouterr()
    assert code == 1
    assert matrix_calls == []
    assert "failed" in captured.err
    status = _status(layout)
    assert status.returncode == 0
    assert "active = 0.2.1-rc.5" in status.stdout


def test_contract_matrix_failure_returns_nonzero_and_keeps_old_runtime(
    layout: UpgradeLayout, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _seed_old(layout)
    _use_packument(layout, monkeypatch)

    def failing_matrix(*args, **kwargs):
        raise dsh_runtime.Refused("the DSH contract matrix exited 1: injected failure")

    monkeypatch.setattr(dsh_runtime, "run_contract_matrix", failing_matrix)
    capsys.readouterr()

    code = _run_upgrade(layout, NEW)

    captured = capsys.readouterr()
    assert code == 1
    assert "contract matrix" in captured.err
    status = _status(layout)
    assert status.returncode == 0
    assert "active = 0.2.1-rc.5" in status.stdout


def test_missing_bwrap_blocks_upgrade_with_exit_three_and_keeps_old_runtime(
    layout: UpgradeLayout, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _seed_old(layout)
    _use_packument(layout, monkeypatch)
    real_which = dsh_runtime.shutil.which

    def without_bwrap(name: str):
        if name == "bwrap":
            return None
        return real_which(name)

    monkeypatch.setattr(dsh_runtime.shutil, "which", without_bwrap)
    capsys.readouterr()

    code = _run_upgrade(layout, NEW)

    captured = capsys.readouterr()
    assert code == 3
    assert "BLOCKED" in captured.err
    assert "bwrap" in captured.err
    status = _status(layout)
    assert status.returncode == 0
    assert "active = 0.2.1-rc.5" in status.stdout


def test_upgrade_retries_after_an_interrupted_prepare(
    layout: UpgradeLayout, monkeypatch: pytest.MonkeyPatch
) -> None:
    _seed_old(layout)
    stale = (
        layout.candidates
        / PLATFORM
        / f"{dsh_runtime.STAGING_PREFIX}{NEW}-4242"
    )
    stale.mkdir(parents=True)
    (stale / "partial.tgz").write_bytes(b"half a download")
    _use_packument(layout, monkeypatch)
    monkeypatch.setattr(
        dsh_runtime, "run_contract_matrix", lambda *args, **kwargs: None
    )

    assert _run_upgrade(layout, NEW) == 0

    assert not stale.exists()
    assert layout.candidate(NEW).is_dir()
    status = _status(layout)
    assert status.returncode == 0
    assert "active = 0.3.0-rc.4" in status.stdout
    assert "rollback = 0.2.1-rc.5" in status.stdout
