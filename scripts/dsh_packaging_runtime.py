"""Verify a Windows DSH runtime payload against ``runtime/dsh/manifest.json``.

Both Windows packaging entry points (``scripts/package_windows_portable.ps1``
and ``desktop/scripts/package-installer.ps1``) call this checker instead of
pinning a DSH version, a Node version or a Node executable hash of their own.
The manifest's ``defaultRelease`` selects the shipped release; its ``win32-x64``
entry selects the Node runtime. A missing field, an unknown default release, a
DSH/Node version mismatch, a dependency or integrity mismatch, or a foreign
platform refuses packaging with a non-zero exit code.
"""

from __future__ import annotations

import argparse
import base64
import binascii
import hashlib
import json
import re
import subprocess
import sys
import urllib.parse
from collections.abc import Mapping
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_MANIFEST = ROOT / "runtime" / "dsh" / "manifest.json"
TARGET_PLATFORM = "win32-x64"
SCHEMA_VERSION = 1
INTEGRITY = re.compile(r"^(sha512|sha256|sha1)-([A-Za-z0-9+/=]+)$")
HASHERS = {"sha512": hashlib.sha512, "sha256": hashlib.sha256, "sha1": hashlib.sha1}
PE_MACHINE_NAMES = {
    0x014C: "x86 (I386)",
    0x01C0: "ARM",
    0x01C4: "ARMNT",
    0x0200: "IA64",
    0xAA64: "ARM64",
    0x8664: "AMD64",
}
WINDOWS_X64_MACHINE = 0x8664
EXIT_OK = 0
EXIT_REFUSED = 1
EXIT_INVALID = 2


class ManifestError(ValueError):
    """The release manifest cannot be used for Windows packaging."""


class Refused(RuntimeError):
    """The DSH payload does not match the manifest required for Windows."""


def _text(container: Mapping[str, Any], key: str, context: str) -> str:
    value = container.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ManifestError(f"{context}: {key} must be a non-empty string")
    return value.strip()


def _mapping(container: Mapping[str, Any], key: str, context: str) -> Mapping[str, Any]:
    value = container.get(key)
    if not isinstance(value, dict) or not value:
        raise ManifestError(f"{context}: {key} must be a non-empty object")
    return value


def _http_url(value: str, context: str) -> str:
    parts = urllib.parse.urlsplit(value)
    if parts.scheme not in {"http", "https"} or not parts.netloc:
        raise ManifestError(f"{context}: {value!r} must be an http(s) URL")
    return value


def _relative(value: str, context: str) -> str:
    candidate = Path(value)
    if candidate.is_absolute() or ".." in candidate.parts:
        raise ManifestError(f"{context}: {value!r} must be a repository-relative path")
    return candidate.as_posix()


def _integrity(value: str, context: str) -> str:
    match = INTEGRITY.fullmatch(value.strip())
    if match is None:
        raise ManifestError(f"{context}: unsupported integrity {value!r}")
    algorithm, encoded = match.groups()
    try:
        base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError) as error:
        raise ManifestError(f"{context}: integrity {value!r} is not base64") from error
    if algorithm not in HASHERS:
        raise ManifestError(f"{context}: unsupported integrity algorithm {algorithm!r}")
    return value


def _pe_machine(path: Path) -> int | None:
    data = path.read_bytes()[:4096]
    if not data.startswith(b"MZ") or len(data) < 0x40:
        return None
    offset = int.from_bytes(data[0x3C:0x40], "little")
    if offset + 6 > len(data) or data[offset : offset + 4] != b"PE\x00\x00":
        return None
    return int.from_bytes(data[offset + 4 : offset + 6], "little")


def _load_json_object(path: Path, context: str) -> dict[str, Any]:
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except OSError as error:
        raise ManifestError(f"{context}: cannot read {path}: {error}") from error
    except json.JSONDecodeError as error:
        raise ManifestError(f"{context}: {path} is not valid JSON: {error}") from error
    if not isinstance(document, dict):
        raise ManifestError(f"{context}: {path} root must be an object")
    return document


