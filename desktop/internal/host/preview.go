package host

import (
	"errors"

	"github.com/egoist/mygo"
)

// The preview page's trust boundary.
//
// ## Why the preview page is a preview, not a tab
//
// A generated explainer document is written by the app from user content, so it is
// someone else's page whatever URL it loads from. `docs/MYGO_HOST_CONTRACT.md` §4
// N12 says the migration must not end up with a renderer-to-target execution
// surface, and the way a web engine offers one is a page that can call the shell.
// So an in-app preview is created with [mygo.PageOptions].Untrusted, which MyGo
// documents as making a page "someone else's, whatever its URL": it calls no Go
// method, bound or MyGo's own, hears no broadcast, opens no window, downloads
// nothing and navigates nowhere but within its own origin.
//
// That is defence in depth, not the only defence: the stored document already
// carries the shell's CSP (`default-src 'none'`) from `internal/preview`, so its
// own scripts cannot run either. The two are independent: one is the web engine's
// trust decision, the other is a policy inside the document.
//
// ## Why the document, not a URL
//
// [LoadPreviewDocument] takes the stored document's text, not a path or a URL. A
// page reached by URL would resolve relative references against that URL and could
// be steered with a query string; a document loaded as text has no address to
// resolve against (`baseURL` is empty, so the page is `about:blank`).

// PreviewWindow is the launch shape of the window that shows one generated
// document inside the app.
type PreviewWindow struct {
	// Title is the native title: the document's own title is not trusted.
	Title string
	// Width and Height are the created size in DIPs. Zero uses the app window's.
	Width, Height int
}

// Default preview geometry, so a document opens at a readable size without the
// caller choosing one.
const (
	PreviewWidth  = 900
	PreviewHeight = 700
)

// PreviewPageOptions is the trust level of a preview page.
//
// It is the whole boundary in one value, and it is exported so a check can pin it
// without creating a window: an `Untrusted` page also ignores `TrustedOrigins`, so
// listing one would be a statement the host does not honour.
func PreviewPageOptions() mygo.PageOptions {
	return mygo.PageOptions{Untrusted: true}
}

// options is the window configuration, separated from creation so the trust level
// can be asserted without a display.
func (p PreviewWindow) options() mygo.WindowOptions {
	width, height := p.Width, p.Height
	if width <= 0 {
		width = PreviewWidth
	}
	if height <= 0 {
		height = PreviewHeight
	}
	return mygo.WindowOptions{
		Title:           p.Title,
		Width:           width,
		Height:          height,
		MinWidth:        WindowMinWidth,
		MinHeight:       WindowMinHeight,
		BackgroundColor: WindowBackground,
		// The document is loaded right after creation, so the window is created
		// hidden and revealed by the caller once the document is in: an empty
		// preview window would otherwise flash.
		Hidden: true,
		Page:   PreviewPageOptions(),
	}
}

// Open creates the preview window. It does not load anything yet: call
// [LoadPreviewDocument] with the stored document.
//
// The window is deliberately not given a StateKey: a preview is a transient view,
// and remembering its geometry would let one document size the next.
func (p PreviewWindow) Open() (*mygo.Window, error) {
	window := mygo.NewWindow(p.options())
	if window == nil {
		return nil, ErrNoWindow
	}
	return window, nil
}

// LoadPreviewDocument loads one stored document into a preview window.
//
// `document` is the bytes `internal/preview` validated and stored — CSP meta
// included. Nothing else may be loaded: no URL, no base address, no fragment.
func LoadPreviewDocument(window *mygo.Window, document string) error {
	if window == nil {
		return ErrNoWindow
	}
	page := window.Page()
	if page == nil {
		return errors.New("host: this window shows no page")
	}
	// An empty base URL is what makes the document `about:blank`: relative
	// references in an untrusted document have nowhere to resolve to, and a caller
	// cannot supply one.
	page.LoadHTML(document, "")
	return nil
}

// OpenPreview creates a window, loads one stored document into it and reveals it on
// its first frame.
//
// It is the in-app half of the preview capability: the browser hand-off in
// `internal/preview` is the product path (`docs/MYGO_HOST_CONTRACT.md` §3.2 B9),
// this is how the same validated bytes are shown when the app itself is the viewer.
// Whichever a caller picks, the bytes come from `preview.Write`, so the CSP and the
// allow-list apply in both.
func OpenPreview(p PreviewWindow, document string) (*mygo.Window, error) {
	window, err := p.Open()
	if err != nil {
		return nil, err
	}
	if err := LoadPreviewDocument(window, document); err != nil {
		window.Destroy()
		return nil, err
	}
	window.OnReadyToShow(func() { window.Show() })
	return window, nil
}
