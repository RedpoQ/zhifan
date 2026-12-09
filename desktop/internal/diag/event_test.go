package diag

import (
	"math"
	"sort"
	"strings"
	"testing"
	"time"
)

// allEvents is every persistable event, including each flagged variant and the
// worst-case counts. A new constructor in event.go belongs here: this table is
// what makes the "every event renders a distinguishable line" check cover the
// whole vocabulary instead of the events someone remembered.
func allEvents() []Event {
	return []Event{
		ProcessStart(),
		StateInit(),
		WindowsJobInit(),
		AppBuild(),
		SetupEntered(),
		SetupWindowCount(0),
		SetupWindowCount(math.MaxUint64),
		SetupWindowReused(),
		SetupWindowCreated(),
		SetupWindowCreateFailed(),
		SetupWindowShown(true),
		SetupWindowShown(false),
		SetupWindowFocused(true),
		SetupWindowFocused(false),
		SetupCompleted(),
		BackendAutostartBegin(),
		BackendAutostartFinished(true),
		BackendAutostartFinished(false),
		WindowCloseRequested(),
		WindowDestroyed(),
		AppExitRequested(),
		WindowStateMonitorsFailed(),
		WindowStatePersistFailed(),
		WindowStateRestoreFailed(StepPosition),
		WindowStateRestoreFailed(StepSize),
		WindowStateRestoreFailed(StepMaximize),
		FrontendWorkspaceVisible(),
		FrontendSettled(true, 0),
		FrontendSettled(false, math.MaxUint64),
		ProcessExit(),
	}
}

const testStamp = "2026-01-02T03:04:05.678Z"

// A13: what reaches the file is a static code plus, at most, digits, booleans and
// a static step label. Anything else — a path, a URL, a header, an error message
// — would show up here as a character nothing in the vocabulary can produce.
func TestRenderedLinesAreStaticCodesPlusSafeScalars(t *testing.T) {
	events := allEvents()
	if len(events) != 30 {
		t.Fatalf("%d events, want 30: a new constructor needs a row in allEvents", len(events))
	}
	payloads := make([]string, 0, len(events))
	for _, event := range events {
		line, ok := event.Line(testStamp)
		if !ok {
			t.Fatalf("%s: not persistable", event.Code())
		}
		if !strings.HasSuffix(line, "\n") {
			t.Errorf("%s: line does not end in a newline: %q", event.Code(), line)
		}
		if strings.Count(line, "\n") != 1 {
			t.Errorf("%s: line must be exactly one line: %q", event.Code(), line)
		}
		payload := strings.TrimSuffix(strings.TrimPrefix(line, testStamp+" "), "\n")
		for _, r := range payload {
			if r >= 'a' && r <= 'z' || r >= 'A' && r <= 'Z' || r >= '0' && r <= '9' {
				continue
			}
			if r == '.' || r == '_' || r == ' ' || r == '=' {
				continue
			}
			t.Errorf("%s: unexpected character %q in persisted payload %q", event.Code(), r, payload)
		}
		if len(payload) > 64 {
			t.Errorf("%s: persisted payload must stay short: %q", event.Code(), payload)
		}
		for _, r := range event.Code() {
			if r >= 'a' && r <= 'z' || r >= '0' && r <= '9' || r == '.' || r == '_' {
				continue
			}
			t.Errorf("event code must be a stable lowercase identifier: %q", event.Code())
		}
		payloads = append(payloads, payload)
	}

	// Events may share a code only when a safe field tells them apart (`ok=`,
	// `step=`); no two events may render identically.
	unique := append([]string(nil), payloads...)
	sort.Strings(unique)
	for i := 1; i < len(unique); i++ {
		if unique[i] == unique[i-1] {
			t.Errorf("two events render the same line: %q", unique[i])
		}
	}
}

