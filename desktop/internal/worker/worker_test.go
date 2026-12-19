package worker

import (
	"os"
	"path/filepath"
	"regexp"
	"strconv"
	"strings"
	"testing"
	"time"
)

// A18: the worker must receive ZHIFAN_DESKTOP_MODE=1. It is the flag that keeps
// the empty-database guard armed, so a spawn that forgets it silently turns the
// guard off — which is why this is asserted here and not left to a comment.
func TestEnvironmentAlwaysCarriesDesktopMode(t *testing.T) {
	env := Spec{}.Environment()
	if got := envValue(env, envDesktopMode); got != "1" {
		t.Fatalf("%s = %q, want \"1\"", envDesktopMode, got)
	}
	// A Spec may not turn it off by overriding it.
	if got := envValue(Spec{Env: []string{envDesktopMode + "=0"}}.Environment(), envDesktopMode); got != "1" {
		t.Fatalf("%s = %q after an override, want \"1\"", envDesktopMode, got)
	}
	if got := envValue(env, envDataDir); got != "" {
		t.Fatalf("%s = %q with no DataDir", envDataDir, got)
	}
	if got := envValue(Spec{DataDir: "/tmp/x"}.Environment(), envDataDir); got != "/tmp/x" {
		t.Fatalf("%s = %q, want /tmp/x", envDataDir, got)
	}
}

// The host arms the empty-database guard (A18) and must never disarm it: a launch
// that set this variable would hide a user's existing learning data behind a new
// empty database, which is the one thing the guard exists to prevent.
func TestEnvironmentKeepsTheGuardArmed(t *testing.T) {
	for _, spec := range []Spec{{}, {DataDir: "/tmp/x"}, {Env: []string{"ZHIFAN_ALLOW_EMPTY_DATA=1"}}} {
		if got := envValue(spec.Environment(), "ZHIFAN_ALLOW_EMPTY_DATA"); got != "" && len(spec.Env) == 0 {
			t.Fatalf("the host disarmed the empty-database guard: ZHIFAN_ALLOW_EMPTY_DATA=%q", got)
		}
	}
}

// One entry per name: Windows environment names are case-insensitive, and a block
// that names PATH twice makes the child's lookup depend on the runtime reading it.
func TestEnvironmentHasOneEntryPerName(t *testing.T) {
	merged := mergeEnv(
		[]string{"Path=C:\\one", "KEEP=yes", "HOME=/home/me"},
		[]string{"PATH=C:\\two", "HOME=/home/you", "NEW=1"},
	)
	seen := map[string]int{}
	for _, entry := range merged {
		seen[strings.ToUpper(strings.SplitN(entry, "=", 2)[0])]++
	}
	for name, count := range seen {
		if count != 1 {
			t.Errorf("%s appears %d times", name, count)
		}
	}
	if got := envValue(merged, "PATH"); got != `C:\two` {
		t.Errorf("PATH = %q, want the override", got)
	}
	if got := envValue(merged, "HOME"); got != "/home/you" {
		t.Errorf("HOME = %q, want the override", got)
	}
	if got := envValue(merged, "KEEP"); got != "yes" {
		t.Errorf("KEEP = %q, want the inherited value", got)
	}
}

func TestEnvironmentReadsAreCaseFolded(t *testing.T) {
	if envKey("Path=c:/x") != envKey("PATH=c:/x") {
		t.Fatal("environment names are not folded to one key")
	}
}

// A8: the host's exit window must stay strictly longer than the worker's own
// convergence budget, or a legitimate quit gets force-killed mid-convergence and
// leaves an isolated runtime child behind. The worker's number is read from its
// source, so the pair cannot drift apart silently.
func TestStopTimeoutExceedsWorkerBudget(t *testing.T) {
	source, err := os.ReadFile(filepath.Join("..", "..", "..", "backend", "app", "ipc_worker.py"))
	if err != nil {
		t.Skipf("worker source is not readable from here: %v", err)
	}
	match := regexp.MustCompile(`(?m)^SHUTDOWN_BUDGET_SECONDS\s*=\s*([0-9.]+)`).FindSubmatch(source)
	if match == nil {
		t.Fatal("SHUTDOWN_BUDGET_SECONDS is not declared in the worker source")
	}
	seconds, err := strconv.ParseFloat(string(match[1]), 64)
	if err != nil {
		t.Fatalf("SHUTDOWN_BUDGET_SECONDS: %v", err)
	}
	budget := time.Duration(seconds * float64(time.Second))
	if StopTimeout <= budget {
		t.Fatalf("StopTimeout = %s, worker budget = %s: the host must wait strictly longer", StopTimeout, budget)
	}
}

