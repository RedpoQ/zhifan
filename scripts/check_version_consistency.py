from __future__ import annotations

import json
import re
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
VERSION_FILE = ROOT / "VERSION.json"
REQUIRED_FIELDS = ("schemaVersion", "version", "channel", "displayVersion")
SEMVER_PATTERN = re.compile(
    r"^(0|[1-9]\d*)\."
    r"(0|[1-9]\d*)\."
    r"(0|[1-9]\d*)"
    r"(?:-[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?"
    r"(?:\+[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?$"
)
PACKAGE_JSON = ROOT / "frontend" / "package.json"
PACKAGE_LOCK = ROOT / "frontend" / "package-lock.json"
CARGO_TOML = ROOT / "frontend" / "src-tauri" / "Cargo.toml"
CARGO_LOCK = ROOT / "frontend" / "src-tauri" / "Cargo.lock"
TAURI_CONFIG = ROOT / "frontend" / "src-tauri" / "tauri.conf.json"
BACKEND_PYPROJECT = ROOT / "backend" / "pyproject.toml"
VITE_CONFIG = ROOT / "frontend" / "vite.config.ts"
FRONTEND_VERSION_MODULE = ROOT / "frontend" / "src" / "lib" / "version.ts"
SIDEBAR = ROOT / "frontend" / "src" / "components" / "layout" / "Sidebar.tsx"
SETTINGS_PAGE = ROOT / "frontend" / "src" / "pages" / "SettingsPage.tsx"
PORTABLE_PACKAGE_SCRIPT = ROOT / "scripts" / "package_windows_portable.ps1"


def load_manifest(path: Path = VERSION_FILE) -> dict[str, object]:
    if not path.is_file():
        raise ValueError(f"VERSION.json not found: {path}")

    try:
        manifest = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"VERSION.json is not valid JSON: {exc.msg}") from exc

    if not isinstance(manifest, dict):
        raise ValueError("VERSION.json root must be an object")

    for field in REQUIRED_FIELDS:
        if field not in manifest:
            raise ValueError(f"VERSION.json missing field: {field}")

    version = manifest["version"]
    if not isinstance(version, str) or SEMVER_PATTERN.fullmatch(version) is None:
        raise ValueError(f"VERSION.json version is not valid SemVer: {version}")

    return manifest


def load_json_object(path: Path) -> dict[str, object]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ValueError(f"{path.relative_to(ROOT)} not found") from exc
    except json.JSONDecodeError as exc:
        raise ValueError(
            f"{path.relative_to(ROOT)} is not valid JSON: {exc.msg}"
        ) from exc
    if not isinstance(value, dict):
        raise ValueError(f"{path.relative_to(ROOT)} root must be an object")
    return value


