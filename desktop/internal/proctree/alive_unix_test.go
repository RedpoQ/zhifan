//go:build unix && !linux

package proctree_test

import (
	"errors"
	"syscall"
	"testing"
)

// processAlive reports whether pid names a running process.
//
// This is the macOS answer, compiled but not released (`docs/MYGO_HOST_CONTRACT.md`
// §3.4 F2): without /proc there is no state field to read, so signal 0 is the
// probe and a zombie is indistinguishable from a live process. That is why the
// residue checks only assert on Linux and Windows.
func processAlive(pid int) bool {
	if pid <= 0 {
		return false
	}
	err := syscall.Kill(pid, 0)
	return err == nil || errors.Is(err, syscall.EPERM)
}

// killDirectly terminates one process with no containment.
func killDirectly(t *testing.T, pid int) {
	t.Helper()
	_ = syscall.Kill(pid, syscall.SIGKILL)
}

// liveFixturePids cannot enumerate processes without /proc, so it reports nothing
// and the caller's residue assertion is vacuous on this platform.
func liveFixturePids(t *testing.T) []int {
	t.Helper()
	return nil
}
