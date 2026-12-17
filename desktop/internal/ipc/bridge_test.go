package ipc

import (
	"bytes"
	"context"
	"encoding/json"
	"fmt"
	"io"
	"sync"
	"testing"
	"time"
)

// The bridge is tested against a scripted worker: the test plays the worker, so
// every frame the host writes and every frame it reads is under the test's
// control, and none of these cases needs Python.
//
// The worker's stdout is a pipe the bridge reads, so a reply reaches the host in
// real time. The host's stdin is a recorder instead of a pipe, because "the host
// wrote nothing" is a fact these tests assert, and a pipe cannot answer it
// without a reader that would steal the next frame.
//
// The Python worker itself — its framing, its timings, its exit codes — is
// exercised by the probe (`desktop/internal/worker/probe`) and the live session
// test, which are the only places `app.ipc_worker` has to be real.

// within bounds every wait in these tests. It is a deadline for a broken test, not
// a performance assertion.
const within = 5 * time.Second

// hostStdin records what the host wrote, line by line.
type hostStdin struct {
	mu     sync.Mutex
	lines  []string
	closed bool
}

func (s *hostStdin) Write(p []byte) (int, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	if s.closed {
		return 0, io.ErrClosedPipe
	}
	written := len(p)
	for len(p) > 0 {
		at := bytes.IndexByte(p, '\n')
		if at < 0 {
			s.lines = append(s.lines, string(p))
			break
		}
		s.lines = append(s.lines, string(p[:at]))
		p = p[at+1:]
	}
	return written, nil
}

func (s *hostStdin) Close() error {
	s.mu.Lock()
	defer s.mu.Unlock()
	s.closed = true
	return nil
}

// pop takes the oldest recorded frame.
func (s *hostStdin) pop() (string, bool) {
	s.mu.Lock()
	defer s.mu.Unlock()
	if len(s.lines) == 0 {
		return "", false
	}
	line := s.lines[0]
	s.lines = s.lines[1:]
	return line, true
}

// isClosed reports whether the host closed the worker's stdin.
func (s *hostStdin) isClosed() bool {
	s.mu.Lock()
	defer s.mu.Unlock()
	return s.closed
}

// queued is how many frames the host wrote and the test has not taken.
func (s *hostStdin) queued() int {
	s.mu.Lock()
	defer s.mu.Unlock()
	return len(s.lines)
}

// harness is a bridge with the worker side of its pipes in the test's hands.
type harness struct {
	bridge *Bridge
	stdin  *hostStdin
	reply  *io.PipeWriter // the worker's stdout, as the worker writes it
}

func newHarness(t *testing.T) *harness {
	t.Helper()
	recorder := &hostStdin{}
	hostStdout, workerStdout := io.Pipe()
	bridge := New(1, recorder, hostStdout)
	h := &harness{bridge: bridge, stdin: recorder, reply: workerStdout}
	t.Cleanup(func() {
		_ = workerStdout.Close()
		_ = hostStdout.Close()
		_ = recorder.Close()
	})
	return h
}

// wireFrame is a frame as the test sees it on the wire, in either direction.
type wireFrame struct {
	Op        string            `json:"op"`
	ID        string            `json:"id"`
	Method    string            `json:"method"`
	Path      string            `json:"path"`
	Query     map[string]string `json:"query"`
	JSON      json.RawMessage   `json:"json"`
	Form      *Form             `json:"form"`
	TimeoutMS *uint64           `json:"timeoutMs"`
	Protocol  *uint64           `json:"protocol"`
	Status    *uint64           `json:"status"`
	Body      string            `json:"body"`
	Error     *frameFail        `json:"error"`
}

// expectCall waits for the next frame the host wrote.
func (h *harness) expectCall(t *testing.T) wireFrame {
	t.Helper()
	deadline := time.Now().Add(within)
	for {
		line, ok := h.stdin.pop()
		if ok {
			var frame wireFrame
			if err := json.Unmarshal([]byte(line), &frame); err != nil {
				t.Fatalf("worker side: decoding the host's frame %q: %v", line, err)
			}
			return frame
		}
		if time.Now().After(deadline) {
			t.Fatal("worker side: the host wrote no frame")
		}
		time.Sleep(2 * time.Millisecond)
	}
}

