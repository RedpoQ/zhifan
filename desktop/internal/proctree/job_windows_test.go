//go:build windows

package proctree_test

import "testing"

// JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE, as behaviour rather than as a flag.
//
// The job is what makes the containment outlive the host's attention: even after
// the root died and the descendants are orphans, releasing the last handle to the
// job terminates them. This is the guarantee A9 inherits from the Tauri shell, and
// the reason a leaked Tree cannot leak processes on Windows.
//
// The cross-platform half of the same picture is TestTreeKeepsDescendantsAfterTheRootExits,
// which shows the survivors being killed while the job still exists.
func TestCloseTerminatesWhateverTheJobStillHolds(t *testing.T) {
	tree, fixture := startSupervised(t, fixtureOptions{depth: 3, ignoreLeaf: true})
	middle, grandchild := fixture.pids[2], fixture.pids[1]

	// Remove the root first, so Close is the only thing left that could collect
	// the survivors: nothing else knows they exist.
	killDirectly(t, fixture.pids[3])
	waitUntil(t, "the root to die", func() bool { return !processAlive(fixture.pids[3]) })
	if !processAlive(middle) || !processAlive(grandchild) {
		t.Fatal("the descendants died with the root; Close would have nothing to collect")
	}

	if err := tree.Close(); err != nil {
		t.Fatalf("Close: %v", err)
	}
	waitUntil(t, "the job's last members to be terminated by KILL_ON_JOB_CLOSE", func() bool {
		return !processAlive(middle) && !processAlive(grandchild)
	})
	if residue := liveFixturePids(t); len(residue) != 0 {
		t.Fatalf("process table still holds fixture processes %v after Close", residue)
	}
}
