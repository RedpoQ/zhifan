package main

import "fmt"

// The stable failure codes of the desktop bindings.
//
// A bound method reports one of these by returning an error whose text is
// `<CODE>: <message>`. The TypeScript client
// (`frontend/src/lib/desktop-client/index.ts`) splits the text back into
// `{ code, message }`, which is what the Tauri commands send as their serialized
// rejection payload. The codes of the generated HTML preview are the ones
// `frontend/src/lib/desktop-api.ts` already types
// (`GeneratedHtmlPreviewErrorCode`) and must not be renamed.
const (
	// codeNotImplemented marks an ability this milestone does not own yet.
	codeNotImplemented = "NOT_IMPLEMENTED"
	// codeDesktopInternal marks a failure of the shell itself.
	codeDesktopInternal = "DESKTOP_INTERNAL"

	codeExplainerHTMLEmpty          = "EXPLAINER_HTML_EMPTY"
	codeExplainerHTMLTooLarge       = "EXPLAINER_HTML_TOO_LARGE"
	codeExplainerHTMLNotGenerated   = "EXPLAINER_HTML_NOT_GENERATED"
	codeExplainerPreviewUnavailable = "EXPLAINER_PREVIEW_UNAVAILABLE"
)

// desktopError is a failure with a stable code and a bounded message.
type desktopError struct {
	code    string
	message string
}

func (e *desktopError) Error() string { return e.code + ": " + e.message }

// failuref builds a coded failure.
func failuref(code, format string, args ...any) error {
	return &desktopError{code: code, message: fmt.Sprintf(format, args...)}
}

// notImplemented marks a binding that a later milestone owns. The message names
// the owning milestone so a reader of the call's rejection knows what is missing
// instead of guessing that the call failed.
func notImplemented(method, milestone string) error {
	return failuref(codeNotImplemented, "%s is not implemented yet (owned by %s)", method, milestone)
}
