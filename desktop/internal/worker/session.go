package worker

import (
	"context"
	"sync/atomic"
	"time"

	"github.com/RedpoQ/zhifan/desktop/internal/ipc"
	"github.com/RedpoQ/zhifan/desktop/internal/proctree"
)

// StopTimeout is how long a worker gets to converge and leave after `shutdown`
// before it is killed.
//
// A8: this window must stay strictly longer than the worker's own
// `SHUTDOWN_BUDGET_SECONDS` (8 s in `backend/app/ipc_worker.py`), or a
// legitimate quit is force-killed mid-convergence and leaves an isolated runtime
// child behind. TestStopTimeoutExceedsWorkerBudget reads that budget out of the
// worker's source and asserts the relation, so the pair cannot drift silently.
//
// The number itself has one owner, `proctree.HostExitWindow`: the tree package
// also bounds how long a kill may take, and two constants would let a session
// outlive the window the host promised.
const StopTimeout = proctree.HostExitWindow

// generations numbers the worker generations of this process. A generation number
// only ever increases; M3 labels its diagnostics with it.
var generations atomic.Uint64

// Session is one worker generation: the process, the bridge that talks to it, and
// the graceful stop in front of the kill.
//
// A session is the whole of one generation. Starting another gives a new bridge,
// so nothing a previous worker still owns — its pending table, its ready slot, its
// cancel tombstones — can be inherited or released by its successor (A11).
type Session struct {
	generation uint64
	proc       *Process
	bridge     *ipc.Bridge
	exited     chan struct{}
	waitErr    error
	stopped    atomic.Bool
}

// Start spawns one worker and waits for its `ready` handshake.
//
// The handshake is part of starting, not of the first call: a frame written before
// the worker reports ready is answered by nobody, and a worker that never reports
// ready is a failed start rather than a series of timed-out calls (A6). A start
// that fails leaves no process behind.
func Start(spawner Spawner, spec Spec) (*Session, error) {
	resolved, err := Resolve(spec)
	if err != nil {
		return nil, err
	}
	proc, err := spawner.Spawn(resolved)
	if err != nil {
		return nil, err
	}
	generation := generations.Add(1)
	session := &Session{
		generation: generation,
		proc:       proc,
		bridge:     ipc.New(generation, proc.Stdin(), proc.Stdout()),
		exited:     make(chan struct{}),
	}
	// One waiter, started with the process: whoever stops the session waits on
	// this channel instead of racing a second Wait.
	go func() {
		session.waitErr = proc.Wait()
		close(session.exited)
	}()
	if err := session.bridge.WaitReady(context.Background(), ipc.ReadyTimeout); err != nil {
		_ = session.Stop()
		return nil, err
	}
	return session, nil
}

// Generation is the ordinal of this worker.
func (s *Session) Generation() uint64 { return s.generation }

// PID is the worker's process id.
func (s *Session) PID() int { return s.proc.PID() }

// Bridge is the IPC bridge of this generation.
func (s *Session) Bridge() *ipc.Bridge { return s.bridge }

// Stats is the bridge's snapshot, for the host's diagnostics.
func (s *Session) Stats() ipc.Stats { return s.bridge.Stats() }

// Send is one business request through this worker.
func (s *Session) Send(ctx context.Context, id string, req ipc.Request) (ipc.Result, error) {
	return s.bridge.Send(ctx, id, req)
}

// Cancel withdraws a request by its correlation id.
func (s *Session) Cancel(id string) { s.bridge.Cancel(id) }

// WaitError is the worker's exit status, once it has exited.
func (s *Session) WaitError() error { return s.waitErr }

// Done is closed when the worker process has exited.
func (s *Session) Done() <-chan struct{} { return s.exited }

// Stop asks the worker to quit and kills it only if it does not.
//
// The shutdown frame is what lets the worker converge the agent runs it hosts
// before leaving; the kill is the backstop for a quit that overruns. Either way
// this returns only when the process is gone and the bridge has failed whatever
// was still waiting, so a caller never observes a stopped session as one that
// might still answer.
func (s *Session) Stop() error {
	if !s.stopped.CompareAndSwap(false, true) {
		return nil
	}
	s.bridge.Shutdown()
	timer := time.NewTimer(StopTimeout)
	defer timer.Stop()
	select {
	case <-s.exited:
		s.bridge.Close()
		return nil
	case <-timer.C:
	}
	// A kill that fails because the worker chose this instant to exit is the
	// outcome this path wanted anyway; the wait below is what decides.
	_ = s.proc.Kill()
	<-s.exited
	s.bridge.Close()
	return nil
}
