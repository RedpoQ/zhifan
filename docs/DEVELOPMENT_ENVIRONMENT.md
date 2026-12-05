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
- Tauri Linux development validation.

### Current Verified Linux Baseline

| Item | Verified baseline |
| --- | --- |
| OS | Omarchy `4.0.3-1` |
| Python | `3.12.14` via mise |
| Node | `24.21.0` via mise |
| Rust | `1.98.1` stable via rustup |

The corresponding toolchain ranges are Python `3.12.x`, Node `24.x`, and Rust
`stable`. npm checks the supported Node major on install. The frontend wrapper
also checks the minimum version pinned in [`.node-version`](../.node-version).

Validation provenance:

- Validation date: `2026-09-15`;
- commit SHA: `0247be7a3f4560a6a8cb8eeea746ff9311916cca`.

The validation summary is:

- backend: `472 passed`;
- frontend: `68 passed`;
- Rust: `10 passed`;
- lint: `PASS`;
- build: `PASS`;
- Tauri Linux build: `PASS`.

These results are the current verified Linux baseline. For a new change, use
the applicable gates in [`TEST_GATE.md`](TEST_GATE.md) and report the checks
actually run.

## 本地开发反馈循环

日常改业务代码不该经过「打包 → 安装」这条链路。本仓库把三条线分开：

| 场景 | 入口 | 改完看到结果 |
| --- | --- | --- |
| 业务前后端开发（浏览器） | `scripts/dev-backend.sh` + `frontend` 里 `npm run dev` | CSS/React 热更新、Python 自动重载 |
| 桌面开发（真实 Tauri 窗口） | 上面两个 + Windows 上 `scripts/dev-desktop.ps1` | 同上，窗口是真实 Tauri，不重打包 |
| 正式发布 | `scripts/package_windows_portable.ps1` | 只在发布门禁执行 |

### 桌面开发模式怎么生效

窗口默认走 IPC，连 Rust 自己拉起的后端子进程；那条链路把后端生命周期绑在窗口上，
改 Python 就得重启应用。设置 `VITE_DEV_BACKEND_URL`（`dev-desktop.ps1` 会设）后：

- 窗口改用 HTTP 直连开发后端（`lib/dev-backend.ts`）、启动门禁读该后端的 `/health`；
- React/CSS 由 Vite HMR 推送；
- Python 由 `uvicorn --reload` 重载；
- 数据写在 `~/.cache/zhifan/dev-data`（可用 `ZHIFAN_DEV_DATA_DIR` 改），不碰正式用户数据。

未设置该变量时行为与正式包完全一致（IPC，shell 托管子进程）。

`dev-desktop.ps1` 额外处理两件本机事实：rustup 默认宿主是
`x86_64-pc-windows-gnu`（链接不了这个 crate，脚本固定 MSVC），以及
`beforeDevCommand` 会再起一个 Vite 与 WSL 侧 5173 抢端口（脚本用 config override 关掉）。

### 实测（2026-12-05，WSL 后端 + WSL Vite + Windows Tauri 窗口）

| 改动 | 改造后 | 改造前（打包链路） |
| --- | --- | --- |
| 改 CSS（`globals.css`） | 6–31 ms 热更新到窗口 | 12–18 min（重打包 + 装包 + 重启窗口） |
| 改 React（`GoalsPage.tsx`） | 27 ms 热更新到窗口 | 同上 |
| 改 Python（`document_processor.py` 上传上限 10MB→24MB） | 773 ms 后新规则可服务（同一 20.6MB 上传：413 → 200） | 同上 |
| 改 Rust（`src-tauri`） | 增量编译 0.9 s（首次 10.4 s） | 同上 |

同一轮里 CUA 直接在开发窗口完成真实业务操作（新建目标「开发循环探针目标」并出现在「全部目标」），
未打包；ego-browser 在 `http://127.0.0.1:5173` 上读到同一份热更新结果。

## Release Validation

### Windows

Windows is used for release validation of:

- Windows Desktop;
- the Tauri Windows build with the MSVC toolchain; and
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
