package main

import (
	"context"
	"encoding/json"
	"errors"
	"os"
	"path/filepath"
	"strconv"
	"strings"
	"sync"
	"sync/atomic"
	"time"

	"github.com/RedpoQ/zhifan/desktop/internal/host"
	"github.com/RedpoQ/zhifan/desktop/internal/ipc"
	"github.com/RedpoQ/zhifan/desktop/internal/proctree"
	"github.com/RedpoQ/zhifan/desktop/internal/worker"
)

// The backend process lifecycle: start, stop, status and health.
//
// The host owns one worker generation at a time (A11). Starting publishes the
// new generation through `installWorkerSession`, which is the only seam the
// transport sees; stopping clears it, so a call after a stop answers
// `BACKEND_EXITED` rather than waiting on a process that is gone.
//
// The worker runs inside a platform process tree (A9): a build whose platform
// cannot contain it refuses to start rather than leaking a Python process whose
// own children — DSH, Node — would outlive the app.
const (
	// envBackendDir names the directory `app.ipc_worker` is importable from.
	envBackendDir = "ZHIFAN_BACKEND_DIR"
	// envPython names the interpreter, for a machine whose Python is not the
	// backend's own virtual environment.
	envPython = "ZHIFAN_PYTHON"
	// healthTimeout bounds the identity probe. It is not a business call.
	healthTimeout = 5 * time.Second
	// startBudget bounds the ready handshake included in a start.
	startBudget = 30 * time.Second
)

// backendManager is the process owner behind the four lifecycle commands.
type backendManager struct {
	// startWait is closed when the in-flight start publishes or fails; a second
	// caller waits on it instead of spawning a generation of its own.
	startWait chan struct{}
	// startCancel aborts the in-flight start. `Stop` calls it, because the exit
	// callback runs while a start may still be waiting for the ready handshake:
	// the session is not published yet, so stopping only the published session
	// left the spawned worker behind on POSIX (no job object to reap it).
	startCancel context.CancelFunc
	mu          sync.Mutex
	session     *worker.Session
	starting    bool
	lastErr     *string
	exitCode    *int
	lastLogs    []string
	// healthProbe sends one identity probe. Nil in production, where the probe
	// goes over the session's bridge; a test replaces it to hold two probes in
	// flight and observe the ids they carry without spawning a worker.
	healthProbe func(context.Context, string, time.Duration) (ipc.Result, error)
}

// manager is this process's backend owner.
var manager = &backendManager{}

// healthProbeSeq numbers the internal identity probes: two concurrent status
// reads each send their own probe, and the bridge refuses a correlation id that
// is still pending. A per-call id keeps them distinct without serializing.
var healthProbeSeq atomic.Uint64

// nextHealthProbeID names one identity probe.
func nextHealthProbeID() string {
	return "health-probe-" + strconv.FormatUint(healthProbeSeq.Add(1), 10)
}

// Resolve answers the launch facts the worker needs, or a coded failure naming
// what is missing. Nothing is created here: a missing backend directory or
// interpreter is a failure of the environment, not a reason to make one.
func (m *backendManager) resolve() (worker.Spec, error) {
	backend := strings.TrimSpace(os.Getenv(envBackendDir))
	if backend == "" {
		found, err := findBackendDir()
		if err != nil {
			return worker.Spec{}, err
		}
		backend = found
	}
	absolute, err := filepath.Abs(backend)
	if err != nil {
		return worker.Spec{}, failuref(ipc.CodeBackendStartFailed, "backend directory is not usable")
	}
	if _, statErr := os.Stat(filepath.Join(absolute, "app", "ipc_worker.py")); statErr != nil {
		return worker.Spec{}, failuref(ipc.CodeBackendStartFailed, "%s",
			"backend directory does not contain app/ipc_worker.py: "+absolute)
	}
	spec := worker.Spec{
		Python:  strings.TrimSpace(os.Getenv(envPython)),
		Backend: absolute,
		// The data root is the backend's own decision (`database.py`): the host
		// passes nothing, so a desktop start never invents a second database.
		Stderr: logWriter{},
	}
	return spec, nil
}

// findBackendDir looks beside the executable and around the working directory.
//
// The repository layout is `<repo>/backend` next to `<repo>/desktop`, and a
// packaged build ships the backend among its resources, so both are checked
// before failing.
func findBackendDir() (string, error) {
	var roots []string
	if exe, err := os.Executable(); err == nil {
		roots = append(roots, filepath.Dir(exe))
	}
	if cwd, err := os.Getwd(); err == nil {
		roots = append(roots, cwd)
	}
	if resources, err := appPath("resources"); err == nil {
		roots = append(roots, resources)
	}
	for _, root := range roots {
		for _, candidate := range []string{
			filepath.Join(root, "backend"),
			filepath.Join(root, "..", "backend"),
			filepath.Join(root, "..", "..", "backend"),
		} {
			if _, err := os.Stat(filepath.Join(candidate, "app", "ipc_worker.py")); err == nil {
				return candidate, nil
			}
		}
	}
	return "", failuref(ipc.CodeBackendStartFailed,
		"backend directory not found: set "+envBackendDir)
}

