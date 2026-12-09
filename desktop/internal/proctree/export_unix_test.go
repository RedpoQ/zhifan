//go:build unix

package proctree

// ReportProcessGroupForTest makes the platform report the process group pid leads,
// so a test can describe a child that is not the leader of its own group — the one
// state in which this package cannot signal the descendants — on a machine where
// Setpgid always works.
func ReportProcessGroupForTest(report func(pid int) (int, error)) func() {
	previous := readPgid
	readPgid = report
	return func() { readPgid = previous }
}
