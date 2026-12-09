// Command probe runs the M2 IPC client against the real Python worker and prints
// what it measured.
//
// It is the cross-platform evidence for `docs/MYGO_HOST_CONTRACT.md` §3.1 A1-A8/A11:
// the Go unit tests use a scripted worker, so the framing, the handshake, the
// timings and the exit behaviour of `app.ipc_worker` itself are only observed
// here. Run it on every platform the host claims to support:
//
//	cd desktop && go run ./internal/worker/probe \
//	  -backend ../backend -python ../backend/.venv/bin/python -data $(mktemp -d)
//
// Every phase prints one line with its measured time, and anything that does not
// match the contract ends the run with a non-zero status. The data root is the
// caller's, and each sample gets its own directory under it, so nothing here
// touches the checkout's `data/`.
package main

import (
	"context"
	"encoding/base64"
	"encoding/json"
	"flag"
	"fmt"
	"os"
	"path/filepath"
	"runtime"
	"time"

	"github.com/RedpoQ/zhifan/desktop/internal/ipc"
	"github.com/RedpoQ/zhifan/desktop/internal/worker"
)

func main() {
	var (
		python  = flag.String("python", "", "interpreter to run the worker with (default: resolve it)")
		backend = flag.String("backend", "", "backend directory holding app/ipc_worker.py (default: find it)")
		data    = flag.String("data", "", "fixture root; each sample gets its own data directory under it (required)")
		samples = flag.Int("samples", 3, "how many full start/serve/stop cycles to measure")
	)
	flag.Parse()

	probe := &probe{}
	fmt.Printf("platform=%s/%s samples=%d\n", runtime.GOOS, runtime.GOARCH, *samples)

	spec, err := worker.Resolve(worker.Spec{Python: *python, Backend: *backend})
	if err != nil {
		probe.fail("resolve the worker: %v", err)
	}
	if *data == "" {
		probe.fail("-data is required: it is the only place this probe writes")
	}
	fmt.Printf("python=%s\nbackend=%s\ndata=%s\n", spec.Python, spec.Backend, *data)

	for i := 1; i <= *samples; i++ {
		fmt.Printf("sample %d\n", i)
		runSample(probe, spec, probeDataDir(*data, fmt.Sprint(i)))
	}
	runAbnormalExit(probe, spec, probeDataDir(*data, "abnormal"))

	if probe.failures > 0 {
		fmt.Printf("FAIL %d check(s)\n", probe.failures)
		os.Exit(1)
	}
	fmt.Println("OK all checks passed")
}

// probe counts contract violations so one run reports all of them, not just the
// first.
type probe struct{ failures int }

func (p *probe) check(ok bool, format string, args ...any) {
	if ok {
		return
	}
	p.failures++
	fmt.Printf("  FAIL %s\n", fmt.Sprintf(format, args...))
}

func (p *probe) fail(format string, args ...any) {
	fmt.Printf("FAIL "+format+"\n", args...)
	os.Exit(1)
}

// probeDataDir is where one sample writes. The empty-database guard the worker
// arms in desktop mode (A18) would otherwise refuse to create the database inside a
// package directory it cannot inspect, which is why the probe opts in the way the
// guard's own message documents — the host must never do this.
func probeDataDir(root, name string) string {
	return filepath.Join(root, name)
}

// importBody is what a browser can send for one note: bytes, never a path.
func importBody(name, note string) ([]byte, error) {
	return json.Marshal(map[string]any{
		"files": []map[string]any{{
			"fileName":      name,
			"relativePath":  name,
			"contentBase64": base64.StdEncoding.EncodeToString([]byte(note)),
		}},
	})
}

// sampleSpec is the worker this probe starts: the host's launch, plus the probe's
// own isolated data root.
func sampleSpec(base worker.Spec, dataDir string) worker.Spec {
	base.DataDir = dataDir
	base.Stderr = os.Stderr
	base.Env = append(append([]string(nil), base.Env...), "ZHIFAN_ALLOW_EMPTY_DATA=1")
	return base
}

