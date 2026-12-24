"""Contract of the shared Windows DSH packaging payload checker."""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
CHECKER = ROOT / "scripts" / "dsh_packaging_runtime.py"
MANIFEST = ROOT / "runtime" / "dsh" / "manifest.json"
PACKAGE = "@deepseek-ai/dsh"
VERSION = "0.3.0-rc.4"
NODE_VERSION = "24.22.3"
PLATFORM = "win32-x64"


def _write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8", newline="\n")


def _manifest() -> dict:
    return json.loads(MANIFEST.read_text(encoding="utf-8"))


def _pe_image(machine: int) -> bytes:
    pe_offset = 0x40
    image = bytearray(pe_offset)
    image[:2] = b"MZ"
    image[0x3C:0x40] = pe_offset.to_bytes(4, "little")
    image += b"PE\x00\x00"
    image += machine.to_bytes(2, "little")
    image += b"\x00" * 18
    return bytes(image)


def _fake_node(path: Path, version: str = NODE_VERSION) -> None:
    _write(path, f"#!/bin/sh\nprintf 'v{version}\\n'\n")
    path.chmod(0o755)


def _payload(
    root: Path,
    *,
    version: str = VERSION,
    node_version: str = NODE_VERSION,
    integrity: str | None = None,
    resolved: str | None = None,
    lock_dependencies: dict | None = None,
    write_node: bool = True,
    node_bytes: bytes | None = None,
    write_entry: bool = True,
    write_lock: bool = True,
) -> Path:
    manifest = _manifest()
    release = manifest["releases"][VERSION]
    payload = root / "dsh-runtime"
    payload.mkdir(parents=True, exist_ok=True)
    _write(
        payload / "node_modules" / PACKAGE / "package.json",
        json.dumps({"name": PACKAGE, "version": version}),
    )
    if write_entry:
        _write(payload / manifest["entry"], "console.log('stub')\n")
    _write(payload / "NODE-LICENSE.txt", "Node license\n")
    if write_node:
        node = payload / "node.exe"
        if node_bytes is not None:
            node.write_bytes(node_bytes)
        else:
            _fake_node(node, node_version)
    if write_lock:
        _write(
            payload / "package-lock.json",
            json.dumps(
                {
                    "lockfileVersion": 3,
                    "packages": {
                        "": {
                            "dependencies": lock_dependencies
                            or {PACKAGE: VERSION}
                        },
                        f"node_modules/{PACKAGE}": {
                            "version": VERSION,
                            "resolved": resolved or release["tarball"],
                            "integrity": integrity or release["integrity"],
                        },
                    },
                },
                indent=2,
            ),
        )
    return payload


def _run(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(CHECKER), *args],
        capture_output=True,
        text=True,
        check=False,
    )


def _manifest_copy(tmp_path: Path) -> Path:
    target = tmp_path / "runtime" / "dsh"
    shutil.copytree(MANIFEST.parent / "locks", target / "locks")
    shutil.copy2(MANIFEST, target / "manifest.json")
    return target / "manifest.json"


def test_the_manifest_pins_the_default_release_and_windows_node() -> None:
    manifest = _manifest()

    assert manifest["defaultRelease"] == VERSION
    release = manifest["releases"][VERSION]
    assert release["engines"] == "^24.22.3 || >=26.13.1"
    assert release["tarball"].endswith(f"/dsh-{VERSION}.tgz")
    assert release["integrity"].startswith("sha512-")
    assert (MANIFEST.parent / release["lock"] / "package-lock.json").is_file()
    node = manifest["node"][PLATFORM]
    assert node["package"] == "node-win-x64"
    assert node["version"] == NODE_VERSION
    assert node["tarball"].endswith(f"/node-win-x64-{NODE_VERSION}.tgz")
    assert node["integrity"].startswith("sha512-")
    lock = json.loads(
        (MANIFEST.parent / release["lock"] / "package-lock.json").read_text(
            encoding="utf-8"
        )
    )
    installed = lock["packages"][f"node_modules/{PACKAGE}"]
    assert installed["version"] == VERSION
    assert installed["integrity"] == release["integrity"]
    assert installed["resolved"] == release["tarball"]


def test_the_checker_accepts_a_payload_matching_the_manifest(tmp_path: Path) -> None:
    payload = _payload(tmp_path)
    manifest = _manifest_copy(tmp_path)
    node_sha = hashlib.sha256((payload / "node.exe").read_bytes()).hexdigest()
    _mutate_manifest(
        manifest,
        lambda d: d["node"][PLATFORM].__setitem__("binarySha256", node_sha),
    )

    result = _run("--manifest", str(manifest), "--root", str(payload))

    assert result.returncode == 0, result.stderr
    assert (
        f"verified {PACKAGE}@{VERSION} on {PLATFORM} with node-win-x64@{NODE_VERSION}"
        in result.stdout
    )


