package ipc

import (
	"bufio"
	"context"
	"errors"
	"fmt"
	"io"
	"sync"
	"time"
)

// Bridge is the host end of one worker generation: the pipes, the pending table,
// the cancel tombstones and the ready slot of exactly one Python process.
//
// A generation is isolated structurally, not by timing: a replaced worker's
// stdout reaching EOF fails the requests registered on *its* bridge, and a new
// worker is served by a new bridge (N5/A11). Nothing a previous generation still
// owns can be inherited, cleared or released by this one.
//
// Every request reaches exactly one terminal state (N9): a result, a protocol
// error, a timeout, a cancel, or the generation ending. Whichever of the reader,
// a cancel, the deadline, the caller's context or a write failure gets there
// first owns it; every later attempt is ignored, and a frame for an id nobody
// waits for is dropped and counted (N6/A4).
type Bridge struct {
	generation uint64

	// The handshake slot: settled once, by the worker's `ready` or by the
	// generation ending, and never afterwards.
	readyOnce sync.Once
	ready     chan struct{}
	readyErr  error

	// exitedOnce bounds the end of the generation: the first of EOF, a write
	// failure or an explicit Close settles it, and the rest are no-ops.
	exitedOnce sync.Once
	exited     chan struct{}
	stdin      io.WriteCloser
	outbox     *outbox

	mu         sync.Mutex
	pending    map[string]*call
	tombstones map[string]struct{}
	tombOrder  []string
	sawExit    bool
	dropped    uint64
	malformed  uint64
}

// outboxDepth bounds the frames queued for a worker that is reading slowly. It is
// far above the number of calls a page keeps in flight at once, so a queued frame
// is the exception; the bound exists so a wedged worker cannot turn into
// unbounded memory.
const outboxDepth = 128

// call is one pending request: its single terminal state, and the channel a
// waiter blocks on until that state is set.
type call struct {
	once sync.Once
	done chan struct{}
	res  Result
	err  error
}

func newCall() *call { return &call{done: make(chan struct{})} }

// complete sets the terminal state. The second and later calls are ignored,
// which is what makes "exactly once" hold without a lock held by the waiter.
func (c *call) complete(res Result, err error) {
	c.once.Do(func() {
		c.res, c.err = res, err
		close(c.done)
	})
}

func (c *call) outcome() (Result, error) { return c.res, c.err }

// New starts the bridge of one worker generation.
//
// stdin is the worker's write end and stdout its read end. Both belong to this
// generation alone: closing stdin is what releases a worker blocked in readline,
// and stdout reaching EOF is what ends the generation.
func New(generation uint64, stdin io.WriteCloser, stdout io.Reader) *Bridge {
	b := &Bridge{
		generation: generation,
		ready:      make(chan struct{}),
		exited:     make(chan struct{}),
		stdin:      stdin,
		outbox:     newOutbox(outboxDepth),
		pending:    make(map[string]*call),
		tombstones: make(map[string]struct{}),
	}
	go b.writeLoop()
	go b.readLoop(stdout)
	return b
}

// Generation is the ordinal of the worker this bridge belongs to. It only ever
// increases, and M3's diagnostics label frames and failures with it.
func (b *Bridge) Generation() uint64 { return b.generation }

// Stats is a snapshot for the host's diagnostics (M3 consumes it).
type Stats struct {
	// Generation is the worker this bridge belongs to.
	Generation uint64
	// Pending is how many calls are waiting for an answer.
	Pending int
	// Exited reports whether this generation has ended.
	Exited bool
	// DroppedFrames counts frames the bridge refused to deliver: the id was
	// unknown, or the call it names had already reached its terminal state. A
	// late answer is dropped, never reassigned (N6).
	DroppedFrames uint64
	// MalformedFrames counts lines the bridge could not decode, plus frames
	// above MaxFrameBytes. One bad frame does not end the generation.
	MalformedFrames uint64
}