def _check_tarball(
    tarball: str, package: str, version: str, registry_host: str, context: str
) -> None:
    _http_url(tarball, f"{context}.tarball")
    if urllib.parse.urlsplit(tarball).netloc != registry_host:
        raise ManifestError(f"{context}.tarball must come from {registry_host}")
    leaf = package.rsplit("/", 1)[-1]
    if not tarball.endswith(f"/{leaf}-{version}.tgz"):
        raise ManifestError(f"{context}.tarball does not address {leaf}-{version}.tgz")


def _verify_lock_pins(
    lock_document: Mapping[str, Any],
    package: str,
    version: str,
    integrity: str,
    tarball: str,
    registry_host: str,
    context: str,
) -> None:
    """Require a package-lock to pin one package version, source and integrity."""
    packages = lock_document.get("packages")
    if not isinstance(packages, dict):
        raise ManifestError(f"{context}: packages must be an object")
    expected = {package: version}
    root = packages.get("") or {}
    if not isinstance(root, dict) or dict(root.get("dependencies") or {}) != expected:
        raise ManifestError(f"{context}: root dependencies must pin {package} to {version}")
    installed = packages.get(f"node_modules/{package}")
    if not isinstance(installed, dict):
        raise ManifestError(f"{context}: node_modules/{package} is missing")
    if installed.get("version") != version:
        raise ManifestError(
            f"{context}: node_modules/{package} resolves {installed.get('version')!r}, not {version!r}"
        )
    if installed.get("integrity") != integrity:
        raise ManifestError(
            f"{context}: node_modules/{package} integrity does not match {integrity}"
        )
    if installed.get("resolved") != tarball:
        raise ManifestError(
            f"{context}: node_modules/{package} resolves from {installed.get('resolved')!r}, not {tarball!r}"
        )
    for name, record in sorted(packages.items()):
        if not isinstance(record, dict):
            continue
        resolved = record.get("resolved")
        if not resolved:
            continue
        host = urllib.parse.urlsplit(str(resolved)).netloc
        if host != registry_host:
            raise ManifestError(
                f"{context}: {name or '<root>'} resolves from {host}, not {registry_host}"
            )


