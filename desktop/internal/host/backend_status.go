package host

// The D-class fields of `get_backend_status`
// (`docs/MYGO_HOST_CONTRACT.md` §3.4 D1, §5.3).
//
// `port`, `port_in_use`, `command`, `cwd` and `last_health_error` describe a world
// the IPC shell no longer has: there is no TCP port to report, and the diagnostic
// detail of a spawn belongs to the in-memory ring, not to the status snapshot. D1
// therefore accepts the **key** and refuses the **semantics** — but only the
// semantics: `frontend/src/lib/desktop-api.ts` declares all five fields and
// `LocalServiceDiagnostics.tsx` reads them, so a snapshot that dropped a key would
// break a published page.
//
// The values are fixed here, once, so two call sites cannot answer one snapshot
// differently.

// DefaultBackendPort is the fixed value of `port`.
//
// It is the number the Tauri shell reported for the whole of its life
// (`lib.rs:2771`), it is what the settings page shows, and IPC mode has no other
// value to put there. A real port would be a claim the shell cannot verify.
const DefaultBackendPort = 8010

// HealthCheckFailedMessage is the fixed value of `last_health_error` when a child
// exists and does not answer: the same sentence the Tauri shell reported, so a
// support answer quoting it still matches.
const HealthCheckFailedMessage = "backend IPC health check failed"

// StatusCompat is the D-class part of a backend status snapshot.
//
// Its JSON names are the ones `docs/MYGO_HOST_CONTRACT.md` §5.3 fixes (snake_case,
// exactly as `desktop-api.ts` declares them), so a backend owner maps these five
// values onto `BackendStatus` field for field.
type StatusCompat struct {
	// Port is [DefaultBackendPort]: reported for field compatibility only.
	Port int `json:"port"`
	// PortInUse is the contract's own definition, `port_in_use` = healthy.
	PortInUse bool `json:"port_in_use"`
	// LastHealthError is set when a child exists and is not healthy.
	LastHealthError *string `json:"last_health_error"`
	// Command and Cwd are nil: D1 does not implement their semantics, and a nil
	// reports "unknown" where a path would put local filesystem detail into the UI.
	Command *string `json:"command"`
	Cwd     *string `json:"cwd"`
}

// CompatFor is the D-class part of one backend status snapshot.
//
// `healthy` is whether the worker answered its health check; `hasChild` is whether
// the shell owns a worker process.
func CompatFor(healthy, hasChild bool) StatusCompat {
	compat := StatusCompat{Port: DefaultBackendPort, PortInUse: healthy}
	if hasChild && !healthy {
		message := HealthCheckFailedMessage
		compat.LastHealthError = &message
	}
	return compat
}
