package main

import (
	"context"
	"encoding/json"
	"os"
	"os/exec"
	"path/filepath"
	"runtime"
	"strconv"
	"strings"
	"sync"
	"syscall"
	"testing"
	"time"
	"unicode/utf8"

	"github.com/RedpoQ/zhifan/desktop/internal/worker"

	"github.com/RedpoQ/zhifan/desktop/internal/ipc"
)

// These tests drive the real lifecycle against the real Python worker on this
// machine. They are the L2 evidence for M3: the bound surface the page calls
// (`StartBackend`, `IpcSend`, `GetBackendStatus`, `StopBackend`) is exercised
// through the same manager the app uses, so a passing run means the desktop
// host can actually reach the business backend.
//
// They are skipped where the environment has no interpreter to run the worker:
// a machine without the backend's virtual environment is not a failing host.

// testSpec answers the launch facts, or skips the test with the reason.
func testSpec(t *testing.T) (backend, python string) {
	t.Helper()
	backend = filepath.Join(repoRoot(t), "backend")
	entry := filepath.Join(backend, "app", "ipc_worker.py")
	if _, err := os.Stat(entry); err != nil {
		t.Skipf("no backend at %s: %v", entry, err)
	}
	candidates := []string{
		filepath.Join(backend, ".venv", "bin", "python"),
		filepath.Join(backend, ".venv", "Scripts", "python.exe"),
	}
	for _, candidate := range candidates {
		if info, err := os.Stat(candidate); err == nil && !info.IsDir() {
			return backend, candidate
		}
	}
	if path, err := exec.LookPath("python3"); err == nil {
		return backend, path
	}
	t.Skip("no python interpreter for the worker")
	return "", ""
}

// homeDir answers the user's home directory, or the working directory.
func homeDir(t *testing.T) string {
	t.Helper()
	if home, err := os.UserHomeDir(); err == nil {
		return home
	}
	dir, err := os.Getwd()
	if err != nil {
		t.Fatalf("getwd: %v", err)
	}
	return dir
}

// repoRoot walks up from the test's working directory to the checkout root.
func repoRoot(t *testing.T) string {
	t.Helper()
	dir, err := os.Getwd()
	if err != nil {
		t.Fatalf("getwd: %v", err)
	}
	for {
		if _, statErr := os.Stat(filepath.Join(dir, "backend", "app", "ipc_worker.py")); statErr == nil {
			return dir
		}
		parent := filepath.Dir(dir)
		if parent == dir {
			t.Fatalf("no checkout root above %s", dir)
		}
		dir = parent
	}
}

// isolate points the manager at a throwaway data root, so the run never writes
// the checkout's `data/` and never reads a developer's own database.
func isolate(t *testing.T, backend, python string) {
	t.Helper()
	t.Setenv(envBackendDir, backend)
	t.Setenv(envPython, python)
	// The data root's parent is scanned by the backend's empty-database guard,
	// which refuses a directory with more entries than it will inspect: a
	// fresh directory under the home cache keeps that scan small, while
	// t.TempDir() under /tmp would trip it.
	cache := filepath.Join(homeDir(t), ".cache", "zf-desktop-tests")
	if err := os.MkdirAll(cache, 0o700); err != nil {
		t.Fatalf("data root parent: %v", err)
	}
	data, err := os.MkdirTemp(cache, "run-")
	if err != nil {
		t.Fatalf("data root: %v", err)
	}
	t.Setenv("ZHIFAN_IPC_DATA_DIR", data)
	manager = &backendManager{}
	t.Cleanup(func() {
		_, _ = manager.Stop(context.Background())
		manager = &backendManager{}
		installWorkerSession(nil)
	})
}

