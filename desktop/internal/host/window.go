// Package host is the shell's window behaviour and its trust boundary.
//
// Two things live here that the rest of the host must not reinvent:
//
//   - **The window contract** (`docs/MYGO_HOST_CONTRACT.md` §3.2 B4/B5): the
//     geometry and pre-paint colour a user gets, the framework-owned window state,
//     and one reveal that retries once and records what happened. §3.5 E1 decides
//     the Tauri shell's 1226-line geometry subsystem is not ported: MyGo keeps the
//     position, size and maximized state under [MainWindowStateKey], so the effect
//     survives without monitor enumeration, work-area arithmetic or a v1 file
//     reader.
//
//   - **The preview page's trust level** (`docs/MYGO_HOST_CONTRACT.md` §4 N12):
//     a page showing a generated document is someone else's page, whatever its
//     URL, so it is loaded with [mygo.PageOptions].Untrusted and can call no Go
//     method — bound or MyGo's own.
//
// Diagnostic events are the ones `desktop/internal/diag` defines; this package
// never invents a code.
package host

import (
	"errors"

	"github.com/egoist/mygo"

	"github.com/RedpoQ/zhifan/desktop/internal/diag"
)

// The release window, as `docs/MYGO_HOST_CONTRACT.md` §2.3 W4 records it for the
// Tauri window: 1200×800, minimum 760×560, and the app's own colour until the page
// paints. A user must not get a different window from the new shell.
const (
	// WindowWidth and WindowHeight are the created size in DIPs.
	WindowWidth  = 1200
	WindowHeight = 800
	// WindowMinWidth and WindowMinHeight are the smallest the user may drag it to.
	WindowMinWidth  = 760
	WindowMinHeight = 560
	// WindowBackground fills the window until the page paints, so the first frame
	// does not flash another colour.
	WindowBackground = "#F8F8F7"
)

// MainWindowStateKey is the key MyGo remembers the window under.
//
// It is the replacement for the Tauri shell's `~/.zhifan/window-state.json`
// (`docs/MYGO_HOST_CONTRACT.md` §3.5 E1 — keep the effect, not the 1226 lines):
// the framework stores position, size and maximized state in its own file and
// restores them when the display it was on is still there.
const MainWindowStateKey = "main"

// ErrNoWindow reports that the platform created no window.
var ErrNoWindow = errors.New("host: the platform created no window")

// MainWindow is the launch shape of the app's single window.
type MainWindow struct {
	// Title is the native title, as `desktop/config.go` spells it.
	Title string
	// URL is the page the window loads.
	URL string
	// TrustedOrigins are the extra origins whose pages may call bound methods.
	// A release build passes none: it serves its own frontend.
	TrustedOrigins []string
}

// Options is the window configuration (B4).
//
// The window is created Hidden and shown from [MainWindow.ShowWhenReady], so no
// frame of an empty page is ever painted: that is what "首帧前不闪" asks for, and
// it is MyGo's documented pattern for it. The restore of the remembered geometry
// happens inside creation, so the first frame is already at the right place and
// size.
func (m MainWindow) Options() mygo.WindowOptions {
	return mygo.WindowOptions{
		Title:           m.Title,
		URL:             m.URL,
		Width:           WindowWidth,
		Height:          WindowHeight,
		MinWidth:        WindowMinWidth,
		MinHeight:       WindowMinHeight,
		BackgroundColor: WindowBackground,
		// #1276: the page draws the whole top bar (TopNav / workspace frame /
		// sidebar header) and the native caption is removed; MyGo keeps the
		// Windows 11 caption buttons floating over the page and reports their
		// room through the --mygo-titlebar-* variables.
		TitleBarStyle:  mygo.TitleBarHidden,
		TitleBarHeight: WindowTitleBarHeight,
		Hidden:         true,
		StateKey:       MainWindowStateKey,
		Page:           mygo.PageOptions{TrustedOrigins: m.TrustedOrigins},
	}
}

// Open creates the window. It reports [ErrNoWindow] rather than returning a nil
// window a caller would dereference.
func (m MainWindow) Open() (*mygo.Window, error) {
	window := mygo.NewWindow(m.Options())
	if window == nil {
		diag.Log(diag.SetupWindowCreateFailed())
		return nil, ErrNoWindow
	}
	diag.Log(diag.SetupWindowCreated())
	return window, nil
}

// ShowWhenReady reveals the window on its first frame and records the outcome.
//
// The listener is attached, not called: the window is hidden until then, so a
// caller that stopped here would leave the app running with no UI. A caller that
// needs the failure to be fatal calls [Reveal] itself instead.
func (m MainWindow) ShowWhenReady(window *mygo.Window, events *diag.Sink) {
	if window == nil {
		return
	}
	window.OnReadyToShow(func() { _ = Reveal(window, events) })
}

// Reveal shows and focuses the window, retrying each step once, and records every
// attempt as a static event (B5).
//
// A window that silently stays hidden leaves the app running with no UI at all, so
// that failure is returned; a window the OS declines to focus is a normal outcome
// (the user is in another application, and Windows' foreground rules say so), so it
// is recorded and not treated as fatal. That is the Tauri shell's behaviour
// (`lib.rs:3091-3117`) carried over unchanged.
func Reveal(window *mygo.Window, events *diag.Sink) error {
	if window == nil {
		return ErrNoWindow
	}
	if events == nil {
		// The zero Sink accepts and drops: a caller without a bound log can still
		// reveal a window.
		events = &diag.Sink{}
	}

	shown := showOnce(window, events)
	if !shown {
		// Retry once: the failure that matters is an app with no window on screen.
		shown = showOnce(window, events)
	}
	if !shown {
		return ErrNoWindow
	}

	if !focusOnce(window, events) {
		focusOnce(window, events)
	}
	return nil
}

// showOnce shows the window and records whether it became visible.
func showOnce(window *mygo.Window, events *diag.Sink) bool {
	window.Show()
	ok := window.IsVisible()
	events.Log(diag.SetupWindowShown(ok))
	return ok
}

// focusOnce focuses the window and records whether it took the keyboard.
func focusOnce(window *mygo.Window, events *diag.Sink) bool {
	window.Focus()
	ok := window.IsFocused()
	events.Log(diag.SetupWindowFocused(ok))
	return ok
}
