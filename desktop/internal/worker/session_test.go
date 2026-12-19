package worker

import (
	"bytes"
	"context"
	"encoding/base64"
	"encoding/json"
	"errors"
	"os"
	"os/exec"
	"strings"
	"testing"
	"time"

	"github.com/RedpoQ/zhifan/desktop/internal/ipc"
)

// The tests below run the real Python worker. They are the only place in this
// package where `app.ipc_worker` has to exist, so they skip — loudly, naming the
// reason — on a machine that has no backend environment, instead of turning a
// missing dependency into a green suite.
//
// An isolated ZHIFAN_IPC_DATA_DIR keeps them off the checkout's `data/`: the
// worker redirects its data root when that variable is set
// (`_install_test_data_dir` in app/ipc_worker.py).

// liveSession starts a real worker on a temporary data root.
func liveSession(t *testing.T) *Session {
	t.Helper()
	spec := liveSpec(t)
	var stderr bytes.Buffer
	spec.Stderr = &stderr
	session, err := Start(ExecSpawner{}, spec)
	if err != nil {
		t.Fatalf("Start: %v\nworker stderr:\n%s", err, stderr.String())
	}
	t.Cleanup(func() {
		_ = session.Stop()
		if t.Failed() {
			t.Logf("worker stderr:\n%s", stderr.String())
		}
	})
	return session
}

// liveSpec resolves a worker the repository can actually run.
func liveSpec(t *testing.T) Spec {
	t.Helper()
	// The empty-database guard is armed by ZHIFAN_DESKTOP_MODE=1 (A18), and it is
	// right to refuse a first create under a package directory it cannot inspect —
	// `go test`'s temp root is one. Its own documented escape hatch is what a test
	// uses; the host must never set it, which TestEnvironmentKeepsTheGuardArmed
	// asserts.
	t.Setenv("ZHIFAN_ALLOW_EMPTY_DATA", "1")
	t.Setenv(envHostMode, "dev")
	resolved, err := Resolve(Spec{DataDir: t.TempDir()})
	if err != nil {
		t.Skipf("no backend to run: %v", err)
	}
	// The worker needs the app's dependencies; a Python without them would fail
	// with an import error that says nothing about this package.
	check := exec.Command(resolved.Python, "-c", "import fastapi, httpx, anyio; print('ready')")
	output, err := check.CombinedOutput()
	if err != nil || !strings.Contains(string(output), "ready") {
		t.Skipf("interpreter %s cannot import the app's dependencies: %v\n%s",
			resolved.Python, err, output)
	}
	return resolved
}

// call sends one request and decodes a JSON answer.
func call(t *testing.T, session *Session, id string, req ipc.Request, out any) ipc.Result {
	t.Helper()
	ctx, cancel := context.WithTimeout(context.Background(), 90*time.Second)
	defer cancel()
	result, err := session.Send(ctx, id, req)
	if err != nil {
		t.Fatalf("%s %s: %v", req.Method, req.Path, err)
	}
	if out != nil {
		if err := json.Unmarshal([]byte(result.Body), out); err != nil {
			t.Fatalf("%s %s: body %q is not JSON: %v", req.Method, req.Path, result.Body, err)
		}
	}
	return result
}