def load_manifest(
    path: Path, platform: str
) -> tuple[dict[str, Any], str, Mapping[str, Any], Mapping[str, Any]]:
    target = Path(path)
    document = _load_json_object(target, "manifest")
    if document.get("schemaVersion") != SCHEMA_VERSION:
        raise ManifestError(
            f"manifest: schemaVersion {document.get('schemaVersion')!r} is not {SCHEMA_VERSION}"
        )
    package = _text(document, "package", "manifest")
    _text(document, "profile", "manifest")
    registry = _http_url(_text(document, "registry", "manifest"), "manifest.registry")
    registry_host = urllib.parse.urlsplit(registry).netloc
    entry = _relative(_text(document, "entry", "manifest"), "manifest.entry")
    default_release = _text(document, "defaultRelease", "manifest")
    nodes = _mapping(document, "node", "manifest")
    if platform not in nodes:
        raise ManifestError(
            f"manifest.node has no {platform} entry; packaging requires {platform}"
        )
    node = nodes[platform]
    if not isinstance(node, dict):
        raise ManifestError(f"manifest.node.{platform} must be an object")
    node_context = f"manifest.node.{platform}"
    node_package = _text(node, "package", node_context)
    node_version = _text(node, "version", node_context)
    if not re.fullmatch(r"\d+\.\d+\.\d+", node_version):
        raise ManifestError(f"{node_context}.version must be numeric, got {node_version!r}")
    node_tarball = _http_url(_text(node, "tarball", node_context), f"{node_context}.tarball")
    _check_tarball(node_tarball, node_package, node_version, registry_host, node_context)
    _integrity(_text(node, "integrity", node_context), f"{node_context}.integrity")
    node_binary_sha = _text(node, "binarySha256", node_context)
    if not re.fullmatch(r"[0-9a-f]{64}", node_binary_sha):
        raise ManifestError(
            f"{node_context}.binarySha256 must be 64 lowercase hex characters"
        )
    binary = _relative(_text(node, "binary", node_context), f"{node_context}.binary")
    releases = _mapping(document, "releases", "manifest")
    if default_release not in releases:
        raise ManifestError(
            f"manifest.defaultRelease {default_release!r} is not declared in releases"
        )
    release = releases[default_release]
    if not isinstance(release, dict):
        raise ManifestError(f"manifest.releases.{default_release} must be an object")
    release_context = f"manifest.releases.{default_release}"
    _text(release, "tarball", release_context)
    tarball = _http_url(release["tarball"], f"{release_context}.tarball")
    _check_tarball(tarball, package, default_release, registry_host, release_context)
    integrity = _integrity(
        _text(release, "integrity", release_context), f"{release_context}.integrity"
    )
    engines = release.get("engines")
    if engines is not None and (not isinstance(engines, str) or not engines.strip()):
        raise ManifestError(f"{release_context}.engines must be a range string or null")
    lock = _relative(_text(release, "lock", release_context), f"{release_context}.lock")
    lock_dir = target.resolve().parent / lock
    package_json = _load_json_object(lock_dir / "package.json", f"{release_context}.lock")
    if dict(package_json.get("dependencies") or {}) != {package: default_release}:
        raise ManifestError(
            f"{release_context}.lock package.json does not pin {package} to {default_release}"
        )
    lock_document = _load_json_object(
        lock_dir / "package-lock.json", f"{release_context}.lock"
    )
    _verify_lock_pins(
        lock_document,
        package,
        default_release,
        integrity,
        tarball,
        registry_host,
        f"{release_context}.lock",
    )
    _verify_engines(node_version, engines, release_context)
    normalized = {
        "package": package,
        "entry": entry,
        "defaultRelease": default_release,
        "registry": registry,
        "releases": {default_release: {"tarball": tarball, "integrity": integrity, "lock": lock}},
        "node": {
            platform: {
                "package": node_package,
                "version": node_version,
                "tarball": node_tarball,
                "integrity": node["integrity"],
                "binarySha256": node_binary_sha,
                "binary": binary,
            }
        },
    }
    return normalized, default_release, normalized["releases"][default_release], normalized["node"][platform]


def _parse_version(text: str, context: str) -> tuple[int, int, int]:
    match = re.fullmatch(r"(\d+)(?:\.(\d+))?(?:\.(\d+))?", text.strip())
    if match is None:
        raise ManifestError(f"{context}: {text!r} is not a numeric version")
    return tuple(int(part) if part else 0 for part in match.groups())


def _comparator_holds(current: tuple[int, int, int], token: str) -> bool:
    match = re.fullmatch(r"(>=|<=|>|<|=|\^|~)?\s*(\S+)", token.strip())
    if match is None:
        raise ManifestError(f"engines: unsupported comparator {token!r}")
    operator, literal = match.group(1) or "=", match.group(2)
    target = _parse_version(literal, "engines")
    if operator == "=":
        return current == target
    if operator == ">=":
        return current >= target
    if operator == "<=":
        return current <= target
    if operator == ">":
        return current > target
    if operator == "<":
        return current < target
    major, minor, patch = target
    if operator == "^":
        upper = (major + 1, 0, 0) if major else ((0, minor + 1, 0) if minor else (0, 0, patch + 1))
    else:
        upper = (major, minor + 1, 0)
    return target <= current < upper


def _verify_engines(node_version: str, engines: str | None, context: str) -> None:
    if engines is None or not engines.strip():
        return
    current = _parse_version(node_version, context)
    if not any(
        tokens and all(_comparator_holds(current, token) for token in tokens)
        for tokens in (alternative.split() for alternative in engines.split("||"))
    ):
        raise ManifestError(
            f"{context}: Node {node_version} does not satisfy engines {engines!r}"
        )


def _node_version(binary: Path) -> str:
    try:
        completed = subprocess.run(
            [str(binary), "--version"], capture_output=True, text=True, check=False
        )
    except OSError as error:
        raise Refused(f"cannot execute the packaged Node runtime {binary}: {error}") from error
    if completed.returncode != 0:
        detail = " ".join((completed.stderr or completed.stdout).split())
        raise Refused(f"{binary} did not report a version: {detail}")
    return completed.stdout.strip().lstrip("v")


