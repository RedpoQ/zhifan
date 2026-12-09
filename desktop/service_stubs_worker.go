package main

import (
	"context"
	"encoding/json"
	"errors"
	"sync/atomic"

	"github.com/RedpoQ/zhifan/desktop/internal/ipc"
	"github.com/RedpoQ/zhifan/desktop/internal/worker"
)

// The business IPC transport and the backend process lifecycle.
//
// M2 owns the transport: `ipc_send` and `ipc_cancel` are real here, and the
// semantics behind them are in `internal/ipc` (framing, correlation, cancel,
// timeout, one terminal state, 32 MiB frames, one bridge per worker generation)
// and `internal/worker` (spawn, stop, one session per generation).
//
// M3 owns the lifecycle: `start_backend` starts a session and installs it with
// `installWorkerSession`, `stop_backend` stops it, and the status and health
// commands report on it. Until a session is installed every call answers
// `BACKEND_EXITED`, which is the same answer the Tauri host gave with no child —
// a missing worker, not a failed one.

// workerSession is the worker generation the page's calls go to.
var workerSession atomic.Pointer[worker.Session]

// installWorkerSession publishes a started generation, and a nil session means
// there is none now.
//
// Owner: M3's `start_backend` and `stop_backend`. It is the one seam the
// transport needs from the lifecycle, so the two milestones meet here and
// nowhere else.
func installWorkerSession(session *worker.Session) {
	workerSession.Store(session)
}

// IpcSend sends one business request through the shell.
//
// The failure codes are the closed set `docs/MYGO_HOST_CONTRACT.md` §5.4 names:
// the six protocol codes plus `BACKEND_EXITED` and `BACKEND_START_FAILED`. A
// business failure is not one of them — a 4xx or 5xx from the worker arrives as
// an `IpcResult` carrying that status and body, so the page keeps mapping errors
// the HTTP way (N7).
func (DesktopService) IpcSend(ctx context.Context, id string, request IpcRequestPayload) (IpcResult, error) {
	session := workerSession.Load()
	if session == nil {
		return IpcResult{}, failuref(ipc.CodeBackendExited, "backend worker is not running")
	}
	req, err := ipcRequest(request)
	if err != nil {
		return IpcResult{}, err
	}
	result, err := session.Send(ctx, id, req)
	if err != nil {
		return IpcResult{}, ipcFailure(err)
	}
	return ipcResult(result), nil
}

// IpcCancel cancels the request whose correlation id is `id`.
//
// It never fails, as the Tauri command never did (`lib.rs:2698-2701`): an id
// nobody is waiting for is remembered against a call that has not arrived yet, not
// reported (`docs/MYGO_HOST_CONTRACT.md` A5). The page's abort path calls this
// with no way to handle a failure.
func (DesktopService) IpcCancel(ctx context.Context, id string) error {
	if session := workerSession.Load(); session != nil {
		session.Cancel(id)
	}
	return nil
}

// ipcRequest adapts the bound payload to the transport's own request.
//
// The body is re-encoded once, here, and never again: the bridge moves bytes, so
// a field this host does not understand still reaches the worker unchanged.
func ipcRequest(request IpcRequestPayload) (ipc.Request, error) {
	req := ipc.Request{
		Method: string(request.Method),
		Path:   request.Path,
		Query:  request.Query,
	}
	if request.JSON != nil {
		body, err := json.Marshal(request.JSON)
		if err != nil {
			return ipc.Request{}, failuref(ipc.CodeInternal, "request body cannot be encoded")
		}
		req.JSON = body
	}
	if form := request.Form; form != nil {
		req.Form = &ipc.Form{Fields: form.Fields}
		if file := form.File; file != nil {
			adapted := &ipc.File{Name: file.Name, Base64: file.Base64}
			// An empty content type means the page sent none, and the worker's
			// own default is what should apply (`application/octet-stream`).
			if file.ContentType != "" {
				contentType := file.ContentType
				adapted.ContentType = &contentType
			}
			req.Form.File = adapted
		}
	}
	if request.TimeoutMs != nil {
		// The protocol carries an unsigned budget; 0 is not a budget, so the
		// smallest resolvable one is what a non-positive override means.
		ms := *request.TimeoutMs
		if ms < 1 {
			ms = 1
		}
		resolved := uint64(ms)
		req.TimeoutMS = &resolved
	}
	return req, nil
}

// ipcResult adapts the transport's result to the bound one.
func ipcResult(result ipc.Result) IpcResult {
	adapted := IpcResult{
		Status:      result.Status,
		ContentType: result.ContentType,
		Body:        result.Body,
	}
	if result.Encoding == string(IpcBodyEncodingBase64) {
		encoding := IpcBodyEncodingBase64
		adapted.Encoding = &encoding
	}
	return adapted
}

// ipcFailure turns a transport failure into the coded failure the page parses.
//
// `frontend/src/lib/desktop-client/index.ts` splits `<CODE>: <message>` back into
// `{ code, message }`, so a coded failure keeps its code and anything else becomes
// `IPC_INTERNAL` rather than an invented one.
func ipcFailure(err error) error {
	var coded *ipc.Error
	if errors.As(err, &coded) {
		return failuref(coded.Code, "%s", coded.Message)
	}
	return failuref(ipc.CodeInternal, "%s", err.Error())
}

// The four lifecycle commands are `backend.go`'s: the manager owns the worker
// generation, and these methods only adapt it to the bound surface. They live
// here rather than in the stub file so a caller reading the service finds the
// whole bound surface in one shape.

// StartBackend starts the backend process and answers what it did.
func (DesktopService) StartBackend(ctx context.Context) (string, error) {
	return manager.Start(ctx)
}

// StopBackend stops the backend process and answers what it did.
func (DesktopService) StopBackend(ctx context.Context) (string, error) {
	return manager.Stop(ctx)
}

// GetBackendStatus reports the backend process snapshot.
func (DesktopService) GetBackendStatus(ctx context.Context) (BackendStatus, error) {
	return manager.Snapshot(ctx), nil
}

// CheckBackendHealth reports whether the worker is this app's backend (A10).
// The page passes a port it read from `get_backend_status`; the desktop path
// speaks IPC, not TCP, so the argument is accepted and ignored (D2).
func (DesktopService) CheckBackendHealth(ctx context.Context, _ int) (bool, error) {
	return manager.Health(ctx), nil
}