// A real worker answers the business paths the desktop actually uses: the list a
// workspace opens with, a write, and that write visible on the next read.
func TestSessionServesReadAndWriteBusinessPaths(t *testing.T) {
	session := liveSession(t)

	// 1. The read the workspace opens with.
	var before struct {
		Documents []struct {
			ID    string `json:"id"`
			Title string `json:"title"`
		} `json:"documents"`
		Total int `json:"total"`
	}
	read := call(t, session, "list-1", ipc.Request{Method: "GET", Path: "/api/documents"}, &before)
	if read.Status != 200 {
		t.Fatalf("GET /api/documents = %d %s", read.Status, read.Body)
	}
	if read.ContentType == "" || !strings.Contains(read.ContentType, "application/json") {
		t.Fatalf("contentType = %q", read.ContentType)
	}

	// 2. A write: one markdown note, in the shape a browser can send (bytes, never
	//    a path).
	note := "# 复习笔记\n\n- 间隔重复：在遗忘前复习。\n"
	body, err := json.Marshal(map[string]any{
		"files": []map[string]any{{
			"fileName":      "ipc-probe.md",
			"relativePath":  "ipc-probe.md",
			"contentBase64": base64.StdEncoding.EncodeToString([]byte(note)),
		}},
	})
	if err != nil {
		t.Fatalf("encoding the import body: %v", err)
	}
	var imported struct {
		Imported []struct {
			DocumentID string `json:"documentId"`
			Title      string `json:"title"`
			Status     string `json:"status"`
		} `json:"imported"`
		Failed      []any `json:"failed"`
		Created     int   `json:"createdCount"`
		ImportedCnt int   `json:"importedCount"`
	}
	write := call(t, session, "write-1", ipc.Request{
		Method: "POST", Path: "/api/documents/import-batch", JSON: body,
	}, &imported)
	if write.Status != 200 {
		t.Fatalf("POST /api/documents/import-batch = %d %s", write.Status, write.Body)
	}
	if imported.ImportedCnt != 1 || len(imported.Imported) != 1 || len(imported.Failed) != 0 {
		t.Fatalf("import result = %+v", imported)
	}
	written := imported.Imported[0]
	if written.DocumentID == "" {
		t.Fatalf("import returned no document id: %+v", written)
	}

	// 3. The write is visible on the next read, through the same worker.
	var after struct {
		Documents []struct {
			ID string `json:"id"`
		} `json:"documents"`
		Total int `json:"total"`
	}
	call(t, session, "list-2", ipc.Request{Method: "GET", Path: "/api/documents"}, &after)
	found := false
	for _, document := range after.Documents {
		if document.ID == written.DocumentID {
			found = true
			break
		}
	}
	if !found {
		t.Fatalf("document %s is not in the list after the write: %+v", written.DocumentID, after.Documents)
	}
	if after.Total <= before.Total && written.Status == "created" {
		t.Fatalf("total did not grow: %d -> %d", before.Total, after.Total)
	}

	t.Logf("GET /api/documents: %d, %d document(s) before; write: %s (%s); after: %d",
		read.Status, before.Total, written.Status, written.DocumentID, after.Total)

	// 4. A graceful stop leaves a clean exit behind: the shutdown frame is what
	//    lets the worker converge the runs it hosts before it goes.
	if err := session.Stop(); err != nil {
		t.Fatalf("Stop: %v", err)
	}
	if err := session.WaitError(); err != nil {
		t.Fatalf("worker exit: %v, want a clean exit after `shutdown`", err)
	}
	if stats := session.Stats(); !stats.Exited {
		t.Fatalf("generation stats after Stop = %+v", stats)
	}
}

// A worker that dies is reported as dead, and the next generation starts clean:
// that is what makes a restart safe to offer.
//
// A call that is already waiting when the generation ends fails with
// BACKEND_EXITED — that is asserted deterministically against a scripted worker in
// `internal/ipc` (TestCloseFailsEveryPendingCall, TestEOFOnlyFailsItsOwnGeneration);
// here the point is that the real process's death reaches the same place.
func TestSessionReportsAnAbnormalExitAndTheNextGenerationStartsClean(t *testing.T) {
	session := liveSession(t)

	if err := killProcess(session.PID()); err != nil {
		t.Fatalf("killing the worker: %v", err)
	}
	select {
	case <-session.Done():
	case <-time.After(20 * time.Second):
		t.Fatal("the session did not notice the worker's death")
	}
	if err := session.WaitError(); err == nil {
		t.Fatal("a killed worker reported a clean exit")
	}

	var coded *ipc.Error
	if _, err := session.Send(context.Background(), "after-death",
		ipc.Request{Method: "GET", Path: "/api/documents"}); !errors.As(err, &coded) ||
		coded.Code != ipc.CodeBackendExited {
		t.Fatalf("a call after the worker died = %v, want %s", err, ipc.CodeBackendExited)
	}

	// Stopping a generation that is already gone is a no-op, not an error.
	if err := session.Stop(); err != nil {
		t.Fatalf("Stop after an abnormal exit: %v", err)
	}

	// The next generation is a different one, and it serves.
	next := liveSession(t)
	if next.Generation() == session.Generation() {
		t.Fatalf("generation %d was reused", next.Generation())
	}
	var list struct {
		Total int `json:"total"`
	}
	call(t, next, "list-after-restart", ipc.Request{Method: "GET", Path: "/api/documents"}, &list)
}

// killProcess ends a worker the way an external actor would.
func killProcess(pid int) error {
	process, err := os.FindProcess(pid)
	if err != nil {
		return err
	}
	return process.Kill()
}
