# desktop — the MyGo host of 知返

The MyGo replacement for the Tauri shell: one real WebView2 window that loads the
existing React/Vite frontend, and the twelve desktop abilities the frontend
already calls, bound to Go with the same names, arguments, results and failures as
the Tauri commands (`docs/MYGO_HOST_CONTRACT.md` §5).

```
desktop/
  main.go                      entry: configuration, app identity, window, exit codes
  config.go                    VITE_DEV_URL / ZHIFAN_HOST_MODE / ZHIFAN_DESKTOP_DIST
  service.go                   Desktop.SetWindowTitle and the two diagnostic markers
  service_stubs_desktop.go     the persisted diagnostic log and the HTML preview hand-off
  service_stubs_worker.go      the bound IPC surface; the transport and the lifecycle are below
  backend.go                   the backend process manager the four lifecycle commands adapt
  types.go                     the wire types, mirroring frontend/src/lib/desktop-api.ts
  errors.go                    the stable failure codes
  automation_e2e.go            MyGo's automation plugin, `-tags e2e` only
  mygo.json                    app metadata and the dev/build loop for `go tool mygo`
  scripts/dev.ps1              one command: the official dev loop
  scripts/verify.ps1           one command: every gate of this surface
  scripts/smoke-windows.ps1    build, open a real window, verify, report
  scripts/smoke-windows.sh     the same, as a one-word wrapper from WSL
  scripts/generate-bindings.sh the generator, without a rewrite of its output
```

Dependency: `github.com/egoist/mygo v1.0.0-beta.11`, whose `go.mod` asks for Go
1.27.3 — the toolchain here is go1.27.3, so no pseudo-version fallback was
needed. The tool directive pins the CLI: `go tool mygo` runs that exact version
from `desktop/`, with no Bun and no global install. The frontend keeps npm/Vite as
it is.

## The dev loop

`desktop/mygo.json` gives `go tool mygo dev` everything it needs, so the loop is
the official one and no rebuild or restart logic lives in this repository:

| Field | Value | What it does |
| --- | --- | --- |
| `devUrl` | `http://127.0.0.1:5173` | the dev server the development app loads |
| `devCommand` | `npm --prefix ../frontend run dev` | what `mygo dev` starts, and stops, for it |
| `buildCommand` | `npm --prefix ../frontend run build` | what `mygo build` runs before it compiles |
| `frontendDist` | `../frontend/dist` | the built frontend `mygo build` embeds |
| `bindings` | `../frontend/src/lib/desktop-client/mygo.ts` | where `mygo generate` writes the client |

`devCommand` and `buildCommand` name the frontend directory themselves because
the project directory is `desktop/`: `npm run dev` there would find no
`package.json`.

One command runs it:

```sh
pwsh.exe -File desktop/scripts/dev.ps1                      # or with -SkipDevServer, -Background, -Lang
```

It writes the client, starts Vite, waits for `devUrl`, builds the development app
(“知返 Dev”, identifier `com.redpoq.zhifan.dev`) and launches it. Then:

| Change | What happens | Measured upper bound |
| --- | --- | --- |
| a file under `frontend/src` | Vite's HMR updates the page in place, no reload | **110–129 ms** (3 probes) |
| a `.go` file, `mygo.json` or the icon | `mygo dev` rebuilds, stops the running app, starts the new one | **2.9–3.1 s** = rebuild 1.9–2.0 s + page ready 0.7 s (2 probes) |

The rebuild keeps the previous build running when it fails to compile, and the
windows come back where they were.

Where those numbers come from, since it matters: **the Go toolchain lives in WSL
and the desktop window is Windows-only here.** `go tool mygo doctor` reports GTK 4
and WebKitGTK 6.0 missing, and installing them needs an administrator password, so
`dev.ps1` on this machine gets as far as

```
○ Building 知返 Dev
✓ Built 知返 Dev  673ms
app │ zhifan-desktop: event loop: cannot load libgtk-4.so.1 … (install GTK 4.14 or later: libgtk-4-1 on Debian/Ubuntu)
```

