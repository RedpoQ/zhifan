package main

// The wire types of the desktop bindings. Every type here mirrors one exported
// interface of `frontend/src/lib/desktop-api.ts`: same JSON field names, same
// optionality, same nullability. `docs/DESKTOP_IPC_PROTOCOL.md` is the protocol
// owner; this file only carries its shapes across the MyGo bridge.
//
// The generator (`mygo generate`, see scripts/generate-bindings.sh) turns these
// into `frontend/src/lib/desktop-client/mygo.ts`.

// IpcMethod is the HTTP method of one business request.
type IpcMethod string

const (
	IpcMethodGet    IpcMethod = "GET"
	IpcMethodPost   IpcMethod = "POST"
	IpcMethodPut    IpcMethod = "PUT"
	IpcMethodPatch  IpcMethod = "PATCH"
	IpcMethodDelete IpcMethod = "DELETE"
)

// IpcBodyEncoding marks `IpcResult.Body` as base64 instead of text.
type IpcBodyEncoding string

const (
	IpcBodyEncodingBase64 IpcBodyEncoding = "base64"
)

// IpcFilePayload is one in-memory file of a multipart request.
type IpcFilePayload struct {
	Name        string `json:"name"`
	ContentType string `json:"contentType"`
	Base64      string `json:"base64"`
}

// IpcFormPayload is the multipart body of an `IpcRequestPayload`.
type IpcFormPayload struct {
	Fields map[string]string `json:"fields,omitempty"`
	File   *IpcFilePayload   `json:"file,omitempty"`
}

// IpcRequestPayload is one business request the page asks the shell to send.
type IpcRequestPayload struct {
	Method    IpcMethod         `json:"method"`
	Path      string            `json:"path"`
	Query     map[string]string `json:"query,omitempty"`
	JSON      any               `json:"json,omitempty"`
	Form      *IpcFormPayload   `json:"form,omitempty"`
	TimeoutMs *int              `json:"timeoutMs,omitempty"`
}

// IpcResult is the shell's answer to one `IpcRequestPayload`.
type IpcResult struct {
	Status      int              `json:"status"`
	ContentType string           `json:"contentType"`
	Body        string           `json:"body"`
	Encoding    *IpcBodyEncoding `json:"encoding,omitempty"`
}

// BackendStatusPhase is the lifecycle stage of the backend process.
type BackendStatusPhase string

const (
	BackendStatusRunning  BackendStatusPhase = "running"
	BackendStatusStarting BackendStatusPhase = "starting"
	BackendStatusStopped  BackendStatusPhase = "stopped"
	BackendStatusError    BackendStatusPhase = "error"
)

// BackendStatus is the snapshot `get_backend_status` answers with.
type BackendStatus struct {
	Running             bool               `json:"running"`
	Healthy             bool               `json:"healthy"`
	HasChild            bool               `json:"has_child"`
	ControlledByDesktop bool               `json:"controlled_by_desktop"`
	Port                int                `json:"port"`
	PortInUse           bool               `json:"port_in_use"`
	Status              BackendStatusPhase `json:"status"`
	Message             *string            `json:"message"`
	RecentLogs          []string           `json:"recent_logs"`
	LastError           *string            `json:"last_error"`
	LastHealthError     *string            `json:"last_health_error"`
	LastExitCode        *int               `json:"last_exit_code"`
	Command             *string            `json:"command"`
	Cwd                 *string            `json:"cwd"`
}

// DiagnosticLogFile is one persisted diagnostic file.
type DiagnosticLogFile struct {
	Name  string `json:"name"`
	Bytes int    `json:"bytes"`
}

// DiagnosticLogInfo is the read-only view of the diagnostic log lifecycle.
type DiagnosticLogInfo struct {
	Directory       string              `json:"directory"`
	FileName        string              `json:"file_name"`
	MaxFileBytes    int                 `json:"max_file_bytes"`
	MaxRotatedFiles int                 `json:"max_rotated_files"`
	MaxTotalBytes   int                 `json:"max_total_bytes"`
	Files           []DiagnosticLogFile `json:"files"`
	TotalBytes      int                 `json:"total_bytes"`
}

// GeneratedHtmlPreview is one generated HTML document the shell wrote and
// handed to the OS.
type GeneratedHtmlPreview struct {
	FileName string `json:"fileName"`
	Bytes    int    `json:"bytes"`
}
