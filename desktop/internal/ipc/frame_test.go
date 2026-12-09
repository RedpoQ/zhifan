package ipc

import (
	"bufio"
	"bytes"
	"strings"
	"testing"
	"time"
)

func TestReadFrameStripsItsTerminator(t *testing.T) {
	reader := bufio.NewReaderSize(strings.NewReader("{\"op\":\"ready\"}\n\r\n{\"op\":\"ready\"}\r\n"), 16)

	line, oversize, err := readFrame(reader)
	if err != nil || oversize {
		t.Fatalf("readFrame = (%q, %t, %v)", line, oversize, err)
	}
	if string(line) != `{"op":"ready"}` {
		t.Fatalf("line = %q", line)
	}

	// An empty line is a frame the parser will reject, not a frame the reader
	// silently skips: the stream is framed, so it is handed on.
	line, _, err = readFrame(reader)
	if err != nil {
		t.Fatalf("readFrame (empty) = %v", err)
	}
	if len(line) != 0 {
		t.Fatalf("empty line = %q", line)
	}

	line, _, err = readFrame(reader)
	if err != nil || string(line) != `{"op":"ready"}` {
		t.Fatalf("readFrame (crlf) = (%q, %v), want the CR stripped", line, err)
	}
}

// A stream that stops in the middle of a frame is an error: the host never guesses
// where a frame ended (protocol §3).
func TestReadFrameRejectsAPartialFrameAtEOF(t *testing.T) {
	reader := bufio.NewReaderSize(strings.NewReader(`{"op":"res`), 16)
	if _, _, err := readFrame(reader); err == nil {
		t.Fatal("readFrame accepted a partial frame at EOF")
	}
}

func TestParseFrameValidatesItsOp(t *testing.T) {
	valid := []struct {
		line string
		op   string
	}{
		{`{"op":"ready","protocol":1,"pid":7}`, opReady},
		{`{"op":"result","id":"a","status":200,"contentType":"application/json","body":"{}"}`, opResult},
		{`{"op":"error","id":"a","error":{"code":"IPC_TIMEOUT","message":"late"}}`, opError},
	}
	for _, c := range valid {
		frame, err := parseFrame([]byte(c.line))
		if err != nil {
			t.Fatalf("parseFrame(%s) = %v", c.line, err)
		}
		if frame.op != c.op {
			t.Fatalf("op = %q, want %q", frame.op, c.op)
		}
	}

	invalid := []string{
		``,
		`[]`,
		`{"op":"ready"}`,
		`{"op":"result","status":200}`,
		`{"op":"result","id":"a"}`,
		`{"op":"error","id":"a"}`,
		`{"op":"error","id":"a","error":{"message":"no code"}}`,
		`{"op":"nope"}`,
	}
	for _, line := range invalid {
		if _, err := parseFrame([]byte(line)); err == nil {
			t.Errorf("parseFrame(%q) accepted a frame it must reject", line)
		}
	}
}

func TestParseResultDefaultsTheOptionalFields(t *testing.T) {
	frame, err := parseFrame([]byte(`{"op":"result","id":"a","status":204}`))
	if err != nil {
		t.Fatalf("parseFrame: %v", err)
	}
	if frame.result.Status != 204 || frame.result.ContentType != "" || frame.result.Body != "" {
		t.Fatalf("result = %+v", frame.result)
	}
}

func TestEncodeFrameTerminatesTheLine(t *testing.T) {
	data, err := encodeFrame(controlFrame{Op: opCancel, ID: "a"})
	if err != nil {
		t.Fatalf("encodeFrame: %v", err)
	}
	if !bytes.HasSuffix(data, []byte("\n")) {
		t.Fatalf("frame %q is not newline terminated", data)
	}
	if bytes.Count(data, []byte("\n")) != 1 {
		t.Fatalf("frame %q carries a bare newline", data)
	}
}

// A call frame never omits its budget, and the body crosses as-is.
func TestEncodeCallFrameCarriesTheBodyUnchanged(t *testing.T) {
	budget := uint64(5000)
	data, err := encodeFrame(callFrame{
		Op: opCall, ID: "a", Method: "POST", Path: "/api/documents",
		JSON: []byte(`{"revision":3,"big":12345678901234}`), TimeoutMS: budget,
	})
	if err != nil {
		t.Fatalf("encodeFrame: %v", err)
	}
	want := `{"op":"call","id":"a","method":"POST","path":"/api/documents","json":{"revision":3,"big":12345678901234},"timeoutMs":5000}`
	if strings.TrimSuffix(string(data), "\n") != want {
		t.Fatalf("frame = %s\nwant %s", data, want)
	}
}

// The outbox is the single writer's queue: it must not lose a frame, must not
// accept one after a stop, and must not block a caller forever.
func TestOutboxKeepsOrderAndRefusesAfterStop(t *testing.T) {
	queue := newOutbox(4)
	for _, frame := range []string{"one", "two", "three"} {
		if err := queue.push([]byte(frame)); err != nil {
			t.Fatalf("push(%q) = %v", frame, err)
		}
	}
	queue.stop()
	if err := queue.push([]byte("late")); !hasCode(err, CodeBackendExited) {
		t.Fatalf("push after stop = %v, want %s", err, CodeBackendExited)
	}
	for _, want := range []string{"one", "two", "three"} {
		frame, stop, ok := queue.next()
		if !ok || stop || string(frame) != want {
			t.Fatalf("next = (%q, %t, %t), want %q", frame, stop, ok, want)
		}
	}
	if frame, stop, ok := queue.next(); !ok || !stop || frame != nil {
		t.Fatalf("next = (%q, %t, %t), want the stop marker", frame, stop, ok)
	}
}

func TestOutboxWaitsForRoomAndStopsOnClose(t *testing.T) {
	queue := newOutbox(1)
	if err := queue.push([]byte("one")); err != nil {
		t.Fatalf("push: %v", err)
	}
	blocked := make(chan error, 1)
	go func() { blocked <- queue.push([]byte("two")) }()

	queue.close()
	select {
	case err := <-blocked:
		if !hasCode(err, CodeBackendExited) {
			t.Fatalf("blocked push = %v, want %s", err, CodeBackendExited)
		}
	case <-time.After(2 * time.Second):
		t.Fatal("a pushed frame blocked after the queue closed")
	}
	if _, _, ok := queue.next(); ok {
		t.Fatal("next returned a frame from a closed queue")
	}
}

// TestOutboxPushBeforeGivesUpAtTheDeadline pins N4 for a worker that stopped
// reading its pipe: the queue is full, so `push` would wait for ever and the
// caller's timeout would never be armed.
func TestOutboxPushBeforeGivesUpAtTheDeadline(t *testing.T) {
	queue := newOutbox(1)
	if err := queue.push([]byte("one")); err != nil {
		t.Fatalf("push: %v", err)
	}

	start := time.Now()
	err := queue.pushBefore([]byte("two"), time.Now().Add(150*time.Millisecond))
	if err == nil {
		t.Fatal("pushBefore queued a frame behind a full queue, want a timeout")
	}
	if !hasCode(err, CodeTimeout) {
		t.Fatalf("pushBefore = %v, want %s", err, CodeTimeout)
	}
	if waited := time.Since(start); waited > 3*time.Second {
		t.Fatalf("pushBefore waited %s, want it to give up at the deadline", waited)
	}

	// The queue still drains: a deadline that passed must not wedge it.
	frame, stop, ok := queue.next()
	if !ok || stop || string(frame) != "one" {
		t.Fatalf("next = %q stop=%v ok=%v, want the first frame", frame, stop, ok)
	}
}
