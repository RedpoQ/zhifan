//go:build windows

package proctree_test

import (
	"testing"
	"unsafe"

	"golang.org/x/sys/windows"
)

// stillActive is STILL_ACTIVE: the exit code a running process reports.
const stillActive = 259

// processAlive reports whether pid names a running process.
//
// The handle answers with the process's own exit code, so the result does not
// depend on whether the pid was recycled between two calls: the handle names one
// process object, and an exited one reports a non-STILL_ACTIVE code.
func processAlive(pid int) bool {
	if pid <= 0 {
		return false
	}
	handle, err := windows.OpenProcess(windows.PROCESS_QUERY_LIMITED_INFORMATION, false, uint32(pid))
	if err != nil {
		return false
	}
	defer windows.CloseHandle(handle)
	var code uint32
	if err := windows.GetExitCodeProcess(handle, &code); err != nil {
		return false
	}
	return code == stillActive
}

// killDirectly terminates one process with no containment.
func killDirectly(t *testing.T, pid int) {
	t.Helper()
	handle, err := windows.OpenProcess(windows.PROCESS_TERMINATE, false, uint32(pid))
	if err != nil {
		return
	}
	defer windows.CloseHandle(handle)
	if err := windows.TerminateProcess(handle, 1); err != nil && processAlive(pid) {
		t.Logf("terminate pid %d: %v", pid, err)
	}
}

// liveFixturePids returns every running process whose executable is the fixture.
//
// It reads the process table rather than the tree's bookkeeping, because the claim
// under test is "no residue on the machine" and the evidence has to come from the
// machine — the same reading `Get-Process` gives in the manual check.
func liveFixturePids(t *testing.T) []int {
	t.Helper()
	snapshot, err := windows.CreateToolhelp32Snapshot(windows.TH32CS_SNAPPROCESS, 0)
	if err != nil {
		t.Fatalf("process snapshot: %v", err)
	}
	defer windows.CloseHandle(snapshot)
	var pids []int
	var entry windows.ProcessEntry32
	entry.Size = uint32(unsafe.Sizeof(entry))
	for err := windows.Process32First(snapshot, &entry); err == nil; err = windows.Process32Next(snapshot, &entry) {
		name := windows.UTF16ToString(entry.ExeFile[:])
		pid := int(entry.ProcessID)
		if name == fixtureExeName+".exe" && processAlive(pid) {
			pids = append(pids, pid)
		}
	}
	return pids
}
