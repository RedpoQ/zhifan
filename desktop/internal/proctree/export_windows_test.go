//go:build windows

package proctree

import (
	"errors"

	"golang.org/x/sys/windows"
)

// RefuseJobObjectForTest makes CreateJobObject fail, which is the first of the two
// platform refusals that must stop a spawn (A9). The returned function restores
// the real call.
func RefuseJobObjectForTest() func() {
	previous := createJobObject
	createJobObject = func(*windows.SecurityAttributes, *uint16) (windows.Handle, error) {
		return 0, errors.New("injected: CreateJobObject refused")
	}
	return func() { createJobObject = previous }
}

// RefuseAssignmentForTest makes AssignProcessToJobObject fail, which is the second
// refusal: the child exists but is not in the job, so Start must destroy it.
func RefuseAssignmentForTest() func() {
	previous := assignToJob
	assignToJob = func(windows.Handle, windows.Handle) error {
		return errors.New("injected: AssignProcessToJobObject refused")
	}
	return func() { assignToJob = previous }
}