func TestSafeFieldsAreCountsFlagsAndStaticSteps(t *testing.T) {
	line, _ := SetupWindowCount(3).Line(testStamp)
	if !strings.Contains(line, " count=3") {
		t.Errorf("count field: %q", line)
	}
	line, _ = SetupWindowShown(false).Line(testStamp)
	if !strings.Contains(line, " ok=false") {
		t.Errorf("flag field: %q", line)
	}
	line, _ = WindowStateRestoreFailed(StepMaximize).Line(testStamp)
	if !strings.Contains(line, " step=maximize") {
		t.Errorf("step field: %q", line)
	}
	// A step value nobody defined renders a static label, never caller text.
	line, _ = WindowStateRestoreFailed(Step(99)).Line(testStamp)
	if !strings.Contains(line, " step=unknown") {
		t.Errorf("unknown step: %q", line)
	}
}

// #272: the settled marker carries exactly two safe scalars — a result flag and a
// read count — so a failed read stays distinguishable from a shell that never got
// ready.
func TestFrontendSettledCarriesOnlyTheResultFlagAndReadCount(t *testing.T) {
	cases := []struct {
		event Event
		want  string
	}{
		{FrontendSettled(true, 3), testStamp + " INFO frontend.settled ok=true requests=3\n"},
		{FrontendSettled(false, 3), testStamp + " WARN frontend.settled ok=false requests=3\n"},
		{FrontendSettled(false, 0), testStamp + " WARN frontend.settled ok=false requests=0\n"},
	}
	lines := make([]string, 0, len(cases))
	for _, c := range cases {
		line, ok := c.event.Line(testStamp)
		if !ok {
			t.Fatalf("%v: not persistable", c.event)
		}
		if line != c.want {
			t.Errorf("line = %q, want %q", line, c.want)
		}
		lines = append(lines, line)
	}
	if lines[1] == lines[2] {
		t.Error("a failed read and a shell that never got ready must not render the same line")
	}
}

func TestTimestampIsFixedWidthAndUTC(t *testing.T) {
	cases := []struct {
		when time.Time
		want string
	}{
		{time.Unix(0, 0), "1970-01-01T00:00:00.000Z"},
		{time.Date(2023, 11, 14, 22, 13, 20, 123_000_000, time.UTC), "2023-11-14T22:13:20.123Z"},
		// A leap day, to pin the calendar conversion.
		{time.Date(2024, 2, 29, 0, 0, 0, 0, time.UTC), "2024-02-29T00:00:00.000Z"},
	}
	for _, c := range cases {
		got := c.when.UTC().Format(StampLayout)
		if got != c.want {
			t.Errorf("stamp(%v) = %q, want %q", c.when, got, c.want)
		}
		if len(got) != 24 {
			t.Errorf("timestamp width must stay fixed: %q", got)
		}
	}
}

func TestLevelsAreClosedToInfoWarnError(t *testing.T) {
	if got := []string{LevelInfo.Label(), LevelWarn.Label(), LevelError.Label()}; got[0] != "INFO" || got[1] != "WARN" || got[2] != "ERROR" {
		t.Errorf("labels = %v", got)
	}
	if !(LevelWarn > LevelInfo && LevelError > LevelWarn) {
		t.Error("levels must order Info < Warn < Error")
	}
	// A failure is never persisted as INFO.
	if SetupWindowCreateFailed().Level() != LevelError {
		t.Error("a failed window creation must be an error")
	}
	if WindowStatePersistFailed().Level() != LevelWarn {
		t.Error("a failed state write must be a warning")
	}
	if SetupWindowShown(false).Level() != LevelWarn {
		t.Error("a window that did not show must be a warning")
	}
	if BackendAutostartFinished(true).Level() != LevelInfo {
		t.Error("a successful autostart is information")
	}
	if ProcessStart().Level() != LevelInfo {
		t.Error("process.start is information")
	}
}

// The zero Event is not persistable: a line must name an event, so a caller
// cannot write a blank or half-built line.
func TestOnlyConstructedEventsArePersistable(t *testing.T) {
	var zero Event
	if zero.Valid() {
		t.Fatal("the zero Event must not be valid")
	}
	if line, ok := zero.Line(testStamp); ok {
		t.Fatalf("the zero Event rendered %q", line)
	}
	if !ProcessStart().Valid() {
		t.Fatal("a constructed event must be valid")
	}
}