func runSample(p *probe, base worker.Spec, dataDir string) {
	if err := os.MkdirAll(dataDir, 0o700); err != nil {
		p.fail("prepare the data directory: %v", err)
	}
	started := time.Now()
	session, err := worker.Start(worker.ExecSpawner{}, sampleSpec(base, dataDir))
	if err != nil {
		p.fail("start the worker: %v", err)
	}
	p.measure("ready", started, "generation=%d pid=%d protocol=%d",
		session.Generation(), session.PID(), ipc.ProtocolVersion)

	health(p, session)
	documents(p, session)
	writeDocument(p, session, filepath.Base(dataDir))
	concurrent(p, session)
	cancelBeforeAndInFlight(p, session)
	deadline(p, session)
	lateAnswer(p, session)
	stats(p, session)
	gracefulExit(p, session)
}

// health is the internal lifecycle probe: `/health` outside `/api/`, answered by
// this worker and nobody else (A10).
func health(p *probe, session *worker.Session) {
	started := time.Now()
	result, err := session.Bridge().SendHealth(context.Background(), "health", ipc.HealthTimeout)
	p.check(err == nil, "health probe: %v", err)
	if err != nil {
		return
	}
	p.check(result.Status == 200, "health probe status = %d", result.Status)
	var body struct {
		Status  string `json:"status"`
		Service string `json:"service"`
	}
	p.check(json.Unmarshal([]byte(result.Body), &body) == nil, "health body is not JSON: %q", result.Body)
	p.check(body.Status == "ok" && body.Service == "zhifan-backend",
		"health identity = status %q service %q", body.Status, body.Service)
	p.measure("health", started, "status=%d service=%s", result.Status, body.Service)
}

// documents is the read the workspace opens with.
func documents(p *probe, session *worker.Session) {
	started := time.Now()
	result, err := send(session, "list", ipc.Request{Method: "GET", Path: "/api/documents"})
	p.check(err == nil, "GET /api/documents: %v", err)
	if err != nil {
		return
	}
	p.check(result.Status == 200, "GET /api/documents status = %d body=%s", result.Status, result.Body)
	var body struct {
		Total int `json:"total"`
	}
	p.check(json.Unmarshal([]byte(result.Body), &body) == nil, "GET /api/documents body is not JSON")
	p.measure("documents", started, "status=%d bytes=%d total=%d", result.Status, len(result.Body), body.Total)
}

// writeDocument is a real business write through the transport, shaped the way a
// browser can send it: bytes, never a path.
func writeDocument(p *probe, session *worker.Session, label string) {
	payload, err := importBody("probe-"+label+".md",
		"# probe note "+label+"\n\n- written through the desktop IPC transport\n")
	if err != nil {
		p.fail("encode the import body: %v", err)
	}
	started := time.Now()
	result, err := send(session, "write", ipc.Request{
		Method: "POST", Path: "/api/documents/import-batch", JSON: payload,
	})
	p.check(err == nil, "POST /api/documents/import-batch: %v", err)
	if err != nil {
		return
	}
	p.check(result.Status == 200, "import status = %d body=%s", result.Status, result.Body)
	var body struct {
		Imported []struct {
			DocumentID string `json:"documentId"`
			Status     string `json:"status"`
		} `json:"imported"`
		Failed []any `json:"failed"`
	}
	p.check(json.Unmarshal([]byte(result.Body), &body) == nil, "import body is not JSON")
	p.check(len(body.Imported) == 1 && len(body.Failed) == 0, "import = %s", result.Body)
	if len(body.Imported) == 1 {
		p.measure("write", started, "status=%d document=%s state=%s",
			result.Status, body.Imported[0].DocumentID, body.Imported[0].Status)
	}
}

