// Package diag is the bounded, fail-closed desktop diagnostic log.
//
// ## Why this package exists
//
// The shell must be able to leave a support trail on disk without ever writing
// something that cannot be shared: no paths, no URLs, no header values, no
// credentials, no raw error text. A filter over formatted strings cannot promise
// that — the next caller adds an `%v` and the promise is gone.
//
// So persistence is closed at the **type** level: the only thing that can reach
// the file is an [Event], an Event's fields are unexported, and the only values
// it may carry are a `uint64` count, a `bool` flag and a static [Step] label
// (see the constructors in this file). There is no `Custom(string)` escape hatch,
// so an error object, a filesystem path, an `Authorization` header or a provider
// credential cannot be serialized into the log even if a caller wants to.
//
// Human-readable detail (backend stdout/stderr, the spawn command, the working
// directory) belongs to the in-memory ring that the backend owner keeps in
// `docs/DIAGNOSTIC_LOGS.md` §1; it never reaches this package.
//
// ## Persisted levels
//
// [Level] has exactly Info, Warn and Error. Debug and Trace are not
// representable, so no verbose payload can be persisted by accident.
//
// ## Contract
//
// `docs/MYGO_HOST_CONTRACT.md` §3.1 A13 (static codes only, one line ≤ 512
// bytes) and A14 (clearing removes managed files only); `docs/DIAGNOSTIC_LOGS.md`
// documents the user-facing lifecycle.
package diag

import (
	"strconv"
	"strings"
)

// Level is a persisted severity. Deliberately closed: there is no Debug or
// Trace variant, so a verbose payload cannot be written to disk.
type Level int

// The persisted severities, in the order that lets a policy compare them.
const (
	LevelInfo Level = iota
	LevelWarn
	LevelError
)

// Label is the fixed text a rendered line carries for this level.
func (l Level) Label() string {
	switch l {
	case LevelInfo:
		return "INFO"
	case LevelWarn:
		return "WARN"
	case LevelError:
		return "ERROR"
	}
	return "UNKNOWN"
}

// Step is a static window-state restoration step. It is an int so an unknown
// value cannot smuggle text into the log: Label renders `unknown` instead.
type Step int

// The restoration steps a `window_state.restore_failed` event may name.
const (
	StepPosition Step = iota + 1
	StepSize
	StepMaximize
)

// Label is the fixed text a rendered line carries for this step.
func (s Step) Label() string {
	switch s {
	case StepPosition:
		return "position"
	case StepSize:
		return "size"
	case StepMaximize:
		return "maximize"
	}
	return "unknown"
}

// Event is one persistable diagnostic event: a fixed code, its level and, at
// most, a safe field rendered from a count, a flag or a static label.
//
// The fields are unexported and every constructor lives in this file, so no
// other package can build an Event that carries free text.
type Event struct {
	code  string
	level Level
	field string
}

// Code is the stable diagnostic code. It is a constant per constructor and is
// never derived from runtime data.
func (e Event) Code() string { return e.code }

// Level is the severity the event is persisted with.
func (e Event) Level() Level { return e.level }

// Valid reports whether the event came from one of the constructors.
//
// The zero Event is not persistable: a line has to name an event.
func (e Event) Valid() bool { return e.code != "" }

// payload renders `<LEVEL> <static code> [safe field]`, the part of a line after
// the timestamp.
func (e Event) payload() string {
	if e.field == "" {
		return e.level.Label() + " " + e.code
	}
	return e.level.Label() + " " + e.code + " " + e.field
}

// Line renders the event as one persisted line:
//
//	<UTC timestamp> <LEVEL> <static code> [safe field]
//
// The result always ends in a newline and is always under [MaxLogLineBytes]; ok
// is false when the event is not one of the constructors.
func (e Event) Line(timestamp string) (line string, ok bool) {
	if !e.Valid() {
		return "", false
	}
	var b strings.Builder
	b.Grow(96)
	b.WriteString(timestamp)
	b.WriteByte(' ')
	b.WriteString(e.payload())
	b.WriteByte('\n')
	if b.Len() > MaxLogLineBytes {
		return "", false
	}
	return b.String(), true
}

// flagged is the level of an event whose only payload is a result flag:
// information when it worked, a warning when it did not.
func flagged(ok bool) Level {
	if ok {
		return LevelInfo
	}
	return LevelWarn
}

// ---------------------------------------------------------------------------
// The closed set of events
//
// Every constructor below is one code of `frontend/src-tauri/src/diagnostics.rs`,
// kept whole rather than trimmed to what this milestone emits, because the
// vocabulary is what a support reader and `docs/DIAGNOSTIC_LOGS.md` §4 quote. The
// owner of each group:
//
//   - window and setup (`setup.*`, `window.*`): the host (this milestone);
//   - process and job (`process.*`, `init.*`): `main.go` and M3's worker job;
//   - backend (`backend.*`): M3;
//   - window geometry (`window_state.*`): reserved — MyGo keeps the geometry itself
//     (`docs/MYGO_HOST_CONTRACT.md` §3.5 E1), so nothing emits these yet, and a
//     host that stops using the framework's state has to report through them;
//   - frontend and exit (`frontend.*`, `app.exit_requested`): `service.go` and M6.
//
// A new event is a new constructor here and a row in `allEvents` (event_test.go),
// which is what keeps the "every event renders a distinguishable line" check
// honest.
// ---------------------------------------------------------------------------

