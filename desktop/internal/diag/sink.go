package diag

import (
	"os"
	"sync"
	"time"
)

// Sink persists events into one directory.
//
// The zero value persists nothing: a Sink bound to no directory accepts events
// and drops them, which is what lets a caller log before the platform has
// resolved the application log directory without a queue. The Tauri shell needed
// a pre-setup buffer for that (`diagnostics.rs` `PendingBuffer`); the Go host
// resolves the directory before its first event, so
// `docs/MYGO_HOST_CONTRACT.md` §3.4 D6 decides the buffer away.
type Sink struct {
	mu  sync.Mutex
	dir string

	// written and dropped are what a caller — or a test — can look at to tell "the
	// line reached the disk" from "the line was refused". Nothing about them is
	// persisted: they carry counts, not content.
	written uint64
	dropped uint64
}

// NewSink binds a sink to dir without touching the filesystem, so a test can
// hold a sink for a directory it creates itself.
func NewSink(dir string) *Sink { return &Sink{dir: dir} }

// Bind points the sink at dir and applies the retention policy.
//
// Re-binding is allowed (a Sink may outlive one resolution), and it prunes once
// so a policy that shrank still converges.
func (s *Sink) Bind(dir string) {
	s.mu.Lock()
	s.dir = dir
	s.mu.Unlock()
	if dir != "" {
		PruneRetention(dir)
	}
}

// Dir is the directory this sink writes to; "" when it is bound to none.
func (s *Sink) Dir() string {
	s.mu.Lock()
	defer s.mu.Unlock()
	return s.dir
}

// Log persists one event.
//
// It never returns an error and never panics: diagnostics are not a feature the
// app may fail on. A refused write is counted and dropped, never retried, so an
// unwritable directory cannot grow memory either.
func (s *Sink) Log(event Event) {
	line, ok := event.Line(time.Now().UTC().Format(StampLayout))
	if !ok {
		s.count(0)
		return
	}
	dir := s.Dir()
	if dir == "" {
		s.count(0)
		return
	}
	if err := Append(dir, line); err != nil {
		s.count(0)
		return
	}
	s.count(1)
}

// count records one line as written (1) or dropped (0).
func (s *Sink) count(written uint64) {
	s.mu.Lock()
	s.written += written
	if written == 0 {
		s.dropped++
	}
	s.mu.Unlock()
}

// Counts reports how many lines reached the disk and how many were refused.
func (s *Sink) Counts() (written, dropped uint64) {
	s.mu.Lock()
	defer s.mu.Unlock()
	return s.written, s.dropped
}

// Default is the sink the process writes to. A host binds it once, before it
// emits its first event, with [Init].
var Default = &Sink{}

// Init binds the process sink to dir, creating the directory and applying the
// retention policy.
//
// It is the one call the host makes after it has resolved
// `App.Path(mygo.PathLogs)`, and it reports whether the directory can hold the
// log; a host that cannot resolve it still runs, with diagnostics dropped.
func Init(dir string) error {
	Default.Bind(dir)
	if dir == "" {
		return nil
	}
	return os.MkdirAll(dir, 0o755)
}

// Log persists one event through the process sink.
func Log(event Event) { Default.Log(event) }

// LogDir is the directory the process sink writes to, or "" when unbound.
func LogDir() string { return Default.Dir() }
