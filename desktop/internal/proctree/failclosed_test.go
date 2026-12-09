package proctree_test

import (
	"errors"
	"testing"

	"github.com/RedpoQ/zhifan/desktop/internal/proctree"
)

// A9, first half: when the platform cannot contain a tree, Start must refuse —
// and refuse before anything runs, so there is nothing to leak.
//
// The refusal is injected because no machine in the suite refuses on its own; the
// point of the test is the ordering in Start, which is the same code path a real
// refusal takes.
func TestStartRefusesBeforeSpawningWhenThereIsNoContainment(t *testing.T) {
	restore := proctree.RefuseContainmentForTest("injected refusal")
	defer restore()

	dir := t.TempDir()
	cmd := command(t, dir, fixtureOptions{depth: 1})
	tree, err := proctree.Start(cmd)
	if tree != nil {
		_, _ = tree.Kill(0)
		_ = tree.Close()
		t.Fatal("Start returned a tree although containment was refused")
	}
	if !errors.Is(err, proctree.ErrUnmanaged) {
		t.Fatalf("Start error = %v, want an error wrapping ErrUnmanaged", err)
	}
	if cmd.Process != nil {
		t.Fatalf("Start created process %d although containment was refused; it must refuse before spawning", cmd.Process.Pid)
	}
	if residue := liveFixturePids(t); len(residue) != 0 {
		t.Fatalf("refused Start left fixture processes %v running", residue)
	}
}
