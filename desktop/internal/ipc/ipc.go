// Package ipc is the Go host's half of the desktop IPC bridge: the NDJSON frame
// transport to the Python worker (`app.ipc_worker`) and the semantics
// `docs/DESKTOP_IPC_PROTOCOL.md` (FROZEN, protocol 1) fixes for it.
//
// It owns framing, request correlation, cancellation, timeouts, size limits, and
// the property that a request reaches exactly one terminal state. It owns no
// business rule: the worker answers with FastAPI's own status and body, and a
// business error crosses as a result frame, never as a protocol error
// (`docs/MYGO_HOST_CONTRACT.md` N7).
//
// One Bridge belongs to one worker generation. That generation's stdout reaching
// EOF fails that generation's requests and nothing else (N5/A11), and a frame
// that arrives for an id the bridge is no longer waiting for is dropped and
// counted rather than reassigned (N6/A4).
package ipc

import (
	"encoding/json"
	"fmt"
	"time"
)

// The numbers of the protocol and of the host contract. They are the ones
// `docs/MYGO_HOST_CONTRACT.md` §3.1 A1-A8 records from the Tauri implementation;
// a change here is a change to the contract, not to this file.
const (
	// ProtocolVersion is the only protocol this host speaks. A `ready` frame
	// naming any other version fails the handshake (A6).
	ProtocolVersion = 1

	// MaxFrameBytes is the per-frame ceiling of the protocol (§3). An outgoing
	// frame above it is refused here, before it reaches the worker: the worker
	// answers an oversized frame by exiting with code 3, which would end every
	// request in flight instead of the one that was too big (A2).
	MaxFrameBytes = 32 << 20

	// MaxUploadBytes bounds a multipart file after base64 decoding (A3). The
	// worker re-checks it; the host refuses first so the failure is a coded
	// error instead of a protocol violation inside the worker.
	MaxUploadBytes = 24 << 20

	// ReadyTimeout is how long a freshly spawned worker may take to report
	// ready before the start is a failure (A6).
	ReadyTimeout = 30 * time.Second

	// DefaultTimeout bounds a call that declared no timeoutMs of its own. It is
	// a fallback, never a route budget: whatever the backend budget is, a client
	// that needs more says so (A7, #149 R-02).
	DefaultTimeout = 60 * time.Second

	// UploadTimeout is the fallback for the one slow route that declares
	// nothing (A7).
	UploadTimeout = 180 * time.Second

	// UploadPath is that route.
	UploadPath = "/api/documents/upload"

	// HealthPath is the internal lifecycle probe. It is deliberately outside
	// /api, so it is the one path the page cannot reach through Send.
	HealthPath = "/health"

	// HealthTimeout is the budget of that probe (A10's counterpart in the Tauri
	// host, lib.rs:2070).
	HealthTimeout = 1500 * time.Millisecond

	// CancelTombstoneLimit bounds the ids whose cancel arrived before their call
	// frame did (A5). It is far above the number of requests in flight at once,
	// so a real pairing is never evicted; an id that never becomes a call is
	// evicted oldest-first, exactly as the worker does it
	// (`CANCELLED_TOMBSTONE_LIMIT` in app/ipc_worker.py).
	CancelTombstoneLimit = 256

	// CancelledStatus is the status the worker answers a cancelled call with.
	// It is a business result, not a protocol error (protocol §4.5).
	CancelledStatus = 499
)

// The failure codes a call can carry. The set is closed: §5.4 of
// `docs/MYGO_HOST_CONTRACT.md` maps every one of them, and `transport.ts`
// branches on IPC_CANCELLED by name. A code is never invented here.
const (
	// CodeInvalidPath: `path` is not an `/api/` path or contains a dot segment.
	CodeInvalidPath = "IPC_INVALID_PATH"
	// CodeInvalidFrame: a frame the host could not decode.
	CodeInvalidFrame = "IPC_INVALID_FRAME"
	// CodeTooLarge: a decoded upload or an encoded frame above its ceiling.
	CodeTooLarge = "IPC_TOO_LARGE"
	// CodeCancelled: the caller withdrew the call.
	CodeCancelled = "IPC_CANCELLED"
	// CodeTimeout: the call outlived its budget.
	CodeTimeout = "IPC_TIMEOUT"
	// CodeInternal: a protocol-layer failure inside the host or the worker.
	CodeInternal = "IPC_INTERNAL"
	// CodeBackendExited: the worker is not running.
	CodeBackendExited = "BACKEND_EXITED"
	// CodeBackendStartFailed: the worker never reported ready.
	CodeBackendStartFailed = "BACKEND_START_FAILED"
)

