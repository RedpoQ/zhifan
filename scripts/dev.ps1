# dev.ps1
# 知返本地开发一键启动脚本

param(
    [switch]$NoBrowser
)

$ErrorActionPreference = "Stop"
$BackendPort = 8010
$FrontendPort = 5173
$ProjectRoot = Split-Path -Parent $PSScriptRoot

function Write-Step {
    param([string]$Message)
    Write-Host "`n[知返] $Message" -ForegroundColor Cyan
}

function Write-Ok {
    param([string]$Message)
    Write-Host "  √ $Message" -ForegroundColor Green
}

function Stop-PortProcess {
    param([int]$Port)

    $connections = Get-NetTCPConnection -LocalPort $Port -ErrorAction SilentlyContinue
    if (-not $connections) {
        return
    }

    $processIds = $connections |
        Select-Object -ExpandProperty OwningProcess -Unique |
        Where-Object { $_ -and $_ -ne 0 }

    foreach ($processId in $processIds) {
        $process = Get-Process -Id $processId -ErrorAction SilentlyContinue
        if ($process) {
            Stop-Process -Id $processId -Force -ErrorAction SilentlyContinue
        }
    }
}

function Wait-ForPort {
    param(
        [int]$Port,
        [string]$ServiceName,
        [int]$TimeoutSeconds = 30
    )

    $elapsed = 0
    while ($elapsed -lt $TimeoutSeconds) {
        if (Get-NetTCPConnection -LocalPort $Port -ErrorAction SilentlyContinue) {
            Write-Ok "$ServiceName 已就绪 (端口 $Port)"
            return $true
        }
        Start-Sleep -Milliseconds 500
        $elapsed += 0.5
    }

    Write-Host "  x $ServiceName 启动超时 (${TimeoutSeconds}秒)" -ForegroundColor Red
    return $false
}

function Resolve-PythonExe {
    $candidates = @(
        $env:ZHIFAN_PYTHON_PATH,
        (Join-Path $ProjectRoot 'backend\.venv\Scripts\python.exe'),
        'D:\zhifan\backend\.venv\Scripts\python.exe'
    ) | Where-Object { $_ }

    foreach ($candidate in $candidates) {
        if (Test-Path $candidate) {
            return $candidate
        }
    }

    throw "未找到后端 Python 解释器。请设置 ZHIFAN_PYTHON_PATH。"
}

Write-Step "清理旧端口进程"
Stop-PortProcess -Port $BackendPort
Stop-PortProcess -Port $FrontendPort

$pythonExe = Resolve-PythonExe

Write-Step "启动后端服务"
$backendJob = Start-Job -ScriptBlock {
    param($root, $pythonExePath, $port)
    Set-Location "$root\backend"
    & $pythonExePath -m uvicorn app.main:app --app-dir "$root\backend" --host 127.0.0.1 --port $port --reload 2>&1
} -ArgumentList $ProjectRoot, $pythonExe, $BackendPort

Write-Step "启动前端服务"
$frontendJob = Start-Job -ScriptBlock {
    param($root)
    Set-Location "$root\frontend"
    & npm.cmd run dev 2>&1
} -ArgumentList $ProjectRoot

if (-not (Wait-ForPort -Port $BackendPort -ServiceName "后端")) {
    Stop-Job -Job $backendJob, $frontendJob -ErrorAction SilentlyContinue
    Remove-Job -Job $backendJob, $frontendJob -Force -ErrorAction SilentlyContinue
    exit 1
}

if (-not (Wait-ForPort -Port $FrontendPort -ServiceName "前端")) {
    Stop-Job -Job $backendJob, $frontendJob -ErrorAction SilentlyContinue
    Remove-Job -Job $backendJob, $frontendJob -Force -ErrorAction SilentlyContinue
    exit 1
}

if (-not $NoBrowser) {
    Start-Process "http://127.0.0.1:$FrontendPort"
}

try {
    while ($true) {
        Start-Sleep -Seconds 2
    }
} finally {
    Stop-Job -Job $backendJob, $frontendJob -ErrorAction SilentlyContinue
    Remove-Job -Job $backendJob, $frontendJob -Force -ErrorAction SilentlyContinue
    Stop-PortProcess -Port $BackendPort
    Stop-PortProcess -Port $FrontendPort
}