func TestResolveFindsTheRepositoryBackendAndItsInterpreter(t *testing.T) {
	t.Setenv(envHostMode, "dev")
	resolved, err := Resolve(Spec{})
	if err != nil {
		t.Skipf("no backend next to the working directory: %v", err)
	}
	if !workerModuleExists(resolved.Backend) {
		t.Fatalf("resolved backend %q does not hold app/ipc_worker.py", resolved.Backend)
	}
	if resolved.Python == "" {
		t.Fatal("resolved interpreter is empty")
	}
}

func TestResolveHonoursTheEnvironment(t *testing.T) {
	root := t.TempDir()
	backend := filepath.Join(root, "backend")
	if err := os.MkdirAll(filepath.Join(backend, "app"), 0o755); err != nil {
		t.Fatalf("preparing the fake backend: %v", err)
	}
	if err := os.WriteFile(filepath.Join(backend, "app", "ipc_worker.py"), []byte{}, 0o644); err != nil {
		t.Fatalf("preparing the fake backend: %v", err)
	}
	t.Setenv(envRepoRoot, root)
	t.Setenv(envPython, "/opt/python")

	resolved, err := Resolve(Spec{})
	if err != nil {
		t.Fatalf("Resolve: %v", err)
	}
	if resolved.Backend != backend {
		t.Fatalf("backend = %q, want %q", resolved.Backend, backend)
	}
	if resolved.Python != "/opt/python" {
		t.Fatalf("python = %q, want the environment's choice", resolved.Python)
	}
}

func TestResolveOnlyAllowsDevelopmentFallbackInDevHost(t *testing.T) {
	backend := t.TempDir()
	if err := os.MkdirAll(filepath.Join(backend, "app"), 0o755); err != nil {
		t.Fatalf("preparing the fake backend: %v", err)
	}
	if err := os.WriteFile(filepath.Join(backend, "app", "ipc_worker.py"), []byte{}, 0o644); err != nil {
		t.Fatalf("preparing the fake backend: %v", err)
	}
	venv := filepath.Join(backend, ".venv", "bin", "python")
	if err := os.MkdirAll(filepath.Dir(venv), 0o755); err != nil {
		t.Fatalf("mkdir venv: %v", err)
	}
	if err := os.WriteFile(venv, []byte("stub"), 0o755); err != nil {
		t.Fatalf("write venv: %v", err)
	}
	t.Setenv(envPython, "")

	for _, mode := range []string{"", "release"} {
		t.Setenv(envHostMode, mode)
		if got, err := Resolve(Spec{Backend: backend}); err == nil {
			t.Fatalf("release mode %q resolved %q, want the named missing-interpreter error", mode, got.Python)
		}
	}
	t.Setenv(envHostMode, "dev")
	resolved, err := Resolve(Spec{Backend: backend})
	if err != nil {
		t.Fatalf("dev Resolve: %v", err)
	}
	if resolved.Python != venv {
		t.Fatalf("dev Python = %q, want %q", resolved.Python, venv)
	}
}

// A Spawner's contract: a Spec without an interpreter or a directory is a bug in
// the caller, not something to launch and hope about.
func TestExecSpawnerRefusesAnIncompleteSpec(t *testing.T) {
	if _, err := (ExecSpawner{}).Spawn(Spec{}); err == nil {
		t.Fatal("Spawn accepted a Spec with no interpreter")
	}
	if _, err := (ExecSpawner{}).Spawn(Spec{Python: "/bin/true"}); err == nil {
		t.Fatal("Spawn accepted a Spec with no backend directory")
	}
	if _, err := (ExecSpawner{}).Spawn(Spec{Python: "/nonexistent/python", Backend: t.TempDir()}); err == nil {
		t.Fatal("Spawn accepted an interpreter that does not exist")
	}
}

// envValue reads one variable out of an environment block.
func envValue(env []string, name string) string {
	prefix := strings.ToUpper(name) + "="
	for _, entry := range env {
		folded := strings.ToUpper(entry)
		if strings.HasPrefix(folded, prefix) {
			return entry[len(prefix):]
		}
	}
	return ""
}

