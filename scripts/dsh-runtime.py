"""Prepare isolated DSH runtime candidates from the single release manifest.

``runtime/dsh/manifest.json`` is the one place a shipped DSH and Node version is
written down: it names the package, each release, the Node runtime per platform,
the registry every byte comes from, the tarball integrity and the launch profile.
It decides which versions ship. It does not decide whether a runtime is
compatible with the application; that judgement stays with the backend assembly.

A prepared candidate is ``<root>/<platform>/<version>``::

    dsh                   launcher (``dsh.cmd`` on Windows)
    node/<binary>         the pinned Node runtime, verified against the manifest
    node_modules/...      the locked DSH dependency closure
    runtime.json          receipt: package, versions, integrity, registry, profile

Commands::

    python3 scripts/dsh-runtime.py check
    python3 scripts/dsh-runtime.py prepare --version 0.3.0-rc.4
    python3 scripts/dsh-runtime.py verify --version 0.3.0-rc.4
    python3 scripts/dsh-runtime.py list
    python3 scripts/dsh-runtime.py status
    python3 scripts/dsh-runtime.py activate 0.3.0-rc.4
    python3 scripts/dsh-runtime.py rollback
    python3 scripts/dsh-runtime.py upgrade --version 0.3.0-rc.4
    python3 scripts/dsh-runtime.py upgrade

``check`` only reads the registry: it prints the current dist-tags, their
``engines.node`` ranges, and whether each manifest release still matches upstream.

``prepare`` downloads into a staging directory next to the candidate, checks the
registry host, the locked dependency description, every tarball integrity and the
Node engines range, and publishes with one rename. An interrupted download, a
corrupt tarball, an unmet engines range or a foreign platform publishes nothing
and leaves every published candidate untouched. Repeating ``prepare`` reuses a
published candidate that still matches the manifest.

``verify`` runs the version and configuration probes through
``backend/scripts/dsh-probe-check.py``, the existing replay of the assembly
probes: the launcher finds its own Node, so no ambient ``node`` is needed. It
installs and writes nothing.

``list`` shows the prepared candidates and the active selection; ``status``
reports the active runtime, its source category and the rollback target without
writing state; ``activate`` verifies one prepared version through the assembly's
capability and permission probes and then atomically records it as current
(keeping the previous usable selection); ``rollback`` restores that previous
selection, or clears the selection to fall back to the built-in runtime when
there is none.

``upgrade`` runs check, prepare, verify, the real contract matrix (#1272) and
activate in order for the requested version or the registry ``latest`` release.
It needs ``bwrap`` for the loopback-only matrix run; a missing ``bwrap`` exits
``3`` (BLOCKED), and any failed stage exits non-zero while leaving the previous
selection active. After success it prints the active version, its source and the
rollback target; ``rollback`` restores the previous selection. The Windows
packaging entry points move onto this manifest in #1274.

Exit codes: 0 success, 1 refused or failed, 2 usage or manifest error, 3 blocked
by a toolchain the command needs.
"""

from __future__ import annotations

import argparse
import base64
import binascii
import hashlib
import json
import os
import platform as platform_module
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterable, Mapping
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
MANIFEST_PATH = ROOT / "runtime" / "dsh" / "manifest.json"
CANDIDATE_ROOT = ROOT / "data" / "dsh-runtime"
PROBE_SCRIPT = ROOT / "backend" / "scripts" / "dsh-probe-check.py"
SELECT_SCRIPT = ROOT / "backend" / "scripts" / "dsh-runtime-select.py"
BACKEND_PYTHON = ROOT / "backend" / ".venv" / "bin" / "python"
MATRIX_TEST = "tests/test_dsh_contract_matrix.py"
MATRIX_TIMEOUT_SECONDS = 1800.0
RECEIPT_NAME = "runtime.json"
LAUNCHER_POSIX = "dsh"
LAUNCHER_WINDOWS = "dsh.cmd"
STAGING_PREFIX = ".staging-"
SCHEMA_VERSION = 1
PACKUMENT_ACCEPT = "application/vnd.npm.install-v1+json"
OBSERVED_VERSION = re.compile(r"^observed version = (\S+)", re.MULTILINE)
RELEASE_VERSION = re.compile(r"^\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?$")
NUMERIC_VERSION = re.compile(r"^(\d+)(?:\.(\d+))?(?:\.(\d+))?$")
COMPARATOR = re.compile(r"^(>=|<=|>|<|=|\^|~)?\s*(\S+)$")
INTEGRITY = re.compile(r"^(sha512|sha256|sha1)-([A-Za-z0-9+/=]+)$")
HASHERS = {"sha512": hashlib.sha512, "sha256": hashlib.sha256, "sha1": hashlib.sha1}
PLATFORM_KEYS = {
    ("linux", "x86_64"): "linux-x64",
    ("linux", "amd64"): "linux-x64",
    ("linux", "aarch64"): "linux-arm64",
    ("linux", "arm64"): "linux-arm64",
    ("darwin", "x86_64"): "darwin-x64",
    ("darwin", "arm64"): "darwin-arm64",
    ("win32", "amd64"): "win32-x64",
    ("win32", "x86_64"): "win32-x64",
    ("win32", "arm64"): "win32-arm64",
}
EXIT_OK = 0
EXIT_FAIL = 1
EXIT_USAGE = 2
EXIT_BLOCKED = 3