def test_the_checker_refuses_a_node_binary_whose_hash_disagrees_with_the_manifest(
    tmp_path: Path,
) -> None:
    payload = _payload(tmp_path)
    marker = tmp_path / "node-was-executed"
    node = payload / "node.exe"
    _write(node, f"#!/bin/sh\ntouch {marker}\nprintf 'v{NODE_VERSION}\\n'\n")
    node.chmod(0o755)

    result = _run("--manifest", str(MANIFEST), "--root", str(payload))

    assert result.returncode == 1
    assert "binarySha256" in result.stderr
    assert not marker.exists(), "the unverified node binary must not be executed"



@pytest.mark.skipif(sys.platform == "win32", reason="fake node uses a POSIX shebang")
@pytest.mark.parametrize(
    "mutation, expected",
    [
        ({"version": "0.2.1-rc.5"}, "version"),
        ({"integrity": "sha512-" + "A" * 86 + "=="}, "integrity"),
        (
            {"resolved": "https://registry.npmjs.org/@deepseek-ai/dsh/-/dsh-0.2.1-rc.5.tgz"},
            "resolves from",
        ),
        ({"lock_dependencies": {PACKAGE: "0.2.1-rc.5"}}, "root dependencies"),
        ({"node_version": "24.14.1"}, "manifest pins"),
        ({"write_node": False}, "Node executable is missing"),
        ({"node_bytes": _pe_image(0xAA64)}, "expected AMD64 (0x8664)"),
        ({"write_entry": False}, "CLI entry is missing"),
        ({"write_lock": False}, "package lock is missing"),
    ],
)
def test_the_checker_refuses_a_payload_that_disagrees_with_the_manifest(
    tmp_path: Path, mutation: dict, expected: str
) -> None:
    payload = _payload(tmp_path, **mutation)
    manifest = _manifest_copy(tmp_path)
    node = payload / "node.exe"
    if node.is_file():
        node_sha = hashlib.sha256(node.read_bytes()).hexdigest()
        _mutate_manifest(
            manifest,
            lambda d: d["node"][PLATFORM].__setitem__("binarySha256", node_sha),
        )

    result = _run("--manifest", str(manifest), "--root", str(payload))

    assert result.returncode == 1
    assert expected in result.stderr


def _mutate_manifest(path: Path, mutation) -> None:
    document = json.loads(path.read_text(encoding="utf-8"))
    mutation(document)
    _write(path, json.dumps(document, indent=2) + "\n")


@pytest.mark.parametrize(
    "mutation, expected",
    [
        (lambda d: d.pop("defaultRelease"), "defaultRelease"),
        (lambda d: d.__setitem__("defaultRelease", "9.9.9"), "not declared"),
        (lambda d: d["node"].pop(PLATFORM), "win32-x64"),
        (lambda d: d["node"][PLATFORM].pop("version"), "version"),
        (lambda d: d["node"][PLATFORM].pop("tarball"), "tarball"),
        (lambda d: d["node"][PLATFORM].pop("integrity"), "integrity"),
        (lambda d: d["node"][PLATFORM].pop("binarySha256"), "binarySha256"),
        (
            lambda d: d["node"][PLATFORM].__setitem__("binarySha256", "not-a-sha256"),
            "binarySha256",
        ),
        (
            lambda d: d["node"][PLATFORM].update(
                {
                    "version": "24.21.0",
                    "tarball": "https://registry.npmjs.org/node-win-x64/-/node-win-x64-24.21.0.tgz",
                }
            ),
            "engines",
        ),
        (lambda d: d["releases"][VERSION].pop("integrity"), "integrity"),
        (lambda d: d["releases"][VERSION].pop("lock"), "lock"),
        (
            lambda d: d["releases"][VERSION].__setitem__(
                "tarball", "https://example.invalid/dsh-0.3.0-rc.4.tgz"
            ),
            "registry.npmjs.org",
        ),
        (
            lambda d: d["releases"][VERSION].__setitem__("tarball", "not-a-url"),
            "http(s) URL",
        ),
    ],
)
def test_the_checker_refuses_a_manifest_missing_required_fields(
    tmp_path: Path, mutation, expected: str
) -> None:
    manifest = _manifest_copy(tmp_path)
    _mutate_manifest(manifest, mutation)
    payload = _payload(tmp_path)

    result = _run("--manifest", str(manifest), "--root", str(payload))

    assert result.returncode == 2
    assert expected in result.stderr


def test_the_checker_refuses_a_committed_lock_that_disagrees_with_the_manifest(
    tmp_path: Path,
) -> None:
    manifest = _manifest_copy(tmp_path)
    lock_path = manifest.parent / "locks" / VERSION / "package-lock.json"
    document = json.loads(lock_path.read_text(encoding="utf-8"))
    document["packages"][f"node_modules/{PACKAGE}"]["integrity"] = (
        "sha512-" + "B" * 86 + "=="
    )
    _write(lock_path, json.dumps(document, indent=2) + "\n")
    payload = _payload(tmp_path)

    result = _run("--manifest", str(manifest), "--root", str(payload))

    assert result.returncode == 2
    assert "integrity" in result.stderr


def test_the_checker_refuses_a_missing_payload_root(tmp_path: Path) -> None:
    result = _run("--manifest", str(MANIFEST), "--root", str(tmp_path / "missing"))

    assert result.returncode == 1
    assert "DSH runtime directory is missing" in result.stderr
