//go:build windows

package proctree_test

import (
	"testing"
	"time"

	"golang.org/x/sys/windows"
)

// The cooperative request reaches every generation, so a well-behaved tree leaves
// without a hard kill.
//
// On Windows the request is CTRL_BREAK to the tree's console process group, which
// only a host with a console can send: the release desktop window has none and
// relies on the grace window alone. The test therefore skips on a host without a
// console instead of pretending the signal was exercised.
func TestCooperativeRequestEndsTheTreeWithoutEscalation(t *testing.T) {
	if !hasConsole() {
		t.Skip("this host has no console, so no CTRL_BREAK can be delivered to the tree")
	}
	tree, fixture := startSupervised(t, fixtureOptions{depth: 3})

	started := time.Now()
	escalated, err := tree.Kill(10 * time.Second)
	if err != nil {
		t.Fatalf("Kill: %v", err)
	}
	if escalated {
		t.Fatal("Kill escalated: CTRL_BREAK did not reach the whole process group")
	}
	if waited := time.Since(started); waited > 5*time.Second {
		t.Fatalf("Kill needed %s to notice a cooperative tree; the grace loop is not polling", waited)
	}
	for level, pid := range fixture.pids {
		if processAlive(pid) {
			t.Fatalf("generation %d (pid %d) survived a cooperative termination", level, pid)
		}
	}
}

// hasConsole reports whether this process is attached to a console, which is what
// GenerateConsoleCtrlEvent needs.
//
// The probe opens CONIN$ rather than asking about stdout: a test run whose output is
// piped has a fully usable console and redirected standard handles, and reading the
// handle instead of the console would skip the check for no reason.
func hasConsole() bool {
	name, err := windows.UTF16PtrFromString("CONIN$")
	if err != nil {
		return false
	}
	console, err := windows.CreateFile(
		name,
		windows.GENERIC_READ|windows.GENERIC_WRITE,
		windows.FILE_SHARE_READ|windows.FILE_SHARE_WRITE,
		nil,
		windows.OPEN_EXISTING,
		0,
		0,
	)
	if err != nil {
		return false
	}
	return windows.CloseHandle(console) == nil
}
