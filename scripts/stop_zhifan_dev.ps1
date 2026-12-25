# stop_zhifan_dev.ps1
# 清理知返本地开发占用的端口进程
# 用法: .\scripts\stop_zhifan_dev.ps1

$ports = @(5173, 5174, 8010, 8011)
$cleaned = @()

foreach ($port in $ports) {
    $connections = Get-NetTCPConnection -LocalPort $port -ErrorAction SilentlyContinue

    if (-not $connections) {
        continue
    }

    $processIds = $connections |
        Select-Object -ExpandProperty OwningProcess -Unique |
        Where-Object { $_ -and $_ -ne 0 }

    foreach ($processId in $processIds) {
        $process = Get-Process -Id $processId -ErrorAction SilentlyContinue

        if (-not $process) {
            continue
        }

        Write-Host "停止端口 $port 上的进程: $($process.ProcessName) (PID: $processId)"
        Stop-Process -Id $processId -Force -ErrorAction SilentlyContinue
        $cleaned += "$port ($($process.ProcessName), PID: $processId)"
    }
}

if ($cleaned.Count -eq 0) {
    Write-Host "端口 5173, 5174, 8010, 8011 均无占用进程"
} else {
    Write-Host ""
    Write-Host "已清理端口: $($cleaned -join ', ')"
}