// Start launches one worker generation and publishes it.
func (m *backendManager) Start(ctx context.Context) (string, error) {
	m.mu.Lock()
	// Single flight: the release build's autostart and the page's own
	// `StartBackend` can arrive together, and two generations would leave the
	// loser unowned. A second caller waits for the first to publish and then
	// answers from that state.
	for m.starting && m.startWait != nil {
		wait := m.startWait
		m.mu.Unlock()
		select {
		case <-wait:
			m.mu.Lock()
		case <-ctx.Done():
			return "", failuref(ipc.CodeBackendStartFailed, "启动已取消")
		}
	}
	if m.session != nil {
		running := m.session
		select {
		case <-running.Done():
			// The process is gone but its slot is not. `Snapshot` already reports
			// this session as absent (`has_child=false`), so answering "已在运行"
			// here made the two views disagree and left the page's retry unable
			// to recover a exited worker (found on a real machine by
			// `acceptance-backend-start-after-exit`).
			m.session = nil
			m.mu.Unlock()
			installWorkerSession(nil)
			m.mu.Lock()
		default:
			m.mu.Unlock()
			return "后端已在运行（pid " + itoa(running.PID()) + "）", nil
		}
	}
	startCtx, cancelStart := context.WithCancel(ctx)
	m.starting = true
	m.startWait = make(chan struct{})
	m.startCancel = cancelStart
	m.mu.Unlock()

	// This start owns exactly the wait and cancel it created: a later start may
	// already have replaced them (after a Stop aborted this one), and clearing
	// theirs would leave that start uncancellable.
	ownWait := m.startWait
	defer func() {
		cancelStart()
		m.mu.Lock()
		if m.startWait == ownWait {
			m.starting = false
			m.startWait = nil
			m.startCancel = nil
		}
		close(ownWait)
		m.mu.Unlock()
	}()

	spec, err := m.resolve()
	if err != nil {
		m.recordFailure(err)
		return "", err
	}

	done := make(chan startResult, 1)
	go func() {
		session, startErr := worker.Start(worker.TreeSpawner{}, spec)
		done <- startResult{session: session, err: startErr}
	}()

	select {
	case result := <-done:
		if result.err != nil {
			m.recordFailure(result.err)
			return "", failuref(ipc.CodeBackendStartFailed, "%s", "后端启动失败："+result.err.Error())
		}
		m.mu.Lock()
		m.session = result.session
		m.lastErr = nil
		m.exitCode = nil
		m.mu.Unlock()
		installWorkerSession(result.session)
		return "后端已启动（pid " + itoa(result.session.PID()) + "）", nil
	case <-time.After(startBudget):
		stopLateStart(done)
		m.recordFailure(errors.New("ready handshake did not arrive in " + startBudget.String()))
		return "", failuref(ipc.CodeBackendStartFailed, "%s", "后端在 "+startBudget.String()+" 内没有就绪")
	case <-startCtx.Done():
		stopLateStart(done)
		return "", failuref(ipc.CodeBackendStartFailed, "启动已取消")
	}
}

// startResult is one worker.Start outcome, read by the caller that asked and by
// [stopLateStart] when it arrives after the caller gave up.
type startResult struct {
	session *worker.Session
	err     error
}

// Stop converges the worker and clears the generation.
func (m *backendManager) Stop(ctx context.Context) (string, error) {
	// A start may still be waiting for its ready handshake. Its session is not
	// published yet, so it has to be aborted and awaited here; otherwise the
	// worker it spawned outlives the host that asked for it.
	m.cancelStartInFlight()
	m.mu.Lock()
	session := m.session
	m.session = nil
	m.mu.Unlock()
	installWorkerSession(nil)
	if session == nil {
		return "后端未在运行", nil
	}
	if err := session.Stop(); err != nil {
		// A worker that would not converge is killed by the session; the caller
		// still sees a stopped backend, and the reason stays on record.
		message := err.Error()
		m.mu.Lock()
		m.lastErr = &message
		m.mu.Unlock()
	}
	return "后端已停止", nil
}

// Snapshot answers the status the startup gate and the settings page read.
//
// The D-class keys (`port`, `port_in_use`, `command`, `cwd`, `last_health_error`)
// keep their keys with fixed values, because the page reads them
// (`docs/MYGO_HOST_CONTRACT.md` §3.4 D1). `healthy` is the identity probe, not
// "a process exists".
func (m *backendManager) Snapshot(ctx context.Context) BackendStatus {
	m.mu.Lock()
	session := m.session
	starting := m.starting
	lastErr := m.lastErr
	exitCode := m.exitCode
	logs := append([]string(nil), m.lastLogs...)
	m.mu.Unlock()

	status := BackendStatus{
		RecentLogs:          logs,
		LastError:           lastErr,
		LastExitCode:        exitCode,
		ControlledByDesktop: true,
	}
	hasChild := session != nil
	healthy := false
	if session != nil {
		select {
		case <-session.Done():
			hasChild = false
		default:
			healthy = m.health(ctx)
		}
	}
	compat := host.CompatFor(healthy, hasChild)
	status.Port = compat.Port
	status.PortInUse = compat.PortInUse
	status.LastHealthError = compat.LastHealthError
	status.HasChild = hasChild
	status.Running = hasChild && healthy
	status.Healthy = healthy
	switch {
	case healthy:
		status.Status = BackendStatusRunning
		message := "后端服务运行中"
		status.Message = &message
	case hasChild || starting:
		status.Status = BackendStatusStarting
		message := "后端正在启动"
		status.Message = &message
	case lastErr != nil:
		status.Status = BackendStatusError
		status.Message = lastErr
	default:
		status.Status = BackendStatusStopped
		message := "后端未运行"
		status.Message = &message
	}
	return status
}

