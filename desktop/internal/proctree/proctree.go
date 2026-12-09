// Package proctree supervises one process and everything it starts, so the
// desktop host can terminate a worker together with its descendants instead of
// leaving them behind.
//
// # Why this package exists
//
// `os/exec` starts a process and knows nothing about its children. A worker that
// spawns helpers (the Python backend starts DSH and Node) leaves those helpers
// running when the worker itself is killed, and no amount of waiting finds them:
// they are not children of the host any more. `docs/MYGO_HOST_CONTRACT.md` §3.1
// A9 requires the Go host to own that containment itself, because deleting the
// Tauri shell deletes the Job Object and `process_group(0)` calls that provided
// it. TestKillingOnlyTheParentLeavesTheGrandchild is the executable statement of
// the problem.
//
// # The guarantee
//
// Start returns a Tree only when the platform actually granted containment —
// a Windows Job Object, or a POSIX process group the child leads. When it did
// not, Start destroys the child it created and returns an error wrapping
// ErrUnmanaged: a process this package cannot terminate later must never be
// allowed to run (fail closed, A9).
//
// # What it does not do
//
// It carries no protocol and no policy. It does not know about workers, IPC
// frames or health checks; it does not decide when a process should stop. The
// caller decides and calls Kill with the grace it wants, and Root wires the
// numbers of A8 into the exit chain.
package proctree

import (
	"errors"
	"fmt"
	"os/exec"
	"sync"
	"time"
)

// The exit budgets of `docs/MYGO_HOST_CONTRACT.md` §3.1 A8, kept here because
// the library is what makes the relation testable.
//
// The host closes its window and asks the worker to converge; the worker writes
// each run's terminal state and closes every runtime, clamped to its own budget.
// If the host's window were not strictly longer, a legitimate quit would be
// hard-killed mid-convergence and leave the very isolated child A9 exists to
// collect. The two numbers may change with the worker's real cost; the relation
// may not, and TestExitWindowExceedsTheWorkerBudget fails if it breaks.
const (
	// WorkerConvergeBudget is the total time the worker gets to converge on its
	// own (8 s in the Tauri shell, `ipc_worker.py`'s SHUTDOWN_BUDGET_SECONDS).
	WorkerConvergeBudget = 8 * time.Second

	// HostExitWindow is the host's whole exit window: strictly longer than
	// WorkerConvergeBudget, with the difference left for the host's own steps.
	HostExitWindow = 10 * time.Second

	// HardKillWait bounds how long Kill waits for the platform to report an
	// already-terminated tree as gone. It is not part of the A8 budget: the
	// processes are dead when it starts, and it only covers handle/report latency.
	HardKillWait = 2 * time.Second

	// pollInterval is how often Kill re-reads the tree while it waits. Small
	// enough that a cooperative tree is noticed promptly, large enough not to
	// spin on a /proc scan.
	pollInterval = 20 * time.Millisecond
)

// ErrUnmanaged reports that the platform refused to contain the process tree, so
// the process was not allowed to run. Callers must treat it as fatal: a tree this
// package cannot terminate is worse than no tree at all (A9).
var ErrUnmanaged = errors.New("proctree: no process-tree containment available")

// ErrClosed reports a method call on a Tree whose handles have been released.
var ErrClosed = errors.New("proctree: tree is closed")

// ErrSnapshotUnsupported reports that this platform cannot enumerate the tree.
// Only macOS reaches it: it is a build-verified target, not a release target
// (`docs/MYGO_HOST_CONTRACT.md` §3.4 F2), and it has no /proc to read.
var ErrSnapshotUnsupported = errors.New("proctree: snapshot is unsupported on this platform")

// Process is one live process inside the tree.
type Process struct {
	// PID is the process id. It is the only field every supported platform can
	// report for a descendant the host did not start, so it is the only one
	// here: a field that is always zero or always guessed invites wrong use.
	PID int
}

// Tree is one supervised process and its descendants.
//
// It reaps the root process itself: Start runs one goroutine on cmd.Wait, so the
// root is never a zombie and its exit status is available through Wait/Done. A
// caller must therefore not call cmd.Wait as well — do that and two goroutines race
// for one exit status. Use Wait for the status and Kill for the tree.
type Tree struct {
	cmd   *exec.Cmd
	guard guardian

	mu     sync.RWMutex
	closed bool

	waitOnce sync.Once
	waitErr  error
	done     chan struct{}
}

// Start launches cmd as the root of a new tree.
//
// It returns an error — and leaves no running process behind — when the platform
// cannot contain the tree (ErrUnmanaged), when cmd does not start, or when the
// containment cannot be attached to the child. It never returns an uncontained
// Tree.
func Start(cmd *exec.Cmd) (*Tree, error) {
	if cmd == nil {
		return nil, errors.New("proctree: Start needs a command")
	}
	g, err := newGuardian()
	if err != nil {
		return nil, err
	}
	g.prepare(cmd)
	if err := cmd.Start(); err != nil {
		_ = g.release()
		return nil, fmt.Errorf("proctree: start process: %w", err)
	}
	if err := g.adopt(cmd); err != nil {
		// The child exists but is not contained, so it must not keep running:
		// destroy it, reap it, and report the refusal.
		destroy(cmd)
		_ = g.release()
		return nil, err
	}
	t := &Tree{cmd: cmd, guard: g, done: make(chan struct{})}
	go t.reap()
	return t, nil
}