class ManifestError(ValueError):
    """The release manifest cannot be read or is internally inconsistent."""


class UsageError(ValueError):
    """The requested release, platform or candidate cannot be acted on."""


class Refused(RuntimeError):
    """The runtime was not published, or the published one does not match."""


class Blocked(RuntimeError):
    """A toolchain the command needs is missing on this machine."""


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


def _relative(value: str, context: str) -> str:
    candidate = Path(value)
    if candidate.is_absolute() or ".." in candidate.parts:
        raise ManifestError(f"{context}: {value!r} must be a repository-relative path")
    return candidate.as_posix()


def _http_url(value: str, context: str) -> str:
    parts = urllib.parse.urlsplit(value)
    if parts.scheme not in {"http", "https"} or not parts.netloc:
        raise ManifestError(f"{context}: {value!r} must be an http(s) URL")
    return value


def integrity_parts(integrity: str, context: str) -> tuple[str, bytes]:
    match = INTEGRITY.fullmatch(integrity.strip())
    if match is None:
        raise ManifestError(f"{context}: unsupported integrity {integrity!r}")
    algorithm, encoded = match.groups()
    try:
        return algorithm, base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError) as error:
        raise ManifestError(
            f"{context}: integrity {integrity!r} is not base64"
        ) from error


def parse_version(text: str, context: str = "version") -> tuple[int, int, int]:
    match = NUMERIC_VERSION.fullmatch(text.strip())
    if match is None:
        raise ManifestError(f"{context}: {text!r} is not a numeric version")
    major, minor, patch = (int(part) if part else 0 for part in match.groups())
    return major, minor, patch


def _range_bounds(
    operator: str, target: tuple[int, int, int]
) -> tuple[tuple[int, int, int], tuple[int, int, int]]:
    major, minor, patch = target
    if operator == "^":
        if major:
            return target, (major + 1, 0, 0)
        if minor:
            return target, (0, minor + 1, 0)
        return target, (0, 0, patch + 1)
    if operator == "~":
        return target, (major, minor + 1, 0)
    return target, target


def _comparator_holds(current: tuple[int, int, int], token: str) -> bool:
    match = COMPARATOR.fullmatch(token.strip())
    if match is None:
        raise ManifestError(f"engines: unsupported comparator {token!r}")
    operator, literal = match.group(1) or "=", match.group(2)
    if literal in {"*", "x", "X", "any"}:
        if operator in {"=", "^", "~"}:
            return True
        raise ManifestError(f"engines: unsupported wildcard comparator {token!r}")
    target = parse_version(literal, "engines")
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
    lower, upper = _range_bounds(operator, target)
    return lower <= current < upper


def satisfies(version: str, engines: str | None) -> bool:
    """Whether ``version`` satisfies an engines range such as ``^1.2.3 || >=2``."""
    if engines is None or not engines.strip():
        return True
    current = parse_version(version, "engines")
    for alternative in engines.split("||"):
        tokens = alternative.split()
        if tokens and all(_comparator_holds(current, token) for token in tokens):
            return True
    return False


def host_platform() -> str:
    machine = platform_module.machine().strip().lower()
    key = PLATFORM_KEYS.get((sys.platform, machine))
    if key is None:
        raise ManifestError(
            f"unsupported host platform {sys.platform}/{machine}; "
            f"the manifest declares {', '.join(sorted(PLATFORM_KEYS.values()))}"
        )
    return key


def _platform_os(platform: str) -> str:
    return platform.rsplit("-", 1)[0]


def _platform_cpu(platform: str) -> str:
    return platform.rsplit("-", 1)[1]


def launcher_name(platform: str) -> str:
    return LAUNCHER_WINDOWS if _platform_os(platform) == "win32" else LAUNCHER_POSIX


def load_manifest(path: Path = MANIFEST_PATH) -> dict[str, Any]:
    target = Path(path)
    try:
        document = json.loads(target.read_text(encoding="utf-8"))
    except OSError as error:
        raise ManifestError(
            f"cannot read the release manifest {target}: {error}"
        ) from error
    except json.JSONDecodeError as error:
        raise ManifestError(f"{target} is not valid JSON: {error}") from error
    if not isinstance(document, dict):
        raise ManifestError(f"{target}: the manifest root must be an object")
    if document.get("schemaVersion") != SCHEMA_VERSION:
        found = document.get("schemaVersion")
        raise ManifestError(
            f"{target}: schemaVersion {found!r} is not {SCHEMA_VERSION}"
        )
    _text(document, "package", "manifest")
    _text(document, "profile", "manifest")
    registry = _http_url(_text(document, "registry", "manifest"), "manifest.registry")
    registry_host = urllib.parse.urlsplit(registry).netloc
    _relative(_text(document, "entry", "manifest"), "manifest.entry")
    nodes = _mapping(document, "node", "manifest")
    for platform, node in nodes.items():
        context = f"manifest.node.{platform}"
        if not isinstance(node, dict):
            raise ManifestError(f"{context} must be an object")
        _text(node, "package", context)
        parse_version(_text(node, "version", context), f"{context}.version")
        tarball = _http_url(_text(node, "tarball", context), f"{context}.tarball")
        if urllib.parse.urlsplit(tarball).netloc != registry_host:
            raise ManifestError(f"{context}.tarball must come from {registry_host}")
        integrity_parts(_text(node, "integrity", context), f"{context}.integrity")
        _relative(_text(node, "binary", context), f"{context}.binary")
    releases = _mapping(document, "releases", "manifest")
    for version, release in releases.items():
        context = f"manifest.releases.{version}"
        if not isinstance(release, dict):
            raise ManifestError(f"{context} must be an object")
        if RELEASE_VERSION.fullmatch(version) is None:
            raise ManifestError(f"{context}: {version!r} is not a release version")
        engines = release.get("engines")
        if engines is not None:
            if not isinstance(engines, str) or not engines.strip():
                raise ManifestError(f"{context}.engines must be a range string or null")
            for alternative in engines.split("||"):
                for token in alternative.split():
                    _comparator_holds((0, 0, 0), token)
        tarball = _http_url(_text(release, "tarball", context), f"{context}.tarball")
        if urllib.parse.urlsplit(tarball).netloc != registry_host:
            raise ManifestError(f"{context}.tarball must come from {registry_host}")
        leaf = document["package"].rsplit("/", 1)[-1]
        if not tarball.endswith(f"/{leaf}-{version}.tgz"):
            raise ManifestError(f"{context}.tarball does not address {leaf}-{version}.tgz")
        integrity_parts(_text(release, "integrity", context), f"{context}.integrity")
        _relative(_text(release, "lock", context), f"{context}.lock")
    return document


