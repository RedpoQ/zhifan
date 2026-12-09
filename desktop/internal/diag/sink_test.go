package diag

import (
	"os"
	"path/filepath"
	"strings"
	"sync"
	"testing"
)

func TestSinkWritesWhatWasLoggedAndNothingElse(t *testing.T) {
	dir := tempDir(t)
	sink := NewSink(dir)

	sink.Log(FrontendWorkspaceVisible())
	sink.Log(FrontendSettled(false, 7))

	raw, err := os.ReadFile(ActivePath(dir))
	if err != nil {
		t.Fatalf("read the log the sink wrote: %v", err)
	}
	lines := strings.Split(strings.TrimSuffix(string(raw), "\n"), "\n")
	if len(lines) != 2 {
		t.Fatalf("%d lines, want 2: %q", len(lines), raw)
	}
	if !strings.HasSuffix(lines[0], " INFO frontend.workspace_visible") {
		t.Errorf("first line = %q", lines[0])
	}
	if !strings.HasSuffix(lines[1], " WARN frontend.settled ok=false requests=7") {
		t.Errorf("second line = %q", lines[1])
	}
	if written, dropped := sink.Counts(); written != 2 || dropped != 0 {
		t.Errorf("counts = %d written, %d dropped", written, dropped)
	}
}

// D6 of the host contract: the Go host resolves the log directory before its
// first event, so there is no pre-setup buffer. An unbound sink drops, and a
// dropped line is not retried into memory.
func TestUnboundSinkDropsInsteadOfQueuing(t *testing.T) {
	sink := NewSink("")
	sink.Log(ProcessStart())
	if written, dropped := sink.Counts(); written != 0 || dropped != 1 {
		t.Errorf("counts = %d written, %d dropped", written, dropped)
	}
	if sink.Dir() != "" {
		t.Errorf("an unbound sink reports the directory %q", sink.Dir())
	}

	// The zero Sink behaves the same way, which is what lets a caller keep one
	// without binding it.
	var zero Sink
	zero.Log(ProcessStart())
	if written, dropped := zero.Counts(); written != 0 || dropped != 1 {
		t.Errorf("zero sink counts = %d written, %d dropped", written, dropped)
	}
}

func TestSinkCountsARefusedWriteAndKeepsRunning(t *testing.T) {
	blocked := filepath.Join(t.TempDir(), "blocked")
	if err := os.WriteFile(blocked, []byte("not a directory"), 0o644); err != nil {
		t.Fatal(err)
	}
	sink := NewSink(blocked)
	sink.Log(ProcessStart())
	sink.Log(ProcessStart())

	if written, dropped := sink.Counts(); written != 0 || dropped != 2 {
		t.Errorf("counts = %d written, %d dropped", written, dropped)
	}
}

func TestBindPointsTheSinkAtAnotherDirectory(t *testing.T) {
	first, second := tempDir(t), tempDir(t)
	sink := NewSink(first)
	sink.Log(ProcessStart())
	sink.Bind(second)
	sink.Log(ProcessExit())

	if got := len(ReadInventory(first).Files); got != 1 {
		t.Errorf("the first directory has %d files, want 1", got)
	}
	raw, err := os.ReadFile(ActivePath(second))
	if err != nil {
		t.Fatalf("read the second directory: %v", err)
	}
	if !strings.HasSuffix(strings.TrimSuffix(string(raw), "\n"), " INFO process.exit") {
		t.Errorf("the second directory holds %q", raw)
	}
}

// Bind applies the retention policy, so a policy that shrank still converges on
// the first bind of the next start.
func TestBindPrunesHistoryPastThePolicy(t *testing.T) {
	dir := tempDir(t)
	stale := filepath.Join(dir, LogFileName+".9")
	if err := os.WriteFile(stale, []byte("stale"), 0o644); err != nil {
		t.Fatal(err)
	}
	NewSink(dir).Bind(dir)
	if _, err := os.Stat(stale); !os.IsNotExist(err) {
		t.Error("bind must prune archives past the policy")
	}
}

// Every line goes through the closed event vocabulary, so concurrent logging from
// many goroutines cannot interleave a line or widen what is written.
func TestConcurrentLoggingWritesOnlyWholeEventLines(t *testing.T) {
	dir := tempDir(t)
	sink := NewSink(dir)

	var group sync.WaitGroup
	for i := 0; i < 8; i++ {
		group.Add(1)
		go func() {
			defer group.Done()
			for j := 0; j < 20; j++ {
				sink.Log(FrontendSettled(j%2 == 0, uint64(j)))
			}
		}()
	}
	group.Wait()

	raw, err := os.ReadFile(ActivePath(dir))
	if err != nil {
		t.Fatal(err)
	}
	if !strings.HasSuffix(string(raw), "\n") {
		t.Error("the file does not end on a line boundary")
	}
	for _, line := range strings.Split(strings.TrimSuffix(string(raw), "\n"), "\n") {
		if len(line) > MaxLogLineBytes {
			t.Fatalf("line over the cap: %q", line)
		}
		if !strings.Contains(line, " frontend.settled ok=") {
			t.Fatalf("interleaved or foreign line: %q", line)
		}
	}
	if written, dropped := sink.Counts(); written != 160 || dropped != 0 {
		t.Errorf("counts = %d written, %d dropped", written, dropped)
	}
}
