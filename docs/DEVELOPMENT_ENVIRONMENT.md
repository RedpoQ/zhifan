# Development Environment

This document records the current local development and release-validation
responsibilities. It complements Git conventions in
[`GIT_WORKFLOW.md`](GIT_WORKFLOW.md), and validation gates in
[`TEST_GATE.md`](TEST_GATE.md).

## Primary Development

### Omarchy Linux

Omarchy Linux is the primary development environment for:

- daily coding;
- backend development;
- frontend development;
- tests; and
- desktop host validation: `go vet`, `go test`, the Windows cross-build of
  `desktop/`, and the native Linux development window (`go tool mygo doctor`
  passes; GTK4 and `webkitgtk-6.0` are installed). Windows is still required for
  WebView2 kernel behavior, DPAPI/native dialogs and packaged/portable release
  acceptance; a Linux development window does not prove that release path.

### Current Verified Linux Baseline

| Item | Verified baseline |
| --- | --- |
| OS | Omarchy `4.0.3-1` |
| Python | `3.12.14` via mise |
| Node | `24.21.0` via mise |
| Go | `1.27.3` from the official tarball, `GOROOT=$HOME/.local/go1.27.3` |
| `go tool mygo` | the version the `tool` directive of `desktop/go.mod` pins; read it with `grep -m1 'egoist/mygo ' desktop/go.mod` instead of restating it here |

### 宿主框架的文档在本机，不用查网

MyGo 的中英文文档随模块一起下载，版本与 `desktop/go.mod` 的 `tool` 指令一致：

```
~/go/pkg/mod/github.com/egoist/mygo@<version>/docs/      英文
~/go/pkg/mod/github.com/egoist/mygo@<version>/docs-zh/   中文
```

`<version>` 换成 `go.mod` 里钉的版本（用 `grep -m1 'egoist/mygo ' desktop/go.mod` 取当前值）。改宿主、改打包、
调 resources 之前先读对应章节；两次真机事故都源于没读：

- **隐藏目录不进 `resources`**（`distribution.md`）：`.portable-python` 因此没进
  安装包，安装后没有解释器，`backend.autostart.finished ok=false`
- **卸载删整个安装目录**（`distribution.md`）：数据放 `<install>/data` 会被卸载
  连根删除，所以安装版的数据根在 `%APPDATA%\zhifan\data`（`backend/app/storage/data_root.py`）

同一章还写了 `windows.installerInclude` 的 `customInit` / `customInstall` /
`customUnInstallBefore` / `customUnInstall` 四个宏，以及重装会装进已安装版本的
文件夹——先读，能省一整轮打包。

The corresponding toolchain ranges are Python `3.12.x`, Node `24.x`, and Go
`1.27.3`. npm checks the supported Node major on install. The frontend wrapper
also checks the minimum version pinned in [`.node-version`](../.node-version).

Two baselines live here, and only the second one is current.