// expectNoFrame asserts that the host wrote nothing.
func (h *harness) expectNoFrame(t *testing.T) {
	t.Helper()
	time.Sleep(150 * time.Millisecond)
	if queued := h.stdin.queued(); queued != 0 {
		line, _ := h.stdin.pop()
		t.Fatalf("worker side: expected no frame, got %d, first %q", queued, line)
	}
}

// write sends one frame from the worker to the host.
func (h *harness) write(t *testing.T, frame any) {
	t.Helper()
	data, err := json.Marshal(frame)
	if err != nil {
		t.Fatalf("worker side: encoding frame: %v", err)
	}
	h.writeRaw(t, string(data))
}

// writeRaw sends one raw line from the worker to the host.
func (h *harness) writeRaw(t *testing.T, line string) {
	t.Helper()
	done := make(chan error, 1)
	go func() {
		_, err := io.WriteString(h.reply, line+"\n")
		done <- err
	}()
	select {
	case err := <-done:
		if err != nil {
			t.Fatalf("worker side: writing %q: %v", line, err)
		}
	case <-time.After(within):
		t.Fatalf("worker side: writing %q blocked", line)
	}
}

// ready performs the handshake as a well-behaved worker does.
func (h *harness) ready(t *testing.T) {
	t.Helper()
	h.write(t, map[string]any{"op": "ready", "protocol": ProtocolVersion, "pid": 4242})
	h.bridge.WaitReady(context.Background(), within)
}

// result answers one call with a business result.
func (h *harness) result(t *testing.T, id string, status int, body string) {
	t.Helper()
	h.write(t, map[string]any{
		"op": "result", "id": id, "status": status,
		"contentType": "application/json", "body": body,
	})
}

// failure answers one call with a protocol error.
func (h *harness) failure(t *testing.T, id, code, message string) {
	t.Helper()
	h.write(t, map[string]any{
		"op": "error", "id": id,
		"error": map[string]string{"code": code, "message": message},
	})
}

// answer is one Send's outcome.
type answer struct {
	result Result
	err    error
}

// send starts one Send and returns the channel its outcome arrives on.
func (h *harness) send(ctx context.Context, id string, req Request) <-chan answer {
	done := make(chan answer, 1)
	go func() {
		result, err := h.bridge.Send(ctx, id, req)
		done <- answer{result, err}
	}()
	return done
}

// await waits for one Send's outcome.
func await(t *testing.T, done <-chan answer) answer {
	t.Helper()
	select {
	case got := <-done:
		return got
	case <-time.After(within):
		t.Fatal("host side: the call never reached a terminal state")
		return answer{}
	}
}

// get is a plain business read, the shape most cases use.
func get(path string) Request { return Request{Method: "GET", Path: path} }

// eventually waits for a counter to reach want, because a frame the host reads
// and a call it answers are different goroutines.
func eventually(t *testing.T, want uint64, read func() uint64) {
	t.Helper()
	deadline := time.Now().Add(within)
	for {
		if got := read(); got == want {
			return
		}
		if time.Now().After(deadline) {
			t.Fatalf("counter did not reach %d; last value %d", want, read())
		}
		time.Sleep(2 * time.Millisecond)
	}
}

// ---------------------------------------------------------------------------
// handshake (A6)
// ---------------------------------------------------------------------------

func TestSendWaitsForReadyThenAnswers(t *testing.T) {
	h := newHarness(t)

	done := h.send(context.Background(), "a", get("/api/documents"))
	h.expectNoFrame(t) // nothing is written before the handshake
	h.ready(t)

	frame := h.expectCall(t)
	if frame.Op != opCall || frame.ID != "a" || frame.Method != "GET" || frame.Path != "/api/documents" {
		t.Fatalf("call frame = %+v", frame)
	}
	if frame.TimeoutMS == nil || *frame.TimeoutMS != uint64(DefaultTimeout/time.Millisecond) {
		t.Fatalf("timeoutMs = %v, want the resolved default %d", frame.TimeoutMS, DefaultTimeout/time.Millisecond)
	}
	h.result(t, "a", 200, `{"items":[]}`)

	got := await(t, done)
	if got.err != nil {
		t.Fatalf("Send: %v", got.err)
	}
	if got.result.Status != 200 || got.result.Body != `{"items":[]}` {
		t.Fatalf("result = %+v", got.result)
	}
}