// Stats returns the current counters.
func (b *Bridge) Stats() Stats {
	b.mu.Lock()
	defer b.mu.Unlock()
	return Stats{
		Generation:      b.generation,
		Pending:         len(b.pending),
		Exited:          b.sawExit,
		DroppedFrames:   b.dropped,
		MalformedFrames: b.malformed,
	}
}

// Exited reports whether this generation has ended.
func (b *Bridge) Exited() bool {
	b.mu.Lock()
	defer b.mu.Unlock()
	return b.sawExit
}

// WaitReady waits for the handshake and reports its outcome.
//
// The call is what fails the generation, not the wait: a worker that exits during
// the handshake fails it here, and a worker that never answers in time is left to
// the caller to shut down.
func (b *Bridge) WaitReady(ctx context.Context, budget time.Duration) error {
	if budget < 0 {
		budget = 0
	}
	timer := time.NewTimer(budget)
	defer timer.Stop()
	select {
	case <-b.ready:
		return b.readyErr
	case <-ctx.Done():
		return errCancelled
	case <-timer.C:
		return fmt.Errorf("backend worker did not report ready within %s", budget)
	}
}

// settleReady records the handshake outcome once. A worker that reports ready
// twice, or ready after it already exited, does not overwrite the first answer.
func (b *Bridge) settleReady(err error) {
	b.readyOnce.Do(func() {
		b.readyErr = err
		close(b.ready)
	})
}

// Send sends one business request and waits for its terminal state.
//
// The path is validated here, on the host side, before it reaches the worker (A1):
// the page must not be able to reach anything outside `/api/`.
func (b *Bridge) Send(ctx context.Context, id string, req Request) (Result, error) {
	if err := ValidatePath(req.Path); err != nil {
		return Result{}, err
	}
	return b.send(ctx, id, req)
}

// SendHealth performs the internal `/health` probe.
//
// It is a lifecycle signal, not a business call, which is why it is the one way
// to reach a path outside `/api/`. M3's `check_backend_health` uses it and then
// checks the response identity itself (A10).
func (b *Bridge) SendHealth(ctx context.Context, id string, budget time.Duration) (Result, error) {
	if budget <= 0 {
		budget = HealthTimeout
	}
	ms := uint64(budget / time.Millisecond)
	if ms == 0 {
		ms = 1
	}
	return b.send(ctx, id, Request{Method: "GET", Path: HealthPath, TimeoutMS: &ms})
}

// send is Send without the path rule, shared with SendHealth.
func (b *Bridge) send(ctx context.Context, id string, req Request) (Result, error) {
	if id == "" {
		return Result{}, Errorf(CodeInternal, "request id is empty")
	}
	if err := checkRequestShape(req); err != nil {
		return Result{}, err
	}
	if b.Exited() {
		return Result{}, exitError()
	}

	timeout := EffectiveTimeout(req)
	deadline := time.Now().Add(timeout)

	// The handshake comes first: a frame written before the worker reports ready
	// is answered by nobody. One budget covers both, so a call cannot spend 30 s
	// on the handshake and then its own timeout on top (A6/A7).
	readyBudget := time.Until(deadline)
	if readyBudget > ReadyTimeout {
		readyBudget = ReadyTimeout
	}
	if err := b.WaitReady(ctx, readyBudget); err != nil {
		if IsCancelled(err) {
			return Result{}, err
		}
		var coded *Error
		if errors.As(err, &coded) {
			// The generation ended while this call was waiting for its
			// handshake; that failure is already the right one.
			return Result{}, coded
		}
		if b.Exited() {
			return Result{}, Errorf(CodeBackendExited, "%s", err.Error())
		}
		return Result{}, Errorf(CodeBackendStartFailed, "%s", err.Error())
	}

	// A cancel may arrive before the call it belongs to (A5).
	if b.takeTombstone(id) {
		return Result{}, errCancelled
	}

	waiter := newCall()
	b.mu.Lock()
	if _, duplicate := b.pending[id]; duplicate {
		b.mu.Unlock()
		return Result{}, Errorf(CodeInternal, "duplicate request id")
	}
	b.pending[id] = waiter
	b.mu.Unlock()

	// A cancel that landed between the look above and this registration is only
	// in the tombstone set. Without this second look the withdrawn call would run
	// to completion and report success. The frame was never sent, so the worker
	// is not told either.
	if b.takeTombstone(id) {
		b.settle(id, waiter, Result{}, errCancelled)
		<-waiter.done
		return waiter.outcome()
	}

	b.queueCall(id, req, timeout, waiter, deadline)

	timer := time.NewTimer(time.Until(deadline))
	defer timer.Stop()
	select {
	case <-waiter.done:
	case <-timer.C:
		// Answer this side first, then tell the worker, so the page never waits
		// for a worker that is still running the request (N4).
		if b.settle(id, waiter, Result{}, Errorf(CodeTimeout,
			"request timed out after %d ms", timeout.Milliseconds())) {
			b.queueControl(opCancel, id)
		}
	case <-ctx.Done():
		if b.settle(id, waiter, Result{}, errCancelled) {
			b.queueControl(opCancel, id)
		}
	}
	<-waiter.done
	return waiter.outcome()
}

