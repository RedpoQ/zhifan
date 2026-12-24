package host

import (
	"testing"

	"github.com/egoist/mygo"
)

// B4: the window a user gets is the window the Tauri shell gave them.
//
// These checks read the options, not a live window: the geometry, the pre-paint
// colour and the state key are decided before any platform code runs, and that is
// exactly where a regression would hide.
func TestMainWindowOptionsAreTheReleaseWindow(t *testing.T) {
	window := MainWindow{Title: "知返", URL: "http://127.0.0.1:5173", TrustedOrigins: []string{"http://127.0.0.1:5173"}}
	options := window.Options()

	if options.Width != 1200 || options.Height != 800 {
		t.Errorf("created size %dx%d, want 1200x800", options.Width, options.Height)
	}
	if options.MinWidth != 760 || options.MinHeight != 560 {
		t.Errorf("minimum size %dx%d, want 760x560", options.MinWidth, options.MinHeight)
	}
	if options.BackgroundColor != "#F8F8F7" {
		t.Errorf("background %q, want the app's own colour", options.BackgroundColor)
	}
	if options.Title != window.Title || options.URL != window.URL {
		t.Errorf("title/url = %q/%q", options.Title, options.URL)
	}
	if len(options.Page.TrustedOrigins) != 1 || options.Page.TrustedOrigins[0] != window.TrustedOrigins[0] {
		t.Errorf("trusted origins = %v, want the caller's", options.Page.TrustedOrigins)
	}

	// "首帧前不闪": the window does not paint until its page has a frame to show.
	if !options.Hidden {
		t.Error("the main window must be created hidden and revealed on its first frame")
	}

	// E1: the framework remembers the geometry, so the Tauri monitor/DPI subsystem
	// is not ported and the state key is what replaces it.
	if options.StateKey != "main" {
		t.Errorf("state key = %q, want %q", options.StateKey, MainWindowStateKey)
	}

	// #1276: the page draws the top bar itself; the native caption is hidden,
	// and the window controls line up with the 48px top bar.
	if options.TitleBarStyle != mygo.TitleBarHidden {
		t.Errorf("title bar style = %q, want %q", options.TitleBarStyle, mygo.TitleBarHidden)
	}
	if options.TitleBarHeight != WindowTitleBarHeight {
		t.Errorf("title bar height = %d, want %d", options.TitleBarHeight, WindowTitleBarHeight)
	}
	if WindowTitleBarHeight != 48 {
		t.Errorf("WindowTitleBarHeight = %d, want the 48px top bar", WindowTitleBarHeight)
	}
}

// The main window's page is the app's own frontend, so it may call bound methods:
// the trust level of a *preview* must never leak onto it, and the reverse.
func TestMainWindowPageIsTrustedAndPreviewPageIsNot(t *testing.T) {
	main := MainWindow{}.Options()
	if main.Page.Untrusted {
		t.Error("the app's own window must not be untrusted")
	}
	if preview := PreviewPageOptions(); !preview.Untrusted {
		t.Error("a preview page must be untrusted")
	}
}

// N12 / the preview isolation requirement: the page that shows a generated document
// can call no Go method. The trust level is decided in one place and the window is
// created from it, so a check on the options is a check on the window.
func TestPreviewWindowIsCreatedUntrusted(t *testing.T) {
	options := PreviewWindow{Title: "图解预览"}.options()

	if !options.Page.Untrusted {
		t.Fatal("the preview window's page must be created with PageOptions.Untrusted")
	}
	// An untrusted page ignores TrustedOrigins, so listing one would be a promise
	// the engine does not keep.
	if len(options.Page.TrustedOrigins) != 0 {
		t.Errorf("an untrusted page must not carry trusted origins: %v", options.Page.TrustedOrigins)
	}
	// A preview is a transient view: one document must not size the next.
	if options.StateKey != "" {
		t.Errorf("a preview window must not remember geometry, state key = %q", options.StateKey)
	}
	// The same pre-paint treatment as the main window, so an empty preview never
	// flashes.
	if !options.Hidden {
		t.Error("a preview window must be created hidden")
	}
	if options.BackgroundColor != WindowBackground {
		t.Errorf("preview background %q, want %q", options.BackgroundColor, WindowBackground)
	}
	if options.Width != PreviewWidth || options.Height != PreviewHeight {
		t.Errorf("preview size %dx%d, want %dx%d", options.Width, options.Height, PreviewWidth, PreviewHeight)
	}
	if options.MinWidth != WindowMinWidth || options.MinHeight != WindowMinHeight {
		t.Errorf("preview minimum %dx%d", options.MinWidth, options.MinHeight)
	}

	// A caller may size a preview, and an unusable size falls back to the default
	// instead of asking the platform for a zero-width window.
	if got := (PreviewWindow{Width: 400, Height: 300}).options(); got.Width != 400 || got.Height != 300 {
		t.Errorf("a caller's size was not honoured: %dx%d", got.Width, got.Height)
	}
	if got := (PreviewWindow{Width: -1}).options(); got.Width != PreviewWidth || got.Height != PreviewHeight {
		t.Errorf("an unusable size did not fall back: %dx%d", got.Width, got.Height)
	}
}

// MyGo's own wording for the decision, kept here so a reader of the check learns
// what "untrusted" means rather than taking the flag on faith.
func TestPreviewPageOptionCarriesTheEnginesOwnIsolation(t *testing.T) {
	var options mygo.PageOptions = PreviewPageOptions()
	if !options.Untrusted {
		t.Fatal("Untrusted is the whole isolation: without it the page may call Go methods")
	}
	// The flag is a plain bool with no second way to widen it, so the check above is
	// the complete statement of the boundary.
	if options.TrustedOrigins != nil {
		t.Errorf("the boundary must not carry trusted origins: %v", options.TrustedOrigins)
	}
}

// A nil window is a caller error, not a panic: the reveal path is one of the places
// a shell must not take the app down.
func TestRevealWithoutAWindowFails(t *testing.T) {
	if err := Reveal(nil, nil); err != ErrNoWindow {
		t.Errorf("Reveal(nil) = %v, want %v", err, ErrNoWindow)
	}
	if err := LoadPreviewDocument(nil, "<p>x</p>"); err != ErrNoWindow {
		t.Errorf("LoadPreviewDocument(nil) = %v, want %v", err, ErrNoWindow)
	}
}