// concurrent is the correlation case: eight calls in flight, answered out of order.
func concurrent(p *probe, session *worker.Session) {
	const calls = 8
	started := time.Now()
	type outcome struct {
		id     string
		status int
		err    error
	}
	results := make(chan outcome, calls)
	for i := 0; i < calls; i++ {
		id := fmt.Sprintf("q%d", i)
		go func() {
			result, err := send(session, id, ipc.Request{Method: "GET", Path: "/api/documents"})
			results <- outcome{id, result.Status, err}
		}()
	}
	seen := make(map[string]bool, calls)
	for i := 0; i < calls; i++ {
		got := <-results
		p.check(got.err == nil, "%s: %v", got.id, got.err)
		p.check(got.status == 200, "%s status = %d", got.id, got.status)
		p.check(!seen[got.id], "id %s was answered twice", got.id)
		seen[got.id] = true
	}
	p.check(len(seen) == calls, "matched %d of %d ids", len(seen), calls)
	p.measure("8-pipelined", started, "matched=%d", len(seen))
}

// cancelBeforeAndInFlight covers A5 both ways: a cancel that beats its call, and
// one that arrives while the call is running.
func cancelBeforeAndInFlight(p *probe, session *worker.Session) {
	// Before: the call frame is never written, so the worker never builds the
	// request — the caller is answered as withdrawn.
	started := time.Now()
	session.Cancel("cancel-before-call")
	_, err := send(session, "cancel-before-call", ipc.Request{Method: "GET", Path: "/api/documents"})
	p.check(isCode(err, ipc.CodeCancelled), "cancel before the call = %v, want %s", err, ipc.CodeCancelled)
	// The call frame is never written, so the worker never answers it: no status.
	p.measure("cancel-before-call", started, "code=%s frame=not-sent", ipc.CodeCancelled)

	// While in flight: this side answers first and the worker is told afterwards.
	// Whether the worker had started the request by then is a race, so the attempt
	// that actually wins is the one reported.
	started = time.Now()
	for attempt := 1; attempt <= 8; attempt++ {
		id := fmt.Sprintf("cancel-in-flight-%d", attempt)
		done := make(chan error, 1)
		go func() {
			_, err := send(session, id, ipc.Request{Method: "GET", Path: "/api/documents"})
			done <- err
		}()
		session.Cancel(id)
		err := <-done
		if isCode(err, ipc.CodeCancelled) {
			p.measure("cancel-in-flight", started, "attempt=%d code=%s", attempt, ipc.CodeCancelled)
			return
		}
		p.check(err == nil, "cancel in flight attempt %d: %v", attempt, err)
	}
	p.check(false, "no in-flight cancel won within 8 attempts")
}

// deadline is A7 observed: a call that outlives its budget is answered here and
// the worker is told to abandon it.
func deadline(p *probe, session *worker.Session) {
	budget := uint64(1)
	started := time.Now()
	_, err := send(session, "deadline", ipc.Request{
		Method: "GET", Path: "/api/documents", TimeoutMS: &budget,
	})
	p.check(isCode(err, ipc.CodeTimeout), "deadline = %v, want %s", err, ipc.CodeTimeout)
	p.measure("deadline", started, "code=%s", ipc.CodeTimeout)
}

// lateAnswer is N6 observed: an answer that arrives after this side settled the
// call is dropped and counted, so M3's diagnostics can report it and nothing
// reassigns it to a later request.
//
// Whether a cancelled call was already on the wire when it was withdrawn is a
// race, so the phase retries with a request the worker cannot answer inside its
// 1 ms budget and waits for the counter to move.
func lateAnswer(p *probe, session *worker.Session) {
	before := session.Stats().DroppedFrames
	started := time.Now()
	budget := uint64(1)
	for attempt := 1; attempt <= 8; attempt++ {
		payload, err := importBody(fmt.Sprintf("late-%d-%d.md", time.Now().UnixNano(), attempt),
			"# late answer probe\n\n- the worker answers this after the host gave up\n")
		if err != nil {
			p.fail("encode the import body: %v", err)
		}
		_, err = send(session, fmt.Sprintf("late-%d", attempt), ipc.Request{
			Method: "POST", Path: "/api/documents/import-batch", JSON: payload, TimeoutMS: &budget,
		})
		p.check(isCode(err, ipc.CodeTimeout), "late-answer attempt %d = %v, want %s",
			attempt, err, ipc.CodeTimeout)

		limit := time.Now().Add(2 * time.Second)
		for time.Now().Before(limit) {
			if dropped := session.Stats().DroppedFrames; dropped > before {
				p.measure("late-answer", started, "attempt=%d dropped=%d", attempt, dropped-before)
				return
			}
			time.Sleep(5 * time.Millisecond)
		}
	}
	p.check(false, "no late answer was counted within 8 attempts")
}