// queueCall encodes and queues the call frame, settling the waiter with the coded
// failure when it cannot be sent.
func (b *Bridge) queueCall(id string, req Request, timeout time.Duration, waiter *call, deadline time.Time) {
	frame, err := encodeFrame(callFrame{
		Op:        opCall,
		ID:        id,
		Method:    req.Method,
		Path:      req.Path,
		Query:     req.Query,
		JSON:      req.JSON,
		Form:      req.Form,
		TimeoutMS: uint64(timeout / time.Millisecond),
	})
	if err != nil {
		b.settle(id, waiter, Result{}, Errorf(CodeInternal, "%s", err.Error()))
		return
	}
	// Refused locally so the worker never sees it: its own answer to an oversized
	// frame is to exit with code 3, which would end every request in flight (A2).
	if len(frame) > MaxFrameBytes {
		b.settle(id, waiter, Result{}, Errorf(CodeTooLarge,
			"request frame exceeds %d MiB", MaxFrameBytes>>20))
		return
	}
	if err := b.outbox.pushBefore(frame, deadline); err != nil {
		b.settle(id, waiter, Result{}, err)
	}
}

// Cancel withdraws one request (A4/A5).
//
// The order is the contract's: this side answers first and the worker is told
// afterwards, so a caller is never left waiting for a worker that may not read
// the cancel frame for milliseconds (protocol §4.5).
func (b *Bridge) Cancel(id string) {
	if id == "" {
		return
	}
	b.mu.Lock()
	waiter, pending := b.pending[id]
	if pending {
		delete(b.pending, id)
	}
	b.mu.Unlock()
	if pending {
		waiter.complete(Result{}, errCancelled)
		b.queueControl(opCancel, id)
		return
	}
	// The cancel beat the call it belongs to. Frames are correlated by id alone,
	// so forgetting it here would let the very next call with this id run the
	// request the caller just withdrew.
	b.mu.Lock()
	b.rememberTombstone(id)
	b.mu.Unlock()
}

// settle moves a call to its terminal state if this caller still owns it.
//
// Ownership is the pending entry itself: the first of the reader, a cancel, the
// deadline, the caller's context and a write failure to remove the id owns the
// state, and the rest find it gone.
func (b *Bridge) settle(id string, waiter *call, res Result, err error) bool {
	b.mu.Lock()
	owned := b.pending[id] == waiter
	if owned {
		delete(b.pending, id)
	}
	b.mu.Unlock()
	if !owned {
		return false
	}
	waiter.complete(res, err)
	return true
}

