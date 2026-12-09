//go:build unix

package proctree_test

import (
	"errors"
	"testing"

	"github.com/RedpoQ/zhifan/desktop/internal/proctree"
)

// A9, second half on the POSIX path: a child that is not the leader of its own
// process group cannot be signalled as a tree, so Start must destroy it and refuse
// rather than hand back something that will leave descendants behind.
//
// In production this state is unreachable — Go's Setpgid runs in the child between
// fork and exec, so a failure comes back as an error from cmd.Start() and no
// process exists — which is exactly why the probe is injected here: the refusal
// code path has to be run, not reasoned about.
func TestStartRefusesAChildThatDoesNotLeadItsOwnGroup(t *testing.T) {
	restore := proctree.ReportProcessGroupForTest(func(pid int) (int, error) {
		return pid + 1, nil
	})
	defer restore()

	dir := t.TempDir()
	cmd := command(t, dir, fixtureOptions{depth: 1})
	tree, err := proctree.Start(cmd)
	if tree != nil {
		_, _ = tree.Kill(0)
		_ = tree.Close()
		t.Fatal("Start returned a tree for a child that does not lead its own process group")
	}
	if !errors.Is(err, proctree.ErrUnmanaged) {
		t.Fatalf("Start error = %v, want an error wrapping ErrUnmanaged", err)
	}
	if cmd.Process == nil {
		t.Fatal("the child was never created, so this run says nothing about the refusal branch")
	}
	pid := cmd.Process.Pid
	waitUntil(t, "the refused child to be reaped", func() bool { return !processAlive(pid) })
	if residue := liveFixturePids(t); len(residue) != 0 {
		t.Fatalf("refused Start left fixture processes %v running", residue)
	}
}
