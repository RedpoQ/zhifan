// Package worker spawns, feeds and stops the Python IPC worker process
// (`app.ipc_worker`) that hosts the FastAPI app behind the desktop shell.
//
// Scope: M2 owns the minimal spawn and stop — build the command the protocol
// fixes (`<python> -u -m app.ipc_worker`, cwd = the backend directory, with
// ZHIFAN_DESKTOP_MODE=1), hand its pipes to one ipc.Bridge, and stop it with the
// shutdown frame before the kill.
//
// M3 owns the process tree. It replaces Spawner with one that puts the child in a
// Windows Job Object (`CREATE_SUSPENDED` -> assign -> resume,
// `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`) or its own POSIX process group, and adds
// status, the log ring and restart around Session. Nothing below has to change
// for that: Spawner is the seam, and Session.Stop already allows a StopTimeout
// that is strictly longer than the worker's own convergence budget.
package worker

import (
	"errors"
	"fmt"
	"io"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
)

// Environment variables the worker's launch reads.
const (
	// envDesktopMode marks a hosted worker. A18: the worker must receive it, or
	// the empty-database guard it protects is off. It is not the host's own mode
	// variable (`ZHIFAN_HOST_MODE`), which is why the two never collide.
	envDesktopMode = "ZHIFAN_DESKTOP_MODE"
	// envDataDir redirects the data root, for tests and probes only.
	envDataDir = "ZHIFAN_IPC_DATA_DIR"
	// envPython overrides the interpreter (contract P3).
	envPython = "ZHIFAN_PYTHON_PATH"
	// envRepoRoot names the repository root instead of finding it (contract P2).
	envRepoRoot = "ZHIFAN_REPO_ROOT"
	// envHostMode is the host's launch mode. Only an explicit "dev" host may
	// resolve the development interpreter fallbacks (contract P3).
	envHostMode = "ZHIFAN_HOST_MODE"
)

// workerModule is the module Python runs. The protocol fixes it: the transport is
// `<python> -u -m app.ipc_worker` with the backend directory as its working
// directory, so `app` is importable and no path is computed by the worker.
const workerModule = "app.ipc_worker"

// ExecutableRelativeBackend is where the backend lives under the repository root.
var ExecutableRelativeBackend = filepath.Join("backend")

// Spec is what to start. A zero Spec is resolved first: Resolve fills the
// interpreter and the backend directory in from the environment and the working
// directory.
type Spec struct {
	// Python is the interpreter to run.
	Python string
	// Backend is the directory `app.ipc_worker` is importable from.
	Backend string
	// DataDir, when set, is exported as ZHIFAN_IPC_DATA_DIR so a test or a probe
	// writes its own database instead of the checkout's `data/`.
	DataDir string
	// Env is extra environment for the child, as `KEY=VALUE`, appended to the
	// host's own.
	Env []string
	// Stderr receives the worker's log stream. A nil writer discards it.
	Stderr io.Writer
}

// Environment is the child's environment: the host's own, plus ExtraEnv in Spec,
// plus the variables the launch rules require.
//
// It is exported so a replacement Spawner uses the same rule; two spawners that
// disagreed about A18 would be a silent regression.
func (s Spec) Environment() []string {
	extra := make([]string, 0, len(s.Env)+2)
	extra = append(extra, s.Env...)
	extra = append(extra, envDesktopMode+"=1")
	if s.DataDir != "" {
		extra = append(extra, envDataDir+"="+s.DataDir)
	}
	return mergeEnv(os.Environ(), extra)
}

// mergeEnv overlays overrides on base, keeping one entry per key.
//
// Keys are folded to upper case because Windows environment names are
// case-insensitive: `Path` in the inherited block and `PATH` in an override are
// the same variable, and passing both makes the child's lookup depend on the
// runtime that reads it.
func mergeEnv(base, overrides []string) []string {
	merged := make([]string, 0, len(base)+len(overrides))
	index := make(map[string]int, len(base)+len(overrides))
	set := func(entry string) {
		key := envKey(entry)
		if at, seen := index[key]; seen {
			merged[at] = entry
			return
		}
		index[key] = len(merged)
		merged = append(merged, entry)
	}
	for _, entry := range base {
		set(entry)
	}
	for _, entry := range overrides {
		set(entry)
	}
	return merged
}