// TestBackendLifecycleReachesTheRealWorker starts the worker, checks the identity
// probe, sends one business read through the bound surface, and stops it.
func TestBackendLifecycleReachesTheRealWorker(t *testing.T) {
	backend, python := testSpec(t)
	isolate(t, backend, python)

	ctx, cancel := context.WithTimeout(context.Background(), 90*time.Second)
	defer cancel()

	message, err := manager.Start(ctx)
	if err != nil {
		t.Fatalf("Start: %v", err)
	}
	if !strings.Contains(message, "pid") {
		t.Fatalf("Start message = %q, want the worker pid", message)
	}
	if session := workerSession.Load(); session == nil {
		t.Fatal("Start published no session: the page's calls would answer BACKEND_EXITED")
	}

	status := manager.Snapshot(ctx)
	if !status.Healthy || !status.Running {
		t.Fatalf("status after start = %+v, want a healthy running backend", status)
	}
	if status.Port != 8010 || status.LastHealthError != nil {
		t.Fatalf("D-class keys drifted: %+v", status)
	}

	// The business path: one GET through the same adapter the page triggers.
	service := DesktopService{}
	result, err := service.IpcSend(ctx, "documents", IpcRequestPayload{Method: "GET", Path: "/api/documents"})
	if err != nil {
		t.Fatalf("IpcSend: %v", err)
	}
	if result.Status != 200 || !strings.Contains(result.Body, "[") {
		t.Fatalf("IpcSend = %+v, want a 200 JSON list", result)
	}

	// A second generation replaces the first, and the old one is really gone.
	first := workerSession.Load().PID()
	if _, err := manager.Stop(ctx); err != nil {
		t.Fatalf("Stop: %v", err)
	}
	if workerSession.Load() != nil {
		t.Fatal("Stop left a session installed")
	}
	if status := manager.Snapshot(ctx); status.Healthy || status.HasChild {
		t.Fatalf("status after stop = %+v, want no child", status)
	}
	if Alive(first) {
		t.Fatalf("worker %d survived Stop", first)
	}

	if _, err := service.IpcSend(ctx, "after-stop", IpcRequestPayload{Method: "GET", Path: "/api/documents"}); err == nil {
		t.Fatal("IpcSend after Stop succeeded, want BACKEND_EXITED")
	} else if !strings.Contains(err.Error(), ipc.CodeBackendExited) {
		t.Fatalf("IpcSend after Stop error = %v, want %s", err, ipc.CodeBackendExited)
	}
}

// TestStartRefusesWithoutABackend checks the fail-closed path: a launch that
// cannot find the backend reports BACKEND_START_FAILED and starts nothing.
func TestStartRefusesWithoutABackend(t *testing.T) {
	manager = &backendManager{}
	t.Setenv(envBackendDir, t.TempDir())
	t.Setenv(envPython, "python3")
	t.Cleanup(func() { manager = &backendManager{} })

	_, err := manager.Start(context.Background())
	if err == nil {
		t.Fatal("Start succeeded without app/ipc_worker.py")
	}
	if !strings.Contains(err.Error(), ipc.CodeBackendStartFailed) {
		t.Fatalf("err = %v, want %s", err, ipc.CodeBackendStartFailed)
	}
	if workerSession.Load() != nil {
		t.Fatal("a failed start published a session")
	}
}

// TestStopWithoutAWorkerIsQuiet checks the idempotent path the page can hit twice.
func TestStopWithoutAWorkerIsQuiet(t *testing.T) {
	manager = &backendManager{}
	t.Cleanup(func() { manager = &backendManager{} })
	message, err := manager.Stop(context.Background())
	if err != nil || !strings.Contains(message, "未在运行") {
		t.Fatalf("Stop = (%q, %v), want a quiet success", message, err)
	}
}

// TestHealthProbeIDsAreUnique pins the correlation id the identity probe sends:
// a fixed id makes the bridge refuse the second concurrent probe, which the
// settings page then reads as a health failure.
func TestHealthProbeIDsAreUnique(t *testing.T) {
	const probes = 64
	ids := make(chan string, probes)
	var wg sync.WaitGroup
	for i := 0; i < probes; i++ {
		wg.Add(1)
		go func() {
			defer wg.Done()
			ids <- nextHealthProbeID()
		}()
	}
	wg.Wait()
	close(ids)
	seen := make(map[string]bool, probes)
	for id := range ids {
		if seen[id] {
			t.Fatalf("health probe id %q was handed out twice", id)
		}
		seen[id] = true
	}
}