The measurements are the same `mygo dev` v1.0.0-beta.6 loop with a Windows Go
toolchain, over a staged copy of `desktop/`, with Vite in WSL and the automation
socket driven by `mygo-automation`. On a machine with the two libraries — `sudo
apt-get install libgtk-4-1 libwebkitgtk-6.0-4` — the same `dev.ps1` runs the loop
unchanged and opens its own GTK window through WSLg.

A note for anyone driving the development app with `mygo-automation`: a rebuilt
build starts while the previous one still holds the socket, so it logs
`mygo: automation: another app listens on <path>` and comes up without one. The
window is still rebuilt and reloaded; re-run `mygo dev` when a probe needs the
socket again.

Without `devUrl`, or with `ZHIFAN_HOST_MODE=release`, the window shows the built
frontend from `frontend/dist` instead:

```sh
cd frontend && npm run build
cd desktop && ZHIFAN_HOST_MODE=release go run .     # serves frontend/dist at mygo://localhost/
```

| Variable | Default | Meaning |
| --- | --- | --- |
| `ZHIFAN_HOST_MODE` | `dev` | `dev` loads `VITE_DEV_URL`; `release` serves the built frontend from `mygo://localhost/` |
| `VITE_DEV_URL` | `http://127.0.0.1:5173` | The dev server. The host waits for it to answer, then opens the window |
| `ZHIFAN_DESKTOP_DIST` | `frontend/dist` | The built frontend in release mode, resolved against the working directory and the binary |

The window keeps the geometry `docs/MYGO_HOST_CONTRACT.md` §W4 records for the
Tauri window — 1200×800, minimum 760×560, `#F8F8F7` until the page paints — so a
user does not get a different window from the new shell.

Exit codes: `0` the window closed normally, `1` the app or the event loop failed,
`2` the environment is wrong (bad variable, dev server not answering, no
`frontend/dist/index.html`), `3` the page failed to load. A failed load quits the
process instead of leaving a blank window behind.

Cross-compiling, which is how the Windows binary is built here:

```sh
cd desktop
GOOS=windows GOARCH=amd64 CGO_ENABLED=0 go build -o build/zhifan-desktop.exe .
```

## The bindings

`mygo.BindAs("Desktop", &DesktopService{})` binds the service; `go tool mygo
generate` turns it into `frontend/src/lib/desktop-client/mygo.ts`, and
`frontend/src/lib/desktop-client/index.ts` exposes the twelve abilities under the
command names `desktop-api.ts` already uses.

**The generator is the only authority over `mygo.ts`.** Nothing rewrites a byte
of its output, and a second run leaves the worktree clean:

```sh
cd desktop && go tool mygo generate          # or desktop/scripts/generate-bindings.sh
git diff --exit-code -- frontend/src/lib/desktop-client/mygo.ts
```

The client imports `bind` from `mygo-runtime`, which `frontend/package.json`
depends on at the exact version the CLI is pinned to
(`"mygo-runtime": "1.0.0-beta.6"`: no `^`, because the generated file and the
runtime are one pair). `index.ts` imports `isMyGo` from the same package. The
local shim this milestone used to carry, `desktop-client/runtime.ts`, is gone:
`mygo-runtime` is a dependency now, so a copy of its surface would be a second
description of the same thing that could drift.

### One mapping, and why it exists

MyGo addresses a bound method as `Service.Method` and lower-camel-cases the Go
method name, so the transport key is `Desktop.IpcSend`. The key the frontend
calls is `ipc_send` (§5.1: the command name is the binding key, and `desktop-api.ts`
must not change), and MyGo's generator cannot produce a snake_case key. The
adapter is therefore the mapping layer: `Desktop.IpcSend` on the wire,
`ipc_send` at the module boundary. Everything else — arguments, results, failure
shapes — crosses unchanged.

### The twelve abilities

