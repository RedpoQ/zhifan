//go:build linux

package proctree_test

import (
	"testing"
	"time"
)

// The cooperative request reaches every generation, so a well-behaved tree leaves
// without a hard kill.
//
// This is the SIGTERM half of Kill: the grandchild is two removes from the root and
// was started by its own parent, so it is only reached because the signal goes to
// the process group and not to a pid. On Linux that delivery is a certainty; the
// Windows equivalent is a console control event, which a windowless host cannot
// send, so it is checked separately and skips where it does not apply.
func TestCooperativeRequestEndsTheTreeWithoutEscalation(t *testing.T) {
	tree, fixture := startSupervised(t, fixtureOptions{depth: 3})

	started := time.Now()
	escalated, err := tree.Kill(10 * time.Second)
	if err != nil {
		t.Fatalf("Kill: %v", err)
	}
	if escalated {
		t.Fatal("Kill escalated: SIGTERM did not reach the whole process group")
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