def release_for(manifest: Mapping[str, Any], version: str) -> Mapping[str, Any]:
    releases = manifest["releases"]
    if version not in releases:
        raise UsageError(
            f"{version} is not a release in the manifest; it declares {', '.join(sorted(releases))}"
        )
    return releases[version]


def node_for(manifest: Mapping[str, Any], platform: str) -> Mapping[str, Any]:
    nodes = manifest["node"]
    if platform not in nodes:
        raise UsageError(
            f"the manifest declares no Node runtime for {platform}; "
            f"it declares {', '.join(sorted(nodes))}"
        )
    return nodes[platform]


def file_integrity(path: Path, algorithm: str) -> str:
    hasher = HASHERS[algorithm]()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            hasher.update(block)
    return f"{algorithm}-{base64.b64encode(hasher.digest()).decode()}"


def verify_integrity(path: Path, integrity: str, context: str) -> None:
    algorithm, _ = integrity_parts(integrity, context)
    actual = file_integrity(path, algorithm)
    if actual != integrity:
        raise Refused(
            f"{context}: {path} does not match the manifest integrity {integrity}"
        )


def load_lock(
    lock_dir: Path, manifest: Mapping[str, Any], version: str
) -> tuple[Path, Path]:
    package_path = lock_dir / "package.json"
    lock_path = lock_dir / "package-lock.json"
    for path in (package_path, lock_path):
        if not path.is_file():
            raise ManifestError(f"the locked dependency description is missing: {path}")
    try:
        package_json = json.loads(package_path.read_text(encoding="utf-8"))
        lock = json.loads(lock_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as error:
        raise ManifestError(f"{lock_dir} is not valid JSON: {error}") from error
    package = manifest["package"]
    release = release_for(manifest, version)
    expected = {package: version}
    root = (lock.get("packages") or {}).get("") or {}
    if dict(root.get("dependencies") or {}) != expected:
        raise ManifestError(
            f"{lock_path} does not pin {package} to exactly {version}"
        )
    if dict(package_json.get("dependencies") or {}) != expected:
        raise ManifestError(f"{package_path} does not pin {package} to exactly {version}")
    installed = (lock.get("packages") or {}).get(f"node_modules/{package}")
    if not isinstance(installed, dict):
        raise ManifestError(f"{lock_path} does not describe node_modules/{package}")
    if installed.get("version") != version:
        raise ManifestError(
            f"{lock_path} resolves {package} to {installed.get('version')!r}, not {version!r}"
        )
    if installed.get("integrity") != release["integrity"]:
        raise ManifestError(
            f"{lock_path} records an integrity for {package} that the manifest does not pin"
        )
    registry_host = urllib.parse.urlsplit(manifest["registry"]).netloc
    for name, record in sorted((lock.get("packages") or {}).items()):
        if not isinstance(record, dict):
            continue
        resolved = record.get("resolved")
        if not resolved:
            continue
        host = urllib.parse.urlsplit(resolved).netloc
        if host != registry_host:
            raise ManifestError(
                f"{lock_path} resolves {name or '<root>'} from {host}, not {registry_host}"
            )
    return package_path, lock_path


def expected_receipt(
    manifest: Mapping[str, Any], version: str, platform: str
) -> dict[str, Any]:
    release = release_for(manifest, version)
    node = node_for(manifest, platform)
    return {
        "schemaVersion": SCHEMA_VERSION,
        "package": manifest["package"],
        "version": version,
        "profile": manifest["profile"],
        "platform": platform,
        "entry": manifest["entry"],
        "launcher": launcher_name(platform),
        "integrity": release["integrity"],
        "tarball": release["tarball"],
        "lock": release["lock"],
        "node": {
            "package": node["package"],
            "version": node["version"],
            "integrity": node["integrity"],
            "binary": node["binary"],
        },
    }


def launcher_text(manifest: Mapping[str, Any], platform: str) -> str:
    node = node_for(manifest, platform)
    entry = manifest["entry"]
    if _platform_os(platform) == "win32":
        return (
            "@echo off\r\n"
            f'"%~dp0node\\{node["binary"].replace("/", "\\")}" '
            f'"%~dp0{entry.replace("/", "\\")}" %*\r\n'
        )
    return (
        "#!/bin/sh\n"
        "set -eu\n"
        "case $0 in\n"
        "  */*) here=${0%/*} ;;\n"
        "  *) here=. ;;\n"
        "esac\n"
        'here=$(cd "$here" && pwd -P)\n'
        f'exec "$here/node/{node["binary"]}" "$here/{entry}" "$@"\n'
    )


def _require_npm() -> str:
    npm = shutil.which("npm")
    if npm is None:
        raise Blocked(
            "npm is not on PATH; a candidate is downloaded with npm. "
            "Install Node, or prepare on a machine that has it"
        )
    return npm


def _tail(text: str, limit: int = 400) -> str:
    flat = " ".join(text.split())
    return flat if len(flat) <= limit else f"...{flat[-limit:]}"


def install_closure(staging: Path, registry: str) -> None:
    """Materialise the locked DSH dependency closure into ``staging``."""
    npm = _require_npm()
    command = [
        npm,
        "ci",
        "--no-audit",
        "--no-fund",
        "--loglevel",
        "error",
        "--registry",
        registry,
    ]
    completed = subprocess.run(
        command, cwd=str(staging), capture_output=True, text=True, check=False
    )
    if completed.returncode != 0:
        raise Refused(
            f"npm ci failed with exit {completed.returncode} in {staging}: "
            f"{_tail(completed.stderr) or _tail(completed.stdout)}"
        )


def _extract_member(archive: tarfile.TarFile, name: str, destination: Path) -> None:
    try:
        member = archive.getmember(f"package/{name}")
    except KeyError as error:
        raise Refused(f"the tarball carries no package/{name}") from error
    if not member.isfile():
        raise Refused(f"package/{name} in the tarball is not a regular file")
    target = destination / name
    target.parent.mkdir(parents=True, exist_ok=True)
    handle = archive.extractfile(member)
    if handle is None:
        raise Refused(f"package/{name} in the tarball cannot be read")
    with handle, target.open("wb") as sink:
        shutil.copyfileobj(handle, sink, 1 << 20)
    target.chmod(target.stat().st_mode | 0o755)


def install_node(
    staging: Path, node: Mapping[str, Any], platform: str, registry: str
) -> Path:
    """Fetch the pinned Node tarball, verify it and stage its binary."""
    npm = _require_npm()
    destination = staging / "node"
    destination.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="dsh-node-") as temporary:
        packed = subprocess.run(
            [
                npm,
                "pack",
                f"{node['package']}@{node['version']}",
                "--silent",
                "--registry",
                registry,
                "--pack-destination",
                temporary,
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        if packed.returncode != 0:
            raise Refused(
                f"npm pack {node['package']}@{node['version']} failed with exit "
                f"{packed.returncode}: {_tail(packed.stderr)}"
            )
        tarball = Path(temporary) / packed.stdout.strip().splitlines()[-1].strip()
        if not tarball.is_file():
            raise Refused(f"npm pack produced no tarball for {node['package']}")
        verify_integrity(tarball, node["integrity"], f"node {node['package']}")
        with tarfile.open(tarball, "r:*") as archive:
            for name in ("package.json", node["binary"]):
                _extract_member(archive, name, destination)
        staged = destination / "package.json"
        metadata = json.loads(staged.read_text(encoding="utf-8"))
    if metadata.get("version") != node["version"]:
        raise Refused(
            f"the {node['package']} tarball carries version {metadata.get('version')!r}, "
            f"not {node['version']!r}"
        )
    targets = (("os", _platform_os(platform)), ("cpu", _platform_cpu(platform)))
    for field, expected in targets:
        declared = metadata.get(field)
        values = declared if isinstance(declared, list) else [declared]
        if declared is not None and expected not in values:
            raise Refused(
                f"{node['package']} targets {field} {declared!r}, not {expected!r}"
            )
    return destination / node["binary"]


def validate_install(
    directory: Path, manifest: Mapping[str, Any], version: str
) -> dict[str, Any]:
    """Check an installed tree against the manifest and return its package.json."""
    package = manifest["package"]
    metadata_path = directory / "node_modules" / package / "package.json"
    if not metadata_path.is_file():
        raise Refused(f"{metadata_path} is missing; the DSH closure was not installed")
    metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    if metadata.get("version") != version:
        raise Refused(
            f"{metadata_path} reports version {metadata.get('version')!r}, not {version!r}"
        )
    entry = directory / manifest["entry"]
    if not entry.is_file():
        raise Refused(f"{entry} is missing; the manifest entry does not resolve")
    declared = (metadata.get("engines") or {}).get("node")
    pinned = release_for(manifest, version).get("engines")
    if (declared or None) != (pinned or None):
        raise Refused(
            f"{package}@{version} declares engines.node {declared!r}; "
            f"the manifest records {pinned!r}. Update the manifest"
        )
    return metadata


def candidate_problems(
    candidate: Path, manifest: Mapping[str, Any], version: str, platform: str
) -> list[str]:
    problems: list[str] = []
    receipt_path = candidate / RECEIPT_NAME
    if not receipt_path.is_file():
        return [f"{candidate} has no {RECEIPT_NAME}"]
    try:
        receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as error:
        return [f"{receipt_path} is not valid JSON: {error}"]
    if receipt != expected_receipt(manifest, version, platform):
        problems.append(f"{receipt_path} does not match the release manifest")
    if not (candidate / manifest["entry"]).is_file():
        problems.append(f"{candidate / manifest['entry']} is missing")
    node = node_for(manifest, platform)
    binary = candidate / "node" / node["binary"]
    if not binary.is_file():
        problems.append(f"{binary} is missing")
    elif not os.access(binary, os.X_OK):
        problems.append(f"{binary} is not executable")
    launcher = candidate / launcher_name(platform)
    if not launcher.is_file():
        problems.append(f"{launcher} is missing")
    return problems


def _fresh_directory(path: Path) -> None:
    if path.exists():
        shutil.rmtree(path)
    path.mkdir(parents=True)


def _prune_stale_staging(candidate: Path) -> list[Path]:
    """Remove staging directories an interrupted run left beside ``candidate``."""
    if not candidate.parent.is_dir():
        return []
    stale = sorted(candidate.parent.glob(f"{STAGING_PREFIX}{candidate.name}-*"))
    for path in stale:
        shutil.rmtree(path, ignore_errors=True)
    return stale


def _node_version(binary: Path) -> str:
    completed = subprocess.run(
        [str(binary), "--version"], capture_output=True, text=True, check=False
    )
    if completed.returncode != 0:
        raise Refused(
            f"{binary} did not report a version: {_tail(completed.stderr or completed.stdout)}"
        )
    return completed.stdout.strip().lstrip("v")


def prepare(
    manifest: Mapping[str, Any],
    *,
    version: str,
    platform: str | None = None,
    root: Path = CANDIDATE_ROOT,
    manifest_path: Path = MANIFEST_PATH,
) -> tuple[Path, bool]:
    """Publish ``<root>/<platform>/<version>``; return the path and the reuse flag."""
    release = release_for(manifest, version)
    host = host_platform()
    platform = platform or host
    if platform != host:
        raise UsageError(
            f"candidate preparation is limited to the host platform {host}; "
            f"{platform} needs a {platform} machine and is #1274's packaging lane"
        )
    node = node_for(manifest, platform)
    if not satisfies(node["version"], release.get("engines")):
        raise Refused(
            f"{manifest['package']}@{version} requires Node {release['engines']}; "
            f"the manifest pins {node['package']}@{node['version']}"
        )
    package_path, lock_path = load_lock(
        Path(manifest_path).resolve().parent / release["lock"], manifest, version
    )
    candidate = Path(root) / platform / version
    if candidate.exists():
        problems = candidate_problems(candidate, manifest, version, platform)
        if problems:
            raise Refused(
                f"the published candidate {candidate} does not match the manifest: "
                f"{'; '.join(problems)}"
            )
        return candidate, True
    _prune_stale_staging(candidate)
    staging = candidate.parent / f"{STAGING_PREFIX}{version}-{os.getpid()}"
    _fresh_directory(staging)
    try:
        shutil.copy2(package_path, staging / "package.json")
        shutil.copy2(lock_path, staging / "package-lock.json")
        install_closure(staging, manifest["registry"])
        validate_install(staging, manifest, version)
        binary = install_node(staging, node, platform, manifest["registry"])
        observed = _node_version(binary)
        if observed != node["version"]:
            raise Refused(
                f"the pinned Node runtime reports {observed}, not {node['version']}"
            )
        (staging / RECEIPT_NAME).write_text(
            json.dumps(expected_receipt(manifest, version, platform), indent=2, sort_keys=True)
            + "\n",
            encoding="utf-8",
        )
        launcher = staging / launcher_name(platform)
        launcher.write_text(launcher_text(manifest, platform), encoding="utf-8", newline="")
        if _platform_os(platform) != "win32":
            launcher.chmod(0o755)
        problems = candidate_problems(staging, manifest, version, platform)
        if problems:
            raise Refused(f"the staged tree is incomplete: {'; '.join(problems)}")
        candidate.parent.mkdir(parents=True, exist_ok=True)
        os.rename(staging, candidate)
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    return candidate, False


def default_probe_python() -> Path:
    return BACKEND_PYTHON


def verify(
    manifest: Mapping[str, Any],
    *,
    versions: Iterable[str] | None = None,
    platform: str | None = None,
    root: Path = CANDIDATE_ROOT,
    python: Path | None = None,
) -> int:
    """Run the version and configuration probes for prepared candidates."""
    platform = platform or host_platform()
    targets = list(versions or sorted(manifest["releases"]))
    interpreter = Path(python) if python else default_probe_python()
    if not interpreter.is_file():
        raise Blocked(
            f"{interpreter} is missing; the probes run under backend/.venv "
            "(see backend/README.md) or pass --python"
        )
    if not PROBE_SCRIPT.is_file():
        raise Blocked(f"{PROBE_SCRIPT} is missing; it owns the probe replay")
    failures: list[str] = []
    for version in targets:
        release_for(manifest, version)
        candidate = Path(root) / platform / version
        if not candidate.is_dir():
            raise UsageError(
                f"no prepared candidate at {candidate}; run prepare --version {version}"
            )
        problems = candidate_problems(candidate, manifest, version, platform)
        if problems:
            raise Refused(f"{candidate} does not match the manifest: {'; '.join(problems)}")
        launcher = candidate / launcher_name(platform)
        completed = subprocess.run(
            [
                str(interpreter),
                str(PROBE_SCRIPT),
                "--dsh-bin",
                str(launcher),
                "--profile",
                manifest["profile"],
            ],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            check=False,
        )
        print(completed.stdout.rstrip())
        if completed.stderr.strip():
            print(completed.stderr.rstrip(), file=sys.stderr)
        observed = OBSERVED_VERSION.search(completed.stdout)
        if completed.returncode != 0:
            failures.append(f"{version}: the probes exited {completed.returncode}")
        elif observed is None:
            failures.append(f"{version}: the probes reported no observed version")
        elif observed.group(1) != version:
            failures.append(
                f"{version}: the probes reported {observed.group(1)}, not the manifest version"
            )
        else:
            node = node_for(manifest, platform)
            print(
                f"verified {manifest['package']}@{version} on {platform} "
                f"with {node['package']}@{node['version']}: version and config probes passed"
            )
    for failure in failures:
        print(f"failed: {failure}", file=sys.stderr)
    return EXIT_FAIL if failures else EXIT_OK


def resolve_latest_version(
    manifest: Mapping[str, Any],
    *,
    registry: str | None = None,
    fetch: Callable[[str, str], Mapping[str, Any]] | None = None,
) -> str:
    target = registry or manifest["registry"]
    loader = fetch or fetch_packument
    try:
        document = loader(target, manifest["package"])
    except (urllib.error.URLError, OSError, json.JSONDecodeError) as error:
        raise Blocked(
            f"cannot read the registry metadata for {manifest['package']} at {target}: {error}"
        ) from error
    if not isinstance(document, Mapping):
        raise Blocked(f"the registry metadata for {manifest['package']} is not an object")
    tags = document.get("dist-tags") or {}
    latest = tags.get("latest")
    if not isinstance(latest, str) or not latest.strip():
        raise Refused("the registry metadata has no latest dist-tag")
    version = latest.strip()
    if version not in manifest["releases"]:
        raise Refused(
            f"upstream latest {version} is not a release in the manifest; "
            "declare it before upgrading"
        )
    return version


def run_contract_matrix(
    manifest: Mapping[str, Any],
    *,
    version: str,
    candidate: Path,
    platform: str,
    timeout: float = MATRIX_TIMEOUT_SECONDS,
) -> None:
    bwrap = shutil.which("bwrap")
    if bwrap is None:
        raise Blocked(
            "bwrap is not on PATH; the contract matrix requires a loopback-only "
            "network namespace and will not run outside one"
        )
    logs = ROOT / ".logs"
    logs.mkdir(parents=True, exist_ok=True)
    raw_output = Path(tempfile.mkdtemp(prefix="dsh-upgrade-matrix-", dir=logs))
    results_path = raw_output / "results.json"
    try:
        tmp_dir = raw_output / "tmp"
        tmp_dir.mkdir(parents=True, exist_ok=True)
        node = node_for(manifest, platform)
        entry = {
            "label": version,
            "launch": [str(Path(candidate) / launcher_name(platform))],
            "node": str(Path(candidate) / "node" / node["binary"]),
            "expectedVersion": version,
        }
        environment = {
            "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
            "HOME": str(raw_output),
            "TMPDIR": str(tmp_dir),
            "LANG": os.environ.get("LANG", "C.UTF-8"),
            "LC_ALL": "C.UTF-8",
            "PYTHONDONTWRITEBYTECODE": "1",
            "ZHIFAN_CONTRACT_RUNTIMES": json.dumps([entry]),
            "ZHIFAN_CONTRACT_VERSION": version,
            "ZHIFAN_CONTRACT_OUTPUT": str(raw_output),
        }
        command = [
            bwrap,
            "--unshare-net",
            "--ro-bind",
            "/",
            "/",
            "--bind",
            str(logs),
            str(logs),
            "--dev",
            "/dev",
            "--proc",
            "/proc",
            "--chdir",
            str(ROOT),
            "bash",
            "scripts/backend-python.sh",
            "-m",
            "pytest",
            "-q",
            "-p",
            "no:cacheprovider",
            MATRIX_TEST,
        ]
        try:
            completed = subprocess.run(
                command,
                cwd=str(ROOT),
                env=environment,
                capture_output=True,
                text=True,
                timeout=timeout,
                check=False,
            )
        except subprocess.TimeoutExpired as error:
            raise Refused(
                f"the DSH contract matrix timed out after {timeout:.0f}s"
            ) from error
        if completed.stdout.strip():
            print(completed.stdout.rstrip())
        if completed.stderr.strip():
            print(completed.stderr.rstrip(), file=sys.stderr)
        if completed.returncode != 0:
            raise Refused(
                f"the DSH contract matrix exited {completed.returncode}: "
                f"{_tail(completed.stderr or completed.stdout)}"
            )
        if not results_path.is_file():
            raise Refused("the DSH contract matrix exited 0 without results.json")
        try:
            payload = json.loads(results_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as error:
            raise Refused(f"cannot read the contract matrix results: {error}") from error
        results = {
            item.get("label"): item
            for item in payload.get("runtimes") or []
            if isinstance(item, Mapping)
        }
        result = results.get(version)
        if not isinstance(result, Mapping) or result.get("status") != "passed":
            raise Refused(
                f"the DSH contract matrix reported no passed result for {version}"
            )
    finally:
        shutil.rmtree(raw_output, ignore_errors=True)


def fetch_packument(
    registry: str, package: str, timeout: float = 30.0
) -> dict[str, Any]:
    url = f"{registry.rstrip('/')}/{package.replace('/', '%2F')}"
    request = urllib.request.Request(url, headers={"Accept": PACKUMENT_ACCEPT})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def check(
    manifest: Mapping[str, Any],
    *,
    registry: str | None = None,
    fetch: Callable[[str, str], Mapping[str, Any]] | None = None,
) -> int:
    """Report upstream dist-tags, engines and manifest drift; writes nothing."""
    target = registry or manifest["registry"]
    loader = fetch or fetch_packument
    package = manifest["package"]
    try:
        document = loader(target, package)
    except (urllib.error.URLError, OSError, json.JSONDecodeError) as error:
        raise Blocked(
            f"cannot read the registry metadata for {package} at {target}: {error}"
        ) from error
    if not isinstance(document, Mapping):
        raise Blocked(f"the registry metadata for {package} is not an object")
    tags = document.get("dist-tags") or {}
    versions = document.get("versions") or {}
    print(f"registry = {target}")
    print(f"package  = {package}")
    for tag in sorted(tags):
        record = versions.get(tags[tag]) or {}
        engines = (record.get("engines") or {}).get("node") or "none"
        print(f"dist-tag {tag:<8} = {tags[tag]:<14} engines.node {engines}")
    drift = 0
    for version in sorted(manifest["releases"]):
        release = manifest["releases"][version]
        upstream = versions.get(version)
        if not isinstance(upstream, Mapping):
            drift += 1
            print(f"release {version}: absent from the registry")
            continue
        findings: list[str] = []
        integrity = (upstream.get("dist") or {}).get("integrity")
        if integrity != release["integrity"]:
            findings.append(f"integrity drift, registry has {integrity}")
        engines = (upstream.get("engines") or {}).get("node")
        if (engines or None) != (release.get("engines") or None):
            findings.append(f"engines drift, registry has {engines!r}")
        for platform, node in sorted(manifest["node"].items()):
            if not satisfies(node["version"], engines):
                findings.append(
                    f"{platform}: node {node['version']} does not satisfy {engines}"
                )
        tag = next((name for name, value in tags.items() if value == version), "")
        suffix = f" (dist-tag {tag})" if tag else ""
        if findings:
            drift += len(findings)
            print(f"release {version}: {'; '.join(findings)}")
            continue
        print(f"release {version}: manifest matches the registry{suffix}")
    print(f"manifest drift = {drift}")
    return EXIT_FAIL if drift else EXIT_OK


def _selection_command(
    parts: list[str], *, capture: bool
) -> subprocess.CompletedProcess[str]:
    interpreter = default_probe_python()
    if not interpreter.is_file():
        raise Blocked(
            f"{interpreter} is missing; the selection commands run under "
            "backend/.venv (see backend/README.md)"
        )
    if not SELECT_SCRIPT.is_file():
        raise Blocked(f"{SELECT_SCRIPT} is missing")
    command = [str(interpreter), str(SELECT_SCRIPT), *parts]
    return subprocess.run(
        command, cwd=str(ROOT), capture_output=capture, text=True, check=False
    )


def _delegate_selection(args: argparse.Namespace) -> int:
    parts = [args.command]
    if args.command == "activate":
        version = args.version or args.version_option
        if not version:
            raise UsageError("activate requires a version")
        parts.append(version)
    if getattr(args, "root", None) is not None:
        parts.extend(["--root", args.root])
    return _selection_command(parts, capture=False).returncode


def _parse_status_lines(text: str | None) -> dict[str, str]:
    values: dict[str, str] = {}
    for line in (text or "").splitlines():
        if " = " in line:
            key, value = line.split(" = ", 1)
            values[key.strip()] = value.strip()
    return values


def upgrade(
    manifest: Mapping[str, Any],
    *,
    version: str | None = None,
    platform: str | None = None,
    root: Path | None = None,
    manifest_path: Path = MANIFEST_PATH,
    registry: str | None = None,
    fetch: Callable[[str, str], Mapping[str, Any]] | None = None,
    python: Path | None = None,
) -> int:
    candidate_root = Path(root) if root is not None else CANDIDATE_ROOT
    host = host_platform()
    target_platform = platform or host
    requested = (version or "latest").strip() or "latest"
    cache: dict[tuple[str, str], Mapping[str, Any]] = {}
    loader = fetch or fetch_packument

    def load(registry_name: str, package: str) -> Mapping[str, Any]:
        key = (registry_name, package)
        if key not in cache:
            cache[key] = loader(registry_name, package)
        return cache[key]

    if check(manifest, registry=registry, fetch=load) != EXIT_OK:
        raise Refused(
            "the upstream check reported drift; the active runtime is unchanged"
        )
    if requested == "latest":
        target = resolve_latest_version(manifest, registry=registry, fetch=load)
        origin = "latest"
    else:
        release_for(manifest, requested)
        target = requested
        origin = "requested"
    candidate, reused = prepare(
        manifest,
        version=target,
        platform=target_platform,
        root=candidate_root,
        manifest_path=manifest_path,
    )
    print(f"{'reused' if reused else 'prepared'} {candidate}")
    if (
        verify(
            manifest,
            versions=[target],
            platform=target_platform,
            root=candidate_root,
            python=python,
        )
        != EXIT_OK
    ):
        raise Refused(
            f"the probes failed for {manifest['package']}@{target}; "
            "the active runtime is unchanged"
        )
    run_contract_matrix(
        manifest, version=target, candidate=candidate, platform=target_platform
    )
    print(f"contract matrix passed for {manifest['package']}@{target}")
    selection_root = ["--root", str(candidate_root)]
    before = _selection_command(["status", *selection_root], capture=True)
    if before.returncode != 0:
        raise Refused(
            "cannot read the runtime selection before activation: "
            f"{_tail(before.stderr or before.stdout)}"
        )
    activated = _selection_command(
        ["activate", target, *selection_root], capture=True
    )
    if activated.returncode != 0:
        raise Refused(
            f"activation of {target} was refused: "
            f"{_tail(activated.stderr or activated.stdout)}"
        )
    after = _selection_command(["status", *selection_root], capture=True)
    if after.returncode != 0:
        raise Refused(
            "cannot read the runtime selection after activation: "
            f"{_tail(after.stderr or after.stdout)}"
        )
    before_values = _parse_status_lines(before.stdout)
    after_values = _parse_status_lines(after.stdout)
    if activated.stdout.strip():
        print(activated.stdout.rstrip())
    if after.stdout.strip():
        print(after.stdout.rstrip())
    previous_version = before_values.get("active", "builtin")
    active_version = after_values.get("active", target)
    source = after_values.get("source", "activated")
    rollback = after_values.get("rollback", "builtin")
    print(
        f"upgraded {manifest['package']}: {previous_version} -> {active_version} "
        f"(origin {origin}, source {source}, rollback {rollback})"
    )
    return EXIT_OK


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--manifest", default=str(MANIFEST_PATH), help="release manifest to read")
    commands = parser.add_subparsers(dest="command", required=True)
    check_parser = commands.add_parser("check", help="read upstream dist-tags and engines")
    check_parser.add_argument("--registry", help="registry to query instead of the manifest one")
    prepare_parser = commands.add_parser("prepare", help="prepare a candidate runtime")
    prepare_parser.add_argument("--version", required=True, help="release version to prepare")
    prepare_parser.add_argument("--platform", help="platform key, default the host platform")
    prepare_parser.add_argument("--root", default=str(CANDIDATE_ROOT), help="candidate root")
    verify_parser = commands.add_parser("verify", help="run the version and config probes")
    verify_parser.add_argument(
        "--version",
        action="append",
        dest="versions",
        help="release to verify; repeats, defaults to every manifest release",
    )
    verify_parser.add_argument("--platform", help="platform key, default the host platform")
    verify_parser.add_argument("--root", default=str(CANDIDATE_ROOT), help="candidate root")
    verify_parser.add_argument("--python", help="interpreter that runs the probe replay")
    list_parser = commands.add_parser("list", help="show prepared candidates and selection")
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
    upgrade_parser = commands.add_parser(
        "upgrade", help="check, prepare, verify and activate a release"
    )
    upgrade_parser.add_argument("version", nargs="?")
    upgrade_parser.add_argument("--version", dest="version_option", default=None)
    upgrade_parser.add_argument("--platform", help="platform key, default the host platform")
    upgrade_parser.add_argument("--root", default=None, help="runtime candidate root")
    upgrade_parser.add_argument("--registry", help="registry to query instead of the manifest one")
    upgrade_parser.add_argument("--python", help="interpreter that runs the probe replay")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.command in {"list", "activate", "rollback", "status"}:
            return _delegate_selection(args)
        manifest = load_manifest(Path(args.manifest))
        if args.command == "check":
            return check(manifest, registry=args.registry)
        if args.command == "prepare":
            candidate, reused = prepare(
                manifest,
                version=args.version,
                platform=args.platform,
                root=Path(args.root),
                manifest_path=Path(args.manifest),
            )
            print(f"{'reused' if reused else 'prepared'} {candidate}")
            return EXIT_OK
        if args.command == "upgrade":
            return upgrade(
                manifest,
                version=args.version_option or args.version or "latest",
                platform=args.platform,
                root=Path(args.root) if args.root else None,
                manifest_path=Path(args.manifest),
                registry=args.registry,
                python=Path(args.python) if args.python else None,
            )
        return verify(
            manifest,
            versions=args.versions,
            platform=args.platform,
            root=Path(args.root),
            python=Path(args.python) if args.python else None,
        )
    except (ManifestError, UsageError) as error:
        print(f"error: {error}", file=sys.stderr)
        return EXIT_USAGE
    except Blocked as error:
        print(f"BLOCKED: {error}", file=sys.stderr)
        return EXIT_BLOCKED
    except Refused as error:
        print(f"refused: {error}", file=sys.stderr)
        return EXIT_FAIL


if __name__ == "__main__":
    raise SystemExit(main())
