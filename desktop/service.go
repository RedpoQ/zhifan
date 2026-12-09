package main

import (
	"context"
	"github.com/RedpoQ/zhifan/desktop/internal/diag"
	"log"

	"github.com/egoist/mygo"
)

// Desktop is the shell service the page calls.
//
// Every method mirrors one Tauri command of
// `frontend/src/lib/desktop-api.ts` (names, arguments, results, failures); the
// correspondence is the table in `desktop/README.md`. MyGo names the bound
// service after this type and lower-camel-cases the methods, so
// `Desktop.IpcSend` reaches the page as `Desktop.ipcSend(...)`, and the
// hand-written adapter in `frontend/src/lib/desktop-client/index.ts` exposes it
// under the command name that file uses, `ipc_send`.
//
// Milestone 1 owns the host, not the features: the abilities a later milestone
// owns return a `NOT_IMPLEMENTED` failure that names it (see errors.go), so a
// caller learns what is missing rather than reading a silent success.
type DesktopService struct{}

// SetWindowTitle sets the title of the calling window.
//
// The page may also set it through MyGo's own window controls
// (`window.mygo.window.setTitle`); this binding exists so that
// `setWindowTitle(title)` in `desktop-api.ts` keeps one entry point.
func (DesktopService) SetWindowTitle(ctx context.Context, title string) error {
	win := mygo.CallerWindow(ctx)
	if win == nil {
		return failuref(codeDesktopInternal, "no window made this call")
	}
	win.SetTitle(title)
	return nil
}

// RecordFrontendWorkspaceVisible records the static
// `frontend.workspace_visible` diagnostic event.
//
// Fail-open like its Tauri counterpart: it carries no payload and never
// rejects. Milestone 1 writes it to the process log; the persisted, bounded
// diagnostic file belongs to the milestone that owns the log lifecycle
// (M3), which replaces the sink without changing this signature.
func (s DesktopService) RecordFrontendWorkspaceVisible(ctx context.Context) error {
	s.diag("frontend.workspace_visible")
	diag.Log(diag.FrontendWorkspaceVisible())
	return nil
}

// RecordFrontendSettled records the static `frontend.settled` diagnostic event
// once the first screen's data batch settled.
//
// `requests` is a result flag companion, as in the Tauri command: `ok=false`
// with `requests=0` is a shell that never reported ready, and `ok=false` with
// `requests=7` is a failed read. Fail-open, as above.
func (s DesktopService) RecordFrontendSettled(ctx context.Context, ok bool, requests int) error {
	s.diag("frontend.settled ok=%t requests=%d", ok, requests)
	requests64 := uint64(0)
	if requests > 0 {
		requests64 = uint64(requests)
	}
	diag.Log(diag.FrontendSettled(ok, requests64))
	return nil
}

// diag writes one diagnostic line. It is the milestone-1 sink of the two
// `record_*` events: no timing, no path, no user data leaves the process.
func (DesktopService) diag(format string, args ...any) {
	log.Printf("diag "+format, args...)
}