// stats is what M3's diagnostics will read: the generation, what it dropped, and
// what is still in flight.
func stats(p *probe, session *worker.Session) {
	last := session.Stats()
	p.check(last.Pending == 0, "%d call(s) still pending at the end of the sample", last.Pending)
	p.check(!last.Exited, "the generation ended before its graceful stop")
	p.measure("stats", time.Now(), "generation=%d dropped=%d malformed=%d pending=%d",
		last.Generation, last.DroppedFrames, last.MalformedFrames, last.Pending)
}

// gracefulExit is A8 observed: the shutdown frame lets the worker converge and
// leave on its own, inside a window strictly longer than its own budget.
func gracefulExit(p *probe, session *worker.Session) {
	started := time.Now()
	if err := session.Stop(); err != nil {
		p.check(false, "stop: %v", err)
		return
	}
	p.check(session.WaitError() == nil, "graceful exit status = %v", session.WaitError())
	p.measure("graceful-exit", started, "exit=0 window=%s", worker.StopTimeout)
}

// abnormalExit is what a crashed worker looks like: the stream ends, every pending
// call fails, and the generation is gone rather than half alive.
func runAbnormalExit(p *probe, base worker.Spec, dataDir string) {
	fmt.Println("abnormal-exit")
	if err := os.MkdirAll(dataDir, 0o700); err != nil {
		p.fail("prepare the data directory: %v", err)
	}
	session, err := worker.Start(worker.ExecSpawner{}, sampleSpec(base, dataDir))
	if err != nil {
		p.fail("start the worker: %v", err)
	}

	started := time.Now()
	process, err := os.FindProcess(session.PID())
	if err != nil {
		p.fail("find the worker process: %v", err)
	}
	if err := process.Kill(); err != nil {
		p.fail("kill the worker: %v", err)
	}
	select {
	case <-session.Done():
	case <-time.After(20 * time.Second):
		p.fail("the worker's death was not observed")
	}
	_, sendErr := send(session, "after-death", ipc.Request{Method: "GET", Path: "/api/documents"})
	p.check(isCode(sendErr, ipc.CodeBackendExited), "a call after the worker died = %v, want %s",
		sendErr, ipc.CodeBackendExited)
	p.check(session.WaitError() != nil, "a killed worker reported a clean exit")
	p.check(session.Stats().Exited, "the generation is not marked exited")
	_ = session.Stop()
	p.measure("abnormal-exit", started, "eof=true code=%s", ipc.CodeBackendExited)
}

// send is one call with the default budget.
func send(session *worker.Session, id string, req ipc.Request) (ipc.Result, error) {
	ctx, cancel := context.WithTimeout(context.Background(), 2*time.Minute)
	defer cancel()
	return session.Send(ctx, id, req)
}

// isCode reports whether err is the protocol failure code.
func isCode(err error, code string) bool {
	coded, ok := err.(*ipc.Error)
	return ok && coded.Code == code
}

// measure prints one phase's result: its name, how long it took, and what it saw.
// A phase that failed already printed why, so its timing still lands here.
func (p *probe) measure(phase string, started time.Time, format string, args ...any) {
	fmt.Printf("  %-20s %9.3fms  %s\n", phase, float64(time.Since(started))/float64(time.Millisecond), fmt.Sprintf(format, args...))
}
