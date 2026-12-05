# dev-desktop.ps1
#
# 桌面热开发入口：真实 Tauri 窗口 + Vite HMR + 后端自动重载，全程不重新打包。
#
# 前置（两个进程，各占一个终端）：
#   scripts/dev-backend.sh     # WSL：uvicorn --reload，数据在 ~/.cache/zhifan/dev-data
#   cd frontend && npm run dev # WSL：Vite，5173
#
# 然后在本机 Windows：
#   .\scripts\dev-desktop.ps1
#
# 为什么不是 `npm run tauri dev` 直跑：默认 beforeDevCommand 会再起一个 Vite（和 WSL 的
# 5173 抢端口），默认 rustup 宿主是 GNU 工具链（本机链接不了这个 crate），窗口默认走
# IPC 连 shell 自己拉起的子进程（那样改 Python 就得重启应用）。本脚本把这三件事分别
# 关掉/指向开发服务，其它行为与正式构建一致。

param(
    [string]$BackendUrl = "http://127.0.0.1:8010",
    [string]$FrontendUrl = "http://localhost:5173",
    # 窗口只跟 Vite 同源说话（devCsp 保持 connect-src 'self'），Vite 再代理到后端。
    [string]$WindowBackendUrl = "http://localhost:5173",
    [string]$RepoRoot = (Split-Path -Parent $PSScriptRoot),
    [switch]$SkipPreflight
)

$ErrorActionPreference = "Stop"

function Write-Step { param([string]$Message) Write-Host "`n[dev-desktop] $Message" -ForegroundColor Cyan }
function Write-Ok { param([string]$Message) Write-Host "  OK  $Message" -ForegroundColor Green }

# 机器级 PATH 里有一条带多余双引号的项，会让子进程解析外部命令时找不到路径。
$env:PATH = (($env:PATH -split ';') | Where-Object { $_ -and $_ -notmatch '"' }) -join ';'

# 本机 rustup 默认宿主是 x86_64-pc-windows-gnu，链接这个 crate 会失败；
# 与 scripts/cargo-windows-msvc.ps1 保持一致，这里固定 MSVC。
$env:RUSTUP_TOOLCHAIN = "stable-x86_64-pc-windows-msvc"
# 窗口改用 HTTP 连 Vite 同源地址（Vite 把 /api、/health 代理到开发后端）：
# React 走 HMR，Python 走 uvicorn 重载，窗口不必连后端本机端口。
$env:VITE_DEV_BACKEND_URL = $WindowBackendUrl

$frontendDir = Join-Path $RepoRoot "frontend"
if (-not (Test-Path (Join-Path $frontendDir "node_modules"))) {
    throw "frontend/node_modules 不存在：先在 frontend 目录执行 npm ci"
}
if (-not (Test-Path (Join-Path $frontendDir "dist"))) {
    # tauri-build 在编译期嵌入 frontendDist，缺 dist 时构建脚本会以 os error 3 失败。
    Write-Step "缺少 frontend/dist，先构建一次（开发模式下窗口仍从 Vite 加载）"
    Push-Location $frontendDir
    try {
        npm run build
        if ($LASTEXITCODE -ne 0) { throw "npm run build 失败" }
    } finally { Pop-Location }
    Write-Ok "frontend/dist 就绪"
}

if (-not $SkipPreflight) {
    Write-Step "检查开发服务是否可达"
    $reachable = $true
    foreach ($target in @("$BackendUrl/health", $FrontendUrl)) {
        try {
            $response = Invoke-WebRequest -Uri $target -UseBasicParsing -TimeoutSec 5
            Write-Ok "$target -> $($response.StatusCode)"
        } catch {
            Write-Host "  缺少 $target（先按文档启动 WSL 侧后端/前端）" -ForegroundColor Yellow
            $reachable = $false
        }
    }
    if (-not $reachable) {
        throw "开发服务未就绪：先运行 scripts/dev-backend.sh 和 npm run dev"
    }
}

# tauri.conf.json 的 beforeDevCommand 会另起一个 Vite，与 WSL 的 5173 冲突，这里覆盖为空。
$overridePath = Join-Path ([System.IO.Path]::GetTempPath()) "zhifan-tauri-dev-override.json"
Set-Content -Path $overridePath -Value '{"build":{"beforeDevCommand":""}}' -Encoding utf8
Write-Ok "config override: $overridePath"

Write-Step "启动 Tauri 开发窗口（Rust 只在源码变动时重编译）"
Write-Host "  后端: $BackendUrl  （改 Python 自动重载）"
Write-Host "  前端: $FrontendUrl  （改 React/CSS 热更新）"
Write-Host "  窗口消费的接口地址: $WindowBackendUrl（Vite 代理到 $BackendUrl）"
Push-Location $frontendDir
try {
    npx tauri dev --config $overridePath
} finally {
    Pop-Location
}