func TestProtocolMismatchFailsTheStart(t *testing.T) {
	h := newHarness(t)
	h.write(t, map[string]any{"op": "ready", "protocol": 2, "pid": 1})

	got := await(t, h.send(context.Background(), "a", get("/api/documents")))
	if !hasCode(got.err, CodeBackendStartFailed) {
		t.Fatalf("err = %v, want %s", got.err, CodeBackendStartFailed)
	}
	h.expectNoFrame(t)
}

func TestExitDuringHandshakeFailsTheStart(t *testing.T) {
	h := newHarness(t)
	done := h.send(context.Background(), "a", get("/api/documents"))
	if err := h.reply.Close(); err != nil {
		t.Fatalf("closing the worker's stdout: %v", err)
	}

	got := await(t, done)
	if !hasCode(got.err, CodeBackendExited) {
		t.Fatalf("err = %v, want %s", got.err, CodeBackendExited)
	}
	// The generation is gone, and a later call says so instead of waiting.
	if after := await(t, h.send(context.Background(), "b", get("/api/documents"))); !hasCode(after.err, CodeBackendExited) {
		t.Fatalf("after exit err = %v, want %s", after.err, CodeBackendExited)
	}
}

// ---------------------------------------------------------------------------
// correlation (N3) and one terminal state (N9/A4)
// ---------------------------------------------------------------------------

func TestConcurrentHealthProbesSucceedWithDistinctIDs(t *testing.T) {
	const probes = 8
	h := newHarness(t)
	h.ready(t)

	pending := make([]<-chan answer, 0, probes)
	for i := 0; i < probes; i++ {
		id := fmt.Sprintf("health-probe-%d", i)
		done := make(chan answer, 1)
		go func(id string) {
			result, err := h.bridge.SendHealth(context.Background(), id, HealthTimeout)
			done <- answer{result: result, err: err}
		}(id)
		pending = append(pending, done)
	}

	ids := make(map[string]bool, probes)
	for i := 0; i < probes; i++ {
		frame := h.expectCall(t)
		if frame.Op != opCall || frame.Method != "GET" || frame.Path != HealthPath {
			t.Fatalf("probe frame %d = %+v, want a GET %s", i, frame, HealthPath)
		}
		if ids[frame.ID] {
			t.Fatalf("probe frame %d reused id %q", i, frame.ID)
		}
		ids[frame.ID] = true
	}
	for id := range ids {
		h.result(t, id, 200, `{"status":"ok","service":"zhifan-backend"}`)
	}
	for i, done := range pending {
		got := await(t, done)
		if got.err != nil {
			t.Fatalf("probe %d: %v", i, got.err)
		}
		if got.result.Status != 200 || got.result.Body != `{"status":"ok","service":"zhifan-backend"}` {
			t.Fatalf("probe %d result = %+v", i, got.result)
		}
	}
}

func TestConcurrentCallsCorrelateOutOfOrder(t *testing.T) {
	const calls = 8
	h := newHarness(t)
	h.ready(t)

	pending := make([]<-chan answer, 0, calls)
	ids := make([]string, 0, calls)
	for i := 0; i < calls; i++ {
		id := fmt.Sprintf("q%d", i)
		ids = append(ids, id)
		pending = append(pending, h.send(context.Background(), id, get("/api/documents")))
	}
	for i := 0; i < calls; i++ {
		if frame := h.expectCall(t); frame.Op != opCall {
			t.Fatalf("frame %d = %+v, want a call", i, frame)
		}
	}
	// Answer in reverse, each with a body that names its own call.
	for i := calls - 1; i >= 0; i-- {
		h.result(t, ids[i], 200, `{"id":"`+ids[i]+`"}`)
	}
	for i, done := range pending {
		got := await(t, done)
		if got.err != nil {
			t.Fatalf("call %d: %v", i, got.err)
		}
		if want := `{"id":"` + ids[i] + `"}`; got.result.Body != want {
			t.Fatalf("call %d got body %q, want %q", i, got.result.Body, want)
		}
	}
}

