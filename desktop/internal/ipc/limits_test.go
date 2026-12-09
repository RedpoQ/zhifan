package ipc

import (
	"context"
	"encoding/json"
	"strings"
	"testing"
	"time"
)

// The numbers of `docs/MYGO_HOST_CONTRACT.md` §3.1/A and the FROZEN protocol are
// pinned here. A change to any of them is a contract change, and this test is
// where that change has to be argued for instead of slipped in.
func TestProtocolNumbersAreTheContractNumbers(t *testing.T) {
	cases := []struct {
		name string
		got  int64
		want int64
	}{
		{"MaxFrameBytes", MaxFrameBytes, 32 << 20},
		{"MaxUploadBytes", MaxUploadBytes, 24 << 20},
		{"ReadyTimeout", int64(ReadyTimeout), int64(30 * time.Second)},
		{"DefaultTimeout", int64(DefaultTimeout), int64(60 * time.Second)},
		{"UploadTimeout", int64(UploadTimeout), int64(180 * time.Second)},
		{"CancelTombstoneLimit", CancelTombstoneLimit, 256},
		{"CancelledStatus", CancelledStatus, 499},
		{"ProtocolVersion", ProtocolVersion, 1},
	}
	for _, c := range cases {
		if c.got != c.want {
			t.Errorf("%s = %d, want %d", c.name, c.got, c.want)
		}
	}
	if UploadPath != "/api/documents/upload" {
		t.Errorf("UploadPath = %q", UploadPath)
	}
}

// A1: the host validates the path itself; the worker's own check is a second
// line, not the only one.
func TestValidatePath(t *testing.T) {
	valid := []string{"/api/documents", "/api/documents/upload", "/api/"}
	invalid := []string{
		"", "/health", "/apix", "api/documents", "/api",
		"/api/../health", "/api/./documents", "/../api/documents", "/api/documents/..",
	}
	for _, path := range valid {
		if err := ValidatePath(path); err != nil {
			t.Errorf("ValidatePath(%q) = %v, want nil", path, err)
		}
	}
	for _, path := range invalid {
		if err := ValidatePath(path); !hasCode(err, CodeInvalidPath) {
			t.Errorf("ValidatePath(%q) = %v, want %s", path, err, CodeInvalidPath)
		}
	}
}

func TestSendRefusesAPathOutsideTheApiNamespace(t *testing.T) {
	h := newHarness(t)
	h.ready(t)
	// /health is the internal probe's path, and the page cannot reach it.
	got := await(t, h.send(context.Background(), "a", get(HealthPath)))
	if !hasCode(got.err, CodeInvalidPath) {
		t.Fatalf("err = %v, want %s", got.err, CodeInvalidPath)
	}
	h.expectNoFrame(t)
}

// A7: the caller's override wins, then the upload route's fallback, then the
// default.
func TestEffectiveTimeout(t *testing.T) {
	override := uint64(2500)
	zero := uint64(0)
	cases := []struct {
		name string
		req  Request
		want time.Duration
	}{
		{"default GET", Request{Method: "GET", Path: "/api/documents"}, DefaultTimeout},
		{"default POST", Request{Method: "POST", Path: "/api/documents"}, DefaultTimeout},
		{"upload fallback", Request{Method: "POST", Path: UploadPath}, UploadTimeout},
		{"upload route, other method", Request{Method: "GET", Path: UploadPath}, DefaultTimeout},
		{"lower-case method", Request{Method: "post", Path: UploadPath}, UploadTimeout},
		{"override wins", Request{Method: "POST", Path: UploadPath, TimeoutMS: &override}, 2500 * time.Millisecond},
		{"zero is one millisecond", Request{Method: "GET", Path: "/api/documents", TimeoutMS: &zero}, time.Millisecond},
	}
	for _, c := range cases {
		if got := EffectiveTimeout(c.req); got != c.want {
			t.Errorf("%s: EffectiveTimeout = %s, want %s", c.name, got, c.want)
		}
	}
}

// A7: the resolved budget is what the frame carries, so the worker gives up at the
// same moment the host does.
func TestResolvedBudgetIsCarriedOnTheWire(t *testing.T) {
	h := newHarness(t)
	h.ready(t)

	done := h.send(context.Background(), "a", Request{Method: "POST", Path: UploadPath})
	frame := h.expectCall(t)
	if frame.TimeoutMS == nil {
		t.Fatal("call frame omits timeoutMs")
	}
	if want := uint64(UploadTimeout / time.Millisecond); *frame.TimeoutMS != want {
		t.Fatalf("timeoutMs = %d, want %d", *frame.TimeoutMS, want)
	}
	h.result(t, "a", 200, `{}`)
	await(t, done)
}

// A6: the handshake sits inside the call's own budget, so a call is never 30 s of
// silence followed by its own timeout on top.
func TestSlowHandshakeFailsAtTheCallsBudget(t *testing.T) {
	h := newHarness(t)
	budget := uint64(60)
	started := time.Now()

	got := await(t, h.send(context.Background(), "a", Request{
		Method: "GET", Path: "/api/documents", TimeoutMS: &budget,
	}))
	elapsed := time.Since(started)
	if !hasCode(got.err, CodeBackendStartFailed) {
		t.Fatalf("err = %v, want %s", got.err, CodeBackendStartFailed)
	}
	if elapsed > 2*time.Second {
		t.Fatalf("the handshake waited %s, want roughly the call's own %s", elapsed, time.Duration(budget)*time.Millisecond)
	}
	h.expectNoFrame(t)
}

