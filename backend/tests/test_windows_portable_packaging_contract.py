from __future__ import annotations

import json
import re
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
PACKAGE_SCRIPT = ROOT / "scripts" / "package_windows_portable.ps1"


def _source() -> str:
    return PACKAGE_SCRIPT.read_text(encoding="utf-8")


def test_resolves_and_allows_only_supported_rust_host_targets() -> None:
    source = _source()

    assert "rustc -vV" in source
    assert "$hostLines.Count -ne 1" in source
    assert '"x86_64-pc-windows-msvc"' in source
    assert '"x86_64-pc-windows-gnu"' in source
    assert "$allowedTargets -cnotcontains $targetTriple" in source
    assert 'npx tauri build --no-bundle --target $targetTriple' in source
    assert 'cargo metadata --no-deps --format-version 1' in source
    assert '"target_directory"' in source
    assert '$targetReleaseDir = Join-Path $cargoTargetDirectory "$targetTriple\\release"' in source
    assert '$builtExe.LastWriteTime -lt $buildStartedAt.AddSeconds(-5)' in source
    assert 'src-tauri\\target\\$targetTriple\\release' not in source
    assert 'src-tauri\\target\\release\\zhifan-desktop.exe' not in source


def test_loader_is_conditional_and_has_no_ambient_dll_fallback() -> None:
    source = _source()
    assert (
        '$requiresStandaloneWebViewLoader = $targetTriple -ceq '
        '"x86_64-pc-windows-gnu"'
    ) in source

    exe_assertion = 'Assert-PathExists -Path $releaseExe'
    loader_condition = "if ($requiresStandaloneWebViewLoader)"
    assert source.index(exe_assertion) < source.index(loader_condition, source.index(exe_assertion))

    staging_contract = source.split(
        exe_assertion, maxsplit=1
    )[1].split(
        'Copy-Item -LiteralPath $versionManifestPath', maxsplit=1
    )[0]

    assert re.search(
        r"if \(\$requiresStandaloneWebViewLoader\)\s*\{\s*"
        r"Assert-PathExists -Path \$webViewDll",
        staging_contract,
    )
    assert re.search(
        r"if \(\$requiresStandaloneWebViewLoader\)\s*\{\s*"
        r"Copy-Item -LiteralPath \$webViewDll",
        staging_contract,
    )
    assert "Get-ChildItem" not in staging_contract
    assert "PATH" not in staging_contract

    lower_source = source.casefold()
    for forbidden_location in (
        "cloudflare",
        "warp",
        "downloads",
        "edge\\application",
        "program files\\microsoft\\edge",
    ):
        assert forbidden_location not in lower_source

    loader_path_assignment = (
        '$webViewDll = Join-Path $targetReleaseDir "WebView2Loader.dll"'
    )
    assert source.count(loader_path_assignment) == 1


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


def test_cargo_eol_restore_requires_all_safety_gates_before_restore() -> None:
    source = _source()
    diff_guard = source.split(
        "function Assert-GitDiffEmpty", maxsplit=1
    )[1].split("function Resolve-RustHostTarget", maxsplit=1)[0]
    cleanup = source.split(
        "function Restore-CargoTomlWorktreeIfSafe", maxsplit=1
    )[1].split("function Get-RequiredManifestString", maxsplit=1)[0]
    before_restore = cleanup.split("$restoreOutput", maxsplit=1)[0]

    assert "$currentIndexBlob -cne $ExpectedIndexBlob" in before_restore
    assert "$currentIndexBlob -cne $ExpectedHeadBlob" in before_restore
    assert '"diff", "--cached", "--quiet"' in before_restore
    assert '"hash-object", "--path=$RelativePath"' in before_restore
    assert '"--ignore-space-at-eol", "--exit-code"' in before_restore
    assert '$ErrorActionPreference = "Continue"' in diff_guard
    assert "$ErrorActionPreference = $originalErrorActionPreference" in diff_guard
    assert "--worktree --source=HEAD" in cleanup
    assert "git checkout" not in cleanup
    assert "git reset" not in cleanup

    tauri_build = source.split(
        "npx tauri build --no-bundle --target $targetTriple", maxsplit=1
    )[1]
    assert "finally" in tauri_build.split(
        "Restore-CargoTomlWorktreeIfSafe", maxsplit=1
    )[0]
