"""Contract of ``scripts/dsh-runtime.py`` and ``runtime/dsh/manifest.json``.

The manifest is the single place a shipped DSH/Node version is written down, so
these tests own what it may say: every release pins an integrity that the locked
dependency description also records, every platform pins a Node runtime from the
same registry, and the release's ``engines.node`` range is the one decision the
preparer must enforce.

``prepare`` is the only writer. It either publishes a complete candidate or
publishes nothing: an integrity mismatch, a failed install, a foreign platform or
a Node runtime outside the release's ``engines`` range may not leave a half-built
tree behind, and may not disturb a candidate that is already published.
"""

from __future__ import annotations

import base64
import gzip
import hashlib
import importlib.util
import io
import json
import os
import sys
import tarfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "dsh-runtime.py"
MANIFEST = ROOT / "runtime" / "dsh" / "manifest.json"
PACKAGE = "@deepseek-ai/dsh"
VERSION = "0.3.0-rc.4"
ENGINES = "^24.22.3 || >=26.13.1"
PLATFORM = "linux-x64"


def _load_module():
    spec = importlib.util.spec_from_file_location("dsh_runtime_under_test", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


dsh_runtime = _load_module()


def _registry(document):
    def fetch(registry: str, package: str):
        del registry, package
        return document

    return fetch


def _no_executable(_command: str) -> None:
    """Pretend nothing is installed on ``PATH``."""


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


def _node_tarball(version: str) -> bytes:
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
            ("bin/node", f"#!/bin/sh\necho v{version}\n".encode(), 0o755),
        )
    )