// deliver hands an answered call its result. An id nobody waits for is dropped
// and counted: it is either unknown, or its call already finished (N6).
func (b *Bridge) deliver(id string, res Result, err error) {
	b.mu.Lock()
	waiter, ok := b.pending[id]
	if ok {
		delete(b.pending, id)
	} else {
		b.dropped++
	}
	b.mu.Unlock()
	if ok {
		waiter.complete(res, err)
	}
}

// rememberTombstone records a cancel for an id whose call has not arrived.
//
// The set is bounded because a cancel for an id that never becomes a call must
// not grow this record for the life of the worker. Eviction is oldest-first, the
// same rule the worker uses, and 256 is far above the number of requests in
// flight at once, so a real pairing is never evicted (A5).
func (b *Bridge) rememberTombstone(id string) {
	if _, recorded := b.tombstones[id]; recorded {
		return
	}
	b.tombstones[id] = struct{}{}
	b.tombOrder = append(b.tombOrder, id)
	for len(b.tombOrder) > CancelTombstoneLimit {
		victim := b.tombOrder[0]
		b.tombOrder = b.tombOrder[1:]
		delete(b.tombstones, victim)
	}
}

// takeTombstone consumes a recorded cancel.
func (b *Bridge) takeTombstone(id string) bool {
	b.mu.Lock()
	defer b.mu.Unlock()
	if _, recorded := b.tombstones[id]; !recorded {
		return false
	}
	delete(b.tombstones, id)
	// The id stays in tombOrder until it is popped; popping an id that is no
	// longer in the set is a no-op, so the order stays a hint rather than an
	// index.
	return true
}

// queueControl sends a frame that carries only an id or nothing. It is best
// effort: a worker that is not reading is one this side has already answered, and
// the call's own budget went over the wire with it, so the request cannot outlive
// the withdrawal on the worker's side either.
func (b *Bridge) queueControl(op, id string) {
	frame, err := encodeFrame(controlFrame{Op: op, ID: id})
	if err != nil {
		return
	}
	b.outbox.tryPush(frame)
}

// Shutdown asks the worker to quit and releases the pipe behind the frame.
//
// Two things make the quit orderly and neither can be lost: the shutdown frame
// asks for the ordered convergence path, and the closed pipe still ends a worker
// that never read it, because its read loop breaks on EOF and converges the same
// way. The writer sends every frame already queued — including this one when
// there was room — and closes stdin last, so a close never races a call frame.
func (b *Bridge) Shutdown() {
	if frame, err := encodeFrame(controlFrame{Op: opShutdown}); err == nil {
		b.outbox.tryPush(frame)
	}
	b.outbox.stop()
}

// Close ends the generation from this side, failing every request still waiting.
//
// The read loop does this by itself at EOF. A stop path that killed the worker
// calls it so no request waits for a pipe that will never answer.
func (b *Bridge) Close() { b.failAll(exitError()) }

// Done is closed when this generation ends, whatever ended it.
func (b *Bridge) Done() <-chan struct{} { return b.exited }

// exitError is the failure of a generation that is gone.
func exitError() *Error {
	return Errorf(CodeBackendExited, "backend worker exited")
}

// failAll ends the generation: every pending request fails, the handshake slot
// fails if it was still open, and the writer stops. The first caller settles it;
// the rest are no-ops.
func (b *Bridge) failAll(err *Error) {
	b.exitedOnce.Do(func() {
		b.mu.Lock()
		waiters := make([]*call, 0, len(b.pending))
		for id, waiter := range b.pending {
			waiters = append(waiters, waiter)
			delete(b.pending, id)
		}
		b.sawExit = true
		b.mu.Unlock()
		for _, waiter := range waiters {
			waiter.complete(Result{}, err)
		}
		// A start that is still waiting for `ready` learns the worker is gone
		// instead of waiting out its 30 s budget.
		b.settleReady(err)
		// The writer is done too: nothing it could still write has a reader.
		b.outbox.close()
		close(b.exited)
	})
}