// Error is a protocol-layer failure: a stable code and a bounded message.
//
// It is not a business error. A 4xx or 5xx from FastAPI crosses as a Result with
// that status and body, so the page's error mapping stays the HTTP one (N7).
type Error struct {
	Code    string
	Message string
}

func (e *Error) Error() string { return e.Code + ": " + e.Message }

// Errorf builds a protocol-layer failure.
func Errorf(code, format string, args ...any) *Error {
	return &Error{Code: code, Message: fmt.Sprintf(format, args...)}
}

// errCancelled is the one terminal state a withdrawal produces. It is shared
// because it never varies and is never mutated.
var errCancelled = &Error{Code: CodeCancelled, Message: "request cancelled"}

// IsCancelled reports whether err is the caller withdrawing the call.
func IsCancelled(err error) bool {
	coded, ok := err.(*Error)
	return ok && coded.Code == CodeCancelled
}

// File is one in-memory file of a multipart request. The bytes travel as base64
// and never as a path, so there is no path traversal and no arbitrary read
// behind this type (protocol §7).
type File struct {
	Name        string  `json:"name"`
	ContentType *string `json:"contentType,omitempty"`
	Base64      string  `json:"base64"`
}

// Form is the multipart body of a Request.
type Form struct {
	Fields map[string]string `json:"fields,omitempty"`
	File   *File             `json:"file,omitempty"`
}

// Request is one business request on its way to the worker.
//
// JSON is already encoded: the bridge moves bytes and never re-encodes a body,
// so a field the host does not understand crosses unchanged.
type Request struct {
	Method    string
	Path      string
	Query     map[string]string
	JSON      json.RawMessage
	Form      *Form
	TimeoutMS *uint64
}

// Result is the worker's answer: FastAPI's real status and body, passed through.
//
// It is not the frame: `frame.go` owns the wire form, in both directions.
type Result struct {
	// Status is the HTTP status. CancelledStatus marks a withdrawn call.
	Status int
	// ContentType is the response's content type.
	ContentType string
	// Body is the response body: UTF-8 text, or base64 when Encoding says so.
	Body string
	// Encoding is "base64" when Body is not UTF-8 text, and empty otherwise.
	Encoding string
}

// ValidatePath is the host's own copy of the path rule (A1). The worker checks
// it again; neither check is redundant, because a host that relied on the worker
// would let a rendered process ask the worker to leave the API namespace.
//
// A literal prefix is not enough: `/api/../health` satisfies it but normalises to
// `/health` inside the ASGI transport.
func ValidatePath(path string) error {
	for _, segment := range splitPath(path) {
		if segment == "." || segment == ".." {
			return Errorf(CodeInvalidPath,
				"path must start with /api/ and contain no dot segments")
		}
	}
	if len(path) < 5 || path[:5] != "/api/" {
		return Errorf(CodeInvalidPath,
			"path must start with /api/ and contain no dot segments")
	}
	return nil
}

// splitPath splits on '/' without the allocation a regexp or path.Clean would
// need, and without normalising: the dot segments have to be *seen*.
func splitPath(path string) []string {
	segments := make([]string, 0, 8)
	start := 0
	for i := 0; i < len(path); i++ {
		if path[i] != '/' {
			continue
		}
		segments = append(segments, path[start:i])
		start = i + 1
	}
	return append(segments, path[start:])
}

// EffectiveTimeout is the budget a call runs under (A7): the caller's own
// override wins, then the upload route's fallback, then the default. The
// resolved value is what the frame carries to the worker, so both sides give up
// at the same moment.
func EffectiveTimeout(req Request) time.Duration {
	if req.TimeoutMS != nil {
		ms := *req.TimeoutMS
		if ms < 1 {
			ms = 1
		}
		return time.Duration(ms) * time.Millisecond
	}
	if equalFold(req.Method, "POST") && req.Path == UploadPath {
		return UploadTimeout
	}
	return DefaultTimeout
}

// equalFold compares ASCII letters case-insensitively: `method` is a fixed
// small token, not user text.
func equalFold(a, b string) bool {
	if len(a) != len(b) {
		return false
	}
	for i := 0; i < len(a); i++ {
		ca, cb := a[i], b[i]
		if 'a' <= ca && ca <= 'z' {
			ca -= 'a' - 'A'
		}
		if 'a' <= cb && cb <= 'z' {
			cb -= 'a' - 'A'
		}
		if ca != cb {
			return false
		}
	}
	return true
}