func TestDuplicateResultIsIgnoredAndCounted(t *testing.T) {
	h := newHarness(t)
	h.ready(t)
	done := h.send(context.Background(), "a", get("/api/documents"))
	h.expectCall(t)

	h.result(t, "a", 200, "first")
	got := await(t, done)
	if got.err != nil || got.result.Body != "first" {
		t.Fatalf("first terminal state = %+v", got)
	}

	h.result(t, "a", 500, "second")
	eventually(t, 1, func() uint64 { return h.bridge.Stats().DroppedFrames })

	// A cancel after the call finished is not a second completion either.
	h.bridge.Cancel("a")
	if stats := h.bridge.Stats(); stats.Pending != 0 {
		t.Fatalf("pending = %d after the call finished", stats.Pending)
	}
}

func TestUnknownIDIsDroppedAndCounted(t *testing.T) {
	h := newHarness(t)
	h.ready(t)

	h.result(t, "ghost", 200, `{}`)
	eventually(t, 1, func() uint64 { return h.bridge.Stats().DroppedFrames })
}

func TestProtocolErrorCrossesAsACodedFailure(t *testing.T) {
	h := newHarness(t)
	h.ready(t)
	done := h.send(context.Background(), "a", get("/api/documents"))
	h.expectCall(t)

	h.failure(t, "a", CodeInvalidPath, "path must start with /api/")
	got := await(t, done)
	if !hasCode(got.err, CodeInvalidPath) {
		t.Fatalf("err = %v, want %s", got.err, CodeInvalidPath)
	}
}

func TestBusinessErrorCrossesAsAResult(t *testing.T) {
	// N7: a 4xx/5xx is FastAPI's answer, not a protocol failure.
	h := newHarness(t)
	h.ready(t)
	done := h.send(context.Background(), "a", Request{Method: "POST", Path: "/api/documents"})
	frame := h.expectCall(t)
	if frame.Method != "POST" {
		t.Fatalf("method = %q", frame.Method)
	}
	h.result(t, "a", 422, `{"detail":"invalid"}`)

	got := await(t, done)
	if got.err != nil {
		t.Fatalf("Send: %v, want a result with status 422", got.err)
	}
	if got.result.Status != 422 || got.result.Body != `{"detail":"invalid"}` {
		t.Fatalf("result = %+v", got.result)
	}
}

// ---------------------------------------------------------------------------
// cancel (A4/A5) and timeout (A7)
// ---------------------------------------------------------------------------

func TestCancelWhileInFlightAnswersOnce(t *testing.T) {
	h := newHarness(t)
	h.ready(t)
	done := h.send(context.Background(), "a", Request{Method: "POST", Path: "/api/documents/upload"})
	h.expectCall(t)

	h.bridge.Cancel("a")
	got := await(t, done)
	if !hasCode(got.err, CodeCancelled) {
		t.Fatalf("err = %v, want %s", got.err, CodeCancelled)
	}
	// The host answers first and tells the worker afterwards (protocol §4.5).
	if frame := h.expectCall(t); frame.Op != opCancel || frame.ID != "a" {
		t.Fatalf("cancel frame = %+v", frame)
	}
	// The worker's own answer to the abandoned call is late, and dropped.
	h.result(t, "a", CancelledStatus, `{"detail":"Request cancelled"}`)
	eventually(t, 1, func() uint64 { return h.bridge.Stats().DroppedFrames })
}

func TestCancelBeforeTheCallIsNotLost(t *testing.T) {
	h := newHarness(t)
	h.ready(t)

	// A5: the cancel beat its call frame. The call is answered as withdrawn and
	// its frame is never written, so the worker never builds the request.
	h.bridge.Cancel("early")
	got := await(t, h.send(context.Background(), "early", get("/api/documents")))
	if !hasCode(got.err, CodeCancelled) {
		t.Fatalf("err = %v, want %s", got.err, CodeCancelled)
	}
	h.expectNoFrame(t)

	// A different id is unaffected.
	other := h.send(context.Background(), "other", get("/api/documents"))
	if frame := h.expectCall(t); frame.ID != "other" {
		t.Fatalf("frame = %+v", frame)
	}
	h.result(t, "other", 200, `{}`)
	if got := await(t, other); got.err != nil {
		t.Fatalf("other: %v", got.err)
	}
}