// readLoop is the single reader of the worker's stdout.
func (b *Bridge) readLoop(stdout io.Reader) {
	if stdout == nil {
		b.failAll(exitError())
		return
	}
	reader := bufio.NewReaderSize(stdout, readBufferBytes)
	for {
		line, oversize, err := readFrame(reader)
		if err != nil {
			break
		}
		if oversize {
			b.countMalformed()
			continue
		}
		b.handleFrame(line)
	}
	b.failAll(exitError())
}

// handleFrame routes one decoded frame.
func (b *Bridge) handleFrame(line []byte) {
	frame, err := parseFrame(line)
	if err != nil {
		// One undecodable frame is logged and counted, not fatal: the stream is
		// still framed, so the frames after it are still answerable.
		b.countMalformed()
		return
	}
	switch frame.op {
	case opReady:
		if frame.protocol == ProtocolVersion {
			b.settleReady(nil)
			return
		}
		b.settleReady(fmt.Errorf("unsupported IPC protocol %d", frame.protocol))
	case opResult:
		b.deliver(frame.id, frame.result, nil)
	case opError:
		b.deliver(frame.id, Result{}, &Error{Code: frame.failCode, Message: frame.failText})
	}
}

func (b *Bridge) countMalformed() {
	b.mu.Lock()
	b.malformed++
	b.mu.Unlock()
}

// writeLoop is the single writer of the worker's stdin.
//
// One goroutine owns the pipe, so two calls can never interleave half a frame.
// It also owns closing stdin, because a close from another goroutine would race a
// frame being written.
func (b *Bridge) writeLoop() {
	for {
		frame, stop, ok := b.outbox.next()
		if !ok {
			return
		}
		if stop {
			if b.stdin != nil {
				_ = b.stdin.Close()
			}
			return
		}
		if b.stdin == nil {
			b.failAll(exitError())
			return
		}
		if _, err := b.stdin.Write(frame); err != nil {
			b.failAll(Errorf(CodeBackendExited, "failed to write to backend worker: %s", err.Error()))
			return
		}
	}
}

// allowedMethods is the set a call frame may name. The protocol lists them and the
// worker refuses any other, by exiting with code 4 — it does not skip a frame or
// guess a boundary (§3). A shape the host can see is therefore the host's to
// refuse: otherwise one page request with a method it invented would end the
// worker and every request in flight with it.
var allowedMethods = map[string]bool{
	"GET": true, "POST": true, "PUT": true, "PATCH": true, "DELETE": true,
}

// checkRequestShape enforces, before a frame is built, everything the worker would
// answer by leaving: the method it accepts, the mutually exclusive body shapes
// (A3), and a file's *decoded* size, which is what the limit bounds.
func checkRequestShape(req Request) error {
	if !allowedMethods[req.Method] {
		return Errorf(CodeInternal, "method must be one of GET, POST, PUT, PATCH, DELETE")
	}
	if req.JSON != nil && req.Form != nil {
		return Errorf(CodeInternal, "json and form are mutually exclusive")
	}
	if req.Form == nil || req.Form.File == nil {
		return nil
	}
	decoded, ok := base64DecodedLength(req.Form.File.Base64)
	if !ok {
		return Errorf(CodeInternal, "form.file.base64 has an invalid length")
	}
	if decoded > MaxUploadBytes {
		return Errorf(CodeTooLarge, "decoded upload exceeds %d MiB", MaxUploadBytes>>20)
	}
	return nil
}

// base64DecodedLength is the decoded size of a base64 string, without decoding
// it: a 24 MiB limit checked by decoding would itself allocate 32 MiB per call.
func base64DecodedLength(encoded string) (int, bool) {
	if encoded == "" {
		return 0, true
	}
	if len(encoded)%4 != 0 {
		return 0, false
	}
	padding := 0
	for i := len(encoded) - 1; i >= 0 && encoded[i] == '='; i-- {
		padding++
	}
	if padding > 2 {
		return 0, false
	}
	return len(encoded)/4*3 - padding, true
}