def read_source(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except FileNotFoundError as exc:
        raise ValueError(f"{path.relative_to(ROOT)} not found") from exc


def cargo_manifest_version(path: Path) -> str | None:
    source = read_source(path)
    package_match = re.search(
        r'^\[package\]\s*$([\s\S]*?)(?=^\[|\Z)', source, re.MULTILINE
    )
    if package_match is None:
        return None
    version_match = re.search(
        r'^version\s*=\s*"([^"]+)"\s*$', package_match.group(1), re.MULTILINE
    )
    return version_match.group(1) if version_match else None


def project_manifest_version(path: Path) -> str | None:
    source = read_source(path)
    project_match = re.search(
        r'^\[project\]\s*$([\s\S]*?)(?=^\[|\Z)', source, re.MULTILINE
    )
    if project_match is None:
        return None
    version_match = re.search(
        r'^version\s*=\s*"([^"]+)"\s*$', project_match.group(1), re.MULTILINE
    )
    return version_match.group(1) if version_match else None


def cargo_lock_package_versions(path: Path, package_name: str) -> list[str | None]:
    source = read_source(path)
    versions: list[str | None] = []
    for block in re.split(r'^\[\[package\]\]\s*$', source, flags=re.MULTILINE)[1:]:
        name_match = re.search(r'^name\s*=\s*"([^"]+)"\s*$', block, re.MULTILINE)
        if name_match is None or name_match.group(1) != package_name:
            continue
        version_match = re.search(
            r'^version\s*=\s*"([^"]+)"\s*$', block, re.MULTILINE
        )
        versions.append(version_match.group(1) if version_match else None)
    return versions


def require_version(source: str, expected: object, actual: object) -> None:
    if actual != expected:
        raise ValueError(f"{source}: expected {expected}, found {actual}")


def require_source_tokens(path: Path, tokens: tuple[str, ...]) -> None:
    source = read_source(path)
    for token in tokens:
        if token not in source:
            raise ValueError(
                f"{path.relative_to(ROOT)}: expected source token {token!r}, found missing"
            )


def check_version_mirrors(manifest: dict[str, object]) -> None:
    expected = manifest["version"]

    package = load_json_object(PACKAGE_JSON)
    require_version("frontend/package.json version", expected, package.get("version"))

    package_lock = load_json_object(PACKAGE_LOCK)
    require_version(
        "frontend/package-lock.json top-level version",
        expected,
        package_lock.get("version"),
    )
    packages = package_lock.get("packages")
    root_package = packages.get("") if isinstance(packages, dict) else None
    root_version = root_package.get("version") if isinstance(root_package, dict) else None
    require_version(
        "frontend/package-lock.json root package version", expected, root_version
    )

    cargo_version = cargo_manifest_version(CARGO_TOML)
    require_version(
        "frontend/src-tauri/Cargo.toml package version", expected, cargo_version
    )

    desktop_versions = cargo_lock_package_versions(CARGO_LOCK, "zhifan-desktop")
    if len(desktop_versions) != 1:
        raise ValueError(
            "frontend/src-tauri/Cargo.lock zhifan-desktop entry: "
            f"expected exactly 1, found {len(desktop_versions)}"
        )
    require_version(
        "frontend/src-tauri/Cargo.lock zhifan-desktop version",
        expected,
        desktop_versions[0],
    )

    tauri_config = load_json_object(TAURI_CONFIG)
    require_version(
        "frontend/src-tauri/tauri.conf.json version",
        expected,
        tauri_config.get("version"),
    )

    require_version(
        "backend/pyproject.toml project version",
        expected,
        project_manifest_version(BACKEND_PYPROJECT),
    )

    require_source_tokens(
        VITE_CONFIG,
        (
            "../VERSION.json",
            "__ZHIFAN_VERSION__",
            "__ZHIFAN_CHANNEL__",
            "__ZHIFAN_DISPLAY_VERSION__",
        ),
    )
    require_source_tokens(
        FRONTEND_VERSION_MODULE,
        (
            "APP_VERSION = __ZHIFAN_VERSION__",
            "APP_CHANNEL = __ZHIFAN_CHANNEL__",
            "APP_DISPLAY_VERSION = __ZHIFAN_DISPLAY_VERSION__",
        ),
    )

    for path, old_label in (
        (SIDEBAR, "v0.1-alpha 本地版"),
        (SETTINGS_PAGE, "v0.1-alpha 桌面版"),
    ):
        source = read_source(path)
        if old_label in source:
            raise ValueError(
                f"{path.relative_to(ROOT)}: expected old version label removed, "
                f"found {old_label}"
            )


def check_portable_packaging() -> None:
    source = read_source(PORTABLE_PACKAGE_SCRIPT)

    capabilities = (
        (
            r"Get-Content\s+\$versionManifestPath\s+-Raw\s*\|\s*ConvertFrom-Json",
            "root VERSION.json loading",
        ),
        (r"\$displayVersion\s*=.*displayVersion", "displayVersion consumption"),
        (r"\[switch\]\s*\$Release\b", "release mode switch"),
        (r"Get-GitOutput.*\"tag\".*\"--points-at\"", "exact HEAD tag gate"),
        (
            r"Copy-Item.*\$versionManifestPath.*VERSION\.json",
            "portable VERSION.json copy",
        ),
        (r"candidate-\$shortCommit", "candidate commit identifier"),
        (r"\$artifactName\s*=\s*\"zhifan-\$displayVersion-windows", "release-only artifact name"),
        (r"Build mode:\s*\$buildMode", "build mode log"),
        (r"This artifact is not a public release", "candidate warning"),
        (r"check_version_consistency\.py", "pre-build version consistency gate"),
        (r"--remap-path-prefix", "Rust build path remapping"),
    )
    for pattern, capability in capabilities:
        if re.search(pattern, source, re.MULTILINE | re.IGNORECASE) is None:
            raise ValueError(
                f"{PORTABLE_PACKAGE_SCRIPT.relative_to(ROOT)}: missing {capability}"
            )

    if re.search(
        r"\[string\]\s*\$Version\s*=\s*\"v0\.1-alpha\"", source, re.IGNORECASE
    ):
        raise ValueError(
            f"{PORTABLE_PACKAGE_SCRIPT.relative_to(ROOT)}: "
            "legacy v0.1-alpha parameter default remains"
        )


def main() -> int:
    try:
        manifest = load_manifest()
        check_version_mirrors(manifest)
        check_portable_packaging()
    except (OSError, ValueError) as exc:
        print(f"Version check failed: {exc}", file=sys.stderr)
        return 1

    print("Version check passed")
    print(f"version: {manifest['version']}")
    print(f"displayVersion: {manifest['displayVersion']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