func TestCancelTombstonesAreBounded(t *testing.T) {
	h := newHarness(t)
	h.ready(t)

	for i := 0; i < CancelTombstoneLimit+1; i++ {
		h.bridge.Cancel(fmt.Sprintf("id-%d", i))
	}
	// The oldest tombstone was evicted, so its call runs.
	oldest := h.send(context.Background(), "id-0", get("/api/documents"))
	if frame := h.expectCall(t); frame.ID != "id-0" {
		t.Fatalf("frame = %+v, want the evicted id to run", frame)
	}
	h.result(t, "id-0", 200, `{}`)
	if got := await(t, oldest); got.err != nil {
		t.Fatalf("evicted id: %v", got.err)
	}
	// The newest tombstone still cancels.
	newest := h.send(context.Background(), fmt.Sprintf("id-%d", CancelTombstoneLimit), get("/api/documents"))
	if got := await(t, newest); !hasCode(got.err, CodeCancelled) {
		t.Fatalf("newest err = %v, want %s", got.err, CodeCancelled)
	}
}

func TestDeadlineAnswersTimeoutAndTellsTheWorker(t *testing.T) {
	h := newHarness(t)
	h.ready(t)

	budget := uint64(40)
	done := h.send(context.Background(), "slow", Request{
		Method: "GET", Path: "/api/documents", TimeoutMS: &budget,
	})
	if frame := h.expectCall(t); frame.TimeoutMS == nil || *frame.TimeoutMS != budget {
		t.Fatalf("timeoutMs = %v, want the explicit %d", frame.TimeoutMS, budget)
	}
	got := await(t, done)
	if !hasCode(got.err, CodeTimeout) {
		t.Fatalf("err = %v, want %s", got.err, CodeTimeout)
	}
	if frame := h.expectCall(t); frame.Op != opCancel || frame.ID != "slow" {
		t.Fatalf("cancel frame = %+v", frame)
	}
}

func TestCallerContextCancelsTheCall(t *testing.T) {
	h := newHarness(t)
	h.ready(t)
	ctx, cancel := context.WithCancel(context.Background())
	done := h.send(ctx, "a", get("/api/documents"))
	h.expectCall(t)

	cancel()
	got := await(t, done)
	if !hasCode(got.err, CodeCancelled) {
		t.Fatalf("err = %v, want %s", got.err, CodeCancelled)
	}
	if frame := h.expectCall(t); frame.Op != opCancel {
		t.Fatalf("cancel frame = %+v", frame)
	}
}

func TestDuplicateRequestIDIsRefused(t *testing.T) {
	h := newHarness(t)
	h.ready(t)
	first := h.send(context.Background(), "same", get("/api/documents"))
	h.expectCall(t)

	second := await(t, h.send(context.Background(), "same", get("/api/documents")))
	if !hasCode(second.err, CodeInternal) {
		t.Fatalf("duplicate err = %v, want %s", second.err, CodeInternal)
	}
	h.result(t, "same", 200, `{}`)
	if got := await(t, first); got.err != nil {
		t.Fatalf("first: %v", got.err)
	}
}

// ---------------------------------------------------------------------------
// generation isolation (A11) and framing failures
// ---------------------------------------------------------------------------

func TestEOFOnlyFailsItsOwnGeneration(t *testing.T) {
	old := newHarness(t)
	fresh := newHarness(t)
	old.ready(t)
	fresh.ready(t)

	oldCall := old.send(context.Background(), "a", get("/api/documents"))
	freshCall := fresh.send(context.Background(), "a", get("/api/documents"))
	old.expectCall(t)
	fresh.expectCall(t)

	// The replaced worker's stdout ends while its successor is serving.
	if err := old.reply.Close(); err != nil {
		t.Fatalf("closing the old worker's stdout: %v", err)
	}
	got := await(t, oldCall)
	if !hasCode(got.err, CodeBackendExited) {
		t.Fatalf("old generation err = %v, want %s", got.err, CodeBackendExited)
	}
	if stats := old.bridge.Stats(); !stats.Exited {
		t.Fatal("old generation is not marked exited")
	}

	// The new generation is untouched: still pending, still answerable.
	if stats := fresh.bridge.Stats(); stats.Exited || stats.Pending != 1 {
		t.Fatalf("new generation stats = %+v", stats)
	}
	fresh.result(t, "a", 200, "fresh")
	if got := await(t, freshCall); got.err != nil || got.result.Body != "fresh" {
		t.Fatalf("new generation outcome = %+v", got)
	}
}