def verify_payload(
    manifest_path: Path, root: Path, platform: str = TARGET_PLATFORM
) -> dict[str, str]:
    manifest, version, release, node = load_manifest(manifest_path, platform)
    payload = Path(root)
    if not payload.is_dir():
        raise Refused(f"DSH runtime directory is missing: {payload}")
    package = manifest["package"]
    metadata_path = payload / "node_modules" / package / "package.json"
    try:
        metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    except OSError as error:
        raise Refused(f"DSH package metadata is missing: {metadata_path}") from error
    except json.JSONDecodeError as error:
        raise Refused(f"DSH package metadata is invalid JSON: {metadata_path}: {error}") from error
    if metadata.get("version") != version:
        raise Refused(
            f"DSH payload reports version {metadata.get('version')!r}; the manifest defaultRelease is {version!r}"
        )
    entry = payload / manifest["entry"]
    if not entry.is_file():
        raise Refused(f"DSH CLI entry is missing: {entry}")
    lock_path = payload / "package-lock.json"
    try:
        lock_document = json.loads(lock_path.read_text(encoding="utf-8"))
    except OSError as error:
        raise Refused(f"DSH runtime package lock is missing: {lock_path}") from error
    except json.JSONDecodeError as error:
        raise Refused(f"DSH runtime package lock is invalid JSON: {lock_path}: {error}") from error
    if not isinstance(lock_document, dict):
        raise Refused(f"DSH runtime package lock root must be an object: {lock_path}")
    registry_host = urllib.parse.urlsplit(manifest["registry"]).netloc
    try:
        _verify_lock_pins(
            lock_document,
            package,
            version,
            release["integrity"],
            release["tarball"],
            registry_host,
            str(lock_path),
        )
    except ManifestError as error:
        raise Refused(str(error)) from error
    node_path = payload / Path(node["binary"]).name
    if not node_path.is_file():
        raise Refused(
            f"packaged Node executable is missing: {node_path} (manifest expects {node['package']}@{node['version']})"
        )
    machine = _pe_machine(node_path)
    if machine is not None and machine != WINDOWS_X64_MACHINE:
        label = PE_MACHINE_NAMES.get(machine, f"0x{machine:04x}")
        raise Refused(
            f"{node_path} targets {label}, expected AMD64 (0x8664) for {platform}"
        )
    observed = _node_version(node_path)
    if observed != node["version"]:
        raise Refused(
            f"packaged Node reports {observed or '<empty>'}; the manifest pins {node['package']}@{node['version']}"
        )
    actual_sha = hashlib.sha256(node_path.read_bytes()).hexdigest()
    if actual_sha != node["binarySha256"]:
        raise Refused(
            f"{node_path} sha256 {actual_sha} does not match manifest node.{platform}.binarySha256"
        )
    return {
        "package": package,
        "version": version,
        "platform": platform,
        "tarball": release["tarball"],
        "integrity": release["integrity"],
        "lock": release["lock"],
        "node_package": node["package"],
        "node_version": node["version"],
        "node_integrity": node["integrity"],
        "node_binary_sha256": node["binarySha256"],
        "root": str(payload),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", default=str(DEFAULT_MANIFEST))
    parser.add_argument("--root", required=True, help="DSH runtime payload directory")
    parser.add_argument("--platform", default=TARGET_PLATFORM)
    args = parser.parse_args(argv)
    try:
        result = verify_payload(Path(args.manifest), Path(args.root), args.platform)
    except ManifestError as error:
        print(f"error: {error}", file=sys.stderr)
        return EXIT_INVALID
    except Refused as error:
        print(f"refused: {error}", file=sys.stderr)
        return EXIT_REFUSED
    print(
        f"verified {result['package']}@{result['version']} on {result['platform']} "
        f"with {result['node_package']}@{result['node_version']} "
        f"(integrity {result['integrity']})"
    )
    return EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