// TestHealthProbesThroughTheManagerCarryDistinctIDs drives two probes through
// manager.health() against a fake transport that holds both in flight, so it
// fails deterministically when health() hands SendHealth a constant id: the
// bridge refuses the second registration with `duplicate request id`, which the
// fake repeats here. No goroutine overlap is needed to catch the regression.
func TestHealthProbesThroughTheManagerCarryDistinctIDs(t *testing.T) {
	m := &backendManager{}
	var (
		mu       sync.Mutex
		pending  = map[string]bool{}
		recorded = map[string]bool{}
	)
	entered := make(chan struct{}, 2)
	release := make(chan struct{})
	m.healthProbe = func(_ context.Context, id string, _ time.Duration) (ipc.Result, error) {
		mu.Lock()
		duplicate := pending[id]
		pending[id] = true
		recorded[id] = true
		mu.Unlock()
		entered <- struct{}{}
		<-release
		if duplicate {
			return ipc.Result{}, ipc.Errorf(ipc.CodeInternal, "duplicate request id")
		}
		return ipc.Result{Status: 200, Body: `{"status":"ok","service":"zhifan-backend"}`}, nil
	}

	healthy := make([]bool, 2)
	var wg sync.WaitGroup
	for i := range healthy {
		wg.Add(1)
		go func(index int) {
			defer wg.Done()
			healthy[index] = m.health(context.Background())
		}(i)
	}
	for range healthy {
		select {
		case <-entered:
		case <-time.After(5 * time.Second):
			t.Fatal("health() did not keep two probes in flight at once")
		}
	}
	close(release)
	wg.Wait()

	for i, ok := range healthy {
		if !ok {
			t.Fatalf("probe %d was not healthy: health() refused a probe", i)
		}
	}
	if len(recorded) != len(healthy) {
		t.Fatalf("probes carried ids %v, want %d distinct correlation ids", recorded, len(healthy))
	}
}

// TestConcurrentStatusQueriesAllHealthy pins the first screen of 设置 → 运行与诊断:
// React StrictMode and concurrent callers ask for the backend status at the same
// time, and every probe must answer healthy instead of one failing with
// `duplicate request id`.
func TestConcurrentStatusQueriesAllHealthy(t *testing.T) {
	backend, python := testSpec(t)
	isolate(t, backend, python)

	ctx, cancel := context.WithTimeout(context.Background(), 90*time.Second)
	defer cancel()
	if _, err := manager.Start(ctx); err != nil {
		t.Fatalf("Start: %v", err)
	}

	const callers = 8
	statuses := make([]BackendStatus, callers)
	statusErrs := make([]error, callers)
	healths := make([]bool, callers)
	healthErrs := make([]error, callers)
	var wg sync.WaitGroup
	service := DesktopService{}
	for i := 0; i < callers; i++ {
		wg.Add(1)
		go func(index int) {
			defer wg.Done()
			statuses[index], statusErrs[index] = service.GetBackendStatus(ctx)
			healths[index], healthErrs[index] = service.CheckBackendHealth(ctx, 0)
		}(i)
	}
	wg.Wait()

	for i := 0; i < callers; i++ {
		if statusErrs[i] != nil {
			t.Fatalf("caller %d: GetBackendStatus: %v", i, statusErrs[i])
		}
		status := statuses[i]
		if !status.Running || !status.Healthy {
			t.Fatalf("caller %d: status = %+v, want running and healthy", i, status)
		}
		if status.LastHealthError != nil {
			t.Fatalf("caller %d: last_health_error = %v, want none", i, *status.LastHealthError)
		}
		if healthErrs[i] != nil || !healths[i] {
			t.Fatalf("caller %d: CheckBackendHealth = (%v, %v), want healthy", i, healths[i], healthErrs[i])
		}
	}
}

// Alive reports whether a pid still exists on this platform.
func Alive(pid int) bool {
	if pid <= 0 {
		return false
	}
	process, err := os.FindProcess(pid)
	if err != nil {
		return false
	}
	if runtime.GOOS == "windows" {
		// Windows has no signal 0 through os.Process; the job-object tests in
		// `internal/proctree` are the ones that prove the tree is gone there.
		return true
	}
	return process.Signal(syscall.Signal(0)) == nil
}

// TestStatusSurvivesUndecodableWorkerOutput guards the first real Windows run:
// a worker line that is not UTF-8 made the whole status reply unserializable, so
// `get_backend_status` failed as a desktop-internal error instead of answering.
func TestStatusSurvivesUndecodableWorkerOutput(t *testing.T) {
	m := &backendManager{}
	m.rememberLog("broken \xff\xfe bytes from a console")
	for _, line := range m.lastLogs {
		if !utf8.ValidString(line) {
			t.Fatalf("kept an undecodable line: %q", line)
		}
	}
	status := m.Snapshot(context.Background())
	if _, err := json.Marshal(status); err != nil {
		t.Fatalf("status does not serialize: %v", err)
	}
}