// Health answers whether the worker is a Zhifan backend, not merely a process.
//
// A10: the reply must say `status=ok` and `service=zhifan-backend`; anything
// else listening on the same pipe is not this backend.
func (m *backendManager) Health(ctx context.Context) bool { return m.health(ctx) }

func (m *backendManager) health(ctx context.Context) bool {
	m.mu.Lock()
	session := m.session
	send := m.healthProbe
	m.mu.Unlock()
	if send == nil {
		if session == nil {
			return false
		}
		// The identity probe is the one call outside `/api/`; the bridge owns it, so
		// the path rule stays single-valued (A1) instead of growing an exception in
		// every caller.
		send = func(ctx context.Context, id string, budget time.Duration) (ipc.Result, error) {
			return session.Bridge().SendHealth(ctx, id, budget)
		}
	}
	probeCtx, cancel := context.WithTimeout(ctx, healthTimeout)
	defer cancel()
	result, err := send(probeCtx, nextHealthProbeID(), healthTimeout)
	if err != nil || result.Status != 200 {
		return false
	}
	var body struct {
		Status  string `json:"status"`
		Service string `json:"service"`
	}
	if err := json.Unmarshal([]byte(result.Body), &body); err != nil {
		return false
	}
	return body.Status == "ok" && body.Service == "zhifan-backend"
}

func (m *backendManager) recordFailure(err error) {
	message := err.Error()
	m.mu.Lock()
	m.lastErr = &message
	m.mu.Unlock()
}

// logWriter keeps the tail of the worker's stderr for the settings page and
// forwards it to the process log, so a failed start is visible without a debugger.
type logWriter struct{}

func (logWriter) Write(p []byte) (int, error) {
	line := strings.TrimRight(string(p), "\n")
	if line != "" {
		manager.rememberLog(line)
	}
	return os.Stderr.Write(p)
}

// rememberLog keeps at most 12 recent lines: the ring the status command reports.
//
// The lines come from a Python process on a console whose encoding is not always
// UTF-8, so a line can hold bytes Go cannot encode: without the repair below the
// whole `get_backend_status` reply fails to serialize, which is how a status call
// turned into a desktop-internal error on the first real Windows run.
func (m *backendManager) rememberLog(line string) {
	line = strings.ToValidUTF8(line, "\uFFFD")
	m.mu.Lock()
	defer m.mu.Unlock()
	m.lastLogs = append(m.lastLogs, line)
	if len(m.lastLogs) > 12 {
		m.lastLogs = m.lastLogs[len(m.lastLogs)-12:]
	}
}

// appPath resolves a MyGo well-known directory, so the resource and log paths
// come from the framework rather than from per-platform code here.
func appPath(name string) (string, error) {
	switch name {
	case "resources":
		return resourceDir()
	}
	return "", errors.New("unknown path: " + name)
}

// resourceDir answers the directory the app's shipped files live in.
func resourceDir() (string, error) {
	exe, err := os.Executable()
	if err != nil {
		return "", err
	}
	return filepath.Join(filepath.Dir(exe), "resources"), nil
}

// itoa formats a worker pid for the lifecycle messages above.
func itoa(value int) string {
	if value == 0 {
		return "0"
	}
	var digits []byte
	for value > 0 {
		digits = append([]byte{byte('0' + value%10)}, digits...)
		value /= 10
	}
	return string(digits)
}

// stopLateStart converges a start whose caller already answered.
//
// The spawn runs in its own goroutine because it can outlive the request that
// asked for it: without this, an answer of "启动已取消" or a timeout would leave a
// worker nobody holds, which is a python process the user has to find and kill.
func stopLateStart(done <-chan startResult) {
	result := <-done
	if result.err == nil && result.session != nil {
		_ = result.session.Stop()
	}
}

// cancelStartInFlight aborts a start that has not published yet and waits for it
// to converge, because the worker it spawned is not in `m.session` and would
// otherwise survive the host.
func (m *backendManager) cancelStartInFlight() {
	m.mu.Lock()
	cancel := m.startCancel
	wait := m.startWait
	starting := m.starting
	m.mu.Unlock()
	if !starting || cancel == nil {
		return
	}
	cancel()
	if wait != nil {
		select {
		case <-wait:
		case <-time.After(proctree.HostExitWindow):
		}
	}
}