// envKey is the comparison key of one environment entry.
func envKey(entry string) string {
	if at := strings.IndexByte(entry, '='); at >= 0 {
		return strings.ToUpper(entry[:at])
	}
	return strings.ToUpper(entry)
}

// PortablePythonDir is the interpreter directory `scripts/portable_python_runtime.py`
// writes into a portable package's backend.
const PortablePythonDir = ".portable-python"

// InstalledPythonDir is the same payload under a name an installer can ship.
//
// `mygo build` copies the project's `resources` directory into the app, but a
// hidden directory is left out, so `.portable-python` reached the installed tree
// as nothing at all: the shell started, found no interpreter, and reported
// `backend.autostart.finished ok=false`. The installer stages the same runtime
// under this visible name, and both names are accepted so a portable package
// and an installed app read the interpreter they were packaged with.
const InstalledPythonDir = "portable-python"

// Resolve fills in the interpreter and the backend directory.
//
// TODO(M3): this is the development path. The release matrix (a bundled portable
// runtime, the exe-ancestor search of the Tauri host, and the "portable python
// missing" failure a shipped build reports) belongs to the lifecycle owner, which
// replaces this candidate order.
func Resolve(spec Spec) (Spec, error) {
	if spec.Backend == "" {
		backend, err := findBackend()
		if err != nil {
			return Spec{}, err
		}
		spec.Backend = backend
	}
	if spec.Python == "" {
		python, err := findPython(spec.Backend, developmentHost())
		if err != nil {
			return Spec{}, err
		}
		spec.Python = python
	}
	return spec, nil
}

// developmentHost reports whether this process was explicitly started as a
// development host. An unset mode is a release host (`desktop/config.go`), so
// a release build cannot fall back to a developer's `.venv` or PATH Python
// when its bundled runtime is missing.
func developmentHost() bool {
	return strings.EqualFold(strings.TrimSpace(os.Getenv(envHostMode)), "dev")
}

// findBackend locates the directory `app.ipc_worker` imports from: the repository
// root if the environment names it, otherwise the nearest `backend/` above the
// working directory that holds the worker module.
func findBackend() (string, error) {
	if root := strings.TrimSpace(os.Getenv(envRepoRoot)); root != "" {
		candidate := filepath.Join(root, ExecutableRelativeBackend)
		if workerModuleExists(candidate) {
			return candidate, nil
		}
		return "", errors.New("backend dir not found under " + envRepoRoot)
	}
	dir, err := os.Getwd()
	if err != nil {
		return "", fmt.Errorf("backend dir not found: %w", err)
	}
	for {
		candidate := filepath.Join(dir, ExecutableRelativeBackend)
		if workerModuleExists(candidate) {
			return candidate, nil
		}
		parent := filepath.Dir(dir)
		if parent == dir {
			break
		}
		dir = parent
	}
	return "", errors.New("backend dir not found: set " + envRepoRoot + " to the repository root")
}

// workerModuleExists reports whether a directory holds the worker module.
func workerModuleExists(backend string) bool {
	info, err := os.Stat(filepath.Join(backend, "app", "ipc_worker.py"))
	return err == nil && !info.IsDir()
}