// The interpreter order is the host contract's P3, and a packaged build depends
// on it: the portable runtime it ships must win over any `.venv` that happens to
// sit beside the backend, and the environment variable still wins over both.
func TestFindPythonPrefersPortableRuntime(t *testing.T) {
	backend := t.TempDir()
	portable := filepath.Join(backend, PortablePythonDir, "python.exe")
	venv := filepath.Join(backend, ".venv", "Scripts", "python.exe")
	for _, file := range []string{portable, venv} {
		if err := os.MkdirAll(filepath.Dir(file), 0o755); err != nil {
			t.Fatalf("mkdir %s: %v", filepath.Dir(file), err)
		}
		if err := os.WriteFile(file, []byte("stub"), 0o755); err != nil {
			t.Fatalf("write %s: %v", file, err)
		}
	}

	t.Setenv(envPython, "")
	got, err := findPython(backend, true)
	if err != nil {
		t.Fatalf("findPython: %v", err)
	}
	if got != portable {
		t.Fatalf("findPython picked %q, want the portable runtime %q", got, portable)
	}

	t.Setenv(envPython, `C:\given\python.exe`)
	got, err = findPython(backend, false)
	if err != nil {
		t.Fatalf("findPython with %s: %v", envPython, err)
	}
	if got != `C:\given\python.exe` {
		t.Fatalf("findPython picked %q, want the environment's choice", got)
	}
}

// A development checkout has no portable runtime: the backend's own `.venv` is
// the next answer, not a failure.
func TestFindPythonFallsBackToVenv(t *testing.T) {
	backend := t.TempDir()
	venv := filepath.Join(backend, ".venv", "bin", "python")
	if err := os.MkdirAll(filepath.Dir(venv), 0o755); err != nil {
		t.Fatalf("mkdir: %v", err)
	}
	if err := os.WriteFile(venv, []byte("stub"), 0o755); err != nil {
		t.Fatalf("write: %v", err)
	}

	t.Setenv(envPython, "")
	got, err := findPython(backend, true)
	if err != nil {
		t.Fatalf("findPython: %v", err)
	}
	if got != venv {
		t.Fatalf("findPython picked %q, want %q", got, venv)
	}
}

// An installer cannot ship a hidden directory (`mygo build` leaves dot-directories
// out), so the same interpreter payload also has to be found under its visible
// name. Without this the installed app started with no backend at all.
func TestFindPythonAcceptsTheInstallerLayout(t *testing.T) {
	backend := t.TempDir()
	installed := filepath.Join(backend, InstalledPythonDir, "python.exe")
	if err := os.MkdirAll(filepath.Dir(installed), 0o755); err != nil {
		t.Fatalf("mkdir: %v", err)
	}
	if err := os.WriteFile(installed, []byte("stub"), 0o755); err != nil {
		t.Fatalf("write: %v", err)
	}

	t.Setenv(envPython, "")
	got, err := findPython(backend, false)
	if err != nil {
		t.Fatalf("findPython: %v", err)
	}
	if got != installed {
		t.Fatalf("findPython picked %q, want the installer layout %q", got, installed)
	}
}

// A release host has to fail closed: without its bundled runtime it must name
// the missing interpreter instead of starting a developer `.venv` or whatever
// Python happens to be on PATH. An explicit development host keeps the old
// `.venv` then PATH fallback for source checkouts.
func TestFindPythonReleaseNeverFallsBackToVenvOrPath(t *testing.T) {
	backend := t.TempDir()
	venv := filepath.Join(backend, ".venv", "bin", "python")
	if err := os.MkdirAll(filepath.Dir(venv), 0o755); err != nil {
		t.Fatalf("mkdir venv: %v", err)
	}
	if err := os.WriteFile(venv, []byte("stub"), 0o755); err != nil {
		t.Fatalf("write venv: %v", err)
	}
	binDir := t.TempDir()
	for _, name := range []string{"python3", "python", "python3.exe", "python.exe"} {
		if err := os.WriteFile(filepath.Join(binDir, name), []byte("stub"), 0o755); err != nil {
			t.Fatalf("write PATH interpreter %s: %v", name, err)
		}
	}

	t.Setenv(envPython, "")
	t.Setenv("PATH", binDir)
	if got, err := findPython(backend, false); err == nil {
		t.Fatalf("release findPython = %q, want the missing-bundled-runtime error", got)
	} else if !strings.Contains(err.Error(), "python executable not found: set "+envPython) {
		t.Fatalf("release findPython error = %q, want the named missing-interpreter error", err)
	}
	got, err := findPython(backend, true)
	if err != nil || got != venv {
		t.Fatalf("dev findPython = %q, %v; want %q", got, err, venv)
	}
	if err := os.RemoveAll(filepath.Join(backend, ".venv")); err != nil {
		t.Fatalf("remove venv: %v", err)
	}
	got, err = findPython(backend, true)
	if err != nil || !strings.HasPrefix(got, binDir) {
		t.Fatalf("dev findPython PATH fallback = %q, %v; want an interpreter under %q", got, err, binDir)
	}
}