// PID is the root process id.
func (t *Tree) PID() int {
	if t == nil || t.cmd == nil || t.cmd.Process == nil {
		return 0
	}
	return t.cmd.Process.Pid
}

// Done is closed when the root process has been reaped.
func (t *Tree) Done() <-chan struct{} { return t.done }

// Wait blocks until the root process has been reaped and returns its result.
//
// The return value is the root's, not the tree's: descendants that outlived it
// are Kill's business, and a replaced process is not a failure of this call.
func (t *Tree) Wait() error {
	if t == nil {
		return nil
	}
	<-t.done
	return t.waitErr
}

// Kill terminates the whole tree, and reports whether it had to escalate to a
// hard kill.
//
// With grace > 0 it first sends the platform's cooperative request (SIGTERM to
// the process group; CTRL_BREAK to the Windows process group, best effort —
// a windowless host has no console and the request fails, which is not an
// error), waits up to grace for the tree to leave on its own, and returns false
// if it did. Otherwise every process still in the tree is terminated without
// further notice and it returns true. grace <= 0 skips the cooperative phase.
//
// The tree, not the root, decides: a root that already exited while a
// grandchild lives is still a tree with something to kill.
//
// Residual risk on the POSIX path: the containment is a process-group id, and once
// the group is empty the kernel may hand that number to an unrelated new group. The
// hard kill is only reached while a member was seen one poll earlier, so the window
// is one poll interval wide and only exists for a tree that emptied in that
// interval. A Windows job names its processes by handle and has no such window.
func (t *Tree) Kill(grace time.Duration) (bool, error) {
	if t == nil {
		return false, nil
	}
	// A read lock, not a write lock: Kill only reads the containment, so a status
	// snapshot does not have to wait out a grace window of up to HostExitWindow.
	// Only Close takes the write lock, and that is the one call that must not race
	// with anyone.
	t.mu.RLock()
	defer t.mu.RUnlock()
	if t.closed {
		return false, ErrClosed
	}
	if empty, err := t.guard.empty(t.PID()); err == nil && empty {
		return false, nil
	}
	if grace > 0 {
		// A failed request is not a failure of Kill: the grace window still
		// applies, and whatever survives it is collected by the hard kill. The
		// escalation result is what tells the caller it happened.
		_ = ignoreMissing(t.guard.request(t.PID()))
		if t.waitUntilEmpty(grace) {
			return false, nil
		}
	}
	err := ignoreMissing(t.guard.kill(t.PID()))
	// The processes are dead once kill returns, but the platform may still list
	// them for a moment. Waiting here keeps "Kill returned" a usable answer to
	// "is the tree gone".
	t.waitUntilEmpty(HardKillWait)
	if err != nil {
		// A kill that raced the tree's own exit is not a failure: the caller asked
		// for an empty tree and got one.
		if empty, probeErr := t.guard.empty(t.PID()); probeErr == nil && empty {
			err = nil
		}
	}
	return true, err
}

// Snapshot lists the processes currently in the tree.
//
// It reports the live processes the platform has in the containment, which is
// what a caller can act on: a Windows job lists a process until its handle is
// released, so dead entries are filtered out.
func (t *Tree) Snapshot() ([]Process, error) {
	if t == nil {
		return nil, nil
	}
	t.mu.RLock()
	defer t.mu.RUnlock()
	if t.closed {
		return nil, ErrClosed
	}
	return t.guard.list(t.PID())
}

// Close releases the containment.
//
// It does not kill: call Kill first when the tree must not survive. On Windows
// releasing the last job handle terminates whatever is still inside
// (JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE), so Close is the safety net for a caller
// that forgot — the processes die rather than escape. Close is idempotent.
func (t *Tree) Close() error {
	if t == nil {
		return nil
	}
	t.mu.Lock()
	defer t.mu.Unlock()
	if t.closed {
		return nil
	}
	t.closed = true
	return t.guard.release()
}

// reap waits for the root process once, so no other goroutine can also reap it.
func (t *Tree) reap() {
	t.waitOnce.Do(func() {
		t.waitErr = t.cmd.Wait()
		close(t.done)
	})
}

// waitUntilEmpty reports whether the tree became empty within limit.
//
// It is the only place that waits on the tree, so "left on its own" and "hard
// killed" both mean the same thing: the platform no longer lists a live process.
// A probe error is not fatal — the next poll may answer — so only the deadline
// bounds the wait.
func (t *Tree) waitUntilEmpty(limit time.Duration) bool {
	deadline := time.Now().Add(limit)
	for {
		if empty, err := t.guard.empty(t.PID()); err == nil && empty {
			return true
		}
		if time.Now().After(deadline) {
			return false
		}
		time.Sleep(pollInterval)
	}
}

// destroy stops and reaps a root whose containment failed.
//
// It is deliberately blunt: the child was started but cannot be tracked, so the
// only safe state is "gone".
func destroy(cmd *exec.Cmd) {
	if cmd.Process != nil {
		_ = cmd.Process.Kill()
	}
	_ = cmd.Wait()
}
