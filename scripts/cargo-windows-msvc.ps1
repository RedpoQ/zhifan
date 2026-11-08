<#
.SYNOPSIS
Run cargo with the MSVC toolchain on Windows.

.DESCRIPTION
The rustup default on this project's Windows machines may be
`stable-x86_64-pc-windows-gnu`, which cannot link this crate:

    ld.exe: error: export ordinal too large

A bare `cargo build` / `cargo test` therefore fails in a way that looks like a
code problem. Always go through this wrapper on Windows:

    .\scripts\cargo-windows-msvc.ps1 test
    .\scripts\cargo-windows-msvc.ps1 build --release

Arguments are passed through unchanged. Linux/macOS builds do not need this
wrapper; a `rust-toolchain.toml` pin is deliberately NOT used because it would
force the Windows host triple onto the Linux development machines too.
#>
$ErrorActionPreference = 'Stop'

$toolchain = 'stable-x86_64-pc-windows-msvc'
if (-not (Get-Command rustup -ErrorAction SilentlyContinue)) {
    throw "rustup not found; install the Rust MSVC toolchain first ($toolchain)"
}

& rustup run $toolchain cargo @args
exit $LASTEXITCODE