**Historical baseline, Tauri era** (provenance only; the Rust shell is retired by
#653, so these numbers cannot be reproduced):

- Validation date: `2026-09-15`; commit SHA
  `0247be7a3f4560a6a8cb8eeea746ff9311916cca`;
- backend `472 passed`, frontend `68 passed`, historical Rust `10 passed`, lint/build `PASS`,
  historical Tauri Linux build `PASS`.

**Current baseline, Go host** (measured `2026-12-09`, `6e2d1d34` + #653):

- `bash scripts/verify.sh desktop`: `go vet ./...` clean, `go test ./...`
  `119 passed in 9 packages`, Windows cross-build produced a
  `17,711,104`-byte `zhifan-desktop.exe`;
- frontend: `npm test` `217 files / 2273 tests passed`;
- `python3 scripts/check_version_consistency.py` `passed`.

For a new change, use the applicable gates in [`TEST_GATE.md`](TEST_GATE.md) and
report the checks actually run.

## 本地开发反馈循环

日常改业务代码不该经过「打包 → 安装」这条链路。本仓库把三条线分开：

| 场景 | 入口 | 改完看到结果 |
| --- | --- | --- |
| 业务前后端开发（浏览器） | `scripts/dev-backend.sh` + `frontend` 里 `npm run dev` | CSS/React 热更新、Python 自动重载 |
| 桌面开发（真实 MyGo 窗口） | 上面两个 + `desktop/scripts/dev.ps1`（`go tool mygo dev`） | 前端走 Vite HMR；改 Go 由 `mygo dev` 重建并重启窗口，不重打包 |
| 正式发布 | `scripts/package_windows_portable.ps1` | 只在发布门禁执行 |

### 桌面开发模式怎么生效

窗口默认走 IPC，连宿主自己拉起的后端子进程（`desktop/backend.go`）；那条链路把后端
生命周期绑在窗口上，改 Python 就得重启应用。设置 `VITE_DEV_BACKEND_URL` 后：

- 窗口改用 HTTP 直连开发后端（`lib/dev-backend.ts`）、启动门禁读该后端的 `/health`；
- React/CSS 由 Vite HMR 推送；
- Python 由 `uvicorn --reload` 重载；
- 数据写在 `~/.cache/zhifan/dev-data`（可用 `ZHIFAN_DEV_DATA_DIR` 改），不碰正式用户数据。

未设置该变量时行为与正式包完全一致（IPC，shell 托管子进程）。

`desktop/scripts/dev.ps1` 额外处理两件 WSL 下的本机事实：Go 工具链在 WSL（脚本把仓库映射回
WSL 路径并在那里跑 `go tool mygo dev`），以及开发态必须显式传
`ZHIFAN_HOST_MODE=dev`（宿主未设置时按发布态启动，会去找内置前端而不是 Vite）。
重建/重启归属 `mygo dev`，脚本自己不实现第二套生命周期。

在**纯 Linux 主机**（如 Omarchy，已装 GTK 4 与 `webkitgtk-6.0`，`go tool mygo doctor` 通过）下，无需 `dev.ps1` / `pwsh.exe`，可直接本机拉起原生桌面开发窗口：

```bash
cd desktop && ZHIFAN_HOST_MODE=dev go tool mygo dev
```

Windows 交叉编译验证同样直接在本机执行：

```bash
cd desktop && GOOS=windows GOARCH=amd64 CGO_ENABLED=0 go build -o build/zhifan-desktop.exe .
```

### 实测（2026-12-05，WSL 后端 + WSL Vite + Windows 窗口；前端/HMR 与 Python 两行
仍是当天测得，Go 重建一行取自 `desktop/README.md` 的同机测量）

| 改动 | 改造后 | 改造前（打包链路） |
| --- | --- | --- |
| 改 CSS（`globals.css`） | 6–31 ms 热更新到窗口 | 12–18 min（重打包 + 装包 + 重启窗口） |
| 改 React（`GoalsPage.tsx`） | 27 ms 热更新到窗口 | 同上 |
| 改 Python（`document_processor.py` 上传上限 10MB→24MB） | 773 ms 后新规则可服务（同一 20.6MB 上传：413 → 200） | 同上 |
| 改 Go（`desktop/`） | 窗口回来 2.9–3.1 s（重建 1.9–2.0 s + 页面就绪 0.7 s） | 同上 |

同一轮里 CUA 直接在开发窗口完成真实业务操作（新建目标「开发循环探针目标」并出现在「全部目标」），
未打包；ego-browser 在 `http://127.0.0.1:5173` 上读到同一份热更新结果。

## Release Validation

### Windows

Windows is used for release validation of:

- Windows Desktop;
- the Go host's Windows build (`desktop/`, cross-compiled with the pinned Go) and the
  packaged executable; and
- portable release artifact verification.

This role does not make Windows the primary backend or frontend development
environment.

## Repository Workflow

GitHub is the repository source of truth.

The normal development flow is:

```text
Linux: clone → develop → test → commit/push
Windows: release validation
```

Omarchy owns the authoritative development checkout, implementation, normal
build/test execution, and repository Agent configuration. Windows provides Codex
Desktop/general interaction and Windows-specific verification when needed; it
does not maintain a persistent Zhifan development checkout or require checkout
synchronization with Omarchy. Windows verification uses the relevant task's source
or artifacts.

The canonical backend development environment is `backend/.venv`, using the exact
version in `backend/.python-version`. Setup is in
[`backend/README.md`](../backend/README.md#linux-development-environment); tests use
`bash scripts/backend-python.sh -m pytest` as defined in
[`TEST_GATE.md`](TEST_GATE.md#canonical-backend-interpreter). The dated Linux
baseline above is historical validation provenance, not current test evidence.

## Scope and Non-Claims

This document describes local development and validation responsibilities only.
It does not claim a CI/CD pipeline, production deployment, or general
cross-platform release support.