// ProcessStart is the first line of a run.
func ProcessStart() Event { return Event{code: "process.start", level: LevelInfo} }

// StateInit records that the backend state was created.
func StateInit() Event { return Event{code: "init.state", level: LevelInfo} }

// WindowsJobInit records that the process-tree job was set up.
func WindowsJobInit() Event { return Event{code: "init.windows_job", level: LevelInfo} }

// AppBuild records that the window was built.
func AppBuild() Event { return Event{code: "init.app_build", level: LevelInfo} }

// SetupEntered records that startup reached the window-setup step.
func SetupEntered() Event { return Event{code: "setup.entered", level: LevelInfo} }

// SetupWindowCount records how many application windows the shell found.
func SetupWindowCount(count uint64) Event {
	return Event{code: "setup.window_count", level: LevelInfo, field: "count=" + strconv.FormatUint(count, 10)}
}

// SetupWindowReused records that an existing window was taken over.
func SetupWindowReused() Event { return Event{code: "setup.window.reused", level: LevelInfo} }

// SetupWindowCreated records that the window was created.
func SetupWindowCreated() Event { return Event{code: "setup.window.created", level: LevelInfo} }

// SetupWindowCreateFailed is the fatal case: no window could be created.
func SetupWindowCreateFailed() Event {
	return Event{code: "setup.window.create_failed", level: LevelError}
}

// SetupWindowShown records whether the window became visible. The reveal path
// emits it once per attempt, so a retry is visible as a second line.
func SetupWindowShown(ok bool) Event {
	return Event{code: "setup.window.shown", level: flagged(ok), field: okField(ok)}
}

// SetupWindowFocused records whether the window took the keyboard, with the same
// one-line-per-attempt rule as [SetupWindowShown].
func SetupWindowFocused(ok bool) Event {
	return Event{code: "setup.window.focused", level: flagged(ok), field: okField(ok)}
}

// SetupCompleted records the end of window setup.
func SetupCompleted() Event { return Event{code: "setup.completed", level: LevelInfo} }

// BackendAutostartBegin records that the shell started the backend on its own.
func BackendAutostartBegin() Event {
	return Event{code: "backend.autostart.begin", level: LevelInfo}
}

// BackendAutostartFinished records how that autostart ended.
func BackendAutostartFinished(ok bool) Event {
	return Event{code: "backend.autostart.finished", level: flagged(ok), field: okField(ok)}
}

// WindowCloseRequested records a close request the shell saw.
func WindowCloseRequested() Event {
	return Event{code: "window.close_requested", level: LevelInfo}
}

// WindowDestroyed records that the window is gone.
func WindowDestroyed() Event { return Event{code: "window.destroyed", level: LevelInfo} }

// AppExitRequested records that the app is about to quit.
func AppExitRequested() Event { return Event{code: "app.exit_requested", level: LevelInfo} }

// WindowStateMonitorsFailed records that the display list could not be read.
func WindowStateMonitorsFailed() Event {
	return Event{code: "window_state.monitors_failed", level: LevelWarn}
}

// WindowStatePersistFailed records that the window state was not written.
func WindowStatePersistFailed() Event {
	return Event{code: "window_state.persist_failed", level: LevelWarn}
}

// WindowStateRestoreFailed records which restoration step failed.
func WindowStateRestoreFailed(step Step) Event {
	return Event{code: "window_state.restore_failed", level: LevelWarn, field: "step=" + step.Label()}
}

// FrontendWorkspaceVisible records that the workspace frame committed its first
// paint. It carries no payload.
func FrontendWorkspaceVisible() Event {
	return Event{code: "frontend.workspace_visible", level: LevelInfo}
}

// FrontendSettled records that the first screen's data batch settled.
//
// `requests` is what tells a failed read (`ok=false requests=7`) apart from a
// shell that never reported ready (`ok=false requests=0`); both values are
// scalars, so nothing else can reach the file.
func FrontendSettled(ok bool, requests uint64) Event {
	return Event{
		code:  "frontend.settled",
		level: flagged(ok),
		field: okField(ok) + " requests=" + strconv.FormatUint(requests, 10),
	}
}

// ProcessExit is the last line of a run.
func ProcessExit() Event { return Event{code: "process.exit", level: LevelInfo} }

func okField(ok bool) string {
	if ok {
		return "ok=true"
	}
	return "ok=false"
}

// String is for a developer reading one event in a test or a log line written by
// hand, not for the persisted file: that comes from [Event.Line].
func (e Event) String() string {
	if !e.Valid() {
		return "diag.Event(invalid)"
	}
	return e.payload()
}