FAKE_NPM = '''#!{python}
import json, os, pathlib, shutil, sys

args = sys.argv[1:]
command = args[0] if args else ""
calls = pathlib.Path(os.environ["FAKE_NPM_CALLS"])
with calls.open("a", encoding="utf-8") as handle:
    handle.write(command + "\\n")

if command == "ci":
    package = os.environ["FAKE_DSH_PACKAGE"]
    root = pathlib.Path.cwd() / "node_modules" / package
    (root / "lib").mkdir(parents=True, exist_ok=True)
    metadata = {{"name": package, "version": os.environ["FAKE_DSH_VERSION"]}}
    engines = os.environ.get("FAKE_DSH_ENGINES", "")
    if engines:
        metadata["engines"] = {{"node": engines}}
    (root / "package.json").write_text(json.dumps(metadata), encoding="utf-8")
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


class Layout:
    """A synthetic manifest tree, a fake npm and the directory to prepare into."""

    def __init__(self, root: Path, tarball: Path, calls: Path) -> None:
        self.root = root
        self.tarball = tarball
        self.calls = calls
        self.manifest_path = root / "runtime" / "manifest.json"
        self.candidates = root / "candidates"

    @property
    def manifest(self) -> dict:
        return json.loads(self.manifest_path.read_text(encoding="utf-8"))

    def write_manifest(self, document: dict) -> None:
        self.manifest_path.write_text(json.dumps(document, indent=2), encoding="utf-8")

    def load(self) -> dict:
        return dsh_runtime.load_manifest(self.manifest_path)

    def prepare(self, *, version: str = VERSION, platform: str = PLATFORM):
        return dsh_runtime.prepare(
            self.load(),
            version=version,
            platform=platform,
            root=self.candidates,
            manifest_path=self.manifest_path,
        )

    def candidate(self, *, version: str = VERSION, platform: str = PLATFORM) -> Path:
        return self.candidates / platform / version

    def leftovers(self) -> list[Path]:
        return sorted(self.candidates.rglob(f"{dsh_runtime.STAGING_PREFIX}*"))

    def npm_calls(self) -> list[str]:
        if not self.calls.is_file():
            return []
        return self.calls.read_text(encoding="utf-8").split()


def _write_lock(root: Path, version: str, integrity: str) -> None:
    lock_dir = root / "runtime" / dsh_runtime.load_manifest(MANIFEST)[
        "releases"
    ][version]["lock"]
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
def layout(tmp_path: Path) -> Layout:
    node_version = "24.22.3"
    tarball = tmp_path / f"node-linux-x64-{node_version}.tgz"
    tarball.write_bytes(_node_tarball(node_version))
    integrity = _integrity(tarball.read_bytes())
    manifest = dsh_runtime.load_manifest(MANIFEST)
    release_integrity = manifest["releases"][VERSION]["integrity"]
    _write_lock(tmp_path, VERSION, release_integrity)
    layout = Layout(tmp_path, tarball, tmp_path / "npm-calls.txt")
    layout.write_manifest(
        {
            "schemaVersion": 1,
            "package": PACKAGE,
            "profile": "sdk",
            "registry": "https://registry.npmjs.org",
            "entry": f"node_modules/{PACKAGE}/lib/bin.js",
            "node": {
                PLATFORM: {
                    "package": "node-linux-x64",
                    "version": node_version,
                    "tarball": (
                        "https://registry.npmjs.org/node-linux-x64/-/"
                        f"node-linux-x64-{node_version}.tgz"
                    ),
                    "integrity": integrity,
                    "binary": "bin/node",
                }
            },
            "releases": {
                VERSION: {
                    "engines": ENGINES,
                    "tarball": (
                        f"https://registry.npmjs.org/{PACKAGE}/-/dsh-{VERSION}.tgz"
                    ),
                    "integrity": release_integrity,
                    "lock": f"locks/{VERSION}",
                }
            },
        }
    )
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    fake = bin_dir / "npm"
    fake.write_text(FAKE_NPM.format(python=sys.executable), encoding="utf-8")
    fake.chmod(0o755)
    monkey = pytest.MonkeyPatch()
    monkey.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}")
    monkey.setenv("FAKE_NPM_CALLS", str(layout.calls))
    monkey.setenv("FAKE_NODE_TARBALL", str(tarball))
    monkey.setenv("FAKE_DSH_PACKAGE", PACKAGE)
    monkey.setenv("FAKE_DSH_VERSION", VERSION)
    monkey.setenv("FAKE_DSH_ENGINES", ENGINES)
    monkey.setattr(dsh_runtime, "host_platform", lambda: PLATFORM)
    try:
        yield layout
    finally:
        monkey.undo()


def test_the_manifest_names_one_release_per_version_and_one_node_per_platform() -> None:
    manifest = dsh_runtime.load_manifest(MANIFEST)
    lock_root = MANIFEST.parent

    assert manifest["schemaVersion"] == 1
    assert manifest["package"] == PACKAGE
    assert manifest["profile"] == "sdk"
    assert manifest["entry"] == f"node_modules/{PACKAGE}/lib/bin.js"
    releases = manifest["releases"]
    assert set(releases) == {"0.2.1-rc.5", VERSION}
    assert releases[VERSION]["engines"] == ENGINES
    assert releases["0.2.1-rc.5"]["engines"] is None
    for version, release in releases.items():
        assert release["integrity"].startswith("sha512-"), version
        assert release["tarball"].endswith(f"/dsh-{version}.tgz")
        locked = (lock_root / release["lock"] / "package-lock.json").is_file()
        assert locked, f"{version} has no locked dependency description"
    assert {"linux-x64", "win32-x64"} <= set(manifest["node"])
    for platform, node in manifest["node"].items():
        assert node["version"] == "24.22.3", platform
        assert dsh_runtime.satisfies(node["version"], releases[VERSION]["engines"])


def test_the_committed_locks_describe_exactly_the_manifest_release() -> None:
    manifest = dsh_runtime.load_manifest(MANIFEST)

    for version, release in manifest["releases"].items():
        lock_dir = MANIFEST.parent / release["lock"]
        package_path, lock_path = dsh_runtime.load_lock(lock_dir, manifest, version)
        assert package_path.is_file() and lock_path.is_file()
        lock = json.loads(lock_path.read_text(encoding="utf-8"))
        installed = lock["packages"][f"node_modules/{PACKAGE}"]
        assert installed["integrity"] == release["integrity"]
        assert installed["version"] == version


@pytest.mark.parametrize(
    "mutation",
    [
        {"schemaVersion": 2},
        {"package": ""},
        {"registry": "registry.npmjs.org"},
        {"entry": "../elsewhere/bin.js"},
    ],
)
def test_the_manifest_refuses_shape_that_cannot_be_prepared(
    tmp_path: Path, mutation: dict
) -> None:
    document = json.loads(MANIFEST.read_text(encoding="utf-8"))
    document.update(mutation)
    target = tmp_path / "manifest.json"
    target.write_text(json.dumps(document), encoding="utf-8")

    with pytest.raises(dsh_runtime.ManifestError):
        dsh_runtime.load_manifest(target)


def test_the_manifest_refuses_a_release_whose_tarball_is_not_its_version(
    tmp_path: Path,
) -> None:
    document = json.loads(MANIFEST.read_text(encoding="utf-8"))
    document["releases"][VERSION]["tarball"] = (
        f"https://registry.npmjs.org/{PACKAGE}/-/dsh-0.9.9.tgz"
    )
    target = tmp_path / "manifest.json"
    target.write_text(json.dumps(document), encoding="utf-8")

    with pytest.raises(dsh_runtime.ManifestError):
        dsh_runtime.load_manifest(target)


def test_a_lock_that_pins_another_integrity_is_refused(layout: Layout) -> None:
    _write_lock(layout.root, VERSION, "sha512-" + "Z" * 86 + "==")

    with pytest.raises(dsh_runtime.ManifestError):
        layout.prepare()
    assert layout.leftovers() == []


@pytest.mark.parametrize(
    "version, engine, expected",
    [
        ("24.22.3", ENGINES, True),
        ("24.22.2", ENGINES, False),
        ("24.21.0", ENGINES, False),
        ("25.0.0", ENGINES, False),
        ("26.13.1", ENGINES, True),
        ("27.0.0", ENGINES, True),
        ("0.2.1", "^0.2.0", True),
        ("0.3.0", "^0.2.0", False),
        ("1.2.9", "~1.2.3", True),
        ("1.3.0", "~1.2.3", False),
        ("1.0.0", None, True),
        ("1.0.0", "*", True),
    ],
)
def test_engines_ranges_are_evaluated(
    version: str, engine: str | None, expected: bool
) -> None:
    assert dsh_runtime.satisfies(version, engine) is expected


def test_prepare_refuses_a_node_runtime_outside_the_release_engines(
    layout: Layout,
) -> None:
    document = layout.manifest
    document["node"][PLATFORM]["version"] = "24.21.0"
    document["node"][PLATFORM]["tarball"] = (
        "https://registry.npmjs.org/node-linux-x64/-/node-linux-x64-24.21.0.tgz"
    )
    layout.write_manifest(document)

    with pytest.raises(dsh_runtime.Refused, match="engines|requires Node"):
        layout.prepare()
    assert not layout.candidate().exists()
    assert layout.leftovers() == []
    assert layout.npm_calls() == []


def test_prepare_refuses_a_node_tarball_that_does_not_match_its_integrity(
    layout: Layout,
) -> None:
    layout.tarball.write_bytes(_node_tarball("24.22.3") + b"corrupt")

    with pytest.raises(dsh_runtime.Refused, match="integrity"):
        layout.prepare()
    assert not layout.candidate().exists()
    assert layout.leftovers() == []
    assert "ci" in layout.npm_calls()


def test_prepare_records_the_node_runtime_it_staged(layout: Layout) -> None:
    candidate, _ = layout.prepare()

    metadata = json.loads(
        (candidate / "node" / "package.json").read_text(encoding="utf-8")
    )
    assert metadata["version"] == layout.manifest["node"][PLATFORM]["version"]


def test_a_failed_install_publishes_nothing(layout: Layout, monkeypatch) -> None:
    monkeypatch.setenv("FAKE_DSH_CI_EXIT", "1")

    with pytest.raises(dsh_runtime.Refused, match="npm ci failed"):
        layout.prepare()
    assert not layout.candidate().exists()
    assert layout.leftovers() == []


def test_prepare_removes_staging_left_by_an_interrupted_run(layout: Layout) -> None:
    name = f"{dsh_runtime.STAGING_PREFIX}{VERSION}-1"
    abandoned = layout.candidates / PLATFORM / name
    abandoned.mkdir(parents=True)
    (abandoned / "partial.tgz").write_bytes(b"half a download")

    candidate, _ = layout.prepare()

    assert not abandoned.exists()
    assert candidate.is_dir()
    assert layout.leftovers() == []


def test_prepare_reuses_a_published_candidate_without_downloading_again(
    layout: Layout,
) -> None:
    first, reused = layout.prepare()
    assert reused is False
    receipt = (first / dsh_runtime.RECEIPT_NAME).read_text(encoding="utf-8")
    calls = layout.npm_calls()

    second, reused_again = layout.prepare()

    assert reused_again is True
    assert second == first
    assert (second / dsh_runtime.RECEIPT_NAME).read_text(encoding="utf-8") == receipt
    assert layout.npm_calls() == calls
    assert layout.leftovers() == []


def test_a_published_candidate_stays_put_when_the_manifest_changes(
    layout: Layout,
) -> None:
    candidate, _ = layout.prepare()
    receipt = (candidate / dsh_runtime.RECEIPT_NAME).read_bytes()
    document = layout.manifest
    document["node"][PLATFORM]["version"] = "24.22.4"
    layout.write_manifest(document)

    with pytest.raises(dsh_runtime.Refused, match="does not match the manifest"):
        layout.prepare()

    assert (candidate / dsh_runtime.RECEIPT_NAME).read_bytes() == receipt
    assert (candidate / "node" / "bin" / "node").is_file()
    assert layout.leftovers() == []


def test_a_candidate_carries_its_own_node_and_launcher(layout: Layout) -> None:
    candidate, _ = layout.prepare()

    launcher = candidate / dsh_runtime.LAUNCHER_POSIX
    assert launcher.is_file()
    assert os.access(launcher, os.X_OK)
    text = launcher.read_text(encoding="utf-8")
    assert "node/bin/node" in text
    assert f"node_modules/{PACKAGE}/lib/bin.js" in text
    assert "command -v node" not in text
    assert (candidate / "node" / "bin" / "node").is_file()
    receipt_path = candidate / dsh_runtime.RECEIPT_NAME
    receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
    assert receipt["version"] == VERSION
    assert receipt["platform"] == PLATFORM
    assert receipt["node"]["version"] == layout.manifest["node"][PLATFORM]["version"]
    assert layout.leftovers() == []


def test_prepare_refuses_a_foreign_platform_before_downloading(layout: Layout) -> None:
    with pytest.raises(dsh_runtime.UsageError, match="host platform"):
        layout.prepare(platform="win32-x64")
    assert layout.leftovers() == []
    assert layout.npm_calls() == []


def test_a_missing_npm_blocks_instead_of_publishing(
    layout: Layout, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PATH", str(layout.root / "empty"))
    monkeypatch.setattr(dsh_runtime.shutil, "which", _no_executable)

    with pytest.raises(dsh_runtime.Blocked, match="npm"):
        layout.prepare()
    assert not layout.candidate().exists()
    assert layout.leftovers() == []


def test_check_reports_drift_and_writes_nothing(layout: Layout) -> None:
    manifest = layout.load()
    matching = manifest["releases"]
    upstream = {
        "dist-tags": {"latest": VERSION},
        "versions": {
            VERSION: {
                "dist": {"integrity": matching[VERSION]["integrity"]},
                "engines": {"node": ENGINES},
            }
        },
    }

    assert dsh_runtime.check(manifest, fetch=_registry(upstream)) == 0
    assert not layout.candidates.exists()

    upstream["versions"][VERSION]["dist"]["integrity"] = "sha512-" + "Z" * 86 + "=="
    assert dsh_runtime.check(manifest, fetch=_registry(upstream)) == 1

    upstream["versions"][VERSION]["dist"]["integrity"] = matching[VERSION]["integrity"]
    upstream["versions"][VERSION]["engines"] = {"node": ">=26"}
    assert dsh_runtime.check(manifest, fetch=_registry(upstream)) == 1


def test_check_reports_a_release_the_registry_does_not_have(layout: Layout) -> None:
    upstream = {"dist-tags": {}, "versions": {}}

    assert dsh_runtime.check(layout.load(), fetch=_registry(upstream)) == 1


def test_a_registry_that_cannot_be_read_blocks(layout: Layout) -> None:
    def unreachable(registry: str, package: str):
        del registry, package
        raise OSError("no route to host")

    with pytest.raises(dsh_runtime.Blocked):
        dsh_runtime.check(layout.load(), fetch=unreachable)


def test_verify_refuses_an_unprepared_candidate(layout: Layout) -> None:
    with pytest.raises(dsh_runtime.UsageError, match="no prepared candidate"):
        dsh_runtime.verify(
            layout.load(),
            root=layout.candidates,
            platform=PLATFORM,
            python=Path(sys.executable),
        )


def test_verify_compares_the_observed_version_with_the_manifest(
    layout: Layout, monkeypatch
) -> None:
    candidate, _ = layout.prepare()
    probe = layout.root / "probe.py"
    monkeypatch.setattr(dsh_runtime, "PROBE_SCRIPT", probe)

    probe.write_text(
        "print('observed version = " + VERSION + " (matches pinned)')", encoding="utf-8"
    )
    assert (
        dsh_runtime.verify(
            layout.load(),
            versions=[VERSION],
            root=layout.candidates,
            platform=PLATFORM,
            python=Path(sys.executable),
        )
        == 0
    )

    probe.write_text(
        "print('observed version = 0.2.1-rc.5 (differs from pinned)')", encoding="utf-8"
    )
    assert (
        dsh_runtime.verify(
            layout.load(),
            versions=[VERSION],
            root=layout.candidates,
            platform=PLATFORM,
            python=Path(sys.executable),
        )
        == 1
    )


def test_verify_refuses_a_candidate_the_manifest_no_longer_describes(
    layout: Layout, monkeypatch
) -> None:
    candidate, _ = layout.prepare()
    (candidate / dsh_runtime.RECEIPT_NAME).unlink()
    probe = layout.root / "probe.py"
    probe.write_text("print('observed version = " + VERSION + "')", encoding="utf-8")
    monkeypatch.setattr(dsh_runtime, "PROBE_SCRIPT", probe)

    with pytest.raises(dsh_runtime.Refused, match="does not match the manifest"):
        dsh_runtime.verify(
            layout.load(),
            versions=[VERSION],
            root=layout.candidates,
            platform=PLATFORM,
            python=Path(sys.executable),
        )


def test_the_launcher_never_searches_the_ambient_path() -> None:
    manifest = dsh_runtime.load_manifest(MANIFEST)

    posix = dsh_runtime.launcher_text(manifest, "linux-x64")
    assert posix.startswith("#!/bin/sh")
    assert "node/bin/node" in posix
    assert "command -v" not in posix

    windows = dsh_runtime.launcher_text(manifest, "win32-x64")
    assert windows.startswith("@echo off")
    assert "%~dp0node\\bin\\node.exe" in windows


def test_the_platform_keys_cover_the_platforms_the_manifest_declares() -> None:
    manifest = dsh_runtime.load_manifest(MANIFEST)

    declared = {dsh_runtime.PLATFORM_KEYS[key] for key in dsh_runtime.PLATFORM_KEYS}
    assert set(manifest["node"]) <= declared
    assert dsh_runtime.host_platform() in manifest["node"]
