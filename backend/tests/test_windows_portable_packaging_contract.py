from __future__ import annotations

import json
import re
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
PACKAGE_SCRIPT = ROOT / "scripts" / "package_windows_portable.ps1"


def _source() -> str:
    return PACKAGE_SCRIPT.read_text(encoding="utf-8")


def test_builds_the_go_host_only_and_refuses_a_stale_executable() -> None:
    source = _source()

    # One build path, one output. The Go host is cross-compiled for Windows with
    # no cgo, and `-trimpath` keeps local paths out of the shipped binary.
    assert 'Invoke-DesktopBuild -DesktopDir $desktopDir -Destination $releaseExe' in source
    assert 'go build -trimpath -o build/zhifan-desktop-release.exe .' in source
    assert 'GOOS=windows GOARCH=amd64 CGO_ENABLED=0' in source
    assert '$releaseExe = Join-Path $desktopDir "build\\zhifan-desktop-release.exe"' in source
    # The automation plugin must never ship: a tagged build would put a socket in
    # the app a user installs (`desktop/README.md`).
    assert "-tags e2e" not in source
    # A stale executable means the build was skipped, and the package would ship
    # old code.
    assert '$builtExe.LastWriteTime -lt $buildStartedAt.AddSeconds(-5)' in source
    assert 'throw "the build produced no executable at $releaseExe"' in source


def test_the_package_carries_the_built_frontend_and_no_ambient_dll_fallback() -> None:
    source = _source()

    # The Go host serves `dist` from disk in release mode (`desktop/config.go`),
    # so the staged package must carry it next to the executable.
    assert 'Invoke-Robocopy -Source $frontendDist -Destination $stagingDist -IncludeBuiltFiles' in source
    assert 'Assert-PathExists -Path (Join-Path $stagingDist "index.html")' in source
    assert 'Assert-PathExists -Path (Join-Path $stagingDir "zhifan-desktop.exe")' in source

    # Nothing is taken from an ambient location: no downloads directory, no
    # browser installation, no PATH search for a loader.
    lower_source = source.casefold()
    for forbidden_location in (
        "cloudflare",
        "warp",
        "downloads",
        "edge\\application",
        "program files\\microsoft\\edge",
    ):
        assert forbidden_location not in lower_source
    assert "WebView2Loader" not in source


def test_candidate_and_release_gates_remain_in_the_packaging_script() -> None:
    source = _source()

    assert (
        '$artifactName = "zhifan-$displayVersion-candidate-$shortCommit-'
        'windows-x64-portable"'
    ) in source
    assert '$artifactName = "zhifan-$displayVersion-windows-x64-portable"' in source
    assert 'Write-Host "This artifact is not a public release."' in source
    assert '"tag", "--points-at"' in source
    assert '"rev-parse", "$displayVersion^{commit}"' in source
    assert '$tagCommit -cne $headCommit' in source


def test_packaging_repair_does_not_change_version_metadata() -> None:
    manifest = json.loads((ROOT / "VERSION.json").read_text(encoding="utf-8"))

    assert manifest == {
        "schemaVersion": 1,
        "version": "0.2.0-alpha.1",
        "channel": "alpha",
        "displayVersion": "v0.2-alpha.1",
    }
    assert 'Join-Path $repoRoot "VERSION.json"' in _source()


def test_the_retired_rust_build_leaves_no_trace_in_the_packaging_script() -> None:
    """#653: the Cargo/Tauri branch is gone, not merely bypassed.

    A leftover `npx tauri build` or a `cargo metadata` probe would run against a
    module that no longer exists, and the release entry point would fail late,
    after the frontend build.
    """
    source = _source()

    for retired in ("cargo", "rustc", "RUSTFLAGS", "tauri build", "tauri.conf.json"):
        assert retired.casefold() not in source.casefold(), retired
    # The Python runtime organisation is what this script is still responsible
    # for, so it must survive the removal.
    assert "portable_python_runtime.py" in source
    assert "Precompiling backend bytecode" in source
    # No cargo-style worktree restore remains: nothing in this script rewrites a
    # tracked file any more.
    assert "git restore" not in source
    assert re.search(r"git .*checkout", source) is None
