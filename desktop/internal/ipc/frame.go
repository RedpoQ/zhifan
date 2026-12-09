package ipc

import (
	"bufio"
	"bytes"
	"encoding/json"
	"errors"
	"fmt"
)

// One frame is one line of JSON, UTF-8, terminated by LF (protocol §3). stdout
// carries frames only; a library that prints there corrupts the stream, which is
// why the worker points fd 1 at stderr before importing the app.

const (
	opReady    = "ready"
	opCall     = "call"
	opResult   = "result"
	opError    = "error"
	opCancel   = "cancel"
	opShutdown = "shutdown"
)

// callFrame is the wire form of a call. `timeoutMs` is never omitted: the
// resolved budget goes over the wire so the worker gives up at the same moment
// this side does (A7). A worker that kept running an un-timed request would keep
// writing after the caller gave up, which is exactly the write a cancel cannot
// take back.
type callFrame struct {
	Op        string            `json:"op"`
	ID        string            `json:"id"`
	Method    string            `json:"method"`
	Path      string            `json:"path"`
	Query     map[string]string `json:"query,omitempty"`
	JSON      json.RawMessage   `json:"json,omitempty"`
	Form      *Form             `json:"form,omitempty"`
	TimeoutMS uint64            `json:"timeoutMs"`
}

// controlFrame is a frame that carries only an id (`cancel`), or nothing at all
// (`shutdown`).
type controlFrame struct {
	Op string `json:"op"`
	ID string `json:"id,omitempty"`
}

// encodeFrame marshals one frame and terminates it, so a writer needs no
// knowledge of the protocol.
func encodeFrame(value any) ([]byte, error) {
	data, err := json.Marshal(value)
	if err != nil {
		return nil, err
	}
	return append(data, '\n'), nil
}

// workerFrame is the union of the three frames the worker writes. Every field
// is decoded leniently and validated per op in parseFrame, because a missing
// required field is a protocol failure of that one frame, not of the bridge.
type workerFrame struct {
	Op          string     `json:"op"`
	Protocol    *uint64    `json:"protocol"`
	PID         *uint64    `json:"pid"`
	ID          string     `json:"id"`
	Status      *uint64    `json:"status"`
	ContentType string     `json:"contentType"`
	Body        string     `json:"body"`
	Encoding    string     `json:"encoding"`
	Error       *frameFail `json:"error"`
}

type frameFail struct {
	Code    string `json:"code"`
	Message string `json:"message"`
}

// message is one decoded worker frame, already checked for its op's required
// fields. Fields an op does not use stay zero.
type message struct {
	op       string
	protocol uint32
	pid      int
	id       string
	result   Result
	failCode string
	failText string
}

// parseFrame decodes and validates one frame.
func parseFrame(line []byte) (message, error) {
	var frame workerFrame
	if err := json.Unmarshal(line, &frame); err != nil {
		return message{}, fmt.Errorf("invalid JSON frame: %w", err)
	}
	switch frame.Op {
	case opReady:
		if frame.Protocol == nil {
			return message{}, errors.New("ready frame is missing numeric field 'protocol'")
		}
		msg := message{op: opReady, protocol: uint32(*frame.Protocol)}
		if frame.PID != nil {
			msg.pid = int(*frame.PID)
		}
		return msg, nil
	case opResult:
		if frame.ID == "" {
			return message{}, errors.New("result frame is missing string field 'id'")
		}
		if frame.Status == nil {
			return message{}, errors.New("result frame is missing numeric field 'status'")
		}
		if *frame.Status > 999 {
			return message{}, errors.New("result frame status is out of range")
		}
		return message{
			op: opResult,
			id: frame.ID,
			result: Result{
				Status:      int(*frame.Status),
				ContentType: frame.ContentType,
				Body:        frame.Body,
				Encoding:    frame.Encoding,
			},
		}, nil
	case opError:
		if frame.ID == "" {
			return message{}, errors.New("error frame is missing string field 'id'")
		}
		if frame.Error == nil {
			return message{}, errors.New("error frame is missing 'error'")
		}
		if frame.Error.Code == "" {
			return message{}, errors.New("error frame is missing string field 'error.code'")
		}
		return message{
			op:       opError,
			id:       frame.ID,
			failCode: frame.Error.Code,
			failText: frame.Error.Message,
		}, nil
	default:
		return message{}, fmt.Errorf("unknown worker frame op %q", frame.Op)
	}
}

// readBufferBytes is the read buffer of the frame reader. It is a buffer size,
// not a frame limit; a frame is accumulated across as many reads as it needs.
const readBufferBytes = 64 << 10

// readFrame reads one LF-terminated frame from r.
//
// The returned line has its terminator removed and is capped at MaxFrameBytes:
// the protocol fixes 32 MiB per frame in both directions (§3, A2), so a longer
// line is a broken worker rather than a business answer. Such a line is consumed
// and reported as oversize so the stream stays framed; the bridge counts it.
//
// A stream that ends in the middle of a frame is an error, not a short frame: the
// host never guesses where a frame ends (protocol §3, "不跳过、不猜边界").
func readFrame(r *bufio.Reader) (line []byte, oversize bool, err error) {
	var buf []byte
	for {
		chunk, chunkErr := r.ReadSlice('\n')
		if len(chunk) > 0 {
			if len(buf)+len(chunk) > MaxFrameBytes {
				oversize = true
				buf = nil
			} else {
				buf = append(buf, chunk...)
			}
		}
		if errors.Is(chunkErr, bufio.ErrBufferFull) {
			continue
		}
		if chunkErr != nil {
			return nil, false, chunkErr
		}
		break
	}
	if oversize {
		return nil, true, nil
	}
	buf = bytes.TrimSuffix(buf, []byte{'\n'})
	buf = bytes.TrimSuffix(buf, []byte{'\r'})
	return buf, false, nil
}