| Command (`desktop-api.ts` / Tauri) | Go method | Arguments | Result | Failure |
| --- | --- | --- | --- | --- |
| `ipc_send` | `Desktop.IpcSend` | `id: string`, `request: IpcRequestPayload` | `IpcResult` | `{ code, message }`, the protocol's codes |
| `ipc_cancel` | `Desktop.IpcCancel` | `id: string` | `void` | never fails |
| `start_backend` | `Desktop.StartBackend` | — | `string` | message only |
| `stop_backend` | `Desktop.StopBackend` | — | `string` | message only |
| `get_backend_status` | `Desktop.GetBackendStatus` | — | `BackendStatus` | message only |
| `check_backend_health` | `Desktop.CheckBackendHealth` | `port: number` | `boolean` | message only |
| `get_diagnostic_log_info` | `Desktop.GetDiagnosticLogInfo` | — | `DiagnosticLogInfo \| null` | message only; `null` outside a shell |
| `clear_diagnostic_logs` | `Desktop.ClearDiagnosticLogs` | — | `number` | message only |
| `record_frontend_workspace_visible` | `Desktop.RecordFrontendWorkspaceVisible` | — | `void` | never rejects (fail-open) |
| `record_frontend_settled` | `Desktop.RecordFrontendSettled` | `ok: boolean`, `requests: number` | `void` | never rejects (fail-open) |
| `open_generated_html_preview` | `Desktop.OpenGeneratedHtmlPreview` | `html: string` | `GeneratedHtmlPreview` | `EXPLAINER_*` |
| `setWindowTitle(title)` | `Desktop.SetWindowTitle` | `title: string` | `void` | never rejects (fail-open) |

Wire types are the ones in `desktop-api.ts`, field for field:
`IpcRequestPayload`, `IpcResult`, `IpcFilePayload`, `IpcFormPayload`,
`BackendStatus`, `BackendStatusPhase` (`'running' | 'starting' | 'stopped' |
'error'`), `DiagnosticLogInfo`, `DiagnosticLogFile`, `GeneratedHtmlPreview`.

### Failures

`docs/MYGO_HOST_CONTRACT.md` §5.4 fixes three shapes, and the binding keeps them:

| Shape | Commands | What a caller sees |
| --- | --- | --- |
| structured `{ code, message }` | `ipc_send`, `open_generated_html_preview` | `DesktopCommandError` with a `code` |
| message only | `start_backend`, `stop_backend`, `get_backend_status`, `check_backend_health`, `get_diagnostic_log_info`, `clear_diagnostic_logs`, `set_window_title` | `DesktopMessageError`, the text the Tauri command rejected with |
| never fails | `ipc_cancel`, `record_frontend_workspace_visible`, `record_frontend_settled` | resolves; fail-open, as `desktop-api.ts` does |

A bound method reports a coded failure as the error text `<CODE>: <message>`
(`errors.go`), and `index.ts` splits it back for the two structured commands. The
codes it recognises are a closed set, and one it does not know becomes
`DESKTOP_INTERNAL` rather than reaching a caller that branches by name:

- the shell's own: `NOT_IMPLEMENTED`, `DESKTOP_INTERNAL`, `DESKTOP_UNAVAILABLE`;
- the preview's: `EXPLAINER_HTML_EMPTY`, `EXPLAINER_HTML_TOO_LARGE`,
  `EXPLAINER_HTML_NOT_GENERATED`, `EXPLAINER_PREVIEW_UNAVAILABLE`;
- the protocol's (`desktop/internal/ipc/ipc.go`): `IPC_CANCELLED`, `IPC_TIMEOUT`,
  `IPC_TOO_LARGE`, `IPC_INVALID_PATH`, `IPC_INVALID_FRAME`, `IPC_INTERNAL`,
  `BACKEND_EXITED`, `BACKEND_START_FAILED`.

A cancellation is not a shell failure: `ipc_cancel` resolves, and the `ipc_send`
frame it withdrew rejects with `IPC_CANCELLED`, which keeps its code. A business
failure is not one of these: a 4xx or 5xx from the worker arrives as an
`IpcResult` carrying that status and body.

## Automation, and why it is not in the app you ship