// findPython locates the interpreter in the order the host contract fixes
// (`docs/MYGO_HOST_CONTRACT.md` P3): the environment's choice, then the portable
// runtime a packaged build ships (`backend/.portable-python` /
// `backend/portable-python`), then — only on an explicit development host — the
// backend's own virtual environment and finally the one on PATH.
//
// A release host never falls back to `.venv` or PATH: a shipped package that
// lost its portable runtime must fail with the named missing-interpreter error
// rather than start an arbitrary machine Python and exit later as
// BACKEND_EXITED. The portable runtime still has to win over `.venv` in dev
// mode, so a package's interpreter is not shadowed by a nearby checkout.
func findPython(backend string, allowDev bool) (string, error) {
	if given := strings.TrimSpace(os.Getenv(envPython)); given != "" {
		return given, nil
	}
	candidates := []string{
		filepath.Join(backend, PortablePythonDir, "python.exe"),
		filepath.Join(backend, PortablePythonDir, "bin", "python3"),
		filepath.Join(backend, PortablePythonDir, "bin", "python"),
		filepath.Join(backend, InstalledPythonDir, "python.exe"),
		filepath.Join(backend, InstalledPythonDir, "bin", "python3"),
		filepath.Join(backend, InstalledPythonDir, "bin", "python"),
	}
	if allowDev {
		candidates = append(candidates,
			filepath.Join(backend, ".venv", "bin", "python"),
			filepath.Join(backend, ".venv", "Scripts", "python.exe"),
		)
	}
	for _, candidate := range candidates {
		if info, err := os.Stat(candidate); err == nil && !info.IsDir() {
			return candidate, nil
		}
	}
	if allowDev {
		for _, name := range []string{"python3", "python"} {
			if path, err := exec.LookPath(name); err == nil {
				return path, nil
			}
		}
	}
	return "", errors.New("python executable not found: set " + envPython)
}

// Process is one spawned worker, as the process's owner sees it.
//
// M3's tree-owning spawner returns this same shape, which is why the bridge and
// the session do not care which spawner started the worker: they hold the pipes,
// the pid, one Wait and one Kill.
type Process struct {
	pid    int
	stdin  io.WriteCloser
	stdout io.ReadCloser
	wait   func() error
	kill   func() error
}

// PID is the worker's process id, for logs and diagnostics.
func (p *Process) PID() int { return p.pid }

// Stdin is the write end of the worker's protocol pipe.
func (p *Process) Stdin() io.WriteCloser { return p.stdin }

// Stdout is the read end of the worker's protocol pipe.
func (p *Process) Stdout() io.ReadCloser { return p.stdout }

// Wait waits for the process to end. It must be called exactly once, by whoever
// owns the process.
func (p *Process) Wait() error { return p.wait() }

// Kill ends the process. It does not wait: the owner's Wait does that, so a kill
// and a graceful exit are observed the same way.
func (p *Process) Kill() error { return p.kill() }

// Spawner starts one worker.
//
// TODO(M3): the process-tree owner replaces ExecSpawner here. It sets
// SysProcAttr/creation flags before Start, adopts the child immediately after it
// (the "spawn to assign" window E4 says must not produce an orphan), and makes
// Kill end the whole tree rather than the direct child.
type Spawner interface {
	Spawn(Spec) (*Process, error)
}

// ExecSpawner starts the worker with os/exec and can stop only the direct child.
//
// It is the M2 implementation: enough to run a real worker on both platforms, and
// deliberately without the Job Object and process group that A9 requires for a
// shipped build. Until M3 lands it, a worker that spawned its own children could
// leave them behind.
type ExecSpawner struct{}

// Spawn starts one worker process.
func (ExecSpawner) Spawn(spec Spec) (*Process, error) {
	if spec.Python == "" || spec.Backend == "" {
		return nil, errors.New("worker: python and backend directory are required")
	}
	cmd := exec.Command(spec.Python, "-u", "-m", workerModule)
	cmd.Dir = spec.Backend
	cmd.Env = spec.Environment()
	if spec.Stderr != nil {
		cmd.Stderr = spec.Stderr
	}
	stdin, err := cmd.StdinPipe()
	if err != nil {
		return nil, fmt.Errorf("worker: stdin pipe: %w", err)
	}
	stdout, err := cmd.StdoutPipe()
	if err != nil {
		_ = stdin.Close()
		return nil, fmt.Errorf("worker: stdout pipe: %w", err)
	}
	if err := cmd.Start(); err != nil {
		_ = stdin.Close()
		_ = stdout.Close()
		return nil, fmt.Errorf("worker: start %s: %w", spec.Python, err)
	}
	return &Process{
		pid:    cmd.Process.Pid,
		stdin:  stdin,
		stdout: stdout,
		wait:   cmd.Wait,
		kill:   cmd.Process.Kill,
	}, nil
}