// A3: the 24 MiB ceiling bounds the *decoded* upload, and json/form are exclusive.
func TestUploadLimits(t *testing.T) {
	h := newHarness(t)
	h.ready(t)

	tooLarge := strings.Repeat("A", (MaxUploadBytes/3+2)*4)
	got := await(t, h.send(context.Background(), "big", Request{
		Method: "POST", Path: "/api/documents/upload",
		Form: &Form{File: &File{Name: "a.pdf", Base64: tooLarge}},
	}))
	if !hasCode(got.err, CodeTooLarge) {
		t.Fatalf("oversized upload err = %v, want %s", got.err, CodeTooLarge)
	}
	h.expectNoFrame(t)

	both := await(t, h.send(context.Background(), "both", Request{
		Method: "POST", Path: "/api/documents",
		JSON: json.RawMessage(`{"a":1}`), Form: &Form{Fields: map[string]string{"a": "1"}},
	}))
	if !hasCode(both.err, CodeInternal) {
		t.Fatalf("json+form err = %v, want %s", both.err, CodeInternal)
	}

	broken := await(t, h.send(context.Background(), "broken", Request{
		Method: "POST", Path: "/api/documents/upload",
		Form: &Form{File: &File{Name: "a.pdf", Base64: "AAA"}},
	}))
	if !hasCode(broken.err, CodeInternal) {
		t.Fatalf("invalid base64 length err = %v, want %s", broken.err, CodeInternal)
	}
	h.expectNoFrame(t)
}

func TestBase64DecodedLength(t *testing.T) {
	cases := []struct {
		encoded string
		want    int
		ok      bool
	}{
		{"", 0, true},
		{"AAAA", 3, true},
		{"AAA=", 2, true},
		{"AA==", 1, true},
		{"AAA", 0, false},
		{"A===", 0, false},
	}
	for _, c := range cases {
		got, ok := base64DecodedLength(c.encoded)
		if got != c.want || ok != c.ok {
			t.Errorf("base64DecodedLength(%q) = (%d, %t), want (%d, %t)", c.encoded, got, ok, c.want, c.ok)
		}
	}
}

// A2: an oversized frame is refused here, so the worker never answers it by
// exiting with code 3 and taking every request in flight with it.
func TestOversizeCallFrameIsRefusedLocally(t *testing.T) {
	h := newHarness(t)
	h.ready(t)

	body := make([]byte, MaxFrameBytes)
	for i := range body {
		body[i] = 'a'
	}
	payload := append(append([]byte{'"'}, body...), '"')
	got := await(t, h.send(context.Background(), "huge", Request{
		Method: "POST", Path: "/api/documents", JSON: json.RawMessage(payload),
	}))
	if !hasCode(got.err, CodeTooLarge) {
		t.Fatalf("err = %v, want %s", got.err, CodeTooLarge)
	}
	h.expectNoFrame(t)
	// The worker is untouched, so the bridge still serves.
	next := h.send(context.Background(), "next", get("/api/documents"))
	h.expectCall(t)
	h.result(t, "next", 200, `{}`)
	if got := await(t, next); got.err != nil {
		t.Fatalf("after a refused frame: %v", got.err)
	}
}

// A method the worker does not accept makes it exit with code 4, taking every call
// in flight with it. The host refuses it first, so an invented method is one
// rejected request rather than the end of the session's worker.
func TestUnknownMethodIsRefusedLocally(t *testing.T) {
	h := newHarness(t)
	h.ready(t)

	for _, method := range []string{"TRACE", "get", "", "OPTIONS"} {
		got := await(t, h.send(context.Background(), "m",
			Request{Method: method, Path: "/api/documents"}))
		if !hasCode(got.err, CodeInternal) {
			t.Fatalf("method %q = %v, want %s", method, got.err, CodeInternal)
		}
	}
	h.expectNoFrame(t)

	// The worker still serves after the refusals.
	done := h.send(context.Background(), "after", Request{Method: "PATCH", Path: "/api/documents"})
	if frame := h.expectCall(t); frame.Method != "PATCH" {
		t.Fatalf("frame = %+v, want the accepted method", frame)
	}
	h.result(t, "after", 200, `{}`)
	if got := await(t, done); got.err != nil {
		t.Fatalf("after the refusals: %v", got.err)
	}
}

func TestEmptyIDIsRefused(t *testing.T) {
	h := newHarness(t)
	got := await(t, h.send(context.Background(), "", get("/api/documents")))
	if !hasCode(got.err, CodeInternal) {
		t.Fatalf("err = %v, want %s", got.err, CodeInternal)
	}
	h.expectNoFrame(t)
}

// A5: a cancel for an id that never becomes a call is bounded, and evicted
// oldest-first — the same rule the worker uses for its own tombstones.
func TestTombstoneOrderIsOldestFirst(t *testing.T) {
	h := newHarness(t)
	h.ready(t)
	h.bridge.Cancel("first")
	h.bridge.Cancel("second")
	h.bridge.Cancel("first") // a repeated cancel does not reorder

	h.bridge.mu.Lock()
	order := append([]string(nil), h.bridge.tombOrder...)
	h.bridge.mu.Unlock()
	if len(order) != 2 || order[0] != "first" || order[1] != "second" {
		t.Fatalf("tombstone order = %v, want [first second]", order)
	}
}