func TestMalformedAndOversizeFramesAreCountedNotFatal(t *testing.T) {
	h := newHarness(t)
	h.ready(t)

	h.writeRaw(t, "this is not JSON")
	h.write(t, map[string]any{"op": "result"})            // no id
	h.write(t, map[string]any{"op": "result", "id": "x"}) // no status
	h.write(t, map[string]any{"op": "wat"})               // unknown op
	eventually(t, 4, func() uint64 { return h.bridge.Stats().MalformedFrames })

	// The stream is still framed: a well-formed answer after the bad lines works.
	done := h.send(context.Background(), "a", get("/api/documents"))
	h.expectCall(t)
	h.result(t, "a", 200, "ok")
	if got := await(t, done); got.err != nil || got.result.Body != "ok" {
		t.Fatalf("outcome after bad frames = %+v", got)
	}
}

func TestOversizeInboundFrameIsSkippedAndStreamStaysFramed(t *testing.T) {
	h := newHarness(t)
	h.ready(t)

	// One frame above the 32 MiB ceiling, then a normal answer: the oversized line
	// is consumed whole, so the answer after it is still correlated (A2).
	huge := make([]byte, MaxFrameBytes+64)
	for i := range huge {
		huge[i] = 'x'
	}
	h.writeRaw(t, string(huge))
	eventually(t, 1, func() uint64 { return h.bridge.Stats().MalformedFrames })

	done := h.send(context.Background(), "a", get("/api/documents"))
	h.expectCall(t)
	h.result(t, "a", 200, "after")
	if got := await(t, done); got.err != nil || got.result.Body != "after" {
		t.Fatalf("outcome after an oversize frame = %+v", got)
	}
}

func TestCloseFailsEveryPendingCall(t *testing.T) {
	h := newHarness(t)
	h.ready(t)

	const calls = 4
	pending := make([]<-chan answer, 0, calls)
	for i := 0; i < calls; i++ {
		pending = append(pending, h.send(context.Background(), fmt.Sprintf("c%d", i), get("/api/documents")))
	}
	for i := 0; i < calls; i++ {
		h.expectCall(t)
	}
	h.bridge.Close()
	for i, done := range pending {
		if got := await(t, done); !hasCode(got.err, CodeBackendExited) {
			t.Fatalf("call %d err = %v, want %s", i, got.err, CodeBackendExited)
		}
	}
}

// Shutdown is the graceful path: the frame asks the worker to converge its runs,
// and closing the pipe is what releases a worker that never reads it. Both have to
// happen, and in that order.
func TestShutdownSendsTheFrameThenClosesThePipe(t *testing.T) {
	h := newHarness(t)
	h.ready(t)

	h.bridge.Shutdown()
	if frame := h.expectCall(t); frame.Op != opShutdown {
		t.Fatalf("frame = %+v, want the shutdown frame", frame)
	}
	deadline := time.Now().Add(within)
	for !h.stdin.isClosed() {
		if time.Now().After(deadline) {
			t.Fatal("the host never closed the worker's stdin after `shutdown`")
		}
		time.Sleep(2 * time.Millisecond)
	}
	// A frame queued after the shutdown is refused rather than written into a
	// pipe the worker will never read again.
	got := await(t, h.send(context.Background(), "after-shutdown", get("/api/documents")))
	if got.err == nil {
		t.Fatal("a call after `shutdown` was accepted")
	}
}

// hasCode reports whether err is the coded failure code.
func hasCode(err error, code string) bool {
	coded, ok := err.(*Error)
	return ok && coded.Code == code
}
