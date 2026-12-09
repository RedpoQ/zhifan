//go:build windows

package proctree_test

import (
	"errors"
	"testing"

	"github.com/RedpoQ/zhifan/desktop/internal/proctree"
)

// A9 on the Windows path, first refusal: no Job Object, no spawn.
func TestStartRefusesWhenTheJobObjectCannotBeCreated(t *testing.T) {
	restore := proctree.RefuseJobObjectForTest()
	defer restore()

	dir := t.TempDir()
	cmd := command(t, dir, fixtureOptions{depth: 1})
	tree, err := proctree.Start(cmd)
	if tree != nil {
		_, _ = tree.Kill(0)
		_ = tree.Close()
		t.Fatal("Start returned a tree although CreateJobObject failed")
	}
	if !errors.Is(err, proctree.ErrUnmanaged) {
		t.Fatalf("Start error = %v, want an error wrapping ErrUnmanaged", err)
	}
	if cmd.Process != nil {
		t.Fatalf("Start created process %d although the job could not be created", cmd.Process.Pid)
	}
	if residue := liveFixturePids(t); len(residue) != 0 {
		t.Fatalf("refused Start left fixture processes %v running", residue)
	}
}

// A9 on the Windows path, second refusal: the child exists, is still suspended, and
// cannot be put in the job. It must be destroyed, not resumed and handed back.
func TestStartRefusesASuspendedChildThatCannotJoinTheJob(t *testing.T) {
	restore := proctree.RefuseAssignmentForTest()
	defer restore()

	dir := t.TempDir()
	cmd := command(t, dir, fixtureOptions{depth: 1})
	tree, err := proctree.Start(cmd)
	if tree != nil {
		_, _ = tree.Kill(0)
		_ = tree.Close()
		t.Fatal("Start returned a tree although AssignProcessToJobObject failed")
	}
	if !errors.Is(err, proctree.ErrUnmanaged) {
		t.Fatalf("Start error = %v, want an error wrapping ErrUnmanaged", err)
	}
	if cmd.Process == nil {
		t.Fatal("the suspended child was never created, so this run says nothing about the refusal branch")
	}
	pid := cmd.Process.Pid
	waitUntil(t, "the refused suspended child to be gone", func() bool { return !processAlive(pid) })
	if residue := liveFixturePids(t); len(residue) != 0 {
		t.Fatalf("refused Start left fixture processes %v running", residue)
	}
}
