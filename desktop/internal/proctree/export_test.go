package proctree

import "fmt"

// The seams the tests use to reach the fail-closed branch of A9.
//
// They live in export_test.go, so they exist only in a test binary: no product
// code can replace the platform's containment, and the shipped package has exactly
// one guardian per platform.

// RefuseContainmentForTest makes the platform refuse to contain a tree.
//
// It is the only way to exercise "a tree that cannot be contained must not run" on
// a machine where CreateJobObject and Setpgid never fail, which is every machine
// the suite runs on. The returned function restores the real guardian.
func RefuseContainmentForTest(reason string) func() {
	previous := newGuardian
	newGuardian = func() (guardian, error) {
		return nil, fmt.Errorf("%w: %s", ErrUnmanaged, reason)
	}
	return func() { newGuardian = previous }
}