// TestStartRecoversFromADeadSessionSlot pins the failure the real-machine
// acceptance path found: a worker that exited while its session stayed in the
// manager made `Start` answer "already running" with a dead pid, while
// `Snapshot` reported no child. The page's retry could never recover.
func TestStartRecoversFromADeadSessionSlot(t *testing.T) {
	backend, python := testSpec(t)
	isolate(t, backend, python)

	ctx, cancel := context.WithTimeout(context.Background(), 120*time.Second)
	defer cancel()

	if _, err := manager.Start(ctx); err != nil {
		t.Fatalf("Start: %v", err)
	}
	dead := workerSession.Load()
	if dead == nil {
		t.Fatal("Start published no session")
	}
	deadPID := dead.PID()
	if err := dead.Stop(); err != nil {
		t.Fatalf("stop the worker under the manager: %v", err)
	}

	// The slot is stale: the process is gone while the manager still holds it.
	if status := manager.Snapshot(ctx); status.HasChild {
		t.Fatalf("Snapshot still reports a child after the worker exited: %+v", status)
	}

	message, err := manager.Start(ctx)
	if err != nil {
		t.Fatalf("Start after the worker exited: %v", err)
	}
	if strings.Contains(message, "已在运行") {
		t.Fatalf("Start answered %q with a dead session's pid", message)
	}
	if Alive(deadPID) {
		t.Fatalf("worker %d came back", deadPID)
	}
	if status := manager.Snapshot(ctx); !status.Running || !status.Healthy {
		t.Fatalf("status after recovery = %+v, want a healthy running backend", status)
	}
}

// TestConcurrentStartsPublishOneWorker pins single flight: the release build's
// autostart and the page's own StartBackend can arrive in the same moment, and a
// second generation would leave the loser's process unowned.
func TestConcurrentStartsPublishOneWorker(t *testing.T) {
	backend, python := testSpec(t)
	isolate(t, backend, python)

	ctx, cancel := context.WithTimeout(context.Background(), 120*time.Second)
	defer cancel()

	const callers = 2
	answers := make([]string, callers)
	errs := make([]error, callers)
	var wg sync.WaitGroup
	for i := 0; i < callers; i++ {
		wg.Add(1)
		go func(index int) {
			defer wg.Done()
			answers[index], errs[index] = manager.Start(ctx)
		}(i)
	}
	wg.Wait()

	published := workerSession.Load()
	if published == nil {
		t.Fatal("no session was published")
	}
	for i, err := range errs {
		if err != nil {
			t.Fatalf("caller %d: Start = %v", i, err)
		}
		if !strings.Contains(answers[i], "pid") {
			t.Fatalf("caller %d answered %q, want the worker pid", i, answers[i])
		}
	}
	// Both answers describe the same worker: "already running" names the pid the
	// first caller started, and no second generation exists to name.
	pid := strconv.Itoa(published.PID())
	for i, answer := range answers {
		if !strings.Contains(answer, pid) {
			t.Fatalf("caller %d answered %q, want pid %s", i, answer, pid)
		}
	}
}

// TestStopLateStartConvergesALateWorker pins the cleanup a cancelled or timed-out
// start depends on: the spawn keeps running after the answer, so its worker has to
// be stopped instead of left behind.
func TestStopLateStartConvergesALateWorker(t *testing.T) {
	backend, python := testSpec(t)
	isolate(t, backend, python)
	manager = &backendManager{}
	t.Cleanup(func() { installWorkerSession(nil) })

	spec, err := manager.resolve()
	if err != nil {
		t.Fatalf("resolve: %v", err)
	}
	session, err := worker.Start(worker.TreeSpawner{}, spec)
	if err != nil {
		t.Fatalf("worker.Start: %v", err)
	}

	done := make(chan startResult, 1)
	done <- startResult{session: session}
	stopLateStart(done)

	select {
	case <-session.Done():
	case <-time.After(30 * time.Second):
		t.Fatalf("worker %d outlived a cancelled start", session.PID())
	}
}

// TestStopAbortsAnInFlightStart pins the exit path: a start waiting for its ready
// handshake has not published a session yet, so Stop has to cancel and await it.
// Without that, closing the window mid-start left the spawned worker running.
func TestStopAbortsAnInFlightStart(t *testing.T) {
	manager = &backendManager{}
	startCtx, cancelStart := context.WithCancel(context.Background())
	defer cancelStart()
	released := make(chan struct{})

	manager.starting = true
	manager.startCancel = cancelStart
	manager.startWait = released
	go func() {
		time.Sleep(50 * time.Millisecond)
		close(released)
	}()

	if _, err := manager.Stop(context.Background()); err != nil {
		t.Fatalf("Stop: %v", err)
	}
	select {
	case <-startCtx.Done():
	default:
		t.Fatal("Stop left the in-flight start running")
	}
}