`automation_e2e.go` is the only file that imports
`github.com/egoist/mygo/plugins/automation`, and its `//go:build e2e` tag is the
only way in. A build without the tag compiles no such file, so no socket is ever
created, whatever `MYGO_AUTOMATION` says. The release smoke asserts exactly that:

```
release_automation_socket    absent
release_automation           disabled: no socket, open refused
release_host_exit            0
release_ready_logged         ready mode=release
```

It starts the untagged exe with `MYGO_AUTOMATION` set, waits for its window, checks
that no socket appeared, checks that `mygo-automation open` is refused with
`cannot reach the app`, and checks that the same window still logged its ready
line and quit with `0`. A window that never painted would make the assertion
vacuous, so the ready line is part of it.

Every run of `smoke-windows.ps1` isolates itself: its own session name (from the
clock and the pid, or `-Session`), its own stage directory under `%TEMP%`, its own
automation socket, its own WebView2 profile, its own `APPDATA`/`LOCALAPPDATA`, and
its own automation cache (`%LOCALAPPDATA%\mygo\automation\<session>.json`). Two
runs side by side therefore drive two apps without sharing a ref, a socket or a
profile:

```
run A: session=parA socket=D:\temp\zhifan-smoke-parA\app.sock      host_exit=0
run B: session=parB socket=D:\temp\zhifan-smoke-parB\app.sock      host_exit=0
```

## Verifying it

One command, all of it:

```sh
pwsh.exe -File desktop/scripts/verify.ps1                 # -Mode dev|release, -SkipSmoke, -ReuseBuild
```

It runs `go tool mygo generate` twice (and checksums the client before and after a
third run), `npx tsc -b`, `npm run build`, `npx vitest run src/lib/desktop-client`,
and the two smoke runs. Each gate prints its own last lines and a `pass`/`FAIL`,
and the script exits non-zero if any gate failed. It packages nothing: no
`mygo build`, no release.

What to look at, by what you changed:

| You changed | Evidence to ask for |
| --- | --- |
| `desktop/service*.go`, `desktop/types.go` | `mygo generate` reports `up to date`; `mygo.ts` diff is the generator's; `vitest desktop-client` passes |
| `frontend/src/lib/desktop-client/**` | `npx tsc -b`, `npm run build`, `vitest desktop-client` |
| `desktop/mygo.json` | `smoke-windows.ps1 -Mode dev` and `-Mode release` both reach the workspace frame |
| anything the window shows | `scripts/dev.ps1`: the page updates (HMR) or the window comes back (Go), in the times above |
| automation, tags, sockets | `-Mode release`: `release_automation disabled`, `release_host_exit 0`; `-Mode dev`: `attached_ms` and the automation facts |

The smoke script prints every fact it measured: attach time, window visible time,
page title and first body text, the three bound-method calls, HMR probes with
their upper bounds, the exit code, and — in release mode — the four automation
facts above. Screenshots and the host logs are copied to `desktop/build/smoke/`.

The command-name → binding → failure table, including every protocol code, is a
unit test rather than only prose:

```sh
cd frontend && npx vitest run src/lib/desktop-client
```

Windows needs the WebView2 Runtime, which every current Windows 10/11 has.

## What is implemented

All twelve abilities are real: the window and both load paths, the title binding,
the two diagnostic markers, the persisted bounded diagnostic log (`internal/diag`),
the generated-HTML preview hand-off (`internal/preview`), the business IPC transport
(`internal/ipc`, `internal/worker`: framing, correlation, cancel, timeout, 32 MiB
frames, one bridge per worker generation), and the backend lifecycle it talks to:
`start_backend`, `stop_backend`, `get_backend_status`, `check_backend_health`
(`backend.go`, `internal/proctree` for the process tree it starts and reaps, via a
Job Object on Windows and a process group elsewhere — the tree is reaped as a whole,
so a stopped backend leaves no worker behind).

With no worker running, `ipc_send` answers `BACKEND_EXITED` — the same answer the
Tauri host gave with no child: a missing worker, not a failed one.
