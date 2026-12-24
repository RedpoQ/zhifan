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


def test_version_metadata_stays_consistent_across_manifests() -> None:
    """The version lives in two manifests and a bump must move both.

    This used to pin the literal `0.2.0-alpha.1`, which froze a repair PR's
    scope but also failed every later bump for the wrong reason: it asserted a
    value that a release is allowed to change. The durable rule is that
    `VERSION.json` keeps its schema and the frontend claims the same version it
    is packaged as.
    """
    manifest = json.loads((ROOT / "VERSION.json").read_text(encoding="utf-8"))

    assert set(manifest) == {"schemaVersion", "version", "channel", "displayVersion"}
    assert manifest["schemaVersion"] == 1
    assert manifest["version"].strip()
    assert manifest["displayVersion"].strip()

    package = json.loads((ROOT / "frontend" / "package.json").read_text(encoding="utf-8"))
    assert package["version"] == manifest["version"], (
        "frontend/package.json and VERSION.json disagree; bump both or the packaged "
        "app reports a version it was not built as"
    )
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


def _exit_code_gate_after_check(lines: list[str], index: int) -> list[str]:
    """Return the statements that follow a `--check-vc-runtime` invocation."""
    following = [line.strip() for line in lines[index + 1 :] if line.strip()]
    problems: list[str] = []
    if not following:
        return ["no statement after the check call"]
    gate = following[0]
    if not gate.startswith("if ($LASTEXITCODE -ne 0)"):
        problems.append(f"no exit-code gate after {lines[index].strip()!r}: {gate!r}")
    block = " ".join(following[:2])
    if not re.search(r"\bthrow\b", block):
        problems.append(f"gate does not throw after {lines[index].strip()!r}")
    return problems


def _vc_runtime_gate_problems(source: str) -> list[str]:
    lines = source.splitlines()
    problems: list[str] = []
    for index, line in enumerate(lines):
        if "--check-vc-runtime" in line:
            problems.extend(_exit_code_gate_after_check(lines, index))
    return problems


def test_packaging_stages_vc_runtime_dlls_and_fails_closed() -> None:
    source = _source()

    # The C++ runtime DLLs come from a build-time source the packager resolves,
    # never from git. The staged layout is asserted before the zip is written.
    assert "[string]$VcRuntimeDir" in source
    assert '"--vc-runtime-dir", $VcRuntimeDir' in source
    assert "--check-vc-runtime $stagingPortablePython" in source

    installer = (
        ROOT / "desktop" / "scripts" / "package-installer.ps1"
    ).read_text(encoding="utf-8")
    assert "portable_python_runtime.py" in installer
    assert "--check-vc-runtime $PortablePython" in installer
    assert "--check-vc-runtime (Join-Path $dist 'backend\\portable-python')" in installer

    # Every `--check-vc-runtime` call must be followed by a fail-closed
    # "exit code != 0 -> throw" gate, so a broken layout stops the package
    # instead of shipping. Counted so a stripped call cannot pass by omission.
    assert source.count("--check-vc-runtime") == 1
    assert installer.count("--check-vc-runtime") == 3
    assert _vc_runtime_gate_problems(source) == []
    assert _vc_runtime_gate_problems(installer) == []


def _dsh_checker_gate_problems(source: str) -> list[str]:
    lines = source.splitlines()
    problems: list[str] = []
    for index, line in enumerate(lines):
        if "$dshChecker" in line and "--manifest" in line:
            problems.extend(_exit_code_gate_after_check(lines, index))
    return problems


def test_both_windows_packaging_entries_share_the_dsh_manifest_checker() -> None:
    portable = _source()
    installer = (
        ROOT / "desktop" / "scripts" / "package-installer.ps1"
    ).read_text(encoding="utf-8")
    manifest = json.loads(
        (ROOT / "runtime" / "dsh" / "manifest.json").read_text(encoding="utf-8")
    )

    assert manifest["defaultRelease"] == "0.3.0-rc.4"
    assert manifest["node"]["win32-x64"]["version"] == "24.22.3"
    for name, source in (("portable", portable), ("installer", installer)):
        assert 'runtime\\dsh\\manifest.json' in source, name
        assert "scripts\\dsh_packaging_runtime.py" in source, name
        assert "--manifest $dshManifest" in source, name
        assert "--platform win32-x64" in source, name
        assert "--root " in source, name
        for duplicate in (
            "0.2.1-rc.5",
            "0.3.0-rc.4",
            "24.14.1",
            "24.22.3",
            "58e74bf02fc5bbacc41dcb8bef089961cd5bddd37830b87784e4fc624d145d1f",
        ):
            assert duplicate not in source, (name, duplicate)
        assert _dsh_checker_gate_problems(source) == [], name
    assert "(Join-Path $dist 'runtime\\dsh')" in installer
    assert portable.count("--manifest $dshManifest") == 2
    assert installer.count("--manifest $dshManifest") == 3
    for invocation in (
        "& $PythonPath $dshChecker --manifest $dshManifest --root $dshSource --platform win32-x64",
        "& $PythonPath $dshChecker --manifest $dshManifest --root $stagingDsh --platform win32-x64",
    ):
        assert invocation in portable
    for invocation in (
        "& $portablePythonExe $dshChecker --manifest $dshManifest --root $DshRuntime --platform win32-x64",
        "& $portablePythonExe $dshChecker --manifest $dshManifest --root $dshTarget --platform win32-x64",
        "& $portablePythonExe $dshChecker --manifest $dshManifest --root (Join-Path $dist 'runtime\\dsh') --platform win32-x64",
    ):
        assert invocation in installer


def test_dsh_checker_gate_check_rejects_missing_or_throwless_gates() -> None:
    call = (
        "& $PythonPath $dshChecker --manifest $dshManifest "
        "--root $dshSource --platform win32-x64"
    )

    assert _dsh_checker_gate_problems(
        f"{call}\nif ($LASTEXITCODE -ne 0) {{ throw 'broken' }}"
    ) == []
    assert _dsh_checker_gate_problems(call) != []
    assert _dsh_checker_gate_problems(
        f"{call}\nWrite-Host 'no gate'"
    ) != []
    assert _dsh_checker_gate_problems(
        f"{call}\nif ($LASTEXITCODE -ne 0) {{ Write-Host 'ignored' }}"
    ) != []


def test_vc_runtime_gate_check_rejects_missing_or_throwless_gates() -> None:
    call = "& $python $checker --check-vc-runtime $runtime"

    assert _vc_runtime_gate_problems(
        f"{call}\nif ($LASTEXITCODE -ne 0) {{ throw 'broken' }}"
    ) == []
    assert _vc_runtime_gate_problems(
        f"{call}\nif ($LASTEXITCODE -ne 0) {{\n    throw 'broken'\n}}"
    ) == []
    assert _vc_runtime_gate_problems(call) != []
    assert _vc_runtime_gate_problems(
        f"{call}\nWrite-Host 'no gate'"
    ) != []
    assert _vc_runtime_gate_problems(
        f"{call}\nif ($LASTEXITCODE -ne 0) {{ Write-Host 'ignored' }}"
    ) != []
    assert _vc_runtime_gate_problems(
        f"{call}\nif ($LASTEXITCODE -eq 0) {{ throw 'inverted' }}"
    ) != []
