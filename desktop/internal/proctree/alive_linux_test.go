//go:build linux

package proctree_test

import (
	"os"
	"strconv"
	"strings"
	"syscall"
	"testing"
)

// processAlive reports whether pid names a running process.
//
// On Linux the answer comes from /proc, not from signal 0, because a zombie
// answers signal 0 successfully while holding no resources and never appearing in
// a process listing: counting a zombie as alive would turn "the tree is gone" into
// a timing race with the reaper.
func processAlive(pid int) bool {
	if pid <= 0 {
		return false
	}
	state, ok := processState(pid)
	if !ok {
		return false
	}
	return state != 'Z' && state != 'X' && state != 'x'
}

// processState reads the state field of /proc/<pid>/stat.
//
// The command name is in parentheses and may itself contain spaces and
// parentheses, so the fields after it are found from the last ')' rather than by
// splitting the line.
func processState(pid int) (byte, bool) {
	raw, err := os.ReadFile("/proc/" + strconv.Itoa(pid) + "/stat")
	if err != nil {
		return 0, false
	}
	line := string(raw)
	end := strings.LastIndexByte(line, ')')
	if end < 0 || end+2 >= len(line) {
		return 0, false
	}
	return line[end+2], true
}

// killDirectly terminates one process with no containment and no ceremony, which
// is what a test needs to clean up an orphan it is documenting.
func killDirectly(t *testing.T, pid int) {
	t.Helper()
	if err := syscall.Kill(pid, syscall.SIGKILL); err != nil && processAlive(pid) {
		t.Logf("kill pid %d: %v", pid, err)
	}
}

// liveFixturePids returns every process whose command line is the fixture binary.
//
// It scans the process table instead of trusting the tree's own bookkeeping: the
// claim under test is "no residue on the machine", so the evidence has to come
// from the machine.
func liveFixturePids(t *testing.T) []int {
	t.Helper()
	entries, err := os.ReadDir("/proc")
	if err != nil {
		t.Fatalf("read /proc: %v", err)
	}
	var pids []int
	for _, entry := range entries {
		pid, err := strconv.Atoi(entry.Name())
		if err != nil {
			continue
		}
		raw, err := os.ReadFile("/proc/" + entry.Name() + "/cmdline")
		if err != nil || len(raw) == 0 {
			continue
		}
		argv0, _, _ := strings.Cut(string(raw), "\x00")
		if argv0 == fixturePath && processAlive(pid) {
			pids = append(pids, pid)
		}
	}
	return pids
}
