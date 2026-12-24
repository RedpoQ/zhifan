# #1274 Windows DSH 打包入口统一与实机验收步骤

状态：实现与 Linux 定向验证已完成；下列 Windows 实机步骤 **NOT RUN**，需在真实 Windows 11 x64 环境执行。

## 变更

- `runtime/dsh/manifest.json` 增加 `defaultRelease: "0.3.0-rc.4"`，作为两种 Windows 打包入口的唯一默认发行版。
- 新增 `scripts/dsh_packaging_runtime.py`，读取上述清单并校验：字段完整性、默认发行版、`win32-x64` 平台、DSH 版本、DSH 依赖锁与来源/integrity、Node 包版本与可执行文件版本、Node PE 架构（AMD64）。
- `scripts/package_windows_portable.ps1` 与 `desktop/scripts/package-installer.ps1` 删除硬编码的 Node 版本/哈希与 DSH 版本，统一调用该校验程序；任一校验失败均以非零退出码阻止打包。

## Windows 实机前置条件（NOT RUN）

在一台干净的 Windows 11 x64 VM 上执行，确认没有全局 Node：

```powershell
where.exe node
# 期望：INFO: Could not find files ...，非 0 退出码
Remove-Item Env:ZHIFAN_DSH_BIN -ErrorAction SilentlyContinue
Remove-Item Env:ZHIFAN_AGENT_RUNTIME -ErrorAction SilentlyContinue
```

在构建机/构建目录准备与清单一致的 `DshRuntimeRoot`（目录根含 `node.exe`、`NODE-LICENSE.txt`、`package-lock.json`、`node_modules\@deepseek-ai\dsh`）：

```powershell
# 1. 以运行时锁安装 DSH 0.3.0-rc.4 依赖闭包
$runtime = "D:\WorkSpace\dsh-runtime-0.3.0-rc.4"
New-Item -ItemType Directory -Force $runtime | Out-Null
Copy-Item runtime\dsh\locks\0.3.0-rc.4\package.json $runtime\package.json
Copy-Item runtime\dsh\locks\0.3.0-rc.4\package-lock.json $runtime\package-lock.json
Push-Location $runtime
npm ci --no-audit --no-fund
Pop-Location
# 2. 从 node-win-x64@24.22.3 提取 node.exe 与许可证到 $runtime 根目录，
#    然后确认清单校验通过（退出码 0）
python scripts\dsh_packaging_runtime.py --root $runtime --platform win32-x64
```

若第 2 步失败（版本、依赖、来源、integrity、平台任一不符），记录 stderr 并停止，不得绕过校验打包。

## 候选提交与平台记录

- 候选提交：交付回执记录的本地 HEAD（本报告不写死自身所在提交）。
- 记录项：Windows 版本与 build、WebView2 版本、是否无全局 Node、产物文件名/大小/SHA256、每次操作时间与结果、相关日志/截图、进程清理结果。

## A. 便携版实机验证（NOT RUN，需在 Windows 执行）

```powershell
powershell -File scripts\package_windows_portable.ps1 `
  -ReleaseRoot D:\out `
  -DshRuntimeRoot D:\WorkSpace\dsh-runtime-0.3.0-rc.4 `
  -VcRuntimeDir <Microsoft.VC143.CRT x64 目录>
# 记录输出 zip 与 .sha256；校验 zip SHA256 与清单一致
```

在干净 VM 解压 zip 到独立目录，双击/启动 `zhifan-desktop.exe`，依次验证并记录证据：

1. **启动**：首次启动进入可用界面；后端就绪；无可见控制台窗口。
2. **内置运行时与版本**：确认 `runtime\dsh\node.exe --version` 为 `v24.22.3`，`runtime\dsh\node_modules\@deepseek-ai\dsh\package.json` 的 version 为 `0.3.0-rc.4`，`package-lock.json` 的 DSH integrity 与 `runtime/dsh/manifest.json` 一致。
3. **对话**：用本地 fake Provider 完成一次真实对话（零付费模型），核对界面回复与数据落库。
4. **MCP**：触发一次 MCP 领域工具路径（例如创建笔记/资料读取），核对工具结果与数据库状态。
5. **取消**：发起一次长运行并在界面取消，核对运行终态唯一、无悬挂子进程。
6. **退出清理**：关闭应用，确认本次启动的 `zhifan-desktop.exe`、`python.exe`、`node.exe` 均已退出，per-run 运行时目录清理。
7. **升级保留用户运行时**：在用户数据目录准备好/激活一个用户运行时（`<data>\dsh-runtime\` 下选择状态与候选），替换为新版便携包（保留用户数据目录），重启应用确认用户选择仍生效、未被覆盖。
8. **切回内置版**：通过运行时切换/回滚回到随包内置 `0.3.0-rc.4`，确认启动参数与版本指向包内 `runtime\dsh`。

## B. 安装版实机验证（NOT RUN，需在 Windows 执行）

```powershell
powershell -File desktop\scripts\package-installer.ps1 `
  -PortablePython <上一构建产出的便携 Python 目录> `
  -DshRuntime D:\WorkSpace\dsh-runtime-0.3.0-rc.4
# 记录 desktop\dist\windows-amd64 下安装器文件名/大小/SHA256
```

先安装旧版本（若升级场景需要），再在干净 VM 安装新候选并依次验证：

1. **启动**：安装后首次启动进入可用界面，无可见控制台窗口；`where.exe node` 仍失败（证明未使用全局 Node）。
2. **内置运行时与版本**：检查安装目录 `runtime\dsh\node.exe --version` 为 `v24.22.3`，DSH 包 version 为 `0.3.0-rc.4`，锁 integrity 与清单一致。
3. **对话**：本地 fake Provider 完成一次对话并核对 SQLite 落库。
4. **MCP**：触发一次 MCP 领域工具调用并核对数据库副作用。
5. **取消**：长运行取消后核对唯一终态与无残留子进程。
6. **退出清理**：关闭应用后核对 python/node/desktop 进程退出与运行目录清理。
7. **升级保留用户运行时**：覆盖安装新包，确认 `%APPDATA%\知返` / `%LOCALAPPDATA%\知返` 中用户激活的运行时与选择状态保留并在启动后仍被使用。
8. **切回内置版**：切换/回滚到内置 `0.3.0-rc.4`，核对实际启动的是安装目录下的 `runtime\dsh`。

## 判定

- 仅当 A、B 的全部步骤在 Windows 实机执行并留有证据后才可标记 Windows 验收 PASS。
- 当前 Linux 环境结果：实现静态/数据/校验程序测试 PASS；所有 Windows 实机路径 NOT RUN；`pwsh` 解析检查 NOT RUN（本机无 `pwsh`）。
