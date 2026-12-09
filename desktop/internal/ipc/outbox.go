package ipc

import (
	"sync"
	"time"
)

// outbox is the queue between the callers and the one goroutine that owns the
// worker's stdin.
//
// It is a queue rather than an unbuffered channel so that a caller never blocks
// indefinitely on a worker that is reading slowly, and it is bounded so that such
// a worker cannot turn into unbounded memory. Push waits while the queue is full
// and returns the generation's failure once it is closed, which is what a call
// frame pushed after the worker exited needs to hear.
//
// A mutex and a condition variable rather than a buffered channel: a channel
// cannot be closed while a sender is blocked on it, and "the worker died while a
// caller was queueing a frame" is exactly the state this queue has to survive.
type outbox struct {
	limit int

	mu       sync.Mutex
	room     *sync.Cond
	items    [][]byte
	head     int
	stopping bool
	closed   bool
}

// newOutbox builds a queue that holds at most limit frames.
func newOutbox(limit int) *outbox {
	q := &outbox{limit: limit}
	q.room = sync.NewCond(&q.mu)
	return q
}

// push queues one frame. It blocks while the queue is full, and reports the
// generation's failure instead of queueing once the queue is closed or a stop is
// already pending, so a frame never lands behind the close that releases the pipe.
func (q *outbox) push(frame []byte) error {
	q.mu.Lock()
	defer q.mu.Unlock()
	for {
		if q.closed || q.stopping {
			return exitError()
		}
		if q.size() < q.limit {
			break
		}
		q.room.Wait()
	}
	q.items = append(q.items, frame)
	q.room.Broadcast()
	return nil
}

// pushBefore queues one frame and gives up at the deadline instead of waiting
// behind a worker that stopped reading its pipe.
//
// A call frame must not be dropped, but a caller with a deadline must also not be
// parked here for ever: `queueCall` used to wait on the condition variable before
// its timeout was ever armed, so a wedged worker turned every later call into a
// hang with no IPC_TIMEOUT (N4).
//
// A condition variable cannot be selected on, so the deadline is enforced by
// waking the waiters when it passes; the loop then re-checks the clock and leaves.
func (q *outbox) pushBefore(frame []byte, deadline time.Time) error {
	if deadline.IsZero() {
		return q.push(frame)
	}
	stop := make(chan struct{})
	defer close(stop)
	go func() {
		wait := time.Until(deadline)
		if wait <= 0 {
			q.room.Broadcast()
			return
		}
		timer := time.NewTimer(wait)
		defer timer.Stop()
		select {
		case <-timer.C:
			q.room.Broadcast()
		case <-stop:
		}
	}()

	q.mu.Lock()
	defer q.mu.Unlock()
	for {
		if q.closed || q.stopping {
			return exitError()
		}
		if q.size() < q.limit {
			break
		}
		if time.Now().After(deadline) {
			return Errorf(CodeTimeout, "the worker stopped accepting frames")
		}
		q.room.Wait()
	}
	q.items = append(q.items, frame)
	q.room.Broadcast()
	return nil
}

// tryPush queues one frame only if there is room right now.
//
// Control frames use it: a cancel or a shutdown notice is best effort, and a
// caller that has already answered its request must not be held behind a worker
// that is not reading its pipe. A call frame is never dropped like this — dropping
// it would leave the caller waiting for an answer nobody was asked for.
func (q *outbox) tryPush(frame []byte) bool {
	q.mu.Lock()
	defer q.mu.Unlock()
	if q.closed || q.stopping || q.size() >= q.limit {
		return false
	}
	q.items = append(q.items, frame)
	q.room.Broadcast()
	return true
}

// stop queues a marker: the writer closes the pipe once every frame ahead of it is
// written, and nothing can be queued behind it.
func (q *outbox) stop() {
	q.mu.Lock()
	if !q.closed && !q.stopping {
		q.stopping = true
		q.items = append(q.items, nil)
	}
	q.room.Broadcast()
	q.mu.Unlock()
}

// close ends the queue: waiters fail, and the writer returns after the frame it is
// writing.
func (q *outbox) close() {
	q.mu.Lock()
	q.closed = true
	q.room.Broadcast()
	q.mu.Unlock()
}

// next pops the oldest item. The third result reports whether there was one; stop
// reports whether the item is the stop marker, in which case frame is nil.
func (q *outbox) next() (frame []byte, stop bool, ok bool) {
	q.mu.Lock()
	defer q.mu.Unlock()
	for {
		if q.closed {
			return nil, false, false
		}
		if q.size() > 0 {
			frame = q.items[q.head]
			q.items[q.head] = nil
			q.head++
			if q.head == len(q.items) {
				q.items = q.items[:0]
				q.head = 0
			}
			q.room.Broadcast()
			if frame == nil {
				return nil, true, true
			}
			return frame, false, true
		}
		q.room.Wait()
	}
}

// size is how many frames are queued. The caller holds q.mu.
func (q *outbox) size() int { return len(q.items) - q.head }
